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
- Die Test-Runner prüfen diese Regel (T16). Ein Verstoß ist ein Testfehler, keine Stilfrage.
- Ausnahme `handoff/`: Dieses täglich gelesene Protokoll bleibt in der Sprache seines Besitzers.