import contextlib
import io
import os
import re
import shutil
import time
import socket
import pickle
import random
import asyncio
import fnmatch
import threading
from html import unescape
from ftplib import FTP_TLS, error_perm, error_temp

from http.client import RemoteDisconnected
from http.cookiejar import LoadError
from typing import Any, Dict, Union, List
from urllib.error import URLError
from urllib3.exceptions import MaxRetryError, ReadTimeoutError


import requests
from playwright.sync_api import sync_playwright
from playwright_stealth import Stealth
from requests.exceptions import (
    ReadTimeout,
    ConnectionError as RequestsConnectionError,
    ChunkedEncodingError,
    ConnectTimeout,
)
from il_supermarket_scarper.utils.core.logger import Logger
from il_supermarket_scarper.utils.files.file_entry import FileEntry
from il_supermarket_scarper.utils.core.retry import retry
from il_supermarket_scarper.utils.files.file_cache import file_cache
from .download_budget import (
    DownloadBudget,
    deadline_error,
    deadline_watchdog,
    download_deadline_seconds,
    shutdown_response,
)
from .http_errors import PERMANENT_SESSION_STATUSES, PermanentHttpError
from .lock_utils import lock_manager


exceptions = (
    URLError,
    RemoteDisconnected,
    ConnectionResetError,
    ConnectTimeout,
    MaxRetryError,
    socket.gaierror,
    socket.timeout,
    ConnectionError,
    ReadTimeout,
    ReadTimeoutError,
    RequestsConnectionError,
    ChunkedEncodingError,
    LoadError,
)


class RequestCancelled(Exception):
    """The caller abandoned the request (e.g. the file limit was reached).

    Deliberately not in ``exceptions`` so the retry loop does not retry it.
    """


# FTP-only retries: size mismatch (ValueError), 4xx replies (error_temp) and
# 5xx replies (error_perm). error_perm is kept out of the shared tuple above
# because no HTTP caller raises it; a 550 is short-circuited below.
ftp_exceptions = exceptions + (ValueError, error_temp, error_perm)


class FtpFileMissingError(FileNotFoundError):
    """The FTP server answered 550: the listed file is no longer there."""


def _is_ftp_missing_file(error):
    """True for a 550 reply (file not found / unavailable) to RETR."""
    return isinstance(error, error_perm) and str(error).strip().startswith("550")


def download_connection_retry():
    """decorator the define the retry logic of connections tring to download files"""

    def wrapper(func):
        @retry(
            exceptions=exceptions,
            tries=8,
            delay=2,
            backoff=2,
            max_delay=5 * 60,
            logger=Logger,
            timeout=15,
            backoff_timeout=5,
        )
        def inner(*args, **kwargs):
            socket.setdefaulttimeout(kwargs.get("timeout", 15))
            del kwargs["timeout"]  # function don't get timeout param
            return func(*args, **kwargs)

        return inner

    return wrapper


def url_connection_retry(init_timeout=15):
    """decorator the define the retry logic of connections tring to send get request"""

    def wrapper(func):
        # Store the original requested timeout in a closure variable
        # This will be set by the outer wrapper before retry processes it
        requested_timeout_ref = [init_timeout]

        def outer_wrapper(*args, **kwargs):
            # Capture the timeout from the original call before retry processes it
            original_timeout = kwargs.get("timeout", init_timeout)
            if original_timeout > requested_timeout_ref[0]:
                requested_timeout_ref[0] = original_timeout
            # Now call the retry-decorated function
            return retry_decorated_func(*args, **kwargs)

        @retry(
            exceptions=exceptions,
            tries=4,
            delay=2,
            backoff=2,
            max_delay=5 * 60,
            logger=Logger,
            timeout=init_timeout,
            backoff_timeout=10,
            max_timeout=120,  # Cap timeout at 2 minutes to prevent unbounded growth
        )
        def retry_decorated_func(*args, **kwargs):
            # A threading.Event the caller sets to abandon the request; checked
            # before every attempt so an orphaned thread stops retrying.
            cancel_event = kwargs.pop("cancel_event", None)
            if cancel_event is not None and cancel_event.is_set():
                raise RequestCancelled("request cancelled by caller")
            # Use the higher of retry's timeout or the originally requested timeout
            retry_timeout = kwargs.get("timeout", init_timeout)
            actual_timeout = max(retry_timeout, requested_timeout_ref[0])
            socket.setdefaulttimeout(actual_timeout)
            kwargs["timeout"] = actual_timeout
            return func(*args, **kwargs)

        return outer_wrapper

    return wrapper


