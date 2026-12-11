# -*- coding: utf-8 -*-
"""mcp-router.py - picks the best MCP server for a task.

Standalone MCP router, modeled on agent-router.py / skill-router.py
(08.12.2026, user decision: "MCP-Router entsprechend der anderen Router
aufbauen - wie alle anderen funktionieren und eingesetzt werden koennen").
The previous version of this file was a decommissioned stub that
delegated to skill-router.py.

Search order (same discipline as agent-router):
  1. FIRST local: the MCP catalog - profile servers from
     ~/.minimax/mcp.json plus plugin/built-in servers from
     ~/.minimax/mcp-runtime-names.json (both read-only).
  2. THEN the internet (search_plugins + web_search) when no local
     server is good enough. Installing a new MCP server happens only
     via mcp-manage with user consent.

Two operating modes:
  python mcp-router.py                    # Hook mode: reads the payload
                                          # from stdin, prints EXACTLY ONE
                                          # [MCP-ROUTING] context line
  python mcp-router.py --task "..."       # manual recommendation
  python mcp-router.py --task "..." --json
  python mcp-router.py --list            # show catalog
  python mcp-router.py --refresh          # rebuild the catalog cache

Data sources (read-only):
  ~/.minimax/mcp.json                -> profile servers (enabled/type/description)
  ~/.minimax/mcp-runtime-names.json  -> server -> tool names (runtime-managed)

WICHTIG: the hook ALWAYS exits with code 0. A failure here must never
block a chat (Exit 2 would be blocking).
"""
import hashlib
import io
import json
import os
import re
import sys
import time

HOME = os.path.expanduser("~")
MINIMAX = os.path.join(HOME, ".minimax")
TOOLS = os.path.join(MINIMAX, "tools")
MCP_JSON = os.path.join(MINIMAX, "mcp.json")
RUNTIME_NAMES = os.path.join(MINIMAX, "mcp-runtime-names.json")
CACHE = os.path.join(TOOLS, "mcp-catalog.json")
DEBUG_LOG = os.path.join(TOOLS, "mcp-router.log")
CACHE_MAX_AGE = 6 * 3600

# Search-order threshold: exact names and curated rule hits (alias bypass)
# stay local at ANY threshold; below MIN_LOCAL_SCORE, pure token matches
# route to the internet chain (search_plugins + web_search).
#
# 0.85 (user decision 06.12.2026, knowledge-router-schwelle-085): identical
# to agent-router / skill-router; the conservative fallback 0.55 is
# documented in the brain decision records. Per-router calibration ran via
# threshold-calibration.py --mcp (knowledge decision mcp-router-eigenstaendig).
MIN_LOCAL_SCORE = 0.85

# Informational only (never influences scoring): which runtime-only
# servers come from plugins vs. built-ins.
PLUGIN_NAMES = {
    "chrome-devtools", "dynamic-workflows", "mcode-browser",
    "mcode-trajectory-studio", "minimax-bot", "nowledge-mem", "rea",
    "cutline", "powercontext", "cq-viewer", "retouch-images", "openchatcut",
}

# Same stopword discipline as the agent-router.
STOPWORDS = set("""
der die das den dem des ein eine einen einem einer und oder aber auch noch nur schon
ist sind war waren sein hat haben hatte wird werden wurde wurden kann koennen
ich du er sie es wir ihr mir mich dir dich uns euch mein meine dein deine
bitte mal doch nicht fuer für mit von auf aus bei nach vor ueber unter
das dass ob wie was wer wo wann warum welches welche welcher
the and for with from that this these those you your our its their are was were will
can could should would have has had make makes made create creates created build builds
use using used please just also more most very into out over under about
python script datei files file problem loesung frage antwort
chat chats systemcheck antworte antworten ok
""".split())

TOKEN_RE = re.compile(r"[a-z0-9\u00e4\u00f6\u00fc\u00df][a-z0-9\u00e4\u00f6\u00fc\u00df._+#-]{2,}")

