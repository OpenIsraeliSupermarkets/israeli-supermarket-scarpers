"""Tests for the arguments the runner gives its scrapers."""

import tempfile
import unittest
from unittest import mock

from il_supermarket_scarper import scrapper_runner


class TestRunnerDefaults(unittest.TestCase):
    """``MainScrapperRunner.run()`` with nothing passed must be able to scrape."""

    def _task_arguments(self, **run_arguments):
        """The keyword arguments ``run`` hands to the worker pool."""
        with tempfile.TemporaryDirectory() as tmp:
            runner = scrapper_runner.MainScrapperRunner(
                enabled_scrapers=["BAREKET"],
                output_configuration={"output_mode": "disk", "base_storage_path": tmp},
                status_configuration={"database_type": "json", "base_path": tmp},
            )
            with mock.patch.object(scrapper_runner, "Manager"), mock.patch.object(
                scrapper_runner, "Pool"
            ) as pool:
                runner.run(**run_arguments)
        starmap = pool.return_value.__enter__.return_value.starmap_async
        _worker, tasks = starmap.call_args.args
        return tasks[0][1]

    def test_no_date_by_default(self):
        """The engine accepts a datetime or None; anything else stops the run."""
        self.assertIsNone(self._task_arguments()["when_date"])


if __name__ == "__main__":
    unittest.main()
