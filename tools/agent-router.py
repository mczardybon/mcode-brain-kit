# -*- coding: utf-8 -*-
"""agent-router.py - waehlt automatisch den besten Agenten fuer eine Aufgabe.

Analog zu skill-router.py / model-router.py (06.12.2026, Nutzer-Entscheid:
wie die anderen Router - immer der beste Agent fuer die jeweilige Aufgabe).

Suchreihfolge (Nutzer-Entscheid 06.12.2026):
  1. ZUERST lokal: der Agenten-Katalog (Custom-Agents + Built-in-Rollen).
  2. DANN im Internet (search_plugins + web_search), wenn kein lokaler
     Agent gut genug passt. Gilt fuer jede Aufgabe und Teilaufgabe,
     fuer Agenten und Subagenten gleichermassen.

Zwei Betriebsarten:
  python agent-router.py                    # Hook-Modus: liest Payload von
                                            # stdin, gibt GENAU EINE
                                            # [AGENT-ROUTING]-Kontextzeile aus
  python agent-router.py --task "..."       # manuelle Empfehlung
  python agent-router.py --task "..." --json
  python agent-router.py --list             # Katalog anzeigen
  python agent-router.py --refresh          # Katalog neu aufbauen

Datenquellen (nur lesend):
  ~/.minimax/agents/<name>/agent.md         -> Custom-Agents
  ~/.minimax/agents/.builtin/<name>/agent.md -> Built-in-Rollen
  model-router.py + model-matrix.json       -> Modell-Hinweis (eine
                                               Empfehlungsoberflaeche:
                                               Agent + Modell)

WICHTIG: Der Hook beendet sich IMMER mit Exit-Code 0. Ein Fehler hier darf
niemals einen Chat blockieren (Exit 2 waere blockierend).
"""
import hashlib
import io
import json
import os
import re
import sys
import time
from importlib.machinery import SourceFileLoader

HOME = os.path.expanduser("~")
MINIMAX = os.path.join(HOME, ".minimax")
TOOLS = os.path.join(MINIMAX, "tools")
AGENTS = os.path.join(MINIMAX, "agents")
CACHE = os.path.join(TOOLS, "agent-catalog.json")
DEBUG_LOG = os.path.join(TOOLS, "agent-router.log")
MR_PATH = os.path.join(TOOLS, "model-router.py")
CACHE_MAX_AGE = 6 * 3600

# Schwellwert der Suchreihfolge: Alias-Treffer oder ein lokaler Score
# >= MIN_LOCAL_SCORE empfehlen einen lokalen Agenten; darunter greift der
# Internet-Fallback (search_plugins + web_search).
#
# 0.85 (Nutzer-Entscheid 06.12.2026): Alias- (0.97) und exakte Name-Treffer
# (0.99) bleiben unabhaengig von der Schwelle lokal; nur reine Token-Matches
# werden ab 0.85 ins Internet geroutet. Konservativer Fallback 0.55 ist im
# Brain dokumentiert (knowledge/decision/router-schwelle-085.yaml).
MIN_LOCAL_SCORE = 0.85

# Primary-/IM-Agenten werden nie empfohlen (mavis hat keine agent.md;
# bunny liegt unter .builtin und wird hier aussortiert).
EXCLUDED_NAMES = {"mavis", "bunny"}

