import re
from urllib.parse import parse_qs, urljoin, urlparse
from bs4 import BeautifulSoup
from il_supermarket_scarper.utils import FileEntry, Logger
from il_supermarket_scarper.utils import convert_nl_size_to_bytes, UnitSize
from il_supermarket_scarper.utils.scraping.state import FilterState
from il_supermarket_scarper.utils.core.async_work import stream_as_completed
from .engine import Engine
from .listing_check import ListingFormatError, check_listing, expect_rows


class WebBase(Engine):
    """scrape the file of websites that the only why to download them is via web"""

    def __init__(
        self,
        chain,
        chain_id,
        url,
        max_threads=5,
        file_output=None,
        status_database=None,
        listing_date_format=None,
        listing_date_key=None,
    ):
        super().__init__(
            chain,
            chain_id,
            max_threads=max_threads,
            file_output=file_output,
            status_database=status_database,
            listing_date_format=listing_date_format,
            listing_date_key=listing_date_key,
        )
        self.url = url
        self.max_retry = 2

    def get_data_from_page(self, req_res):
        """get the file list from a page"""
        soup = BeautifulSoup(req_res.text, features="lxml")
        return soup.find_all("tr")[1:]

    async def get_request_url(
        self, files_types=None, store_id=None, when_date=None
    ):  # pylint: disable=unused-argument
        """get all links to collect download links from"""
        yield {
            "url": self.url,
            "method": "GET",
        }

    def get_file_size_from_entry(self, entry):
        """
        Extract file size from a table row entry.
        Looks for size information in table cells, typically in human-readable format.
        Returns size in bytes, or None if not found.
        """
        try:
            size_match = re.search(r"\b\d+(\.\d+)?\s*(KB|MB|GB)\b", entry.text)
            if size_match is None:
                return None
            size_bytes = convert_nl_size_to_bytes(
                size_match.group(0), to_unit=UnitSize.BYTES
            )
            return size_bytes
        except (AttributeError, TypeError) as e:
            Logger.debug(f"Error extracting file size from entry: {e}")
        return None

    def _absolute_download_url(self, href):
        """Resolve a listing href against the site base without introducing '//'."""
        return urljoin(self.url, href)

    def _file_name_from_href(self, href):
        """Prefer ?fileName= on download endpoints; else last path segment."""
        file_name = parse_qs(urlparse(href).query).get("fileName", [""])[0]
        if file_name:
            return file_name.split(".")[0]
        return href.split(".")[0].split("/")[-1]

    async def extract_task_from_entry(self, all_trs):
        """extract download links, file names, and file sizes from page list"""

        for x in all_trs:
            try:
                href = x.a.attrs["href"]
                name = self._file_name_from_href(href)
                url = self._absolute_download_url(href)
                size = self.get_file_size_from_entry(x)
                yield FileEntry(name=name, url=url, size=size)
            except (AttributeError, KeyError, IndexError, TypeError) as e:
                Logger.warning(f"Error extracting task from entry: {e}")

    async def apply_limit_zip(
        self,
        state: FilterState,
        files,
        limit=None,
        files_types=None,
        by_function=lambda x: x.name,
        store_id=None,
        when_date=None,
        file_name_regex=None,
        random_selection=False,
    ):
        """apply limit to zip"""

        async for item in self.apply_limit(
            state,
            files,
            limit=limit,
            files_types=files_types,
            by_function=by_function,
            store_id=store_id,
            when_date=when_date,
            file_name_regex=file_name_regex,
            random_selection=random_selection,
        ):
            yield item

    def parse_listing_rows(self, req_res, where):
        """Step 1 (#268): the page parses, into a list of rows."""
        try:
            rows = self.get_data_from_page(req_res)
        except ListingFormatError:
            raise
        except (ValueError, KeyError, IndexError, AttributeError, TypeError) as e:
            raise ListingFormatError(
                f"{where}: could not parse the page: {type(e).__name__}: {e}"
            ) from e
        return expect_rows(rows, where)

    async def read_listing_page(self, req_res, where):
        """Parse one listing page and check it still fits the chain (#268).

        Returns (rows, entries). Raises ListingFormatError, after reporting
        it, when the page no longer fits: it can't be parsed into rows, none
        of its rows becomes a file, or none of its file names is a known type.
        """
        try:
            # Step 1: the page is a list of rows
            rows = self.parse_listing_rows(req_res, where)
            # Step 2 + 3: rows become files with known file-type names
            entries = [entry async for entry in self.extract_task_from_entry(rows)]
            check_listing(len(rows), entries, where)
            return rows, entries
        except ListingFormatError as error:
            self.report_listing_drift(error)
            raise

    async def _fetch_files_from_request(self, request_info):
        """Fetch one listing URL and return its FileEntry objects."""
        req_res = await self.session_with_cookies_by_chain(**request_info)
        _, entries = await self.read_listing_page(
            req_res, f"listing {request_info.get('url')}"
        )
        return entries

    async def generate_all_files(self, files_types=None, store_id=None, when_date=None):
        """Generate files from every listing URL; yield as each site responds."""
        gen = self.get_request_url(
            files_types=files_types, store_id=store_id, when_date=when_date
        )
        async for file_entry in stream_as_completed(
            gen,
            self._fetch_files_from_request,
            max(1, self.max_threads),
            source_error_prefix="Error getting listing URL",
            work_error_prefix="Error listing files from URL",
        ):
            yield file_entry

    async def collect_files_details_from_site(  # pylint: disable=too-many-locals
        self,
        state: FilterState,
        limit=None,
        files_types=None,
        store_id=None,
        when_date=None,
        file_name_regex=None,
        filter_null=False,
        filter_zero=False,
        min_size=None,
        max_size=None,
        random_selection=False,
    ):
        """collect all enteris to download from site"""
        # Generator to accumulate all extracted files from all pages
        extracted_files = self.generate_all_files(
            files_types=files_types, store_id=store_id, when_date=when_date
        )

        extracted_files = self.register_all_saw_files_on_site(extracted_files)

        # Filter by file size if specified
        if min_size is not None or max_size is not None:
            filtered_files = self.filter_by_file_size(
                extracted_files,
                min_size=min_size,
                max_size=max_size,
            )
        else:
            filtered_files = extracted_files

        bad_files_filtered = self.filter_bad_files(
            filtered_files,
            filter_null=filter_null,
            filter_zero=filter_zero,
            by_function=lambda x: x.name,
        )

        async for entry in self.apply_limit(
            state,
            bad_files_filtered,
            limit=limit,
            files_types=files_types,
            by_function=lambda x: x.name,
            store_id=store_id,
            when_date=when_date,
            file_name_regex=file_name_regex,
            random_selection=random_selection,
        ):
            yield entry

    async def process_file(self, file_details):
        """Process a single listing FileEntry from WebBase."""
        entry = file_details

        self.status.register_collected_file(
            file_name_collected_from_site=entry.name,
            link_collected_from_site=entry.url,
            entry_id=entry.entry_id,
        )

        return await self.save_and_extract(entry)
