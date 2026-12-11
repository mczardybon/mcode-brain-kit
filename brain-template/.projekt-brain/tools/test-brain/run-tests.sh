#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Projekt-Brain: unifizierter Test-Runner (Windows, Linux, macOS)
#
# Nutzung (vom Projektroot):
#   bash .projekt-brain/tools/test-brain/run-tests.sh .projekt-brain
#
# Verhalten:
#   1) node    verfuegbar -> Fuehrt den Node.js-Runner aus (bevorzugt).
#   2) python3 verfuegbar -> Fuehrt den Python-3-Runner aus.
#   3) Keine Laufzeit    -> Gibt OS-spezifische Installationsbefehle aus
#      und beendet mit Exit-Code 2. Der Agent soll den Nutzer fragen,
#      welche Laufzeit installiert werden soll, sie installieren und
#      diesen Aufruf wiederholen.
# ---------------------------------------------------------------------------
set -u

BRAIN="${1:-.}"

if [ ! -f "$BRAIN/tools/test-brain/run-tests.js" ] || [ ! -f "$BRAIN/tools/test-brain/run-tests.py" ]; then
  echo "Fehler: .projekt-brain fehlt oder ist unvollstaendig unter: $BRAIN" >&2
  echo "Aufruf:  bash .projekt-brain/tools/test-brain/run-tests.sh [Pfad zum .projekt-brain-Ordner]" >&2
  exit 1
fi

HAVE_NODE=0
HAVE_PY3=0
command -v node    >/dev/null 2>&1 && HAVE_NODE=1
command -v python3 >/dev/null 2>&1 && HAVE_PY3=1

if [ "$HAVE_NODE" -eq 1 ]; then
  echo "[run-tests] Verwende Node.js-Runner: node $BRAIN/tools/test-brain/run-tests.js $BRAIN"
  exec node "$BRAIN/tools/test-brain/run-tests.js" "$BRAIN"
fi

if [ "$HAVE_PY3" -eq 1 ]; then
  echo "[run-tests] Verwende Python-3-Runner: python3 $BRAIN/tools/test-brain/run-tests.py $BRAIN"
  exec python3 "$BRAIN/tools/test-brain/run-tests.py" "$BRAIN"
fi

# Keine Laufzeit gefunden: OS-spezifische Installationshinweise.
OS="$(uname -s 2>/dev/null || echo Windows)"
echo "[run-tests] Weder Node.js noch Python 3 ist installiert."
echo "[run-tests] Der Agent soll den Nutzer fragen, welche Laufzeit installiert werden soll."
case "$OS" in
  Darwin)
    echo "[run-tests] macOS (Homebrew):"
    echo "    brew install node            # oder:  brew install python"
    ;;
  Linux)
    echo "[run-tests] Linux (Paketmanager):"
    echo "    apt-get install nodejs python3    # Debian/Ubuntu"
    echo "    dnf install nodejs python3        # Fedora/RHEL"
    echo "    apk add nodejs python3            # Alpine"
    ;;
  *)
    echo "[run-tests] Windows (winget):"
    echo "    winget install -e --id OpenJS.NodeJS.LTS     # oder:"
    echo "    winget install -e --id Python.Python.3.13"
    ;;
esac
echo "[run-tests] Nach der Installation diesen Aufruf wiederholen (Exit-Code 2)."
exit 2