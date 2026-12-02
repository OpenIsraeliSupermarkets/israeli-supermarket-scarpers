import json
import urllib.parse
import datetime

from il_supermarket_scarper.utils import (
    Logger,
    FileTypesFilters,
)
from il_supermarket_scarper.utils.core.async_work import stream_as_completed

from .apsx import Aspx

# MainIO_Hok.aspx never returns more rows than this, and says nothing when it
# drops the rest.
LISTING_ROW_CAP = 1000
# The format of the WDate query parameter.
QUERY_DATE_FORMAT = "%d/%m/%Y"
# A date older than any file the sites hold, where paging through history starts.
HISTORY_START = datetime.date(2000, 1, 1)
# The values of the WFileType query parameter.
FILE_TYPE_IDS = {
    FileTypesFilters.STORE_FILE.name: 1,
    FileTypesFilters.PRICE_FILE.name: 2,
    FileTypesFilters.PROMO_FILE.name: 3,
    FileTypesFilters.PRICE_FULL_FILE.name: 4,
    FileTypesFilters.PROMO_FULL_FILE.name: 5,
}


class Bina(Aspx):
    """scraper for all Bina base site.

    A listing response holds at most ``LISTING_ROW_CAP`` rows. A full response
    is followed by narrower queries: by file type, then store, and for a single
    type and store by paging through the dates.

    Note! the websites keep months of history, so without ``when_date`` or a
    ``limit`` every file they hold is listed.
    """

    def __init__(
        self,
        chain,
        chain_id,
        url_perfix,
        download_postfix="/Download.aspx?FileNm=",
        domain="binaprojects.com/",
        file_output=None,
        status_database=None,
        listing_date_format="%H:%M %d/%m/%Y",
        listing_date_key="DateFile",
    ):
        super().__init__(
            chain,
            chain_id,
            url=f"http://{url_perfix}.{domain}",
            aspx_page="MainIO_Hok.aspx",
            file_output=file_output,
            status_database=status_database,
            listing_date_format=listing_date_format,
            listing_date_key=listing_date_key,
        )
        self.download_postfix = download_postfix

    def file_type_ids(self, file_types):
        """get the file type id"""
        if file_types is None or file_types == FileTypesFilters.all_types():
            yield 0
        else:
            for file_type in file_types:
                if file_type not in FILE_TYPE_IDS:
                    raise ValueError(f"File type {file_type} not supported")
                yield FILE_TYPE_IDS[file_type]

    async def _build_query_url(self, query_params, base_urls):
        for base in base_urls:
            yield {
                "url": base + self.aspx_page + "?" + query_params,
                "method": "GET",
            }

    async def _get_all_possible_query_string_params(
        self, files_types=None, store_id=None, when_date=None
    ):
        """get the arguments need to add to the url"""
        for query in self._listing_queries(files_types, store_id, when_date):
            yield urllib.parse.urlencode(query)

    def _listing_queries(self, files_types=None, store_id=None, when_date=None):
        """The query parameters of the listing requests; "" leaves a filter unset."""
        chains_urls = []

        for c_id in self.get_chain_id():
            chains_urls.append(
                {
                    "_": f"{c_id}",
                    "wReshet": "הכל",
                    "WFileType": "",
                    "WDate": "",
                    "WStore": "",
                }
            )

        # add file types to url
        if files_types:
            chains_urls_with_types = []
            for files_type in self.file_type_ids(files_types):

                for chain_url in chains_urls:
                    chains_urls_with_types.append(
                        {**chain_url, "WFileType": files_type}
                    )
            chains_urls = chains_urls_with_types

        # add store id
        if store_id:
            for chains_url in chains_urls:
                chains_url["WStore"] = store_id

        # posting date
        if when_date and isinstance(when_date, datetime.datetime):
            for chains_url in chains_urls:
                chains_url["WDate"] = when_date.strftime(QUERY_DATE_FORMAT)

        return chains_urls

    async def generate_all_files(self, files_types=None, store_id=None, when_date=None):
        """Generate files, narrowing every query whose response hit the row cap.

        Narrower queries are sent only after the files already listed were
        consumed, so a limited scrape that is satisfied early never sends them.
        """
        seen = set()
        store_codes: list = []
        queries = self._listing_queries(files_types, store_id, when_date)

        while queries:
            capped = []
            async for query, is_capped, entries in stream_as_completed(
                self._listing_requests(queries),
                self._fetch_listing,
                max(1, self.max_threads),
                source_error_prefix="Error getting listing URL",
                work_error_prefix="Error listing files from URL",
            ):
                if is_capped:
                    capped.append((query, self._newest_day(entries)))
                for entry in entries:
                    listing_hash = entry.listing_hash()
                    if listing_hash not in seen:
                        seen.add(listing_hash)
                        yield entry

            queries = []
            for query, last_day in capped:
                try:
                    queries.extend(
                        await self._narrow_query(
                            query, last_day, when_date, store_codes
                        )
                    )
                except Exception as error:  # pylint: disable=broad-exception-caught
                    Logger.error(f"Error narrowing listing query {query}: {error}")
                    Logger.error_execption(error)

    async def _listing_requests(self, queries):
        """Pair every query with the request that sends it."""
        for query in queries:
            async for request_info in self._build_query_url(
                urllib.parse.urlencode(query), [self.url]
            ):
                yield query, request_info

    async def _fetch_listing(self, query_and_request):
        """Send one listing query; return it, whether it was capped, and its files."""
        query, request_info = query_and_request
        req_res = await self.session_with_cookies_by_chain(**request_info)
        rows = self.get_data_from_page(req_res)
        entries = [entry async for entry in self.extract_task_from_entry(rows)]
        return query, len(rows) >= LISTING_ROW_CAP, entries

    @staticmethod
    def _newest_day(entries):
        """The latest publish date among the entries, if the site gave any."""
        days = [
            datetime.datetime.fromisoformat(entry.published_at).date()
            for entry in entries
            if entry.published_at
        ]
        return max(days, default=None)

    async def _narrow_query(self, query, last_day, when_date, store_codes):
        """The queries that reach the files a capped query left out.

        ``last_day`` is the newest date in the capped response and
        ``store_codes`` caches the site's store list between calls.
        """
        if query["WFileType"] in ("", 0):  # any type
            return [{**query, "WFileType": i} for i in FILE_TYPE_IDS.values()]
        if not query["WStore"]:
            if not store_codes:
                store_codes.extend(await self._get_store_codes())
            return [{**query, "WStore": code} for code in store_codes]
        return self._next_page(query, last_day, when_date)

    def _next_page(self, query, last_day, when_date):
        """Continue a capped listing of a single file type and store.

        Without a date the site returns the newest files. With one it returns
        the files from that date on, oldest first, so moving the date forward
        pages through the history.
        """
        if isinstance(when_date, datetime.datetime):
            # only that day is wanted, and its files come first
            if last_day and last_day > when_date.date():
                return []
        elif not query["WDate"]:
            return [{**query, "WDate": HISTORY_START.strftime(QUERY_DATE_FORMAT)}]
        else:
            since = datetime.datetime.strptime(query["WDate"], QUERY_DATE_FORMAT)
            if last_day and last_day > since.date():
                return [{**query, "WDate": last_day.strftime(QUERY_DATE_FORMAT)}]
        Logger.warning(
            f"Listing is still capped at {LISTING_ROW_CAP} rows and cannot "
            f"be narrowed further, files may be missing: {query}"
        )
        return []

    async def _get_store_codes(self):
        """The store codes the site offers in its store filter."""
        response = await self.session_with_cookies_by_chain(
            self.url + "Select_Store.aspx"
        )
        # code "0" stands for "all stores"
        return [
            str(store["Kod"])
            for store in json.loads(response.text)
            if str(store["Kod"]) != "0"
        ]

    def get_data_from_page(self, req_res):
        return json.loads(req_res.text)

    def get_href_from_entry(self, entry):
        """get download link for entry (tr)"""
        return self.download_postfix + entry["FileNm"]

    def get_file_name_no_ext_from_entry(self, entry):
        """get the file name without extensions from entey (tr)"""
        return entry.split(self.download_postfix)[-1].split(".")[0]

    def get_file_size_from_entry(self, entry):
        """
        Extract file size from a JSON entry.
        Bina returns JSON objects, check for size field.
        Returns size in bytes, or None if not found.
        """
        # Bina don't support file size in the entry
        return None

    async def _resolve_url(self, file_link):
        """Resolve the download URL from Bina's redirect response."""
        response_content = await self.session_with_cookies_by_chain(file_link)
        spath = json.loads(response_content.content)
        Logger.debug(f"Found spath: {spath}")
        return spath[0]["SPath"]

    async def retrieve_file_to_memory(self, file_link, timeout=30):
        """Retrieve file from Bina website directly to memory"""
        url = await self._resolve_url(file_link)
        return await super().retrieve_file_to_memory(url, timeout=timeout)

    async def _wget_file_to_memory(self, file_link, timeout):
        url = await self._resolve_url(file_link)
        return await super()._wget_file_to_memory(url, timeout)