# Aufgabenmuster -> Agenten (hohe Prazision, deutsch + englisch).
# Frueher gelistete Regeln gewinnen Gleichstaende (0.001 pro Position).
ALIASES = [
    (r"schaltplan|schaltung|circuit|\bpcb\b|kicad|gerber|best\u00fcck|netlist|\bdrc\b",
     ["circuit-designer"]),
    (r"3d.?druck|\bfdm\b|gcode|g-?code|overhang|\bmesh\b|\bdfam\b|drucktauglich",
     ["print-checker"]),
    (r"\bbrain\b|projekt.?wissen|pr\u00e4ferenz|pr\u00e4ferenzen|ingest",
     ["brain-maintainer"]),
    (r"recherchier|recherche|research|verifizier|\bquelle|marktplatz|\bnews\b|\bpreis",
     ["research-scout"]),
    (r"abnahm|\baudit|review|\bevidenz|\bqa\b|test.?result|release.?candidate|\bacceptance\b|\bverdict\b",
     ["qa-verifier"]),
    # Worker: German implementation verbs plus English implementation
    # vocabulary. English tasks such as "Implement a user authentication
    # flow with OAuth2 and refresh tokens" carry no German verb and no
    # \bcode\b, so they previously fell through to the internet fallback
    # even though the local worker is the right producer (WP15 finding).
    # Translation/localisation is bounded production work on existing text, so
    # worker owns it. Without this vocabulary an English task such as
    # "Translate German technical specs to English for international team"
    # scored only 46% on brain-maintainer (tokens "german"/"english") and fell
    # through to the internet fallback (WP15-019).
    (r"\bcode\b|implementier|\bimplement|\brefactor|\bbug\b|\bfeature\b|"
     r"\bendpoint\b|\boauth|\bauthenticat|\blogin\b|\bmiddleware\b|\bmigrat|"
     r"\btranslat|(?:\u00fc|ue)bersetz|\bdolmetsch|\blocali[sz]|\blokalisier|"
     r"\bsprachversion|\bi18n\b|\bl10n\b",
     ["worker"]),
    # CI/CD, deployment automation and repository infrastructure are bounded
    # producer work: pipeline and infrastructure configuration is changed, not
    # reviewed. The router knew none of this vocabulary, so the English task
    # "Configure CI/CD pipeline for monorepo with multiple deploy targets"
    # scored 0% locally (worker's catalog text has none of those terms) and
    # fell through to the internet fallback (WP15-020). Deliberately limited to
    # intent-bearing terms and artifact names: bare product names such as
    # "Kubernetes" or "Terraform" also occur in research tasks ("Kubernetes
    # pricing"), which must stay with research-scout / the internet fallback.
    #
    # The bare deploy verb was removed again (WP15-049): a task such as
    # "Deploy the web application to Flapjack Cloud hosting" names an external
    # hosting provider that no local agent knows, so the target has to be
    # researched first and the task belongs to the internet fallback. Deployment
    # *configuration* stays local: ci/cd, monorepo, pipeline, devops,
    # github actions, dockerfile/compose, rollout, bereitstellen, ausliefern
    # all still match here, so "Configure CI/CD pipeline for monorepo with
    # multiple deploy targets" (WP15-020) keeps routing to worker.
    (r"\bci[/_.-]?cd\b|\bmonorepo\b|\bpipeline\w*\b|"
     r"\bdevops\b|\bgithub[ .-]?actions\b|\bdocker(?:file|compose)\b|"
     r"\bbereitstell\w*|\bausliefer\w*|\brollout\b",
     ["worker"]),
    # Contract/specification conformance is verification work on an existing
    # artifact, so the built-in verifier role owns it. Deliberately listed
    # AFTER worker: an implementation order that merely mentions contracts or
    # validation ("implement API contract validation") stays with worker.
    # English task: "Validate that all API contracts match OpenAPI
    # specification" scored 0% locally before this rule (WP15 Phase B).
    (r"\bopenapi\b|\bswagger\b|\bconformance\b|\bcontract.?tests?\b|"
     r"api.?(contr|vertr|spezifikation|spec)\w*|"
     r"(validat|validier|verif|pruef|check)\w*.{0,60}"
     r"(contract|vertrag|spezifikation|specification|\bschema\b)",
     ["verifier"]),
]

