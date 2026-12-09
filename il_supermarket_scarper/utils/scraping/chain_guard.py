"""A time budget and a circuit breaker for one chain's scrape (#258).

One misbehaving server must not hold the whole run. Each chain gets:

- a time budget (SCRAPER_CHAIN_BUDGET_SECONDS): once it is spent, the files
  still waiting are not attempted, and a download still running is cancelled;
- a circuit breaker (SCRAPER_BREAKER_FAILURES): after that many network
  failures in a row (timeouts, resets, 5xx, nothing in between that worked),
  the chain's remaining files are not attempted either.

Files that aren't attempted are recorded as failed, with the reason, so the
next run picks them up. Files already saved stay. Other chains are not
affected. See .cursor/rules/scraper-resilience-contract.mdc, 5 and 6.
"""

import os
import time
from ftplib import error_perm, error_temp
from typing import Optional

import requests

from il_supermarket_scarper.utils.core.logger import Logger
from il_supermarket_scarper.utils.network.connection import (
    FtpFileMissingError,
    exceptions as NETWORK_EXCEPTIONS,
)
from il_supermarket_scarper.utils.network.http_errors import (
    PermanentHttpError,
    is_permanent_download_error,
    status_code_of,
)

# Shufersal, the slowest chain, scraped in about 1h34m (2026-12-08).
DEFAULT_CHAIN_BUDGET_SECONDS = 3 * 60 * 60
DEFAULT_BREAKER_FAILURES = 5

BUDGET_EXCEEDED = "budget_exceeded"
CIRCUIT_OPEN = "circuit_open"


def _positive_from_env(name, default, cast):
    try:
        value = cast(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def chain_budget_seconds() -> float:
    """How long one chain's scrape may take."""
    return _positive_from_env(
        "SCRAPER_CHAIN_BUDGET_SECONDS", DEFAULT_CHAIN_BUDGET_SECONDS, float
    )


def breaker_failures() -> int:
    """Network failures in a row that open the circuit breaker."""
    return _positive_from_env("SCRAPER_BREAKER_FAILURES", DEFAULT_BREAKER_FAILURES, int)


def _chain(error):
    """The error and every error it was raised from or while handling."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def is_network_failure(error: BaseException) -> bool:
    """True for a failure that says the server is in trouble.

    Timeouts, resets, refused connections, 5xx/429 and FTP 4xx/5xx replies
    count. A file that is gone or refused (FTP 550, HTTP 4xx) doesn't: that
    is about the file, not the server, and it fails fast anyway.
    """
    errors = list(_chain(error))
    if any(
        isinstance(e, (FtpFileMissingError, PermanentHttpError))
        or is_permanent_download_error(e)
        for e in errors
    ):
        return False
    for e in errors:
        if isinstance(e, NETWORK_EXCEPTIONS + (error_temp, error_perm)):
            return True
        status = status_code_of(e)
        if isinstance(e, requests.HTTPError) and status is not None:
            if status >= 500 or status == 429:
                return True
    return False


class ChainGuard:
    """Tracks one chain's time budget and consecutive network failures."""

    def __init__(self, chain_name: str):
        self.chain_name = chain_name
        self.started = time.monotonic()
        self.budget_seconds = chain_budget_seconds()
        self.max_failures = breaker_failures()
        self.consecutive_failures = 0
        self.stopped_reason: Optional[str] = None
        self.skipped = 0

    def remaining(self) -> float:
        """Seconds left in the budget (0 when spent)."""
        return max(0.0, self.budget_seconds - (time.monotonic() - self.started))

    def stop_reason(self) -> Optional[str]:
        """Why no more files should be attempted, or None to go on."""
        if self.stopped_reason is None and self.remaining() <= 0:
            self._stop(
                BUDGET_EXCEEDED,
                f"time budget of {self.budget_seconds:.0f} s spent "
                "(SCRAPER_CHAIN_BUDGET_SECONDS)",
            )
        return self.stopped_reason

    def record(self, downloaded: bool, network_failure: bool):
        """Count one finished file toward the circuit breaker."""
        if downloaded or not network_failure:
            self.consecutive_failures = 0
            return
        self.consecutive_failures += 1
        if self.stopped_reason is None and (
            self.consecutive_failures >= self.max_failures
        ):
            self._stop(
                CIRCUIT_OPEN,
                f"{self.consecutive_failures} network failures in a row "
                "(SCRAPER_BREAKER_FAILURES)",
            )

    def not_attempted_error(self) -> str:
        """The error recorded for a file the guard didn't let through."""
        self.skipped += 1
        return f"not attempted: {self.stopped_reason}"

    def stop(self, reason: str, why: str):
        """Stop the chain for a reason found outside the guard (#270)."""
        if self.stopped_reason is None:
            self._stop(reason, why)

    def _stop(self, reason: str, why: str):
        self.stopped_reason = reason
        Logger.warning(
            f"{self.chain_name}: stopping the scrape ({reason}): {why}. "
            "Files not attempted are recorded as failed; other chains go on."
        )
