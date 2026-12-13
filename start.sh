#!/usr/bin/env sh
# Starts the release manager on Linux and macOS. Creates the venv and installs the requirements when needed.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
if [ ! -f .venv/.requirements-installed ] || [ requirements.txt -nt .venv/.requirements-installed ]; then
    .venv/bin/pip install -r requirements.txt
    touch .venv/.requirements-installed
fi
exec .venv/bin/python -m release_manager "$@"
