"""Tests that batched status writes lose nothing when a run ends or stops."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from il_supermarket_scarper import scrapper_runner
from il_supermarket_scarper.scrappers.good_pharm import GoodPharm
from il_supermarket_scarper.utils import DiskFileOutput, FileEntry
from il_supermarket_scarper.utils.databases import (
    JsonDataBase,
    create_status_database_for_scraper,
)
from il_supermarket_scarper.utils.databases.json_file import SCRAPER_BATCH_SIZE
from il_supermarket_scarper.utils.scraping import scraper_status
from il_supermarket_scarper.utils.scraping.scraper_status import ScraperStatus

EVENTS = "events"

# a pool worker that records one file, then runs until the pool ends it
WORKER = """
import asyncio, os, signal, sys, time
from multiprocessing import Pool
from il_supermarket_scarper import scrapper_runner
from il_supermarket_scarper.utils.databases import JsonDataBase


async def endless(_chain, status_database):
    status_database.insert_document("events", {"file_name": "a"})
    marker = os.path.join(status_database.base_path, "ready")
    with open(marker + ".tmp", "w") as file:
        file.write(str(os.getpid()))
    os.replace(marker + ".tmp", marker)
    await asyncio.sleep(600)


scrapper_runner._scrape_one = endless

if __name__ == "__main__":
    database = JsonDataBase("chain", sys.argv[1], batch_size=100)
    marker = os.path.join(sys.argv[1], "ready")
    pool = Pool(1)
    pool.starmap_async(
        scrapper_runner.scrape_one_wrap,
        [("GOOD_PHARM", {"status_database": database})],
    )
    while not os.path.exists(marker):
        time.sleep(0.05)
    ENDING
    time.sleep(0.5)
    pool.terminate()
    pool.join()
"""


def _on_disk(database, collection=EVENTS):
    """Names in the file itself, without asking the database to write first."""
    path = os.path.join(database.base_path, database.database_file)
    with open(path, encoding="utf-8") as file:
        return [doc.get("file_name") for doc in json.load(file).get(collection, [])]


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.base = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _database(self, batch_size=3, flush_after=3600):
        return JsonDataBase(
            "chain", self.base, batch_size=batch_size, flush_after=flush_after
        )

    @staticmethod
    def _insert(database, *names, collection=EVENTS):
        for name in names:
            database.insert_document(collection, {"file_name": name})


class TestBatchedWrites(_Base):
    """When held documents reach the file."""

    def test_written_once_per_full_batch(self):
        """Inserts are held until the batch is full."""
        database = self._database()
        self._insert(database, "a", "b")
        self.assertEqual(_on_disk(database), [])
        self._insert(database, "c", "d")
        self.assertEqual(_on_disk(database), ["a", "b", "c"])

    def test_batch_counts_all_collections_and_writes_them_together(self):
        """Verified rows and events go out in the same write."""
        database = self._database()
        self._insert(database, "a", "b")
        self._insert(database, "v", collection="verified_downloads")
        self.assertEqual(_on_disk(database), ["a", "b"])
        self.assertEqual(_on_disk(database, "verified_downloads"), ["v"])

    def test_old_documents_are_written_with_the_next_insert(self):
        """A slow run does not wait for a full batch."""
        database = self._database(batch_size=100, flush_after=30)
        with mock.patch("time.monotonic", return_value=1000.0):
            self._insert(database, "a")
        self.assertEqual(_on_disk(database), [])
        with mock.patch("time.monotonic", return_value=1031.0):
            self._insert(database, "b")
        self.assertEqual(_on_disk(database), ["a", "b"])

    def test_reads_see_held_documents(self):
        """A read writes first, so it never misses an insert."""
        database = self._database(batch_size=100)
        self._insert(database, "a")
        self.assertEqual(len(database.list_documents(EVENTS)), 1)
        self.assertEqual(_on_disk(database), ["a"])

    def test_bulk_insert_keeps_order(self):
        """insert_documents writes held documents before its own."""
        database = self._database(batch_size=100)
        self._insert(database, "a")
        database.insert_documents(EVENTS, [{"file_name": "b"}])
        self.assertEqual(_on_disk(database), ["a", "b"])

    def test_failed_write_keeps_documents_for_the_next_one(self):
        """A write error does not drop the batch."""
        database = self._database(batch_size=100)
        self._insert(database, "a")
        with mock.patch.object(
            JsonDataBase, "_write_database", side_effect=OSError("disk full")
        ):
            with self.assertRaises(OSError):
                database.flush()
        database.flush()
        self.assertEqual(_on_disk(database), ["a"])


class TestScraperStatusBatching(_Base):
    """The scraper's own databases batch, and write at the edges of a run."""

    def test_scraper_databases_are_batched(self):
        """Both ways a scraper gets a JSON database."""
        status = ScraperStatus("chain", status_path=self.base)
        configured = create_status_database_for_scraper(
            "GOOD_PHARM", {"database_type": "json", "base_path": self.base}
        )
        self.assertEqual(status.database.batch_size, SCRAPER_BATCH_SIZE)
        self.assertEqual(configured.batch_size, SCRAPER_BATCH_SIZE)

    def test_start_and_completion_are_written_at_once(self):
        """A run shows up when it starts and is complete when it ends."""
        status = ScraperStatus("chain", status_path=self.base)
        status.on_scraping_start(limit=None)
        self.assertEqual(len(_on_disk(status.database, "global_status")), 1)
        status.register_saw_file("a", "http://x/a", 1)
        status.register_collected_file("a")
        self.assertEqual(_on_disk(status.database), [])
        status.on_scrape_completed(self.base)
        self.assertEqual(_on_disk(status.database), ["a", "a"])
        self.assertEqual(len(_on_disk(status.database, "global_status")), 2)