# Curated task patterns -> server names (high precision, German + English).
# Carried over from skill-router.MCP_KEYWORDS (lines 852-868); the confidence
# formula is identical (0.94 - 0.01*rule_index - 0.05*rank) so the behaviour
# of the clause embedded in [SKILL-ROUTING] stays reproducible. Families
# added per plan: gcode -> cq-viewer, helm -> kubectl-mcp. Names missing
# from the catalog are skipped (e.g. "text-to-cad" is a skill, not a server).
MCP_RULES = [
    (r"kicad|platine|\bpcb\b|schaltplan|footprint|gerber|leiterplatte", ["kicad"]),
    (r"freecad|\bcad\b|modellier|3d.?modell|parametrisch|solid", ["freecad", "text-to-cad"]),
    (r"minimax.?design|design.?projekt|werbeclip|markenbild", ["minimax-design"]),
    (r"chrome.?devtools|\blcp\b|core.?web.?vitals|ladezeit|netzwerk.?trace", ["chrome-devtools"]),
    (r"(automatisier|steuer|bedien).{0,20}browser|browser.{0,15}(bedien|steuer|automatis)|webseite.{0,15}(klick|formular)|screenshot.{0,10}web", ["mcode-browser"]),
    (r"reverse.?engineer|dekompilier|binar.{0,10}analys", ["rea"]),
    (r"trajectory|session.{0,12}(dauer|kosten|tokens|verlauf)|(dauer|lange|teuer|kosten|tokens).{0,28}session|was ist passiert", ["mcode-trajectory-studio"]),
    (r"workflow|dynamische.{0,10}schritte|pipeline.{0,10}(definier|bau)", ["dynamic-workflows"]),
    (r"3d.?druck|\bstl\b|overhang|fdm|gcode", ["cq-viewer"]),
    (r"video.{0,12}(schnitt|schneid|cut)|untertitel|timeline", ["cutline"]),
    (r"team.{0,10}(dispatch|aufgab)|nachricht.{0,25}team|bot.{0,10}(nachricht|gruppe)|helper", ["minimax-bot"]),
    (r"memory|gedaechtnis|gedächtnis|projektkontext|wiedervorlage", ["nowledge-mem", "powercontext"]),
    (r"\bdocker\b|container.{0,15}(start|stop|list)|image.{0,10}(pull|push)|\bcontainerd\b", ["docker-hub"]),
    (r"kubectl|kubernetes|\bk8s\b|helm", ["kubectl-mcp"]),
    (r"rancher|rdctl|rd-?engine", ["rdctl"]),
    (r"filecommander|\bfc_\w+|datei.{0,20}(kopie|verschieb|zusammenfass|inventar)", ["filecommander"]),
    (r"retusche|bildbearbeitung|bild.{0,12}(ebene|auswahl|farbe)|foto.{0,12}(retusch|verbesser|bearbeit)|lichthuebung", ["retouch-images"]),
    (r"openchatcut|minimax.?video|multitrack|remotion|video.{0,15}(projekt|bearbeit)", ["openchatcut"]),
    # Generic media-GENERATION rules (WP15 fix) placed LAST so they are the
    # lowest-priority curated rules: specialized rules above (cutline,
    # openchatcut, retouch-images) win for edit/retouch/track prompts, while a
    # pure "create a video/audio/music/image" with no specialized match falls
    # here and stays local on minimax-design instead of the internet chain.
    # Direction-independent (verb+noun OR noun+verb); verified with
    # regex-check.py + design test.
    (r"(video|film|movie|werbefilm|werbeclip|clip|trailer).{0,20}(erstell|generier|rendern?|produzier|machen|anfertig|herstell|konzipier)|(erstell|generier|rendern?|produzier|anfertig|herstell|konzipier).{0,20}(video|film|movie|werbefilm|werbeclip|clip|trailer)|ki-?(video|film|clip)", ["minimax-design", "openchatcut"]),
    (r"(audio|ton|sound|speech|sprecher|stimme|tts|voiceover|sprache).{0,20}(erstell|generier|synth|sprech|produzier|konvertier|erzeug|lesen|vorles)|(erstell|generier|synth|konvertier|erzeug).{0,20}(audio|ton|sound|speech|sprecher|stimme|tts|voiceover|sprache)|text.{0,14}zu.{0,14}(audio|sprech|stimme|sprache|vorlesen)|text[- ]?to[- ]?(speech|audio|text)|to[- ]?speech|\btts\b|sprech.{0,12}text|text.{0,12}(vorlesen|lesen|sprech)", ["minimax-design"]),
    (r"(musik|music|song|melodie|soundtrack|beat|komposition|lied).{0,20}(erstell|generier|komponier|produzier|schreib|erzeug)|(erstell|generier|komponier|produzier|schreib|erzeug).{0,20}(musik|music|song|melodie|soundtrack|beat|komposition|lied)|ki-?(musik|song|melodie)", ["minimax-design"]),
    (r"(bild|image|foto|grafik|poster|illustration).{0,20}(erstell|generier|zeichn|malen|render|produzier|anfertig)|(erstell|generier|zeichn|malen|render|anfertig).{0,20}(bild|image|foto|grafik|poster|illustration)|ki-?(bild|poster|illustration|logo)", ["minimax-design", "retouch-images"]),
]


