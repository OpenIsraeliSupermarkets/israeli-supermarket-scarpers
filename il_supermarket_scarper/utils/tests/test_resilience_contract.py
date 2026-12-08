"""Resilience contract: every download path against every misbehaving server.

The rule is written in .cursor/rules/scraper-resilience-contract.mdc (#257).
Each row runs one download path (HTTP or FTP) against one server behavior
from fake_servers.py and checks the outcome the contract asks for:

- a normal file arrives intact;
- a file that can't be fetched (stall, trickle, reset, server error) ends in
  an exception within the download budget, never a hang;
- a file that is gone or refused is asked for once, not retried;
- a huge file is downloaded without holding it all in memory.

Gaps we know about are strict xfail, linked to the issue that fixes them.
When a fix lands, its rows pass, strict xfail fails them, and the fix PR
removes the mark. Each download runs in a forked child that is killed at
the guard, so a hanging row fails instead of hanging the suite.
"""

# pylint: disable=redefined-outer-name,protected-access

import asyncio
import hashlib
import multiprocessing
import tracemalloc
from ftplib import FTP
from unittest.mock import patch

import pytest

from fake_servers import (  # pylint: disable=import-error
    HUGE_SIZE,
    OK_BODY,
    FakeFtpServer,
    FakeHttpServer,
)
from il_supermarket_scarper.engines.engine import Engine
from il_supermarket_scarper.utils.network.connection import (
    fetch_file_from_ftp_to_memory,
)

CONN = "il_supermarket_scarper.utils.network.connection"

# ------------------------------------------------------------------ budgets
# Settings the contract asks for (#256). Today's code ignores them; the
# rows that depend on them are the xfail ones below.
READ_TIMEOUT_SECONDS = 1
DOWNLOAD_DEADLINE_SECONDS = 3
DOWNLOAD_TOTAL_SECONDS = 10
# How long a row may run before it counts as hung.
GUARD_SECONDS = DOWNLOAD_TOTAL_SECONDS + 5
# A huge file may use at most this much memory while downloading (#260).
MEMORY_BOUND_BYTES = 16 * 1024 * 1024

# --------------------------------------------------------------- known gaps
NO_WHOLE_FILE_DEADLINE = "#256: no whole-file deadline, a trickling transfer never ends"
NO_TOTAL_RETRY_CAP = "#256: retries are capped in count, not in total time"
RETRIES_PERMANENT_ERROR = (
    "#259: a permanent HTTP error is asked for again through the wget fallback"
)
WHOLE_FILE_IN_MEMORY = "#260: the whole file is held in memory"

KNOWN_GAPS = {
    ("http", "trickle"): NO_WHOLE_FILE_DEADLINE,
    ("ftp", "trickle"): NO_WHOLE_FILE_DEADLINE,
    ("http", "stall"): NO_TOTAL_RETRY_CAP,
    ("http", "reset"): NO_TOTAL_RETRY_CAP,
    ("ftp", "stall"): NO_TOTAL_RETRY_CAP,
    ("ftp", "reset"): NO_TOTAL_RETRY_CAP,
    ("ftp", "transient"): NO_TOTAL_RETRY_CAP,
    ("http", "missing"): RETRIES_PERMANENT_ERROR,
    ("http", "forbidden"): RETRIES_PERMANENT_ERROR,
    ("http", "huge"): WHOLE_FILE_IN_MEMORY,
    ("ftp", "huge"): WHOLE_FILE_IN_MEMORY,
}

# What each behavior must end in.
EXPECTED = {
    "ok": "content",
    "huge": "content_in_bounded_memory",
    "stall": "error",
    "trickle": "error",
    "reset": "error",
    "transient": "error",
    "missing": "error_once",
    "forbidden": "error_once",
}

# FTP has no "forbidden" (refusals come at login, and 530 is retried on
# purpose: Cerberus answers 530 under load, see #215).
ROWS = [("http", b) for b in EXPECTED] + [
    ("ftp", b) for b in EXPECTED if b != "forbidden"
]


def _row(path, behavior):
    marks = []
    if (path, behavior) in KNOWN_GAPS:
        marks.append(pytest.mark.xfail(strict=True, reason=KNOWN_GAPS[path, behavior]))
    return pytest.param(path, behavior, marks=marks, id=f"{path}-{behavior}")


# ------------------------------------------------------------ download paths


