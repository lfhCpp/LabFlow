# source scripts/env.sh
export AUTODAQ_HOME="${AUTODAQ_HOME:-$HOME/.local/share/caen-autodaq}"
export AUTODAQ_PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -f "$AUTODAQ_HOME/venv/bin/activate" ]; then source "$AUTODAQ_HOME/venv/bin/activate"; fi
export PYTHONPATH="$AUTODAQ_HOME/build-labflow:$AUTODAQ_HOME/build:$AUTODAQ_PROJECT/python${PYTHONPATH:+:$PYTHONPATH}"
export LD_LIBRARY_PATH="$AUTODAQ_HOME/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PYTHONDONTWRITEBYTECODE=1
