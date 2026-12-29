# Configuration

Every setting the code reads. The package reads some settings itself, so they
apply to any program that imports it. `main.py` (the Docker image's command)
and `healthcheck.py` (the Docker image's health check) read the rest.

Where it is set: this repo has no compose file and no `.env.example`. The
Docker image (`Dockerfile`, target `prod`) sets none of these, so each one has
its default unless `docker run -e` sets it. CI sets only the ones marked below.

## Read by the package (any caller)

| Setting | Default | What it changes |
|---|---|---|
| `DISABLED_SCRAPPERS` | unset | Comma-separated scraper names. A named scraper is left out of `ScraperFactory.all_scrapers_name()` and `ScraperFactory.get()` returns `None` for it. Set in CI: `test-suite.yml` passes it to the test container (empty unless the workflow's env sets it). |
| `SCRAPER_DOWNLOAD_DEADLINE_SECONDS` | `1200` (20 min) | Time limit for one attempt at downloading one file. Each read also has its own 30 s timeout; this one ends transfers that keep trickling bytes. Applies to FTP, HTTP and the wget fallback. A value that is not a positive number falls back to the default. |
| `SCRAPER_DOWNLOAD_TOTAL_SECONDS` | `2400` (40 min) | Time limit for all attempts at one file, retry waits and the wget fallback included. When it runs out, the file is recorded as failed and the scrape moves on. |
| `SCRAPER_CHAIN_BUDGET_SECONDS` | `10800` (3 h) | Time limit for one chain's whole scrape. When it runs out, the download in flight is cut off and the remaining files are recorded as failed (`not attempted: budget_exceeded`). Other chains go on. |
| `SCRAPER_BREAKER_FAILURES` | `5` | Network failures in a row (timeouts, resets, 5xx, 429) after which a chain stops and its remaining files are recorded as failed (`not attempted: circuit_open`). A missing or refused file doesn't count. The scrape's completion status carries `stopped_reason`. |
| `SCRAPER_PATIENCE_FACTOR` | `2` | On a temporary chain-side error (for example a timeout), the scraper retries once with this many times the normal timeout. If that fails too, the chain stops for this run with `stopped_reason="temporary:<reason>"`. Values of 1 or less fall back to the default. |
| `SCRAPER_SPOOL_MIN_BYTES` | `50000000` (50 MB) | Downloads at least this big are written to a temp file instead of memory, and extracted, hashed and saved to disk in chunks. With `OUTPUT_MODE=queue` the message still carries the whole file. |
| `XML_STORE_PATH` | `dumps` | Base folder for a chain's files, used only by `get_output_folder(chain_name)` when no folder is passed. `ScarpingTask` and `main.py` always pass one, so it has no effect there. |

## Read by `main.py` (Docker image command)

| Setting | Default | What it changes |
|---|---|---|
| `ENABLED_SCRAPERS` | all active scrapers | Comma-separated scraper names (see `il_supermarket_scarper/scrappers_factory.py`). An unknown, deprecated or disabled name stops the program with `ValueError`. |
| `ENABLED_FILE_TYPES` | all file types | Comma-separated file types: `STORE_FILE`, `PRICE_FILE`, `PROMO_FILE`, `PRICE_FULL_FILE`, `PROMO_FULL_FILE` (see `il_supermarket_scarper/utils/files/file_types.py`). An unknown type stops the program. |
| `FILE_NAME_REGEX` | unset (all files) | Regular expression matched against file names with `re.search`. An invalid regex stops the program. |
| `LIMIT` | unset (no limit) | Number of files to download per scraper. Files with `NULL` or `0000000000000` in their name are downloaded too but not counted. |
| `TODAY` | unset (latest files) | The date to download files for, format `YYYY-MM-DD HH:MM`. |
| `SINGLE_PASS` | `false` | `true`/`1`: each scraper runs once and the program ends. `false`/`0`: each scraper runs again every 30 min (see Behavior in the README). Any other value stops the program. |
| `NUMBER_OF_PROCESSES` | `5` | Number of parallel processes, each running scrapers. |
| `OUTPUT_MODE` | `disk` | `disk` saves files to a folder; `queue` sends them to an in-memory queue. Any other value stops the program. |
| `STORAGE_PATH` | `dumps` | Disk mode only: base folder; each chain's files go in a sub-folder named after the chain. |
| `QUEUE_TYPE` | `memory` | Queue mode only. `memory` is the only accepted value; anything else (including `kafka`) stops the program. |
| `SCRAPING_MAX_QUEUE_SIZE` | `0` (unbounded) | Queue mode only: maximum messages held in each in-memory queue. Same as `max_queue_size` in `output_configuration`. When the cap is reached, scrapers wait for the consumer. A negative or non-integer value stops the program. |
| `STATUS_DATABASE_TYPE` | `json` | Where download status is kept: `json` (files) or `mongo`. With `mongo`, `main.py` passes no connection details, so the package connects to `localhost` with collection `scraper_status`. |
| `STATUS_DATABASE_PATH` | `dumps/status` | JSON mode only: folder for the status files. |

## Read by `healthcheck.py` (Docker health check)

`ENABLED_SCRAPERS`, `STATUS_DATABASE_TYPE` and `STATUS_DATABASE_PATH` as above, plus:

| Setting | Default | What it changes |
|---|---|---|
| `TIMEOUT_IN_SECONDS` | `1800` (30 min) | A scraper is unhealthy when its status database was last modified longer ago than this, or never. |

## Read by tests and scripts (not by the package)

| Setting | Read by | Default | What it changes |
|---|---|---|---|
| `PYTEST_WORKERS` | `Dockerfile` target `test` | `2` (set by `ENV`) | pytest-xdist workers in the test container. |
| `PYTEST_ADDOPTS` | pytest | unset | Extra pytest options. `test-suite.yml` sets it to write JUnit XML. |
| `STRESS_LIMIT`, `STRESS_SCRAPERS` | `stress_test.py` | `30`, a built-in list | Files per scraper and scrapers to profile. |
| `LATENCY_SCRAPERS`, `LATENCY_LIMIT`, `LATENCY_STATUS_SEED`, `LATENCY_REF_LABEL`, `LATENCY_GIT_SHA` | `scripts/latency_bench.py` | `all`, `20`, `5000`, `unknown`, empty | Latency benchmark inputs. Set by `latency-compare.yml`. |
| `LATENCY_MAX_REGRESSION`, `LATENCY_MAX_MEDIAN_REGRESSION`, `LATENCY_SOFT_FAIL` | `scripts/compare_latency.py` | `0.10`, `0.10`, `1` | Allowed slowdown before the comparison fails, and whether it only warns. Set by `latency-compare.yml`. |
| `BENCH_LABEL` | `scripts/bench_status_db.py` | empty | Label for the benchmark output. |
| `VALIDATE_LOG_LEVEL` | `scripts/validate_downloads.py` | `ERROR` | Log level. |
| `REACHABILITY_RUNNER` | `scripts/check_reachability.py` | `an unknown host` | Name of the host in the reachability probe. Set by `reachability.yml`. |