def async_url_connection_retry(init_timeout=15):
    """Async decorator for retry logic of connections trying to send requests"""

    def wrapper(func):
        # Store the original requested timeout in a closure variable
        requested_timeout_ref = [init_timeout]

        async def outer_wrapper(*args, **kwargs):
            # Capture the timeout from the original call
            original_timeout = kwargs.get("timeout", init_timeout)
            if original_timeout > requested_timeout_ref[0]:
                requested_timeout_ref[0] = original_timeout

            # Manual retry logic for async functions
            _tries = 4
            _delay = 2
            backoff = 2
            max_delay = 5 * 60
            max_timeout = 120  # Cap timeout at 2 minutes

            while _tries:
                try:
                    retry_timeout = kwargs.get("timeout", init_timeout)
                    actual_timeout = max(retry_timeout, requested_timeout_ref[0])
                    actual_timeout = min(
                        actual_timeout, max_timeout
                    )  # Enforce max timeout
                    socket.setdefaulttimeout(actual_timeout)
                    kwargs["timeout"] = actual_timeout
                    return await func(*args, **kwargs)
                except exceptions as error:
                    _tries -= 1
                    is_final_attempt = not _tries

                    if Logger is not None:
                        error_type = type(error).__name__
                        error_msg = str(error)
                        if len(error_msg) > 200:
                            error_msg = error_msg[:200] + "..."

                        Logger.warning(
                            "%s: %s (timeout=%s, retries_left=%d, retrying in %s seconds)",
                            error_type,
                            error_msg,
                            actual_timeout,
                            _tries,
                            _delay,
                        )

                        # Only log full stack trace on final failure
                        if is_final_attempt:
                            Logger.error_execption(error)

                    if is_final_attempt:
                        raise

                    await asyncio.sleep(_delay)
                    _delay = min(_delay * backoff, max_delay)
                    requested_timeout_ref[0] = min(
                        requested_timeout_ref[0] + 10, max_timeout
                    )  # backoff_timeout with cap

            raise ValueError("shouldn't be called!")

        return outer_wrapper

    return wrapper


@file_cache(ttl=60)
def get_ip():
    """get the ip of the computer running the code"""
    response = requests.get("https://api.ipify.org?format=json", timeout=15).json()
    return response["ip"]


@file_cache(ttl=60)
def get_location():
    """get the estimated location of the computer running the code"""
    ip_address = get_ip()
    response = requests.get(f"https://ipapi.co/{ip_address}/json/", timeout=15).json()

    location_data = {
        "ip": ip_address,
        "city": response.get(
            "city",
        ),
        "region": response.get("region"),
        "country": response.get("country_name"),
    }
    return location_data


