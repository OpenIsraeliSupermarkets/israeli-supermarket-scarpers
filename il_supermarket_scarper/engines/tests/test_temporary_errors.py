"""Temporary chain-side errors (#270).

One row per pattern we have seen (see
.cursor/rules/scraper-temporary-errors.mdc): what the shared default says,
what the laibcatalog override says, and how a scrape ends when a listing
stays down, comes back on the longer retry, or is really empty.
"""

import datetime
import socket
import tempfile
import unittest
from ftplib import error_perm, error_temp
from http.client import RemoteDisconnected
from unittest.mock import MagicMock, patch

import pytz
import requests

from il_supermarket_scarper.engines.listing_check import ListingFormatError
from il_supermarket_scarper.engines.tests.test_listing_drift import _OnePageWeb
from il_supermarket_scarper.scrappers.ramilevy import RamiLevy
from il_supermarket_scarper.scrappers.victory import VictoryNewSource
from il_supermarket_scarper.utils import DiskFileOutput
from il_supermarket_scarper.utils.network.connection import FtpFileMissingError
from il_supermarket_scarper.utils.scraping.temporary_errors import (
    AUTH_REJECTED,
    CONNECTION_RESET,
    DOWNLOAD,
    HOST_STALLED,
    LISTING,
    PUBLISHING_WINDOW,
    SERVER_BUSY,
    SERVER_ERROR,
    THROTTLED,
    UNKNOWN,
    ChainTemporarilyDown,
    ErrorContext,
    default_temporary_reason,
)

ISRAEL = pytz.timezone("Asia/Jerusalem")
REFUSED_LOGIN = (
    "530 Not logged in. Username/password incorrect, user disabled, "
    "or user logged in too many times."
)
PRICE_NAME = "PriceFull7290696200003-001-202612090900.xml"


def _at(hour, minute):
    """A moment on 2026-12-09, Israel time."""
    return ISRAEL.localize(datetime.datetime(2026, 12, 9, hour, minute))


def _http_error(status):
    """requests.HTTPError carrying a response with ``status``."""
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status}", response=response)


# ---------------------------------------------------------------- the patterns
class TestSharedPatterns(unittest.TestCase):
    """default_temporary_reason: what holds for every host."""

    def test_temporary_errors_and_their_reasons(self):
        """Timeouts, resets, 5xx, 429 and FTP 4xx are temporary."""
        cases = [
            (requests.ReadTimeout("read timed out"), HOST_STALLED),
            (requests.ConnectTimeout("connect timed out"), HOST_STALLED),
            (socket.timeout("timed out"), HOST_STALLED),
            (RemoteDisconnected("closed"), CONNECTION_RESET),
            (ConnectionResetError("reset by peer"), CONNECTION_RESET),
            (requests.ConnectionError("aborted"), CONNECTION_RESET),
            (_http_error(503), SERVER_ERROR),
            (_http_error(429), THROTTLED),
            (error_temp("426 Connection closed; transfer aborted"), SERVER_BUSY),
        ]
        for step in (LISTING, DOWNLOAD):
            for error, reason in cases:
                with self.subTest(error=error, step=step):
                    self.assertEqual(
                        default_temporary_reason(error, ErrorContext(step)), reason
                    )

    def test_answers_about_the_file_are_not_temporary(self):
        """Gone or refused files: asking again gets the same answer."""
        for error in (
            FtpFileMissingError("550 yesterday's file"),
            _http_error(404),
            _http_error(410),
        ):
            for step in (LISTING, DOWNLOAD):
                with self.subTest(error=error, step=step):
                    self.assertIsNone(
                        default_temporary_reason(error, ErrorContext(step))
                    )

    def test_403_is_a_throttle_on_a_listing_but_final_on_a_file(self):
        """A WAF rate limit answers 403 on listings; a file 403 is final."""
        error = _http_error(403)
        self.assertEqual(
            default_temporary_reason(error, ErrorContext(LISTING)), THROTTLED
        )
        self.assertIsNone(default_temporary_reason(error, ErrorContext(DOWNLOAD)))

    def test_unknown_error_is_temporary_only_on_a_listing(self):
        """Unknown on a listing: end early and retry next time. On a file:
        today's handling."""
        error = RuntimeError("something new")
        self.assertEqual(
            default_temporary_reason(error, ErrorContext(LISTING)), UNKNOWN
        )
        self.assertIsNone(default_temporary_reason(error, ErrorContext(DOWNLOAD)))

    def test_ftp_530_on_a_listing_is_auth_rejected(self):
        """publishedprices refused the Stop Market login with 530 (#284)."""
        error = error_perm(REFUSED_LOGIN)
        self.assertEqual(
            default_temporary_reason(error, ErrorContext(LISTING)), AUTH_REJECTED
        )
        # A file keeps today's handling
        self.assertIsNone(default_temporary_reason(error, ErrorContext(DOWNLOAD)))
        # Another FTP 5xx on a listing stays unknown
        self.assertEqual(
            default_temporary_reason(
                error_perm("500 Syntax error"), ErrorContext(LISTING)
            ),
            UNKNOWN,
        )

    def test_cause_chain_is_read(self):
        """A wrapped timeout is still a timeout."""
        try:
            try:
                raise requests.ReadTimeout("read timed out")
            except requests.ReadTimeout as inner:
                raise RuntimeError("listing failed") from inner
        except RuntimeError as outer:
            self.assertEqual(
                default_temporary_reason(outer, ErrorContext(DOWNLOAD)), HOST_STALLED
            )


