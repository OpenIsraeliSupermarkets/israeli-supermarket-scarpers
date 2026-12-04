"""Abstract file output interface for saving scraped files."""

import asyncio
import hashlib
import multiprocessing
from abc import ABC, abstractmethod
from typing import Any, Dict, AsyncGenerator, Optional
import os
import tempfile
from il_supermarket_scarper.utils.core.logger import Logger


def _read_umask() -> int:
    """The process umask. Reading it means setting it, so do it once at import,
    not from the download threads."""
    mask = os.umask(0)
    os.umask(mask)
    return mask


# Mode a plain open() would give a new file.
_NEW_FILE_MODE = 0o666 & ~_read_umask()


def content_sha256(content: bytes) -> str:
    """Hex digest of file bytes."""
    return hashlib.sha256(content).hexdigest()


class FileOutput(ABC):
    """Abstract base class for file output handlers."""

    @abstractmethod
    async def save_file(
        self,
        file_link: str,
        file_name: str,
        file_content: bytes,
        metadata: Optional[Dict[str, Any]] = None,
        content_digest: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Persist already-extracted bytes.

        Args:
            file_link: The URL where the file was downloaded from
            file_name: The extracted file name
            file_content: The final (extracted) file content as bytes
            metadata: Optional metadata about the file (chain_id, store_id, etc.)
            content_digest: Precomputed sha256 of ``file_content``

        Returns:
            Dict with keys: file_name, saved, error, content_sha256, metadata
        """

    @abstractmethod
    def make_sure_accassible(self):
        """create the storage path"""

    @abstractmethod
    def get_output_location(self) -> str:
        """Get a string representation of where files are being saved."""

    @abstractmethod
    def get_storage_path(self) -> str:
        """Get the file system path for storing status files and metadata."""

    @abstractmethod
    async def close(self):
        """Close the file output."""

    def close_sync(self):
        """Close the file output synchronously (no-op for non-queue outputs)."""


class DiskFileOutput(FileOutput):
    """Save files to disk (current default behavior)."""

    def __init__(self, storage_path: str, extract_gz: bool = True):
        """
        Initialize disk file output.

        Args:
            storage_path: Path where files should be saved
            extract_gz: Whether to extract .gz files after downloading
        """
        self.storage_path = storage_path
        self.extract_gz = extract_gz
        os.makedirs(storage_path, exist_ok=True)
        self._remove_partial_writes()

    async def save_file(
        self,
        file_link: str,
        file_name: str,
        file_content: bytes,
        metadata: Optional[Dict[str, Any]] = None,
        content_digest: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Write final content to disk."""
        saved = False
        error = None
        digest: Optional[str] = content_digest or content_sha256(file_content)
        file_save_path = os.path.join(self.storage_path, file_name)

        try:
            await asyncio.to_thread(self._write_file, file_save_path, file_content)
            saved = True
            Logger.debug(
                f"Saved {file_link} to {file_save_path} sha256={digest}"
            )

        except Exception as exception:  # pylint: disable=broad-except
            Logger.error(f"Error saving {file_link} to disk: {exception}")
            Logger.error_execption(exception)
            error = str(exception)
            digest = None

        return {
            "file_name": file_name,
            "saved": saved,
            "extract_successfully": True,
            "error": error,
            "content_sha256": digest,
            "metadata": metadata or {},
        }

    def make_sure_accassible(self):
        """create the storage path"""
        if not os.path.exists(self.storage_path):
            os.makedirs(self.storage_path)

    # A file being written is named ".<name>.part" until it is complete.
    PARTIAL_PREFIX = "."
    PARTIAL_SUFFIX = ".part"

    def _write_file(self, file_path: str, content: bytes):
        """Write bytes to ``file_path`` so a kill never leaves a truncated file (#253).

        The bytes go to a ".<name>.part" file in the same folder, which is then
        renamed onto the target. The rename is atomic, so the target is either
        missing or complete. The status database records the file only after
        this returns, so a file cut off by a kill is downloaded again next run.
        """
        # Step 1: write everything to a temp file next to the target.
        directory = os.path.dirname(os.path.abspath(file_path))
        fd, tmp_path = tempfile.mkstemp(
            dir=directory,
            prefix=f"{self.PARTIAL_PREFIX}{os.path.basename(file_path)}.",
            suffix=self.PARTIAL_SUFFIX,
        )
        try:
            # mkstemp creates the file 0600; keep the mode a plain open() gives.
            os.chmod(tmp_path, _NEW_FILE_MODE)
            with os.fdopen(fd, "wb") as f:
                f.write(content)
            # Step 2: put it in place in one step.
            os.replace(tmp_path, file_path)
        except BaseException:
            # Step 3: on any error, leave no temp file behind.
            try:
                os.remove(tmp_path)
            except FileNotFoundError:
                pass
            raise

    def _remove_partial_writes(self):
        """Delete ".part" files a killed process left behind (SIGKILL, OOM,
        power loss skip the cleanup in ``_write_file``)."""
        for name in os.listdir(self.storage_path):
            if name.startswith(self.PARTIAL_PREFIX) and name.endswith(
                self.PARTIAL_SUFFIX
            ):
                try:
                    os.remove(os.path.join(self.storage_path, name))
                    Logger.info(f"Removed a partial download: {name}")
                except OSError:
                    pass

    def get_output_location(self) -> str:
        """Return the disk storage path."""
        return f"disk:{self.storage_path}"

    def get_storage_path(self) -> str:
        """Return the storage path for status files and metadata."""
        return self.storage_path

    async def close(self):
        """Close the file output."""


class QueueFileOutput(FileOutput):
    """Send files to an abstract queue."""

    def __init__(
        self,
        queue_handler: "AbstractQueueHandler",
        storage_path: str = "/tmp/il_supermarket_status",
        extract_gz: bool = True,
    ):
        """
        Initialize queue file output.

        Args:
            queue_handler: An implementation of AbstractQueueHandler
            storage_path: Path for storing status files (default: /tmp/il_supermarket_status)
            extract_gz: Whether to extract compressed files before sending to queue
        """
        self.queue_handler: AbstractQueueHandler = queue_handler
        self.storage_path = storage_path
        self.extract_gz = extract_gz
        os.makedirs(storage_path, exist_ok=True)

    async def save_file(
        self,
        file_link: str,
        file_name: str,
        file_content: bytes,
        metadata: Optional[Dict[str, Any]] = None,
        content_digest: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send file to queue."""
        saved = False
        error = None
        digest: Optional[str] = content_digest or content_sha256(file_content)

        try:
            message = {
                "file_name": file_name,
                "file_link": file_link,
                "file_content": file_content,
                "content_sha256": digest,
                "metadata": metadata or {},
            }
            await self.queue_handler.send(message)
            saved = True
            Logger.debug(f"Queue {file_name} sha256={digest}")

        except Exception as exception:  # pylint: disable=broad-except
            Logger.error(f"Error sending {file_link} to queue: {exception}")
            Logger.error_execption(exception)
            error = str(exception)
            digest = None

        return {
            "file_name": file_name,
            "saved": saved,
            "extract_successfully": True,
            "error": error,
            "content_sha256": digest,
            "metadata": metadata or {},
        }

    def get_output_location(self) -> str:
        """Return the queue location."""
        return f"queue:{self.queue_handler.get_queue_name()}"

    def get_storage_path(self) -> str:
        """Return the storage path for status files and metadata."""
        return self.storage_path

    def make_sure_accassible(self):
        """create the storage path"""
        if not os.path.exists(self.storage_path):
            os.makedirs(self.storage_path)

    async def close(self):
        """Close the file output."""
        await self.queue_handler.close()
        Logger.debug("Queue handler closed")

    def close_sync(self):
        """Close the queue handler synchronously to unblock any waiting consumers."""
        self.queue_handler.close_sync()
        Logger.debug("Queue handler closed (sync)")


class AbstractQueueHandler(ABC):
    """Abstract base class for queue handlers."""

    @abstractmethod
    async def send(self, message: Dict[str, Any]) -> None:
        """
        Send a message to the queue.

        Args:
            message: Dictionary containing file_name, file_link, file_content, metadata
        """
        raise NotImplementedError

    @abstractmethod
    def get_queue_name(self) -> str:
        """Return the name/identifier of the queue."""
        raise NotImplementedError

    @abstractmethod
    async def close(self) -> None:
        """Close the queue connection."""
        raise NotImplementedError

    @abstractmethod
    def close_sync(self) -> None:
        """Close the queue connection synchronously."""
        raise NotImplementedError


class InMemoryQueueHandler(AbstractQueueHandler):
    """
    Process-safe in-memory queue for testing.
    Not suitable for production - data is lost on restart.

    Messages can be consumed as they arrive using the async generator
    returned by get_all_messages(). Works across threads and processes.
    """

    # Shared manager for creating proxy queues
    _manager = None

    @classmethod
    def _get_manager(cls):
        if cls._manager is None:
            cls._manager = multiprocessing.Manager()
        return cls._manager

    def __init__(self, queue_name: str = "default", maxsize: int = 0):
        """
        Initialize in-memory queue.

        Args:
            queue_name: Name of the queue
            maxsize: Maximum queued messages. ``0`` is unbounded. A positive
                value makes ``send`` wait until a consumer takes a message,
                so file bytes are not buffered without limit.
        """
        if not isinstance(maxsize, int) or isinstance(maxsize, bool) or maxsize < 0:
            raise ValueError(f"maxsize must be an integer >= 0, but got {maxsize}")
        self.queue_name = queue_name
        self.maxsize = maxsize
        # Use Manager queue which can be pickled and shared across processes.
        # maxsize is applied on the manager server; put() blocks when full.
        self._queue = self._get_manager().Queue(maxsize)

    async def send(self, message: Dict[str, Any]) -> None:
        """Add message to queue (process-safe).

        When ``maxsize`` is set, this waits for free space without blocking
        the event loop, so other work keeps running while the consumer catches up.
        """
        await asyncio.to_thread(self._queue.put, message)
        Logger.debug(f"Added message to in-memory queue: {message['file_name']}")

    def get_queue_name(self) -> str:
        """Return queue name."""
        return f"memory:{self.queue_name}"

    async def close(self) -> None:
        """Signal that no more messages will be sent.

        Waits until the sentinel is queued, including when the queue is full,
        so a consumer still sees end-of-stream.
        """
        await asyncio.to_thread(self._queue.put, None)

    def close_sync(self) -> None:
        """Signal that no more messages will be sent (synchronous version).

        Blocks until the sentinel is queued, including when the queue is full.
        """
        self._queue.put(None)

    async def get_all_messages(self) -> AsyncGenerator[Dict[str, Any], None]:
        """
        Async generator that yields messages as they arrive.
        Stops when close() is called. Process-safe.
        """
        loop = asyncio.get_event_loop()
        while True:
            # Run blocking get() in thread pool to not block event loop
            message = await loop.run_in_executor(None, self._queue.get)
            if message is None:
                break
            yield message
