Israel Supermarket Scraper: Clients to download the data published by the supermarkets.
=======================================
This is a scraper for ALL the supermarket chains listed in the GOV.IL site.

שקיפות מחירים (השוואת מחירים) - https://www.gov.il/he/departments/legalInfo/cpfta_prices_regulations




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
- Bareket and Quik are flaky! They will not fail the testing framework, but you can still use them.
- Most chains' sites block access from outside of Israel. See [Running outside Israel](#running-outside-israel).
- Some chains (Victory, Mahsani Ashuk) have both a legacy source and a new API-based source. Use the `_NEW_SOURCE` variant (e.g. `VICTORY_NEW_SOURCE`, `MAHSANI_ASHUK_NEW_SOURCE`) if the primary scraper stops finding files.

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

There are a lot of projects in GitHub trying to scrape the supermarket data, but most of them are not stable or haven't been updated for a while, it's about time there will be one codebase that does the work completely. 

You only need to run the following code to get all the data currently shared by the supermarkets.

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
The docker is designed to re-run against the same configuration, in every iteration the scraper will collect the files available to download and check if the file already exists before fetching it, either by scanning the dump folder, or checking the mongo/status files.


Build yourself:

    docker build -t erlichsefi/israeli-supermarket-scarpers --target prod .

or pull the existing image from docker hub:

    docker pull erlichsefi/israeli-supermarket-scarpers:latest


Then running it using:


    docker run  -v "./dumps:/usr/src/app/dumps" \
                -e ENABLED_SCRAPERS="BAREKET,YAYNO_BITAN" \   # see: il_supermarket_scarper/scrappers_factory.py
                -e ENABLED_FILE_TYPES="STORE_FILE" \          # see: il_supermarket_scarper/utils/file_types.py
                -e FILE_NAME_REGEX="PriceFull.*" \            # optional regex matched against file names
                -e LIMIT=1 \                                  # number of files you would like to download (remove for unlimited)
                -e TODAY="2024-10-23 14:35" \                 # the date to download data from
                -e OUTPUT_MODE="disk" \                       # 'disk' (default) or 'queue' - where to save scraped files
                -e STORAGE_PATH="./dumps" \                   # (optional) custom storage path for disk mode
                erlichsefi/israeli-supermarket-scarpers

For queue output mode:

    docker run  -e OUTPUT_MODE="queue" \
                -e QUEUE_TYPE="memory" \                      # 'memory' (for testing) or 'kafka'
                -e SCRAPING_MAX_QUEUE_SIZE="8" \              # optional; 0 or unset is unbounded
                erlichsefi/israeli-supermarket-scarpers

For Kafka queue output:

    docker run  -e OUTPUT_MODE="queue" \
                -e QUEUE_TYPE="kafka" \
                -e KAFKA_BOOTSTRAP_SERVERS="localhost:9092" \ # Kafka bootstrap servers
                erlichsefi/israeli-supermarket-scarpers


Environment Variables
-----------

The following environment variables can be used to configure the scraper:

### General Configuration
- `ENABLED_SCRAPERS`: Comma-separated list of scrapers to enable. See `il_supermarket_scarper/scrappers_factory.py` for all available scrapers. Current options include:
  `BAREKET`, `YAYNO_BITAN_AND_CARREFOUR`, `COFIX`, `CITY_MARKET_KIRYATGAT`, `CITY_MARKET_SHOPS`, `DOR_ALON`, `GOOD_PHARM`, `HAZI_HINAM`, `HET_COHEN`, `KESHET`, `KING_STORE`, `MAAYAN_2000`, `MAHSANI_ASHUK`, `MAHSANI_ASHUK_NEW_SOURCE`, `NETIV_HASED`, `MESHMAT_YOSEF_1`, `MESHMAT_YOSEF_2`, `OSHER_AD`, `POLIZER`, `RAMI_LEVY`, `SALACH_DABACH`, `SHEFA_BARCART_ASHEM`, `SHUFERSAL`, `SHUK_AHIR`, `STOP_MARKET`, `SUPER_PHARM`, `SUPER_YUDA`, `SUPER_SAPIR`, `FRESH_MARKET_AND_SUPER_DOSH`, `QUIK`, `TIV_TAAM`, `VICTORY`, `VICTORY_NEW_SOURCE`, `YELLOW`, `YOHANANOF`, `ZOL_VEBEGADOL`, `WOLT`