def disable_when_outside_israel(function):
    """decorator to disable tests that scrap gov.il site to run outside israel region"""

    def _decorator():
        Logger.warning(
            f"test {function.__name__ } has been disabled!"
            "can't scarper Gov.il site outside IL region."
        )

    execute = True
    try:
        estimated_location = get_location()
        execute = not (
            estimated_location["country"] is not None
            and estimated_location["country"] != "Israel"
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        Logger.warning(f"error in getting location {str(e)}")

    if execute:
        return function

    Logger.info(f"estimated location is {str(estimated_location)}")
    return _decorator


# Cloudflare (and similar WAFs) 403 requests that omit a browser User-Agent.
DEFAULT_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def get_random_user_agent():
    """get random user agent"""
    user_agents = [
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.10; rv:38.0) Gecko/20100101 Firefox/38.0",
        "Mozilla/5.0 (Windows NT 6.1; WOW64; rv:38.0) Gecko/20100101 Firefox/38.0",
        "Mozilla/5.0 (Windows NT 5.1; rv:40.0) Gecko/20100101 Firefox/40.0",
        "Mozilla/5.0 (compatible; MSIE 6.0; Windows NT 5.1)",
        "Mozilla/4.0 (compatible; MSIE 6.0; Windows NT 5.1; SV1; .NET CLR 2.0.50727)",
        "Mozilla/5.0 (Windows NT 6.1; WOW64; rv:31.0) Gecko/20100101 Firefox/31.0",
        "Opera/9.80 (Windows NT 6.2; Win64; x64) Presto/2.12.388 Version/12.17",
        "Mozilla/5.0 (Windows NT 6.1; WOW64; rv:45.0) Gecko/20100101 Firefox/45.0",
        "Mozilla/5.0 (Windows NT 6.1; WOW64; rv:41.0) Gecko/20100101 Firefox/41.0",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/51.0.2704.103 Safari/537.36",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/98.0.4758.102 Safari/537.36",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.1 Safari/605.1.15",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:104.0) Gecko/20100101 Firefox/104.0",
        "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:52.0) Gecko/20100101 Firefox/52.0",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 15_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.4 Mobile/15E148 Safari/604.1",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Linux; Android 9; SM-G960F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/89.0.4389.105 Mobile Safari/537.36",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_6) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/56.0.2924.87 Safari/537.36",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Windows NT 6.1; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/75.0.3770.100 Safari/537.36",  # pylint: disable=line-too-long
        "Mozilla/5.0 (Windows NT 10.0; WOW64; Trident/7.0; rv:11.0) like Gecko",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_14_6) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/13.1.2 Safari/605.1.15",  # pylint: disable=line-too-long
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/88.0.4324.96 Safari/537.36",  # pylint: disable=line-too-long
    ]

    return {"User-Agent": random.choice(user_agents)}


@url_connection_retry(
    init_timeout=60
)  # Increased default to handle slow servers like Shufersal
def session_with_cookies(
    url, timeout=15, chain_cookie_name=None, method="GET", body=None, headers=None
):
    """
    Request resource with cookies enabled.

    Parameters:
    - url: URL to request
    - timeout: Request timeout
    - chain_cookie_name: Optional, name for saving/loading cookies
    - method: HTTP method, defaults to GET
    - body: Data to be sent in the request body (for POST or PUT requests)
    - headers: Optional dict of custom headers to include in the request
    """

    session = requests.Session()
    if chain_cookie_name:
        cookie_lock = lock_manager.get_lock(chain_cookie_name)
        with cookie_lock:
            try:
                with open(chain_cookie_name, "rb") as f:
                    session.cookies.update(pickle.load(f))
            except FileNotFoundError:
                Logger.debug("Didn't find cookie file")
            except Exception as e:
                # There was an issue with reading the file.
                os.remove(chain_cookie_name)
                raise e

    request_headers = {"User-Agent": DEFAULT_BROWSER_USER_AGENT}
    if headers:
        request_headers.update(headers)

    Logger.debug(
        f"On a new Session requesting url: method={method}, url={url}, body={body}"
    )

    if method == "POST":
        response_content = session.post(
            url, data=body, timeout=timeout, headers=request_headers
        )
    else:
        response_content = session.get(
            url, timeout=timeout, headers=request_headers
        )

    if response_content.status_code != 200:
        Logger.debug(
            f"On Session, got status code: {response_content.status_code}"
            f", body is {response_content.text} "
        )
        message = f"Response for {url}, returned with status {response_content.status_code}"
        if response_content.status_code in PERMANENT_SESSION_STATUSES:
            raise PermanentHttpError(message, response_content.status_code)  # #259
        raise ConnectionError(message)

    if chain_cookie_name:
        cookie_lock = lock_manager.get_lock(chain_cookie_name)
        with cookie_lock:
            if not os.path.exists(chain_cookie_name):
                with open(chain_cookie_name, "wb") as f:
                    pickle.dump(session.cookies.get_dict(), f)

    return response_content


