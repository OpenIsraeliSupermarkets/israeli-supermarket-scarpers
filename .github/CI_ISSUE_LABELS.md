# CI Issue Labels

Scheduled runs of [`.github/workflows/test-suite.yml`](workflows/test-suite.yml) emit structured JUnit XML via pytest markers (`@pytest.mark.gov_il`, `@pytest.mark.chain`), `GovIlUnreachableError`, and `conftest.py` properties, then sync one GitHub issue per failing test group via [`.github/scripts/create_ci_issue.sh`](scripts/create_ci_issue.sh) and [`.github/scripts/classify_ci_failures.py`](scripts/classify_ci_failures.py).

Every CI-managed issue carries the `automation` label.

## Decision Matrix

| Failure kind | Day 1 | Promotion threshold | Promoted labels | Maintainer webhook | Why |
|---|---|---|---|---|---|
| Gov.il content mismatch (`test_scrapers_are_updated`, `test_update_date`, `test_page_complete_diff` content assert, and related count/date asserts) | `bug`, `gov-il-drift` | Immediate | `bug`, `gov-il-drift` | On open / reopen | Cached CPFTA page and factory listing no longer match; this is registry drift. |
| Gov.il timeout / block / 502 / missing `#content` | `investigation` | `CI_GOV_IL_DOWN_DAYS` (default `3`) | `gov-il-down` | On promotion | Reachability or WAF/502 issue, not a page change. |
| Chain `*TestCase` with `LISTING_FAILED <ChainClass>` | `investigation` | `CI_LISTING_FAILED_DAYS` (default `2`) | `error-at-the-source` | On promotion | Listing never succeeded (FTP 530, host down, timeout); outage at the source. |
| Chain `*TestCase` without `LISTING_FAILED`, and gov.il sync tests passed | `investigation` | `CI_CHAIN_DRIFT_DAYS` (default `3`) | `bug`, `chain-website-drift` | On promotion | Registry still matches, listing succeeded, and failures persisted past transient empty days. |
| Any other failing group (engine, factory, `test_main.py`, folder checks) | `bug` | Immediate | `bug` | On open / reopen | Repo test failure, not a live chain flake. |

Notes:
- `LISTING_FORMAT_DRIFT` is treated as a chain failure. If the same run also logs `LISTING_FAILED` for that chain, the `error-at-the-source` path wins for that day.
- When an issue is promoted, `investigation` is removed and the promoted label(s) are added in place.
- `gov-il-down` and `error-at-the-source` do not carry `bug`.

## Configurable Day Thresholds

Set in [`.github/workflows/test-suite.yml`](workflows/test-suite.yml) and read by `create_ci_issue.sh`:

- `CI_LISTING_FAILED_DAYS=2`
- `CI_CHAIN_DRIFT_DAYS=3`
- `CI_GOV_IL_DOWN_DAYS=3`

Gov.il content mismatch and non-chain failures are always immediate.

## Streak Rules

- Streaks count consecutive **scheduled** runs by Israel calendar date (`Asia/Jerusalem`). A second run on the same Israel date does not increment the streak.
- `workflow_dispatch` runs comment and close passing issues, but do not advance the streak.
- A cancelled or missing scheduled day pauses the streak without resetting it.
- A passing group comments and closes its open issue.
- Reopening a closed issue starts again at streak `1` (`investigation` for delayed kinds).
- State is stored in the issue body with HTML comment markers:
  - `<!-- ci-fingerprint: <hash> -->`
  - `<!-- ci-streak: <N> -->`
  - `<!-- ci-last-fail-date: <YYYY-MM-DD> -->`
  - `<!-- ci-kind: <kind> -->`
- Promotion triggers when `streak >=` the matching `CI_*_DAYS` threshold.
- For pre-existing open `[CI]` issues created before these markers existed, the first scheduled run reconstructs the initial streak from `created_at` and existing failure comments, then writes the markers and trusts them going forward.
