# pylint: disable=too-many-lines  # one engine class; #253 pushed it past 1000
from abc import ABC, abstractmethod
from dataclasses import dataclass
from html import unescape
import os
import re
import shutil
import uuid
import datetime
import asyncio
import threading
from typing import Any, AsyncGenerator, Dict, Optional
from il_supermarket_scarper.utils import (
    FileEntry,
    FileTypesFilters,
    Logger,
    ScraperStatus,
    session_with_cookies,
    url_retrieve_to_memory,
    wget_file_to_memory,
    RestartSessionError,
    DumpFolderNames,
    FileOutput,
    DiskFileOutput,
    ScrapingResult,
    async_url_connection_retry,
    content_sha256,
)
from il_supermarket_scarper.utils.scraping.state import FilterState
from il_supermarket_scarper.utils.scraping.chain_guard import (
    BUDGET_EXCEEDED,
    ChainGuard,
    is_network_failure,
)
from il_supermarket_scarper.utils.files.large_content import (
    Content,
    close_content,
)
from il_supermarket_scarper.utils.network.http_errors import (
    is_permanent_download_error,
)
from il_supermarket_scarper.utils.network.download_budget import (
    DownloadBudget,
    DownloadDeadlineExceeded,
)
from il_supermarket_scarper.utils.databases import AbstractDataBase
from il_supermarket_scarper.utils.core.async_work import run_in_daemon_thread, stream_as_completed
from il_supermarket_scarper.utils.files.gzip_utils import extract_if_compressed
from il_supermarket_scarper.utils.files.forced_downloads import ForcedDownloads
from il_supermarket_scarper.utils.files.save_policy import SavePolicy
from il_supermarket_scarper.utils.files.verified_downloads import VerifiedDownloads
from il_supermarket_scarper.utils.scraping.temporary_errors import (
    LISTING,
    NO_PATIENT_RETRY,
    TEMPORARY_PREFIX,
    ChainTemporarilyDown,
    ErrorContext,
    default_temporary_reason,
    patience_factor,
)
from .listing_check import DRIFT_MARKER, ListingFormatError

# Every failed listing request is logged with this marker (#270)
LISTING_FAILED_MARKER = "LISTING_FAILED"



@dataclass(frozen=True)
class LoginDetails:
    """Portal or FTP connection details for a scraper."""

    url: str
    username: Optional[str] = None
    password: Optional[str] = None

