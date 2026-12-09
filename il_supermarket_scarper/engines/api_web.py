import asyncio
import json
import requests
from il_supermarket_scarper.utils import Logger
from il_supermarket_scarper.utils import FileEntry
from il_supermarket_scarper.utils.scraping.state import FilterState
from il_supermarket_scarper.utils.scraping.temporary_errors import LISTING
from .web import WebBase
from .listing_check import ListingFormatError, check_listing


class ApiWebEngine(WebBase):
    """Engine for API-based scrapers that work with JSON endpoints"""

    def __init__(
        self,
        chain,
        chain_id,
        url,
        file_output=None,
        status_database=None,
        max_threads=5,
        listing_date_format=None,
        listing_date_key=None,
    ):
        super().__init__(
            chain,
            chain_id,
            url,
            max_threads=max_threads,
            file_output=file_output,
            status_database=status_database,
            listing_date_format=listing_date_format,
            listing_date_key=listing_date_key,
        )
        self.session = requests.Session()

    def get_api_data(self, endpoint, params=None, timeout=30):
        """Make an API call and return its JSON.

        A failed call raises (#270): it used to return ``[]``, which read as
        "nothing there" and turned an outage into an empty chain. A body that
        isn't JSON is drift (#268).
        """
        url = f"{self.url.rstrip('/')}{endpoint}"
        response = self.session.get(url, params=params, timeout=timeout)
        response.raise_for_status()
        try:
            return response.json()
        except (json.JSONDecodeError, ValueError) as e:
            error = ListingFormatError(f"{url}: the answer is not JSON: {e}")
            self.report_listing_drift(error)
            raise error from e

    async def get_api_data_with_patience(self, endpoint, params=None):
        """get_api_data in a worker thread, retried once, longer, on a
        temporary error (#270)."""
        return await self.call_with_patience(
            lambda timeout: asyncio.to_thread(
                self.get_api_data, endpoint, params, timeout
            ),
            LISTING,
            f"API {endpoint} {params or ''}",
        )

    async def get_request_url(self, files_types=None, store_id=None, when_date=None):
        """get API endpoints to query"""
        yield

    def get_data_from_page(self, req_res):
        """Parse API response - to be overridden by subclasses.

        A body that isn't JSON raises (#268): it used to become ``[]``.
        """
        return req_res.json() if hasattr(req_res, "json") else json.loads(req_res.text)

    def _fetch_entries_for_request(self, request_info, timeout):
        """Sync fetch of one listing endpoint (run in a worker thread).

        A failed request raises (#270); the caller retries it once, longer,
        when the error is temporary. A response that no longer fits the
        protocol raises ListingFormatError (#268).
        """
        response = self.session.get(request_info["url"], timeout=timeout)
        response.raise_for_status()
        # Step 1: the response is a list of rows
        return self.parse_listing_rows(response, f"listing {request_info['url']}")

    def _filter_streamed_entries(self, entries, files_types):
        """Apply optional type filter to one listing batch."""
        if hasattr(self, "apply_filter_by_type"):
            entries = self.apply_filter_by_type(entries, files_types)
        return entries

    async def extract_task_from_entry(self, all_trs):
        """Extract download tasks from API data"""
        for entry in all_trs:
            try:
                if isinstance(entry, dict):
                    file_name = entry.get(
                        "fileName", entry.get("filename", entry.get("name", ""))
                    )
                    if file_name:
                        url = f"{self.url.rstrip('/')}/download/{file_name}"
                        name = file_name.split(".")[0]
                        size = entry.get("fileSize", entry.get("size", 0))
                        yield FileEntry(name=name, url=url, size=size)
            except (AttributeError, KeyError, TypeError) as e:
                Logger.warning(f"Error extracting task from entry: {e}")

    async def _stream_api_file_entries(
        self, files_types=None, store_id=None, when_date=None
    ):
        """Yield FileEntry objects as each listing request completes."""
        requests_to_make = self.get_request_url(
            files_types=files_types, store_id=store_id, when_date=when_date
        )
        async def fetch_files(request_info):
            where = f"listing {request_info.get('url')}"
            try:
                # Step 1: the request, retried once, longer, if the host is
                # down for a moment (#270)
                raw = await self.call_with_patience(
                    lambda timeout: asyncio.to_thread(
                        self._fetch_entries_for_request, request_info, timeout
                    ),
                    LISTING,
                    where,
                    timeout=request_info.get("timeout", 30),
                )
                entries = self._filter_streamed_entries(raw, files_types)
                extracted = []
                async for file_entry in self.extract_task_from_entry(entries):
                    extracted.append(file_entry)
                # Step 2 + 3: rows become files with known file-type names
                return list(check_listing(len(entries), extracted, where))
            except ListingFormatError as error:
                self.report_listing_drift(error)
                raise

        async for file_entry in self.stream_listing(requests_to_make, fetch_files):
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
        """collect file details from API endpoints"""
        listing = self._stream_api_file_entries(
            files_types=files_types, store_id=store_id, when_date=when_date
        )
        try:
            files = self.register_all_saw_files_on_site(listing)

            if min_size is not None or max_size is not None:
                filtered_files = self.filter_by_file_size(
                    files, min_size=min_size, max_size=max_size
                )
            else:
                filtered_files = files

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
        finally:
            await listing.aclose()
