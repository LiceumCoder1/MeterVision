#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
exec python3 -I scripts/generate_modules.py "$@" </dev/null
