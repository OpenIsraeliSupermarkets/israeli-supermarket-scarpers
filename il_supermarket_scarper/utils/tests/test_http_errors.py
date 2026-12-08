"""Permanent HTTP errors fail fast (#259)."""

# pylint: disable=protected-access

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests

from il_supermarket_scarper.engines.engine import Engine
from il_supermarket_scarper.utils.network.connection import session_with_cookies
from il_supermarket_scarper.utils.network.http_errors import (
    PermanentHttpError,
    is_permanent_download_error,
    status_code_of,
)

CONN = "il_supermarket_scarper.utils.network.connection"


def _http_error(status):
    return requests.HTTPError(f"{status} error", response=MagicMock(status_code=status))


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410])
def test_client_errors_are_permanent_for_downloads(status):
    """The same URL gets the same answer on the next try."""
    assert is_permanent_download_error(_http_error(status))
    assert status_code_of(_http_error(status)) == status


@pytest.mark.parametrize(
    "error", [_http_error(429), _http_error(500), _http_error(503), TimeoutError()]
)
def test_transient_errors_are_not_permanent(error):
    """Rate limits, server errors and timeouts may clear: keep retrying."""
    assert not is_permanent_download_error(error)


class _Engine:  # pylint: disable=too-few-public-methods
    """Just the HTTP download path of Engine."""

    _download_file_content = Engine._download_file_content

    def __init__(self, error):
        self.retrieve_file_to_memory = AsyncMock(side_effect=error)
        self._wget_file_to_memory = AsyncMock(return_value=b"wget")


@pytest.mark.parametrize("status", [403, 404])
def test_download_does_not_fall_back_to_wget_on_a_permanent_error(status):
    """requests got a 4xx: wget isn't asked for the same URL."""
    engine = _Engine(_http_error(status))
    with patch(
        "il_supermarket_scarper.engines.engine.shutil.which", return_value="wget"
    ):
        with pytest.raises(requests.HTTPError):
            asyncio.run(engine._download_file_content("https://x.example/a.gz"))
    engine._wget_file_to_memory.assert_not_awaited()


def test_download_still_falls_back_to_wget_on_a_server_error():
    """A 503 may be the requests path only: wget still gets its try."""
    engine = _Engine(_http_error(503))
    with patch(
        "il_supermarket_scarper.engines.engine.shutil.which", return_value="wget"
    ):
        assert (
            asyncio.run(engine._download_file_content("https://x.example/a.gz"))
            == b"wget"
        )
    engine._wget_file_to_memory.assert_awaited_once()


def _session_returning(status):
    session = MagicMock()
    session.get.return_value = MagicMock(status_code=status, text="")
    return session


def test_session_gone_is_not_retried():
    """A listing request answered 404 raises once, without retry waits."""
    session = _session_returning(404)
    with patch(f"{CONN}.requests.Session", return_value=session), patch(
        "il_supermarket_scarper.utils.core.retry.time.sleep"
    ) as sleep:
        with pytest.raises(PermanentHttpError) as raised:
            session_with_cookies("https://x.example/list")
    assert session.get.call_count == 1
    sleep.assert_not_called()
    assert raised.value.status_code == 404


def test_session_forbidden_keeps_retrying():
    """A 403 on a listing can be a WAF rate limit: today's retries stay."""
    session = _session_returning(403)
    with patch(f"{CONN}.requests.Session", return_value=session), patch(
        "il_supermarket_scarper.utils.core.retry.time.sleep"
    ):
        with pytest.raises(ConnectionError):
            session_with_cookies("https://x.example/list")
    assert session.get.call_count == 4
