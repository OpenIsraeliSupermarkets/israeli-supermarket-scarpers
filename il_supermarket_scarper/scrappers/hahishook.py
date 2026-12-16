"""Hahishook (החישוק - קמעונאות אחרת בע"מ חל"צ): an online shop, no price files.

Hahishook is not under the price transparency law, so it publishes no files.
Its WooCommerce catalog has the facts, and WebShopEngine turns them into
the law's files. What this class knows is how the shop's pages look:

- The catalog is the home page, paginated: ``/?product-page=N``. Sorting by
  date keeps the order stable between pages; the default order shifts while
  it is read, and products repeat or go missing.
- Each page has one product grid (``ul.products.columns-5``) of up to 100
  cards, and a line "מציג 1–100 מתוך 670 תוצאות" with the catalog's size.
- The home page lists products in stock. Out-of-stock products are not on it.
- Prices are for the default warehouse ("Hahishook"). Other warehouses, chosen
  by the delivery address, may have other prices and stock.
- Product pages and the shop paths (/shop/, /product/...) answer 403
  (Cloudflare) outside a browser in Israel, so the scraper reads only the
  catalog pages; there are no barcodes on them.
"""

import re
from typing import Optional

from bs4 import BeautifulSoup

from il_supermarket_scarper.engines.listing_check import ListingFormatError
from il_supermarket_scarper.engines.web_shop import (
    CatalogPage,
    OnlineStore,
    QuantityDiscount,
    ShopItem,
    WebShopEngine,
)
from il_supermarket_scarper.utils import DumpFolderNames, Logger

# Hahishook has no chain id from GS1, so this one is made up: "9" + zeros +
# a running number, which no real chain id starts with (see the issue).
HAHISHOOK_CHAIN_ID = "9000000000001"

# "מציג 1–100 מתוך 670 תוצאות" (a page of many) or "מציג את כל 5 התוצאות"
RANGE_COUNT = re.compile(r"(\d+)\s*[–-]\s*(\d+)\s*מתוך\s*(\d+)")
ALL_COUNT = re.compile(r"את כל\s*(\d+)")
SINGLE_COUNT = re.compile(r"תוצאה אחת|תוצאה יחידה")


class Hahishook(WebShopEngine):
    """scraper for hahishook.com"""

    def __init__(self, file_output=None, status_database=None):
        super().__init__(
            DumpFolderNames.HAHISHOOK,
            chain_id=HAHISHOOK_CHAIN_ID,
            url="https://hahishook.com/",
            chain_name="החישוק",
            file_output=file_output,
            status_database=status_database,
        )

    # ------------------------------------------------------ where and what
    def catalog_page_url(self, page_number):
        """The home page catalog, newest first (a stable order)."""
        return f"{self.url}?product-page={page_number}&orderby=date"

    def online_store(self):
        """The shop's warehouse address, from the site's footer."""
        return OnlineStore(
            store_id="001",
            name="החישוק - אונליין",
            address="הלהב 4",
            city="חולון",
            zip_code="5885709",
        )

    # ------------------------------------------------------- one page
    def parse_catalog_page(self, html, where):
        """Read one catalog page: its cards, and the catalog's size."""
        soup = BeautifulSoup(html, "html.parser")

        # The page must have the product grid; a page without it is drift
        grid = soup.select_one("ul.products.columns-5")
        if grid is None:
            raise ListingFormatError(
                f"{where}: no product grid (ul.products.columns-5)"
            )
        cards = grid.find_all("li", class_="product", recursive=False)

        # The page must say how big the catalog is
        total_items, page_size = self._read_result_count(soup, where)

        # Each card becomes an item; a card that can't be read is skipped
        items = []
        for card in cards:
            item = self._read_card(card)
            if item is not None:
                items.append(item)
        return CatalogPage(
            items=items,
            row_count=len(cards),
            total_items=total_items,
            page_size=page_size,
        )

    @staticmethod
    def _read_result_count(soup, where):
        """(products in the catalog, products per page) from the count line."""
        line = soup.select_one(".woocommerce-result-count")
        if line is None:
            raise ListingFormatError(f"{where}: no result count line")
        text = line.get_text(" ", strip=True)

        # "מציג 1–100 מתוך 670 תוצאות": a page of a longer catalog
        match = RANGE_COUNT.search(text)
        if match:
            first, last, total = (int(group) for group in match.groups())
            return total, last - first + 1
        # "מציג את כל 5 התוצאות" or "מציג תוצאה אחת": the whole catalog
        match = ALL_COUNT.search(text)
        if match:
            total = int(match.group(1))
            return total, max(total, 1)
        if SINGLE_COUNT.search(text):
            return 1, 1
        raise ListingFormatError(f"{where}: unknown result count line {text!r}")

    # ------------------------------------------------------- one card
    def _read_card(self, card) -> Optional[ShopItem]:
        """One product card; None (with a log line) when it can't be read."""
        try:
            # Id and name are on the card's quantity box
            box = card.select_one("[data-product-id]")
            code = box["data-product-id"].strip()
            name = box["data-product-name"].strip()
            if not code or not name:
                raise ValueError("empty product id or name")

            # The price is the first amount in the price line (the struck-out
            # one after it is the chains' price, for comparison)
            price_line = card.select_one("span.price")
            price = _shekels(price_line.select_one(".woocommerce-Price-amount bdi"))

            # Description, e.g. "10 יחידות. כל יחידה 10 גרם"
            subtitle = card.select_one("h5.product-subtitle")
            description = subtitle.get_text(" ", strip=True) if subtitle else None

            unit_price, unit = _unit_price(price_line.select_one(".price-per-unit"))
            return ShopItem(
                code=code,
                name=name,
                price=price,
                description=description or None,
                unit_price=unit_price,
                unit_of_measure=unit,
                quantity_discount=_quantity_discount(card),
            )
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            Logger.warning(f"{self.chain.value}: unreadable product card: {error}")
            return None


# -------------------------------------------------------------- card fields
def _shekels(node) -> float:
    """ "₪12.90" (or "12.9 אג'", agorot) -> 12.9 shekels."""
    text = node.get_text(strip=True).replace(",", "")
    number = float(re.search(r"\d+(?:\.\d+)?", text).group())
    return number / 100 if "אג" in text else number


def _unit_price(node):
    """ "₪1.7/100 ג'" -> (1.7, "100 ג'"); (None, None) when not shown."""
    if node is None:
        return None, None
    price = _shekels(node.select_one("bdi"))
    unit = node.get_text("", strip=True).split("/", 1)[1].strip()
    return price, unit


def _quantity_discount(card) -> Optional[QuantityDiscount]:
    """The wholesale price: "₪83.30 ל-50 יחידות (-2%)"; None when none."""
    data = card.select_one(".wholesale-data")
    total = card.select_one(".wholesale-price .woocommerce-Price-amount bdi")
    if data is None or total is None:
        return None
    # A "wholesale" box with 0% off is a case size, not a discount
    percent = float(data["data-percent"])
    if percent <= 0:
        return None
    return QuantityDiscount(
        min_quantity=int(data["data-units"]),
        percent=percent,
        total_price=_shekels(total),
    )