SERVER_NOTES = {
    # Curated capability notes for runtime-only servers that expose 0 tool
    # names in mcp-runtime-names.json (on-demand catalog: tools become
    # visible via tool_search once the server is used). Texts are derived
    # from the installed official plugin manifests (v2/plugin-cache/
    # official/<tree>/.minimax-plugin/plugin.json) and the registry skill
    # descriptions (tools/skill-catalog.json): German + English keywords
    # so token matching works for both prompt languages. Evidence:
    # source-mcp-router-followup-wp2.
    "cutline": ("Cutline Mini-App: Videoschnitt - Schnitt zusammenstellen, Titel und "
                "Untertitel platzieren, Color Grading, Uebergaenge und Motion Graphics, "
                "Dialog-Audio mischen und reparieren, exportieren; fablecut_*-Tools oder "
                "cutline_export-Runner; cut, trim, caption, subtitle, grade, re-edit, "
                "reel, lower thirds, dialogue audio, render"),
    "nowledge-mem": ("Nowledge Mem: dauerbares Gedaechnis ueber Tools und Sessions - "
                     "fruehere Entscheidungen, exakter Gespraechsverlauf, Wiedervorlage, "
                     "Merken; remember, recall, resume, conversation history, durable "
                     "knowledge, cross-tool context"),
    "powercontext": ("PowerContext: Projekt-Kontext - fruehere Projektentscheidungen "
                     "suchen, dauerhafte Memory speichern und korrigieren, Scopes "
                     "inspizieren, Arbeit uebertragen bzw. wiedervorlagen mit exakten "
                     "Belegen; project decisions, save/correct memory, transfer and "
                     "resume work, exact evidence"),
    "retouch-images": ("MiniMax Photo (MCP-Server retouch-images): Bild- und Foto-"
                       "Retusche - Ebenen, Auswahl, Farbbehandlung, Lichthuebung; "
                       "KI-Bildgenerierung und -bearbeitung, Fotos retuschieren, "
                       "sichtbare Striche zeichnen; image layers, selections, color "
                       "tools, generate images, photo edit, visible strokes"),
    "openchatcut": ("MiniMax Video (MCP-Server openchatcut): lokales Video-Editing - "
                    "Multitrack-Timeline, Untertitel, Remotion-Rendering, "
                    "KI-Bearbeitungs-Assistent, MP4/MP3-Export; video project, "
                    "multitrack timeline, captions, Remotion, AI editing assistant, "
                    "MP4/MP3 export"),
}


