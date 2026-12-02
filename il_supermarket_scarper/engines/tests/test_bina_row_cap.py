"""Tests that Bina listings are narrowed when a response hits the row cap."""

import json
import tempfile
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from il_supermarket_scarper.engines import bina
from il_supermarket_scarper.utils import (
    DiskFileOutput,
    DumpFolderNames,
    FileTypesFilters,
)
from il_supermarket_scarper.utils.scraping.state import FilterState

CAP = 4
PREFIXES = {1: "Stores", 2: "Price", 3: "Promo", 4: "PriceFull", 5: "PromoFull"}


def _row(type_id, store, day, hour=10):
    name = f"{PREFIXES[type_id]}7290000000001-000-{store:03d}-{day:%Y%m%d}-{hour:02d}00"
    return {"type": type_id, "store": store, "day": day, "FileNm": f"{name}.GZ"}


class _FakeBina(bina.Bina):
    """Bina scraper talking to an in-memory site that caps every response."""

    def __init__(self, storage_path, rows, stores):
        super().__init__(
            chain=DumpFolderNames.GOOD_PHARM,
            chain_id="7290000000001",
            url_perfix="fake",
            file_output=DiskFileOutput(storage_path=storage_path),
        )
        self.rows = rows
        self.stores = stores
        self.queries = []

    async def session_with_cookies_by_chain(
        self, url, method="GET", body=None, timeout=15, headers=None
    ):
        response = MagicMock()
        if "Select_Store" in url:
            codes = ["0", *[str(store) for store in self.stores]]
            response.text = json.dumps([{"Kod": code, "Nm": code} for code in codes])
            return response
        query = {
            key: value[0]
            for key, value in parse_qs(
                urlparse(url).query, keep_blank_values=True
            ).items()
        }
        self.queries.append(query)
        since = None
        if query["WDate"]:
            since = datetime.strptime(query["WDate"], "%d/%m/%Y")
        matching = [
            row
            for row in self.rows
            if (since is None or row["day"] >= since)
            and query["WFileType"] in ("", "0", str(row["type"]))
            and query["WStore"] in ("", str(row["store"]))
        ]
        # without a date the newest files come first, with one the oldest
        matching.sort(key=lambda row: row["FileNm"].split("-", 3)[3])
        if since is None:
            matching.reverse()
        # the site keeps only the first rows and does not report the rest
        response.text = json.dumps(
            [
                {"FileNm": row["FileNm"], "DateFile": f"10:00 {row['day']:%d/%m/%Y}"}
                for row in matching[:CAP]
            ]
        )
        return response


@patch.object(bina, "LISTING_ROW_CAP", CAP)
class TestBinaRowCap(unittest.IsolatedAsyncioTestCase):
    """The scraper must see files the site cuts off at its row cap."""

    async def _list(self, rows, stores, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _FakeBina(tmp, rows, stores)
            names = [
                entry.name
                async for entry in scraper.collect_files_details_from_site(
                    FilterState(), **kwargs
                )
            ]
        return names, scraper.queries

    @staticmethod
    def _names(rows):
        return sorted(row["FileNm"].split(".")[0] for row in rows)

    async def test_uncapped_listing_sends_one_query(self):
        """A response below the cap is complete."""
        rows = [_row(2, 1, datetime(2026, 12, 2))]
        names, queries = await self._list(rows, [1])
        self.assertEqual(names, self._names(rows))
        self.assertEqual(len(queries), 1)

    async def test_capped_listing_returns_every_file_once(self):
        """Splitting by type and store recovers all files."""
        rows = [
            _row(type_id, store, datetime(2026, 12, day), hour)
            for type_id in PREFIXES
            for store in (1, 2)
            for day in (1, 2)
            for hour in (8, 9)
        ]
        # price updates outnumber the cap even for a single type
        rows += [_row(2, 3, datetime(2026, 12, 2), hour) for hour in (8, 9, 10)]
        names, queries = await self._list(rows, [1, 2, 3])
        self.assertEqual(sorted(names), self._names(rows))
        self.assertIn("3", {query["WStore"] for query in queries})

    async def test_history_of_one_type_and_store_is_paged_by_date(self):
        """Dates move forward until the oldest and newest files are all listed."""
        rows = [
            _row(2, 1, datetime(2026, 11, day), hour)
            for day in range(1, 11)
            for hour in (8, 9)
        ]
        names, _ = await self._list(rows, [1])
        self.assertEqual(sorted(names), self._names(rows))

    async def test_requested_date_is_not_paged_once_complete(self):
        """Later days may be cut off when only one day was asked for."""
        day = datetime(2026, 11, 1)
        rows = [_row(2, 1, day)]
        rows += [_row(2, 1, datetime(2026, 11, other)) for other in range(2, 12)]
        with patch.object(bina.Logger, "warning") as warning:
            names, queries = await self._list(rows, [1], when_date=day)
        self.assertEqual(names, self._names(rows[:1]))
        self.assertEqual({query["WDate"] for query in queries}, {"01/11/2026"})
        self.assertFalse(
            any("cannot be narrowed" in str(call) for call in warning.call_args_list)
        )

    async def test_requested_date_is_kept_in_narrower_queries(self):
        """A capped date query is split without moving its date."""
        day = datetime(2026, 12, 2)
        rows = [_row(type_id, store, day) for type_id in PREFIXES for store in (1, 2)]
        names, queries = await self._list(rows, [1, 2], when_date=day)
        self.assertEqual(sorted(names), self._names(rows))
        self.assertEqual({query["WDate"] for query in queries}, {"02/12/2026"})

    async def test_requested_types_are_not_widened(self):
        """Narrowing a price-only scrape never asks for other types."""
        day = datetime(2026, 12, 2)
        rows = [_row(2, store, day, hour) for store in (1, 2, 3) for hour in (8, 9)]
        names, queries = await self._list(
            rows, [1, 2, 3], files_types=[FileTypesFilters.PRICE_FILE.name]
        )
        self.assertEqual(sorted(names), self._names(rows))
        self.assertEqual({str(query["WFileType"]) for query in queries}, {"2"})

    async def test_satisfied_limit_sends_no_narrower_queries(self):
        """A limited scrape stops after the first response when it is enough."""
        rows = [_row(2, store, datetime(2026, 12, 2)) for store in range(1, 9)]
        names, queries = await self._list(rows, list(range(1, 9)), limit=1)
        self.assertEqual(len(names), 1)
        self.assertEqual(len(queries), 1)

    async def test_warns_when_a_query_cannot_be_narrowed(self):
        """One day of one type and store holds more files than both ends reach."""
        day = datetime(2026, 12, 2)
        rows = [_row(2, 1, day, hour) for hour in range(8, 18)]
        with patch.object(bina.Logger, "warning") as warning:
            names, _ = await self._list(rows, [1])
        self.assertEqual(len(names), 2 * CAP)
        self.assertTrue(
            any("cannot be narrowed" in str(call) for call in warning.call_args_list)
        )


if __name__ == "__main__":
    unittest.main()
