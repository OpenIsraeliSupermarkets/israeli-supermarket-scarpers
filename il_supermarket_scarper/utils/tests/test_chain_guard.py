"""Per-chain time budget and circuit breaker (#258).

Runs Engine._scrape with the real HTTP download path against the
misbehaving servers in fake_servers.py.
"""

# pylint: disable=protected-access,redefined-outer-name

import asyncio
import socket
import tempfile
import time
from ftplib import error_temp

import pytest
import requests

from fake_servers import FakeHttpServer  # pylint: disable=import-error
from il_supermarket_scarper.engines.engine import Engine
from il_supermarket_scarper.utils import DiskFileOutput, DumpFolderNames, FileEntry
from il_supermarket_scarper.utils.network.connection import FtpFileMissingError
from il_supermarket_scarper.utils.network.download_budget import (
    DownloadDeadlineExceeded,
)
from il_supermarket_scarper.utils.network.http_errors import PermanentHttpError
from il_supermarket_scarper.utils.scraping.chain_guard import (
    BUDGET_EXCEEDED,
    CIRCUIT_OPEN,
    ChainGuard,
    is_network_failure,
)
from il_supermarket_scarper.utils.scraping.state import FilterState


def _http_error(status):
    return requests.HTTPError(
        str(status), response=type("R", (), {"status_code": status})()
    )


# ------------------------------------------------------------ classification


@pytest.mark.parametrize(
    "error",
    [
        socket.timeout("timed out"),
        DownloadDeadlineExceeded("deadline"),
        ConnectionResetError(),
        requests.exceptions.ChunkedEncodingError(),
        _http_error(503),
        _http_error(429),
        error_temp("451 aborted"),
    ],
)
def test_server_trouble_counts_for_the_breaker(error):
    """Timeouts, resets, 5xx/429 and FTP 4xx say the server is in trouble."""
    assert is_network_failure(error)


@pytest.mark.parametrize(
    "error",
    [
        FtpFileMissingError("550"),
        PermanentHttpError("gone", 404),
        _http_error(404),
        ValueError("extract failed"),
    ],
)
def test_file_problems_do_not_count(error):
    """A missing or refused file, or a bad file, is not about the server."""
    assert not is_network_failure(error)


def test_wget_failure_after_a_server_error_counts():
    """The wget fallback's error carries the requests 503 it followed."""
    try:
        try:
            raise _http_error(503)
        except requests.HTTPError:
            raise FileNotFoundError("wget failed")  # pylint: disable=raise-missing-from
    except FileNotFoundError as error:
        assert is_network_failure(error)


def test_a_success_resets_the_count(monkeypatch):
    """Only failures in a row open the breaker."""
    monkeypatch.setenv("SCRAPER_BREAKER_FAILURES", "2")
    guard = ChainGuard("chain")
    for _ in range(5):
        guard.record(downloaded=False, network_failure=True)
        guard.record(downloaded=True, network_failure=False)
    assert guard.stop_reason() is None
    guard.record(downloaded=False, network_failure=True)
    guard.record(downloaded=False, network_failure=True)
    assert guard.stop_reason() == CIRCUIT_OPEN


# -------------------------------------------------------- engine, end to end


class _Chain(Engine):
    """An engine listing ``count`` files of one fake-server behavior."""

    def __init__(self, storage, server, behaviors, max_threads=1):
        super().__init__(
            chain=DumpFolderNames.SHUFERSAL,
            chain_id="test",
            max_threads=max_threads,
            file_output=DiskFileOutput(storage_path=storage),
        )
        self.server = server
        self.behaviors = behaviors

    async def collect_files_details_from_site(
        self, state, *args, **kwargs
    ):  # pylint: disable=unused-argument,arguments-differ
        for index, behavior in enumerate(self.behaviors):
            yield FileEntry(
                name=f"{behavior}-{index}.xml",
                url=f"{self.server.base_url}/{behavior}.xml?n={index}",
                size=1,
            )

    async def process_file(self, file_details):
        return await self.save_and_extract(file_details)


async def _scrape(chain):
    return [result async for result in chain._scrape(FilterState())]


@pytest.fixture
def server(monkeypatch):
    """A fake HTTP server, with short download limits."""
    monkeypatch.setenv("SCRAPER_DOWNLOAD_DEADLINE_SECONDS", "30")
    monkeypatch.setenv("SCRAPER_DOWNLOAD_TOTAL_SECONDS", "60")
    http_server = FakeHttpServer().start()
    yield http_server
    http_server.stop()


def test_breaker_stops_a_failing_chain_and_the_other_chain_goes_on(server, monkeypatch):
    """3 server errors in a row: the rest of that chain isn't attempted."""
    monkeypatch.setenv("SCRAPER_BREAKER_FAILURES", "3")
    with tempfile.TemporaryDirectory() as bad_dir, tempfile.TemporaryDirectory() as ok_dir:
        failing = _Chain(bad_dir, server, ["transient"] * 10)
        healthy = _Chain(ok_dir, server, ["ok"] * 4)

        async def both():
            return await asyncio.gather(_scrape(failing), _scrape(healthy))

        failing_results, healthy_results = asyncio.run(both())

    assert failing.chain_guard.stopped_reason == CIRCUIT_OPEN
    not_attempted = [r for r in failing_results if "not attempted" in (r.error or "")]
    assert len(not_attempted) == 7
    assert all(not r.downloaded for r in failing_results)
    assert all(r.extract_succefully for r in healthy_results)
    assert healthy.chain_guard.stopped_reason is None


def test_missing_files_do_not_open_the_breaker(server, monkeypatch):
    """404s are about the file: every listed file is still attempted."""
    monkeypatch.setenv("SCRAPER_BREAKER_FAILURES", "2")
    with tempfile.TemporaryDirectory() as tmp:
        chain = _Chain(tmp, server, ["missing"] * 5)
        results = asyncio.run(_scrape(chain))
    assert chain.chain_guard.stopped_reason is None
    assert server.requests["missing"] == 5
    assert not any("not attempted" in (r.error or "") for r in results)


def test_budget_cuts_off_a_slow_chain(server, monkeypatch):
    """A trickling file can't keep the chain past its time budget."""
    monkeypatch.setenv("SCRAPER_CHAIN_BUDGET_SECONDS", "2")
    with tempfile.TemporaryDirectory() as tmp:
        chain = _Chain(tmp, server, ["trickle"] * 4)
        started = time.monotonic()
        results = asyncio.run(_scrape(chain))
        elapsed = time.monotonic() - started
    assert elapsed < 8, f"took {elapsed:.1f} s with a 2 s budget"
    assert chain.chain_guard.stopped_reason == BUDGET_EXCEEDED
    errors = sorted(r.error for r in results)
    assert errors == [f"cut off: {BUDGET_EXCEEDED}"] + [
        f"not attempted: {BUDGET_EXCEEDED}"
    ] * 3