def log(msg):
    try:
        if os.path.exists(DEBUG_LOG) and os.path.getsize(DEBUG_LOG) > 65536:
            try:
                os.replace(DEBUG_LOG, DEBUG_LOG + ".1")
            except Exception:
                pass
        with open(DEBUG_LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def read_payload():
    """Reads the hook payload with a size cap, never blocking a terminal."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            # Interactive invocation without a pipe: never wait on stdin.
            return {}
    except Exception:
        pass
    raw = b""
    try:
        limit = 4 * 1024 * 1024
        reader = getattr(sys.stdin.buffer, "read1", None) or sys.stdin.buffer.read
        while len(raw) < limit:
            chunk = reader(65536)
            if not chunk:
                break
            raw += chunk
    except Exception:
        return {}
    if not raw:
        return {}
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        return {}
    text = text.strip().lstrip("\ufeff")
    i = text.find("{")
    if i < 0:
        return {}
    try:
        obj = json.loads(text[i:])
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


# ---------------------------------------------------------------------------
# Catalog (profile + runtime-only servers), TTL cache like agent-catalog.json
# ---------------------------------------------------------------------------

def read_mcp_state():
    """Profile servers from ~/.minimax/mcp.json (fail-safe, read-only)."""
    out = {}
    try:
        with io.open(MCP_JSON, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception:
        return out
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return out
    for name, cfg in servers.items():
        if not isinstance(cfg, dict):
            continue
        out[str(name)] = {
            "enabled": bool(cfg.get("enabled", True)),
            "type": str(cfg.get("type") or ("http" if cfg.get("url") else "stdio")),
            "description": str(cfg.get("description") or ""),
        }
    return out


def read_runtime_tools():
    """Server -> tool names from mcp-runtime-names.json (runtime-managed)."""
    out = {}
    try:
        with io.open(RUNTIME_NAMES, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception:
        return out
    for entry in data.get("servers") or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("raw") or entry.get("segment")
        if not name:
            continue
        tools = [str(t.get("raw")) for t in (entry.get("tools") or [])
                 if isinstance(t, dict) and t.get("raw")]
        out[str(name)] = tools
    return out


def build_catalog():
    """Merge profile + runtime-only servers (profile entries win on dupes)."""
    state = read_mcp_state()
    tools = read_runtime_tools()
    out = []
    seen = set()
    for name in sorted(state):
        st = state[name]
        out.append({
            "name": name,
            "enabled": st["enabled"],
            "type": st["type"],
            "source": "profile",
            "description": st["description"],
            "tools": tools.get(name, []),
            "known": True,
        })
        seen.add(name)
    for name in sorted(set(tools) - seen):
        out.append({
            "name": name,
            "enabled": True,
            "type": "stdio",
            "source": "plugin" if name in PLUGIN_NAMES else "builtin",
            "description": SERVER_NOTES.get(name, ""),
            "tools": tools.get(name, []),
            "known": False,
        })
    return out


def catalog_signature():
    """Stable signature over both source files (mtime + size + content head)
    plus the curated SERVER_NOTES (so a notes-only change invalidates the
    TTL cache, which otherwise keys only on the two source files)."""
    h = hashlib.sha1()
    for path in (MCP_JSON, RUNTIME_NAMES):
        try:
            st = os.stat(path)
            h.update(("%s|%d|%d" % (path, st.st_mtime_ns, st.st_size)).encode("utf-8"))
            with io.open(path, "rb") as fh:
                h.update(fh.read(4096))
        except Exception:
            continue
    h.update(json.dumps(SERVER_NOTES, sort_keys=True).encode("utf-8"))
    return h.hexdigest()


def load_catalog(force=False, max_age=CACHE_MAX_AGE):
    """TTL cache like the agent catalog; atomic tmp+replace."""
    sig = catalog_signature()
    if not force and os.path.exists(CACHE):
        try:
            if time.time() - os.path.getmtime(CACHE) <= max_age:
                with io.open(CACHE, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if isinstance(data, dict) and data.get("signature") == sig:
                    cat = data.get("catalog")
                    if isinstance(cat, list) and cat:
                        return cat
        except Exception:
            pass
    cat = build_catalog()
    if not cat:
        # Empty catalog must not be cached - the router would stay blind
        # for up to 6 h after the registry is repaired.
        return cat
    try:
        tmp = CACHE + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"signature": sig, "built": int(time.time()),
                       "catalog": cat}, fh, ensure_ascii=False)
        os.replace(tmp, CACHE)
    except Exception:
        pass
    return cat


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def tokens_of(text):
    out = set()
    for tok in TOKEN_RE.findall(str(text).lower()):
        tok = tok.strip("._-")
        if len(tok) < 3 or tok in STOPWORDS or tok.isdigit():
            continue
        out.add(tok)
    return out


def build_index(catalog):
    docs = {}
    df = {}
    for entry in catalog:
        text = entry["name"].replace("-", " ") + " " + entry.get("description", "") + \
            " " + " ".join(entry.get("tools") or [])
        toks = tokens_of(text)
        docs[entry["name"]] = toks
        for tok in toks:
            df[tok] = df.get(tok, 0) + 1
    n = max(1, len(catalog))
    idf = {}
    for tok, count in df.items():
        idf[tok] = 1.0 + (n / float(count)) ** 0.5
    return docs, idf


def norm_words(text):
    """Lowercase, specials to spaces, joined by spaces (agent-router style)."""
    return " " + re.sub(r"[^a-z0-9\u00e4\u00f6\u00fc\u00df]+", " ", str(text).lower()).strip() + " "


def explicit_names(prompt, catalog):
    """Naming a server (e.g. "kicad", "docker hub") wins with 0.99."""
    norm = norm_words(prompt)
    out = []
    for entry in catalog:
        words = norm_words(entry["name"])
        if words.strip() and words in norm:
            out.append(entry["name"])
    return out


def score_by_rules(prompt, catalog_names):
    out = []
    low = str(prompt).lower()
    valid = set(catalog_names)
    for rule_index, (pattern, names) in enumerate(MCP_RULES):
        if not re.search(pattern, low):
            continue
        for rank, name in enumerate(names):
            if name not in valid:
                continue
            out.append((name, 0.94 - 0.01 * rule_index - 0.05 * rank, "muster"))
    return out


def score_by_tokens(prompt, catalog, docs, idf, limit=5):
    """IDF scoring like the agent-router, calibrated for a small catalog
    (n ~ 19: single-hit IDF at most 1+sqrt(n) ~= 5.4)."""
    ptoks = tokens_of(prompt)
    if not ptoks:
        return []
    scored = []
    name_toks = {}
    for entry in catalog:
        name = entry["name"]
        name_toks[name] = tokens_of(name.replace("-", " "))
    for entry in catalog:
        name = entry["name"]
        dtoks = docs.get(name) or set()
        n_toks = name_toks.get(name) or set()
        total = 0.0
        hits = []
        name_hits = []
        for tok in ptoks:
            if tok in dtoks:
                w = idf.get(tok, 1.0)
                if tok in n_toks:
                    w *= 2.5
                    name_hits.append(tok)
                total += w
                hits.append(tok)
        if total <= 0:
            continue
        conf = total / (total + 9.0)
        top_idf = max(idf.get(t, 1.0) for t in hits)
        if not name_hits:
            # Small catalog: a single rare keyword can already be enough.
            if len(hits) < 2 and top_idf < 3.0:
                continue
        if len(hits) == 1 and (top_idf < 2.5 or conf < 0.30):
            continue
        scored.append((name, conf, "begriffe: " + ", ".join(sorted(set(hits))[:4])))
    scored.sort(key=lambda item: -item[1])
    return scored[:limit]


def local_picks(prompt, catalog, docs, idf):
    """Raw candidates without threshold (for display + mode decision)."""
    merged = {}
    for name, conf, reason in score_by_rules(prompt, [e["name"] for e in catalog]):
        if name not in merged or conf > merged[name][0]:
            merged[name] = (conf, reason)
    for name, conf, reason in score_by_tokens(prompt, catalog, docs, idf):
        cur = merged.get(name)
        if cur is None or conf > cur[0]:
            merged[name] = (conf, reason)
    ordered = sorted([(name, conf, reason) for name, (conf, reason) in merged.items()],
                     key=lambda item: -item[1])
    return ordered[:5]


def decide(prompt, catalog, docs, idf):
    """Search order: local -> internet.

    Returns (picks, mode, best_raw):
      picks    - recommended servers []-limit 3] (empty in internet mode)
      mode     - "local" | "internet"
      best_raw - best raw candidate (even below the threshold) for the
                 fallback display line
    """
    explicit = explicit_names(prompt, catalog)
    if explicit:
        return [(explicit[0], 0.99, "exakter Name")], "local", (explicit[0], 0.99, "exakter Name")
    raw = local_picks(prompt, catalog, docs, idf)
    rule_hit = any(reason == "muster" for _name, _conf, reason in raw)
    best_name, best_conf, best_reason = raw[0] if raw else (None, 0.0, "")
    if rule_hit:
        # Curated rule hits stay local (alias bypass, threshold-independent).
        picks = [item for item in raw if item[1] >= MIN_LOCAL_SCORE]
        return (picks or raw[:1]), "local", raw[0]
    if raw and raw[0][1] >= MIN_LOCAL_SCORE:
        return [item for item in raw if item[1] >= MIN_LOCAL_SCORE][:3], "local", raw[0]
    # Internet fallback (search order: local first, then internet).
    return [], "internet", (best_name, best_conf, best_reason) if raw else (None, 0.0, "")


# ---------------------------------------------------------------------------
# Lines (exactly one per hook event)
# ---------------------------------------------------------------------------

def _short(prompt, n=60):
    t = re.sub(r"\s+", " ", str(prompt)).strip()
    return t[:n] + ("..." if len(t) > n else "")


def _keyword(prompt, idf):
    """Keyword for search_plugins: top-2 IDF tokens of the task."""
    toks = [t for t in sorted(tokens_of(prompt), key=lambda t: -idf.get(t, 0.0))][:2]
    if toks:
        return " ".join(toks)
    return _short(prompt, 24)


def _describe(name, conf, reason, catalog_by_name):
    entry = catalog_by_name[name]
    status = "aktiv" if entry.get("enabled") else "DEAKTIVIERT"
    tools = entry.get("tools") or []
    sample = ", ".join(tools[:3]) if tools else "Tools ueber tool_search"
    return "%s (%d%%, %s | %s, %s, %d Tools; z. B. %s)" % (
        name, int(round(conf * 100)), reason, status, entry.get("type", "?"),
        len(tools), sample)


def fmt_local_line(event, picks, catalog):
    head = "[MCP-ROUTING " + event + "]" if event and event != "?" else "[MCP-ROUTING]"
    by_name = {e["name"]: e for e in catalog}
    top = picks[0]
    shown = " ".join(_describe(n, c, r, by_name) for n, c, r in picks[:2])
    parts = [
        head + " Beste MCP-Server: " + shown + ".",
        "Zugriff: tool_search(\"mcp__" + top[0] + "\") fuer die Schemata, dann mcp_invoke.",
        "Gilt auch fuer Sub-Agenten (On-Demand-Katalog).",
    ]
    return " ".join(parts)


def fmt_internet_line(event, best_raw, prompt, idf):
    head = "[MCP-ROUTING " + event + "]" if event and event != "?" else "[MCP-ROUTING]"
    if best_raw and best_raw[0]:
        best_txt = "beste: " + str(best_raw[0]) + " " + str(int(round(best_raw[1] * 100))) + "%"
    else:
        best_txt = "kein lokaler Treffer"
    kw = _keyword(prompt, idf)
    return (" ".join([
        head + " KEIN lokaler MCP-Server (" + best_txt + " | unter Schwelle " +
        ("%.2f" % MIN_LOCAL_SCORE) + ") | Internet: search_plugins \"" + kw +
        "\" + web_search \"" + _short(prompt) + "\"."
        " Installation neuer MCP-Server nur mit Nutzer-Zustimmung via mcp-manage "
        "(User-Level %USERPROFILE%\\.minimax\\mcp.json). Gilt fuer jede (Teil-)Aufgabe: "
        "erst lokaler MCP-Katalog, dann Internet. Format bei echter Luecke: "
        "\"## Faehigkeits-Luecke\".",
    ]))


def fmt_session_line(event, catalog):
    profile_n = sum(1 for e in catalog if e.get("source") == "profile")
    return (
        "[MCP-ROUTING " + event + "] MCP-Router aktiv: " + str(len(catalog)) +
        " MCP-Server indiziert (" + str(profile_n) + " Profil + " +
        str(len(catalog) - profile_n) + " Plugin/Built-in), pro Nachricht wird der "
        "beste MCP-Server empfohlen (Kontextzeile [MCP-ROUTING]). "
        "Manuell: python " + os.path.abspath(__file__) + " --task \"...\""
    )


def fmt_empty_catalog_line():
    return ("[MCP-ROUTING] Katalog leer - mcp.json/mcp-runtime-names.json nicht "
            "lesbar. Keine MCP-Auswahl moeglich.")


def fmt_no_prompt_line():
    return ("[MCP-ROUTING] Kein Prompt im Hook-Payload lesbar - keine "
            "MCP-Auswahl moeglich.")


def route_line(event, prompt):
    """The complete [MCP-ROUTING] line for the event (one line)."""
    cat = load_catalog()
    if event == "SessionStart":
        return fmt_session_line(event, cat)
    if not prompt:
        return fmt_no_prompt_line()
    if not cat:
        return fmt_empty_catalog_line()
    docs, idf = build_index(cat)
    picks, mode, best_raw = decide(str(prompt), cat, docs, idf)
    prompt_s = str(prompt)[:2000]
    if mode == "local":
        return fmt_local_line(event, picks, cat)
    return fmt_internet_line(event, best_raw, prompt_s, idf)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv):
    # Never fail on a non-UTF-8 console mid-output.
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    if "--list" in argv or "--refresh" in argv:
        cat = load_catalog(force="--refresh" in argv)
        print("MCP %d (Katalog: %s)" % (len(cat), CACHE))
        for entry in cat:
            status = "aktiv" if entry.get("enabled") else "DEAKTIVIERT"
            print("%-18s %-8s %-6s %3d Tools | %s | %s" % (
                entry["name"][:18], status, entry.get("type", "?"),
                len(entry.get("tools") or []), entry.get("source", "?"),
                (entry.get("description") or "")[:80]))
        return 0

    if "--task" in argv:
        idx = argv.index("--task")
        prompt_parts = []
        for i in range(idx + 1, len(argv)):
            if argv[i].startswith("--"):
                break
            prompt_parts.append(argv[i])
        prompt = " ".join(prompt_parts)
        if not prompt:
            print("Aufruf: python " + os.path.abspath(__file__) + ' --task "<Aufgabe>" [--json]')
            return 0
        cat = load_catalog()
        if not cat:
            print(fmt_empty_catalog_line())
            return 0
        docs, idf = build_index(cat)
        picks, mode, best_raw = decide(prompt, cat, docs, idf)
        if "--json" in argv:
            print(json.dumps({
                "task": prompt,
                "catalog_count": len(cat),
                "mode": mode,
                "min_local_score": MIN_LOCAL_SCORE,
                "server": picks[0][0] if picks else None,
                "confidence": round(picks[0][1], 3) if picks else 0.0,
                "reason": picks[0][2] if picks else "",
                "best_local": {"server": best_raw[0], "confidence": round(best_raw[1], 3)}
                              if best_raw and best_raw[0] else None,
                "top3": [{"server": n, "confidence": round(c, 3), "reason": r}
                         for n, c, r in (picks or ([best_raw] if best_raw and best_raw[0] else []))[:3]],
                "keyword": _keyword(prompt, idf) if mode == "internet" else None,
            }, ensure_ascii=False, indent=1))
        else:
            print(route_line("UserPromptSubmit", prompt))
            if picks:
                for n, c, r in picks[1:3]:
                    print("%-20s %3d%%  %s" % (n, int(round(c * 100)), r))
            elif best_raw and best_raw[0]:
                print("%-20s %3d%%  %s" % (best_raw[0], int(round(best_raw[1] * 100)),
                                            "unter Schwelle -> Internet-Fallback"))
        return 0

    # ---- Hook mode ----
    payload = read_payload()
    event = str(payload.get("hook_event_name") or "?")
    sid = payload.get("session_id") or payload.get("sessionId") or "-"
    started = time.time()
    prompt = payload.get("prompt") or ""
    if not isinstance(prompt, str):
        prompt = str(prompt)
    prompt = prompt.strip()
    try:
        print(route_line(event, prompt))
        log("event=" + event + " sid=" + str(sid) + " len=" + str(len(prompt)) +
            " ms=" + str(int((time.time() - started) * 1000)))
    except Exception as exc:
        log("ERR " + repr(exc))
        print("[MCP-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ").")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        # Never block a chat through a hook failure.
        sys.exit(0)
