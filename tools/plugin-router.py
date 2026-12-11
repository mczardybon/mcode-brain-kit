#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""plugin-router.py - standalone CLI for the Plugin-Router (part of the router suite).

The Plugin-Router is a module inside skill-router.py (PLUGIN_KEYWORDS,
recommend_plugins, plugin_catalog). This file makes it directly runnable:

  python plugin-router.py --task "kicad platine loeten"  -> plugin hits + clause
  python plugin-router.py --list                         -> all installed plugins

Exit codes: 0 on success (also when no plugin matches - a hint line is printed),
non-zero only on fatal errors.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MINIMAX = os.path.expanduser("~") + os.sep + ".minimax"


def _load_skill_router():
    from importlib.machinery import SourceFileLoader
    for candidate in (os.path.join(HERE, "skill-router.py"),
                      os.path.join(MINIMAX, "tools", "skill-router.py")):
        if os.path.isfile(candidate):
            return SourceFileLoader("skill_router_plugincli", candidate).load_module()
    raise SystemExit("skill-router.py not found next to plugin-router.py")


def _plugin_line(name, conf, p):
    status = "aktiv" if p.get("enabled") else ("installiert, deaktiviert" if p.get("installed") else "nicht installiert")
    parts = ["%s (%d%% | %s)" % (name, round(conf * 100), status)]
    if p.get("mcp"):
        parts.append("MCP: " + ", ".join(p["mcp"]))
    if p.get("apps"):
        parts.append("Apps: " + ", ".join(p["apps"]))
    if p.get("skills"):
        parts.append("%d Skills" % len(p["skills"]))
    return "  " + " | ".join(parts)


def cmd_task(task, limit=3):
    router = _load_skill_router()
    try:
        skill_cat = router.load_catalog()
    except Exception:
        skill_cat = []
    plugins = router.load_plugins(skill_cat)
    hits = router.recommend_plugins(task, plugins, limit=limit)
    if not hits:
        print("Plugin: kein installiertes Plugin deckt: " + task[:120])
        print("Folgene: 1) search_plugins (Marktplatz)  2) plugin-creator fuer eigene Plugins")
        return 0
    print("Plugin-Treffer fuer: " + task[:120])
    for p, conf in hits:
        print(_plugin_line(p["name"], conf, p))
    return 0


def cmd_list():
    router = _load_skill_router()
    try:
        skill_cat = router.load_catalog()
    except Exception:
        skill_cat = []
    plugins = router.load_plugins(skill_cat)
    if not plugins:
        print("Plugin: kein einziger Plugin im Katalog (Cache leer).")
        return 0
    for p in plugins:
        print(_plugin_line(p["name"], 0.0, p))
    print("Plugin: %d Plugins (%d aktiv)." %
          (len(plugins), sum(1 for p in plugins if p.get("enabled"))))
    return 0


def main(argv):
    if "--task" in argv:
        i = argv.index("--task")
        task = argv[i + 1] if len(argv) > i + 1 and not argv[i + 1].startswith("--") else ""
        if not task:
            print('Aufruf: python plugin-router.py --task "<Aufgabe>" | --list')
            return 0
        return cmd_task(task)
    if "--list" in argv:
        return cmd_list()
    print('Aufruf: python plugin-router.py --task "<Aufgabe>" | --list')
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
