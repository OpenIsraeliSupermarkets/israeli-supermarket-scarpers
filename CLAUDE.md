# Repository rules

@.cursor/rules/scraper-listing-contract.mdc
@.cursor/rules/apply-limit-after-filters.mdc
@.cursor/rules/keep-historical-chain-ids.mdc
@.cursor/rules/chain-protocol-drift.mdc
@.cursor/rules/scraper-resilience-contract.mdc
@.cursor/rules/scraper-temporary-errors.mdc

## Shared process

Shared process, engineering standards and skills live in OpenIsraeliSupermarkets/root: see its CLAUDE.md, `process/factory.md` and `standards/engineering.md`.

## CI checks

Draft-first rule: open every PR as a draft. A draft is where the planned change is discussed with Sefi, and no CI runs on it. Mark the PR ready for review only after Sefi approves the plan; that starts the checks below. Run the scripts first, so CI only confirms what you already checked. Read CI results with `gh api` (check runs and job logs) and never re-run or restart a workflow without asking Sefi.

Every CI check runs one script in `ci/`, and the workflow calls that same script. Run the script; never copy the workflow's steps by hand. Each script's header says what it needs (env vars, arguments, network). When you change a check, change its script, not the workflow. The workflow keeps only what needs GitHub: checkout, Python setup, runner disk cleanup, artifacts, PR comments.

| Check | Workflow | Script | Needs |
|---|---|---|---|
| Tests | `test-suite.yml` | `ci/tests.sh` | Docker, Israeli network |
| Lint | `pylint.yml` | `ci/lint.sh` | Docker |
| Docs | `docs.yml` | `ci/docs.sh` | Python 3.11 |
| Package | `python-publish.yml` (check-packages) | `ci/package.sh` | Python |
| Latency compare | `latency-compare.yml` | `ci/latency-compare.sh <main-checkout> <branch-checkout> <out-dir>` | Docker, Israeli network, a worktree of main |
| Reachability (only when its script or workflow changes) | `reachability.yml` | `ci/reachability-probe.sh <outside\|israel> <out.json>`, then `ci/reachability-report.sh <probes-dir> <out-dir>` | one probe from outside Israel, one from inside |

`./run_ci.sh 2` runs Tests, Lint, Docs and Package in one go (`2` = CI's worker count; the default is 8). Skip stages with `--skip-tests`, `--skip-lint`, `--skip-docs`, `--skip-package`.

No local equivalent:
- **CodeQL** (`codeql.yml`): GitHub's static security analysis of the Python code.
- **Restricted authors** (`user-validation.yml`): fails the PR if a commit author is on the `IGNORE_USERS` secret list.

`cancel-closed-pr-runs.yml` cancels a PR's running checks when the PR is closed or turned back into a draft.
