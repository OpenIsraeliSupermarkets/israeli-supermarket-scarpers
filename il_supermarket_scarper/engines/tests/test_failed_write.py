"""A file whose write fails is reported as failed and downloaded again (#253).

Before: the save policy recorded the file as verified even when the write
failed, so the next run skipped its listing and the file was never stored.
"""

import tempfile
import unittest

from il_supermarket_scarper.engines.tests.test_re_download import (
    PRICE,
    _OfflineEngine,
    _scrape,
)


class _FailingOnceQueue:
    """Raises on the first send (a disk-full or queue-down stand-in), then works."""

    def __init__(self, queue):
        self.queue = queue
        self.failed = False

    async def send(self, message):
        """Fail the first time, then pass the message on."""
        if not self.failed:
            self.failed = True
            raise OSError(28, "No space left on device")
        await self.queue.send(message)

    def get_queue_name(self):
        """Same name as the wrapped queue."""
        return self.queue.get_queue_name()

    async def close(self):
        """Nothing to release."""

    def close_sync(self):
        """Nothing to release."""


class TestFailedWrite(unittest.IsolatedAsyncioTestCase):
    """The first write fails; the next run must store the file."""

    async def test_failed_write_is_reported_and_retried(self):
        """Run 1 reports the failure; run 2 downloads and stores the file."""
        with tempfile.TemporaryDirectory() as tmp:
            engine = _OfflineEngine(tmp, [PRICE])
            engine.storage_path.queue_handler = _FailingOnceQueue(engine.queue)

            # Run 1: the write fails, and the result says so.
            first = await _scrape(engine)
            self.assertEqual(len(first), 1)
            self.assertFalse(first[0].downloaded)
            self.assertIn("No space left", first[0].error)
            self.assertEqual(engine.queue.sent, [])

            # Run 2: the listing wasn't recorded as verified, so it's fetched again.
            second = await _scrape(engine)
            self.assertEqual([r.file_name for r in second], [f"{PRICE}.xml"])
            self.assertIsNone(second[0].error)
            self.assertEqual(engine.queue.sent, [f"{PRICE}.xml"])

            # Run 3: now it is verified and skipped as usual.
            self.assertEqual(await _scrape(engine), [])


if __name__ == "__main__":
    unittest.main()
