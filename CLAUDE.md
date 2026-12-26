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

Draft-first rule: open every PR as a draft. A draft is where the planned change is discussed with Sefi, and no CI runs on it. Mark the PR ready for review only after Sefi approves the plan; that starts the checks below. Run the local commands first, so CI only confirms what you already checked. Read CI results with `gh api` (check runs and job logs) and never re-run or restart a workflow without asking Sefi.

`./run_ci.sh 2` runs Tests, Lint, Docs and Package in one go (`2` = CI's worker count; the script default is 8). Skip stages with `--skip-tests`, `--skip-lint`, `--skip-docs`, `--skip-package`.

- **Tests** (`test-suite.yml` / `build`, self-hosted `[self-hosted, ci]` in Israel): builds the `test` Docker stage and runs the full pytest suite against the live chain sites. Needs: Israeli network. `DISABLED_SCRAPPERS` is empty in CI.
  ```bash
  docker build -t erlichsefi/israeli-supermarket-scarpers:test --target test .
  docker run --rm --name scraper-test-run -e DISABLED_SCRAPPERS= erlichsefi/israeli-supermarket-scarpers:test
  ```
- **Lint** (`pylint.yml` / `build`, GitHub-hosted): pylint plus mypy in the `lint` Docker stage.
  ```bash
  docker build --target lint -t lint-image . && docker run --rm lint-image
  ```
- **Docs** (`docs.yml` / `docs`, GitHub-hosted): Sphinx build with warnings as errors (`-W`), Python 3.11.
  ```bash
  pip install -r requirements-dev.txt && pip install -e .
  rm -rf docs/source/api && (cd docs && sphinx-apidoc -o source/api ../il_supermarket_scarper --separate --force && make html SPHINXOPTS="-W")
  ```
- **Package** (`python-publish.yml` / `check-packages`, GitHub-hosted): checks `setup.py` lists every package, then builds the sdist and wheel.
  ```bash
  pip install build setuptools && python scripts/check_setup_packages.py && python -m build
  ```
- **Latency compare** (`latency-compare.yml` / `compare`, self-hosted `[self-hosted, ci]` in Israel): benchmarks every active chain (20 files each) on main and on the branch; fails when the median chain is more than 10% slower. Needs: Israeli network.
  ```bash
  git fetch origin main && git worktree add /tmp/scrapers-main origin/main
  docker build -t latency-bench:main --target base /tmp/scrapers-main && docker build -t latency-bench:branch --target base .
  mkdir -p latency-out
  for ref in main branch; do docker run --rm -e LATENCY_REF_LABEL=$ref -e LATENCY_LIMIT=20 -e LATENCY_SCRAPERS=all -e LATENCY_STATUS_SEED=5000 \
    -v "$PWD/scripts:/bench:ro" -v "$PWD/latency-out:/out" latency-bench:$ref \
    python /bench/latency_bench.py --scrapers all --limit 20 --output /out/$ref.json; done
  python3 scripts/compare_latency.py --base latency-out/main.json --branch latency-out/branch.json \
    --max-regression 0.10 --max-median-regression 0.10 --no-soft-fail --summary latency-out/summary.md
  ```
- **Reachability** (`reachability.yml` / `probe-outside` GitHub-hosted, `probe-israel` self-hosted `[self-hosted, ci]` in Israel, `report` GitHub-hosted; runs only when `scripts/check_reachability.py` or `.github/workflows/reachability.yml` changes): probes every scraper from outside and inside Israel and builds the comparison report. Needs: an Israeli network for the Israel probe and a non-Israeli network for the outside probe. Nothing is published from a PR.
  ```bash
  pip install -e . && python -m scripts.check_reachability probe --scrapers all --output probes/israel.json
  # repeat from a machine outside Israel with --output probes/outside.json, then:
  python -m scripts.check_reachability report --outside probes/outside.json --israel probes/israel.json --output-dir reachability-out
  ```

No local equivalent:
- **CodeQL** (`codeql.yml`): GitHub's static security analysis of the Python code.
- **Restricted authors** (`user-validation.yml`): fails the PR if a commit author is on the `IGNORE_USERS` secret list.

`cancel-closed-pr-runs.yml` cancels a PR's running checks when the PR is closed or turned back into a draft.
