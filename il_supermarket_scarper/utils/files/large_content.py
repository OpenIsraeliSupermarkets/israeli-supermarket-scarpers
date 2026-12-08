"""File content that may be too big for memory (#260).

Downloads write into a Spool. Up to SCRAPER_SPOOL_MIN_BYTES it stays in
memory and comes back as plain ``bytes``, as before. Past that it moves to an
anonymous temp file, and the download returns a LargeContent instead.
Extraction, hashing and saving to disk then stream it in chunks, so memory
stays bounded however big the file is. See
.cursor/rules/scraper-resilience-contract.mdc, characteristic 8.
"""

import hashlib
import io
import os
import shutil
import tempfile
from typing import BinaryIO, Iterator, Optional, Union

DEFAULT_SPOOL_MIN_BYTES = 50_000_000
CHUNK_BYTES = 1024 * 1024


def spool_min_bytes() -> int:
    """Files at least this big are kept on disk, not in memory."""
    try:
        value = int(os.environ.get("SCRAPER_SPOOL_MIN_BYTES", ""))
    except ValueError:
        return DEFAULT_SPOOL_MIN_BYTES
    return value if value > 0 else DEFAULT_SPOOL_MIN_BYTES


class LargeContent:
    """File content held in a temp file. Close it when done (or use ``with``)."""

    def __init__(self, fileobj: BinaryIO, size: int):
        self._file = fileobj
        self.size = size

    def __len__(self) -> int:
        return self.size

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def open(self) -> BinaryIO:
        """The underlying file, rewound to the start."""
        self._file.seek(0)
        return self._file

    def head(self, length: int) -> bytes:
        """The first ``length`` bytes."""
        return self.open().read(length)

    def chunks(self) -> Iterator[bytes]:
        """The content, CHUNK_BYTES at a time."""
        source = self.open()
        while True:
            chunk = source.read(CHUNK_BYTES)
            if not chunk:
                return
            yield chunk

    def copy_to(self, target: BinaryIO):
        """Write the whole content into ``target``."""
        shutil.copyfileobj(self.open(), target, CHUNK_BYTES)

    def read_bytes(self) -> bytes:
        """The whole content in memory (only for outputs that need bytes)."""
        return self.open().read()

    def close(self):
        """Delete the temp file."""
        self._file.close()


Content = Union[bytes, LargeContent]


class Spool:
    """A write target that moves from memory to a temp file past a size."""

    def __init__(self, min_bytes: Optional[int] = None):
        self.min_bytes = spool_min_bytes() if min_bytes is None else min_bytes
        self.size = 0
        self._memory: Optional[io.BytesIO] = io.BytesIO()
        self._file: Optional[BinaryIO] = None

    def write(self, data: bytes):
        """Append ``data``; move to disk once the size passes the threshold."""
        if self._file is None and self.size + len(data) >= self.min_bytes:
            self._file = tempfile.TemporaryFile()  # pylint: disable=consider-using-with
            assert self._memory is not None
            self._file.write(self._memory.getbuffer())
            self._memory = None
        target = self._file if self._file is not None else self._memory
        assert target is not None
        target.write(data)
        self.size += len(data)

    def tell(self) -> int:
        """Bytes written so far."""
        return self.size

    def result(self) -> Content:
        """The content: ``bytes`` if small, else a LargeContent."""
        if self._file is not None:
            return LargeContent(self._file, self.size)
        assert self._memory is not None
        return self._memory.getvalue()

    def discard(self):
        """Drop whatever was written (on error)."""
        if self._file is not None:
            self._file.close()
        self._memory = None


def content_head(content: Content, length: int) -> bytes:
    """The first ``length`` bytes of either kind of content."""
    if isinstance(content, LargeContent):
        return content.head(length)
    return content[:length]


def content_sha256(content: Content) -> str:
    """Hex sha256 of either kind of content, streaming a LargeContent."""
    if not isinstance(content, LargeContent):
        return hashlib.sha256(content).hexdigest()
    digest = hashlib.sha256()
    for chunk in content.chunks():
        digest.update(chunk)
    return digest.hexdigest()


def close_content(content: Optional[Content]):
    """Delete a LargeContent's temp file; plain bytes need nothing."""
    if isinstance(content, LargeContent):
        content.close()