def get_from_playwrite(page, extraction_type):
    """get the content from the page with playwrite"""

    if extraction_type == "update_date":
        content = page.locator("#metaData_updateDate_0").inner_text()
    elif extraction_type == "links_name":
        content = page.evaluate(
            """() => {
        const links = Array.from(document.querySelectorAll('a'));
        return links.map(link => link.textContent.trim());
    }"""
        )
    elif extraction_type == "all_text":
        content = page.evaluate(
            """
        () => {
            return document.body.innerText;
        }"""
        )
    else:
        raise ValueError(f"type '{extraction_type}' is not valid.")
    return content


_GOV_IL_CONTENT_API_BASE = (
    "https://openapi-gc.digital.gov.il/pub/cio/govil/rest/contentpage/v1"
)
_GOV_IL_CLIENT_ID = "9KFgciHHGDyNiqz5MdQS0eK2ApeJYMc6YnElUICpN1atirZc"
_GOV_IL_ORIGIN = "https://www.gov.il"


def _gov_il_page_url_name(url):
    """Extract gov.il content-page urlName from a page URL."""
    if "cpfta_prices_regulations" in url:
        return "cpfta_prices_regulations"
    if "/pages/" in url:
        return url.rstrip("/").split("/pages/")[-1].split("?")[0]
    return None


@file_cache(ttl=60)
@url_connection_retry(init_timeout=30)
def _fetch_gov_il_content_api(url_name, culture="he", timeout=30):
    """Fetch page JSON from gov.il public content API (bypasses Cloudflare)."""
    api_url = (
        f"{_GOV_IL_CONTENT_API_BASE}/api/content-pages/" f"{url_name}?culture={culture}"
    )
    response = requests.get(
        api_url,
        timeout=timeout,
        headers={
            "x-client-id": _GOV_IL_CLIENT_ID,
            "Accept": "application/json",
            "Origin": _GOV_IL_ORIGIN,
            "Referer": f"{_GOV_IL_ORIGIN}/he/pages/{url_name}",
        },
    )
    response.raise_for_status()
    return response.json()


def _extract_links_from_html(html):
    """Return anchor text from an HTML fragment."""
    links = re.findall(r"<a[^>]*>(.*?)</a>", html, flags=re.I | re.S)
    return [
        re.sub(r"<[^>]+>", "", unescape(link)).strip() for link in links if link.strip()
    ]


def _collect_gov_il_html_sections(content_main):
    """Yield HTML fragments from gov.il content-main sections."""
    for key in ("htmlContents", "disclaimers"):
        for item in content_main.get(key) or []:
            section = item.get("sectionData") if isinstance(item, dict) else None
            if section:
                yield section


def _gov_il_api_to_html(data):
    """Build HTML from gov.il API JSON for Playwright text extraction."""
    head = data.get("contentHead", {})
    parts = ["<html><body>"]
    for key, items in head.get("metaData", {}).items():
        parts.append(f"<div>{key}:</div>")
        for item in items:
            parts.append(
                f'<div id="{item.get("id", "")}">{item.get("title", "")}</div>'
            )
    for html in _collect_gov_il_html_sections(data.get("contentMain", {})):
        parts.append(html)
    parts.append("</body></html>")
    return "".join(parts)


def _extract_from_gov_il_api(data, extraction_type):
    """Extract page fields from gov.il content API JSON."""
    if extraction_type == "update_date":
        for item in (
            data.get("contentHead", {}).get("metaData", {}).get("תאריך עדכון", [])
        ):
            return item.get("title", "")
        raise ValueError("update date not found in gov.il API response")

    if extraction_type == "links_name":
        links = []
        for html in _collect_gov_il_html_sections(data.get("contentMain", {})):
            links.extend(_extract_links_from_html(html))
        return links

    if extraction_type == "all_text":
        return get_from_webpage(_gov_il_api_to_html(data), extraction_type)

    raise ValueError(f"type '{extraction_type}' is not valid.")


