"""Time limits for downloading one file (#256).

Each read already has a socket timeout. That never fires when a server keeps
sending one byte at a time, and retries multiply it. So every file download
also gets:

- a deadline for one attempt (SCRAPER_DOWNLOAD_DEADLINE_SECONDS), and
- a cap on the total time of all its attempts, waits and fallbacks
  (SCRAPER_DOWNLOAD_TOTAL_SECONDS).

See .cursor/rules/scraper-resilience-contract.mdc, characteristics 2 and 3.
"""

import os
import socket
import threading
import time
from contextlib import contextmanager

from il_supermarket_scarper.utils.core.logger import Logger

# Generous defaults: the biggest files (Stop Market PromoFull, ~GBs on
# 2026-12-08) download in about a minute when the server is healthy.
DEFAULT_DEADLINE_SECONDS = 20 * 60
DEFAULT_TOTAL_SECONDS = 40 * 60


class DownloadDeadlineExceeded(socket.timeout):
    """A download ran out of time.

    A subclass of socket.timeout, so the existing retry loops treat it like
    any other timeout.
    """


def _seconds_from_env(name, default):
    """A positive number of seconds from the env, else the default."""
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def download_deadline_seconds():
    """The time limit for one attempt at one file."""
    return _seconds_from_env(
        "SCRAPER_DOWNLOAD_DEADLINE_SECONDS", DEFAULT_DEADLINE_SECONDS
    )


def download_total_seconds():
    """The time limit for all attempts at one file, waits included."""
    return _seconds_from_env("SCRAPER_DOWNLOAD_TOTAL_SECONDS", DEFAULT_TOTAL_SECONDS)


class DownloadBudget:
    """The time left to download one file, across all its attempts."""

    def __init__(self, file_name):
        self.file_name = file_name
        self.started = time.monotonic()
        self.total_seconds = download_total_seconds()

    def elapsed(self):
        """Seconds since the first attempt started."""
        return time.monotonic() - self.started

    def remaining(self):
        """Seconds left in the total budget (0 when spent)."""
        return max(0.0, self.total_seconds - self.elapsed())

    def attempt_seconds(self):
        """The deadline for the next attempt: never past the total budget."""
        return min(download_deadline_seconds(), self.remaining())

    def spent(self):
        """True when no time is left for another attempt."""
        return self.remaining() <= 0

    def exceeded(self, cause=None):
        """The error to raise when the total budget is spent."""
        message = (
            f"gave up on {self.file_name} after {self.elapsed():.0f} s: total "
            f"download budget is {self.total_seconds:.0f} s "
            "(SCRAPER_DOWNLOAD_TOTAL_SECONDS)"
        )
        if cause is not None:
            message += f"; last error: {type(cause).__name__}: {cause}"
        return DownloadDeadlineExceeded(message)


@contextmanager
def deadline_watchdog(seconds, on_expire, cancelled=None):
    """Call ``on_expire()`` from a watcher thread if the block outlives
    ``seconds``, or as soon as the ``cancelled`` Event is set (the caller gave
    up, e.g. the chain's time budget ran out: #258).

    Yields an Event that is set once the watchdog fired, so the block can tell
    "I was cut off" from an ordinary error.
    """
    fired = threading.Event()
    done = threading.Event()
    deadline = time.monotonic() + max(0.0, seconds)

    def _watch():
        while not done.is_set():
            left = deadline - time.monotonic()
            if left <= 0 or (cancelled is not None and cancelled.is_set()):
                fired.set()
                try:
                    on_expire()
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
                return
            done.wait(left if cancelled is None else min(left, 0.5))

    watcher = threading.Thread(target=_watch, daemon=True)
    watcher.start()
    try:
        yield fired
    finally:
        done.set()


def deadline_error(name, deadline_seconds, received, expected=-1):
    """Log and build the error for a download that ran past its deadline."""
    of_expected = f" of {expected}" if expected is not None and expected >= 0 else ""
    message = (
        f"download deadline of {deadline_seconds:.0f} s exceeded for {name}: "
        f"received {received}{of_expected} bytes"
    )
    Logger.warning(message)
    return DownloadDeadlineExceeded(message)


def _response_socket(response):
    """The socket a streaming requests response reads from, if reachable.

    urllib3 keeps it on the connection, except when the server will close
    the connection (HTTP/1.0, ``Connection: close``): then http.client moves
    it into the response body's file object.
    """
    raw = response.raw
    connection = getattr(raw, "_connection", None) or getattr(raw, "connection", None)
    sock = getattr(connection, "sock", None)
    if sock is None:
        body = getattr(getattr(raw, "_fp", None), "fp", None)
        sock = getattr(getattr(body, "raw", None), "_sock", None)
    return sock


def shutdown_response(response):
    """Cut a streaming response's socket so a blocked read returns at once."""
    sock = _response_socket(response)
    if sock is not None:
        sock.shutdown(socket.SHUT_RDWR)
