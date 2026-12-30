#!/bin/sh
set -eu
umask 077

# Finder can provide a shorter PATH than a terminal.
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
export PATH
root=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
for python in python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$python" >/dev/null 2>&1 &&
        "$python" -I -B -X utf8 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        exec "$python" -I -B -X utf8 "$root/launch_web.py" "$@"
    fi
done
printf '%s\n' '请先安装 Python 3.10 或更高版本，再重新启动。' >&2
exit 1
