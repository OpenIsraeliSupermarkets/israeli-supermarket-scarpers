#!/usr/bin/env bash
# Latency compare check (.github/workflows/latency-compare.yml, job "compare").
# Benchmarks the scrapers on main and on the branch, each in its own Docker
# "base" image, using the branch's benchmark scripts for both, then fails when
# the branch is slower than the allowed regression.
# Needs an Israeli network: the benchmark downloads from the live chain sites.
#
# Usage: ci/latency-compare.sh <main-checkout> <branch-checkout> <output-dir>
#   Locally: git worktree add /tmp/scrapers-main origin/main
#            ci/latency-compare.sh /tmp/scrapers-main . latency-out
# Env, all optional (defaults are CI's):
#   LATENCY_LIMIT=20  LATENCY_SCRAPERS=all  LATENCY_STATUS_SEED=5000
#   LATENCY_MAX_REGRESSION=0.10  LATENCY_MAX_MEDIAN_REGRESSION=0.10
#   LATENCY_BASE_SHA   label for the main run (default: main)
#   LATENCY_BRANCH_SHA label for the branch run (default: the branch's HEAD)
# Writes main.json, branch.json and summary.md to <output-dir>.
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo "usage: $0 <main-checkout> <branch-checkout> <output-dir>" >&2
  exit 2
fi
main_dir="$(cd "$1" && pwd)"
branch_dir="$(cd "$2" && pwd)"
mkdir -p "$3"
out_dir="$(cd "$3" && pwd)"

limit="${LATENCY_LIMIT:-20}"
scrapers="${LATENCY_SCRAPERS:-all}"
status_seed="${LATENCY_STATUS_SEED:-5000}"
max_regression="${LATENCY_MAX_REGRESSION:-0.10}"
max_median_regression="${LATENCY_MAX_MEDIAN_REGRESSION:-0.10}"
base_sha="${LATENCY_BASE_SHA:-main}"
branch_sha="${LATENCY_BRANCH_SHA:-$(git -C "$branch_dir" rev-parse HEAD)}"

docker build -t latency-bench:main --target base "$main_dir"
docker build -t latency-bench:branch --target base "$branch_dir"

benchmark() { # <label> <git sha>
  docker run --rm \
    -e LATENCY_REF_LABEL="$1" \
    -e LATENCY_GIT_SHA="$2" \
    -e LATENCY_LIMIT="$limit" \
    -e LATENCY_SCRAPERS="$scrapers" \
    -e LATENCY_STATUS_SEED="$status_seed" \
    -v "$branch_dir/scripts:/bench:ro" \
    -v "$out_dir:/out" \
    "latency-bench:$1" \
    python /bench/latency_bench.py \
      --scrapers "$scrapers" \
      --limit "$limit" \
      --output "/out/$1.json"
}
benchmark main "$base_sha"
benchmark branch "$branch_sha"

python3 "$branch_dir/scripts/compare_latency.py" \
  --base "$out_dir/main.json" \
  --branch "$out_dir/branch.json" \
  --max-regression "$max_regression" \
  --max-median-regression "$max_median_regression" \
  --no-soft-fail \
  --summary "$out_dir/summary.md"
