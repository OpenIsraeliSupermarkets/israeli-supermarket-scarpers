"""Offline tests for Hahishook: an online shop read into law-format files.

The pages here are small copies of hahishook.com's catalog markup
(2026-12-16): a product grid of cards and a result count line.
"""

import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import patch

from il_supermarket_scarper.engines.listing_check import (
    DRIFT_MARKER,
    ListingFormatError,
)
from il_supermarket_scarper.scrappers.hahishook import Hahishook
from il_supermarket_scarper.utils import DiskFileOutput, FileTypesFilters


# ------------------------------------------------------------ test pages
def _card(code, name, price, *, unit_price="₪1.7", unit="/100 ג'", wholesale=None):
    """One product card, as the shop renders it."""
    deal = ""
    if wholesale:
        units, percent, total = wholesale
        deal = (
            f'<div class="wholesale-data" data-quantity="1" '
            f'data-percent="{percent}" data-units="{units}"></div>'
        )
        deal_price = (
            '<div class="wholesale-price"><span class="woocommerce-Price-amount">'
            f"<bdi><span>₪</span>{total}</bdi></span> ל-{units} יחידות</div>"
        )
    else:
        deal_price = ""
    unit_line = (
        f'<span class="price-per-unit"><bdi>{unit_price}</bdi>{unit}</span>'
        if unit_price
        else ""
    )
    return (
        '<li class="product type-product instock">'
        f'<div class="hh-card-qty" data-product-id="{code}" data-product-name="{name}">'
        f"{deal}</div>"
        '<h5 class="product-subtitle">10 יחידות. כל יחידה 10 גרם</h5>'
        '<span class="price"><span class="woocommerce-Price-amount amount">'
        f"<bdi><span>₪</span>{price}</bdi></span> {unit_line}{deal_price}"
        '<del class="hh-chain-price"><span class="woocommerce-Price-amount">'
        "<bdi><span>₪</span>99.00</bdi></span></del></span></li>"
    )


def _page(cards, count_line):
    """A catalog page: a carousel (not the catalog), the grid, the count."""
    carousel = '<ul id="home-strip" class="products">' + _card("1", "x", "1") + "</ul>"
    grid = '<ul class="products columns-5">' + "".join(cards) + "</ul>"
    count = f'<p class="woocommerce-result-count">{count_line}</p>'
    return f"<html><body>{carousel}{count}{grid}</body></html>"


PAGE_1 = _page(
    [
        _card("101", "אבקת אפייה", "1.70", wholesale=(50, 2, "83.30")),
        _card(
            "102",
            "טישו",
            "6.20",
            unit_price="12.9 אג'",
            unit="/יח'",
            wholesale=(40, 0, "248.00"),
        ),
    ],
    "מציג 1–2 מתוך 3 תוצאות",
)
PAGE_2 = _page(
    [_card("103", "סל ירקות", "280.00", unit_price=None)], "מציג 3–3 מתוך 3 תוצאות"
)


def _scraper(tmp, pages):
    """Hahishook whose catalog pages come from ``pages`` (a list, in order).

    An item that is an exception is raised instead of answering.
    """
    # Files in tmp/Hahishook, so the status database (its parent) is tmp too
    out = os.path.join(tmp, "Hahishook")
    scraper = Hahishook(file_output=DiskFileOutput(storage_path=out))
    answers = iter(pages)

    async def fake_get(url, timeout=15, **_):  # pylint: disable=unused-argument
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer)

    scraper.session_with_cookies_by_chain = fake_get
    return scraper


async def _scrape(scraper):
    """Run a scrape; return (results, completed_successfully)."""
    with patch.object(scraper.status, "on_scrape_completed") as done:
        results = [result async for result in scraper.scrape()]
    return results, done.call_args.kwargs["completed_successfully"]


