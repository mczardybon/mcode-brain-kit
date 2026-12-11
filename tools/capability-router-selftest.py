# capability-router-selftest.py - acceptance tests for the capability layer
# (CR-WS6). Runs offline against the live catalogs + capability-seeds.yaml.
# Exit 0 = all pass; never blocks anything (test tool, no chat involvement).
import json
import os
import subprocess
import sys
from importlib.machinery import SourceFileLoader

HOME = os.path.expanduser("~")
TOOLS = os.path.join(HOME, ".minimax", "tools")
CR = os.path.join(TOOLS, "capability-router.py")

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("[PASS] " if ok else "[FAIL] ") + name + (("  " + detail) if (detail and not ok) else ""))
    return ok


def load(path, alias):
    return SourceFileLoader(alias, path).load_module()


def case_unpinning():
    """1. Catalog beats seed at the capability gate (two-stage thresholds:
    MIN_CAPABILITY_CONF=0.55 here; the per-dimension routers keep 0.85 for
    their local-vs-internet search order). Confidences are set directly -
    deterministic, no IDF dependence."""
    cr = load(CR, "st_cr_router")
    fake = {"name": "video-studio", "type": "mcp", "enabled": True,
            "description": "video studio ki werbefilm generate mp4 render"}
    kicad = {"name": "kicad", "type": "mcp", "enabled": True,
             "description": "pcb layout eeschema kicad"}
    task = "Erstelle einen Werbefilm mit KI-Video"
    seed = {"capabilities": {"video_gen": {"terms": ["werbefilm", "ki video"],
                                           "preferred": {"mcp": ["kicad", "minimax-design"]}}}}
    catalogs = {"skill": [], "mcp": [fake, kicad], "agent": [], "plugin": []}
    p = cr.resolve_primary(task,
                           {"mcp": [("video-studio", 0.56, "fake")], "skill": [], "agent": [], "plugin": []},
                           catalogs, seed)
    check("1a catalog pick above the 0.55 capability gate beats the seed "
          "(kicad preferred -> video-studio)",
          p.get("provider") == "video-studio" and p.get("source") == "catalog: fake",
          "primary=%s" % json.dumps(p, ensure_ascii=False))
    p2 = cr.resolve_primary(task + " mit dem Tool video-studio",
                            {"mcp": [("video-studio", 0.99, "exact")], "skill": [], "agent": [], "plugin": []},
                            catalogs, seed)
    check("1b exact-name mention (0.99) wins over any seed default",
          p2.get("provider") == "video-studio" and p2.get("confidence") == 0.99
          and p2.get("source") == "catalog: exact",
          "primary=%s" % json.dumps(p2, ensure_ascii=False))
    p3 = cr.resolve_primary(task,
                            {"mcp": [], "skill": [], "agent": [], "plugin": []},
                            catalogs, seed)
    check("1c seed fallback (catalog-backed) stays usable when no pick clears the gate",
          p3.get("provider") == "kicad" and p3.get("confidence") == 0.9
          and p3.get("source", "").startswith("seed (catalog-backed)"),
          "primary=%s" % json.dumps(p3, ensure_ascii=False))


def case_seed_removal():
    """2. With an EMPTY seed file, catalog-IDF discovery still works."""
    cr = load(CR, "st_cr_router2")
    mcp = load(os.path.join(TOOLS, "mcp-router.py"), "st_mcp_router2")
    empty_seeds = {"capabilities": {}, "media_capabilities": {}}
    task = "Lege eine Schaltung als Gerber-Dateien aus"
    concepts = cr.active_concepts(task, empty_seeds)
    check("2a empty seeds -> no concept detected", concepts == [])
    cat = mcp.load_catalog()
    docs, idf = mcp.build_index(cat)
    picks = mcp.local_picks(task, cat, docs, idf)
    catalogs = {"mcp": cat, "skill": [], "agent": [], "plugin": []}
    dims = {"mcp": [(n, c, "begriffe") for n, c, _r in picks], "skill": [], "agent": [], "plugin": []}
    primary = cr.resolve_primary(task, dims, catalogs, empty_seeds)
    ok = primary.get("provider") == "kicad" and not primary.get("gap")
    check("2b catalog still routes a task with no seed (kicad via rule/IDF)", ok,
          "primary=%s src=%s gap=%s" % (primary.get("provider"), primary.get("source"), primary.get("gap")))


def case_new_domain():
    """3. New domain without a seed is detected by the live catalog."""
    cr = load(CR, "st_cr_router3")
    seeds = cr.load_seeds()
    task = "Erstelle Gerber-Dateien und einen Schaltplan fuer eine Leiterplatte"
    concepts = cr.active_concepts(task, seeds)
    check("3a new-domain task matches NO seed concept", concepts == [],
          "concepts=%s" % [c[0] for c in concepts])
    mcp = load(os.path.join(TOOLS, "mcp-router.py"), "st_mcp_router3")
    cat = mcp.load_catalog()
    docs, idf = mcp.build_index(cat)
    picks = mcp.local_picks(task, cat, docs, idf)
    catalogs = {"mcp": cat, "skill": [], "agent": [], "plugin": []}
    dims = {"mcp": [(n, c, "begriffe") for n, c, _r in picks], "skill": [], "agent": [], "plugin": []}
    primary = cr.resolve_primary(task, dims, catalogs, seeds)
    check("3b new domain routed by live catalog (kicad), concept stays None",
          primary.get("provider") == "kicad" and primary.get("concept") is None and not primary.get("gap"),
          "primary=%s concept=%s" % (primary.get("provider"), primary.get("concept")))


def case_gap():
    """4. No local coverage -> GAP flag + GAP line, never a crash."""
    cr = load(CR, "st_cr_router4")
    res = cr.decide("xyzzy quark flibflib")
    p = res.get("primary") or {}
    check("4a nonsense task -> gap=True, no provider", p.get("gap") is True and not p.get("provider"),
          "gap=%s provider=%s" % (p.get("gap"), p.get("provider")))
    line = cr.capability_line("xyzzy quark flibflib")
    check("4b GAP line mentions the gap / internet fallback", ("GAP" in line) or ("keine lokale Capability" in line),
          line)


def case_exit0():
    """5. Every CLI branch returns 0 (hook discipline)."""
    py = sys.executable
    branches = [
        [CR, "--task", "Video erstellen", "--json"],
        [CR, "--task", "xyzzy quark"],
        [CR, "--list-capabilities"],
        [CR, "--list-providers"],
    ]
    for args in branches:
        p = subprocess.run([py] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        check("5 exit-0: %s" % " ".join(args[1:]), p.returncode == 0, "exit=%s" % p.returncode)
    # The hook entry point itself never raises.
    cr = load(CR, "st_cr_router5")
    ok = True
    for t in ("Video erstellen", "xyzzy", "", "3d druck pruefen"):
        try:
            cr.capability_line(t)
        except Exception:
            ok = False
    check("5 hook capability_line never raises (all inputs)", ok)


def main():
    case_unpinning()
    case_seed_removal()
    case_new_domain()
    case_gap()
    case_exit0()
    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    total = len(RESULTS)
    print("=" * 60)
    print("capability-router selftest: %d/%d passed" % (passed, total))
    if passed != total:
        for n, ok, d in RESULTS:
            if not ok:
                print("  FAILED: " + n + ("  " + d if d else ""))
        return 1
    print("SELFTEST: ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
