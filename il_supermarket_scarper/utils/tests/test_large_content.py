"""Large files are spooled to disk and streamed, never whole in memory (#260)."""

# pylint: disable=protected-access

import asyncio
import gzip
import io
import tracemalloc
import zipfile

import pytest

from il_supermarket_scarper.utils.files.file_output import DiskFileOutput
from il_supermarket_scarper.utils.files.gzip_utils import (
    extract_if_compressed,
    extract_large_content,
    extract_xml_from_gz_in_memory,
)
from il_supermarket_scarper.utils.files.large_content import (
    LargeContent,
    Spool,
    content_sha256,
    spool_min_bytes,
)

XML = b"<Root>" + b"<Item>123</Item>" * 5000 + b"</Root>"


def _large(data):
    spool = Spool(min_bytes=1)
    spool.write(data)
    content = spool.result()
    assert isinstance(content, LargeContent)
    return content


def _zip(data):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as the_zip:
        the_zip.writestr("file.xml", data)
    return buffer.getvalue()


def test_spool_stays_in_memory_below_the_threshold():
    """Small downloads are plain bytes, exactly as before."""
    spool = Spool(min_bytes=1000)
    spool.write(b"a" * 10)
    spool.write(b"b" * 10)
    assert spool.result() == b"a" * 10 + b"b" * 10


def test_spool_moves_to_disk_past_the_threshold():
    """Past the threshold the content is a LargeContent with the same bytes."""
    spool = Spool(min_bytes=15)
    spool.write(b"a" * 10)
    spool.write(b"b" * 10)
    with spool.result() as content:
        assert isinstance(content, LargeContent)
        assert len(content) == 20
        assert content.read_bytes() == b"a" * 10 + b"b" * 10
        assert content.head(3) == b"aaa"
        assert content_sha256(content) == content_sha256(content.read_bytes())


def test_threshold_setting(monkeypatch):
    """SCRAPER_SPOOL_MIN_BYTES sets it; junk falls back to 50 MB."""
    monkeypatch.setenv("SCRAPER_SPOOL_MIN_BYTES", "1234")
    assert spool_min_bytes() == 1234
    monkeypatch.setenv("SCRAPER_SPOOL_MIN_BYTES", "lots")
    assert spool_min_bytes() == 50_000_000


@pytest.mark.parametrize("pack", [gzip.compress, _zip], ids=["gzip", "zip"])
def test_streamed_extraction_matches_in_memory(pack):
    """Same bytes out of both extraction paths."""
    packed = pack(XML)
    with _large(packed) as source:
        extracted = extract_large_content(source, "file.gz")
    expected = extract_xml_from_gz_in_memory(packed, "file.gz")
    assert expected == XML
    got = extracted.read_bytes() if isinstance(extracted, LargeContent) else extracted
    assert got == expected


@pytest.mark.parametrize(
    "corrupt,status",
    [
        (lambda data: data[: len(data) // 2], "truncated"),
        (lambda data: data[:-8] + b"\0\0\0\0" + data[-4:], "crc_mismatch"),
    ],
    ids=["truncated", "crc"],
)
def test_streamed_extraction_classifies_bad_gzip_like_in_memory(corrupt, status):
    """A broken gzip fails with the same status in both paths."""
    broken = corrupt(gzip.compress(XML))
    with pytest.raises(ValueError, match=f"gzip {status}"):
        extract_xml_from_gz_in_memory(broken, "file.gz")
    with _large(broken) as source:
        with pytest.raises(ValueError, match=f"gzip {status}"):
            extract_large_content(source, "file.gz")


def test_extract_if_compressed_passes_uncompressed_large_content_through():
    """An XML that arrived big stays the same LargeContent."""
    with _large(XML) as source:
        content, name, ok, error = asyncio.run(
            extract_if_compressed(source, "file.xml")
        )
        assert content is source and name == "file.xml" and ok and error is None


def test_large_gzip_extracts_in_bounded_memory(monkeypatch):
    """64 MB of XML out of a gzip LargeContent with little memory."""
    monkeypatch.setenv("SCRAPER_SPOOL_MIN_BYTES", str(1024 * 1024))
    big = b"<Item>1</Item>" * (64 * 1024 * 1024 // 14)
    with _large(gzip.compress(big, compresslevel=1)) as source:
        tracemalloc.start()
        try:
            extracted = extract_large_content(source, "big.gz")
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        with extracted:
            assert len(extracted) == len(big)
            assert content_sha256(extracted) == content_sha256(big)
    assert peak < 16 * 1024 * 1024, f"peak {peak >> 20} MB"


def test_disk_output_writes_large_content(tmp_path):
    """Saving a LargeContent copies it to the file in chunks."""
    output = DiskFileOutput(str(tmp_path))
    with _large(XML) as content:
        result = asyncio.run(output.save_file("link", "file.xml", content))
    assert result["saved"]
    assert (tmp_path / "file.xml").read_bytes() == XML
    assert result["content_sha256"] == content_sha256(XML)
