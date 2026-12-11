# -*- coding: utf-8 -*-
"""attribution-hook.py - nennt das Modell, das diese Session wirklich beantwortet.

Wird von MiniMax Code als Hook (SessionStart / UserPromptSubmit) aufgerufen,
liest den Hook-Payload als JSON von stdin und gibt genau EINE Kontextzeile aus.

Wichtig: Das Skript endet IMMER mit Exit-Code 0. Exit-Code 2 würde bei
UserPromptSubmit die Nutzernachricht blockieren und den Turn scheitern lassen -
genau das ist passiert, als der Pfad doppelt escaped war.

Quelle der Wahrheit: messages.jsonl der Session (Felder model / provider /
responseModel). Der FreeLLMAPI-Router wird NICHT mehr befragt, weil seine alten
Eintraege ein falsches Modell (z. B. agnes-2.5-flash) gemeldet haben.
"""
import base64
import json
import os
import sys
import time

# --- Ausgabe immer UTF-8 (05.12.2026): Windows-Pipes nutzen sonst cp1252,
# die App liest UTF-8 und zeigt sonst Ersatzzeichen statt Strich und Punkt.
def _force_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
            continue
        except Exception:
            pass
        try:
            buffer = getattr(stream, "buffer", None)
            if buffer is not None:
                import io as _io
                wrapped = _io.TextIOWrapper(buffer, encoding="utf-8", errors="replace",
                                            line_buffering=True)
                if stream is sys.stdout:
                    sys.stdout = wrapped
                else:
                    sys.stderr = wrapped
        except Exception:
            pass


_force_utf8()


SESSIONS_ROOT = os.path.join(os.path.expanduser("~"), ".minimax", "v2", "sessions")
DEBUG_LOG = os.path.join(os.path.expanduser("~"), ".minimax", "tools", "attribution-hook.log")
MAX_LOG_BYTES = 64 * 1024


def log(message):
    try:
        if os.path.exists(DEBUG_LOG) and os.path.getsize(DEBUG_LOG) > MAX_LOG_BYTES:
            try:
                os.replace(DEBUG_LOG, DEBUG_LOG + ".1")
            except Exception:
                pass
        with open(DEBUG_LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + message + "\n")
    except Exception:
        pass


def read_payload():
    try:
        raw = sys.stdin.buffer.read()
    except Exception:
        return {}
    if not raw:
        return {}
    text = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(encoding)
            break
        except Exception:
            continue
    if text is None:
        return {}
    text = text.strip().lstrip("\ufeff")
    if not text.startswith("{"):
        index = text.find("{")
        if index < 0:
            return {}
        text = text[index:]
    try:
        payload = json.loads(text)
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def session_id(payload):
    for key in ("session_id", "sessionId", "sessionID", "conversation_id"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    session = payload.get("session")
    if isinstance(session, dict):
        for key in ("id", "session_id", "sessionId"):
            value = session.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def session_dirs():
    found = []
    try:
        for root, dirnames, _files in os.walk(SESSIONS_ROOT):
            for name in dirnames:
                if "-session_" not in name:
                    continue
                path = os.path.join(root, name)
                messages = os.path.join(path, "messages.jsonl")
                if os.path.exists(messages):
                    try:
                        found.append((path, os.path.getmtime(messages)))
                    except Exception:
                        continue
    except Exception:
        pass
    return found


def find_dir(sid, dirs):
    try:
        want = base64.urlsafe_b64encode(sid.encode("utf-8")).decode().rstrip("=")
    except Exception:
        want = None
    if want:
        for path, _mtime in dirs:
            if os.path.basename(path).endswith("session_" + want):
                return path
    for path, _mtime in dirs:
        if sid in os.path.basename(path):
            return path
    return None


def read_tail(path, limit=400000):
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - limit))
        return fh.read().decode("utf-8", "replace")


