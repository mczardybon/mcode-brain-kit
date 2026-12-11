# MCode Brain Kit — Architektur-Diagramme

10 interaktive Archify-Diagramme, die das MCode Brain Kit aus verschiedenen
Winkeln darstellen. Jedes Diagramm ist ein standalone-HTML (Dark/Light,
Motion, SVG/WebM-Export).

## Diagramme

| Datei | Typ | Inhalt |
|---|---|---|
| `mcode-brain-kit-architecture.html` | Architecture | Komponenten-Struktur (global + projekt) |
| `mcode-brain-kit-workflow.html` | Workflow | Installation + Session-Nutzung |
| `mcode-brain-kit-sequence-v2.html` | Sequence | Session-Interaktion (korrigiert: Routing-Kontext) |
| `mcode-brain-kit-dataflow.html` | Dataflow | Datenfluss durch das System |
| `mcode-brain-kit-lifecycle.html` | Lifecycle | Brain-Record-Lebenszyklus |
| `mcode-brain-kit-erd.html` | ERD | Datenmodell (knowledge, source, index, log) |
| `mcode-brain-kit-class.html` | Class | Python-Tool-Klassen |
| `mcode-brain-kit-tree.html` | Tree | Verzeichnisstruktur |
| `mcode-brain-kit-timeline.html` | Timeline | Session-Timeline |
| `mcode-brain-kit-waterfall.html` | Waterfall | Request-Timing |

## Reproduzieren (Aktualität sicherstellen)

Die Kandidaten-JSONs in `candidates/` sind die Quelldateien.
Um ein Diagramm zu aktualisieren:

```bash
# 1. Kandidat editieren
#    z. B. candidates/architecture.json

# 2. Finalize (erfordert Archify-Skill, Node.js >= 18)
node <archify-skill>/bin/archify.mjs finalize \
  architecture \
  candidates/architecture.json \
  mcode-brain-kit-architecture.html \
  --quality showcase --json

# 3. Commit + Push
git add diagrams/
git commit -m "diagrams: updated <type> after <change>"
git push origin master
```

## Regel

> **Diagramme müssen immer aktuell gehalten werden.**
> Jede architektonische Änderung am Brain Kit (neue Komponenten,
> geänderte Flows, neue Tools) erfordert ein Update der betroffenen
> Diagramme, bevor der Commit abgeschlossen ist.

## Konsistenz-Status (nach externem Review, 11.12.2026)

Alle Diagramme wurden gegengeprüft und auf eine konsistente Basis
gebracht. Folgende Inkonsistenzen wurden aufgelöst:

| Thema | Vorher | Jetzt (konsistent) |
|---|---|---|
| Testanzahl | „111 Tests“ neben „104 passed“ | **150 Assertions in 15 Modulen: 149 passed, 1 skipped** (Runner-Beleg; 1 Skip = fehlendes run-tests.py im Template) |
| Fehlerpfad | Lifecycle „Rejected" (terminal) vs. Workflow „re-Work" | Lifecycle „Hold (FAIL)" = Re-Work-Loop, Lock behalten; Workflow identisch |
| Lock/Validierung | Release vor Validate (Sequenz/Workflow) | Reihenfolge überall: **Write → Validate (im Lock) → Release → Commit+Push** |
| Preflight-Zeitpunkt | „vor jeder Antwort" (unpräzise) | **SessionStart (deep)** + **Brain-Gate pro Prompt (UserPromptSubmit)** |
| Hooks | Architektur/Tree nannten 4 | Durchgehend: **6 Hook-Skripte in 15 Registrierungen** über 6 Events (Tabelle: `onboarding/HOOKS.md`) |
| Router (3 von 7) | Klassendiagramm zeigte 3 | **alle 7 Routers** (model, agent, mcp, skill, project, plugin, capability) |
| CapabilityRouter | „5 Dimensionen", aggregierte 2 | aggregiert **alle 5 Dimensionen** (Modell·MCP·Skill·Plugin·Agent), Kantenart = Aggregation (Legende passt) |
| Komponenten (14 vs 13) | Timeline „14", Architektur 13 | beide **13 Komponenten, 13 Verbindungen** |
| Tools-Modulzahl | „48 Module" | **38 aktive Module** (verifiziert) |
| Automatischer Abruf | kein Hook rief `brain-search` | **`[BRAIN-RECALL]` je Prompt** (3 Treffer / 1200 Zeichen, Projekt-Brain) |
| Kern-Kontext | keiner | **`core:`-Block in `brain.yaml`**, je Prompt als `[BRAIN-CORE]` geladen |
| Lock | `--force --confirm` | **atomarer `acquire`, `release` erst nach FULL PASS, `recover --confirm`** |

### Gemessenes Timing (statt illustrativ)

Der Waterfall nutzt jetzt **reale Messwerte** für die brain-tools
(gemessen am 11.12.2026 auf diesem Host):

| Baustein | Messwert | Art |
|---|---|---|
| Hooks (UserPromptSubmit): attribution 228 + router 328 + skill-router 115 + brain-gate 94 | **765 ms** | gemessen |
| brain-preflight (deep) | 87 ms (fast 65 ms) | gemessen |
| brain-search | 106 ms | gemessen |
| Lock (mkdir) | 33 ms | gemessen |
| brain-validate (FULL) | 859 ms | gemessen |
| Modell-Reasoning / Tool-Ausführung / Antwort-Render | — | illustrativ (nicht messbar) |

**Messbares Brain-Overhead:** Schreibpfad ≈ 438+106+33+859 ≈ **1436 ms**
(≈ 29 % eines 5000-ms-Requests); read-only-Pfad ≈ 438+106+33 ≈ **577 ms**
(≈ 12 %). Damit liegt das gemessene Overhead **deutlich unter** dem
früheren illustrativen 38 %-Wert — stärkt das Argument pro Kit.
(Modell-Reasoning und Tool-Ausführung bleiben per Definition illustrativ.)

### Quality-Profile

7 Diagramme laufen auf `showcase`, `lifecycle`, `class` und `erd` auf `standard`
(dichteste Geometrie; `erd` kreuzt sonst zwei Beziehungen, `dataflow` braucht für
`f8` einen eigenen `channelY`). Alle mit `archify finalize` + Browser-Check
verifiziert (Gates: validate/deliver/check/browser-check = pass).

## Änderungslog

- **12.12.2026 v3 (WP17):** Testzahlen auf 150 Assertions / 15 Module; Hooks auf
  6 Skripte / 15 Registrierungen; `[BRAIN-RECALL]` und `[BRAIN-CORE]` ergänzt;
  Lock-Ablauf auf atomaren Acquire + Release nach FULL PASS umgestellt;
  Hook-Timing neu gemessen (765 ms); `dataflow` mit eigenem `channelY` für `f8`.

- **11.12.2026 v2 (Review-Fixes):** Konsistenz-Fixes oben; Waterfall auf
  gemessene Werte; Class zeigt alle 7 Routers + 5-Dimensionen-Aggregation;
  Lock/Validate/Release-Reihenfolge durchgängig korrigiert.
- **11.12.2026 v1:** 10 Diagrammtypen initial gerendert (Sequenz v2 mit
  Routing-Kontext-Kante m7).