class TestFlushWhenARunFails(_Base):
    """Held records are written in ``finally``."""

    def test_completion_writes_even_if_it_fails(self):
        """An error while reporting completion does not strand the batch."""
        status = ScraperStatus("chain", status_path=self.base)
        status.register_saw_file("a", "http://x/a", 1)
        with mock.patch.object(
            scraper_status, "log_folder_details", side_effect=OSError("gone")
        ):
            with self.assertRaises(OSError):
                status.on_scrape_completed(self.base)
        self.assertEqual(_on_disk(status.database), ["a"])

    def test_runner_writes_when_the_run_raises(self):
        """A run that dies with an error still writes what it recorded."""
        database = self._database(batch_size=100)

        async def failing(_chain, status_database):
            self._insert(status_database, "a")
            raise RuntimeError("boom")

        with mock.patch.object(scrapper_runner, "_scrape_one", failing):
            with self.assertRaises(RuntimeError):
                scrapper_runner.scrape_one_wrap(
                    "GOOD_PHARM", {"status_database": database}
                )
        self.assertEqual(_on_disk(database), ["a"])


@unittest.skipIf(os.name == "nt", "terminate does not send a signal on Windows")
class TestFlushOnTerminate(_Base):
    """``MainScrapperRunner.shutdown`` ends its workers with ``Pool.terminate``."""

    def _end_worker(self, ending):
        script = os.path.join(self.base, "run.py")
        with open(script, "w", encoding="utf-8") as file:
            file.write(WORKER.replace("ENDING", ending))
        subprocess.run(
            [sys.executable, script, self.base],
            check=True,
            timeout=60,
            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        )
        return _on_disk(JsonDataBase("chain", self.base))

    def test_terminated_pool_writes_held_records(self):
        """The records survive, and terminate does not hang."""
        self.assertEqual(self._end_worker("pass"), ["a"])

    def test_killed_worker_loses_held_records(self):
        """The limit of what ``finally`` can do."""
        ending = "os.kill(int(open(marker).read()), signal.SIGKILL)"
        self.assertEqual(self._end_worker(ending), [])


class TestListingFlush(unittest.IsolatedAsyncioTestCase):
    """Listing without scraping also writes what it saw."""

    async def _saw(self, consume):
        with tempfile.TemporaryDirectory() as tmp:
            scraper = GoodPharm(
                file_output=DiskFileOutput(storage_path=os.path.join(tmp, "files"))
            )

            async def site():
                for name in ("a", "b", "c"):
                    yield FileEntry(name=name, url=f"http://x/{name}", size=1)

            listing = scraper.register_all_saw_files_on_site(site())
            await consume(listing)
            return _on_disk(scraper.status.database)

    async def test_finished_listing(self):
        """Every listed file is on disk once the listing ends."""

        async def consume(listing):
            async for _ in listing:
                pass

        self.assertEqual(await self._saw(consume), ["a", "b", "c"])

    async def test_closed_listing(self):
        """A listing stopped early writes what it had seen."""

        async def consume(listing):
            await anext(listing)
            await listing.aclose()

        self.assertEqual(await self._saw(consume), ["a"])


if __name__ == "__main__":
    unittest.main()
