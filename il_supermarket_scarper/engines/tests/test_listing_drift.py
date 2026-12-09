"""Tests that a changed listing protocol fails loudly (#268).

Each engine family gets two cases: the current format lists files, and a
drifted page raises ListingFormatError, logs LISTING_FORMAT_DRIFT and makes the
scrape end with completed_successfully=False.
"""

import tempfile
import unittest
from unittest.mock import MagicMock, patch

from il_supermarket_scarper.engines.listing_check import (
    DRIFT_MARKER,
    ListingFormatError,
    check_listing,
    expect_rows,
)
from il_supermarket_scarper.engines.web import WebBase
from il_supermarket_scarper.scrappers.victory import VictoryNewSource
from il_supermarket_scarper.utils import (
    DiskFileOutput,
    DumpFolderNames,
    FileEntry,
    ScrapingResult,
)

PRICE_NAME = "PriceFull7290027600007-001-202612080000.xml"


def _entry(name):
    """One listed file with the given name."""
    return FileEntry(name=name, url=f"http://x/{name}", size=1)


# ---------------------------------------------------------------- the checks
class TestListingChecks(unittest.TestCase):
    """The three step checks on their own."""

    def test_rows_must_be_a_list(self):
        """An object, a string or None is not a list of rows."""
        for page in ({"data": []}, "<html/>", b"", None, 3):
            with self.subTest(page=page):
                with self.assertRaises(ListingFormatError):
                    expect_rows(page, "listing")

    def test_rows_list_and_empty_page_pass(self):
        """A list (also an empty one: nothing published today) is fine."""
        self.assertEqual(expect_rows([1, 2], "listing"), [1, 2])
        self.assertEqual(expect_rows((), "listing"), [])

    def test_rows_that_become_no_file_is_drift(self):
        """Rows on the page but none read as a file: the row format changed."""
        with self.assertRaises(ListingFormatError):
            check_listing(3, [], "listing")

    def test_some_rows_not_files_is_a_warning(self):
        """Some rows failing is a warning, not drift."""
        entries = [_entry(PRICE_NAME)]
        self.assertEqual(check_listing(2, entries, "listing"), entries)

    def test_no_known_file_name_is_drift(self):
        """No listed name is a law file type: the naming scheme changed."""
        with self.assertRaisesRegex(ListingFormatError, "known file type"):
            check_listing(2, [_entry("a.xml"), _entry("b.pdf")], "listing")

    def test_some_unknown_names_is_a_warning(self):
        """One odd name next to known ones is a warning, not drift."""
        entries = [_entry(PRICE_NAME), _entry("readme.txt")]
        self.assertEqual(check_listing(2, entries, "listing"), entries)


# ---------------------------------------------------------------- WebBase
class _OnePageWeb(WebBase):
    """WebBase with one listing URL whose JSON page the test sets."""

    def __init__(self, storage_path, page):
        super().__init__(
            chain=DumpFolderNames.SHUFERSAL,
            chain_id="test",
            url="https://example.test/",
            max_threads=1,
            file_output=DiskFileOutput(storage_path=storage_path),
        )
        self.page = page

    async def get_request_url(
        self, files_types=None, store_id=None, when_date=None
    ):  # pylint: disable=unused-argument
        yield {"url": "https://example.test/list", "method": "GET"}

    async def session_with_cookies_by_chain(
        self, **request
    ):  # pylint: disable=arguments-differ,unused-argument
        return self.page

    def get_data_from_page(self, req_res):
        """The current protocol: a JSON list of {"name": ...} rows."""
        if not isinstance(req_res, list):
            raise ValueError(f"expected a list, got {type(req_res).__name__}")
        return req_res

    async def extract_task_from_entry(self, all_trs):
        for row in all_trs:
            if isinstance(row, dict) and "name" in row:
                yield _entry(row["name"])


async def _pretend_download(file_details):
    """A download that succeeds without touching the network."""
    return ScrapingResult(
        file_entry=file_details,
        downloaded=True,
        save_decision=None,
        extract_succefully=True,
    )


async def _listed_names(scraper):
    """Names the scraper lists (listing errors are logged, not raised)."""
    return [entry.name async for entry in scraper.generate_all_files()]


