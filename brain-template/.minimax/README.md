# Keine Projekt-Hooks mehr

Die Durchsetzung laeuft ausschliesslich ueber die globalen User-Hooks in
`%USERPROFILE%\.minimax\hooks.json`. Projekt-Hooks muessen in den Einstellungen
pro Projekt eingeschaltet werden und wuerden das Gate ein zweites Mal starten.

Deshalb enthaelt diese Vorlage bewusst keine `hooks.json` und kein eigenes
`brain-gate.py`. Wenn du den Stack neu einrichten musst:

    python %USERPROFILE%\.minimax\tools\install-hooks.py --target %USERPROFILE%\.minimax
