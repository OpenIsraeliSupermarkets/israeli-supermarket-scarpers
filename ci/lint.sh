#!/usr/bin/env bash
# Lint check (.github/workflows/pylint.yml, job "build").
# Builds the Docker "lint" stage (pylint and mypy) and runs it.
#
# Usage: ci/lint.sh
# Env, optional:
#   DOCKER_BUILD_FLAGS   extra docker build flags, e.g. --no-cache
set -euo pipefail
cd "$(dirname "$0")/.."

read -r -a build_flags <<< "${DOCKER_BUILD_FLAGS:-}"
docker build ${build_flags[@]+"${build_flags[@]}"} --target lint -t lint-image .
docker run --rm lint-image
