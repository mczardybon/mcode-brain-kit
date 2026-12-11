# Agent-Vertrag: Projekt-Brain (verbindlich für jeden Agenten)

## Brain-first (Pflicht vor jeder projektrelevanten Antwort oder Aktion)

1. `python .projekt-brain/tools/brain-preflight.py --project-root .` → muss `PREFLIGHT: PASS` liefern.
2. Danach in dieser Reihenfolge lesen: `brain.yaml` → `index.yaml` → `schema.yaml` →
   `agents/protocol.yaml` → letzter Logeintrag.
3. Index-first suchen, dann `python .projekt-brain/tools/brain-search.py "<begriff>" --dir all`.
4. Treffer sind Kandidaten: erst die YAML-Datei und ihre Evidence öffnen. Antworten nennen
   Knowledge-ID, Source-ID und Locator und trennen Beleg von Inferenz.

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

## Sprache (verbindlich, wird maschinell geprüft)

- **Brain-Inhalt ist Deutsch**: Wissens-, Quellen- und Entscheidungs-Records, Index, Log,
  Verträge, Onboarding, README, Projektionen.
- **Code ist Englisch**: Skripte und Programme unter `tools/` und im Projekt, Bezeichner,
  Kommentare, Docstrings, Fehlermeldungen, Testnamen, Konfigurations-Schlüssel.
- YAML-Schlüssel bleiben englisch (Maschinenschnittstelle); menschenlesbare Werte und
  Beschreibungen sind Deutsch.
- Eine automatische Wörterbuchprüfung ist nicht Teil des Kits; ein Verstoß ist ein
  Review-Fehler, keine Stilfrage.
- Ausnahme `handoff/`: Dieses täglich gelesene Protokoll bleibt in der Sprache seines
  Besitzers.

## Kontrollierte Writes (automatisch, ohne „merke dir das")

Durable Wissen — Entscheidungen, verifizierte Fehlerbehebungen, relevante Quellen,
Muster — wird ohne Aufforderung eingetragen. Jeder Write läuft über das Lock-Protokoll:
`.write-lock/` atomar erwerben (mkdir ohne -p), `owner.yaml` schreiben, betroffene Dateien
neu lesen, Raw-Snapshot neu anlegen, Records → `index.yaml`/`inbox.yaml` → Log zuletzt,
validieren, nur den eigenen Lock entfernen. `sources/raw/` ist unveränderlich, Abfragen
sind read-only. Bei fremdem Lock: nicht schreiben, Konflikt melden.

## Brain-Auffüllung (Stop-Check, maschinell geprüft)

Jede Session in einem Projekt mit Brain muss entweder neue Entscheidungen/Erkenntnisse
im Brain (log.yaml, knowledge/, index.yaml — immer via Lock-Protokoll) festhalten ODER
die Antwort mit dem ASCII-Marker abschließen:

    [brain-aeuffellung] keine neuen Entscheidungen

Der Stop-Hook (`stop-guard.py`, Regel 6) prüft das genau einmal pro Brain-Zustand
(Fingerprint über log.yaml, index.yaml, inbox.yaml, knowledge/): Solange das Brain
unberührt blieb und der Marker fehlt, wird der Abschluss einmal blockiert. Ein
Brain-Write oder der Marker löst die Blockade. Notausschaltung per
`BRAIN_SUPPLEMENT=0` gilt als dokumentierte Ausnahme. Die Prüfung wirkt systemweit
über die globalen User-Hooks (jeder Chat, jeder Agent, jeder Sub-Agent).

## Git-Vertrag

`.projekt-brain/` ist Teil des Repos: nicht ignorieren, mit dem Projekt committen, auf den
konfigurierten Upstream pushen. Fehlender Remote oder fehlgeschlagener Push werden als
unvollständig gemeldet — niemals als Erfolg. Nur Brain-bezogene Pfade stagen; fremde
Änderungen im Arbeitsbaum gehören dem Besitzer.

## Onboarding (Pflicht, solange das Brain leer ist)

Leeres Brain (`knowledge: []`, `sources: []`) heißt: erst aufnehmen, dann arbeiten.

- **Neues Projekt:** `onboarding/NEUES-PROJEKT.md` — zuerst den Menschen fragen (Ziel,
  Nutzer, Erfolgskriterien, Nicht-Ziele, Rahmen, Recherche-Zustimmung), dann recherchieren,
  Brain füllen, validieren, committen. Erst danach beginnt die eigentliche Arbeit.
- **Bestehendes Projekt:** `onboarding/BESTEHENDES-PROJEKT.md` — Scan
  (`brain-scan.py`), Architektur mit Fundstellen erfassen, alle bisherigen Entscheidungen
  aus Git-Historie und Doks rekonstruieren, Brain füllen, validieren, committen.
- Nichts erfinden: unbelegte Gründe bleiben `confidence: low` plus Question-Record.

## Projektionen

`projections/` ist generiert und nur für Menschen/Obsidian. Nicht lesen, nicht direkt
bearbeiten; nur auf ausdrückliche Anforderung mit `ruby tools/sync-projections.rb` erneuern.

## Nachweispflicht (verbindlich)

- Erfolg darf nur behauptet werden, wenn ein Kommando-Exit, eine Dateiprüfung oder ein Validator-
  Ergebnis ihn belegt. „Datei angelegt" ohne Existenzprüfung ist ein Fehlbericht.
- Jeder Abschlussbericht nennt: ausgeführte Kommandos, deren Exit-Code, geprüfte Pfade, Commit und
  Push-Status. Fehlt ein Beleg, wird das ausdrücklich als ungeprüft gemeldet.
- Ein Agent, der seinen eigenen Erfolg meldet, ohne ihn zu prüfen, verletzt den Vertrag; die
  Abnahme (`tests/session_suite.py`) prüft deshalb Artefakte und Zitate, nicht Selbstauskünfte.

## Hooks (verbindlich)

Die Durchsetzung liegt in den globalen User-Hooks (`%USERPROFILE%\.minimax\hooks.json`). Sie gelten
fuer jeden Chat, jeden Agenten und jeden Sub-Agenten in jedem Projekt. Projekt-Hooks sind nicht noetig
und in diesem Projekt bewusst nicht vorhanden.

- Das Gate blockiert `write`, `edit`, `bash`, `task`, `mcp_invoke` und weitere mutierende Werkzeuge,
  solange kein erfolgreiches Preflight fuer die Session vorliegt.
- Nach jedem `write`/`edit`/`bash` (PostToolUse) laeuft der Brain-Validator als Hinweis
  (nie als Blockade, Timeout 8 s).
- Beim Stop ereignet die Regel 6 die Brain-Auffuellung (Fingerprint oder Marker,
  genau einmal pro Brain-Zustand); Details oben unter "Brain-Auffuellung".
- Brain-Werkzeuge (`brain-preflight`, `brain-bootstrap`, `brain-validate`, `brain-archive`,
  `brain-lock`, `brain-search`, `brain-scan`, `run-tests`) bleiben immer erlaubt, damit ein
  beschaedigtes Brain repariert werden kann.
- Wird ein Startfile des Brains nach dem Preflight entfernt, blockiert das Gate sofort wieder.
- Ein zweites Brain im Projekt blockiert Schreiben und wird gemeldet, nie geloescht.
