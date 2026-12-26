#!/usr/bin/env bash
# Tests check (.github/workflows/test-suite.yml, job "build").
# Builds the Docker "test" stage and runs the pytest suite inside it.
# Needs an Israeli network: the tests download files from the live chain sites.
#
# Usage: ci/tests.sh
# Env, all optional:
#   DISABLED_SCRAPPERS   comma-separated scrapers to skip (CI leaves it empty)
#   PYTEST_WORKERS       pytest-xdist workers (the image default is 2, as in CI)
#   DOCKER_BUILD_FLAGS   extra docker build flags, e.g. --no-cache
# Writes pytest-log.txt and test-results/junit.xml at the repo root.
# Exits non-zero when the build fails, pytest fails, or the log has a FAILED/ERROR line.
set -euo pipefail
cd "$(dirname "$0")/.."

image=erlichsefi/israeli-supermarket-scarpers:test
container=scraper-test-run
results_dir="$PWD/test-results"
log_file="$PWD/pytest-log.txt"

read -r -a build_flags <<< "${DOCKER_BUILD_FLAGS:-}"
docker build ${build_flags[@]+"${build_flags[@]}"} -t "$image" --target test .
docker rm -f "$container" >/dev/null 2>&1 || true

worker_setting=()
if [ -n "${PYTEST_WORKERS:-}" ]; then
  worker_setting=(-e "PYTEST_WORKERS=$PYTEST_WORKERS")
fi

mkdir -p "$results_dir"
docker run --rm --name "$container" \
  -v "$results_dir:/results" \
  -e PYTEST_ADDOPTS="--junitxml=/results/junit.xml" \
  -e DISABLED_SCRAPPERS="${DISABLED_SCRAPPERS:-}" \
  ${worker_setting[@]+"${worker_setting[@]}"} \
  "$image" 2>&1 | tee "$log_file"

if grep -qE '^(FAILED |ERROR )' "$log_file"; then
  echo "pytest reported FAILED or ERROR lines; see $log_file" >&2
  exit 1
fi
