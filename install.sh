#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if ! command -v python3 >/dev/null 2>&1; then
    echo "Install Python 3.11+ with venv and retry." >&2
    exit 1
fi
exec python3 install.py
