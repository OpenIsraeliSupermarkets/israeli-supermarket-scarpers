#!/usr/bin/env bash
# Reachability probe (.github/workflows/reachability.yml, jobs "probe-outside"
# and "probe-israel"). Probes every scraper's site and writes a JSON result.
#   outside: runs on the host Python, from a network outside Israel.
#   israel:  runs in the Docker "base" image, from a network inside Israel.
#
# Usage: ci/reachability-probe.sh <outside|israel> <output-json>
# Env, optional:
#   SCRAPERS             comma-separated scraper names, or all (default: all)
#   REACHABILITY_RUNNER  where the probe ran, written into the result
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$#" -ne 2 ]; then
  echo "usage: $0 <outside|israel> <output-json>" >&2
  exit 2
fi
network="$1"
output_name="$(basename "$2")"
mkdir -p "$(dirname "$2")"
output_dir="$(cd "$(dirname "$2")" && pwd)"
scrapers="${SCRAPERS:-all}"

case "$network" in
  outside)
    python -m pip install --upgrade pip
    python -m pip install -e .
    REACHABILITY_RUNNER="${REACHABILITY_RUNNER:-local machine outside Israel}" \
      python -m scripts.check_reachability probe \
        --scrapers "$scrapers" --output "$output_dir/$output_name"
    ;;
  israel)
    image="reachability-probe:${GITHUB_RUN_ID:-local}"
    docker build -t "$image" --target base .
    cleanup() {
      # The probe runs as root (python lives under /root/.pyenv); hand the
      # output back to this user so the next checkout can clean it.
      docker run --rm --entrypoint chown -v "$output_dir:/out" \
        "$image" -R "$(id -u):$(id -g)" /out || true
      docker rmi "$image" >/dev/null 2>&1 || true
    }
    trap cleanup EXIT
    docker run --rm \
      -e REACHABILITY_RUNNER="${REACHABILITY_RUNNER:-local machine in Israel}" \
      -e PYTHONPATH=/work \
      -v "$PWD/scripts:/work/scripts:ro" \
      -v "$output_dir:/out" \
      -w /out \
      "$image" \
      python -m scripts.check_reachability probe \
        --scrapers "$scrapers" --output "/out/$output_name"
    ;;
  *)
    echo "network must be outside or israel, got: $network" >&2
    exit 2
    ;;
esac