class TestWebBaseDrift(unittest.IsolatedAsyncioTestCase):
    """WebBase, Bina, Matrix, PublishPrice and the web scrapers share this."""

    async def test_current_format_lists_files(self):
        """The format we expect lists its files and reports no drift."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _OnePageWeb(tmp, [{"name": PRICE_NAME}])
            self.assertEqual(await _listed_names(scraper), [PRICE_NAME])
            self.assertEqual(scraper.listing_drift, [])

    async def test_empty_page_is_not_drift(self):
        """A chain may publish nothing: an empty list is not drift."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _OnePageWeb(tmp, [])
            self.assertEqual(await _listed_names(scraper), [])
            self.assertEqual(scraper.listing_drift, [])

    async def test_drifted_pages_are_reported(self):
        """#266's {"data": [...]}, renamed row keys, renamed files: all drift."""
        drifted_pages = {
            "list wrapped in an object": {"data": [{"name": PRICE_NAME}]},
            "row key renamed": [{"fileName": PRICE_NAME}],
            "file names changed": [{"name": "catalog_2026_12_08.xml"}],
        }
        for label, page in drifted_pages.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                scraper = _OnePageWeb(tmp, page)
                with self.assertLogs("Logger", level="ERROR") as logs:
                    self.assertEqual(await _listed_names(scraper), [])
                self.assertEqual(len(scraper.listing_drift), 1)
                self.assertTrue(any(DRIFT_MARKER in line for line in logs.output))

    async def test_drift_fails_the_scrape(self):
        """A scrape with a drifted listing ends with completed_successfully=False."""
        cases = {"current format": ([{"name": PRICE_NAME}], True)}
        cases["drifted"] = ({"data": [{"name": PRICE_NAME}]}, False)
        for label, (page, expected) in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                scraper = _OnePageWeb(tmp, page)
                # Don't download: only the listing matters here
                scraper.process_file = _pretend_download
                with patch.object(scraper.status, "on_scrape_completed") as done:
                    async for _ in scraper.scrape():
                        pass
                self.assertEqual(
                    done.call_args.kwargs["completed_successfully"], expected
                )


# ------------------------------------------------------- ApiWebEngine (laibcatalog)
def _api_response(body):
    """A requests-like response whose .json() returns ``body``."""
    response = MagicMock()
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


async def _one_branch(chain_id):  # pylint: disable=unused-argument
    """getbranches answering with one branch."""
    return [{"branch": 1}]


class TestApiWebDrift(unittest.IsolatedAsyncioTestCase):
    """ApiWebEngine scrapers (laibcatalog: Victory new source and others)."""

    async def _names(self, tmp, body):
        scraper = VictoryNewSource(file_output=DiskFileOutput(storage_path=tmp))
        scraper.get_branches = _one_branch
        scraper.session.get = MagicMock(return_value=_api_response(body))
        names = [
            entry.name
            async for entry in scraper._stream_api_file_entries()  # pylint: disable=protected-access
        ]
        return scraper, names

    async def test_current_format_lists_files(self):
        """getfiles' list of {"fileName": ...} lists files, no drift."""
        body = [{"fileName": PRICE_NAME + ".gz", "fileSize": "1 KB"}]
        with tempfile.TemporaryDirectory() as tmp:
            scraper, names = await self._names(tmp, body)
            self.assertTrue(names)
            self.assertEqual(scraper.listing_drift, [])

    async def test_wrapped_list_is_drift(self):
        """{"data": [...]} instead of a list is drift (it used to be [dict])."""
        body = {"data": [{"fileName": PRICE_NAME, "fileSize": "1 KB"}]}
        with tempfile.TemporaryDirectory() as tmp:
            scraper, names = await self._names(tmp, body)
            self.assertEqual(names, [])
            # One drift per listing request (Victory lists two chain ids)
            self.assertTrue(scraper.listing_drift)

    async def test_not_json_is_drift(self):
        """A body that isn't JSON (e.g. an HTML error page) is drift."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = VictoryNewSource(file_output=DiskFileOutput(storage_path=tmp))
            scraper.get_branches = _one_branch
            response = _api_response(None)
            response.json.side_effect = ValueError("Expecting value")
            scraper.session.get = MagicMock(return_value=response)
            names = [
                entry.name
                async for entry in scraper._stream_api_file_entries()  # pylint: disable=protected-access
            ]
            self.assertEqual(names, [])
            # One drift per listing request (Victory lists two chain ids)
            self.assertTrue(scraper.listing_drift)


if __name__ == "__main__":
    unittest.main()
