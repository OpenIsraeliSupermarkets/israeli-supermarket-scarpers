"""Download time limits (#256): settings, the budget, and the FTP give-up."""

import asyncio
import socket
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from il_supermarket_scarper.utils.network.connection import (
    fetch_file_from_ftp_to_memory,
)
from il_supermarket_scarper.utils.network.download_budget import (
    DEFAULT_DEADLINE_SECONDS,
    DEFAULT_TOTAL_SECONDS,
    DownloadBudget,
    DownloadDeadlineExceeded,
    download_deadline_seconds,
    download_total_seconds,
)

CONN = "il_supermarket_scarper.utils.network.connection"


def test_defaults_when_unset_or_invalid(monkeypatch):
    """Unset, non-numeric and non-positive values fall back to the defaults."""
    monkeypatch.delenv("SCRAPER_DOWNLOAD_DEADLINE_SECONDS", raising=False)
    monkeypatch.setenv("SCRAPER_DOWNLOAD_TOTAL_SECONDS", "soon")
    assert download_deadline_seconds() == DEFAULT_DEADLINE_SECONDS
    assert download_total_seconds() == DEFAULT_TOTAL_SECONDS
    monkeypatch.setenv("SCRAPER_DOWNLOAD_DEADLINE_SECONDS", "0")
    assert download_deadline_seconds() == DEFAULT_DEADLINE_SECONDS


def test_attempt_never_outlasts_the_total(monkeypatch):
    """One attempt gets the per-attempt deadline, capped by what is left."""
    monkeypatch.setenv("SCRAPER_DOWNLOAD_DEADLINE_SECONDS", "600")
    monkeypatch.setenv("SCRAPER_DOWNLOAD_TOTAL_SECONDS", "90")
    budget = DownloadBudget("file.gz")
    assert 0 < budget.attempt_seconds() <= 90
    assert not budget.spent()


def test_deadline_error_is_a_retryable_timeout():
    """Existing retry loops catch socket.timeout, so they retry it too."""
    assert issubclass(DownloadDeadlineExceeded, socket.timeout)


def test_ftp_gives_up_when_the_wait_would_spend_the_budget(monkeypatch):
    """With too little budget left for the backoff wait, stop retrying."""
    monkeypatch.setenv("SCRAPER_DOWNLOAD_TOTAL_SECONDS", "1")
    download = MagicMock(side_effect=socket.timeout("timed out"))
    sleep = AsyncMock()
    with patch(f"{CONN}._sync_ftp_download_to_memory", download), patch(
        f"{CONN}.asyncio.sleep", sleep
    ):
        with pytest.raises(DownloadDeadlineExceeded) as raised:
            asyncio.run(
                fetch_file_from_ftp_to_memory("ftp.example", "u", "", "/", "a.gz", 30)
            )
    assert download.call_count == 1
    sleep.assert_not_awaited()
    assert "a.gz" in str(raised.value)
    assert "SCRAPER_DOWNLOAD_TOTAL_SECONDS" in str(raised.value)


def test_ftp_attempt_gets_the_deadline_and_a_capped_read_timeout(monkeypatch):
    """Each FTP attempt is told its deadline; a read can't outlast it."""
    monkeypatch.setenv("SCRAPER_DOWNLOAD_DEADLINE_SECONDS", "5")
    download = MagicMock(return_value=b"data")
    with patch(f"{CONN}._sync_ftp_download_to_memory", download):
        assert (
            asyncio.run(
                fetch_file_from_ftp_to_memory("ftp.example", "u", "", "/", "a.gz", 30)
            )
            == b"data"
        )
    args = download.call_args.args
    assert args[-1] <= 5  # attempt deadline
    assert args[-2] <= 5  # per-read timeout, capped by it
