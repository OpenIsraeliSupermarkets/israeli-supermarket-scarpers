"""Which errors mean "the chain's side is down for a moment" (#270).

A chain's server sometimes stops answering for a short while: laibcatalog.co.il
stalls for about 4 minutes at the top of every hour while it publishes, and the
binaprojects sites drop connections in bursts. Such an error is temporary: the
same request will work a few minutes later.

What the engine does with one (Engine.call_with_patience):

1. The normal attempt, with the normal timeout.
2. A temporary error: one more attempt, with a longer timeout. A reason in
   ``NO_PATIENT_RETRY`` (a refused FTP login) skips this attempt.
3. Still failing: the chain stops for this iteration, recorded as failed with
   the estimated reason (``temporary:<reason>``). The next scrape() call is the
   retry. Nothing waits for minutes inside the run.

Engine.temporary_reason() decides. Its default is
``default_temporary_reason`` below. An engine or scraper overrides it for a
pattern of its own host, and calls super() for the shared ones. See
.cursor/rules/scraper-temporary-errors.mdc.
"""

import asyncio
import datetime
import os
import socket
from dataclasses import dataclass, field
from ftplib import error_perm, error_temp
from http.client import RemoteDisconnected
from typing import Iterator, Optional

import pytz
import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from il_supermarket_scarper.utils.network.connection import FtpFileMissingError
from il_supermarket_scarper.utils.network.http_errors import (
    PERMANENT_DOWNLOAD_STATUSES,
    PERMANENT_SESSION_STATUSES,
    PermanentHttpError,
    status_code_of,
)

# The step that failed
LISTING = "listing"
DOWNLOAD = "download"

# The estimated reasons, as they appear in the status (temporary:<reason>)
HOST_STALLED = "host_stalled"  # no answer in time
CONNECTION_RESET = "connection_reset"  # the server dropped the connection
SERVER_ERROR = "server_error"  # HTTP 5xx
THROTTLED = "throttled"  # HTTP 429, or 403 on a listing (a WAF rate limit)
SERVER_BUSY = "server_busy"  # FTP 4xx reply (Cerberus 426, 451)
PUBLISHING_WINDOW = "publishing_window"  # host stalls while it publishes
AUTH_REJECTED = "auth_rejected"  # FTP 530 on a listing: the login was refused
UNKNOWN = "unknown"  # a listing failed and we don't know why

# Reasons that skip the longer retry: asking again a minute later gets the
# same answer, so the next scrape() call is the only retry (#284)
NO_PATIENT_RETRY = frozenset({AUTH_REJECTED})

# The prefix of a stop reason that comes from a temporary error
TEMPORARY_PREFIX = "temporary:"

# The retry waits this many times the normal timeout (30 s -> 60 s)
DEFAULT_PATIENCE_FACTOR = 2.0


@dataclass(frozen=True)
class ErrorContext:
    """Where and when an error happened: the same error can mean different
    things on a listing and on a file, or at a different time of day."""

    step: str  # LISTING or DOWNLOAD
    at: datetime.datetime = field(
        default_factory=lambda: datetime.datetime.now(pytz.timezone("Asia/Jerusalem"))
    )


class ChainTemporarilyDown(Exception):
    """A temporary error that the longer retry didn't fix.

    The chain stops for this iteration with ``reason``; the next scrape()
    call tries again.
    """

    def __init__(self, reason: str, where: str):
        super().__init__(f"{where}: still failing after a longer retry ({reason})")
        self.reason = reason


def patience_factor() -> float:
    """How many times the normal timeout the one retry waits."""
    try:
        value = float(os.environ.get("SCRAPER_PATIENCE_FACTOR", ""))
    except ValueError:
        return DEFAULT_PATIENCE_FACTOR
    return value if value > 1 else DEFAULT_PATIENCE_FACTOR


def _chain(error) -> Iterator[BaseException]:
    """The error and every error it was raised from or while handling."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def _is_about_the_file(error, step) -> bool:
    """True when the answer is about the thing asked for, not the server:
    asking again gets the same answer."""
    if isinstance(error, (FtpFileMissingError, PermanentHttpError)):
        return True
    permanent = (
        PERMANENT_DOWNLOAD_STATUSES if step == DOWNLOAD else PERMANENT_SESSION_STATUSES
    )
    return status_code_of(error) in permanent


def _is_login_refused(error) -> bool:
    """True for an FTP 530 reply: the server refused the login (wrong or
    changed password, disabled user, or too many logins at once)."""
    return isinstance(error, error_perm) and str(error).strip().startswith("530")


def _ftp_login_reason(error, step) -> Optional[str]:
    """AUTH_REJECTED when the FTP server refused the login on a listing
    (#284), or None."""
    if step == LISTING and _is_login_refused(error):
        return AUTH_REJECTED
    return None


def _shared_reason(error, step) -> Optional[str]:
    """The reason one error in the chain gives, or None if it gives none."""
    # The server didn't answer in time
    if isinstance(
        error,
        (
            requests.Timeout,
            ReadTimeoutError,
            socket.timeout,
            TimeoutError,
            asyncio.TimeoutError,
        ),
    ):
        return HOST_STALLED
    # The server dropped the connection
    if isinstance(
        error,
        (
            RemoteDisconnected,
            ConnectionResetError,
            ProtocolError,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ),
    ):
        return CONNECTION_RESET
    # The FTP server said "try again later" (4xx reply)
    if isinstance(error, error_temp):
        return SERVER_BUSY
    # The HTTP server said "too many requests" or "I'm in trouble"
    status = status_code_of(error)
    if status == 429 or (status == 403 and step == LISTING):
        return THROTTLED
    if status is not None and status >= 500:
        return SERVER_ERROR
    return None


def default_temporary_reason(error, context: ErrorContext) -> Optional[str]:
    """The estimated reason when ``error`` is temporary, or None when it isn't.

    These hold for every host. Engine.temporary_reason() starts from them.
    """
    errors = list(_chain(error))

    # Step 1: an answer about the file (gone, refused) is not temporary
    if any(_is_about_the_file(e, context.step) for e in errors):
        return None

    # Step 2: timeouts, resets, 5xx, 429, FTP 4xx and a refused FTP login
    # on a listing are temporary
    for e in errors:
        reason = _shared_reason(e, context.step) or _ftp_login_reason(e, context.step)
        if reason:
            return reason

    # Step 3: an unknown error on a listing still counts as temporary.
    # Ending the chain early costs one iteration; reading it as "no files"
    # silently loses the chain's files.
    if context.step == LISTING:
        return UNKNOWN
    return None
