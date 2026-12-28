Israel Supermarket Scraper: Clients to download the data published by the supermarkets.
=======================================
This is a scraper for ALL the supermarket chains listed in the GOV.IL site.

שקיפות מחירים (השוואת מחירים) - https://www.gov.il/he/departments/legalInfo/cpfta_prices_regulations

What it does
----
Each scraper lists the files its chain publishes today (store files, price files and promo files, update and full) and downloads the ones not downloaded before, to a folder or to a queue. The one exception: a chain whose site is down, slow or changed is recorded as failed for that run, and the other chains go on.

Inputs
----
- The chains' sites (HTTP, FTP and the chains' web APIs), one scraper per chain. The list of active scrapers is `ScraperFactory` in `il_supermarket_scarper/scrappers_factory.py`.
- A status database (JSON files or MongoDB) that records which files were already downloaded.
- The settings in [Configuration](#configuration).

Outputs
----
- Disk mode: each file is saved under `<storage path>/<chain folder>/<file name>`; `.gz` files are extracted.
- Queue mode: one message per file with `file_name`, `file_link`, `file_content` (bytes), `content_sha256` and `metadata`, in one in-memory queue per scraper, then an end-of-stream sentinel.
- The status database: one record per file (downloaded, failed and why) and one completion record per scrape, with `stopped_reason` when a chain stopped early.




[![Unit & Integration Tests](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/test-suite.yml/badge.svg?event=push)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/test-suite.yml)
[![CodeQL](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/codeql.yml/badge.svg)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/codeql.yml)
[![Pylint](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/pylint.yml/badge.svg)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/pylint.yml)
[![Publish Docker image](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/docker-publish.yml)
[![Upload Python Package](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/python-publish.yml/badge.svg)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/python-publish.yml)

## 🤗 Want to support my work?
<p align="center">
    <a href="https://buymeacoffee.com/erlichsefi" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" style="height: 60px !important;width: 217px !important;">
    </a>
</p>

Daily Automatic Testing
----
The test suite is scheduled to run daily, so you can see if the supermarket chains have changed something in their interface and the package will not work properly.

Status: [![Scheduled Tests](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/test-suite.yml/badge.svg?event=schedule)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/actions/workflows/test-suite.yml)

Notice:
- Some scrapers return no files under known conditions (for example Yellow's promo files on weekends, or the laibcatalog chains overnight). `ScraperStability` lists them; the tests accept an empty result only in those conditions. See [Stability check](#stability-check).
- Most chains' sites block access from outside of Israel. See [Running outside Israel](#running-outside-israel).
- Victory, Het Cohen and Mahsani Ashuk moved to a new source. Only the `_NEW_SOURCE` scrapers are active (`VICTORY_NEW_SOURCE`, `HET_COHEN_NEW_SOURCE`, `MAHSANI_ASHUK_NEW_SOURCE`); the legacy scrapers are deprecated.

Running outside Israel
----
A weekly job tries to download one file per chain twice, from a GitHub-hosted runner outside Israel and from the project's CI machine in Israel, and publishes the comparison. A chain that works only from Israel is geo-blocked. One that fails from Israel too is broken, so please open an issue.

[![Reachable from outside Israel](https://raw.githubusercontent.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/reports/reachability/reachability.svg)](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/blob/reports/reachability/reachability.md)

See the [per-chain table](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/blob/reports/reachability/reachability.md) (or the [raw JSON](https://raw.githubusercontent.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/reports/reachability/reachability.json)). To check your own machine, run `python -m scripts.check_reachability probe --output mine.json` and then `python -m scripts.check_reachability report --outside mine.json --output-dir reachability-out` from a clone.

If you are outside Israel:
- Run the scraper on a host in Israel, or route it through an Israeli proxy.
- Or skip scraping and use the daily published dataset on Kaggle: [erlichsefi/israeli-supermarkets-2024](https://www.kaggle.com/datasets/erlichsefi/israeli-supermarkets-2024).

--------

 

Got a question?
---------------

You can email me at erlichsefi@gmail.com

If you think you've found a bug:

- Create issue in [issue tracker](https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/issues) to see if
  it's already been reported
- Please consider solving the issue by yourself and creating a pull request.

What is il_supermarket_scarper?
-------------

One codebase with a scraper for every chain on the gov.il list.

The following code downloads all the files the chains currently publish.

**Simple disk-based scraping:**

```python
from il_supermarket_scarper import ScarpingTask

scraper = ScarpingTask()
scraper.start()
```

**Async queue-based scraping (consume files as they are downloaded):**

```python
import asyncio
from il_supermarket_scarper import ScarpingTask, ScraperFactory
from il_supermarket_scarper.utils import _now

async def main():
    scraper = ScarpingTask(
        output_configuration={
            "output_mode": "queue",
            "queue_type": "memory",
            # optional; 0 (default) is unbounded. A positive cap makes
            # scrapers wait when the consumer is slower than the downloads.
            # "max_queue_size": 8,
        },
        status_configuration={"database_type": "json", "base_path": "status_logs"},
        multiprocessing=1,
        enabled_scrapers=[ScraperFactory.BAREKET.name, ScraperFactory.VICTORY_NEW_SOURCE.name],
    )

    scraper.start(limit=1, when_date=_now())

    async def consume_queue():
        for name, file_output in scraper.consume().items():
            async for msg in file_output.queue_handler.get_all_messages():
                file_name = msg["file_name"]
                file_content = msg["file_content"]
                file_link = msg["file_link"]
                metadata = msg["metadata"]
                print(f"[{name}] {file_name} ({len(file_content)} bytes)")

    await consume_queue()
    scraper.join()

asyncio.run(main())
```

Please notice!
Since new files are constantly uploaded by the supermarket to their site, you will only get the current snapshot. In order to keep getting data, you will need to run this code more than one time to get the newly uploaded files.

Stability check
----
A scraper that is down permanently, or that you disable for your own reason, is left out of `ScraperFactory`. Deprecated chains and names listed in `DISABLED_SCRAPPERS` are not returned by `all_scrapers_name()` or `get()`.

A scraper that sometimes returns no files, or returns none only under certain conditions, stays in the factory. Use `ScraperStability` for that case. Pass the same arguments you passed to `scrape`, including `when_date` (the execution time of that run). `True` means an empty result is expected for this call.

```python
from il_supermarket_scarper import ScraperFactory, ScraperStability

name = "VICTORY_NEW_SOURCE"
scraper_cls = ScraperFactory.get(name)

# after scrape(limit=..., files_types=..., store_id=..., when_date=...)
empty_is_expected = ScraperStability.is_validate_scraper_found_no_files(
    name,
    limit=limit,
    files_types=files_types,
    store_id=store_id,
    when_date=when_date,
    utilize_date_param=scraper_cls.utilize_date_param,
)
if file_count == 0 and not empty_is_expected:
    raise RuntimeError(f"{name} produced no files")
```

Quick start
-----------

il_supermarket_scarper can be installed using pip:

    python3 -m pip install il-supermarket-scraper

If you want to run the latest version of the code, you can install it from the
repo directly:

    python3 -m pip install -U git+https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers.git
    # or if you don't have 'git' installed
    python3 -m pip install -U https://github.com/OpenIsraeliSupermarkets/israeli-supermarket-scarpers/main
    


Running Docker
-----------
The docker is designed to re-run against the same configuration: in every iteration each scraper lists the files available to download and skips a file the status database already records as downloaded (see [Behavior](#behavior)).


Build yourself:

    docker build -t erlichsefi/israeli-supermarket-scarpers --target prod .

or pull the existing image from docker hub:

    docker pull erlichsefi/israeli-supermarket-scarpers:latest


Then running it using:


    docker run  -v "./dumps:/usr/src/app/dumps" \
                -e ENABLED_SCRAPERS="BAREKET,YAYNO_BITAN" \   # see: il_supermarket_scarper/scrappers_factory.py
                -e ENABLED_FILE_TYPES="STORE_FILE" \          # see: il_supermarket_scarper/utils/files/file_types.py
                -e FILE_NAME_REGEX="PriceFull.*" \            # optional regex matched against file names
                -e LIMIT=1 \                                  # number of files you would like to download (remove for unlimited)
                -e TODAY="2024-10-23 14:35" \                 # the date to download data from
                -e SINGLE_PASS="true" \                      # run once and exit (default: repeat every 30 min)
                -e OUTPUT_MODE="disk" \                       # 'disk' (default) or 'queue' - where to save scraped files
                -e STORAGE_PATH="./dumps" \                   # (optional) custom storage path for disk mode
                erlichsefi/israeli-supermarket-scarpers

For queue output mode:

    docker run  -e OUTPUT_MODE="queue" \
                -e QUEUE_TYPE="memory" \                      # 'memory' is the only queue type
                -e SCRAPING_MAX_QUEUE_SIZE="8" \              # optional; 0 or unset is unbounded
                erlichsefi/israeli-supermarket-scarpers

The in-memory queue lives inside the container, so queue mode is useful from Python (see the async example above) more than from `docker run`. There is no Kafka output; a program that needs one reads the queue and sends the messages on.


Configuration
-----------

Every setting, its default and what it changes is in [docs/CONFIGURATION.md](docs/CONFIGURATION.md). In short:

- What to scrape: `ENABLED_SCRAPERS`, `ENABLED_FILE_TYPES`, `FILE_NAME_REGEX`, `LIMIT`, `TODAY`, `DISABLED_SCRAPPERS`.
- How it runs: `SINGLE_PASS`, `NUMBER_OF_PROCESSES`.
- Where files go: `OUTPUT_MODE` (`disk` or `queue`), `STORAGE_PATH`, `QUEUE_TYPE` (`memory` only), `SCRAPING_MAX_QUEUE_SIZE`.
- Where status is kept: `STATUS_DATABASE_TYPE` (`json` or `mongo`), `STATUS_DATABASE_PATH`.
- Limits: `SCRAPER_DOWNLOAD_DEADLINE_SECONDS`, `SCRAPER_DOWNLOAD_TOTAL_SECONDS`, `SCRAPER_CHAIN_BUDGET_SECONDS`, `SCRAPER_BREAKER_FAILURES`, `SCRAPER_PATIENCE_FACTOR`, `SCRAPER_SPOOL_MIN_BYTES`.
- Health check: `TIMEOUT_IN_SECONDS`.

`main.py` stops with `ValueError` on an unknown scraper, file type, mode or a malformed value.

The active scrapers: `BAREKET`, `YAYNO_BITAN_AND_CARREFOUR`, `CITY_MARKET_KIRYATGAT`, `CITY_MARKET_SHOPS`, `DOR_ALON`, `GOOD_PHARM`, `HAZI_HINAM`, `HET_COHEN_NEW_SOURCE`, `KESHET`, `KING_STORE`, `MAAYAN_2000`, `MAHSANI_ASHUK_NEW_SOURCE`, `NETIV_HASED`, `MESHMAT_YOSEF_1`, `MESHMAT_YOSEF_2`, `OSHER_AD`, `POLIZER`, `RAMI_LEVY`, `SALACH_DABACH`, `SHEFA_BARCART_ASHEM`, `SHUFERSAL`, `SHUK_AHIR`, `STOP_MARKET`, `SUPER_PHARM`, `SUPER_YUDA`, `SUPER_SAPIR`, `FRESH_MARKET_AND_SUPER_DOSH`, `TIV_TAAM`, `VICTORY_NEW_SOURCE`, `YELLOW`, `YOHANANOF`, `ZOL_VEBEGADOL`, `WOLT`. Deprecated scrapers (`VICTORY`, `QUIK`, `HET_COHEN`, `MAHSANI_ASHUK`, `COFIX`, `MEGA`, `CITY_MARKET_GIVATAYIM`, `CITY_MARKET_KIRYATONO`) stay in the enum for their folder names but are not run.

Behavior
-----------

- **Repeat:** with `SINGLE_PASS=false` (the `main.py` default), each scraper runs, waits 30 minutes and runs again; it stops when `LIMIT` files were downloaded, or, when `TODAY` is set, once that day has passed and a run finds no new files.
- **No re-download:** a file whose listing (file name, link and size) the status database already records is skipped; the exception is a file named in `re_download`, which is downloaded and sent again. The same file name with a different listing is downloaded and replaces the older file.
- **Filters before the limit:** `LIMIT` counts only files that pass every listing filter (already downloaded, store, file name, file type, date); files with `NULL` or `0000000000000` in their name are downloaded but not counted.
- **One file's time limit:** a download that runs past `SCRAPER_DOWNLOAD_DEADLINE_SECONDS` (one attempt) or `SCRAPER_DOWNLOAD_TOTAL_SECONDS` (all attempts) is recorded as failed, and the scraper moves to the next file.
- **One chain's time limit:** a chain that runs past `SCRAPER_CHAIN_BUDGET_SECONDS`, or has `SCRAPER_BREAKER_FAILURES` network failures in a row, stops; its remaining files are recorded as failed and the next run tries them again. Other chains go on.
- **Temporary errors:** a temporary chain-side error gets one retry with a longer timeout; if that fails, the chain stops for this run with `stopped_reason="temporary:<reason>"`. It is never read as "the chain published nothing".
- **Empty listing:** a scraper that finds no files is not disabled; `ScraperStability` says whether an empty result is expected for that call.
- **Big files:** a download of `SCRAPER_SPOOL_MIN_BYTES` or more is held in a temp file, not in memory; queue messages still carry the whole file.
- **Health check:** the Docker health check fails when any enabled scraper's status database was not modified in the last `TIMEOUT_IN_SECONDS`.

How it runs and ships
-----------

- **Run locally:** `pip install -e .`, then `python main.py` with the settings above, or use the Python examples above.
- **Tests:** `docker build -t scraper-test --target test . && docker run --rm scraper-test` runs pytest in the test image (the chain tests reach the live sites, so run them from Israel). `./run_ci.sh` runs tests, lint, docs and the package check the way CI does. `./test_e2e.sh` runs the Docker image end to end.
- **CI:** `test-suite.yml` runs the tests on every PR and push to `main`, and daily at 13:00 UTC on the project's runner in Israel; a failing chain opens or updates an issue. `pylint.yml`, `codeql.yml` and `docs.yml` run on PRs too.
- **Release:** on a Saturday or Sunday, a green scheduled test run starts `weekly-release.yml`. If `main` changed since the last `v*` tag, it bumps the patch version in `setup.py`, tags and publishes a GitHub release; otherwise it does nothing. The release triggers `python-publish.yml` (PyPI package `il-supermarket-scraper`) and `docker-publish.yml` (Docker image).
- **Reachability:** `reachability.yml` runs every Monday 06:00 UTC and publishes the report to the `reports` branch (see [Running outside Israel](#running-outside-israel)).


Contributing
------------

Help in testing, development, documentation and other tasks is
highly appreciated and useful to the project. There are tasks for
contributors of all experience levels.

If you need help getting started, don't hesitate to contact me.


Development status
------------------

Beta. Scrapers change when a chain changes its site; the daily test run shows when that happens.