def _try_gov_il_api(url, extraction_type):
    """Try fetching gov.il page data via the public content API."""
    url_name = _gov_il_page_url_name(url)
    if not url_name:
        return None
    try:
        data = _fetch_gov_il_content_api(url_name)
        return _extract_from_gov_il_api(data, extraction_type)
    except Exception as error:  # pylint: disable=broad-exception-caught
        Logger.warning(f"gov.il content API failed: {error}")
        return None


def _looks_like_block_page(extracted_text: Union[str, List[str], None]) -> bool:
    """True if extracted page text looks like a block/captcha page."""
    if extracted_text is None:
        return True
    block_marks = (
        "you have been blocked",
        "Please enable cookies",
        "Unable to access",
        "cloudfare",
    )
    if isinstance(extracted_text, list):
        return any(_looks_like_block_page(item) for item in extracted_text)
    #
    lower = extracted_text.lower()
    return any(mark in lower for mark in block_marks) and len(lower) > 0


_STEALTH = Stealth(
    chrome_runtime=True,
    navigator_languages_override=("he-IL", "he", "en-US", "en"),
)

_STEALTH_LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-infobars",
    "--lang=he-IL",
]


def _render_webpage_impl(url, user_agent=None):
    """Render website with Playwright; real browser context to reduce blocking."""
    if user_agent is None:
        user_agent = get_random_user_agent().get("User-Agent", "")
    last_error = None
    for attempt in range(3):
        try:
            with _STEALTH.use_sync(sync_playwright()) as p:
                browser = p.chromium.launch(args=_STEALTH_LAUNCH_ARGS)
                context = browser.new_context(
                    user_agent=user_agent,
                    viewport={"width": 1280, "height": 720},
                    locale="he-IL",
                    timezone_id="Asia/Jerusalem",
                    extra_http_headers={
                        "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8,en;q=0.7"
                    },
                )
                page = context.new_page()
                page.goto(url, timeout=90000, wait_until="domcontentloaded")
                # gov.il renders main content client-side; without this, HTML is an empty shell
                page.wait_for_selector("#content", timeout=90000, state="attached")
                with contextlib.suppress(Exception):
                    page.wait_for_load_state("networkidle", timeout=30000)
                page.wait_for_load_state("domcontentloaded", timeout=60000)
                content = page.content()
                browser.close()
            if 'id="content"' in content:
                return content
        except Exception as error:  # pylint: disable=broad-exception-caught
            last_error = error
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            raise error
    if last_error:
        raise last_error
    raise RuntimeError("failed to render page with #content")


@file_cache(ttl=60)
def render_webpage(url, user_agent=None):
    """render website with playwrite"""
    return _render_webpage_impl(url, user_agent=user_agent)


def get_from_latast_webpage(url, extraction_type):
    """get page content; gov.il content API first, then Playwright if blocked."""
    time.sleep(1)

    api_result = _try_gov_il_api(url, extraction_type)
    if api_result is not None and not _looks_like_block_page(api_result):
        return api_result

    # Fall back to Playwright rendering (may be blocked by Cloudflare)
    cached_content = render_webpage(url)
    if cached_content and 'id="content"' in cached_content:
        result = get_from_webpage(cached_content, extraction_type)
        if not _looks_like_block_page(result):
            return result

    user_agents = [
        None,  # use default from get_random_user_agent
        get_random_user_agent().get("User-Agent", ""),
        get_random_user_agent().get("User-Agent", ""),
        get_random_user_agent().get("User-Agent", ""),
    ]
    last_result = None
    for ua in user_agents:
        content = _render_webpage_impl(url, user_agent=ua if ua else None)
        result = get_from_webpage(content, extraction_type)
        last_result = result
        if not _looks_like_block_page(result):
            return result
        time.sleep(2)
    return last_result


def get_from_webpage(cached_page, extraction_type):
    """render website with playwrite from file system cache"""

    with _STEALTH.use_sync(sync_playwright()) as p:
        browser = p.chromium.launch(args=_STEALTH_LAUNCH_ARGS)
        page = browser.new_page()
        page.set_content(cached_page)
        page.wait_for_load_state("domcontentloaded", timeout=60000)
        content = get_from_playwrite(page, extraction_type)
        browser.close()
    return content


