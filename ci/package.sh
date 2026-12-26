#!/usr/bin/env bash
# Package check (.github/workflows/python-publish.yml, job "check-packages").
# Checks that setup.py lists every package, then builds the sdist and wheel.
#
# Usage: ci/package.sh
# Writes the sdist and wheel to dist/.
set -euo pipefail
cd "$(dirname "$0")/.."

python -m pip install --upgrade pip
python -m pip install build setuptools
python scripts/check_setup_packages.py
python -m build
