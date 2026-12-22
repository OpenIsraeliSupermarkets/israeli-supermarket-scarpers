# pylint: disable=too-many-statements
import unittest
import tempfile
import re
import os
import uuid
import json
import xml.etree.ElementTree as ET
from datetime import timedelta
import pytest
from lxml import etree
from il_supermarket_scarper.utils import (
    FileTypesFilters,
    Logger,
    DumpFolderNames,
    _testing_now,
    change_xml_encoding,
    get_output_folder,
    ScraperStatusOutput,
    DiskFileOutput,
    _now,
)
from il_supermarket_scarper.scraper_stability import ScraperStability
from il_supermarket_scarper.utils import (
    QueueFileOutput,
    InMemoryQueueHandler,
)
from il_supermarket_scarper.utils.scraping.state import FilterState, is_chain_source
from il_supermarket_scarper.utils.databases import AbstractDataBase


class _DiscardingStatusDatabase(AbstractDataBase):
    """Drops every status event.

    The default JSON database rewrites its file for each listed name, which
    takes minutes on a large listing and is not what a listing test checks.
    """

    def _do_insert_document(self, collection_name, document):
        pass

    def _do_insert_documents(self, collection_name, documents):
        pass

    def list_documents(self, collection_name):
        return []

    def _update_last_modified(self):
        pass

    def get_last_modified(self):
        return None