# ------------------------------------------------------------ one page
class TestReadCatalogPage(unittest.TestCase):
    """How one catalog page reads into items."""

    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.scraper = Hahishook(file_output=DiskFileOutput(storage_path=tmp))

    def test_cards_become_items(self):
        """Only the grid's cards count (not the carousel); fields are read."""
        page = self.scraper.parse_catalog_page(PAGE_1, "page 1")
        self.assertEqual((page.total_items, page.page_size, page.row_count), (3, 2, 2))
        baking, tissue = page.items
        self.assertEqual(
            (baking.code, baking.name, baking.price), ("101", "אבקת אפייה", 1.7)
        )
        self.assertEqual((baking.unit_price, baking.unit_of_measure), (1.7, "100 ג'"))
        self.assertEqual(baking.quantity_discount.min_quantity, 50)
        self.assertEqual(baking.quantity_discount.total_price, 83.3)
        # Agorot are shekels / 100; a 0% "wholesale" is no discount
        self.assertAlmostEqual(tissue.unit_price, 0.129)
        self.assertIsNone(tissue.quantity_discount)

    def test_a_page_without_the_grid_is_drift(self):
        """The shop's markup changed: fail, don't read it as 'no products'."""
        with self.assertRaisesRegex(ListingFormatError, "no product grid"):
            self.scraper.parse_catalog_page("<html><body></body></html>", "page 1")

    def test_a_page_without_the_count_is_drift(self):
        """Without the count we can't know how many pages to read."""
        page = PAGE_1.replace("woocommerce-result-count", "renamed")
        with self.assertRaisesRegex(ListingFormatError, "result count"):
            self.scraper.parse_catalog_page(page, "page 1")


# ------------------------------------------------------------ a whole scrape
class TestScrape(unittest.IsolatedAsyncioTestCase):
    """A scrape reads every page and saves the three files."""

    async def test_catalog_becomes_three_law_files(self):
        """Stores, PriceFull and PromoFull, in the law's XML."""
        with tempfile.TemporaryDirectory() as tmp:
            results, ok = await _scrape(_scraper(tmp, [PAGE_1, PAGE_2]))
            self.assertTrue(ok)
            self.assertTrue(all(result.extract_succefully for result in results))

            out = os.path.join(tmp, "Hahishook")
            files = {
                FileTypesFilters.get_type_from_file(name): os.path.join(out, name)
                for name in os.listdir(out)
                if name.endswith(".xml")
            }
            prices = ET.parse(files[FileTypesFilters.PRICE_FULL_FILE]).getroot()
            codes = [item.findtext("ItemCode") for item in prices.iter("Item")]
            self.assertEqual(codes, ["101", "102", "103"])
            # A field the shop doesn't show is left out, not made up
            basket = list(prices.iter("Item"))[2]
            self.assertIsNone(basket.find("UnitOfMeasurePrice"))

            promotions = ET.parse(files[FileTypesFilters.PROMO_FULL_FILE]).getroot()
            self.assertEqual(
                [p.findtext("PromotionId") for p in promotions.iter("Promotion")],
                ["101-q50"],
            )
            stores = ET.parse(files[FileTypesFilters.STORE_FILE]).getroot()
            self.assertEqual(stores.findtext(".//Store/City"), "חולון")

    async def test_stores_only_does_not_read_the_catalog(self):
        """Asking for stores only makes no request to the shop."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _scraper(tmp, [])
            names = [
                entry.name
                async for entry in scraper.generate_all_files(
                    files_types=[FileTypesFilters.STORE_FILE.name]
                )
            ]
            self.assertEqual(len(names), 1)
            self.assertTrue(names[0].startswith("Stores"))

    async def test_a_drifted_page_fails_the_scrape(self):
        """Page 2 changed: no price files, a drift log line, a failed scrape."""
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _scraper(tmp, [PAGE_1, "<html>new design</html>"])
            with self.assertLogs("Logger", level="ERROR") as logs:
                results, ok = await _scrape(scraper)
            self.assertFalse(ok)
            self.assertEqual(results, [])
            self.assertTrue(any(DRIFT_MARKER in line for line in logs.output))

    async def test_missing_products_fail_the_scrape(self):
        """The shop says 300 products but the pages hold 3: incomplete."""
        page_1 = PAGE_1.replace("מתוך 3", "מתוך 300")
        page_2 = PAGE_2.replace("מתוך 3", "מתוך 300")
        pages = [page_1, page_2] + [_page([], "מציג 0–0 מתוך 300 תוצאות")] * 148
        with tempfile.TemporaryDirectory() as tmp:
            _, ok = await _scrape(_scraper(tmp, pages))
            self.assertFalse(ok)

    async def test_a_down_shop_is_not_an_empty_chain(self):
        """A timeout twice (normal + patient retry): failed, no files."""
        timeouts = [TimeoutError("read timed out")] * 2
        with tempfile.TemporaryDirectory() as tmp:
            scraper = _scraper(tmp, timeouts)
            results, ok = await _scrape(scraper)
            self.assertFalse(ok)
            self.assertEqual(results, [])
            self.assertTrue(scraper.listing_failures[0].startswith("temporary:"))


if __name__ == "__main__":
    unittest.main()
