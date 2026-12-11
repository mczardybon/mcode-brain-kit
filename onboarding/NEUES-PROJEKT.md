# Auftrag: Projekt-Brain für ein NEUES Projekt aufsetzen und benutzen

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


Du bist der Coding-Agent für dieses Projekt. Das Projekt-Brain liegt unter `<projekt>/.projekt-brain`
und ist die einzige Wissensquelle. Es ist noch leer. Halte diese Reihenfolge **exakt** ein.
Vor Schritt 5 wird kein Produktionscode geschrieben, keine Datei ausserhalb des Brains angelegt
und keine Architekturentscheidung getroffen.

## Schritt 0 — Übernehmen und prüfen

1. Prüfe, dass es genau ein Brain gibt: `python .projekt-brain/tools/brain-preflight.py --project-root .`
   Erwartet `PREFLIGHT: PASS`. Bei Fehler oder zweitem Brain: abbrechen und melden.
2. Lies `brain.yaml`, `index.yaml`, `schema.yaml`, `agents/protocol.yaml`, `START.md`, `AGENTS.md`,
   `skills/second-brain/SKILL.md` und `skills/second-brain-shared/writing.md`.
3. Prüfe den Bestand: `python .projekt-brain/tools/brain-scan.py --project-root .`
   Ist `index.yaml` leer (`knowledge: []`, `sources: []`), ist genau dieser Onboarding-Ablauf Pflicht.

## Schritt 1 — ZUERST den Menschen fragen (Pflicht, vor Recherche und vor Arbeit)

Stelle diese Fragen in **einer** Nachricht und warte die Antworten ab. Keine Recherche, keine Datei,
kein Code und keine Empfehlung vor den Antworten. Fehlende Angaben bleiben offen statt geraten.

1. Was soll das Projekt leisten, und woran erkennst du in 3 Monaten, dass es erfolgreich war?
2. Wer benutzt es, in welchem Kontext, und was ist ausdrücklich **nicht** Ziel?
3. Welche Rahmenbedingungen gelten: Sprache/Stack, Plattform, Laufzeit, Budget, Deadline, Team?
4. Welche externen Systeme, Schnittstellen, Daten oder Konten sind beteiligt (ohne Secrets zu nennen)?
5. Welche Datenschutz-, Sicherheits- oder Compliance-Anforderungen gelten?
6. Soll ich für die offenen Punkte eine Recherche durchführen? Wenn ja: nur lokal vorhandenes Material
   oder auch Web-Recherche? (Ohne ausdrückliche Zustimmung keine Netzwerkzugriffe.)

Fasse die Antworten danach als Projekt-Scope zusammen und lasse sie bestätigen, bevor du fortfährst.

## Schritt 2 — Recherche (nur im vereinbarten Umfang)

- Für jede offene Frage 2–3 belastbare Quellen suchen; jede Aussage braucht URL, Datum und Kernaussage.
- Rohmaterial unverändert als neue Datei unter `sources/raw/research-<thema>-<datum>.md` sichern
  (niemals überschreiben), dazu einen Source-Record in `sources/records/`.
- Widersprüche sichtbar lassen (`contradicted_by`), Unsicherheit als `confidence: low|medium`.
- Eine Zusammenfassung ist **kein** Rohsnapshot: kennzeichne sie als `capture.kind: agent_report`.

## Schritt 3 — Brain füllen (automatisch, ohne Nachfragen)

Lege mit den Templates aus `templates/` und den Regeln aus `schema.yaml` an:

- `knowledge/project/<name>-scope` — Ziel, Nutzer, Erfolgskriterien, Nicht-Ziele, Rahmenbedingungen.
- `knowledge/decisions/d0001-<thema>` — Stack-/Tooling-/Architekturentscheidung; `basis` ist
  `user_preference` bei deinen Vorgaben, `inference` bei deiner Empfehlung, `source_statement` bei Belegen.
- `knowledge/conventions/<thema>` — Konventionen, Qualitätslatte, Definition of Done.
- Optional `knowledge/question/<thema>` für offene Punkte mit `status: tentative`.

Regeln: stabile Bindestrich-IDs (keine Schrägstriche), jeder Claim mit `evidence` auf Source-IDs und
`locators` (Datei:Zeile), Index und Inbox aktualisieren, Logeintrag zuletzt. Schreiben ausschliesslich
über das Lock-Protokoll (`.write-lock/` atomar, betroffene Dateien neu lesen, Records → Index/Inbox →
Log, validieren, eigenen Lock entfernen). `sources/raw/` bleibt unveränderlich.

## Schritt 4 — Validieren und übergeben

1. `python .projekt-brain/tools/brain-validate.py --brain-root .projekt-brain --degraded-ok`
2. `node .projekt-brain/tools/test-brain/run-tests.js .projekt-brain` (bzw. die Python-Variante)
3. `.projekt-brain/` ist Git-getrackt und **nicht** ignoriert; mit dem Projekt committen und pushen.
   Fehlt der Remote oder schlägt der Push fehl: ausdrücklich als unvollständig melden, nicht erfinden.
4. Kurzbericht: gestellte Fragen, Quellen, angelegte IDs, Validierungsergebnis, Commit-Hash, Push-Status.

## Schritt 5 — Erst jetzt arbeiten

- Vor jeder projektrelevanten Antwort/Aktion: Preflight, Startup-YAML, letzter Logeintrag,
  Index-Filter und `python .projekt-brain/tools/brain-search.py "<begriff>" --dir all`.
- Zitate mit Knowledge-ID, Source-ID und Locator; Inferenz und Unsicherheit kennzeichnen.
- Neue Entscheidungen, verifizierte Fixes und relevante Quellen sofort über das Lock-Protokoll
  eintragen — ohne dass der Mensch „merke dir das" sagen muss.
- Wenn das Brain die Antwort nicht enthält: sagen, was fehlt, statt Wissen zu erfinden.

## Abschlusskriterien

- Projekt-Scope, mindestens eine Entscheidung und die Konventionen sind im Brain belegt.
- Validator meldet PASS oder ausdrücklich DEGRADED PASS; Runner ohne FAIL.
- Brain ist committet; Push-Status berichtet.
- Erst danach wurde mit der eigentlichen Aufgabe begonnen.