class TestLaibcatalogPattern(unittest.TestCase):
    """laibcatalog.co.il stalls while it publishes, around the hour."""

    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.scraper = VictoryNewSource(
                file_output=DiskFileOutput(storage_path=tmp)
            )

    def test_timeout_around_the_hour_is_the_publishing_window(self):
        """09:59 and 10:04 (the 2026-12-09 stall) are inside the window."""
        for hour, minute in ((9, 59), (10, 4)):
            with self.subTest(minute=minute):
                context = ErrorContext(LISTING, at=_at(hour, minute))
                reason = self.scraper.temporary_reason(
                    requests.ReadTimeout("read timed out"), context
                )
                self.assertEqual(reason, PUBLISHING_WINDOW)

    def test_timeout_mid_hour_is_a_stalled_host(self):
        """Outside the window a timeout is just a stalled host."""
        context = ErrorContext(LISTING, at=_at(10, 30))
        reason = self.scraper.temporary_reason(
            requests.ReadTimeout("read timed out"), context
        )
        self.assertEqual(reason, HOST_STALLED)

    def test_drift_is_never_temporary(self):
        """A page that changed shape gets the same page next time (#268)."""
        error = ListingFormatError("listing: not a list")
        self.assertIsNone(self.scraper.temporary_reason(error, ErrorContext(LISTING)))


class TestRefusedLoginSkipsThePatientRetry(unittest.IsolatedAsyncioTestCase):
    """A refused login gets the same answer a minute later (#284)."""

    async def test_auth_rejected_stops_after_one_attempt(self):
        """call_with_patience asks once, then stops the chain."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = RamiLevy(file_output=DiskFileOutput(storage_path=tmp))
        request = MagicMock(side_effect=error_perm(REFUSED_LOGIN))

        async def call(timeout):
            return request(timeout)

        with self.assertRaises(ChainTemporarilyDown) as raised:
            await scraper.call_with_patience(call, LISTING, "listing")
        self.assertEqual(raised.exception.reason, AUTH_REJECTED)
        self.assertEqual(request.call_count, 1)


# ---------------------------------------------------------------- whole scrape
def _json(body):
    """A requests-like response whose .json() returns ``body``."""
    response = MagicMock()
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


ONE_BRANCH = _json([{"branch": 1}])
ONE_FILE = _json([{"fileName": PRICE_NAME + ".gz", "fileSize": "1 KB"}])


class TestLaibcatalogScrape(unittest.IsolatedAsyncioTestCase):
    """A Victory (laibcatalog) scrape against a mocked API."""

    async def _scrape(self, tmp, answers):
        """Scrape with session.get answering ``answers`` in turn.

        Returns (session.get mock, completed_successfully, stopped_reason).
        Downloads are not attempted (process_file is mocked out).
        """
        scraper = VictoryNewSource(file_output=DiskFileOutput(storage_path=tmp))
        scraper.chain_id = scraper.get_chain_id()[:1]  # one chain id
        scraper.session.get = MagicMock(side_effect=answers)

        async def no_download(file_details):
            raise RuntimeError(f"not downloading {file_details.name} in a test")

        scraper.process_file = no_download
        with patch.object(scraper.status, "on_scrape_completed") as done:
            _ = [result async for result in scraper.scrape()]
        kwargs = done.call_args.kwargs
        return (
            scraper.session.get,
            kwargs["completed_successfully"],
            kwargs["stopped_reason"],
        )

    async def test_stall_that_does_not_clear_ends_the_chain(self):
        """Branches time out twice: the chain ends failed, with the reason,
        and nothing reads as 'no branches'."""
        stall = requests.ReadTimeout("read timed out")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "il_supermarket_scarper.engines.engine.ErrorContext",
            lambda step: ErrorContext(step, at=_at(9, 59)),
        ):
            get, ok, reason = await self._scrape(tmp, [stall, stall])
        self.assertFalse(ok)
        self.assertEqual(reason, f"temporary:{PUBLISHING_WINDOW}")
        # The normal attempt, then exactly one longer one
        self.assertEqual(get.call_count, 2)
        first, second = (call.kwargs["timeout"] for call in get.call_args_list)
        self.assertGreater(second, first)

    async def test_stall_that_clears_on_the_longer_retry(self):
        """One timeout, then an answer: the chain lists its files."""
        stall = requests.ReadTimeout("read timed out")
        with tempfile.TemporaryDirectory() as tmp:
            get, _, reason = await self._scrape(tmp, [stall, ONE_BRANCH, ONE_FILE])
        self.assertIsNone(reason)
        # branches (timeout), branches (longer, ok), getfiles
        self.assertEqual(get.call_count, 3)

    async def test_listing_reset_ends_the_chain(self):
        """getfiles is reset twice: the chain ends with connection_reset."""
        reset = requests.ConnectionError(RemoteDisconnected("closed"))
        with tempfile.TemporaryDirectory() as tmp:
            _, ok, reason = await self._scrape(tmp, [ONE_BRANCH, reset, reset])
        self.assertFalse(ok)
        self.assertEqual(reason, f"temporary:{CONNECTION_RESET}")

    async def test_real_empty_listing_is_a_success(self):
        """No branches, answered properly (e.g. after midnight): success."""
        with tempfile.TemporaryDirectory() as tmp:
            get, ok, reason = await self._scrape(tmp, [_json([])])
        self.assertTrue(ok)
        self.assertIsNone(reason)
        self.assertEqual(get.call_count, 1)

    async def test_permanent_listing_error_is_not_retried(self):
        """A 404 on getbranches isn't retried, and still isn't a success."""
        gone = MagicMock()
        gone.raise_for_status.side_effect = _http_error(404)
        with tempfile.TemporaryDirectory() as tmp:
            get, ok, reason = await self._scrape(tmp, [gone])
        self.assertFalse(ok)
        self.assertEqual(reason, "listing_failed")
        self.assertEqual(get.call_count, 1)


def _this_run(scraper):
    """The scraper's global_status rows for its last run only."""
    rows = scraper.status.database.list_documents("global_status")
    return [row for row in rows if row["task_id"] == scraper.status.task_id]


