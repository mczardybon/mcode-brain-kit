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
