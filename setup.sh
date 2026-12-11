#!/bin/sh
# Bootstrap for the project brain on macOS/Linux: installs Python and Node when missing.
set -u
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
offline=0
[ "${1:-}" = "--offline" ] && offline=1
find_py() { for c in python3 python; do command -v "$c" >/dev/null 2>&1 && { echo "$c"; return; }; done; }
py=$(find_py)
if [ -z "$py" ] && [ "$offline" = "0" ]; then
  if command -v apt-get >/dev/null 2>&1; then sudo apt-get update -qq && sudo apt-get install -y python3 python3-pip nodejs npm || true
  elif command -v dnf >/dev/null 2>&1; then sudo dnf install -y python3 python3-pip nodejs npm || true
  elif command -v apk >/dev/null 2>&1; then apk add --no-cache python3 py3-pip nodejs npm || true
  elif command -v brew >/dev/null 2>&1; then brew install python node || true
  fi
  py=$(find_py)
fi
[ -z "$py" ] && { echo "FAIL: install Python 3.9+ and rerun"; exit 1; }
if ! command -v node >/dev/null 2>&1 && [ "$offline" = "0" ]; then
  if command -v apt-get >/dev/null 2>&1; then sudo apt-get install -y nodejs npm || true
  elif command -v dnf >/dev/null 2>&1; then sudo dnf install -y nodejs npm || true
  elif command -v apk >/dev/null 2>&1; then apk add --no-cache nodejs npm || true
  elif command -v brew >/dev/null 2>&1; then brew install node || true
  fi
fi
if [ "$offline" = "1" ]; then exec "$py" "$here/.projekt-brain/tools/brain-bootstrap.py" --no-install; fi
exec "$py" "$here/.projekt-brain/tools/brain-bootstrap.py"
