#!/usr/bin/env bash
set -eu
source "$(dirname "$0")/env.sh"
cd "$AUTODAQ_PROJECT"
D="$AUTODAQ_HOME"
inc=$(find "$D/sdk" -type d -name include 2>/dev/null | paste -sd ';' - || true)
cmake -S . -B "$D/build-labflow" -DCMAKE_BUILD_TYPE=Release -DPython_EXECUTABLE="$(which python)" -Dpybind11_DIR="$(python -m pybind11 --cmakedir)" -DCMAKE_INCLUDE_PATH="$inc" -DCMAKE_LIBRARY_PATH="$D/lib"
cmake --build "$D/build-labflow" -j2
python -c 'import _caen_hw;print(_caen_hw.versions())'
