# -*- coding: utf-8 -*-
"""model-router.py - waehlt das beste Modell fuer eine Aufgabe.

Routet NUR zwischen den Nicht-FreeLLMAPI-Modellen aus config.yaml
(FreeLLMAPI routed selbst automatisch - dafuer ist nichts zu tun).

Datenquellen:
  config.yaml        -> Faehigkeiten (attachment, Modalitaeten, Kontext, reasoning)
  model-matrix.json  -> Gesundheit + Latenz (via router-probe.py)

Benutzung:
  python model-router.py --task "Aufgabenbeschreibung"          # Empfehlung + Top3
  python model-router.py --task "..." --json                     # strukturiert
  python model-router.py --list                                  # verfuegbare Modelle
  python model-router.py --refresh                               # Matrix neu messen
"""
import json, os, subprocess, sys, time

import yaml

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".minimax", "config.yaml")
MATRIX = os.path.join(HOME, ".minimax", "tools", "model-matrix.json")
PROBE = os.path.join(HOME, ".minimax", "tools", "router-probe.py")
MCP_JSON = os.path.join(HOME, ".minimax", "mcp.json")
MAX_AGE_H = 12.0

# TTL-gated Lazy-Background-Auto-Refresh: wenn die Matrix aelter als
# REFRESH_TTL_H ist und keine frische Probe laeuft (Lock-Dedup), wird
# router-probe.py entkoppelt im Hintergrund gestartet (nicht blockierend).
# Kein Cron, keine Probe pro Anfrage - die Matrix bleibt bei Nutzung max.
# ca. REFRESH_TTL_H alt und wird beim naechsten Router-Abzug nachgeholt.
REFRESH_TTL_H = 6.0                    # Auto-Refresh-TTL (h), tunable
PROBE_LOCK = os.path.join(HOME, ".minimax", "tools", "model-matrix.probe.lock")
PROBE_MAX_LOCK_AGE_S = 900             # 15 min: aelteres Lock => Probe tot, neu erlauben
PROBE_LOG = os.path.join(HOME, ".minimax", "tools", "router-probe.log")

# Nur Provider, die direkt testbar sind und als Router-Ziel taugen.
# frellmapi_main ist bewusst NICHT dabei: der FreeLLMAPI-Router routet selbst
# automatisch (Ziel-Vorgabe) - er ist kein Ziel fuer unsere Auswahl.
ROUTABLE = ("cline-pass", "oneapikey")

# Kuratierte Prioritaeten pro Aufgabenklasse (bestes zuerst).
# Grundlage: Messwerte (Latenz, Tools, Stream) + Faehigkeiten aus config.yaml.
PRIORITY = {
    "video": ["cline-pass/qwen3.8-max", "cline-pass/qwen3.7-max", "cline-pass/qwen3.7-plus"],
    "image": ["cline-pass/qwen3.8-max", "cline-pass/qwen3.7-max", "cline-pass/qwen3.7-plus",
              "cline-pass/kimi-k3", "cline-pass/mimo-v2.6-pro",
              "cline-pass/muse-spark-1.3-contributor"],
    "uncensored": ["dealignai-glm-5.3-uncensored-fp8:free",
                   "dealignai-glm-5.3-flash-uncensored-fp8:free",
                   "dealignai-deepseek-v4.1-flash-uncensored-fp8:free"],
    "deep": ["cline-pass/qwen3.8-max", "cline-pass/deepseek-v4-pro", "cline-pass/qwen3.7-max",
             "cline-pass/kimi-k3", "cline-pass/glm-5.3",
             "cline-pass/deepseek-v4.1-flash-1017"],
    "fast": ["cline-pass/glm-5.3-flash", "cline-pass/deepseek-v4.1-flash-1017",
             "cline-pass/mimo-v2.6-pro", "cline-pass/kimi-k3", "cline-pass/glm-5.3"],
    "balanced": ["cline-pass/qwen3.8-max", "cline-pass/deepseek-v4-pro",
                 "cline-pass/kimi-k3", "cline-pass/glm-5.3",
                 "cline-pass/deepseek-v4.1-flash-1017"],
}

