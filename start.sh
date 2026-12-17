#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if [ ! -x .venv/bin/python ] || [ ! -f .venv/operator-ready ] || [ ! -f .env ]; then
    ./install.sh
fi
exec .venv/bin/python -m sovereign desktop "$@"