def last_assistant(path):
    try:
        data = read_tail(path)
    except Exception:
        return None
    for line in reversed(data.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            record = json.loads(line)
        except Exception:
            continue
        message = record.get("message") or {}
        if message.get("role") != "assistant":
            continue
        model = message.get("model")
        if not model:
            # Nie den Upstream-/Autorouter-Namen als Modell ausgeben: eine Zeile
            # ohne konfigurierte Modell-ID ist fuer die Attribution unbrauchbar
            # (04.12.2026: responseModel liefert vmc/cw-*, gemini-3.1-flash-lite).
            continue
        return {
            "model": str(model),
            "provider": message.get("provider"),
            "response": message.get("responseModel"),
        }
    return None


def iter_calls(message):
    """Alle Tool-Aufrufe einer Assistant-Zeile: (name, arguments)."""
    calls = []
    for tc in (message.get("tool_calls") or []):
        if isinstance(tc, dict):
            calls.append((tc.get("name") or tc.get("tool_name"),
                          tc.get("arguments") or tc.get("args")))
    content = message.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "toolCall":
                calls.append((part.get("name"), part.get("arguments") or part.get("args")))
    return [(str(n), a) for n, a in calls if n]


def as_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def usage_tail(path):
    """Nutzung der LETZTEN Antwort: Skills, MCP-Server/-Tools, Plugins,
    und Agenten-Router-Entscheidungen.

    MCP-Aufrufe laufen ueber mcp_invoke mit tool_name="mcp__server__tool";
    direkte mcp__-Aufrufe werden ebenfalls erkannt.
    """
    try:
        data = read_tail(path, 1500000)
    except Exception:
        return None
    rows = []
    for line in data.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        rows.append(rec)
    if not rows:
        return None
    last_turn = None
    for rec in reversed(rows):
        msg = rec.get("message") or {}
        if msg.get("role") == "assistant":
            last_turn = rec.get("turn_id") or "__no_turn__"
            break
    if last_turn is None:
        return None
    skills, mcps, plugins, agents = [], {}, [], []
    for rec in rows:
        if (rec.get("turn_id") or "__no_turn__") != last_turn:
            continue
        msg = rec.get("message") or {}
        if msg.get("role") != "assistant":
            continue
        for name, args in iter_calls(msg):
            if name == "skill":
                skill = str(as_dict(args).get("name") or "").strip()
                if skill:
                    skills.append(skill)
                    if ":" in skill:
                        plugins.append(skill.split(":", 1)[0])
            elif name == "mcp_invoke":
                target = str(as_dict(args).get("tool_name") or "")
                if target.startswith("mcp__"):
                    parts = target.split("__")
                    server = parts[1] if len(parts) > 1 else "?"
                    tool = "__".join(parts[2:]) if len(parts) > 2 else "?"
                    mcps[(server, tool)] = mcps.get((server, tool), 0) + 1
            elif name.startswith("mcp__"):
                parts = name.split("__")
                server = parts[1] if len(parts) > 1 else "?"
                tool = "__".join(parts[2:]) if len(parts) > 2 else "?"
                mcps[(server, tool)] = mcps.get((server, tool), 0) + 1
            elif name == "task":
                # Neue: Agenten-Router-Task-Extraktion
                task_args = as_dict(args)
                agent_name = task_args.get("agent_name")
                if agent_name:
                    agents.append(agent_name)
            elif name.startswith("mcp"):
                # Fallback for any other mcp-xxx tool names
                pass
    return {
        "skills": sorted(set(skills)),
        "plugins": sorted(set(plugins)),
        "mcps": sorted(mcps.items(), key=lambda kv: -kv[1]),
        "agents": sorted(set(agents)),
    }


def usage_note(usage):
    if not usage:
        return ""
    bits = []
    if usage["skills"]:
        bits.append("skills " + ", ".join(usage["skills"][:5]))
    if usage["plugins"]:
        bits.append("plugins " + ", ".join(usage["plugins"][:4]))
    servers = {}
    for (server, _tool), count in usage["mcps"]:
        servers[server] = servers.get(server, 0) + count
    if servers:
        bits.append("MCP " + ", ".join(s + " (" + str(c) + ")" for s, c in
                                     sorted(servers.items(), key=lambda kv: -kv[1])[:4]))
    if usage["agents"]:
        bits.append("Agenten: " + ", ".join(usage["agents"][:4]))
    if not bits:
        return "Last response used: nothing beyond the standard tools."
    return "Last response used: " + "; ".join(bits) + "."


def head_of(path, limit=65536):
    with open(path, "rb") as fh:
        return fh.read(limit).decode("utf-8", "replace")


def find_subagents(sid, dirs, self_dir):
    """Findet Task-Subagent-Sessionen, die diese Session als Eltern haben.

    Subagent-Sessions triggern keine Hooks, daher hier aktiv abfragen:
    Jede Task-Subagent-Session enthaelt in ihrer ersten User-Nachricht den
    Block 'parentSessionId: <sid>' (agent-context).

    Wichtig: NEUESTE Sessions zuerst pruefen. In der alten Reihenfolge
    (os.walk, aelteste zuerst) brach die Schleife nach 100 Checks mitten
    im 02.12.-Block ab und schnitt genau die juengsten Subagenten ab
    (bewiesen 04.12.2026: MiniMax-M3 walkpos=102, PONG walkpos~106 nie
    geprueft).

    Gemeldet wird ausschliesslich die KONFIGURIERTE Modell-ID (Feld model),
    nie der Upstream-/Autorouter-Name aus responseModel (bewiesen 04.12.2026:
    gemini-3.1-flash-lite, vmc/cw-deepseek-v4-pro-fallbacks und
    vmc/cw-glm-53-flash-fallbacks stammen aus responseModel und sind keine
    Modelle aus der Modellliste des Nutzers). Sessions ueber den
    FreeLLMAPI-Autocoder (Provider frellmapi) werden ausgeschlossen.
    """
    if not sid:
        return []
    needle = "parentSessionId: " + sid
    now = time.time()
    max_age = 14 * 86400
    recent = [
        (path, mtime)
        for path, mtime in dirs
        if path != self_dir and now - mtime <= max_age
    ]
    recent.sort(key=lambda item: item[1], reverse=True)
    found = []
    for path, _mtime in recent[:400]:
        try:
            if needle not in read_tail(os.path.join(path, "messages.jsonl")):
                continue
        except Exception:
            continue
        info = last_assistant(os.path.join(path, "messages.jsonl"))
        if not info:
            continue
        if "frellmapi" in str(info.get("provider") or "").lower():
            continue
        model = info.get("model")
        if model:
            found.append(str(model))
    return found


# --------------------------------------------------------------------------
# Anzeigenamen + lesbare Signatur (05.12.2026)
# Zielformat, kursiv, eine Zeile, max. 120 Zeichen:
#   -- Agent: DeepSeek v4.1 Flash . Sub-Agenten: MiniMax M3, GLM 5.3 Flash
# Regeln: kuratierte Map (model-display.json) vor deterministischem Fallback,
# Provider-Prefixe und ID-Suffixe nie anzeigen, leere Teile weglassen.
# --------------------------------------------------------------------------
DISPLAY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model-display.json")

BUILTIN_DISPLAY = {
    "auto": "FreeLLMAPI Auto",
    "minimax-m3": "MiniMax M3",
    "minimax-m2.5": "MiniMax M2.5",
    "cline-pass/deepseek-v4.1-flash-1017": "DeepSeek v4.1 Flash",
    "cline-pass/deepseek-v4.1-flash": "DeepSeek v4.1 Flash",
    "cline-pass/deepseek-v4-pro": "DeepSeek v4 Pro",
    "cline-pass/glm-5.3-flash": "GLM 5.3 Flash",
    "cline-pass/glm-5.3": "GLM 5.3",
    "cline-pass/qwen3.8-max": "Qwen3.8 Max",
}

BRANDS = {
    "deepseek": "DeepSeek",
    "glm": "GLM",
    "minimax": "MiniMax",
    "qwen": "Qwen",
    "gemini": "Gemini",
    "claude": "Claude",
    "gpt": "GPT",
    "kimi": "Kimi",
    "llama": "Llama",
    "mistral": "Mistral",
    "grok": "Grok",
}

DROP_TOKENS = (
    "fallbacks",
    "uncategorized",
    "uncategorized-fp8",
    "fp8",
    "free",
    "cw",
    "vmc",
    "frellmapi",
    "oneapikey",
    "cline-pass",
    "clinepass",
    "custom_provider",
)

_MAP_CACHE = {}


def display_map():
    if _MAP_CACHE:
        return _MAP_CACHE
    _MAP_CACHE.update({k.lower(): v for k, v in BUILTIN_DISPLAY.items()})
    try:
        with open(DISPLAY_FILE, "r", encoding="utf-8") as handle:
            extra = json.load(handle)
        if isinstance(extra, dict):
            for key, value in extra.items():
                if isinstance(value, str) and value.strip():
                    _MAP_CACHE[str(key).lower()] = value.strip()
    except Exception:
        pass
    return _MAP_CACHE


def display_name(raw):
    if not raw:
        return ""
    key = str(raw).strip()
    if not key:
        return ""
    table = display_map()
    if key.lower() in table:
        return table[key.lower()]

    cleaned = key
    low_key = cleaned.lower()
    if low_key.startswith("custom_provider:"):
        cleaned = cleaned.split(":", 1)[1]
    cleaned = cleaned.split(":")[0]
    segments = [seg for seg in cleaned.replace("\\", "/").split("/") if seg and seg != "custom_provider"]
    # doppelte Segmente entfernen (z.B. cline-pass/cline-pass/x)
    deduped = []
    for seg in segments:
        if not deduped or deduped[-1].lower() != seg.lower():
            deduped.append(seg)
    tail = deduped[-1] if deduped else cleaned

    tokens = [tok for tok in tail.split("-") if tok]
    lowered = [tok.lower() for tok in tokens]
    if lowered in (["auto"], ["automatic"]):
        return table.get("auto", "Auto")

    words = []
    for tok in tokens:
        low = tok.lower()
        if low in DROP_TOKENS:
            continue
        if low.isdigit() and len(low) >= 3:  # Zufalls-/Konto-Suffixe wie 1017
            continue
        if low in DROP_TOKENS:
            continue
        if low in BRANDS:
            words.append(BRANDS[low])
        elif low.startswith("v") and len(low) > 1 and low[1].isdigit():
            words.append(low)  # Versionsstufen bleiben klein: v4.1
        elif low.startswith("gpt"):
            words.append("GPT" + low[3:])
        else:
            words.append(tok[0].upper() + tok[1:])

    full = table.get("/".join(deduped).lower())
    return full or " ".join(words) or key


def signature_label(word, count):
    return word


def render_signature(model, subagents, limit=120):
    head = (display_name(model) or "<Modell>")
    parts = ["\u2014 Agent: " + head]

    seen = [head.lower()]
    names = []
    for item in subagents or []:
        name = display_name(item)
        if not name or name.lower() in seen:
            continue
        seen.append(name.lower())
        names.append(name)

    for take in range(min(3, len(names)), -1, -1):
        shown = names[:take]
        rest = len(names) - take
        pieces = list(parts)
        if shown:
            pieces.append("Sub-Agenten: " + ", ".join(shown) + ((" +%d" % rest) if rest else ""))
        line = " \u00b7 ".join(pieces)
        if len(line) <= limit or take == 0:
            return line
    return parts[0]


# --------------------------------------------------------------------------
# Anzeigenamen + lesbare Signatur (05.12.2026)
# Zielformat, kursiv, eine Zeile, max. 120 Zeichen:
#   -- Agent: DeepSeek v4.1 Flash . Sub-Agenten: MiniMax M3, GLM 5.3 Flash
# Regeln: kuratierte Map (model-display.json) vor deterministischem Fallback,
# Provider-Prefixe und ID-Suffixe nie anzeigen, leere Teile weglassen.
# --------------------------------------------------------------------------
DISPLAY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model-display.json")

BUILTIN_DISPLAY = {
    "auto": "FreeLLMAPI Auto",
    "minimax-m3": "MiniMax M3",
    "minimax-m2.5": "MiniMax M2.5",
    "cline-pass/deepseek-v4.1-flash-1017": "DeepSeek v4.1 Flash",
    "cline-pass/deepseek-v4.1-flash": "DeepSeek v4.1 Flash",
    "cline-pass/deepseek-v4-pro": "DeepSeek v4 Pro",
    "cline-pass/glm-5.3-flash": "GLM 5.3 Flash",
    "cline-pass/glm-5.3": "GLM 5.3",
    "cline-pass/qwen3.8-max": "Qwen3.8 Max",
}

BRANDS = {
    "deepseek": "DeepSeek",
    "glm": "GLM",
    "minimax": "MiniMax",
    "qwen": "Qwen",
    "gemini": "Gemini",
    "claude": "Claude",
    "gpt": "GPT",
    "kimi": "Kimi",
    "llama": "Llama",
    "mistral": "Mistral",
    "grok": "Grok",
}

DROP_TOKENS = (
    "fallbacks",
    "uncategorized",
    "uncategorized-fp8",
    "fp8",
    "free",
    "cw",
    "vmc",
    "frellmapi",
    "oneapikey",
    "cline-pass",
    "clinepass",
    "custom_provider",
)

_MAP_CACHE = {}


def display_map():
    if _MAP_CACHE:
        return _MAP_CACHE
    _MAP_CACHE.update({k.lower(): v for k, v in BUILTIN_DISPLAY.items()})
    try:
        with open(DISPLAY_FILE, "r", encoding="utf-8") as handle:
            extra = json.load(handle)
        if isinstance(extra, dict):
            for key, value in extra.items():
                if isinstance(value, str) and value.strip():
                    _MAP_CACHE[str(key).lower()] = value.strip()
    except Exception:
        pass
    return _MAP_CACHE


def display_name(raw):
    if not raw:
        return ""
    key = str(raw).strip()
    if not key:
        return ""
    table = display_map()
    if key.lower() in table:
        return table[key.lower()]

    cleaned = key
    low_key = cleaned.lower()
    if low_key.startswith("custom_provider:"):
        cleaned = cleaned.split(":", 1)[1]
    cleaned = cleaned.split(":")[0]
    segments = [seg for seg in cleaned.replace("\\", "/").split("/") if seg and seg != "custom_provider"]
    # doppelte Segmente entfernen (z.B. cline-pass/cline-pass/x)
    deduped = []
    for seg in segments:
        if not deduped or deduped[-1].lower() != seg.lower():
            deduped.append(seg)
    tail = deduped[-1] if deduped else cleaned

    tokens = [tok for tok in tail.split("-") if tok]
    lowered = [tok.lower() for tok in tokens]
    if lowered in (["auto"], ["automatic"]):
        return table.get("auto", "Auto")

    words = []
    for tok in tokens:
        low = tok.lower()
        if low in DROP_TOKENS:
            continue
        if low.isdigit() and len(low) >= 3:  # Zufalls-/Konto-Suffixe wie 1017
            continue
        if low in DROP_TOKENS:
            continue
        if low in BRANDS:
            words.append(BRANDS[low])
        elif low.startswith("v") and len(low) > 1 and low[1].isdigit():
            words.append(low)  # Versionsstufen bleiben klein: v4.1
        elif low.startswith("gpt"):
            words.append("GPT" + low[3:])
        else:
            words.append(tok[0].upper() + tok[1:])

    full = table.get("/".join(deduped).lower())
    return full or " ".join(words) or key


def signature_label(word, count):
    return word


def render_signature(model, subagents, limit=120):
    head = (display_name(model) or "<Modell>")
    parts = ["\u2014 Agent: " + head]

    seen = [head.lower()]
    names = []
    for item in subagents or []:
        name = display_name(item)
        if not name or name.lower() in seen:
            continue
        seen.append(name.lower())
        names.append(name)

    for take in range(min(3, len(names)), -1, -1):
        shown = names[:take]
        rest = len(names) - take
        pieces = list(parts)
        if shown:
            pieces.append("Sub-Agenten: " + ", ".join(shown) + ((" +%d" % rest) if rest else ""))
        line = " \u00b7 ".join(pieces)
        if len(line) <= limit or take == 0:
            return line
    return parts[0]


# --------------------------------------------------------------------------
# Modell-Attribution + Nutzung + Router-Logik (05.12.2026)
# --------------------------------------------------------------------------


def main():
    payload = read_payload()
    event = payload.get("hook_event_name") or "?"
    sid = session_id(payload)
    dirs = session_dirs()

    session_dir = find_dir(sid, dirs) if sid else None
    origin = "session protocol"
    if not session_dir and not sid and dirs:
        session_dir = max(dirs, key=lambda item: item[1])[0]
        origin = "latest session (no session_id in payload)"

    info = None
    if session_dir:
        info = last_assistant(os.path.join(session_dir, "messages.jsonl"))

    subagents = find_subagents(sid, dirs, session_dir)
    sub_note = ""
    if subagents:
        sub_note = "Subagent models used: " + ", ".join(
            sorted({display_name(item) for item in subagents if display_name(item)})
        ) + "."

    log(
        "event=" + str(event)
        + " keys=" + ",".join(sorted(payload.keys()))
        + " sid=" + str(sid)
        + " dir=" + (os.path.basename(session_dir) if session_dir else "-")
        + " model=" + (info["model"] if info else "-")
        + " source=" + origin
        + " subs=" + str(len(subagents))
    )

    if not info:
        print(
            "[MODELL-ATTRIBUTION " + str(event) + "] No model logged in this session yet "
            "(the session has not answered). End the response with the last line "
            "'" + render_signature(None, subagents) + "' anyway and do not name a guessed model."
            + ((" " + sub_note) if sub_note else "")
        )
        return 0

    provider = str(info.get("provider") or "")
    # Immer die konfigurierte Modell-ID zeigen, nie den Upstream-/Autorouter-
    # Namen aus responseModel (04.12.2026: gemini-3.1-flash-lite, vmc/cw-*-fallbacks).
    shown = info["model"]

    usage = usage_tail(os.path.join(session_dir, "messages.jsonl")) if session_dir else None
    use_note = usage_note(usage)

    # NEU: Agenten-Router-Info aus der letzten Antwort extrahieren
    agent_router_note = ""
    if usage and usage["agents"]:
        # Nur die ersten 2 Agenten nennen, Platz sparen
        agent_list = ", ".join(usage["agents"][:2])
        agent_router_note = " (Agenten: " + agent_list + ")"

    signature = render_signature(shown, subagents)
    parts = [
        "[MODELL-ATTRIBUTION " + str(event) + "]",
        "Responding model of this session:",
        display_name(shown) or shown,
        "(internal id: " + str(shown) + ")",
        ("(Provider: " + provider + ")") if provider else "",
        "- Source: " + origin + ".",
        use_note,
        agent_router_note,  # NEU: vor der Signatur einfügen
        "End EVERY response with this exact last line, italic, one single line, no code block:",
        signature + ".",
        "Rules: use these display names verbatim; omit any part that is empty; keep the German labels"
        " 'Agent' and 'Sub-Agenten'; never print provider ids, model ids, or the words 'Processed with'.",
        "Never guess the model from your own identity.",
    ]
    print(" ".join(part for part in parts if part))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # niemals Exit 2 produzieren
        try:
            log("FATAL " + repr(exc))
        except Exception:
            pass
        sys.exit(0)
