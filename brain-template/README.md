# Projekt-Brain (Starter)

Ein Projektgedächtnis für Coding-Agenten: **genau ein** `.projekt-brain/` im Projekt,
modellagnostisch, lokal und versioniert.

## In ein Projekt übernehmen

1. Inhalt dieses Ordners in die **Wurzel deines Projekts** kopieren (bzw. Repo klonen und
   die Projektdateien daneben legen). Ergebnis: `<dein-projekt>/.projekt-brain/`.
2. Prüfen:

       python .projekt-brain/tools/brain-preflight.py --project-root .

   Erwartet `PREFLIGHT: PASS`. Schlägt es fehl, ist der Brain-Root nicht eindeutig.
3. `.projekt-brain/` **committen** und pushen. Sie ist Teil des Projekts, nicht ein
   externer Vault. Eine `.gitignore`-Regel, die sie ausschließt, ist ein Fehler.

## Wie ein Agent es benutzt (verbindlich)

Vor jeder projektrelevanten Antwort oder Aktion:

1. `python .projekt-brain/tools/brain-preflight.py --project-root .`
2. Lesen: `brain.yaml` → `index.yaml` → `schema.yaml` → `agents/protocol.yaml` → letzter Logeintrag.
3. Index-first suchen, dann `python .projekt-brain/tools/brain-search.py "begriff" --dir all`.
4. Treffer sind Kandidaten. Erst die YAML-Datei und ihre Evidence öffnen, dann antworten
   mit Knowledge-ID, Source-ID und Locator.

Schreiben (Entscheidung, verifizierter Fix, relevante Quelle, Muster) läuft über das
Lock-Protokoll in `agents/protocol.yaml`: `.write-lock/` atomar erwerben, betroffene
Dateien neu lesen, Records → Index/Inbox → Log zuletzt, validieren, nur den eigenen
Lock entfernen. `sources/raw/` ist unveränderlich; Abfragen sind read-only.

## Alltagssätze

- „Merke dir diese Entscheidung.“
- „Lies diese Quelle ein.“
- „Was wissen wir darüber und wo steht es?“
- „Ist dieser Fehler bekannt?“
- „Aktualisiere meine Obsidian-Ansicht.“

## Werkzeuge

| Zweck | Befehl |
|---|---|
| Preflight (Pflichtstart) | `python .projekt-brain/tools/brain-preflight.py --project-root .` |
| Validierung | `python .projekt-brain/tools/brain-validate.py --brain-root .projekt-brain --degraded-ok` |
| Suche | `python .projekt-brain/tools/brain-search.py "begriff" --dir all` |
| Tests (Node) | `node .projekt-brain/tools/test-brain/run-tests.js .projekt-brain` |
| Tests (Python) | `python .projekt-brain/tools/test-brain/run-tests.py .projekt-brain` |
| Projektionen (nur auf Anforderung) | `ruby .projekt-brain/tools/sync-projections.rb` |

`--degraded-ok` ist nötig, solange kein YAML-Parser installiert ist; der Lauf wird dann
ausdrücklich als `DEGRADED` ausgewiesen und ist **keine** Vollvalidierung.

## Grenzen

- Kein Dateipaket kann einen Agenten erzwingen, der alle Projektanweisungen ignoriert.
  Erzwungen wird die überprüfbare Seite: eindeutiger Root, Pflicht-Preflight,
  fail-closed Verhalten, Validator und Negativtests.
- GitHub-Übergabe ist erst vollständig, wenn der Commit im Upstream liegt. Fehlt der
  Remote, meldet der Agent den Push als unvollständig — er erfindet keinen.
- Obsidian ist optional; YAML bleibt die Quelle der Wahrheit, `projections/` ist generiert.

## Onboarding (Pflicht, solange das Brain leer ist)

Ist `index.yaml` noch leer (`knowledge: []`, `sources: []`), wird zuerst das Projekt aufgenommen —
**bevor** irgendeine Arbeit beginnt:

