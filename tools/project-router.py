#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project-router.py - routes project-related task intents to the checked
project paths (User-Level router, part of the router suite).

Intents and their verified routes (project brain knowledge):
  create       -> Skill project-create, then the app tool project_create,
                 verified afterwards with project_list.
  remove-hard  -> Skill project-removal, files via project-purge.py (recycle
                 bin emptied), registry row hidden, chats archived.
  archive      -> Skill project-archive, files via project-archive.py into
                 the central archive root (reversible: move back + upsert).
  find         -> app tool project_list / panel; session workspaces via the
                 sidebar.view tools.
  brain        -> brain-first contract: preflight before project-relevant work.

Usage:
  python project-router.py --task "entferne das Projekt Flipper"
  python project-router.py --list

Exit codes: 0 on success (also when no intent matches - all intents are
printed), non-zero only on fatal errors.
"""
import re
import sys

HERE = "C:/Users/Marius/.minimax/tools" if "C:/Users/Marius" in __file__.replace("\\", "/") else "."

# (intent, regex, confidence)
INTENTS = [
    ("remove-hard",
     r"(loesch|l[öo]sch|delete|wipe|kill|restlos|purge).{0,35}(projekt|project)|(projekt|project).{0,35}(loesch|l[öo]sch|delete|wipe|kill|restlos|purge)",
     0.92),
    ("archive",
     r"(entfern|archivier|archive|remove|ausblend).{0,35}(projekt|project)|(projekt|project).{0,35}(entfern|archivier|archive|remove|ausblend)",
     0.92),
    ("create",
     r"(projekt|project).{0,30}(erstell|anleg|neu|new|init)|(erstell|anleg|initialisiere).{0,30}(projekt|project)|neu(es)?\s+(sidebar)?-?projekt|init(ialisiere)?\s+(das\s+)?projekt",
     0.92),
    ("brain",
     r"projekt.?brain|brain.{0,25}(projekt|verpflicht|pflicht|vertraeg|vertrag)",
     0.90),
    ("find",
     r"(such|finde|liste|zeige|welch|waehle).{0,30}(projekt|project)|(projekt|project).{0,25}(liste|uebersicht|finden|anzeigen)",
     0.85),
]

# intent -> (skill, route lines in German, checked commands)
ROUTES = {
    "create": {
        "skill": "project-create",
        "lines": [
            "Skill: project-create (zuerst mit dem skill-Tool exakt so laden).",
            "Ordner anlegen + App-Tool project_create (sidebar.project) aufrufen.",
            "NACHWEIS PFLICHT: project_list pruefen, ob das Projekt in der Sidebar steht, BEVOR Erfolg gemeldet wird.",
        ],
    },
    "remove-hard": {
        "skill": "project-removal",
        "lines": [
            "Skill: project-removal (zuerst mit dem skill-Tool exakt so laden).",
            "Ordner: project-purge.py (Dateien weg + Papierkorb LEEREN) - nie Remove-Item, nie fc_safe_delete.",
            "Registry-Zeile wird ausgeblendet, Chats werden archiviert (DB-Zeilen bleiben als archiviert erhalten).",
            "NACHWEIS PFLICHT: Test-Path des Ordners -> False UND Papierkorb leer; erst dann 'restlos geloescht' melden.",
        ],
    },
    "archive": {
        "skill": "project-archive",
        "lines": [
            "Skill: project-archive (zuerst mit dem skill-Tool exakt so laden).",
            "Ordner: project-archive.py (reversibles Relocation nach C:/Users/Marius/mcode-archive).",
            "Registry-Zeile wird ausgeblendet, Chats werden archiviert; Dateien bleiben voll wiederherstellbar.",
            "NACHWEIS PFLICHT: Ordner fehlt am Originalpfad und existiert unter dem Archiv-Root; erst dann 'entfernt (archiviert)' melden.",
            "Rollback: Ordner zurueckbewegen + project_create (Upsert) - Projekt mit Chats sofort wieder sichtbar.",
        ],
    },
    "find": {
        "skill": "sidebar-project",
        "lines": [
            "Skill: sidebar-project (App-Tool project_list) fuer Sidebar-Projekte.",
            "Session-Workspaces: sidebar.view / session-manage.",
            "Geprüft: Treffer erst melden, wenn project_list das Ergebnis zeigt.",
        ],
    },
    "brain": {
        "skill": "projekt-brain-vertrag",
        "lines": [
            "Brain-First: python .projekt-brain/tools/brain-preflight.py --project-root . (muss PREFLIGHT: PASS liefern).",
            "Danach: brain.yaml -> index.yaml -> schema.yaml -> agents/protocol.yaml -> letzter Logeintrag.",
            "Index-first: python .projekt-brain/tools/brain-search.py \"<begriff>\" --dir all; Treffer mit Knowledge-/Source-ID belegen.",
        ],
    },
}


def route(task):
    low = task.lower()
    scored = []
    for intent, pattern, base_conf in INTENTS:
        if re.search(pattern, low):
            scored.append((intent, base_conf))
    scored.sort(key=lambda item: -item[1])
    return scored


def cmd_task(task):
    print("PROJEKT-ROUTER")
    print("Aufgabe: " + task[:140])
    scored = route(task)
    if not scored:
        print("Kein Projekt-Intent erkannt. Verfuegbare Intents:")
        for intent, _p, _c in INTENTS:
            print("  %-7s -> %s" % (intent, ROUTES[intent]["skill"]))
        return 0
    for intent, conf in scored[:3]:
        r = ROUTES[intent]
        print("%s (Konfidenz %d%%)" % (intent.upper(), round(conf * 100)))
        for line in r["lines"]:
            print("  " + line)
    return 0


def cmd_list():
    print("PROJEKT-ROUTER Intents:")
    for intent, pattern, conf in INTENTS:
        print("  %-7s (%d%%) -> Skill %s" % (intent, round(conf * 100), ROUTES[intent]["skill"]))
    return 0


def main(argv):
    if "--task" in argv:
        i = argv.index("--task")
        task = argv[i + 1] if len(argv) > i + 1 and not argv[i + 1].startswith("--") else ""
        if not task:
            print('Aufruf: python project-router.py --task "<Aufgabe>" | --list')
            return 0
        return cmd_task(task)
    if "--list" in argv:
        return cmd_list()
    print('Aufruf: python project-router.py --task "<Aufgabe>" | --list')
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
