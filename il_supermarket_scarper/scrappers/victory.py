import re
from il_supermarket_scarper.engines import ApiWebEngine
from il_supermarket_scarper.utils import (
    DumpFolderNames,
    FileEntry,
    Logger,
    FileTypesFilters,
)
from il_supermarket_scarper.engines import Matrix
from il_supermarket_scarper.utils.scraping.temporary_errors import (
    HOST_STALLED,
    PUBLISHING_WINDOW,
)

# laibcatalog publishes hourly; its stall starts a minute or so before the
# hour and lasts about 4 minutes. A few minutes of margin on both sides.
PUBLISHING_WINDOW_MINUTES = (55, 10)


def _in_publishing_window(at):
    """True from minute :55 to minute :10 of an hour."""
    start, end = PUBLISHING_WINDOW_MINUTES
    return at.minute >= start or at.minute <= end


class _LaibcatalogApiScraper(ApiWebEngine):
    """Base scraper for laibcatalog.co.il API-based scrapers."""

    utilize_date_param = False

    def __init__(self, chain, chain_id, file_output=None, status_database=None):
        super().__init__(
            chain=chain,
            chain_id=chain_id,
            url="https://laibcatalog.co.il",
            file_output=file_output,
            status_database=status_database,
            listing_date_format="%Y-%m-%d %H:%M:%S",
        )
        self.chain_hebrew_name = None

    async def get_branches(self, chain_id):
        """Get available branches for a chain ID.

        A failed call raises (#270): only a real empty answer is "no branches".
        """
        return await self.get_api_data_with_patience(
            "/webapi/api/getbranches", {"edi": chain_id}
        )

    def get_files(self, chain_id, branch_number=None):
        """Get available files for a chain ID and optional branch"""
        params = {"edi": chain_id}
        if branch_number is not None:
            params["branchNumber"] = branch_number
        return self.get_api_data("/webapi/api/getfiles", params)

    def temporary_reason(self, error, context):
        """laibcatalog.co.il stops answering for about 4 minutes while it
        publishes, around the top of every hour (all callers at once,
        2026-12-09 09:59:53-10:04:12 Israel time). A timeout then is the
        publishing window; the next iteration lists again (#270).
        """
        reason = super().temporary_reason(error, context)
        if reason == HOST_STALLED and _in_publishing_window(context.at):
            return PUBLISHING_WINDOW
        return reason

    async def get_request_url(self, files_types=None, store_id=None, when_date=None):
        """Generate API requests for getting file lists.

        laibcatalog's getfiles returns the full chain catalog regardless of
        branchNumber, so we issue one listing request per chain_id. Per-branch
        fan-out previously scheduled dozens of identical (or hung) requests and
        could block the scraper forever when a listing call had no timeout.
        Chains with no branches are skipped: getfiles without a valid root
        returns HTTP 400 ("FilesRootPath is invalid").
        """
        for chain_id in self.get_chain_id():
            url = f"{self.url.rstrip('/')}/webapi/api/getfiles?edi={chain_id}"
            branch_num = None
            branches = await self.get_branches(chain_id)
            if not branches:
                Logger.debug(
                    f"No branches for chain {chain_id}; skipping getfiles"
                )
                continue
            if store_id is not None:
                branch_num = store_id
                url += f"&branchNumber={store_id}"
                Logger.debug(
                    f"Listing files for chain {chain_id} store {store_id}"
                )
            else:
                Logger.debug(
                    f"Found {len(branches)} branches for chain {chain_id}; "
                    "listing files once for the whole chain"
                )
            yield {
                "url": url,
                "method": "GET",
                "chain_id": chain_id,
                "branch_number": branch_num,
                "timeout": 60,
            }

    def get_data_from_page(self, req_res):
        """Parse the getfiles API response (a parse error raises, #268)"""
        data = req_res.json() if hasattr(req_res, "json") else req_res
        Logger.debug(f"Retrieved {len(data)} files from API")
        return data

    async def extract_task_from_entry(self, all_trs):
        """Extract download URLs and metadata from API file entries - async generator."""
        primary_chain_id = self.get_chain_id()[0]
        for entry in all_trs:
            try:
                file_name = entry.get("fileName", "")
                if not file_name:
                    continue

                download_url = (
                    f"{self.url.rstrip('/')}/webapi/{primary_chain_id}/{file_name}"
                )
                base_name = file_name.split(".")[0]
                file_size_str = entry.get("fileSize", "0 B")
                file_size = self._parse_file_size(file_size_str)

                yield FileEntry(
                    name=base_name,
                    url=download_url,
                    size=file_size,
                    published_at=FileEntry.parse_published_at(
                        entry.get("fileDate"), self.listing_date_format
                    ),
                )

            except (AttributeError, KeyError, TypeError) as e:
                Logger.warning(f"Error extracting task from entry: {e}")

    def _parse_file_size(self, size_str):
        """Parse file size string like '562.84 KB' to bytes"""
        try:
            if isinstance(size_str, (int, float)):
                return size_str

            size_str = str(size_str).strip()
            match = re.match(r"^([\d.]+)\s*(B|KB|MB|GB)$", size_str, re.IGNORECASE)

            if not match:
                return 0

            number = float(match.group(1))
            unit = match.group(2).upper()

            multipliers = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}
            return int(number * multipliers.get(unit, 1))

        except (ValueError, AttributeError) as e:
            Logger.debug(f"Failed to parse file size '{size_str}': {e}")
            return 0

    def apply_filter_by_type(self, entries, files_types=None):
        """Filter entries by file type"""
        if not files_types or files_types == FileTypesFilters.all_types():
            return entries

        filtered = []
        type_mapping = {
            FileTypesFilters.STORE_FILE.name: ["store", "stores", "storefull"],
            FileTypesFilters.PRICE_FILE.name: ["price"],
            FileTypesFilters.PROMO_FILE.name: ["promo"],
            FileTypesFilters.PRICE_FULL_FILE.name: ["pricefull"],
            FileTypesFilters.PROMO_FULL_FILE.name: ["promofull"],
        }

        wanted_types = set()
        for file_type in files_types:
            wanted_types.update(type_mapping.get(file_type, []))

        for entry in entries:
            entry_type = entry.get("fileType", "").lower()
            if entry_type in wanted_types:
                filtered.append(entry)

        return filtered


class Victory(Matrix):
    """scraper for victory"""

    def __init__(self, file_output=None, status_database=None):
        super().__init__(
            chain=DumpFolderNames.VICTORY,
            chain_hebrew_name="ויקטורי",
            chain_id=["7290696200003", "7290058103393"],
            file_output=file_output,
            status_database=status_database,
        )


class VictoryNewSource(_LaibcatalogApiScraper):
    """scraper for victory new source using laibcatalog.co.il API"""

    def __init__(self, file_output=None, status_database=None):
        super().__init__(
            chain=DumpFolderNames.VICTORY_NEW_SOURCE,
            chain_id=["7290696200003", "7290058103393"],
            file_output=file_output,
            status_database=status_database,
        )
        self.chain_hebrew_name = "ויקטורי"
