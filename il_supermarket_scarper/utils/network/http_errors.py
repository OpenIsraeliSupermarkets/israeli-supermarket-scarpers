"""HTTP answers a retry can't change (#259).

A file that is gone (404/410), refused (401/403) or asked for wrongly (400)
gets the same answer on the next try. Asking again, or asking wget for the
same URL, only costs time. See .cursor/rules/scraper-resilience-contract.mdc,
characteristic 4.
"""

import requests

# For a file download: requests, then the wget fallback, would get the
# same answer. wget's own User-Agent doesn't get past a WAF either.
PERMANENT_DOWNLOAD_STATUSES = frozenset({400, 401, 403, 404, 410})

# For a listing/session request only "gone" is permanent: a 403 there can be
# a WAF rate limit that clears, so it keeps today's retries.
PERMANENT_SESSION_STATUSES = frozenset({404, 410})


class PermanentHttpError(Exception):
    """The server answered with a status a retry can't change."""

    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


def status_code_of(error):
    """The HTTP status an error carries, or None."""
    if isinstance(error, PermanentHttpError):
        return error.status_code
    response = getattr(error, "response", None)
    if isinstance(error, requests.HTTPError) and response is not None:
        return response.status_code
    return None


def is_permanent_download_error(error):
    """True when downloading the same URL again can't succeed."""
    return isinstance(error, PermanentHttpError) or (
        status_code_of(error) in PERMANENT_DOWNLOAD_STATUSES
    )
