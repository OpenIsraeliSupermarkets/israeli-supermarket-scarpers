#!/usr/bin/env bash
# Reachability report (.github/workflows/reachability.yml, job "report").
# Compares the outside and Israel probes and writes the report.
#
# Usage: ci/reachability-report.sh <probes-dir> <output-dir>
#   <probes-dir> holds outside.json and, when the Israel probe ran, israel.json.
# Writes reachability.md (and the report's other files) to <output-dir>.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$#" -ne 2 ]; then
  echo "usage: $0 <probes-dir> <output-dir>" >&2
  exit 2
fi

python -m pip install --upgrade pip
python -m pip install -e .
python -m scripts.check_reachability report \
  --outside "$1/outside.json" --israel "$1/israel.json" \
  --output-dir "$2"