def url_retrieve_to_memory(url, timeout=30, chunk_size=8192, deadline_seconds=None):
    """Download URL content to memory. ``timeout`` bounds each read and
    ``deadline_seconds`` the whole body, so a trickle is cut off (#256)."""
    url = unescape(url)
    if deadline_seconds is None:
        deadline_seconds = download_deadline_seconds()
    headers = get_random_user_agent()
    # Keep gzip bytes intact; requests would otherwise decode Content-Encoding.
    headers["Accept-Encoding"] = None
    with contextlib.closing(
        requests.get(url, stream=True, timeout=timeout, headers=headers)
    ) as _request:
        _request.raise_for_status()
        size = int(_request.headers.get("Content-Length", "-1"))
        read = 0
        file_buffer = io.BytesIO()
        with deadline_watchdog(
            deadline_seconds, lambda: shutdown_response(_request)
        ) as cut_off:
            try:
                for chunk in _request.iter_content(chunk_size=chunk_size):
                    read += len(chunk)
                    file_buffer.write(chunk)
            except Exception as error:  # pylint: disable=broad-exception-caught
                if not cut_off.is_set():
                    raise
                raise deadline_error(url, deadline_seconds, read, size) from error
            if cut_off.is_set():
                raise deadline_error(url, deadline_seconds, read, size)

    if size >= 0 and read < size:
        msg = f"retrieval incomplete: got only {read:d} out of {size:d} bytes"
        raise ValueError(msg, (url, _request.headers))

    file_buffer.seek(0)  # Reset to beginning for reading
    return file_buffer.getvalue()  # Return bytes


def _ftp_mlsd_size(facts):
    """Parse MLSD size fact to int bytes, or None."""
    size_str = facts.get("size")
    try:
        return int(size_str) if size_str else None
    except (ValueError, TypeError):
        return None


def _ftp_mlsd_published_at(facts):
    """Parse MLSD modify fact (YYYYMMDDHHMMSS) to ISO published_at."""
    return FileEntry.parse_published_at(facts.get("modify"), "%Y%m%d%H%M%S")


def _include_ftp_mlsd_entry(name, facts, arg):
    """Whether an MLSD entry should be yielded as a downloadable file."""
    if facts.get("type") in ("dir", "cdir", "pdir"):
        return False
    return arg is None or fnmatch.fnmatch(name.lower(), arg.lower())


