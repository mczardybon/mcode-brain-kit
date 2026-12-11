# mcode-brain-kit

Ein verteilbares Paket für das MiniMax-Code-Project-Brain-System:
Brain-Template, globale Tools (Router, Hooks, Validatoren) und eine
vollständige Test-Suite.

## Inhalt

| Ordner | Beschreibung |
|---|---|
| `brain-template/` | Das `.projekt-brain`-Template (73 Dateien, mit Manifest) |
| `tools/` | Global Tools: 7 Router, Brain-Gate, Stop-Guard, Installer |
| `tests/` | 15 Test-Module (T01–T15) + Master-Runner |
| `install/` | Installations-Skripte (Windows + macOS/Linux) + Verifikation |

## Voraussetzungen

- **Python 3.9+** (Pflicht) — für Brain-Tools und Tests
- **Node.js 18+** (optional) — für die JS-Test-Variante
- **Git** (empfohlen) — für Versionskontrolle des Brains
- **PyYAML** — für volle YAML-Validierung (ohne: DEGRADED-Modus)

## Installation

### Windows (PowerShell)

```powershell
powershell -ExecutionPolicy Bypass -File install\install.ps1
```

### macOS / Linux (Bash)

```bash
bash install/install.sh
```

Beide Skripte:
1. Kopieren `tools/` nach `~/.minimax/tools/`
2. Kopieren `brain-template/` nach `~/.minimax/brain-template/`
3. Installieren die globalen Hooks via `install-hooks.py`
4. Führen `verify-install.py` aus

### Manuelle Installation

```bash
# Tools kopieren
cp tools/*.py tools/*.json ~/.minimax/tools/

# Brain-Template kopieren
cp -r brain-template/ ~/.minimax/brain-template/

# Hooks installieren
python ~/.minimax/tools/install-hooks.py --target ~/.minimax

# Verifizieren
python install/verify-install.py
```

## In ein Projekt übernehmen

### Per Auto-Init (empfohlen)

Der Brain-Gate (globaler Hook) legt bei jedem neuen Projekt automatisch ein
`.projekt-brain/` aus dem Template an. Kein manuelles Eingreifen nötig.

### Manuell

```bash
# Brain in ein bestehendes Projekt kopieren
python ~/.minimax/brain-template/install-brain.py --project /pfad/zum/projekt
```

### Per Clone

```bash
git clone <repo-url> my-project
cd my-project
# .projekt-brain/ ist bereits enthalten
python .projekt-brain/tools/brain-preflight.py --project-root .
```

## Tests ausführen

```bash
# Alle 15 Test-Module
python tests/run-all.py

# Einzelnes Modul
python tests/run-all.py  # läuft alle T01-T15

# Resultate als JSON
cat test_results.json
```

### Test-Module

| Modul | Prüft |
|---|---|
| T01 `test_template_integrity.py` | Alle Template-Dateien vorhanden, keine .pyc/.log |
| T02 `test_bootstrap.py` | Bootstrap READY, Preflight fast+deep, Bundle JSON |
| T03 `test_lock_protocol.py` | Lock acquire/release, fremde Sperren |
| T04 `test_search.py` | Index-first Search, Index-Konsistenz |
| T05 `test_records.py` | Records erstellen, Validieren, Test-Runner |
| T06 `test_hooks.py` | Alle 6 Brain-Gate-Events + Stop-Guard |
| T07 `test_routers.py` | Alle 7 Router (--task → strukturiert, Exit 0) |
| T08 `test_e2e_lifecycle.py` | Kompletter Lebenszyklus: init → preflight → records → validate → git |
| T09 `test_recall.py` | Automatischer Abruf: Treffer, Limit, Budget, Projekt-Brain-Injektion |
| T10 `test_core.py` | `core:`-Block in `brain.yaml`: Marker, Idempotenz, Parse-Schutz, Injection |
| T11 `test_search_v2.py` | Index-first gewichtete Suche, Aliase, `--json`, `--semantic` |
| T12 `test_lifecycle.py` | `superseded_by`/`review_after`/`confidence`, Widerspruchs-Report |
| T13 `test_provenance.py` | Quelle mit Fundstelle, Web-Vertrauensstufen |
| T14 `test_capture_guard.py` | Erfassungszwang im Stop-Guard, Ausweg-Marker, Record |
| T15 `test_lock_v2.py` | Atomarer Acquire, Parallel-Session-Guard, Release nach FULL PASS |

## Hooks (global)

Die globalen Hooks in `~/.minimax/hooks.json` durchsetzen:

- **Brain-Gate** (`brain-gate.py`): Blockiert Schreibzugriffe ohne gültiges Preflight
- **Stop-Guard** (`stop-guard.py`): Erzwinge Lückenmeldung und Signatur
- **Router-Hook** (`router-hook.py`): Injiziert [MODELL-ROUTING] + [AGENT-ROUTING] + [MCP-ROUTING] + [CAPABILITY-ROUTING]
- **Skill-Router** (`skill-router.py`): Empfohlenen Skill pro Nachricht
- **Attribution** (`attribution-hook.py`): Modell-Attribution und Signatur je Antwort
- **Subagent-Route** (`subagent-route.py`): Skill-Pflicht für Subagenten

Damit sind **6 Hook-Skripte in 15 Registrierungen** über 6 Events aktiv; die vollständige
Tabelle steht in [`onboarding/HOOKS.md`](onboarding/HOOKS.md).

## Brain-Verhalten pro Prompt

- `[BRAIN-RECALL]`: der `router-hook` ruft `brain-recall.py` des Projekt-Brains und injiziert
  die besten Treffer (3 Treffer / 1200 Zeichen; `BRAIN_RECALL_LIMIT`, `BRAIN_RECALL_BUDGET`,
  `BRAIN_RECALL=0` schaltet ab).
- `[BRAIN-CORE]`: der `core:`-Block aus `brain.yaml` wird bei jedem Prompt geladen.
- Erfassung: `stop-guard.py` verlangt einen Record, wenn die Antwort eine neue Erkenntnis
  nennt und das Brain unverändert blieb.
- Schreiben: `brain-lock.py acquire --session <id>`, dann `release --session <id>`; die
  Freigabe validiert zuerst, ein FAIL bedeutet Re-Work (`--force` existiert nicht mehr).

## Sprache (verbindlich)

- **Brain-Inhalt ist Deutsch**: Records, Index, Log, Verträge, Onboarding, README.
- **Code ist strikt Englisch**: Skripte, Bezeichner, Kommentare, Fehlermeldungen.
- Ausnahme: `handoff/` bleibt in der Sprache des Besitzers.

## Grenzen

- Kein Dateipaket kann einen Agenten erzwingen, der alle Projektanweisungen ignoriert.
  Erzwungen wird die überprüfbare Seite: eindeutiger Root, Pflicht-Preflight,
  fail-closed Verhalten, Validator und Negativtests.
- GitHub-Übergabe ist erst vollständig, wenn der Commit im Upstream liegt.