def make_test_case(scraper_enum, store_id, many_files=3):
    """create test suite for scraper

    ``many_files`` is how many files ``test_scrape_three`` expects; lower it for
    chains whose portal publishes fewer files.
    """

    @pytest.mark.chain
    class TestScapers(unittest.IsolatedAsyncioTestCase):
        """class with all the tests for scraper"""

        def __init__(self, name) -> None:
            super().__init__(name)
            self.scraper_enum = scraper_enum
            self.folder_name = "temp"
            self._ci_listing_failed = False

        def _delete_folder_and_sub_folder(self, download_path):
            """delete a folder and all sub-folder"""
            files_found = os.listdir(download_path)
            for file in files_found:
                file_path = os.path.join(download_path, file)
                if os.path.isdir(file_path):
                    self._delete_folder_and_sub_folder(file_path)
                    os.rmdir(file_path)
                else:
                    os.remove(file_path)

        def _delete_download_folder(self, download_path):
            """delete the download folder"""
            if os.path.isdir(download_path):
                self._delete_folder_and_sub_folder(download_path)
                os.removedirs(download_path)

        def _make_sure_filter_work(
            self,
            files_found,
            file_type=None,
            limit=None,
            store_id=None,
            when_date=None,
        ):
            """make sure the file type filter works"""
            # make sure the file type is applied
            if file_type:
                filtered_files = 0
                for f_type in file_type:
                    filtered_files += len(FileTypesFilters.filter(f_type, files_found))
                assert len(files_found) == filtered_files

            # check the store id is applied
            if store_id:
                for file in files_found:
                    assert re.compile(rf"-0*{store_id}-").search(file)

            # check the date time stamp is applied
            if when_date:
                for file in files_found:
                    assert (
                        when_date.strftime("%Y%m%d") in file
                    ), f"{when_date} not in {file}"

            # something must be there to validate the chain with
            counted = self._counted_files(files_found)
            assert counted or not files_found, f"only NULL/zero files: {files_found}"

            # check limit, which does not count NULL and all-zero files
            assert (
                limit is None or len(counted) == limit
            ), f"Found {files_found} but should hold {limit} counted files"

        def _make_sure_file_contain_chain_ids(self, chain_ids, file):
            """make sure the scraper download only the chain id"""
            found_chain_id = False
            for possible_chain_ids in chain_ids:
                if possible_chain_ids in file:
                    found_chain_id = True
            assert found_chain_id, f"should be one of {chain_ids} but {file}"

        def _counted_files(self, files):
            """the files that count toward the limit"""
            return [file for file in files if is_chain_source(file)]

        def _make_sure_file_extension_is_xml(self, file_name):
            """make sure the file extension is xml"""
            file_ext = file_name.split(".")[-1]
            assert file_ext == "xml", f" should be xml but {file_ext}, file:{file_name}"

        def _try_to_recover_xml(self, file_path):
            """try to recover the xml"""
            parser = etree.XMLParser(recover=True, encoding="utf-8")
            with open(file_path, "rb") as f:
                tree = etree.parse(f, parser)
            fixed_xml = etree.tostring(
                tree, pretty_print=True, encoding="utf-8"
            ).decode("utf-8")

            with open(file_path, "w", encoding="utf-8") as f:
                f.write(fixed_xml)

        def _make_sure_file_is_xml_readable(self, full_file_path):
            """Ensure the file is a valid XML and readable."""
            try:
                ET.parse(full_file_path)
            except ET.ParseError:
                try:
                    self._try_to_recover_xml(full_file_path)
                    ET.parse(full_file_path)
                except ET.ParseError:
                    change_xml_encoding(full_file_path)
                    ET.parse(full_file_path)

        def _make_sure_status_file_is_valid(self, dump_path):
            """
            Validate that the status JSON file matches the expected format contract.
            Will fail if format has drifted from t.json specification.
            """
            # Find the status folder (should be sibling to download_path)
            parent_path = os.path.dirname(dump_path)
            status_folder = os.path.join(parent_path, "status")

            # Status folder might not exist if collection is disabled
            assert os.path.exists(
                status_folder
            ), f"Status folder {status_folder} not found"

            # Find JSON files in status folder
            status_files = [f for f in os.listdir(status_folder) if f.endswith(".json")]

            assert len(status_files) == 1, "should be only one status file"

            # Validate each status file - will raise ValidationError if format shifted
            for status_file in status_files:
                status_file_path = os.path.join(status_folder, status_file)
                with open(status_file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                assert ScraperStatusOutput(
                    **data
                ).validate_file_status(), f"Status file {status_file} is not valid"
                Logger.info(f"Status file {status_file} validated successfully")

        async def _clean_scarpe_delete(
            self,
            scraper_enum,
            store_id=None,
            limit=None,
            file_type=None,
            when_date=None,
        ):
            with tempfile.TemporaryDirectory() as tmpdirname:
                await self.__clean_scarpe_delete(
                    scraper_enum=scraper_enum,
                    dump_path=tmpdirname,
                    store_id=store_id,
                    limit=limit,
                    file_type=file_type,
                    when_date=when_date,
                )

        async def __clean_scarpe_delete(  # pylint: disable=too-many-locals
            self,
            scraper_enum,
            dump_path="temp",
            store_id=None,
            limit=None,
            file_type=None,
            when_date=None,
        ):
            self._delete_download_folder(dump_path)
            os.makedirs(dump_path)

            if ScraperStability.is_deprecated(scraper_enum.name):
                Logger.warning(f"{scraper_enum} is deprecated.")
                return

            try:
                # Create storage path with chain subdirectory
                storage_path = get_output_folder(
                    DumpFolderNames[scraper_enum.name].value, dump_path
                )

                # Create in-memory queue handler for testing
                queue_handler = InMemoryQueueHandler(
                    queue_name=f"test_{scraper_enum.name}"
                )

                # Use QueueFileOutput instead of DiskFileOutput
                scraper = scraper_enum.value(
                    file_output=QueueFileOutput(queue_handler, storage_path)
                )

                kwarg = {
                    "limit": limit,
                    "files_types": file_type,
                    "store_id": store_id,
                    "when_date": when_date,
                    "filter_null": False,
                    "filter_zero": False,
                    "min_size": 1,
                    "max_size": 10000000,
                }

                async for _ in scraper.scrape(**kwarg):
                    pass
                if scraper.listing_failures:
                    self._ci_listing_failed = True

                # Write queued files to disk for validation
                os.makedirs(storage_path, exist_ok=True)
                async for message in queue_handler.get_all_messages():
                    file_name = message["file_name"]
                    file_content = message["file_content"]

                    # Determine file path
                    file_save_path = os.path.join(storage_path, file_name)

                    # Write file to disk
                    with open(file_save_path, "wb") as f:
                        f.write(file_content)

                files_found = os.listdir(dump_path)
                assert (
                    len(files_found) == 2
                ), "only one folder should exists and the status folder"
                assert DumpFolderNames[scraper_enum.name].value in files_found

                download_path = os.path.join(
                    dump_path, DumpFolderNames[scraper_enum.name].value
                )
                files_found = os.listdir(download_path)

                self._make_sure_status_file_is_valid(download_path)

                expected_empty = ScraperStability.is_validate_scraper_found_no_files(
                    scraper_enum.name,
                    limit=limit,
                    files_types=file_type,
                    store_id=store_id,
                    when_date=when_date,
                    utilize_date_param=scraper_enum.value.utilize_date_param,
                )
                if ScraperStability.is_always_failing(scraper_enum.name):
                    assert not files_found, (
                        f"Scraper {scraper_enum.name} expected to fail "
                        f"but returned {len(files_found)} files. "
                        "Update ScraperStability or the scraper URL."
                    )
                elif expected_empty:
                    ScraperStability.warn_if_files_found_when_empty_approved(
                        scraper_enum.name,
                        len(self._counted_files(files_found)),
                        limit=limit,
                        files_types=file_type,
                        store_id=store_id,
                        when_date=when_date,
                        utilize_date_param=scraper_enum.value.utilize_date_param,
                    )
                else:
                    self._make_sure_filter_work(
                        files_found,
                        file_type=file_type,
                        limit=limit,
                        store_id=store_id,
                        when_date=when_date,
                    )

                for file in files_found:
                    if is_chain_source(file):  # NULL/zero names can't tell
                        self._make_sure_file_contain_chain_ids(
                            scraper.get_chain_id(), file
                        )
                    self._make_sure_file_extension_is_xml(file)

                    self._make_sure_file_is_xml_readable(
                        os.path.join(download_path, file)
                    )
            finally:
                self._delete_download_folder(dump_path)

        async def _list_names(self, **kwargs):
            """names of the files the site lists; nothing is downloaded"""
            with tempfile.TemporaryDirectory() as tmpdirname:
                scraper = scraper_enum.value(
                    file_output=DiskFileOutput(storage_path=tmpdirname),
                    status_database=_DiscardingStatusDatabase(scraper_enum.name),
                )
                try:
                    return {
                        entry.name
                        async for entry in scraper.collect_files_details_from_site(
                            FilterState(), **kwargs
                        )
                    }
                finally:
                    if scraper.listing_failures:
                        self._ci_listing_failed = True
                    if os.path.exists(scraper.assigned_cookie):
                        os.remove(scraper.assigned_cookie)

        def _get_temp_folder(self):
            """get a temp folder to download the files into"""
            return self.folder_name + str(uuid.uuid4().hex)

        async def test_scrape_one(self):
            """scrape one file and make sure it exists"""
            await self._clean_scarpe_delete(scraper_enum, limit=1)

        async def test_scrape_three(self):
            """scrape three file and make sure they exists"""
            await self._clean_scarpe_delete(scraper_enum, limit=many_files)

        async def test_scrape_promo(self):
            """scrape one promo file and make sure it exists"""
            await self._clean_scarpe_delete(
                scraper_enum,
                limit=1,
                file_type=FileTypesFilters.only_promo(),
            )

        async def test_scrape_store(self):
            """scrape one store file and make sure it exists"""
            await self._clean_scarpe_delete(
                scraper_enum, limit=1, file_type=FileTypesFilters.only_store()
            )

        async def test_scrape_price(self):
            """scrape one price file and make sure it exists"""
            await self._clean_scarpe_delete(
                scraper_enum, limit=1, file_type=FileTypesFilters.only_price()
            )

        async def test_scrape_file_from_single_store(self):
            """test fetching only files from a ceriten store"""
            await self._clean_scarpe_delete(scraper_enum, store_id=store_id, limit=1)

        async def test_listing_is_complete(self):
            """a broad listing must hold every file that narrower listings find

            A site that caps or pages its responses drops files from the broad
            listing without any error. Only yesterday's files are listed, so the
            test stays quick on sites that keep months of history. It is a full
            day: early today there may be too few files to reach any cap.
            """
            if ScraperStability.is_deprecated(scraper_enum.name):
                return

            yesterday = _now() - timedelta(days=1)
            # narrow listings go first, so a file published while the test
            # runs cannot show up in them only
            narrow = set()
            for file_type in FileTypesFilters.all_types():
                narrow |= await self._list_names(
                    files_types=[file_type], when_date=yesterday
                )
            narrow |= await self._list_names(store_id=store_id, when_date=yesterday)
            broad = await self._list_names(when_date=yesterday)

            missing = sorted(narrow - broad)
            assert not missing, (
                f"{len(missing)} files are missing from the broad listing of "
                f"{len(broad)} files, for example {missing[:5]}"
            )

        async def test_scrape_file_today(self):
            """test fetching file from today"""
            await self._clean_scarpe_delete(
                scraper_enum, when_date=_testing_now(), limit=1
            )

    return TestScapers
