"""Engine for a chain that publishes no price files, only an online shop.

Some sellers (hahishook.com, a WooCommerce shop) are not under the price
transparency law, so there is no file listing to download. Their catalog
pages hold the same facts, though: item, name, price, unit price, and
quantity discounts. This engine reads the catalog once per scrape and turns
it into the law's three file types, in the law's XML format, so the parsers
and everything after them read the chain like any other chain:

1. Listing: read every catalog page. Each page must still have the shop's
   product grid, or the scrape fails loudly (#268). The pages together must
   hold the number of products the shop says it has.
2. The catalog becomes three listed files: PriceFull, PromoFull and Stores,
   for one online store, named with the time of the snapshot.
3. "Downloading" a listed file renders its XML from the snapshot and saves
   it like any downloaded file (same save policy, same status records).

A scraper on this engine says where the catalog pages are and how one page
reads into items (``catalog_page_url``, ``parse_catalog_page``), and
describes its online store (``online_store``).
"""

import math
from abc import abstractmethod
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Dict, List, Optional

from il_supermarket_scarper.utils import FileEntry, FileTypesFilters, Logger, _now
from il_supermarket_scarper.utils.scraping.temporary_errors import LISTING
from .listing_check import ListingFormatError
from .web import WebBase

# The catalog may change while it is read (an item sold out between two
# pages). Fewer items than this share of the announced total is drift.
MIN_CATALOG_SHARE = 0.95


# ------------------------------------------------------------------ the data
@dataclass(frozen=True)
class QuantityDiscount:
    """A price for buying many units at once (a wholesale price)."""

    min_quantity: int  # units to buy
    percent: float  # discount on each unit, in percent
    total_price: float  # what the units cost together


@dataclass(frozen=True)
class ShopItem:
    """One product as the shop's catalog shows it."""

    code: str  # the shop's own product id (not a barcode)
    name: str
    price: float  # shekels, VAT included
    description: Optional[str] = None  # e.g. "10 units of 10 g"
    unit_price: Optional[float] = None  # e.g. 1.7 ...
    unit_of_measure: Optional[str] = None  # ... per "100 ג'"
    quantity_discount: Optional[QuantityDiscount] = None


@dataclass(frozen=True)
class CatalogPage:
    """One catalog page: its items and what it says about the whole catalog."""

    items: List[ShopItem]
    row_count: int  # product cards on the page, read or not
    total_items: int  # products in the whole catalog, as the page says
    page_size: int  # products per page


@dataclass(frozen=True)
class OnlineStore:
    """The one store an online shop has."""

    store_id: str
    name: str
    address: str
    city: str
    zip_code: str