class TestWebListingFailure(unittest.IsolatedAsyncioTestCase):
    """Every web engine: a listing URL that fails is recorded, not just logged.

    Before #270 the error was logged and the scrape ended as a success with
    0 files.
    """

    async def test_failed_listing_url_fails_the_scrape(self):
        """A reset listing request ends the chain with the reason."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _OnePageWeb(tmp, [])

            async def reset(**request):  # pylint: disable=unused-argument
                raise ConnectionResetError("reset by peer")

            scraper.session_with_cookies_by_chain = reset
            with patch.object(scraper.status, "on_scrape_completed") as done:
                _ = [result async for result in scraper.scrape()]
            kwargs = done.call_args.kwargs
            self.assertFalse(kwargs["completed_successfully"])
            self.assertEqual(kwargs["stopped_reason"], f"temporary:{CONNECTION_RESET}")

    async def test_failed_listing_is_written_to_the_status_file(self):
        """The status file gets a listing_failed row with the error, so the
        run never reads as one that listed 0 files."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _OnePageWeb(tmp, [])

            async def reset(**request):  # pylint: disable=unused-argument
                raise ConnectionResetError("reset by peer")

            scraper.session_with_cookies_by_chain = reset
            _ = [result async for result in scraper.scrape()]
            rows = _this_run(scraper)

        self.assertEqual(
            [row["status"] for row in rows],
            ["started", "listing_failed", "estimated_size"],
        )
        failed = rows[1]
        self.assertEqual(failed["stopped_reason"], f"temporary:{CONNECTION_RESET}")
        self.assertEqual(failed["error_type"], "ConnectionResetError")
        self.assertIn("reset by peer", failed["error_message"])
        self.assertFalse(rows[2]["completed_successfully"])


class TestCerberusListingFailure(unittest.IsolatedAsyncioTestCase):
    """The Dec 20 2026 outage: the Cerberus FTP host had no route."""

    async def test_unreachable_ftp_host_writes_listing_failed(self):
        """'No route to host' on the FTP login is a listing_failed row."""
        unreachable = OSError(113, "No route to host")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "il_supermarket_scarper.utils.network.connection._open_ftp_tls",
            side_effect=unreachable,
        ):
            scraper = RamiLevy(file_output=DiskFileOutput(storage_path=tmp))
            results = [result async for result in scraper.scrape()]
            rows = _this_run(scraper)

        self.assertEqual(results, [])
        statuses = [row["status"] for row in rows]
        self.assertEqual(statuses, ["started", "listing_failed", "estimated_size"])
        self.assertEqual(rows[1]["stopped_reason"], f"temporary:{UNKNOWN}")
        self.assertEqual(rows[1]["error_type"], "OSError")
        self.assertIn("No route to host", rows[1]["error_message"])
        self.assertFalse(rows[2]["completed_successfully"])

    async def test_refused_login_writes_auth_rejected(self):
        """FTP 530 on the login is listed as temporary:auth_rejected (#284)."""
        with tempfile.TemporaryDirectory() as tmp, patch(
            "il_supermarket_scarper.utils.network.connection._open_ftp_tls",
            side_effect=error_perm(REFUSED_LOGIN),
        ):
            scraper = RamiLevy(file_output=DiskFileOutput(storage_path=tmp))
            results = [result async for result in scraper.scrape()]
            rows = _this_run(scraper)

        self.assertEqual(results, [])
        self.assertEqual(rows[1]["status"], "listing_failed")
        self.assertEqual(rows[1]["stopped_reason"], f"temporary:{AUTH_REJECTED}")
        self.assertIn("530", rows[1]["error_message"])
        self.assertFalse(rows[2]["completed_successfully"])


if __name__ == "__main__":
    unittest.main()