class _HttpEngine:  # pylint: disable=too-few-public-methods
    """The HTTP download path every web engine shares: requests, then wget."""

    retrieve_file_to_memory = Engine.retrieve_file_to_memory
    _wget_file_to_memory = Engine._wget_file_to_memory
    _download_file_content = Engine._download_file_content


def _download_http(http_server, _ftp_server, behavior):
    return asyncio.run(
        _HttpEngine()._download_file_content(
            http_server.url(behavior), timeout=READ_TIMEOUT_SECONDS
        )
    )


def _download_ftp(_http_server, ftp_server, behavior):
    def plain_ftp(_host, user, password, timeout):
        ftp = FTP()
        ftp.connect("127.0.0.1", ftp_server.port, timeout=timeout)
        ftp.login(user, password)
        return ftp

    with patch(f"{CONN}._open_ftp_tls", plain_ftp):
        return asyncio.run(
            fetch_file_from_ftp_to_memory(
                "ftp.example",
                "user",
                "",
                "/",
                f"{behavior}.gz",
                READ_TIMEOUT_SECONDS,
            )
        )


DOWNLOADS = {"http": _download_http, "ftp": _download_ftp}


def _child(download, http_server, ftp_server, behavior, pipe):
    """Run one download and report what happened (in a forked child)."""
    tracemalloc.start()
    try:
        content = download(http_server, ftp_server, behavior)
        _, peak = tracemalloc.get_traced_memory()
        pipe.send(("content", len(content), hashlib.sha256(content).hexdigest(), peak))
    except BaseException as error:  # pylint: disable=broad-exception-caught
        pipe.send(("error", type(error).__name__, str(error)[:200], None))
    finally:
        pipe.close()


def _run_guarded(download, http_server, ftp_server, behavior):
    """Run a download in a child; ('hung', ...) if it outlives the guard."""
    context = multiprocessing.get_context("fork")
    receive, send = context.Pipe(duplex=False)
    child = context.Process(
        target=_child, args=(download, http_server, ftp_server, behavior, send)
    )
    child.start()
    send.close()
    outcome = None
    if receive.poll(GUARD_SECONDS):
        outcome = receive.recv()
    child.join(1)
    if child.is_alive():
        child.kill()
        child.join()
    return outcome or ("hung", None, None, None)


# ----------------------------------------------------------------- fixtures


@pytest.fixture
def servers(monkeypatch):
    """Both fake servers, with the contract's download budgets in the env."""
    monkeypatch.setenv(
        "SCRAPER_DOWNLOAD_DEADLINE_SECONDS", str(DOWNLOAD_DEADLINE_SECONDS)
    )
    monkeypatch.setenv("SCRAPER_DOWNLOAD_TOTAL_SECONDS", str(DOWNLOAD_TOTAL_SECONDS))
    http_server = FakeHttpServer().start()
    ftp_server = FakeFtpServer().start()
    yield http_server, ftp_server
    http_server.stop()
    ftp_server.stop()


# ---------------------------------------------------------------- the test


@pytest.mark.parametrize("path,behavior", [_row(p, b) for p, b in ROWS])
def test_download_path_honours_the_resilience_contract(servers, path, behavior):
    """One download path x one server behavior -> the contract's outcome."""
    http_server, ftp_server = servers
    kind, first, second, peak = _run_guarded(
        DOWNLOADS[path], http_server, ftp_server, behavior
    )
    asked = (http_server if path == "http" else ftp_server).requests[behavior]

    assert kind != "hung", (
        f"{path} download of a '{behavior}' file was still running after "
        f"{GUARD_SECONDS} s"
    )

    expected = EXPECTED[behavior]
    if expected == "content":
        assert kind == "content", f"expected the file, got {first}: {second}"
        assert first == len(OK_BODY)
        assert second == hashlib.sha256(OK_BODY).hexdigest()
    elif expected == "content_in_bounded_memory":
        assert kind == "content", f"expected the file, got {first}: {second}"
        assert first == HUGE_SIZE
        assert (
            peak < MEMORY_BOUND_BYTES
        ), f"downloading {HUGE_SIZE >> 20} MB used {peak >> 20} MB of memory"
    else:
        assert kind == "error", f"a '{behavior}' file must fail, got {kind}"
        if expected == "error_once":
            assert asked == 1, f"a '{behavior}' file was asked for {asked} times"
