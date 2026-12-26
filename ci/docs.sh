#!/usr/bin/env bash
# Docs check (.github/workflows/docs.yml, job "docs").
# Installs the docs dependencies, regenerates the API pages and builds the
# Sphinx docs with warnings as errors. CI uses Python 3.11.
#
# Usage: ci/docs.sh
# Writes the HTML to docs/build/html.
set -euo pipefail
cd "$(dirname "$0")/.."

python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m pip install -e .

# Wipe first: apidoc --force overwrites but does not remove orphans
# (e.g. deleted modules), which then fail autodoc under -W.
rm -rf docs/source/api
cd docs
sphinx-apidoc -o source/api ../il_supermarket_scarper --separate --force
make html SPHINXOPTS="-W"
