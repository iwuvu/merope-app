#!/usr/bin/env bash
# Double-click in Finder to start Merope on macOS (the Mac stand-in for Merope.exe).
# Output also goes to data/merope.log. Close this Terminal window (or press Ctrl+C) to quit Merope.
cd "$(dirname "$0")/.." || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Merope isn't set up yet: run  bash scripts/setup_mac.sh  first."
  read -r -p "Press Return to close." _
  exit 1
fi
mkdir -p data
export PYTHONUNBUFFERED=1
exec .venv/bin/python -m merope.main "$@" 2>&1 | tee -a data/merope.log
