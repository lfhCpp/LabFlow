#!/usr/bin/env bash
set -eu
source "$(dirname "$0")/env.sh"
cd "$AUTODAQ_PROJECT"
ruff check --no-cache python tests
ruff format --check --no-cache python tests
clang-format --dry-run --Werror cpp/*/*
python -m pip check
python -m pytest -q -rs tests
