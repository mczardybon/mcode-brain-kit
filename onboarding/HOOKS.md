# Hooks des MCode Brain Kit (verbindlicher Stand)

Diese Datei ist die einzige Zaehlung. Sie beschreibt, welche Hook-Skripte global
registriert sind, welches Event sie ausloest und was sie tun. Grundlage:
`~/.minimax/hooks.json`.

## Zaehlung

- **6 Hook-Skripte**
- **15 Registrierungen** ueber **6 Events**
- Skripte liegen global unter `~/.minimax/tools/`; die Projekt-Brain-Werkzeuge
  (`brain-preflight.py`, `brain-lock.py`, `brain-validate.py`, `brain-search.py`,
  `brain-recall.py`, `brain-core.py`, ...) liegen pro Projekt unter
  `.projekt-brain/tools/`.

## Registrierungen im Detail

| Event | Matcher | Skript | Aufgabe |
| --- | --- | --- | --- |
| SessionStart | - | `attribution-hook.py` | Modell-Attribution der Sitzung |
| SessionStart | - | `router-hook.py` | meldet die Router als aktiv |
| SessionStart | - | `skill-router.py` | Skill-Katalog im Kontext |
| SessionStart | - | `brain-gate.py session-start` | Vertrag + Preflight fast/deep + `core:`-Block auffrischen |
| UserPromptSubmit | - | `attribution-hook.py` | Signatur-Anforderung je Antwort |
| UserPromptSubmit | - | `router-hook.py` | `[BRAIN-RECALL]`, `[CAPABILITY-]`, `[MODELL-]`, `[AGENT-]`, `[MCP-ROUTING]` |
| UserPromptSubmit | - | `skill-router.py` | Skill-Empfehlung je Prompt |
| UserPromptSubmit | - | `brain-gate.py user-prompt` | `[BRAIN-CORE]` injizieren, Preflight auffrischen, Supplement-Fingerprint setzen |
| Stop | - | `stop-guard.py` | Faehigkeits-Luecke, Grenzen-Pruefung, Brain-Erfassung, Signatur |
| SubagentStart | `worker\|verifier\|explore` | `subagent-route.py` | Skill-Pflicht fuer Subagenten |
| SubagentStart | - | `brain-gate.py subagent-start` | Vertrag + Preflight fuer Subagenten |
| PreToolUse | `write\|edit\|bash` | `brain-gate.py pre-tool` | Preflight-Pflicht, fremder Lock, Token |
| PostToolUse | `write\|edit\|bash` | `brain-gate.py post-tool` | Validator (Hinweis), `core:`-Block auffrischen |
| PostToolUse | `project_create` | `brain-gate.py post-project-create` | Init-Chat anlegen |
| PostToolUse | `session_create` | `brain-gate.py post-session-create` | Sichtbarkeit pruefen |

## Was die Hooks durchsetzen

- **Preflight**: `session-start` faehrt fast + deep; `user-prompt` frischt nur auf,
  wenn der Zustand aelter als 300 s ist; `pre-tool` verweigert Schreiben ohne
  erfolgreiches Preflight.
- **Automatischer Abruf**: `router-hook.py` ruft `brain-recall.py` des
  Projekt-Brains und injiziert die besten Treffer (Standard: 3 Treffer /
  1200 Zeichen, `BRAIN_RECALL_LIMIT`, `BRAIN_RECALL_BUDGET`, `BRAIN_RECALL=0`).
- **Kern-Kontext**: `brain-gate.py` liest den `core:`-Block aus `brain.yaml` und
  injiziert eine Zeile `[BRAIN-CORE]` bei jedem Prompt.
- **Erfassung**: `stop-guard.py` blockt einmal je Fingerprint, wenn die Antwort
  eine neue Erkenntnis nennt (Marker: entschieden, Ursache, behoben, kuenftig,
  Regel:, ab jetzt, gelernt, Wurzel) und kein Record geschrieben wurde. Ausweg:
  `[brain-aeuffellung] keine neuen Entscheidungen`; `BRAIN_SUPPLEMENT=0` schaltet ab.
- **Signatur**: `stop-guard.py` verlangt die letzte Zeile
  `— Agent: <Anzeigename> · Sub-Agenten: <...>` (`STOP_GUARD_SIGNATURE=0` schaltet ab).

## Reihenfolge beim Schreiben (Fehlerpfad)

1. `brain-lock.py acquire --session <id>` — atomar, ein fremder Lock wird nie uebernommen.
2. Records schreiben, `index.yaml` und `log.yaml` nachziehen.
3. `brain-lock.py release --session <id>` validiert zuerst. **FAIL = Re-Work**:
   der Lock bleibt, reparieren, erneut validieren. `rejected` ist ein
   Record-Status, kein Validierungsergebnis.
4. Erst nach `FULL PASS` committen und pushen.
