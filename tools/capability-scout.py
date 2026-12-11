# -*- coding: utf-8 -*-
"""capability-scout.py - bewertet und formatiert Installationsvorschlaege.

Benutzung:
  python capability-scout.py --task "Aufgabe"
      -> Lueckenurteil, Suchbegriffe, Registry-Quellen, Block-Geruest
  python capability-scout.py --rank kand.json
      -> bewertet Kandidaten (Liste von Objekten) und gibt den Vorschlagsblock aus

Kandidatenfelder (alle optional ausser name):
  name, source ("official"|"registry"|"web"), capability (0-1), permissions
  ("none"|"read"|"write"|"network"|"system"), installed_overlap (0-1),
  maintained (true/false), notes

Bewertung: 0,45*capability + 0,25*trust + 0,15*(1-overlap) + 0,10*permissions_safe
           + 0,05*maintained
"""
import io
import json
import os
import re
import sys
from importlib.machinery import SourceFileLoader

TOOLS = os.path.join(os.path.expanduser("~"), ".minimax", "tools")
ROUTER = os.path.join(TOOLS, "skill-router.py")
TEMPLATE = "## Faehigkeits-Luecke"

TRUST = {"official": 1.0, "registry": 0.7, "web": 0.4}
PERM = {"none": 1.0, "read": 0.8, "network": 0.6, "write": 0.4, "system": 0.2}

REGISTRIES = [
    "https://registry.modelcontextprotocol.io",
    "https://github.com/modelcontextprotocol/servers",
    "https://smithery.ai",
]


def stopwords():
    try:
        router = SourceFileLoader("skill_router_scout", ROUTER).load_module()
        return router.STOPWORDS
    except Exception:
        return set()


def search_terms(task, limit=6):
    toks = [t for t in re.findall(r"[a-z0-9\u00e4\u00f6\u00fc\u00df][a-z0-9\u00e4\u00f6\u00fc\u00df._+-]{2,}",
                                  task.lower()) if t not in stopwords()]
    seen = []
    for t in toks:
        if t not in seen:
            seen.append(t)
    return seen[:limit]


def gap_verdict(task):
    try:
        router = SourceFileLoader("skill_router_scout2", ROUTER).load_module()
        cat = router.load_catalog()
        docs, idf = router.build_index(cat)
        picks = router.recommend(task, cat, docs, idf)
        plugins = router.recommend_plugins(task, router.load_plugins(cat))
        mcps = router.recommend_mcp(task, router.load_mcp())
        return {"gap": not picks and not plugins and not mcps,
                "skills": [k for k, _c, _r in picks],
                "plugins": [p["name"] for p, _c in plugins],
                "mcp": [s["name"] for s, _c in mcps]}
    except Exception as exc:
        return {"gap": True, "error": repr(exc), "skills": [], "plugins": [], "mcp": []}


def score(c):
    cap = float(c.get("capability") if c.get("capability") is not None else 0.6)
    trust = TRUST.get(str(c.get("source") or "web"), 0.4)
    overlap = float(c.get("installed_overlap") or 0.0)
    perm = PERM.get(str(c.get("permissions") or "network"), 0.6)
    maintained = 1.0 if c.get("maintained", True) else 0.0
    return round(0.45 * cap + 0.25 * trust + 0.15 * (1.0 - overlap)
                 + 0.10 * perm + 0.05 * maintained, 3)


def render(task, candidates):
    lines = [TEMPLATE,
             "Kein installiertes Skill/Plugin/MCP deckt: %s." % task[:120]]
    for i, c in enumerate(candidates[:3], 1):
        lines.append("%d) %s - %s - %s - Berechtigungen: %s - Installation: %s"
                     % (i, c.get("name", "?"), c.get("source", "web"),
                        c.get("notes") or "passt zur Aufgabe",
                        c.get("permissions", "network"),
                        c.get("install") or "Karte (request_plugin) bzw. mcp_server_create nach Zustimmung"))
    lines.append("Hinweis: offizielle Plugins werden direkt als Karte angeboten; Drittanbieter und "
                 "MCP-Server erst nach Zustimmung; keine Zugangsdaten im Chat.")
    return "\n".join(lines)


def main(argv):
    if "--task" in argv:
        idx = argv.index("--task")
        task = argv[idx + 1] if len(argv) > idx + 1 and not argv[idx + 1].startswith("--") else ""
        if not task:
            print("Aufruf: python capability-scout.py --task \"<Aufgabe>\"")
            return 0
        verdict = gap_verdict(task)
        print("GAP" if verdict["gap"] else "TREFFER")
        if not verdict["gap"]:
            print("  skills=%s plugins=%s mcp=%s"
                  % (verdict["skills"], verdict["plugins"], verdict["mcp"]))
            return 0
        print("  Aufgabe: " + task[:120])
        print("  Suchbegriffe: " + ", ".join(search_terms(task)))
        print("  Reihenfolge: 1) search_plugins (Marktplatz)  2) nur wenn leer: Registries")
        for url in REGISTRIES:
            print("    - " + url)
        print("")
        print(render(task, []))
        return 0

    if "--rank" in argv:
        idx = argv.index("--rank")
        path = argv[idx + 1] if len(argv) > idx + 1 else ""
        if not path or not os.path.exists(path):
            print("Aufruf: python capability-scout.py --rank kandidaten.json")
            return 0
        with io.open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        candidates = data if isinstance(data, list) else data.get("candidates") or []
        ranked = sorted(candidates, key=score, reverse=True)
        for c in ranked:
            c["score"] = score(c)
        print(render(data.get("task") if isinstance(data, dict) else "", ranked))
        print("\nBewertung: " + ", ".join("%s=%s" % (c.get("name"), c["score"]) for c in ranked))
        return 0

    print("Aufruf: python capability-scout.py --task \"...\" | --rank kandidaten.json")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        sys.exit(0)
