import contextlib
import os
import traceback
from typing import Optional
import uuid

from il_supermarket_scarper.utils.databases import AbstractDataBase, JsonDataBase
from il_supermarket_scarper.utils.databases.json_file import SCRAPER_BATCH_SIZE
from il_supermarket_scarper.utils.files.file_entry import FileEntry
from il_supermarket_scarper.utils.files.file_output import FileOutput

from .scraping_result import ScrapingResult
from .status import _now, log_folder_details


class ScraperStatus:
    """Journal status events (started/saw/collected/downloaded/failed)."""

    STARTED = "started"
    SAW = "saw"
    COLLECTED = "collected"
    DOWNLOADED = "downloaded"
    FAILED = "failed"
    ESTIMATED_SIZE = "estimated_size"
    LISTING_FAILED = "listing_failed"

    def __init__(
        self,
        database_name,
        status_database: Optional[AbstractDataBase] = None,
        file_output: Optional[FileOutput] = None,
        status_path: Optional[str] = None,
    ) -> None:
        self.database: AbstractDataBase
        if status_database is None:
            if status_path is None:
                if file_output is None:
                    raise ValueError(
                        "Provide status_database, status_path, or file_output"
                    )
                status_path = os.path.join(
                    os.path.dirname(file_output.get_storage_path()), "status"
                )
            self.database = JsonDataBase(
                database_name, status_path, batch_size=SCRAPER_BATCH_SIZE
            )
        else:
            self.database = status_database
        self.task_id: Optional[str] = None

    def on_scraping_start(self, limit, **additional_info):
        """Report that scraping has started."""
        self.task_id = str(uuid.uuid4())

        self._insert_global_status(
            ScraperStatus.STARTED,
            limit=limit,
            **additional_info,
        )
        self.flush()  # show right away that a run began

    def flush(self):
        """Persist the status events still held for a batched write."""
        self.database.flush()

    @contextlib.contextmanager
    def flushing(self):
        """Persist held events on leaving the block, however it is left."""
        try:
            yield
        finally:
            self.flush()

    def register_saw_file(
        self,
        file_name,
        link,
        size,
        entry_id=None,
        **additional_info,
    ):
        """Report that file details have been collected."""
        self._insert_event(
            ScraperStatus.SAW,
            file_name=file_name,
            link=link,
            size=size,
            entry_id=entry_id,
            **additional_info,
        )

    def register_collected_file(
        self,
        file_name_collected_from_site,
        link_collected_from_site=None,
        entry_id=None,
        **additional_info,
    ):
        """Report that file details have been collected."""

        self._insert_event(
            ScraperStatus.COLLECTED,
            file_name=file_name_collected_from_site,
            link_collected=link_collected_from_site,
            entry_id=entry_id,
            **additional_info,
        )

    def register_downloaded_file(self, results: ScrapingResult):
        """Report that the file has been downloaded (event journal only)."""
        event_data = {
            "file_name": results.file_name,
            "entry_id": results.file_entry.entry_id,
            "downloaded_successfully": results.downloaded,
            "extracted_successfully": results.extract_succefully,
            "error_message": results.error,
            "restart_and_retry": results.restart_and_retry,
            "content_sha256": results.content_sha256,
            "save_decision": results.save_decision,
        }
        self._insert_event(ScraperStatus.DOWNLOADED, **event_data)

    def on_scrape_completed(
        self,
        folder_name: str,
        completed_successfully: bool = True,
        stopped_reason: Optional[str] = None,
    ):
        """Report when scraping is completed (``stopped_reason``: #258)."""
        try:
            self._insert_global_status(
                ScraperStatus.ESTIMATED_SIZE,
                folder_size=log_folder_details(folder_name),
                completed_successfully=completed_successfully,
                stopped_reason=stopped_reason,
            )
        finally:
            self.flush()

    def register_listing_failed(self, stopped_reason: str, error):
        """Report that a listing request failed, so the run's files are unknown.

        Written at once, so a failed listing never reads as one with 0 files.
        """
        try:
            self._insert_global_status(
                ScraperStatus.LISTING_FAILED,
                stopped_reason=stopped_reason,
                error_type=type(error).__name__,
                error_message=str(error),
            )
        finally:
            self.flush()

    def register_download_fail(self, error, file_details):
        """report when the scraping in failed

        file_details is the FileEntry the engine was processing.
        """
        file_name = "unknown"
        entry_id = download_url = None
        if isinstance(file_details, FileEntry):
            file_name = file_details.name
            entry_id = file_details.entry_id
            download_url = file_details.url

        self._insert_event(
            ScraperStatus.FAILED,
            execption=str(error),
            traceback=traceback.format_exc(),
            download_url=download_url,
            file_name=file_name,
            entry_id=entry_id,
        )

    def _insert_global_status(self, status, **additional_info):
        """Insert a global status update (started, listing_failed, estimated_size)."""
        document = {
            "status": status,
            "system_timestamp": _now(),
            "task_id": self.task_id,
            **additional_info,
        }
        self.database.insert_document("global_status", document)

    def _insert_event(self, status, **additional_info):
        """Insert an event update (collected, downloaded, failed)."""
        document = {
            "status": status,
            "system_timestamp": _now(),
            "task_id": self.task_id,
            **additional_info,
        }
        self.database.insert_document("events", document)