async def collect_from_ftp(  # pylint: disable=too-many-locals,too-many-statements
    ftp_host,
    ftp_username,
    ftp_password,
    ftp_path,
    arg=None,
    timeout=60 * 5,
    fetch_size=False,
):
    """Yield FileEntry objects as the FTP directory listing arrives.

    Listing runs in a worker thread and pushes names as MLSD/NLST lines
    are read so Engine._scrape can start downloads before the directory
    scan finishes. NLST fallback streams names immediately. SIZE is only
    issued after the NLST data connection closes, and only when
    ``fetch_size`` is true (needed for min/max size filters).
    """
    Logger.info(
        f"Open async connection to FTP server with {ftp_host} "
        f", username: {ftp_username} , password: {ftp_password}"
    )

    loop = asyncio.get_running_loop()
    results: "asyncio.Queue[Any]" = asyncio.Queue()
    sentinel = object()
    cancelled = threading.Event()
    ftp_box: Dict[str, Any] = {"ftp": None}

    def emit(name, size, published_at=None):
        if cancelled.is_set():
            return
        try:
            loop.call_soon_threadsafe(
                results.put_nowait, (name, size, published_at)
            )
        except RuntimeError:
            # Event loop closed while the listing thread was still running.
            pass

    def _sync_ftp_list():  # pylint: disable=too-many-branches
        """Push listing entries onto the async queue as they arrive."""
        ftp = None
        try:
            ftp = _open_ftp_tls(ftp_host, ftp_username, ftp_password, timeout)
            ftp_box["ftp"] = ftp
            ftp.cwd(ftp_path)
            try:
                for name, facts in ftp.mlsd():
                    if cancelled.is_set():
                        return
                    if _include_ftp_mlsd_entry(name, facts, arg):
                        emit(
                            name,
                            _ftp_mlsd_size(facts),
                            _ftp_mlsd_published_at(facts),
                        )
            except error_perm:
                # MLSD not supported. SIZE cannot run while the NLST data
                # connection is open, so either emit names immediately or
                # SIZE them after the listing finishes.
                nlst_names = []

                def on_nlst_line(line):
                    if cancelled.is_set():
                        raise error_perm("listing cancelled")
                    name = line.strip()
                    if not name:
                        return
                    if fetch_size:
                        nlst_names.append(name)
                    else:
                        emit(name, None)

                try:
                    if arg:
                        ftp.retrlines(f"NLST {arg}", on_nlst_line)
                    else:
                        ftp.retrlines("NLST", on_nlst_line)
                except error_perm:
                    if not cancelled.is_set():
                        raise
                if fetch_size:
                    for name in nlst_names:
                        if cancelled.is_set():
                            return
                        size = None
                        try:
                            ftp.voidcmd("TYPE I")
                            size = ftp.size(name)
                        except error_perm:
                            size = None
                        emit(name, size)
        finally:
            try:
                loop.call_soon_threadsafe(results.put_nowait, sentinel)
            except RuntimeError:
                pass
            if ftp is not None:
                try:
                    ftp.quit()
                except Exception:  # pylint: disable=broad-exception-caught
                    try:
                        ftp.close()
                    except Exception:  # pylint: disable=broad-exception-caught
                        pass

    producer = asyncio.create_task(asyncio.to_thread(_sync_ftp_list))
    try:
        while True:
            item = await results.get()
            if item is sentinel:
                break
            filename, size, published_at = item
            yield FileEntry(
                name=filename, url=None, size=size, published_at=published_at
            )
        await producer
    finally:
        cancelled.set()
        ftp = ftp_box.get("ftp")
        if ftp is not None:
            try:
                ftp.close()
            except Exception:  # pylint: disable=broad-exception-caught
                pass
        if not producer.done():
            await asyncio.gather(producer, return_exceptions=True)


def _open_ftp_tls(ftp_host, ftp_username, ftp_password, timeout):
    """Open an FTP_TLS connection that trusts the host the server advertises
    for passive mode (some chains' servers report a private IPv4 address)."""
    ftp = FTP_TLS(ftp_host, ftp_username, ftp_password, timeout=timeout)
    # Not declared in the typeshed stubs for ftplib, hence setattr.
    setattr(ftp, "trust_server_pasv_ipv4_address", True)
    return ftp


