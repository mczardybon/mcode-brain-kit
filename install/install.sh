#!/bin/bash
# mcode-brain-kit (macOS/Linux Installer)
# Kopiert das Brain-Template und die Tools an die Standardorte und installiert
# die globalen Hooks. Idempotent.
#
# Usage:
#   bash install.sh [--target ~/.minimax]
set -euo pipefail

TARGET="${HOME}/.minimax"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

echo "=== mcode-brain-kit installer (macOS/Linux) ==="
echo "Target: $TARGET"
echo ""

mkdir -p "$TARGET/tools" "$TARGET/brain-template"

# 1. Copy tools
echo "Copying tools..."
cp -f "$HERE/../tools/"*.py "$TARGET/tools/" 2>/dev/null || true
cp -f "$HERE/../tools/"*.json "$TARGET/tools/" 2>/dev/null || true

# 2. Copy brain-template
echo "Copying brain-template..."
cp -rf "$HERE/../brain-template/." "$TARGET/brain-template/"

# 3. Install hooks
echo "Installing hooks..."
if [[ -f "$TARGET/tools/install-hooks.py" ]]; then
  python3 "$TARGET/tools/install-hooks.py" --target "$TARGET"
else
  echo "install-hooks.py not found, skipping" >&2
fi

# 4. Verify
echo ""
echo "=== Verification ==="
if [[ -f "$HERE/verify-install.py" ]]; then
  python3 "$HERE/verify-install.py" --target "$TARGET"
else
  echo "Installation complete"
fi
