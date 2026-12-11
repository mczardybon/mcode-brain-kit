# -*- coding: utf-8 -*-
"""capability-router.py - catalog-driven capability routing across ALL five
dimensions (model, MCP, skill, plugin, agent) for ANY domain.

Design (WP16, user-approved plan "domain-independent capability routing"):
  * No domain is pinned in this code. The live catalogs (skill, mcp, agent,
    model matrix, plugins) are the single source of truth: a newly installed
    provider becomes the recommendation automatically, as soon as it lands
    in a catalog.
  * capability-seeds.yaml is EDITABLE FALLBACK DATA ONLY. A live catalog
    provider that clears MIN_LOCAL_CONF always overrides a seed preference
    ("catalog beats seed"). Seeds answer GAPs and media-class defaults.
  * Exit-0 discipline: this tool never blocks a chat.

Usage:
  python capability-router.py --task "..."            # coherent best capability + call path
  python capability-router.py --task "..." --json
  python capability-router.py --list-capabilities    # seed concepts + catalog coverage
  python capability-router.py --list-providers       # provider inventory (all 5 dimensions)
  python capability-router.py --refresh              # rebuild catalogs + capability index

Hook usage (router-hook.py):
  cr = SourceFileLoader("capability_router_hook", "capability-router.py").load_module()
  print(cr.capability_line(prompt))
"""
import io
import json
import os
import re
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader

HOME = os.path.expanduser("~")
MINIMAX = os.path.join(HOME, ".minimax")
TOOLS = os.path.join(MINIMAX, "tools")
SEEDS = os.path.join(TOOLS, "capability-seeds.yaml")
INDEX = os.path.join(TOOLS, "capability-index.json")
DEBUG_LOG = os.path.join(TOOLS, "capability-router.log")

MODEL_ROUTER = os.path.join(TOOLS, "model-router.py")
SKILL_ROUTER = os.path.join(TOOLS, "skill-router.py")
MCP_ROUTER = os.path.join(TOOLS, "mcp-router.py")
AGENT_ROUTER = os.path.join(TOOLS, "agent-router.py")

# Identical search-order threshold as skill/mcp/agent-router
# (knowledge decision router-schwelle-085).
MIN_LOCAL_CONF = 0.85
# The capability layer answers "which of the AVAILABLE capabilities is the
# best one" - a weaker but clearly related live provider still beats a seed
# default. The conservative 0.55 fallback is documented in the brain
# (knowledge/decision/router-schwelle-085). The per-dimension routers keep
# their own 0.85 search-order gate (local vs. internet); this lower gate only
# decides catalog-vs-seed WITHIN the capability layer.
MIN_CAPABILITY_CONF = 0.55
INDEX_MAX_AGE = 6 * 3600

# Tie-break order when two dimensions clear the gate with equal confidence:
# the most direct call path first.
DIM_ORDER = {"mcp": 0, "skill": 1, "plugin": 2, "agent": 3}


