#!/bin/bash
# Runs every locally runnable CI check, using the same ci/*.sh scripts the
# workflows run. Each script can also be run on its own.
#
#   ci/tests.sh    → test-suite.yml
#   ci/lint.sh     → pylint.yml
#   ci/docs.sh     → docs.yml
#   ci/package.sh  → python-publish.yml (check-packages)
#
# Not run here: ci/latency-compare.sh and ci/reachability-*.sh (they take
# checkouts and output folders as arguments; see CLAUDE.md), and the checks that
# need GitHub (codeql.yml, user-validation.yml, docker-publish.yml, the PyPI upload).
#
# Usage: ./run_ci.sh [--no-cache] [--skip-tests] [--skip-lint] [--skip-docs] [--skip-package] [N]
#   N               number of pytest-xdist workers (default: 8; CI uses 2)
#   --no-cache      pass --no-cache to docker build
#   --skip-tests    skip the test stage
#   --skip-lint     skip the lint stage
#   --skip-docs     skip the docs stage
#   --skip-package  skip the package check stage

set -uo pipefail
cd "$(dirname "$0")" || exit 1

workers=8
build_flags=""
run_tests=true
run_lint=true
run_docs=true
run_package=true

for arg in "$@"; do
    case "$arg" in
        --no-cache)     build_flags="--no-cache" ;;
        --skip-tests)   run_tests=false ;;
        --skip-lint)    run_lint=false ;;
        --skip-docs)    run_docs=false ;;
        --skip-package) run_package=false ;;
        [0-9]*)         workers="$arg" ;;
    esac
done

passed=()
failed=()

run_check() { # <name> <script>
    echo
    echo "==> $1 ($2)"
    if DOCKER_BUILD_FLAGS="$build_flags" PYTEST_WORKERS="$workers" "$2"; then
        passed+=("$1")
    else
        failed+=("$1")
    fi
}

$run_tests   && run_check Tests   ci/tests.sh
$run_lint    && run_check Lint    ci/lint.sh
$run_docs    && run_check Docs    ci/docs.sh
$run_package && run_check Package ci/package.sh

echo
echo "==> Summary"
echo "Passed: ${#passed[@]}  Failed: ${#failed[@]}"
if [ ${#failed[@]} -gt 0 ]; then
    echo "Failed checks: ${failed[*]}"
    exit 1
fi
echo "All CI checks passed."