- `ENABLED_FILE_TYPES`: Comma-separated list of file types to download (e.g., "STORE_FILE,PRICE_FILE"). See `il_supermarket_scarper/utils/file_types.py` for all available types.
- `FILE_NAME_REGEX`: Regular expression matched against file names with `re.search`. If unset, all discovered files are eligible.
- `LIMIT`: Maximum number of files to download (optional, no limit if not specified). Files with `NULL` or `0000000000000` in their name are downloaded too but not counted.
- `NUMBER_OF_PROCESSES`: Number of parallel processes to use (default: 5).
- `TODAY`: Date to download data from, in format "YYYY-MM-DD HH:MM" (e.g., "2024-10-23 14:35").
- `SCRAPER_DOWNLOAD_DEADLINE_SECONDS`: Time limit for one attempt at downloading one file (default: `1200`, 20 min). Each read also has its own 30 s timeout; this one ends transfers that keep trickling bytes. Applies to FTP, HTTP and the wget fallback.
- `SCRAPER_DOWNLOAD_TOTAL_SECONDS`: Time limit for all attempts at one file, retry waits and the wget fallback included (default: `2400`, 40 min). When it runs out the file is recorded as failed and the scrape moves on.
- `SCRAPER_SPOOL_MIN_BYTES`: Downloads at least this big (default: `50000000`, 50 MB) are written to a temp file instead of memory, and extracted, hashed and saved to disk in chunks. With `OUTPUT_MODE=queue` the message still carries the whole file.
- `SCRAPER_CHAIN_BUDGET_SECONDS`: Time limit for one chain's whole scrape (default: `10800`, 3 h). When it runs out, the download in flight is cut off and the remaining files are recorded as failed (`not attempted: budget_exceeded`); other chains go on.
- `SCRAPER_BREAKER_FAILURES`: Network failures in a row (timeouts, resets, 5xx, 429) after which a chain stops and its remaining files are recorded as failed (`not attempted: circuit_open`) (default: `5`). A missing or refused file doesn't count. The scrape's completion status carries `stopped_reason`.

### Output Configuration
- `OUTPUT_MODE`: Where to save scraped files (default: "disk")
  - `disk`: Save files to local filesystem
  - `queue`: Send files to a message queue

#### Disk Output Mode (default)
- `STORAGE_PATH`: Custom storage path for files (optional, uses default if not specified).

#### Queue Output Mode
- `QUEUE_TYPE`: Type of queue to use (required when OUTPUT_MODE="queue")
  - `memory`: In-memory queue (useful for testing)
  - `kafka`: Apache Kafka message queue
- `SCRAPING_MAX_QUEUE_SIZE`: Maximum messages held in the in-memory queue (default: `0`, unbounded). Same as `max_queue_size` in `output_configuration`. When the cap is reached, scrapers wait for the consumer instead of keeping every downloaded file in memory. The end-of-stream sentinel is still queued once a slot frees.


##### Kafka Queue
- `KAFKA_BOOTSTRAP_SERVERS`: Kafka bootstrap servers (default: "localhost:9092").


Contributing
------------

Help in testing, development, documentation and other tasks is
highly appreciated and useful to the project. There are tasks for
contributors of all experience levels.

If you need help getting started, don't hesitate to contact me.


Development status
------------------

IL SuperMarket Scraper is beta software, as far as i see devlopment stoped until new issues will be found.