KEYWORDS = {
    "video": ["video", ".mp4", ".mov", "footage", "film", "clip", "kamera",
              "werbefilm", "trailer"],
    "image": ["bild", "screenshot", "foto", "image", "picture", ".png", ".jpg",
              ".jpeg", ".webp", "grafik", "abbildung", "scan"],
    "audio": ["audio", "ton", "sound", "speech", "sprecher", "stimme", "tts",
              "sprach", "voiceover"],
    "music": ["musik", "music", "song", "melodie", "soundtrack", "beat",
              "komposition", "lied"],
    "uncensored": ["uncensored", "unzensiert", "nsfw", "zensur", "ohne filter",
                   "jailbreak", "dealignai"],
    "deep": ["code", "coding", "debug", "bug", "fehler", "architektur", "refactor",
             "algorithmus", "mathe", "beweis", "komplex", "analys", "audit",
             "sicherheit", "konzept", "strateg", "review", "optimier", "skript",
             "script", "programmier", "implementier", "api", "sql", "regex",
             "test", "migration", "performance", "race condition", "debugging",
             "plan", "entwurf", "design", "datenbank", "infrastruktur"],
    "fast": ["schnell", "kurz", "simple", "einfach", "uebersetz", "übersetz",
             "translate", "zusammenfass", "fasse zusammen", "summary", "umbenenn",
             "formatier", "zaehl", "zähl", "liste", "wie heisst", "wie heißt",
             "erklaer kurz", "erklär kurz", "smalltalk", "hallo", "danke"],
}

CONSTRAINTS = {
    "oneapikey": "Free-Lane: nur 1 Request gleichzeitig pro Account (nie parallel dispatchen)",
}

# Generation/media task classes are delivered by MCP servers (e.g.
# minimax-design exposes generate_image/video/speech/music/edit_media), NOT by
# text LLMs. The text-LLM matrix below is only a fallback for ANALYZING
# existing media. A media class must never be reported as "KEIN MODELL" just
# because no text LLM accepts that input modality -- the tool path serves it.
#
# WP16 unpinning: the mapping is DATA, not code. It is read from
# capability-seeds.yaml (editable, user-level); the dict below remains a
# code-level FALLBACK only, used when the seed file is missing or invalid.
SEEDS = os.path.join(os.path.dirname(MATRIX), "capability-seeds.yaml")
MEDIA_CAPABILITY_FALLBACK = {
    "video":      {"server": "minimax-design", "operation": "generate_video"},
    "image":      {"server": "minimax-design", "operation": "generate_image",
                   "edit": "retouch-images"},
    "audio":      {"server": "minimax-design", "operation": "generate_speech"},
    "music":      {"server": "minimax-design", "operation": "generate_music"},
    "media_edit": {"server": "minimax-design", "operation": "edit_media",
                   "alt": {"video": "openchatcut", "image": "retouch-images"}},
}
MEDIA_CAPABILITY = dict(MEDIA_CAPABILITY_FALLBACK)


