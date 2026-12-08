import json
from typing import AsyncGenerator

from il_supermarket_scarper.engines.web import WebBase
from il_supermarket_scarper.engines import Bina

from il_supermarket_scarper.utils import DumpFolderNames, Logger
from il_supermarket_scarper.utils import FileEntry


class MeshnatYosef1(WebBase):
    """scraper for meshnat yoosef"""

    def __init__(self, file_output=None, status_database=None):
        super().__init__(
            DumpFolderNames.MESHMAT_YOSEF_1,
            chain_id="5144744100002",
            url="https://list-files.w5871031-kt.workers.dev/",
            file_output=file_output,
            status_database=status_database,
            listing_date_format="%Y-%m-%d %H:%M:%S",
        )

    def get_data_from_page(self, req_res):
        """The listing's file entries.

        The worker used to answer a bare JSON list; since 2026-12-05 it wraps
        it as ``{"data": [...]}`` (#266). Both are accepted. Any other shape
        raises, so a change on their side fails loudly instead of silently
        listing nothing.
        """
        response = json.loads(req_res.text)

        # Today's shape: {"data": [...]}
        if isinstance(response, dict) and isinstance(response.get("data"), list):
            return response["data"]

        # The older shape: a bare list
        if isinstance(response, list):
            return response

        # Anything else: the listing protocol changed again
        shape = (
            f"object with keys {sorted(response)}"
            if isinstance(response, dict)
            else type(response).__name__
        )
        raise ValueError(
            f"Meshnat Yosef 1 listing has an unexpected shape: {shape} "
            f"(expected a list, or an object with a 'data' list)"
        )

    def get_file_size_from_entry(self, entry):
        """
        Extract file size from a JSON entry.
        Returns size in bytes, or None if not found.
        """
        # Meshnat Yosef don't support file size in the entry
        return None

    async def extract_task_from_entry(self, all_trs) -> AsyncGenerator[FileEntry, None]:
        """extract download links, file names, and file sizes from page list"""
        for x in all_trs:
            try:
                yield FileEntry(
                    name=x["name"],
                    url=x["url"],
                    size=self.get_file_size_from_entry(x),
                    published_at=FileEntry.parse_published_at(
                        x.get("date"), self.listing_date_format
                    ),
                )
            except (AttributeError, KeyError, IndexError, TypeError) as e:
                Logger.warning(f"Error extracting task from entry: {e}")


class MeshnatYosef2(Bina):
    """scaper for Meshnat Yosef"""

    def __init__(self, file_output=None, status_database=None):
        super().__init__(
            DumpFolderNames.MESHMAT_YOSEF_2,
            chain_id=["5144744100001", "7290058289400", "2222222"],
            url_perfix="ktshivuk",
            file_output=file_output,
            status_database=status_database,
        )