def _sync_ftp_download_to_memory(
    ftp_host,
    ftp_username,
    ftp_password,
    ftp_path,
    file_name,
    ftp_timeout,
    deadline_seconds=None,
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Synchronous FTP download using FTP_TLS to BytesIO.

    A reported SIZE must match the bytes received (else raise, so the caller
    retries). ``ftp_timeout`` bounds each read and ``deadline_seconds`` the
    whole transfer, checked on every block (#256). Always closes the link.
    """
    if deadline_seconds is None:
        deadline_seconds = download_deadline_seconds()
    deadline = time.monotonic() + deadline_seconds
    socket.setdefaulttimeout(ftp_timeout)
    file_buffer = io.BytesIO()
    expected_size = None

    def write_block(block):
        file_buffer.write(block)
        if time.monotonic() > deadline:
            raise deadline_error(
                file_name, deadline_seconds, file_buffer.tell(), expected_size
            )

    ftp = _open_ftp_tls(ftp_host, ftp_username, ftp_password, ftp_timeout)
    try:
        ftp.cwd(ftp_path)
        try:
            ftp.voidcmd("TYPE I")
            expected_size = ftp.size(file_name)
        except error_perm:
            expected_size = None
        ftp.retrbinary("RETR " + file_name, write_block)
        ftp.quit()
    finally:
        ftp.close()
    data = file_buffer.getvalue()
    if expected_size is not None and len(data) != expected_size:
        raise ValueError(
            f"Truncated FTP download for {file_name}: "
            f"got {len(data)} out of {expected_size} bytes"
        )
    return data


async def fetch_file_from_ftp_to_memory(  # pylint: disable=too-many-locals
    ftp_host, ftp_username, ftp_password, ftp_path, file_name, timeout=15
):
    """Download a file from FTP server directly to memory (BytesIO)."""
    Logger.info(
        f"Downloading file from FTP server to memory: {ftp_host} "
        f", username: {ftp_username} , password: {ftp_password}, file: {file_name}"
    )

    # Manual retry logic for async functions (matching download_connection_retry parameters)
    _tries = 8
    _delay = 2
    backoff = 2
    max_delay = 5 * 60
    _timeout = timeout
    backoff_timeout = 5
    max_timeout = 300  # Cap FTP timeout at 5 minutes
    # All attempts and waits together stay inside one total budget (#256).
    budget = DownloadBudget(file_name)

    while _tries:
        try:
            attempt_seconds = budget.attempt_seconds()
            file_content = await asyncio.to_thread(
                _sync_ftp_download_to_memory,
                ftp_host,
                ftp_username,
                ftp_password,
                ftp_path,
                file_name,
                # A single read may not outlast the attempt either.
                max(1, min(_timeout, attempt_seconds)),
                attempt_seconds,
            )
            return file_content
        except ftp_exceptions as error:
            if _is_ftp_missing_file(error):
                # Retrying can't bring the file back; fail now (#215).
                Logger.warning(f"FTP file missing, not retrying {file_name}: {error}")
                raise FtpFileMissingError(
                    f"remote file missing (550): {file_name}"
                ) from error
            _tries -= 1
            is_final_attempt = not _tries

            if Logger is not None:
                error_type = type(error).__name__
                error_msg = str(error)
                if len(error_msg) > 200:
                    error_msg = error_msg[:200] + "..."

                Logger.warning(
                    "%s: %s (timeout=%s, retries_left=%d, retrying in %s seconds)",
                    error_type,
                    error_msg,
                    _timeout,
                    _tries,
                    _delay,
                )

                # Only log full stack trace on final failure
                if is_final_attempt:
                    Logger.error_execption(error)

            if is_final_attempt:
                raise
            if budget.remaining() <= _delay:
                # The wait alone would use up what's left: give up now.
                raise budget.exceeded(error) from error

            await asyncio.sleep(_delay)
            _delay = min(_delay * backoff, max_delay)
            _timeout = min(_timeout + backoff_timeout, max_timeout)

    raise ValueError("shouldn't be called!")


async def wget_file_to_memory(file_link, timeout=30, deadline_seconds=None):
    """Download a file to memory with wget (fallback when requests fails).
    ``deadline_seconds`` bounds the whole run, retries included (#256)."""
    file_link = unescape(file_link)
    if not shutil.which("wget"):
        raise FileNotFoundError("wget is not installed")
    if deadline_seconds is None:
        deadline_seconds = download_deadline_seconds()

    Logger.debug(f"trying to download file {file_link} to memory (wget fallback).")

    # exec, not a shell: killing the process must kill wget itself.
    process = await asyncio.create_subprocess_exec(
        "wget",
        f"--timeout={timeout}",
        "--output-document=-",
        file_link,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        std_out, std_err = await asyncio.wait_for(
            process.communicate(), timeout=deadline_seconds
        )
    except asyncio.TimeoutError as error:
        raise deadline_error(f"{file_link} (wget)", deadline_seconds, 0) from error
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    std_err_text = std_err.decode("utf-8", errors="ignore")
    Logger.debug(f"Wget stderr {std_err_text}")

    if process.returncode != 0:
        Logger.error(f"wget failed with return code {process.returncode}")
        raise FileNotFoundError(f"File download failed, stderr: {std_err_text}")

    buffer = io.BytesIO(std_out)
    buffer.seek(0)
    return buffer.getvalue()