def load_media_capability():
    """Read the media capability mapping from capability-seeds.yaml.

    Data-driven since WP16: the seed file is the single editable source for
    'which provider serves which media class'. Missing or invalid file ->
    code fallback (MEDIA_CAPABILITY_FALLBACK), never a crash.
    """
    global MEDIA_CAPABILITY
    try:
        with open(SEEDS, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        mc = data.get("media_capabilities")
        out = {}
        if isinstance(mc, dict):
            for cls, cap in mc.items():
                if isinstance(cap, dict) and cap.get("server") and cap.get("operation"):
                    out[str(cls)] = cap
        if out:
            MEDIA_CAPABILITY = out
    except Exception:
        pass
    return MEDIA_CAPABILITY


load_media_capability()

# Text-LLM analysis fallbacks per media class (used only to inspect/analyze
# existing media, not to generate it). Added so route() never crashes on the
# new audio/music classes.
PRIORITY.setdefault("audio", ["cline-pass/qwen3.8-max", "cline-pass/kimi-k3",
                              "cline-pass/glm-5.3"])
PRIORITY.setdefault("music", ["cline-pass/qwen3.8-max", "cline-pass/kimi-k3",
                               "cline-pass/glm-5.3"])


def load_config():
    with open(CONFIG, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    default_effort = ((data.get("defaultModelThinking") or {}).get("effort")) or "high"
    models = {}
    for prov in ROUTABLE:
        p = (data.get("custom_provider") or {}).get(prov) or {}
        for key, meta in (p.get("models") or {}).items():
            meta = meta or {}
            efforts = ((meta.get("thinking") or {}).get("effortOptions")) or []
            if default_effort in efforts:
                effort = default_effort
            elif efforts:
                effort = efforts[-1]
            else:
                effort = None
            models[key] = {
                "provider": prov,
                "key": key,
                "mcode_id": "custom_provider:" + prov + "/" + key,
                "attachment": bool(meta.get("attachment")),
                "input": ((meta.get("modalities") or {}).get("input")) or ["text"],
                "context": ((meta.get("limit") or {}).get("context")) or 0,
                "reasoning": bool(meta.get("reasoning")),
                "effort": effort,
                "effort_options": efforts,
                "enabled": meta.get("enabled", True),
            }
    return models


def load_matrix():
    if not os.path.exists(MATRIX):
        return None, None, "model-matrix.json fehlt - erst python router-probe.py laufen lassen"
    age_h = (time.time() - os.path.getmtime(MATRIX)) / 3600.0
    with open(MATRIX, encoding="utf-8") as fh:
        matrix = json.load(fh)
    health = {}
    for entry in matrix.get("models", []):
        health[entry["model"]] = {
            "ok": entry.get("verdict") == "OK",
            "verdict": entry.get("verdict"),
            "flaky": bool((entry.get("chat") or {}).get("flaky")),
            "chat_secs": (entry.get("chat") or {}).get("secs"),
            "tools": (entry.get("tools") or {}).get("ok"),
            "stream": (entry.get("stream") or {}).get("ok"),
        }
    warn = None
    if age_h > MAX_AGE_H:
        warn = "Matrix ist %.1f h alt - fuer frische Daten: python model-router.py --refresh" % age_h
    return health, age_h, warn


def _matrix_age_h():
    """Matrix-Alter in Stunden; fehlende Matrix => sehr alt (grosser Wert)."""
    if not os.path.exists(MATRIX):
        return 1e9
    return (time.time() - os.path.getmtime(MATRIX)) / 3600.0


def maybe_autorefresh(age_h=None, force=False):
    """TTL-gated, nicht blockierender Hintergrund-Refresh der model-matrix.json.

    Triggert NUR, wenn die Matrix aelter als REFRESH_TTL_H ist (oder force=True)
    und keine frische Probe laeuft (Lock-Dedup). Startet router-probe.py als
    entkoppelten Hintergrund-Prozess, damit der Aufrufer (Hook/CLI) sofort
    zurueckkehrt. Liefert einen Hinweis-String fuer die [MODELL-ROUTING]-Zeile
    zurueck, oder None (keine Aktion). Wirft nie eine Exception (Exit-0-Disziplin).
    """
    try:
        age = _matrix_age_h() if age_h is None else float(age_h)
        if not force and age <= REFRESH_TTL_H:
            return None
        # Lock-Dedup: frisches Lock => Probe laeuft gerade / wurde soeben gestartet.
        now = time.time()
        lock_ts = 0.0
        if os.path.exists(PROBE_LOCK):
            try:
                with open(PROBE_LOCK, "r", encoding="utf-8") as fh:
                    lock_ts = float((fh.read().strip() or "0"))
            except Exception:
                lock_ts = 0.0
            if now - lock_ts < PROBE_MAX_LOCK_AGE_S:
                return ("Matrix-Pruefung laeuft gerade im Hintergrund (Lock aktiv) - "
                        "diese Empfehlung basiert auf Daten von vor %.1f h." % age)
        # Lock setzen (Timestamp) und Probe entkoppelt im Hintergrund starten.
        with open(PROBE_LOCK, "w", encoding="utf-8") as fh:
            fh.write(str(now))
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        else:
            flags = 0
        logf = open(PROBE_LOG, "ab")
        subprocess.Popen(
            [sys.executable, PROBE],
            stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT,
            close_fds=True, creationflags=flags,
        )
        return ("Matrix wird im Hintergrund aktualisiert (Alter %.1f h); diese Empfehlung "
                "basiert auf Daten von vor %.1f h - frisch nach ca. Probe-Laufzeit." % (age, age))
    except Exception:
        return None


def is_media_class(cls):
    """True when the task class is a generation/media class served by an MCP."""
    return cls in MEDIA_CAPABILITY


def mcp_enabled(server_name):
    """Read-only cross-check: is the MCP server present and enabled in mcp.json?

    Never blocks on failure (returns False) so the hook keeps its Exit-0
    discipline. Read-only: this only opens mcp.json for parsing.
    """
    try:
        with open(MCP_JSON, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return False
    entry = (data.get("mcpServers") or {}).get(server_name)
    if not isinstance(entry, dict):
        return False
    return bool(entry.get("enabled", True))


def media_pointer(cls):
    """Return a dict describing the MCP path that serves a media class.

    Returns None for non-media classes. The pointer always names the MCP
    server, the generate_/edit_ operation, and how to reach it
    (tool_search + capability_list), plus a live-enabled flag from mcp.json.
    """
    cap = MEDIA_CAPABILITY.get(cls)
    if not cap:
        return None
    server = cap["server"]
    enabled = mcp_enabled(server)
    discover = 'tool_search("mcp__' + server + '")'
    note = ("MCP-Server " + server + " liefert Operation '" + cap["operation"] +
            "' (Zugriff: " + discover + " -> capability_list -> " + cap["operation"] + ")")
    if not enabled:
        note += " [ACHTUNG: " + server + " ist in mcp.json deaktiviert - vorab aktivieren]"
    return {
        "cls": cls,
        "server": server,
        "operation": cap["operation"],
        "edit": cap.get("edit"),
        "alt": cap.get("alt"),
        "enabled": enabled,
        "discover": discover,
        "note": note,
    }


def classify(task):
    t = (task or "").lower()
    hits = {cls: sum(1 for kw in words if kw in t) for cls, words in KEYWORDS.items()}
    # Harte Anforderungen (Modalitaet/Zensur) schlagen Keyword-Scores
    if hits["video"]:
        return "video", hits
    if hits["image"]:
        return "image", hits
    if hits.get("audio"):
        return "audio", hits
    if hits.get("music"):
        return "music", hits
    if hits["uncensored"]:
        return "uncensored", hits
    deep, fast = hits["deep"], hits["fast"]
    if deep > fast:
        return "deep", hits
    if fast > deep:
        return "fast", hits
    return "balanced", hits


def route(task, models, health):
    cls, hits = classify(task)

    def capable(key, m):
        if cls == "video":
            return "video" in m["input"]
        if cls == "image":
            return m["attachment"] and ("image" in m["input"] or "video" in m["input"])
        return True

    def healthy(key, allow_flaky):
        h = health.get(key)
        if not h or not h["ok"]:
            return False
        if h["flaky"] and not allow_flaky:
            return False
        return True

    # Harte Regel: nur Modelle empfehlen, die tatsaechlich in config.yaml stehen.
    # (Schuetzt davor, dass der Router Namen empfiehlt, die es in der Liste nicht gibt.)
    # Media-Klassen koennen hier leer bleiben: sie werden per MCP geliefert (siehe main()).
    priority = PRIORITY.get(cls, [])
    ranked = []
    for pref in priority:
        m = models.get(pref)
        if not m or not m["enabled"] or not capable(pref, m):
            continue
        if healthy(pref, allow_flaky=False):
            ranked.append(pref)
    # Flaky/ungeprueft als Fallback anhaengen
    if not ranked:
        for pref in priority:
            m = models.get(pref)
            if m and m["enabled"] and capable(pref, m) and healthy(pref, allow_flaky=True):
                ranked.append(pref)
    if not ranked:
        for key, m in models.items():
            if m["enabled"] and capable(key, m) and healthy(key, allow_flaky=True):
                ranked.append(key)

    return cls, hits, ranked


def main():
    args = sys.argv[1:]
    if "--refresh" in args:
        print("Matrix wird neu gemessen (router-probe.py) ...", file=sys.stderr)
        subprocess.run([sys.executable, PROBE], check=False)
        args = [a for a in args if a != "--refresh"]

    models = load_config()
    health, age_h, warn = load_matrix()
    if warn:
        print("WARNUNG: " + warn, file=sys.stderr)
    if health is None:
        print("FEHLER: " + str(age_h))
        return 2

    if "--list" in args:
        rows = []
        for key, m in sorted(models.items()):
            h = health.get(key) or {}
            rows.append((m["provider"], key, h.get("verdict", "?"),
                         h.get("chat_secs"), "attachment" if m["attachment"] else "text-only",
                         ",".join(m["input"]), m["context"]))
        print("%-10s %-45s %-8s %-6s %-11s %-16s %s" % (
            "PROVIDER", "MODELL", "STATUS", "SEK", "ATTACH", "INPUT", "KONTEXT"))
        for r in rows:
            print("%-10s %-45s %-8s %-6s %-11s %-16s %s" % r)
        return 0

    task = None
    if "--task" in args:
        i = args.index("--task")
        if i + 1 < len(args):
            task = args[i + 1]
    if not task:
        print("Benutzung: python model-router.py --task \"Aufgabenbeschreibung\"")
        return 2

    cls, hits, ranked = route(task, models, health)
    if is_media_class(cls):
        media = media_pointer(cls)
        analysis = ranked[0] if ranked else None
        analysis_txt = (" Analyse vorhandener Medien: " + analysis + ".") if analysis else ""
        if "--json" in args:
            result = {
                "class": cls,
                "media_served": True,
                "mcp_server": media["server"],
                "operation": media["operation"],
                "discover": media["discover"],
                "enabled": media["enabled"],
                "note": media["note"],
                "analysis_model": analysis,
                "reason": "media class '" + cls + "' is served by MCP, not a text LLM",
            }
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            print("MEDIA-KLASSE: " + cls)
            print("Geliefert ueber MCP: " + media["server"] + " (Operation: " + media["operation"] + ")")
            print("Zugriff: " + media["discover"] + " -> capability_list -> " + media["operation"])
            if not media["enabled"]:
                print("ACHTUNG: MCP-Server " + media["server"] + " ist deaktiviert - vorab aktivieren.")
            print("Kein Text-Modell erforderlich - nicht an ein LLM delegieren.")
            if analysis_txt:
                print(analysis_txt)
        return 0
    if not ranked:
        print("KEIN MODELL verfuegbar fuer Klasse '" + cls + "'")
        return 1
    best = ranked[0]
    m = models[best]
    h = health.get(best) or {}
    reason_bits = ["Klasse=" + cls,
                   "hits=" + json.dumps({k: v for k, v in hits.items() if v}, ensure_ascii=False),
                   "chat=" + str(h.get("chat_secs")) + "s",
                   "tools=" + str(h.get("tools")), "stream=" + str(h.get("stream"))]
    if m["provider"] in CONSTRAINTS:
        reason_bits.append(CONSTRAINTS[m["provider"]])
    result = {
        "class": cls,
        "best": best,
        "mcode_id": m["mcode_id"],
        "effort": m.get("effort"),
        "effort_options": m.get("effort_options"),
        "reason": "; ".join(reason_bits),
        "alternatives": ranked[1:4],
        "matrix_age_h": round(age_h, 1) if age_h else None,
    }
    if "--json" in args:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print("BESTES MODELL:", best)
        print("MCode-ID:     ", m["mcode_id"])
        opts = m.get("effort_options") or []
        if m.get("effort"):
            print("Effort:       ", m.get("effort"), "(Optionen: " + ", ".join(opts) + ")")
        else:
            print("Effort:        nicht noetig (keine effortOptions deklariert)")
        print("Klasse:       ", cls)
        print("Begruendung:  ", result["reason"])
        print("Alternativen: ", ", ".join(ranked[1:4]) or "-")
    return 0


if __name__ == "__main__":
    sys.exit(main())