class WebShopEngine(WebBase):
    """Reads an online shop's catalog and publishes it as law-format files."""

    def __init__(
        self,
        chain,
        chain_id,
        url,
        *,
        chain_name,
        file_output=None,
        status_database=None,
    ):
        # One page at a time: a shop is one small server, not a file host
        super().__init__(
            chain,
            chain_id,
            url,
            max_threads=1,
            file_output=file_output,
            status_database=status_database,
        )
        self.chain_name = chain_name
        # The catalog read by the listing step; the files are rendered from it
        self.snapshot: Dict[str, ShopItem] = {}
        self.snapshot_time = None

    # ------------------------------------------------- what a scraper gives
    @abstractmethod
    def catalog_page_url(self, page_number: int) -> str:
        """The URL of one catalog page, counted from 1."""

    @abstractmethod
    def parse_catalog_page(self, html: str, where: str) -> CatalogPage:
        """Read one catalog page. Raises ListingFormatError when the page
        does not look like the shop's catalog any more."""

    @abstractmethod
    def online_store(self) -> OnlineStore:
        """The shop's one store."""

    # --------------------------------------------------- step 1: listing
    async def _read_page(self, page_number: int) -> CatalogPage:
        """Fetch and read one catalog page.

        A temporary error (timeout, reset, 5xx) is retried once, longer
        (#270). A page that no longer fits is reported as drift (#268).
        """
        url = self.catalog_page_url(page_number)
        where = f"catalog page {page_number} ({url})"

        # Fetch, retried once with a longer timeout on a temporary error
        response = await self.call_with_patience(
            lambda timeout: self.session_with_cookies_by_chain(url, timeout=timeout),
            LISTING,
            where,
        )

        # Read the page; a page that does not fit is drift
        try:
            page = self.parse_catalog_page(response.text, where)
        except ListingFormatError as error:
            self.report_listing_drift(error)
            raise

        # Cards on the page but none read as an item is drift too
        if page.row_count and not page.items:
            error = ListingFormatError(
                f"{where}: {page.row_count} product cards, none could be read"
            )
            self.report_listing_drift(error)
            raise error
        if len(page.items) < page.row_count:
            Logger.warning(
                f"{where}: {page.row_count - len(page.items)} of "
                f"{page.row_count} product cards could not be read"
            )
        return page

    def _add_to_snapshot(self, items: List[ShopItem]):
        """Keep each product once; a product seen twice keeps its first read."""
        for item in items:
            seen = self.snapshot.get(item.code)
            if seen is not None and seen.price != item.price:
                Logger.warning(
                    f"{self.chain.value}: product {item.code} listed twice "
                    f"with prices {seen.price} and {item.price}; keeping {seen.price}"
                )
            self.snapshot.setdefault(item.code, item)

    def _check_catalog_complete(self, announced_total: int):
        """The pages together must hold (about) the products the shop has."""
        collected = len(self.snapshot)
        where = f"{self.chain.value} catalog"
        if collected < announced_total * MIN_CATALOG_SHARE:
            error = ListingFormatError(
                f"{where}: the shop says {announced_total} products, "
                f"the pages held only {collected}"
            )
            self.report_listing_drift(error)
            raise error
        if collected != announced_total:
            Logger.warning(
                f"{where}: the shop says {announced_total} products, read "
                f"{collected} (the catalog changed while it was read)"
            )

    async def _read_catalog(self):
        """Read every catalog page into the snapshot."""
        self.snapshot = {}
        self.snapshot_time = _now()

        # The first page says how many products, so how many pages, there are
        first = await self._read_page(1)
        if first.total_items == 0:
            # A shop with no products is a broken page, not an empty chain
            error = ListingFormatError(
                f"{self.chain.value}: the catalog says it has no products"
            )
            self.report_listing_drift(error)
            raise error
        self._add_to_snapshot(first.items)
        page_count = math.ceil(first.total_items / first.page_size)

        # Every other page, in order, one at a time
        last = first
        for page_number in range(2, page_count + 1):
            last = await self._read_page(page_number)
            self._add_to_snapshot(last.items)

        # The last page's total is the freshest one
        self._check_catalog_complete(last.total_items)
        Logger.info(
            f"{self.chain.value}: read {len(self.snapshot)} products "
            f"from {page_count} catalog pages"
        )

    # ---------------------------------- step 2: the catalog becomes files
    def _file_name(self, file_type: FileTypesFilters) -> str:
        """The law's file name for one file of this snapshot."""
        chain_id = self.get_chain_id()[0]
        store_id = self.online_store().store_id
        stamp = self.snapshot_time.strftime("%Y%m%d%H%M")
        return {
            FileTypesFilters.PRICE_FULL_FILE: f"PriceFull{chain_id}-{store_id}-{stamp}",
            FileTypesFilters.PROMO_FULL_FILE: f"PromoFull{chain_id}-{store_id}-{stamp}",
            FileTypesFilters.STORE_FILE: f"Stores{chain_id}-{stamp}",
        }[file_type]

    @staticmethod
    def _wanted(files_types, file_type: FileTypesFilters) -> bool:
        """Whether the caller asked for this file type (None: all types)."""
        return not files_types or file_type.name in files_types

    async def generate_all_files(self, files_types=None, store_id=None, when_date=None):
        """List this snapshot's files; read the catalog only when needed.

        A failed or drifted catalog read raises: it is never an empty chain
        (#270). The engine's filters (store id, date, limit) run after this.
        """
        # The catalog is needed for prices and promotions, not for stores
        needs_catalog = self._wanted(
            files_types, FileTypesFilters.PRICE_FULL_FILE
        ) or self._wanted(files_types, FileTypesFilters.PROMO_FULL_FILE)
        if needs_catalog:
            await self._read_catalog()
        else:
            self.snapshot, self.snapshot_time = {}, _now()

        # One listed file per wanted type
        published_at = self.snapshot_time.strftime("%Y-%m-%dT%H:%M:%S")
        for file_type in (
            FileTypesFilters.STORE_FILE,
            FileTypesFilters.PRICE_FULL_FILE,
            FileTypesFilters.PROMO_FULL_FILE,
        ):
            if not self._wanted(files_types, file_type):
                continue
            name = self._file_name(file_type)
            yield FileEntry(
                name=name,
                url=f"{self.url}#{name}",
                size=None,
                published_at=published_at,
            )

    # ------------------------------------- step 3: render and save a file
    def _root(self) -> ET.Element:
        """The header every price and promotion file starts with."""
        root = ET.Element("Root")
        _add(root, "ChainId", self.get_chain_id()[0])
        _add(root, "SubChainId", "1")
        _add(root, "StoreId", self.online_store().store_id)
        _add(root, "BikoretNo", "0")
        return root

    def render_prices(self) -> ET.Element:
        """PriceFull: one Item per product."""
        root = self._root()
        items = ET.SubElement(root, "Items")
        updated = self.snapshot_time.strftime("%Y-%m-%d %H:%M:%S")
        for item in self.snapshot.values():
            node = ET.SubElement(items, "Item")
            _add(node, "PriceUpdateDate", updated)
            _add(node, "ItemCode", item.code)
            # The shop's own id, not a barcode: an internal item
            _add(node, "ItemType", "0")
            _add(node, "ItemNm", item.name)
            _add(node, "ManufacturerItemDescription", item.description)
            _add(node, "UnitOfMeasure", item.unit_of_measure)
            _add(node, "ItemPrice", _money(item.price))
            _add(node, "UnitOfMeasurePrice", _money(item.unit_price))
            _add(node, "ItemStatus", "1")
        return root

    def render_promotions(self) -> ET.Element:
        """PromoFull: one Promotion per product with a quantity discount."""
        root = self._root()
        promotions = ET.SubElement(root, "Promotions")
        updated = self.snapshot_time.strftime("%Y-%m-%d %H:%M:%S")
        for item in self.snapshot.values():
            deal = item.quantity_discount
            if deal is None:
                continue
            node = ET.SubElement(promotions, "Promotion")
            _add(node, "PromotionId", f"{item.code}-q{deal.min_quantity}")
            _add(
                node,
                "PromotionDescription",
                f"{deal.min_quantity} יחידות ב-{_money(deal.total_price)} "
                f"({_number(deal.percent)}% הנחה)",
            )
            _add(node, "PromotionUpdateDate", updated)
            _add(node, "MinQty", str(deal.min_quantity))
            _add(node, "DiscountType", "2")  # a percent off each unit
            _add(node, "DiscountRate", _number(deal.percent))
            _add(node, "DiscountedPrice", _money(deal.total_price))
            promotion_items = ET.SubElement(node, "PromotionItems")
            promoted = ET.SubElement(promotion_items, "Item")
            _add(promoted, "ItemCode", item.code)
            _add(promoted, "ItemType", "0")
            _add(promoted, "IsGiftItem", "0")
        return root

    def render_stores(self) -> ET.Element:
        """Stores: the shop's one online store."""
        store = self.online_store()
        root = ET.Element("Root")
        _add(root, "ChainId", self.get_chain_id()[0])
        _add(root, "ChainName", self.chain_name)
        _add(root, "LastUpdateDate", self.snapshot_time.strftime("%Y-%m-%d"))
        _add(root, "LastUpdateTime", self.snapshot_time.strftime("%H:%M:%S"))
        sub_chain = ET.SubElement(ET.SubElement(root, "SubChains"), "SubChain")
        _add(sub_chain, "SubChainId", "1")
        _add(sub_chain, "SubChainName", self.chain_name)
        node = ET.SubElement(ET.SubElement(sub_chain, "Stores"), "Store")
        _add(node, "StoreId", store.store_id)
        _add(node, "BikoretNo", "0")
        _add(node, "StoreName", store.name)
        _add(node, "Address", store.address)
        _add(node, "City", store.city)
        _add(node, "ZipCode", store.zip_code)
        return root

    def render(self, file_name: str) -> bytes:
        """The XML bytes of one listed file."""
        file_type = FileTypesFilters.get_type_from_file(file_name)
        renderers = {
            FileTypesFilters.PRICE_FULL_FILE: self.render_prices,
            FileTypesFilters.PROMO_FULL_FILE: self.render_promotions,
            FileTypesFilters.STORE_FILE: self.render_stores,
        }
        root = renderers[file_type]()
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    async def process_file(self, file_details):
        """Render one listed file and save it like a downloaded file."""
        entry = file_details
        self.status.register_collected_file(
            file_name_collected_from_site=entry.name,
            link_collected_from_site=entry.url,
            entry_id=entry.entry_id,
        )
        return await self._finalize_extracted_content(
            entry, self.render(entry.name), f"{entry.name}.xml", file_link=entry.url
        )


# ------------------------------------------------------------ XML helpers
def _add(parent: ET.Element, tag: str, value: Optional[str]):
    """Add <tag>value</tag>; a value the shop does not show is left out."""
    if value is None:
        return
    ET.SubElement(parent, tag).text = value


def _money(value: Optional[float]) -> Optional[str]:
    """A price with two decimals, as the law's files write it."""
    return None if value is None else f"{value:.2f}"


def _number(value: float) -> str:
    """A number without a trailing .0 (2.0 -> "2", 2.5 -> "2.5")."""
    return f"{value:g}"
