# Agent-Vertrag: Projekt-Brain (verbindlich für jeden Agenten)

## Brain-first (Pflicht vor jeder projektrelevanten Antwort oder Aktion)

1. `python .projekt-brain/tools/brain-preflight.py --project-root .` → muss `PREFLIGHT: PASS` liefern.
2. **Brain-Inhalt wird AUSSCHLIESSLICH ueber das Content-Gating-Tool gelesen:**
   `python .projekt-brain/tools/brain_preflight_bundle.py --project-root . --session-id <SESSION_ID>`
   Das Tool fuehrt intern den Preflight aus, setzt das PREFLIGHT_DONE-Token und liefert
   alle Startup-YAMLs (`brain.yaml`, `index.yaml`, `schema.yaml`, `agents/protocol.yaml`)
   sowie den letzten Logeintrag als JSON-Bundle zurueck.
3. Danach in dieser Reihenfolge aus dem Bundle lesen: `brain.yaml` → `index.yaml` → `schema.yaml` →
   `agents/protocol.yaml` → letzter Logeintrag.
4. Index-first suchen, dann `python .projekt-brain/tools/brain-search.py "<begriff>" --dir all`.
5. Treffer sind Kandidaten: erst die YAML-Datei und ihre Evidence öffnen. Antworten nennen
   Knowledge-ID, Source-ID und Locator und trennen Beleg von Inferenz.

## Disziplin-Erzwingung (automatisch durch Hooks)

- **Mutation Gate (PreToolUse)**: Jeder schreibende Zugriff auf `.projekt-brain/` wird blockiert,
  solange kein PREFLIGHT_DONE in der Session vorliegt. Brain-Tools (preflight, validate, lock, etc.)
  bleiben erlaubt.
- **Answer Gate (Stop)**: Jede projektrelevante Antwort ohne Preflight-Nachweis wird geblockt
  (Exit 2). Erkennung: Brain-Schluesselwoerter in der Antwort + kein PREFLIGHT_DONE-Token.
- **Violation Log**: Jeder Verstoß wird in `.projekt-brain/.discipline-violations.jsonl` protokolliert
  und beim naechsten SessionStart angezeigt.
- **CI Test T17**: Prueft deterministisch ueber die Trajectory-DB, dass jeder projektrelevante Turn
  Preflight-Evidenz hat.

## Installation (ein Brain, im Projekt, nirgendwo sonst)

Die einzige gültige Brain-Quelle ist `<projektroot>/.projekt-brain/`. `PROJECT_BRAIN_PATH`
darf nur als Alias auf exakt diesen Pfad zeigen. Ein Brain außerhalb des Projekts (zweiter
Vault, Nachbarordner, Home-Verzeichnis) ist eine Falschinstallation: Der Preflight bricht
mit `PREFLIGHT: FAIL` und Exit-Code 1 ab, und das ist gewollt. Dann gilt:

- Brain-Ordner in den Projektroot verschieben (nicht kopieren und doppelt betreiben),
- `PROJECT_BRAIN_PATH` entfernen oder auf den In-Project-Pfad setzen,
- Preflight erneut ausführen, dann `.projekt-brain/` committen und pushen.

Pro Projekt gibt es genau ein Brain. Findet der Preflight mehrere Kandidaten: abbrechen
und melden, niemals selbst eines löschen oder „das neuere" wählen.

## Bootstrap (einmal pro Checkout, vor dem Preflight)

    python .projekt-brain/tools/brain-bootstrap.py

Der Bootstrap installiert fehlende Komponenten automatisch (PyYAML via pip, js-yaml via npm,
Node.js/Python via winget/brew/apt) und verifiziert das Ergebnis. Ohne Python: `setup.ps1`
(Windows) bzw. `sh setup.sh` (macOS/Linux). Erst bei `RESULT: READY (full parsers)` weiter-
arbeiten. `READY (fallback parser)` oder `NOT READY` müssen im Bericht ausdrücklich stehen.

## Sprache (verbindlich, maschinell geprüft)

- **Brain-Inhalt ist Deutsch**: Wissens-, Quellen- und Entscheidungs-Records, Index, Log,
  Verträge, Onboarding, README, Projektionen, menschliche Erklärungen.
- **Code ist strikt Englisch (STRICT ENGLISH FOR CODE)**: Jeglicher Quellcode, den ein Agent
  schreibt, generiert oder anpasst — einschließlich aller Skripte und Programme unter `tools/`
  und im Projekt, aller Variablen-, Funktions-, Klassen- und Modul-Bezeichner, aller Kommentare,
  Docstrings, Log- und Fehlermeldungen, Testnamen, Test-Strings und Konfigurations-Schlüssel —
  muss **vollständig in englischer Sprache** verfasst sein.
- **Absolutes Verbot im Quellcode**: Es dürfen **keinerlei deutsche Wörter, deutsche Begriffe
  oder deutsche Umlaut-Schreibweisen** im Quellcode existieren (weder in Logik, Bezeichnern,
  Kommentaren noch in Textausgaben oder Fehlermeldungen des Codes).
- YAML-Schlüssel bleiben englisch (Maschinenschnittstelle); menschenlesbare Werte in Brain-Records
  sind Deutsch.
- Eine automatische Wörterbuchprüfung ist nicht Teil des Kits; ein Verstoß ist ein
  Review-Fehler, keine Stilfrage.
- Ausnahme `handoff/`: Dieses täglich gelesene Protokoll bleibt in der Sprache seines Besitzers.