- **Neues Projekt:** `onboarding/NEUES-PROJEKT.md` — der Agent fragt zuerst dich (Ziel, Nutzer,
  Erfolgskriterien, Nicht-Ziele, Rahmenbedingungen, Recherche-Zustimmung), recherchiert im vereinbarten
  Umfang, füllt das Brain und arbeitet erst danach.
- **Bestehendes Projekt:** `onboarding/BESTEHENDES-PROJEKT.md` — der Agent scannt das Projekt,
  dokumentiert die Architektur mit Fundstellen, rekonstruiert alle bisherigen Entscheidungen aus
  Git-Historie und Dokumenten, füllt das Brain und arbeitet erst danach.

Bestandsaufnahme jederzeit lesend:

    python .projekt-brain/tools/brain-scan.py --project-root .

Das Ergebnis nennt Sprachen, Manifeste, Konfiguration, Dokumentation, Git-Unterprojekte und die
letzten Commits — die Grundlage für Architektur- und Entscheidungs-Records.

Danach gilt: Das Brain wird automatisch gefüllt (Entscheidungen, verifizierte Fixes, relevante Quellen)
und vor jeder Antwort benutzt. Ein Satz wie „merke dir das\" ist nicht nötig.

## Sprache (verbindlich)

- **Brain-Inhalt ist Deutsch**: Records, Index, Log, Verträge, Onboarding, README.
- **Code ist Englisch**: Skripte, Bezeichner, Kommentare, Fehlermeldungen, Testnamen,
  Konfigurations-Schlüssel.
- Ausnahme: `handoff/` bleibt in der Sprache des Besitzers.
- Beide Test-Runner prüfen die Regel (T16); ein Verstoß ist ein Testfehler.

## Installation — richtig und falsch

**Richtig:** `.projekt-brain/` liegt in der Wurzel des Projekts, ist Git-getrackt,
wird mitcommittet und gepusht.

**Falsch (wird hart abgelehnt):** Brain außerhalb des Projekts, `PROJECT_BRAIN_PATH` auf
einen fremden Pfad, ein zweites Brain in Unterordnern. Der Preflight meldet dann
`PREFLIGHT: FAIL` mit Exit-Code 1. Korrektur: Brain in den Projektroot verschieben,
`PROJECT_BRAIN_PATH` entfernen, Preflight erneut ausführen.

## Hooks: global, fuer jeden Chat und jeden Sub-Agenten

Die Durchsetzung liegt in den globalen User-Hooks (`%USERPROFILE%\.minimax\hooks.json`), nicht im
Projekt. Sie blockieren `write`, `edit`, `bash`, `task`, `mcp_invoke` und weitere mutierende
Werkzeuge, solange kein erfolgreiches Preflight fuer die Sitzung vorliegt - fuer Chats **und**
Sub-Agenten. Brain-Werkzeuge bleiben immer erlaubt, damit ein beschaedigtes Brain repariert werden
kann. Projekt-Hooks sind nicht noetig; diese Vorlage enthaelt bewusst keine `hooks.json`.

Einmalig einrichten (falls noch nicht geschehen):

    python %USERPROFILE%\.minimax\tools\install-hooks.py --target %USERPROFILE%\.minimax

Pruefen:

    python .projekt-brain/tools/brain-preflight.py --project-root .

## In ein bestehendes Projekt uebernehmen

    python install-brain.py --project C:/Pfad/zum/projekt

Das Skript ist ein duenner Aufruf des kanonischen Installers
`%USERPROFILE%\.minimax\tools\brain-init.py` - derselbe Codepfad wie im Hook. Er legt
`.projekt-brain` an, haengt den Vertrag an vorhandene `AGENTS.md`/`CLAUDE.md` an (Sicherung
`.bak-brain`), committet ausschliesslich die Brain-Pfade und meldet den Push-Status.

