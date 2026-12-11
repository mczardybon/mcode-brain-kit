# Projekt-Brain — Startvertrag

## Brain-first (verbindlich)

Vor jeder projektrelevanten Antwort oder Aktion:
1. Preflight ausführen: `python .projekt-brain/tools/brain-preflight.py --project-root .`
2. **Brain-Inhalt AUSSCHLIESSLICH ueber Content-Gating lesen:**
   `python .projekt-brain/tools/brain_preflight_bundle.py --project-root . --session-id <SESSION_ID>`
   Das Tool fuehrt Preflight intern aus, setzt PREFLIGHT_DONE-Token und liefert
   alle Startup-YAMLs + letzten Logeintrag als JSON-Bundle.
3. Aus dem Bundle lesen: `brain.yaml` → `index.yaml` → `schema.yaml` →
   `agents/protocol.yaml` → letzter Logeintrag.
4. Index-first suchen, Evidence öffnen, mit Knowledge-ID + Source-ID + Locator zitieren.

Die einzige gültige Quelle ist `<projektroot>/.projekt-brain/`. Externe oder doppelte
Brains lehnt der Preflight mit Exit 1 ab — das ist Absicht, kein Fehler zum Umgehen.

## Disziplin-Erzwingung (automatisch durch Hooks)

- **Mutation Gate (PreToolUse)**: Schreibzugriffe auf `.projekt-brain/` blockiert
  ohne PREFLIGHT_DONE. Brain-Tools bleiben erlaubt.
- **Answer Gate (Stop)**: Projektrelevante Antwort ohne Preflight → Exit 2 Blockade.
  Erkennung: Brain-Keywords in Antwort + fehlender PREFLIGHT_DONE-Token.
- **Violation Log**: `.projekt-brain/.discipline-violations.jsonl` protokolliert
  jeden Verstoß; Anzeige beim naechsten SessionStart.
- **CI Test T17**: Prüft ueber Trajectory-DB, dass jeder projektrelevante Turn
  Preflight-Evidenz hat.

## Autonomes Verhalten

Der Agent füllt das Brain selbstständig nach den Autonomie-Triggern in
`agents/protocol.yaml`: verifizierter Fix, signifikante Entscheidung, relevante Quelle,
wiederkehrendes Muster. Schreiben nur über das Lock-Protokoll; `sources/raw/` bleibt
unveränderlich; Abfragen sind read-only.

## Sprache (verbindlich)

Brain-Inhalt ist Deutsch, Code ist Englisch (Bezeichner, Kommentare, Fehlermeldungen,
Testnamen, Konfig-Schlüssel). Die Runner prüfen das (T16). Ausnahme: `handoff/`.

## Local-mode startup

Im Notfall (keine Installation möglich) läuft das Brain mit dem gebündelten Parser
`tools/yaml_min.py`; der Normalfall ist der Bootstrap mit echter Installation:
`python .projekt-brain/tools/brain-bootstrap.py`.

