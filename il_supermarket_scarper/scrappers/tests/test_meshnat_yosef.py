"""Meshnat Yosef 1 reads both shapes of its JSON listing (#266)."""

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from il_supermarket_scarper.scrappers.meshnat_yosef import MeshnatYosef1
from il_supermarket_scarper.utils import DiskFileOutput

ENTRY = {
    "type": "PriceFull",
    "name": "PriceFull5144744100002-001-001-20261208-000001.xml.gz",
    "url": "https://kt-prices.example/PriceFull5144744100002-001-001-20261208-000001.xml.gz",
    "date": "2026-12-08 00:00:01",
}


def _page(payload):
    return SimpleNamespace(text=json.dumps(payload))


def _scraper(tmp_path):
    return MeshnatYosef1(file_output=DiskFileOutput(storage_path=str(tmp_path)))


async def _entries(scraper, rows):
    return [entry async for entry in scraper.extract_task_from_entry(rows)]


@pytest.mark.parametrize(
    "payload", [{"data": [ENTRY]}, [ENTRY]], ids=["data-object", "bare-list"]
)
def test_both_listing_shapes_give_the_same_entries(payload, tmp_path):
    """Today's {"data": [...]} and the older bare list list the same file."""
    scraper = _scraper(tmp_path)
    rows = scraper.get_data_from_page(_page(payload))
    entries = asyncio.run(_entries(scraper, rows))
    assert [e.name for e in entries] == [ENTRY["name"]]
    assert entries[0].url == ENTRY["url"]


@pytest.mark.parametrize(
    "payload,shape",
    [({"files": [ENTRY]}, "keys ['files']"), ("oops", "str")],
    ids=["other-object", "string"],
)
def test_unexpected_shape_fails_loudly(payload, shape, tmp_path):
    """A new shape raises with what it got, instead of listing nothing."""
    with pytest.raises(ValueError, match=re.escape(shape)):
        _scraper(tmp_path).get_data_from_page(_page(payload))