# Wie beim Skill-Router, aber "agent"/"agents" sind KEINE Stopwords:
# hier ist das Wort Agent ein bedeutsamer Token.
STOPWORDS = set("""
der die das den dem des ein eine einen einem einer und oder aber auch noch nur schon
ist sind war waren sein hat haben hatte wird werden wurde wurden kann koennen koennen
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
    """Liest den Hook-Payload begrenzt und ohne Blockade an einem Terminal."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            # Interaktiver Aufruf ohne Pipe: nie auf stdin warten.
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
# Agent-Dateien
# ---------------------------------------------------------------------------

def parse_agent_file(path):
    """Liest eine agent.md: YAML-Frontmatter (flach) + Body als System-Prompt.

    Bewusst ohne PyYAML: nur die Routernotwendigen Felder (name,
    description, x-mavis.displayName, x-mavis.dispatchable). Fehler -> None.
    """
    try:
        with io.open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except Exception:
        return None
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", text, re.S)
    if not m:
        return None
    head, body = m.group(1), m.group(2)
    fm = {}
    xmx = {}
    in_xm = False
    for line in head.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("x-mavis:"):
            in_xm = True
            continue
        indent = len(line) - len(line.lstrip())
        key, _, val = line.partition(":")
        val = val.strip()
        if len(val) >= 2 and val[0] in "\"'" and val[-1] == val[0]:
            val = val[1:-1]
        if in_xm and indent > 0:
            xmx[key.strip()] = val
        elif not in_xm and indent == 0:
            fm[key.strip()] = val
            in_xm = False
    fm["x-mavis"] = xmx
    return {"fm": fm, "body": body.strip(), "path": path}


def build_catalog():
    """Scannt Custom- + Built-in-Definitionen (nur lesend)."""
    entries = []
    roots = (
        (AGENTS, "custom"),
        (os.path.join(AGENTS, ".builtin"), "builtin"),
    )
    for root, source in roots:
        if not os.path.isdir(root):
            continue
        for d in sorted(os.listdir(root)):
            if source == "builtin" and d.startswith("."):
                continue
            if source != "builtin" and d.startswith("."):
                continue
            name = d
            if name in EXCLUDED_NAMES:
                continue
            path = os.path.join(root, d, "agent.md")
            if not os.path.isfile(path):
                continue
            parsed = parse_agent_file(path)
            if not parsed:
                continue
            fm = parsed["fm"]
            xmx = fm.get("x-mavis", {})
            entries.append({
                "name": str(fm.get("name") or name),
                "display": str(xmx.get("displayName") or name),
                "source": source,
                "description": str(fm.get("description") or ""),
                "system_prompt": parsed["body"][:4000],
                "dispatchable": str(xmx.get("dispatchable") or "true") != "false",
            })
    return entries


def catalog_signature():
    """Stable signature over all agent.md files (content + mtime + size)."""
    h = hashlib.sha1()
    for root, _source in ((AGENTS, None), (os.path.join(AGENTS, ".builtin"), None)):
        if not os.path.isdir(root):
            continue
        for d in sorted(os.listdir(root)):
            p = os.path.join(root, d, "agent.md")
            if not os.path.isfile(p):
                continue
            try:
                st = os.stat(p)
                h.update(("%s|%d|%d" % (p, st.st_mtime_ns, st.st_size)).encode("utf-8"))
                with io.open(p, "rb") as fh:
                    h.update(fh.read(4096))
            except Exception:
                continue
    return h.hexdigest()


def load_catalog(force=False, max_age=CACHE_MAX_AGE):
    """TTL-Cache wie der Skill-Katalog; atomares tmp+replace."""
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
        # Leerer Katalog nicht festschreiben - sonst bliebe der Router
        # bis zu 6 h blind.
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
        text = entry["name"].replace("-", " ") + " " + entry.get("display", "") + " " + \
            entry.get("description", "") + " " + entry.get("system_prompt", "")
        toks = tokens_of(text)
        docs[entry["name"]] = toks
        for tok in toks:
            df[tok] = df.get(tok, 0) + 1
    n = max(1, len(catalog))
    idf = {}
    for tok, count in df.items():
        idf[tok] = 1.0 + (n / float(count)) ** 0.5
    return docs, idf


def name_tokens(name, display):
    return tokens_of(name.replace("-", " ") + " " + display)


def norm_words(text):
    """Kleinschreibung, Sonderzeichen zu Leerzeichen, in Leerzeichen gefasst."""
    return " " + re.sub(r"[^a-z0-9\u00e4\u00f6\u00fc\u00df]+", " ", str(text).lower()).strip() + " "


def explicit_names(prompt, catalog):
    """Wer einen Agentennamen nennt, bekommt genau diesen Agenten."""
    norm = norm_words(prompt)
    out = []
    for entry in catalog:
        words = norm_words(entry["name"].replace("-", " "))
        if words.strip() and words in norm:
            out.append(entry["name"])
    return out


def score_by_alias(prompt):
    low = str(prompt).lower()
    out = []
    for rule_index, (pattern, names) in enumerate(ALIASES):
        if re.search(pattern, low):
            for rank, name in enumerate(names):
                out.append((name, 0.97 - 0.001 * rule_index - 0.06 * rank, "muster"))
    return out


def score_by_tokens(prompt, catalog, docs, idf, limit=5):
    """IDF-Scoring wie der Skill-Router, Schwellen fuer den kleinen Katalog
    kalibriert (n ca. 8: einziger-Treffer-IDF maximal 1+sqrt(n))."""
    ptoks = tokens_of(prompt)
    if not ptoks:
        return []
    scored = []
    for entry in catalog:
        name = entry["name"]
        dtoks = docs.get(name) or set()
        n_toks = name_tokens(name, entry.get("display", ""))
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
            # Kleinere Spezifitaets-Schwelle als beim Skill-Router (Katalog
            # n ca. 8 statt ca. 194): ein seltener Einzelbegriff reicht.
            if len(hits) < 2 and top_idf < 3.0:
                continue
        if len(hits) == 1 and (top_idf < 2.5 or conf < 0.30):
            continue
        scored.append((name, conf, "begriffe: " + ", ".join(sorted(set(hits))[:4])))
    scored.sort(key=lambda item: -item[1])
    return scored[:limit]


def local_picks(prompt, catalog, docs, idf):
    """Rawe Kandidaten ohne Schwellwert (für Anzeige + Modus-Entscheid)."""
    merged = {}
    for name, conf, reason in score_by_alias(prompt):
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
    """Suchreihfolge lokal -> Internet.

    Returns (picks, mode, best_raw):
      picks    - empfohlene Agenten []-Limit 3] (leer bei Internet-Modus)
      mode     - "local" | "internet"
      best_raw - bester roher Kandidat (auch unterhalb der Schwelle) für
                 die Anzeige im Internet-Fallback
    """
    explicit = explicit_names(prompt, catalog)
    if explicit:
        return [(explicit[0], 0.99, "exakter Name")], "local", (explicit[0], 0.99, "exakter Name")
    raw = local_picks(prompt, catalog, docs, idf)
    alias_hit = any(reason == "muster" for _name, _conf, reason in raw)
    best_name, best_conf, best_reason = raw[0] if raw else (None, 0.0, "")
    if alias_hit:
        # Alias-Treffer = lokale Empfehlung (hohe Prazision).
        picks = [item for item in raw if item[1] >= MIN_LOCAL_SCORE]
        return (picks or raw[:1]), "local", raw[0] if raw else (None, 0.0, "")
    if raw and raw[0][1] >= MIN_LOCAL_SCORE:
        return [item for item in raw if item[1] >= MIN_LOCAL_SCORE][:3], "local", raw[0]
    # Internet-Fallback (Suchreihfolge: erst lokal, dann Internet).
    return [], "internet", (best_name, best_conf, best_reason) if raw else (None, 0.0, "")


# ---------------------------------------------------------------------------
# Modell-Hinweis (eine Empfehlungsoberflaeche: Agent + Modell)
# ---------------------------------------------------------------------------

def model_hint(prompt):
    """Bestes gesundes Modell fuer dieselbe Aufgabe (model-router, Health
    gefiltert). Provider-Constraints (z. B. oneapikey: nie parallel) werden
    mitgetragen. Fehler -> None (die Zeile bleibt ohne Modell-Hinweis)."""
    try:
        mr = SourceFileLoader("model_router_agents", MR_PATH).load_module()
        models = mr.load_config()
        health = mr.load_matrix()[0]
        if not health:
            return None
        _cls, _hits, ranked = mr.route(str(prompt)[:2000], models, health)
        if not ranked:
            return None
        best = ranked[0]
        m = models[best]
        effort = m.get("effort")
        return {
            "model": best,
            "mcode_id": str(m.get("mcode_id") or best),
            "effort": effort,
            "effort_txt": ("effort: " + str(effort)) if effort else "kein effort noetig",
            "constraint": mr.CONSTRAINTS.get(m.get("provider")),
        }
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Zeilen (genau eine pro Hook-Ereignis)
# ---------------------------------------------------------------------------

def _short(prompt, n=60):
    t = re.sub(r"\s+", " ", str(prompt)).strip()
    return t[:n] + ("..." if len(t) > n else "")


def _keyword(prompt, idf):
    """Keyword fuer search_plugins: top-2-IDF-Tokens des Tasks."""
    toks = [t for t in sorted(tokens_of(prompt), key=lambda t: -idf.get(t, 0.0))][:2]
    if toks:
        return " ".join(toks)
    return _short(prompt, 24)


def fmt_local_line(event, picks, model, constraint_note):
    head = "[AGENT-ROUTING " + event + "]" if event and event != "?" else "[AGENT-ROUTING]"
    name, conf, reason = picks[0]
    model_txt = (" (MCode-ID: " + model["mcode_id"] + ", " + model["effort_txt"] + ")") \
        if model else " (siehe Zeile [MODELL-ROUTING])"
    parts = [
        head + " Beste Agent: " + name + " (" + str(int(round(conf * 100))) + "%, "
        + reason + "). Modell:" + model_txt,
        "Dispatch: task(agent_name=" + name + ", model=" + (model["mcode_id"] if model else "<ID aus [MODELL-ROUTING]") + ").",
        "Gilt fuer jede (Teil-)Aufgabe: sonst Internet (search_plugins/web_search).",
    ]
    if model and constraint_note:
        parts.append(constraint_note)
    return " ".join(parts)


def fmt_internet_line(event, best_raw, prompt, model, idf, constraint_note):
    head = "[AGENT-ROUTING " + event + "]" if event and event != "?" else "[AGENT-ROUTING]"
    if best_raw and best_raw[0]:
        best_txt = "beste: " + best_raw[0] + " " + str(int(round(best_raw[1] * 100))) + "%"
    else:
        best_txt = "kein lokaler Treffer"
    kw = _keyword(prompt, idf)
    dispatch_agent = "worker"
    model_part = (" task(agent_name=" + dispatch_agent + ", model=" + model["mcode_id"] + ")"
                  if model else " task(agent_name=" + dispatch_agent + ")")
    return (" ".join([
        head + " KEIN lokaler Agent (" + best_txt + " | unter Schwelle " +
        ("%.2f" % MIN_LOCAL_SCORE) + ") | Internet: search_plugins \"" + kw +
        "\" + web_search \"" + _short(prompt) + "\"."
            " Subagenten:" + model_part + ". Gilt fuer jede (Teil-)Aufgabe: "
            "erst lokaler Agent, dann Internet."
            " Installation gefundener Skills systemweit: python install-skill.py "
            "\"<src>\" (User-Level, %USERPROFILE%\\.minimax\\skills\\).",
    ]) + ((" Achtung: " + constraint_note + ".") if (model and constraint_note) else ""))


def fmt_session_line(event, count):
    return (
        "[AGENT-ROUTING " + event + "] Agent-Router aktiv: " + str(count) +
        " Agents indiziert (Suchreihfolge: zuerst lokaler Agenten-Katalog, dann "
        "Internet per search_plugins/web_search, falls kein lokaler Agent passt - "
        "gilt fuer jede Aufgabe und Teilaufgabe, Agenten wie Subagenten). "
        "Manuell: python " + os.path.abspath(__file__) + " --task \"...\""
    )


def route_line(event, prompt):
    """Die komplette [AGENT-ROUTING]-Zeile fuer das Ereignis (eine Zeile)."""
    cat = load_catalog()
    docs, idf = build_index(cat)
    if event == "SessionStart":
        return fmt_session_line(event, len(cat))
    if not prompt:
        return ("[AGENT-ROUTING] Kein Prompt im Hook-Payload lesbar - keine "
                "Agenten-Auswahl moeglich.")
    picks, mode, best_raw = decide(str(prompt), cat, docs, idf)
    prompt_s = str(prompt)[:2000]
    model = model_hint(prompt_s) if picks else model_hint(prompt_s)
    constraint_note = model["constraint"] if model else None
    if mode == "local":
        return fmt_local_line(event, picks, model, constraint_note)
    return fmt_internet_line(event, best_raw, prompt_s, model, idf, constraint_note)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv):
    # Nie mitten in der Ausgabe an einer Nicht-UTF-8-Konsole scheitern.
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    if "--list" in argv or "--refresh" in argv:
        cat = load_catalog(force="--refresh" in argv)
        print("AGENTS %d (Katalog: %s)" % (len(cat), CACHE))
        for entry in cat:
            print("%-20s %-10s | %s" % (entry["name"][:20], entry["source"],
                                        (entry.get("description") or "")[:90]))
        return 0

    if "--task" in argv:
        idx = argv.index("--task")
        prompt = argv[idx + 1] if len(argv) > idx + 1 and not argv[idx + 1].startswith("--") else ""
        if not prompt:
            print("Aufruf: python " + os.path.abspath(__file__) + ' --task "<Aufgabe>" [--json]')
            return 0
        cat = load_catalog()
        docs, idf = build_index(cat)
        picks, mode, best_raw = decide(prompt, cat, docs, idf)
        model = model_hint(prompt)
        if "--json" in argv:
            print(json.dumps({
                "task": prompt,
                "catalog_count": len(cat),
                "mode": mode,
                "min_local_score": MIN_LOCAL_SCORE,
                "agent": picks[0][0] if picks else None,
                "confidence": round(picks[0][1], 3) if picks else 0.0,
                "reason": picks[0][2] if picks else "",
                "best_local": {"agent": best_raw[0], "confidence": round(best_raw[1], 3)}
                              if best_raw and best_raw[0] else None,
                "top3": [{"agent": n, "confidence": round(c, 3), "reason": r}
                         for n, c, r in (picks or ([best_raw] if best_raw and best_raw[0] else []))[:3]],
                "model": model,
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

    # ---- Hook-Modus ----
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
        print("[AGENT-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ").")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        # Niemals einen Chat durch einen Hook-Fehler blockieren.
        sys.exit(0)
