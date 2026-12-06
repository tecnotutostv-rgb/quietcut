#!/bin/bash
# Starts QuietCut Engine in a Terminal window on macOS.
cd "$(dirname "$0")" || exit 1

if [ ! -x .venv/bin/python ]; then
  echo "QuietCut is not installed yet. Running install.command first..."
  exec ./install.command
fi

if ! .venv/bin/python engine/install_deps.py; then
  read -r -p "Press Enter to close..."
  exit 1
fi

exec .venv/bin/python engine/server.py
