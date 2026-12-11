# Auftrag: Projekt-Brain in ein BESTEHENDES Projekt übernehmen, füllen und benutzen

## Bootstrap (einmal pro Checkout, vor dem Preflight)

    python .projekt-brain/tools/brain-bootstrap.py

Der Bootstrap installiert alles Fehlende automatisch (Python via winget/brew/apt, PyYAML
via `pip --user`, Node.js und js-yaml via `npm --no-save`) und verifiziert das Ergebnis.
Er endet mit `RESULT: READY (full parsers)`, wenn alle echten Parser aktiv sind.

Nur wenn eine Maschine partout nichts installieren kann, läuft das Brain auf dem
gebündelten Parser `tools/yaml_min.py` und meldet `RESULT: READY (fallback parser)`.
Diese Ausnahme gehört ausdrücklich in jeden Übergabebericht — der aktive Parser wird
immer benannt.

**Sprache:** Brain-Inhalt ist Deutsch, Code ist Englisch (Review, kein Automatismus).


Du bist der Coding-Agent für dieses bestehende Projekt. Das Brain liegt unter
`<projekt>/.projekt-brain`. Deine erste Aufgabe ist **nicht** ein Feature, sondern die Übernahme:
Architektur erfassen, bisherige Entscheidungen rekonstruieren, alles belegt ins Brain schreiben —
und danach ausschliesslich mit dem Brain arbeiten. Halte diese Reihenfolge ein.

## Schritt 0 — Bestand prüfen (lesend)

1. `python .projekt-brain/tools/brain-preflight.py --project-root .` → `PREFLIGHT: PASS`.
   Scheitert es an einem zweiten Brain: abbrechen und melden, nicht selbst „aufräumen".
2. Lies `brain.yaml`, `index.yaml`, `schema.yaml`, `agents/protocol.yaml`, `START.md`, `AGENTS.md`.
3. Inventar erzeugen:
   `python .projekt-brain/tools/brain-scan.py --project-root . --out project-scan.md`
   Enthält Sprachen, Manifeste, Konfiguration, Dokumentation, **Git-Unterprojekte** und die letzten Commits.
4. Lies danach gezielt: `README*`, Architektur-/Design-Dokumente, `docs/**`, ADRs, Compose-/Build-Dateien,
   `package.json`/`pyproject.toml`/`Cargo.toml`, `.env.example` (nur Schlüsselnamen, **keine Werte**).

## Schritt 1 — Architektur erfassen (mit Belegen)

Erstelle `knowledge/project/<name>-architecture` mit:

- Komponenten und ihre Verantwortung, Ein-/Ausgänge, Ports und Datenflüsse
- Technologien und Versionen, Build-/Run-/Test-Kommandos
- Persistenz, externe Dienste, Deployment-Topologie
- bekannte Risiken, Engpässe, technische Schulden
- bei mehreren Git-Unterprojekten: Rolle jedes Unterprojekts und wo der kanonische Code liegt

Jeder Claim braucht `evidence` (Source-ID) und `locators` als `datei:zeile`. Keine Aussage ohne Fundstelle;
was du nur vermutest, bekommt `basis: inference` und `confidence: low|medium`.

## Schritt 2 — Bisherige Entscheidungen rekonstruieren

Quellen: Git-Historie (`brain-scan`), Commit-Nachrichten, ADRs, Docs, Kommentare, Konfiguration,
Issue-/TODO-Dateien. Lege je Entscheidung einen Record `knowledge/decisions/dNNNN-<thema>` an mit:

- `text`: was entschieden wurde
- `basis`: `source_statement` (belegt), `local_observation` (aus Code/Konfiguration ableitbar),
  `inference` (erschlossen)
- `confidence`: ehrlich; unbekannter Grund ⇒ `low` und der Satz „Begruendung nicht dokumentiert"
- `locators`: Commit-Hash (`git show <hash>`) oder `datei:zeile`

Regeln:

- **Nichts erfinden.** Keine Entscheidung ohne Beleg erfinden; Lücken als `knowledge/question/...`
  mit `status: tentative` festhalten.
- Widersprüchliche Altstände (z. B. zwei Varianten desselben Repos) dokumentieren, nicht glätten:
  `contradicted_by` und eine Empfehlung mit Begründung.
- Unveränderliche Rohbelege: Dokumente als neue Datei unter `sources/raw/` sichern (nie überschreiben),
  Source-Record in `sources/records/` mit `capture.snapshot_path` und `completeness: full`.

## Schritt 3 — Brain füllen und validieren

Reihenfolge je Schreibvorgang: `.write-lock/` atomar erwerben → betroffene Dateien neu lesen →
Raw-Snapshots → Source-Records → Knowledge-Records → `index.yaml` → `inbox.yaml` → Logeintrag zuletzt →
validieren → eigenen Lock entfernen. Stabile Bindestrich-IDs, `privacy: private` als Default.

Danach:

1. `python .projekt-brain/tools/brain-validate.py --brain-root .projekt-brain --degraded-ok`
2. `node .projekt-brain/tools/test-brain/run-tests.js .projekt-brain` (oder Python-Variante)
3. `.projekt-brain/` committen und pushen; fehlender Remote/fehlgeschlagener Push wird als
   unvollständig gemeldet, nicht erfunden.

## Schritt 4 — Erst jetzt die eigentliche Arbeit

- Preflight → Startup-YAML → letzter Logeintrag → Index-Filter → `brain-search.py "<begriff>" --dir all`.
- Treffer erst nach Öffnen der YAML-Evidence zitieren (Knowledge-ID, Source-ID, Locator).
- Neue Entscheidungen und verifizierte Fixes sofort eintragen, ohne Aufforderung.
- Bestehende Entscheidungen nicht still überschreiben: `supersedes` setzen und Grund belegen.

## Bericht am Ende

- gescannte Quellen und Anzahl der Records je Typ
- die wichtigsten Architektur-Aussagen mit IDs
- rekonstruierte Entscheidungen, jeweils mit Beleg oder ausdrücklich „nicht dokumentiert"
- offene Fragen als `knowledge/question/...`
- Validierung, Commit-Hash, Push-Status