class Engine(ABC):  # pylint: disable=too-many-public-methods,too-many-instance-attributes
    """
    Base engine class for scraping Israeli supermarket data.

    This abstract base class provides the core functionality for downloading
    and processing files from supermarket chains. Subclasses implement
    chain-specific logic for discovering and downloading files.

    The engine supports flexible output handling (disk or queue-based) and
    provides filtering capabilities for file types, sizes, and dates.

    Note:
        Output configuration priority: If ``file_output`` is provided, it is
        used directly. Otherwise, a ``DiskFileOutput`` is created using the
        chain's default storage path from ``DumpFolderNames``.

    Example:
        Basic usage with default disk output::

            from il_supermarket_scarper.scrappers_factory import ScraperFactory
            import asyncio

            scraper_class = ScraperFactory.get(ScraperFactory.WOLT)
            scraper = scraper_class()

            async def run():
                await scraper.scrape(limit=10)

            asyncio.run(run())

        With custom output directory::

            scraper = scraper_class(folder_name="custom_output")
            asyncio.run(scraper.scrape(limit=10))

        With queue output::

            from il_supermarket_scarper.utils import QueueFileOutput, InMemoryQueueHandler

            queue = InMemoryQueueHandler("test_queue")
            output = QueueFileOutput(queue)
            scraper = scraper_class(file_output=output)
            asyncio.run(scraper.scrape(limit=10))
    """

    _DATE_PATTERN_1 = re.compile(r"-(\d{8})(\d{4})?(?=-|\.|$)")
    _DATE_PATTERN_2 = re.compile(r"-(\d{8})-(\d{6})")

    utilize_date_param = True

    def __init__(
        self,
        chain,
        chain_id,
        max_threads=10,
        file_output: Optional[FileOutput] = None,
        status_database: Optional[AbstractDataBase] = None,
        listing_date_format=None,
        listing_date_key=None,
    ):
        """
        Initialize scraper engine.

        Args:
            chain (DumpFolderNames): Chain identifier enum value.
            chain_id (str): Unique identifier for the supermarket chain.
            max_threads (int, optional): Maximum number of concurrent download
                threads. Defaults to 10.
            file_output (FileOutput, optional): Custom file output handler.
                If None, a DiskFileOutput is created using the chain's default
                storage path. Defaults to None.
            status_database (AbstractDataBase, optional): Custom status database
                handler for tracking download status. If None, defaults to a
                status subdirectory in the file output path. Defaults to None.
            listing_date_format (str, optional): strptime format for listing
                published-at timestamps. Defaults to None.
            listing_date_key (str, optional): JSON/dict key for listing date
                fields (e.g. Bina DateFile). Defaults to None.

        Note:
            If file_output is provided, it takes precedence.
            Otherwise, a DiskFileOutput is created from the chain's default path.
            If status_database is not provided, defaults to a status subdirectory
            in the parent of file_output path.
        """
        assert DumpFolderNames.is_valid_folder_name(
            chain
        ), "chain name can contain only abc and -"

        self.chain = chain
        self.chain_id = chain_id
        self.max_threads = max_threads
        # Listing pages whose format no longer fits the chain's protocol (#268)
        self.listing_drift: list = []
        # Listing requests that failed, as their stop reasons (#270)
        self.listing_failures: list = []
        self.chain_guard: Optional[ChainGuard] = None  # set per scrape (#258)
        self.listing_date_format = listing_date_format
        self.listing_date_key = listing_date_key

        # Determine storage path
        if file_output is None:
            # Create storage path from folder_name and create DiskFileOutput
            file_output = DiskFileOutput(storage_path=DumpFolderNames[chain].value)

        self.status = ScraperStatus(
            chain.value, status_database=status_database, file_output=file_output
        )
        self.verified = VerifiedDownloads(self.status.database)
        self.save_policy = SavePolicy(self.verified)
        self.forced = ForcedDownloads()

        self.assigned_cookie = f"{self.chain.name}_{uuid.uuid4()}_cookies.txt"
        self.storage_path: FileOutput = file_output
        Logger.info(
            f"Initialized {self.chain.value} scraper with"
            f"output: {self.storage_path.get_output_location()}"
            f"status database: {status_database}"
            f"file output: {file_output}"
        )

    def get_storage_path(self):
        """
        Get the storage path where downloaded files are saved.

        Returns:
            str: The storage path string from the file output handler.
        """
        return self.storage_path.get_storage_path()

    def get_login_details(self) -> LoginDetails:
        """Return connection details: url, plus username/password when set."""
        url = getattr(self, "url", None)
        if not url:
            ftp_host = getattr(self, "ftp_host", None)
            if not ftp_host:
                raise AttributeError(f"{type(self).__name__} has no login details")
            ftp_path = getattr(self, "ftp_path", "") or ""
            url = f"ftp://{ftp_host}{ftp_path}"

        return LoginDetails(
            url=url,
            username=getattr(self, "ftp_username", None) or None,
            password=getattr(self, "ftp_password", None) or None,
        )

    def is_valid_file_empty(self, file_name):
        """
        Check if a file name represents an empty/valid file.

        Args:
            file_name (str): The file name to check.

        Returns:
            bool: True if the file name is None (considered valid/empty),
                False otherwise.
        """
        return file_name is None

    def is_pass_bad_files_filter(
        self,
        file: FileEntry,
        filter_zero=False,
        filter_null=False,
        by_function=lambda x: x.name,
    ):
        """
        Check if a file passes the bad files filter.

        Filters out files containing "0000000000000" (zero files) or "NULL"
        (null files, in any letter case) based on the provided flags.

        Args:
            file (tuple[str, str]): File tuple containing (link, name).
            filter_zero (bool, optional): If True, filter out zero files.
                Defaults to False.
            filter_null (bool, optional): If True, filter out NULL files.
                Defaults to False.
            by_function (callable, optional): Function to extract the string
                to check from the file tuple. Defaults to identity function.

        Returns:
            bool: True if file passes the filter, False if it should be filtered out.
        """
        if filter_zero and "0000000000000" in by_function(file):
            return False
        if filter_null and "null" in by_function(file).lower():
            return False
        return True

    async def register_all_saw_files_on_site(
        self,
        files: AsyncGenerator[FileEntry, None],
    ) -> AsyncGenerator[FileEntry, None]:
        """register the file as saw on site"""
        with self.status.flushing():  # also when only listing, with no scrape
            async for file in files:
                self.status.register_saw_file(
                    file_name=file.name,
                    link=file.url,
                    size=file.size,
                    entry_id=file.entry_id,
                )
                yield file

    async def filter_bad_files(
        self,
        files: AsyncGenerator[FileEntry, None],
        filter_zero=False,
        filter_null=False,
        by_function=lambda x: x.name,
    ) -> AsyncGenerator[FileEntry, None]:
        """
        Filter out bad files from an async generator.

        Yields only files that pass the bad files filter.

        Args:
            files: Async generator yielding file tuples (link, name).
            filter_zero (bool, optional): Filter out zero files. Defaults to False.
            filter_null (bool, optional): Filter out NULL files. Defaults to False.
            by_function (callable, optional): Function to extract string from file tuple.
                Defaults to identity function.

        Yields:
            tuple[str, str]: File tuples that pass the filter.
        """
        async for file in files:
            if self.is_pass_bad_files_filter(
                file, filter_zero, filter_null, by_function
            ):
                yield file

    async def filter_by_store_id(
        self,
        intreable: AsyncGenerator[FileEntry, None],
        store_id=None,
        by_function=lambda x: x.name,
    ) -> AsyncGenerator[FileEntry, None]:
        """
        Filter files by store ID.

        Only yields files whose name contains the specified store ID.

        Args:
            intreable: Async generator yielding file tuples (link, name).
            store_id (str, optional): Store ID to filter by. If None, all files pass.
                Defaults to None.
            by_function (callable, optional): Function to extract string from file tuple.
                Defaults to identity function.

        Yields:
            tuple[str, str]: File tuples matching the store ID.
        """
        pattern = re.compile(rf"-0*{store_id}-")
        async for file in intreable:
            if pattern.search(by_function(file)):
                yield file

    async def filter_by_file_name_regex(
        self,
        intreable: AsyncGenerator[FileEntry, None],
        file_name_regex,
        by_function=lambda x: x.name,
    ):
        """Yield files whose name matches ``file_name_regex`` via ``re.search``."""
        pattern = self._compile_file_name_regex(file_name_regex)
        async for file in intreable:
            if pattern.search(by_function(file)):
                yield file

    async def apply_limit(
        self,
        state: FilterState,
        intreable: AsyncGenerator[FileEntry, None],
        limit=None,
        files_types=None,
        by_function=lambda x: x.name,
        store_id=None,
        when_date=None,
        file_name_regex=None,
        random_selection=False,
    ):
        """
        Apply filtering and limiting to a stream of files.

        This is a streaming version that processes files one at a time,
        applying various filters (already downloaded, identical listing
        hash, store ID, file name, file types, date) and enforcing the
        limit last so the quota is not spent on files later filters would
        drop. Duplicate FileNm values are kept when listing hash differs;
        FileOutput overwrites the disk file or re-queues under the same
        name. Identical listing hashes are dropped before download.

        Args:
            state (FilterState): State object tracking filter statistics.
            intreable: Async generator yielding file tuples (link, name).
            limit (int, optional): Maximum number of files to yield; NULL and
                all-zero names pass uncounted. Defaults to None (no limit).
            files_types (list, optional): File types to include.
                If None, all types are included. Defaults to None.
            by_function (callable, optional): Function to extract string from file tuple.
                Defaults to identity function.
            store_id (str, optional): Store ID to filter by. Defaults to None.
            when_date (datetime, optional): Date to filter files by.
                Defaults to None.
            file_name_regex (str, optional): Regex matched against file names
                with ``re.search``. Defaults to None (no name filter).
            random_selection (bool, optional): If True, randomly select files
                from the last 48 hours. Defaults to False.

        Yields:
            tuple[str, str]: Filtered file tuples.

        Note:
            If random_selection is enabled, only files from the last 48 hours
            are considered for selection.
        """

        # Stream one file at a time; date filters are online.
        async def stream_to_list(
            state: FilterState, intreable: AsyncGenerator[FileEntry, None]
        ) -> AsyncGenerator[FileEntry, None]:

            async for file in intreable:
                state.total_input += 1
                yield file

            if state.total_input == 0:
                Logger.warning(
                    f"No files to download for file files_types={files_types},"
                    f"limit={limit},store_id={store_id},when_date={when_date}"
                )

        files_list = stream_to_list(state, intreable)

        # one download per listing identity in this scrape (not per FileNm)
        unique_files = self.unique_listings(state, files_list)

        # filter files already downloaded
        intreable_: AsyncGenerator[FileEntry, None] = (
            self.verified.filter_already_downloaded(
                unique_files,
                by_function=by_function,
                is_forced=self.forced.matches,
            )
        )

        # filter by store id
        if store_id:
            intreable_ = self.filter_by_store_id(
                intreable_, store_id, by_function=by_function
            )

        if file_name_regex:
            intreable_ = self.filter_by_file_name_regex(
                intreable_, file_name_regex, by_function=by_function
            )

        # filter by file type (no limit — date and other filters still need to run)
        if files_types:
            intreable_ = self.filter_file_types(
                intreable_,
                files_types,
                by_function,
            )

        # Warning and filtering for random_selection
        if random_selection:
            Logger.warning(
                "random_selection is enabled. Will select only from files from the last 48 hours."
            )

        if isinstance(when_date, datetime.datetime):
            intreable_ = self.get_by_date(when_date, by_function, intreable_)
        elif when_date is not None:
            raise ValueError(
                f"when_date should be datetime or 'latest', got {when_date}"
            )

        if limit is not None:
            assert limit > 0, "Limit must be greater than 0"

        async for file in intreable_:
            if self.forced.matches(file):
                self.forced.mark_listed(file)
                yield file
                continue
            if limit is not None and state.file_pass_limit >= limit:
                if self.forced.pending:
                    continue
                # Stop consuming; caller should aclose upstream listing gens
                # so parallel page/branch fetches can cancel.
                break
            state.count_toward_limit(by_function(file))
            yield file

        # raise error if there was nothing to download.
        if state.file_pass_limit == 0:
            Logger.warning(
                f"No files to download for file files_types={files_types},"
                f"limit={limit},store_id={store_id},when_date={when_date}"
            )

    @staticmethod
    async def unique_listings(state: FilterState, iterable):
        """Keep the first FileEntry per listing hash in this scrape.

        Same FileNm with a different url or size is a different listing and
        is kept. Identical listings are not downloaded twice.
        """
        async for item in iterable:
            listing_hash = item.listing_hash()
            if listing_hash not in state.unique_seen:
                state.unique_seen.add(listing_hash)
                yield item

    async def filter_file_types(
        self,
        intreable: AsyncGenerator[FileEntry, None],
        files_types,
        by_function,
    ) -> AsyncGenerator[FileEntry, None]:
        """Yield files matching the requested types. Does not apply limit."""

        async for type_ in intreable:
            filename = by_function(type_)
            if any(
                FileTypesFilters.is_file_from_type(filename, file_type)
                for file_type in files_types
            ):
                yield type_

    def get_only_latest(self, by_function, intreable_):
        """get only the last version of the files"""
        groups_max = {}
        groups_value = {}
        for file in intreable_:
            name_split = by_function(file).split("-")
            store_info = "-".join(name_split[:2])
            date_info = "-".join(name_split[2:]).rsplit(".", maxsplit=1)[-1]

            if store_info not in groups_max:
                groups_max[store_info] = date_info
                groups_value[store_info] = file
            elif groups_max[store_info] < date_info:
                groups_max[store_info] = date_info
                groups_value[store_info] = file
        return list(groups_value.values())

    async def get_by_date(self, requested_date, by_function, intreable_):
        """get by date"""
        date_format = requested_date.strftime("%Y%m%d")

        async for file in intreable_:
            # StoresFull7290875100001-000-202502250510'
            # Promo7290700100008-000-207-20250224-103225
            if f"-{date_format}" in by_function(file) or self.forced.matches(file):
                yield file

    async def get_last_48_hours(self, by_function, intreable_):
        """get only files from the last 48 hours"""
        now = datetime.datetime.now()
        cutoff_time = now - datetime.timedelta(hours=48)

        groups_value = []
        for file in intreable_:
            file_name = by_function(file)
            # Extract date from filename patterns like:
            # StoresFull7290875100001-000-202502250510 (YYYYMMDDHHMM)
            # Promo7290700100008-000-207-20250224-103225 (YYYYMMDD-HHMMSS)
            # Look for date pattern YYYYMMDD followed by optional time
            # Pattern: -YYYYMMDD followed by optional HHMM, then - or end of string or .
            date_match = self._DATE_PATTERN_1.search(
                file_name
            ) or self._DATE_PATTERN_2.search(file_name)

            if not date_match:
                continue

            date_str = date_match.group(1)  # YYYYMMDD
            time_str = (date_match.group(2) or "0000")[:4]  # HHMM, default to 0000

            try:
                file_datetime = datetime.datetime.strptime(
                    f"{date_str}{time_str}", "%Y%m%d%H%M"
                )
                if file_datetime >= cutoff_time:
                    groups_value.append(file)

            except ValueError:
                continue

        return groups_value

    async def session_with_cookies_by_chain(
        self, url, method="GET", body=None, timeout=15, headers=None
    ):
        """request resource with cookie by chain name"""
        return await run_in_daemon_thread(
            session_with_cookies,
            url,
            chain_cookie_name=self.assigned_cookie,
            timeout=timeout,
            method=method,
            body=body,
            headers=headers,
        )

    async def _post_scraping(self):
        """job to do post scraping"""
        if os.path.exists(self.assigned_cookie):
            os.remove(self.assigned_cookie)
        await self.storage_path.close()

    @staticmethod
    def _compile_file_name_regex(file_name_regex):
        """Compile ``file_name_regex`` or return None when unset."""
        if not file_name_regex:
            return None
        if not isinstance(file_name_regex, str):
            raise ValueError(
                "file_name_regex must be a string or None, "
                f"not {type(file_name_regex).__name__}"
            )
        try:
            return re.compile(file_name_regex)
        except re.error as exc:
            raise ValueError(
                f"file_name_regex is not a valid regular expression: {file_name_regex}"
            ) from exc

    def _validate_scraper_params(
        self, limit=None, files_types=None, store_id=None, file_name_regex=None
    ):
        if limit and limit <= 0:
            raise ValueError(f"limit must be greater than 0, nor {limit}")
        if files_types and files_types == []:
            raise ValueError(
                f"files_types must be a list of not empty file types or 'None', not {files_types}"
            )
        if store_id and store_id <= 0:
            raise ValueError(f"store_id must be greater than 1, not {store_id}")
        self._compile_file_name_regex(file_name_regex)

    async def scrape(  # pylint: disable=too-many-locals
        self,
        state: Optional[FilterState] = None,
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
        re_download=None,
    ):
        """run the scraping logic; files matching ``re_download`` (name substrings)
        are downloaded again despite verified/date/limit/same-hash, but only if
        listed: ``files_types``/``store_id`` pre-filter the request to the site."""
        self.forced = ForcedDownloads(re_download)
        self.status.on_scraping_start(
            limit=limit,
            store_id=store_id,
            file_name_regex=file_name_regex,
            re_download=re_download,
            when_date=when_date,
            filter_null=filter_null,
            filter_zero=filter_zero,
        )
        self.verified.set_task_id(self.status.task_id)
        self._validate_scraper_params(
            limit=limit,
            files_types=files_types,
            store_id=store_id,
            file_name_regex=file_name_regex,
        )
        self.storage_path.make_sure_accassible()
        completed_successfully = True
        self.listing_drift = []
        self.listing_failures = []

        if state is None:
            state = FilterState()
        try:
            async for result in self._scrape(
                state,
                limit=limit,
                files_types=files_types,
                store_id=store_id,
                when_date=when_date,
                file_name_regex=file_name_regex,
                filter_null=filter_null,
                filter_zero=filter_zero,
                min_size=min_size,
                max_size=max_size,
                random_selection=random_selection,
            ):
                self.status.register_downloaded_file(result)
                yield result

        except Exception as e:  # pylint: disable=broad-exception-caught
            Logger.error(f"Error scraping: {e}")
            completed_successfully = False
        finally:
            if self.forced.pending:
                Logger.warning(
                    f"{self.chain.value}: requested files not listed on the site "
                    f"this run: {sorted(self.forced.pending)}"
                )
            guard = getattr(self, "chain_guard", None)
            stopped_reason = guard.stopped_reason if guard else None
            # A failed listing (#270) stops the chain too, guard or not
            if not stopped_reason and self.listing_failures:
                stopped_reason = self.listing_failures[0]
            if guard and stopped_reason:
                Logger.warning(
                    f"{self.chain.value}: scrape stopped early ({stopped_reason}); "
                    f"{guard.skipped} files not attempted"
                )
            # A drifted listing (#268), a failed listing (#270) or an early
            # stop (#258) means files may be missing: not a success
            self.status.on_scrape_completed(
                self.get_storage_path(),
                completed_successfully=completed_successfully
                and not self.listing_drift
                and not stopped_reason,
                stopped_reason=stopped_reason,
            )
            await self._post_scraping()

    @abstractmethod
    async def collect_files_details_from_site(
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
    ) -> AsyncGenerator[Any, None]:
        """Collect file details from the site.
        Should yield file details (format depends on subclass)."""
        yield

    @abstractmethod
    async def process_file(self, file_details) -> ScrapingResult:
        """
        Process a single file and return ScrapingResult.

        Args:
            file_details: File details from collect_files_details_from_site
                (format depends on subclass)

        Returns:
            ScrapingResult: Result of processing the file
        """

    async def _scrape(  # pylint: disable=too-many-locals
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
    ) -> AsyncGenerator[ScrapingResult, None]:
        """scrape the files with concurrent streaming downloads"""

        # Semaphore to limit concurrent downloads
        semaphore = asyncio.Semaphore(self.max_threads)
        # Time budget and circuit breaker for this chain (#258).
        guard = self.chain_guard = ChainGuard(self.get_chain_name())

        def failed(file_details, error, network_failure=False):
            return ScrapingResult(
                file_entry=file_details,
                downloaded=False,
                save_decision=None,
                extract_succefully=False,
                error=error,
                restart_and_retry=False,
                network_failure=network_failure,
            )

        # Helper function to process a single file with semaphore
        async def process_file_with_semaphore(file_details):
            async with semaphore:
                if guard.stop_reason():
                    return failed(file_details, guard.not_attempted_error())
                try:
                    result = await asyncio.wait_for(
                        self.process_file(file_details), timeout=guard.remaining()
                    )
                except Exception as e:  # pylint: disable=broad-except
                    if guard.stop_reason() == BUDGET_EXCEEDED:
                        # Cut off by the chain's budget, not a file error.
                        return failed(file_details, f"cut off: {BUDGET_EXCEEDED}")
                    Logger.error(f"Error in process_file: {e}")
                    self.status.register_download_fail(e, file_details)
                    result = failed(file_details, str(e), is_network_failure(e))
                guard.record(result.downloaded, result.network_failure)
                return result

        files_generator = self.collect_files_details_from_site(
            state,
            limit=limit,
            files_types=files_types,
            store_id=store_id,
            when_date=when_date,
            filter_null=filter_null,
            filter_zero=filter_zero,
            file_name_regex=file_name_regex,
            min_size=min_size,
            max_size=max_size,
            random_selection=random_selection,
        )

        # A listing error that reaches here is recorded, not just logged (#270)
        async for result in stream_as_completed(
            files_generator,
            process_file_with_semaphore,
            self.max_threads,
            work_error_prefix="Error processing download",
            on_source_error=self.report_listing_failure,
        ):
            yield result

    def report_listing_drift(self, error):
        """Log a listing that no longer fits the chain's protocol (#268).

        The scrape goes on with the other listing pages, but its status ends
        with completed_successfully=False.
        """
        self.listing_drift.append(str(error))
        Logger.error(f"{DRIFT_MARKER} {self.chain.value}: {error}")

    # ------------------------------------------- temporary errors (#270)
    def temporary_reason(self, error, context: ErrorContext) -> Optional[str]:
        """The estimated reason when ``error`` means the chain's side is down
        for a moment, or None when it doesn't.

        The default holds for every host (timeouts, resets, 5xx, 429, FTP
        4xx; an unknown listing error). An engine or a scraper overrides this
        for a pattern of its own host and calls super() for the rest.
        """
        # A page that no longer fits the protocol is drift (#268): asking
        # again gets the same page
        if isinstance(error, ListingFormatError):
            return None
        return default_temporary_reason(error, context)

    async def call_with_patience(self, request, step, where, timeout=30):
        """Run ``await request(timeout)``; retry once, longer, on a temporary
        error; if that fails too, raise ChainTemporarilyDown.

        An error that is not temporary is raised as it is.
        """
        # Step 1: the normal attempt
        try:
            return await request(timeout)
        except Exception as error:  # pylint: disable=broad-exception-caught
            reason = self.temporary_reason(error, ErrorContext(step))
            if reason is None:
                raise
            # A refused login gets the same answer a minute later (#284)
            if reason in NO_PATIENT_RETRY:
                raise ChainTemporarilyDown(reason, where) from error
            longer = timeout * patience_factor()
            Logger.warning(
                f"{self.chain.value}: {where}: temporary error ({reason}): "
                f"{error}; retrying once with a {longer:.0f} s timeout"
            )

        # Step 2: one more attempt with a longer timeout
        try:
            return await request(longer)
        except Exception as error:  # pylint: disable=broad-exception-caught
            # Step 3: still down: this chain stops for this iteration
            reason = self.temporary_reason(error, ErrorContext(step)) or reason
            raise ChainTemporarilyDown(reason, where) from error

    def stream_listing(self, source, fetch):
        """stream_as_completed for listing requests.

        A failed request is recorded with report_listing_failure, never only
        logged, so a listing that failed can't read as an empty chain (#270).
        """
        return stream_as_completed(
            source,
            fetch,
            max(1, self.max_threads),
            on_source_error=self.report_listing_failure,
            on_work_error=self.report_listing_failure,
        )

    def report_listing_failure(self, error):
        """Record a listing request that failed: the chain stops (#270).

        The files already listed finish; the ones not yet attempted are
        recorded as failed, so the next scrape() call lists again and gets
        them. The scrape ends with completed_successfully=False and the
        estimated reason as its stopped_reason.
        """
        # Step 1: a drifted page was already reported as drift (#268)
        if isinstance(error, ListingFormatError):
            return

        # Step 2: the estimated reason
        reason: Optional[str]
        if isinstance(error, ChainTemporarilyDown):
            reason = error.reason
        else:
            reason = self.temporary_reason(error, ErrorContext(LISTING))
        stop_reason = f"{TEMPORARY_PREFIX}{reason}" if reason else "listing_failed"

        # Step 3: record it in the log and the status file, and stop the
        # downloads still waiting
        self.listing_failures.append(stop_reason)
        self.status.register_listing_failed(stop_reason, error)
        Logger.error(
            f"{LISTING_FAILED_MARKER} {self.chain.value} ({stop_reason}): "
            f"{type(error).__name__}: {error}. The next scrape lists again."
        )
        guard = getattr(self, "chain_guard", None)
        if guard is not None:
            guard.stop(stop_reason, f"a listing request failed: {error}")

    def get_chain_id(self):
        """get the chain id as list"""
        if isinstance(self.chain_id, list):
            return self.chain_id
        return [self.chain_id]

    def get_chain_name(self):
        """return chain name"""
        return self.chain

    def get_file_size_from_entry(self, entry):  # pylint: disable=unused-argument
        """
        Extract file size from an entry (table row).
        Returns file size in bytes, or None if size information is not available.
        Default implementation returns None - should be overridden by subclasses.
        """
        return None

    def is_pass_file_size_filter(self, file_size, min_size=None, max_size=None):
        """check if the file size is within the range"""
        if min_size is None and max_size is None:
            return True
        # If file_size is None, we can't filter it, so keep it
        if file_size is None:
            return True
        if min_size is not None and file_size < min_size:
            return False
        if max_size is not None and file_size > max_size:
            return False
        return True

    async def filter_by_file_size(
        self,
        files: AsyncGenerator[FileEntry, None],
        min_size=None,
        max_size=None,
    ) -> AsyncGenerator[FileEntry, None]:
        """
        Filter files by size (in bytes).
        Yields filtered FileEntry instances.
        Entries with None file_size are kept by default.
        """
        async for entry in files:
            if self.is_pass_file_size_filter(entry.size, min_size, max_size):
                yield entry

    @async_url_connection_retry()
    async def retrieve_file_to_memory(self, file_link, timeout=30):
        """download file directly to memory

        If this coroutine is cancelled (the chain's budget ran out, #258), the
        download thread is told to drop its connection instead of running on.
        """
        cancelled = threading.Event()
        try:
            return await asyncio.to_thread(
                url_retrieve_to_memory,
                file_link,
                timeout=timeout,
                cancelled=cancelled,
            )
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def _wget_file_to_memory(self, file_link, timeout):
        return await wget_file_to_memory(file_link, timeout)

    async def _download_file_content(self, file_link, timeout=30):
        """Download file bytes; fall back to wget if requests fails.

        Both tries together stay inside one total budget
        (SCRAPER_DOWNLOAD_TOTAL_SECONDS, #256): requests gets one attempt
        deadline, and wget gets what is left.
        """
        file_link = unescape(file_link)
        budget = DownloadBudget(file_link)
        try:
            return await asyncio.wait_for(
                self.retrieve_file_to_memory(file_link, timeout=timeout),
                # Backstop only: url_retrieve_to_memory cuts the body off
                # itself; this also bounds e.g. Bina's URL lookup.
                timeout=budget.remaining(),
            )
        except Exception as e:  # pylint: disable=broad-except
            Logger.warning(f"Error downloading {file_link}: {e}")
            if is_permanent_download_error(e):
                raise  # wget would get the same answer (#259)
            if not shutil.which("wget"):
                raise
            if budget.spent():
                raise budget.exceeded(e) from e
            try:
                return await asyncio.wait_for(
                    self._wget_file_to_memory(file_link, timeout),
                    timeout=budget.remaining(),
                )
            except asyncio.TimeoutError as error:
                if isinstance(error, DownloadDeadlineExceeded):
                    raise  # wget's own deadline, already explained
                raise budget.exceeded(e) from error

    async def _finalize_extracted_content(
        self,
        entry: FileEntry,
        file_content: Content,
        file_name_with_ext: str,
        file_link: str = "",
        extra_metadata: Optional[dict] = None,
    ) -> ScrapingResult:
        """Extract compressed content, apply save policy, and persist.

        ``file_content`` is bytes, or a LargeContent for a big file (#260);
        any temp file is deleted here once the content is persisted.
        """
        extract_gz = getattr(self.storage_path, "extract_gz", True)
        extracted = None
        try:
            (
                extracted,
                extracted_name,
                extract_ok,
                extract_error,
            ) = await extract_if_compressed(
                file_content,
                file_name_with_ext,
                extract_gz,
            )
            return await self._persist_extracted(
                entry,
                (extracted, extracted_name, extract_ok, extract_error),
                file_link,
                extra_metadata,
            )
        finally:
            close_content(file_content)
            if extracted is not file_content:
                close_content(extracted)

    async def _persist_extracted(  # pylint: disable=too-many-locals
        self,
        entry: FileEntry,
        extraction,
        file_link: str,
        extra_metadata: Optional[dict],
    ) -> ScrapingResult:
        """Apply the save policy to extracted content and persist it."""
        file_content, extracted_name, extract_ok, extract_error = extraction
        if not extract_ok:
            return ScrapingResult(
                file_entry=entry,
                downloaded=True,
                save_decision=None,
                extract_succefully=False,
                content_sha256=None,
                error=extract_error,
                restart_and_retry=False,
                source_corrupt=False,
                saved_file_name=None,
            )

        digest = content_sha256(file_content)
        metadata = {
            "chain": self.chain.value,
            "chain_id": self.chain_id,
            "original_filename": entry.name,
            "published_at": entry.published_at,
        }
        if extra_metadata:
            metadata.update(extra_metadata)
        box: Dict[str, Any] = {"result": None}

        async def _persist(save_decision):
            persist_meta = dict(metadata)
            persist_meta["save_decision"] = getattr(
                save_decision, "value", save_decision
            )
            box["result"] = await self.storage_path.save_file(
                file_link=file_link,
                file_name=extracted_name,
                file_content=file_content,
                metadata=persist_meta,
                content_digest=digest,
            )
            # Tell the save policy whether the bytes really landed (#253).
            return bool(box["result"].get("saved"))

        save_decision = await self.save_policy.decide_and_persist(
            extracted_name,
            digest,
            entry.published_at,
            _persist,
            listing_hash=entry.listing_hash(),
            entry_id=entry.entry_id,
            force=self.forced.matches(entry),
        )
        # A failed write is a failed download, retried next run (#253).
        if box["result"] is not None and not box["result"].get("saved"):
            return ScrapingResult.not_saved(entry, save_decision, box["result"].get("error"))
        if box["result"] is not None:
            result: Dict[str, Any] = box["result"]
            result["save_decision"] = save_decision
        else:
            result = {
                "file_name": extracted_name,
                "saved": True,
                "extract_successfully": True,
                "error": None,
                "content_sha256": digest,
                "save_decision": save_decision,
                "metadata": metadata,
            }

        return ScrapingResult(
            file_entry=entry,
            downloaded=True,
            save_decision=result["save_decision"],
            extract_succefully=True,
            content_sha256=result["content_sha256"],
            error=None,
            restart_and_retry=False,
            source_corrupt=False,
            saved_file_name=extracted_name,
        )

    async def save_and_extract(  # pylint: disable=too-many-locals
        self, entry: FileEntry
    ):
        """download file and extract it (in-memory)

        Re-downloads a few times on extract failure. If extract still fails
        after full downloads, mark ``source_corrupt`` (remote file is bad).
        """

        file_link, file_name = entry.url, entry.name
        Logger.debug(f"Processing {file_link} (in-memory)")

        downloaded = False
        error = None
        restart_and_retry = False
        source_corrupt = False
        max_attempts = 3
        result = None
        saved_file_name = None
        network_failure = False

        try:
            if file_link is None:
                raise ValueError(f"File {file_name} has no download url")
            # Determine file name with extension (case-insensitive check)
            file_name_with_ext = file_name
            file_link_lower = file_link.lower()
            file_name_lower = file_name.lower()
            if file_link_lower.endswith(
                (".gz", ".xml")
            ) and not file_name_lower.endswith((".gz", ".xml")):
                file_name_with_ext = file_name + "." + file_link.split(".")[-1].lower()

            file_link = unescape(file_link)
            for attempt in range(1, max_attempts + 1):
                file_content = await self._download_file_content(file_link, timeout=30)
                downloaded = True

                if file_name_with_ext.endswith(".gz"):
                    Logger.debug(f"File size is {len(file_content)} bytes.")

                finalized = await self._finalize_extracted_content(
                    entry,
                    file_content,
                    file_name_with_ext,
                    file_link=file_link,
                )
                if finalized.extract_succefully:
                    return finalized

                error = finalized.error
                Logger.warning(
                    f"Extract failed for {file_name} "
                    f"(attempt {attempt}/{max_attempts}): {error}"
                )
                if attempt == max_attempts:
                    source_corrupt = True
                    error = (
                        f"source corrupt after {max_attempts} downloads: "
                        f"{error or 'extract failed'}"
                    )
                    Logger.error(error)

            return ScrapingResult(
                file_entry=entry,
                downloaded=downloaded,
                save_decision=None if result is None else result["save_decision"],
                extract_succefully=False,
                content_sha256=None if result is None else result["content_sha256"],
                error=error,
                restart_and_retry=False,
                source_corrupt=source_corrupt,
                saved_file_name=saved_file_name,
            )

        except RestartSessionError as exception:
            Logger.error(f"Error processing {file_link}, downloaded={downloaded}")
            Logger.error_execption(exception)
            error = str(exception)
            restart_and_retry = True
        except Exception as exception:  # pylint: disable=broad-except
            Logger.error(f"Error processing {file_link}, downloaded={downloaded}")
            Logger.error_execption(exception)
            error = str(exception)
            network_failure = is_network_failure(exception)

        return ScrapingResult(
            file_entry=entry,
            downloaded=downloaded,
            save_decision=None if result is None else result["save_decision"],
            extract_succefully=False,
            content_sha256=None if result is None else result["content_sha256"],
            error=error,
            restart_and_retry=restart_and_retry,
            source_corrupt=source_corrupt,
            saved_file_name=saved_file_name,
            network_failure=network_failure,
        )