def log(msg):
    try:
        if os.path.exists(DEBUG_LOG) and os.path.getsize(DEBUG_LOG) > 65536:
            try:
                os.replace(DEBUG_LOG, DEBUG_LOG + ".1")
            except Exception:
                pass
        with io.open(DEBUG_LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def _load_module(alias, path):
    try:
        if os.path.exists(path):
            return SourceFileLoader(alias, path).load_module()
    except Exception:
        pass
    return None


def load_routers():
    """Load the five dimension routers (each optional, never fatal)."""
    return {
        "model": _load_module("cap_model_router", MODEL_ROUTER),
        "skill": _load_module("cap_skill_router", SKILL_ROUTER),
        "mcp": _load_module("cap_mcp_router", MCP_ROUTER),
        "agent": _load_module("cap_agent_router", AGENT_ROUTER),
    }


def load_seeds():
    """Read capability-seeds.yaml (editable fallback data). Missing file ->
    empty structure (code still works, seeds simply unavailable)."""
    try:
        import yaml
        with io.open(SEEDS, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        if not isinstance(data, dict):
            return {}
        return data
    except Exception:
        return {}


def _norm_task(task):
    """Lowercase, hyphens to spaces: 'KI-Video' and 'ki video' both match."""
    return re.sub(r"\s+", " ", str(task or "").lower().replace("-", " ")).strip()


def _term_match(term, norm_task):
    t = str(term).lower().replace("-", " ").strip()
    if not t or t not in norm_task:
        return False
    # Short pure-ASCII terms need word-ish boundaries (prevents 'ui' inside
    # 'build', '3d' inside '13d' etc.).
    if re.fullmatch(r"[a-z0-9.]+", t) and len(t) <= 3:
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", norm_task))
    return True


def active_concepts(task, seeds):
    """Seed terms are 'what the user wants' detection. Returns
    [(concept_id, concept, matched_terms)] sorted by match strength."""
    caps = seeds.get("capabilities") or {}
    if not isinstance(caps, dict):
        return []
    norm = _norm_task(task)
    out = []
    for cid, cap in caps.items():
        if not isinstance(cap, dict):
            continue
        hits = [str(t) for t in (cap.get("terms") or []) if _term_match(t, norm)]
        if hits:
            out.append((str(cid), cap, hits))
    out.sort(key=lambda item: (-len(item[2]), item[0]))
    return out


def collect_dimensions(task, routers):
    """Run every dimension's LOCAL scoring (no internet fallback here -
    the per-dimension routers own the internet chain)."""
    dims = {"skill": [], "mcp": [], "plugin": [], "agent": []}
    catalogs = {"skill": [], "mcp": [], "agent": [], "plugin": []}

    skill = routers.get("skill")
    if skill:
        try:
            cat = skill.load_catalog() or []
            catalogs["skill"] = cat
            docs, idf = skill.build_index(cat)
            raw = skill.recommend(task, cat, docs, idf, limit=3, min_conf=0.0)
            dims["skill"] = [(k, c, r) for (k, c, r) in (raw or [])]
            try:
                plugins = skill.load_plugins(cat) or []
                catalogs["plugin"] = plugins
                raw_p = skill.recommend_plugins(task, plugins, limit=2)
                for plug, conf in (raw_p or []):
                    dims["plugin"].append((plug.get("name", "?"), conf, "plugin match"))
            except Exception:
                pass
        except Exception:
            pass

    mcp = routers.get("mcp")
    if mcp:
        try:
            cat = mcp.load_catalog() or []
            catalogs["mcp"] = cat
            docs, idf = mcp.build_index(cat)
            dims["mcp"] = list(mcp.local_picks(task, cat, docs, idf) or [])
        except Exception:
            pass

    agent = routers.get("agent")
    if agent:
        try:
            cat = agent.load_catalog() or []
            catalogs["agent"] = cat
            docs, idf = agent.build_index(cat)
            dims["agent"] = list(agent.local_picks(task, cat, docs, idf) or [])
        except Exception:
            pass

    model_info = {"class": None, "best": None, "mcode_id": None, "effort": None, "note": None}
    model = routers.get("model")
    if model:
        try:
            models = model.load_config()
            health, _age, _warn = model.load_matrix()
            if health is not None:
                cls, _hits, ranked = model.route(str(task)[:2000], models, health)
                model_info["class"] = cls
                if ranked:
                    best = ranked[0]
                    m = models.get(best) or {}
                    model_info["best"] = best
                    model_info["mcode_id"] = m.get("mcode_id")
                    model_info["effort"] = m.get("effort")
        except Exception as exc:
            model_info["note"] = "model-router error: " + type(exc).__name__
    dims["model"] = model_info
    return dims, catalogs


def _in_catalog(catalogs, dim, provider):
    if dim == "mcp":
        return any(e.get("name") == provider for e in catalogs.get("mcp", []))
    if dim == "skill":
        return any(e.get("key") == provider for e in catalogs.get("skill", []))
    if dim == "agent":
        return any(e.get("name") == provider for e in catalogs.get("agent", []))
    if dim == "plugin":
        return any(e.get("name") == provider for e in catalogs.get("plugin", []))
    return False


def resolve_primary(task, dims, catalogs, seeds):
    """Pick the single coherent 'best capability' for the task.

    1. Every catalog pick that clears MIN_CAPABILITY_CONF (the
       capability-layer gate) is a candidate.
    2. Highest confidence wins; ties go to the most direct call path
       (mcp > skill > plugin > agent).
    3. Nothing clears the gate + an active seed concept -> seed fallback
       (catalog-backed when the provider exists in a live catalog).
    4. Otherwise: GAP (no local capability) - the per-dimension routers own
       the internet fallback.
    """
    candidates = []
    for dim in ("mcp", "skill", "plugin", "agent"):
        for pick in dims.get(dim, []):
            provider, conf, _reason = pick[0], pick[1], (pick[2] if len(pick) > 2 else "")
            if conf >= MIN_CAPABILITY_CONF:
                candidates.append((float(conf), dim, provider, "catalog: " + str(_reason)))
    candidates.sort(key=lambda item: (-item[0], DIM_ORDER.get(item[1], 9)))

    concepts = active_concepts(task, seeds)
    concept_id = concepts[0][0] if concepts else None
    concept = concepts[0][1] if concepts else {}
    preferred = (concept.get("preferred") or {}) if isinstance(concept, dict) else {}

    if candidates:
        conf, dim, provider, source = candidates[0]
        return {
            "dimension": dim,
            "provider": provider,
            "confidence": round(conf, 2),
            "source": source,
            "gap": False,
            "concept": concept_id,
            "seed_overridden": bool(concepts and preferred.get(dim) and preferred[dim][0] != provider),
        }

    # Seed fallback path.
    for dim in ("mcp", "skill", "agent"):
        for cand in (preferred.get(dim) or []):
            if _in_catalog(catalogs, dim, cand):
                enabled = True
                if dim == "mcp":
                    entry = next((e for e in catalogs.get("mcp", []) if e.get("name") == cand), None)
                    enabled = bool((entry or {}).get("enabled", True))
                return {
                    "dimension": dim,
                    "provider": cand,
                    "confidence": 0.9,
                    "source": "seed (catalog-backed)" + ("" if enabled else " [server disabled]"),
                    "gap": False,
                    "concept": concept_id,
                    "seed_overridden": False,
                }
    first_pref = next((v for dim in ("mcp", "skill", "agent") for v in (preferred.get(dim) or [])[:1]), None)
    if first_pref and concepts:
        return {
            "dimension": "mcp" if preferred.get("mcp") else ("skill" if preferred.get("skill") else "agent"),
            "provider": first_pref,
            "confidence": 0.0,
            "source": "seed-fallback (provider not in live catalog)",
            "gap": True,
            "concept": concept_id,
            "seed_overridden": False,
        }
    return {
        "dimension": None,
        "provider": None,
        "confidence": 0.0,
        "source": "no local capability",
        "gap": True,
        "concept": concept_id,
        "seed_overridden": False,
    }


def call_path(dim, provider, dims, catalogs, seeds):
    """How to actually invoke the winning capability (catalog-derived)."""
    if dim == "mcp":
        entry = next((e for e in catalogs.get("mcp", []) if e.get("name") == provider), None)
        tools = [t for t in (entry or {}).get("tools") or [] if t]
        tools_txt = (", ".join(tools[:3]) + (" ..." if len(tools) > 3 else "")) if tools else "via capability_list"
        return 'tool_search("mcp__' + provider + '") -> mcp_invoke (Tools: ' + tools_txt + ")"
    if dim == "skill":
        return 'skill tool with name "' + provider + '"'
    if dim == "plugin":
        return "activate plugin '" + provider + "' (use its apps/MCP servers)"
    if dim == "agent":
        return 'task(agent_name="' + provider + '")'
    return "-"


def model_call_path(model_info):
    if not model_info.get("mcode_id"):
        return "FreeLLMAPI (auto) - no explicit model needed"
    part = (" effort=\"" + str(model_info["effort"]) + "\"") if model_info.get("effort") else ""
    return 'task(model="' + str(model_info["mcode_id"]) + '"' + part + ")"


def media_operation(provider, seeds, cls_hint):
    """Seed default operation for a media class, if the provider serves it."""
    cap = ((seeds.get("media_capabilities") or {}).get(cls_hint) or {})
    if isinstance(cap, dict) and cap.get("server") == provider and cap.get("operation"):
        return cap.get("operation")
    return None


def decide(task):
    """Full capability decision for one task. Always returns a dict."""
    task = str(task or "")
    routers = load_routers()
    seeds = load_seeds()
    dims, catalogs = collect_dimensions(task, routers)
    primary = resolve_primary(task, dims, catalogs, seeds)

    # Media-class enrichment: map the active concept back to a media class
    # and attach the seed default operation (catalog tools still win).
    if primary.get("concept"):
        media_class = ((seeds.get("capabilities") or {}).get(primary["concept"]) or {}).get("media_class")
        op = media_operation(primary.get("provider"), seeds, media_class)
        if op:
            primary["operation"] = op

    result = {
        "task": task,
        "primary": primary,
        "dimensions": {
            "skill": [(p, c) for p, c, _r in dims.get("skill", [])][:2],
            "mcp": [(p, c) for p, c, _r in dims.get("mcp", [])][:2],
            "agent": [(p, c) for p, c, _r in dims.get("agent", [])][:2],
            "plugin": [(p, c) for p, c, _r in dims.get("plugin", [])][:2],
            "model": dims.get("model", {}),
        },
        "seeds_version": int(seeds.get("version") or 0),
        "generated": int(time.time()),
    }
    if primary.get("dimension"):
        result["call_path"] = call_path(primary["dimension"], primary["provider"], dims, catalogs, seeds)
        result["model_path"] = model_call_path(dims.get("model", {}))
    return result


def capability_line(task):
    """The single [CAPABILITY-ROUTING] context line (hook output, German)."""
    try:
        d = decide(task)
    except Exception as exc:
        return "[CAPABILITY-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ")."
    p = d.get("primary") or {}
    short = re.sub(r"\s+", " ", str(task or ""))[:60]
    if not p.get("provider"):
        hint = ""
        if p.get("concept"):
            concept = ((load_seeds().get("capabilities") or {}).get(p["concept"]) or {})
            hint = " Seed-Hinweis: " + str(concept.get("gap_hint") or "")
        return ("[CAPABILITY-ROUTING] Aufgabe \"" + short + "\": keine lokale Capability (GAP) - "
                "per Dimension-Router im Internet suchen (search_plugins/web_search)." + hint)
    bits = [
        "[CAPABILITY-ROUTING] Aufgabe \"" + short + "\" -> beste Capability: " +
        str(p["dimension"]) + ":" + str(p["provider"]) + " (" + str(int(round(float(p.get("confidence", 0.0)) * 100))) +
        "%, " + str(p.get("source", "catalog")) + ")"
    ]
    if p.get("concept"):
        bits.append(" Konzept=" + str(p["concept"]))
    if p.get("operation"):
        bits.append(" Operation=" + str(p["operation"]))
    bits.append(" Aufruf: " + str(d.get("call_path") or "-"))
    dims = d.get("dimensions") or {}
    extras = []
    for name in ("skill", "agent"):
        picks = dims.get(name) or []
        if picks and picks[0][0] != p.get("provider"):
            extras.append(name + "=" + str(picks[0][0]) + " (" + str(int(round(float(picks[0][1]) * 100))) + "%)")
    model_info = dims.get("model") or {}
    if model_info.get("mcode_id"):
        extras.append("Modell=" + str(model_info["mcode_id"]) + " (Klasse=" + str(model_info.get("class")) + ")")
    elif model_info.get("class"):
        extras.append("Modell=FreeLLMAPI auto (Klasse=" + str(model_info.get("class")) + ")")
    if extras:
        bits.append(" dazu: " + "; ".join(extras))
    return " ".join(bits)


# ---------------------------------------------------------------------------
# Index + CLI
# ---------------------------------------------------------------------------

def build_index(routers=None, seeds=None):
    """Aggregate all five catalogs + seeds into capability-index.json."""
    routers = routers or load_routers()
    seeds = seeds or load_seeds()
    counts, providers = {}, {"mcp": [], "skill": [], "agent": [], "plugin": [], "model": []}
    skill = routers.get("skill")
    if skill:
        try:
            cat = skill.load_catalog() or []
            counts["skills"] = len(cat)
            providers["skill"] = sorted(e.get("key", "") for e in cat)
            plugs = skill.load_plugins(cat) or []
            counts["plugins"] = len(plugs)
            providers["plugin"] = sorted(p.get("name", "") for p in plugs)
        except Exception:
            pass
    mcp = routers.get("mcp")
    if mcp:
        try:
            cat = mcp.load_catalog() or []
            counts["mcp"] = len(cat)
            providers["mcp"] = sorted(e.get("name", "") for e in cat)
        except Exception:
            pass
    agent = routers.get("agent")
    if agent:
        try:
            cat = agent.load_catalog() or []
            counts["agents"] = len(cat)
            providers["agent"] = sorted(e.get("name", "") for e in cat)
        except Exception:
            pass
    model = routers.get("model")
    if model:
        try:
            models = model.load_config() or {}
            counts["models"] = len(models)
            providers["model"] = sorted(models.keys())
        except Exception:
            pass
    caps = {cid: {"description": cap.get("description", ""),
                  "terms": len(cap.get("terms") or []),
                  "preferred": cap.get("preferred") or {},
                  "media_class": cap.get("media_class")}
            for cid, cap in (seeds.get("capabilities") or {}).items() if isinstance(cap, dict)}
    index = {
        "built": int(time.time()),
        "sources": counts,
        "capabilities": caps,
        "media_capabilities": seeds.get("media_capabilities") or {},
        "providers": providers,
    }
    try:
        tmp = INDEX + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as fh:
            json.dump(index, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, INDEX)
    except Exception:
        pass
    return index


def index_valid(max_age=INDEX_MAX_AGE):
    if not os.path.exists(INDEX):
        return False
    try:
        if time.time() - os.path.getmtime(INDEX) > max_age:
            return False
        with io.open(INDEX, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return isinstance(data, dict) and "providers" in data
    except Exception:
        return False


def main(argv):
    task = None
    flags = set()
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--task" and i + 1 < len(argv):
            task = argv[i + 1]
            i += 2
            continue
        if a in ("--json", "--list-capabilities", "--list-providers", "--refresh", "--help"):
            flags.add(a)
        i += 1

    if "--refresh" in flags:
        notes = []
        for name in ("skill-router.py", "mcp-router.py", "agent-router.py"):
            try:
                r = subprocess.run([sys.executable, os.path.join(TOOLS, name), "--refresh"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
                notes.append(name + (" ok" if r.returncode == 0 else " failed"))
            except Exception:
                notes.append(name + " skipped")
        # Model matrix: start the probe detached (never block the caller).
        probe = os.path.join(TOOLS, "router-probe.py")
        if os.path.exists(probe):
            try:
                flags_sub = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS if os.name == "nt" else 0
                logf = open(os.path.join(TOOLS, "router-probe.log"), "ab")
                subprocess.Popen([sys.executable, probe], stdin=subprocess.DEVNULL,
                                 stdout=logf, stderr=subprocess.DEVNULL,
                                 close_fds=True, creationflags=flags_sub)
                notes.append("router-probe.py started in background")
            except Exception:
                notes.append("probe skipped")
        build_index()
        print("capability-refresh: " + "; ".join(notes))
        print("capability-index.json rebuilt.")
        return 0

    if "--list-capabilities" in flags:
        index = build_index() if not index_valid() else json.load(io.open(INDEX, "r", encoding="utf-8"))
        prov = index.get("providers") or {}
        print("Capability-Konzepte (Seeds) mit lokaler Katalog-Abdeckung:")
        for cid, cap in (index.get("capabilities") or {}).items():
            pref = cap.get("preferred") or {}
            cov = []
            for dim in ("mcp", "skill", "agent"):
                names = [n for n in (pref.get(dim) or []) if n in (prov.get(dim) or [])]
                if names:
                    cov.append(dim + "=" + "/".join(names[:2]))
            line = "  %-12s %s" % (cid, cap.get("description", ""))
            line += (" | abgedeckt: " + "; ".join(cov)) if cov else " | NICHT im lokalen Katalog (Seed-Fallback/GAP)"
            print(line)
        return 0

    if "--list-providers" in flags:
        index = build_index() if not index_valid() else json.load(io.open(INDEX, "r", encoding="utf-8"))
        prov = index.get("providers") or {}
        for dim in ("mcp", "skill", "agent", "plugin", "model"):
            names = prov.get(dim) or []
            print("%s (%d): %s" % (dim.upper(), len(names), ", ".join(names[:12]) + (" ..." if len(names) > 12 else "")))
        return 0

    if not task:
        print("Benutzung: python capability-router.py --task \"Aufgabenbeschreibung\" [--json]")
        print("  --list-capabilities | --list-providers | --refresh")
        return 2

    result = decide(task)
    if "--json" in flags:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0

    p = result.get("primary") or {}
    dims = result.get("dimensions") or {}
    print("AUFGABE: " + str(task))
    if p.get("provider"):
        print("BESTE CAPABILITY: " + str(p.get("dimension")) + ":" + str(p.get("provider")) +
              " (" + str(int(round(float(p.get("confidence", 0.0)) * 100))) + "%, " + str(p.get("source")) + ")")
        if p.get("concept"):
            src = str(p.get("source", ""))
            if src.startswith("seed"):
                print("Konzept:       " + str(p.get("concept")) + " (Seed-Fallback aktiv, Katalog uebersteuert bei naechstem Treffer >= 85%)")
            elif p.get("seed_overridden"):
                print("Konzept:       " + str(p.get("concept")) + " - Katalog uebersteuert Seed-Empfehlung")
            else:
                print("Konzept:       " + str(p.get("concept")))
        if p.get("operation"):
            print("Operation:     " + str(p.get("operation")))
        print("Aufruf-Pfad:   " + str(result.get("call_path") or "-"))
    else:
        print("KEINE LOKALE CAPABILITY (GAP) - Internet-Fallback per Dimension-Router.")
    for dim in ("skill", "mcp", "agent", "plugin"):
        picks = dims.get(dim) or []
        if picks:
            print("  %-7s %s" % (dim, "; ".join("%s (%d%%)" % (a, int(round(float(b) * 100))) for a, b in picks[:2])))
        else:
            print("  %-7s -" % dim)
    model_info = dims.get("model") or {}
    if model_info.get("mcode_id"):
        print("  Modell : " + str(model_info["mcode_id"]) + " (Klasse=" + str(model_info.get("class")) + ")")
    elif model_info.get("class"):
        print("  Modell : FreeLLMAPI auto (Klasse=" + str(model_info.get("class")) + ")")
    print("Modell-Pfad: " + str(result.get("model_path") or model_call_path(model_info)))
    log("task=" + str(task)[:80].replace("\n", " ") + " primary=" + str(p.get("provider")) +
        " gap=" + str(bool(p.get("gap"))))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:
        log("FATAL " + repr(exc))
        print("[CAPABILITY-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ") - Exit-0-Disziplin.")
        sys.exit(0)
