# -*- coding: utf-8 -*-
"""router-hook.py - injiziert die Modellrouting-Empfehlung in JEDE Nachricht.

UserPromptSubmit: klassifiziert den Prompt (model-router.py) und nennt dem Agenten
das beste gesunde Nicht-FreeLLMAPI-Modell inkl. MCode-ID und effort.
SessionStart: meldet den Router als verfuegbar.

Zusaetzlich (06.12.2026): die [AGENT-ROUTING]-Zeile (agent-router.py) - bester
Agent fuer die Aufgabe inkl. Modell-Hinweis; Suchreihfolge erst lokaler
Agenten-Katalog, dann Internet (search_plugins/web_search), gilt fuer jede
Aufgabe und Teilaufgabe, Agenten wie Subagenten.

WICHTIG: beendet sich IMMER mit Exit-Code 0. Ein Hook-Fehler darf niemals einen
Chat blockieren (Lehre vom 01.12.: doppelt-escaped Pfad + Exit 2 = Totalausfall).
"""
import base64
import json
import os
import sys
import time
from importlib.machinery import SourceFileLoader

TOOLS = os.path.join(os.path.expanduser("~"), ".minimax", "tools")


def force_utf8():
    """Write UTF-8 regardless of the Windows pipe code page (cp1252 mangles '·')."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


force_utf8()

ROUTER = os.path.join(TOOLS, "model-router.py")
PROBE = os.path.join(TOOLS, "router-probe.py")
AGENT_ROUTER = os.path.join(TOOLS, "agent-router.py")
MCP_ROUTER = os.path.join(TOOLS, "mcp-router.py")
CAPABILITY_ROUTER = os.path.join(TOOLS, "capability-router.py")
DEBUG_LOG = os.path.join(TOOLS, "router-hook.log")
SESSIONS_ROOT = os.path.join(os.path.expanduser("~"), ".minimax", "v2", "sessions")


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
    try:
        raw = sys.stdin.buffer.read()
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


def session_model(sid):
    """Aktuelles Modell der Session aus messages.jsonl (gleiche Logik wie attribution-hook)."""
    if not sid:
        return None
    try:
        want = base64.urlsafe_b64encode(sid.encode("utf-8")).decode().rstrip("=")
    except Exception:
        return None
    target = None
    try:
        for root, dirs, _f in os.walk(SESSIONS_ROOT):
            for d in dirs:
                if d.endswith("session_" + want):
                    target = os.path.join(root, d, "messages.jsonl")
                    break
            if target:
                break
    except Exception:
        return None
    if not target or not os.path.exists(target):
        return None
    try:
        with open(target, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 262144))
            data = fh.read().decode("utf-8", "replace")
    except Exception:
        return None
    for line in reversed(data.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        msg = rec.get("message") or {}
        if msg.get("role") == "assistant" and (msg.get("model") or msg.get("responseModel")):
            return str(msg.get("model"))
    return None


def brain_recall(payload, prompt):
    """Inject the best project-brain records before any routing line.

    The engine ships with the project brain (tools/brain-recall.py); an older
    brain without it injects nothing. Budget: BRAIN_RECALL_LIMIT (default 3)
    and BRAIN_RECALL_BUDGET (default 1200 characters), BRAIN_RECALL=0 disables.
    Errors never block a chat (Exit-0 discipline).
    """
    if os.environ.get("BRAIN_RECALL", "1") == "0":
        return
    try:
        root = payload.get("cwd") or payload.get("project_root") or os.getcwd()
        engine = os.path.join(str(root), ".projekt-brain", "tools", "brain-recall.py")
        if not os.path.isfile(engine):
            return
        limit = int(os.environ.get("BRAIN_RECALL_LIMIT", "3"))
        budget = int(os.environ.get("BRAIN_RECALL_BUDGET", "1200"))
        rc = SourceFileLoader("brain_recall_hook", engine).load_module()
        hits = rc.recall(os.path.join(str(root), ".projekt-brain"), str(prompt)[:2000],
                         limit=limit)
        block = rc.render(hits, budget=budget)
        if block:
            print(block)
            log("brain-recall hits=" + str(len(hits)))
    except Exception as exc:
        log("brain-recall ERR " + repr(exc))


def agent_routing(event, prompt):
    """[AGENT-ROUTING]-Zeile per agent-router.py (Agent + Modell-Hinweis;
    Suchreihfolge erst lokal, dann Internet). Unabhaengig vom Modell-Router;
    Fehler werden nie blockierend (Exit-0-Disziplin)."""
    try:
        ar = SourceFileLoader("agent_router_hook", AGENT_ROUTER).load_module()
        print(ar.route_line(event, prompt))
    except Exception as exc:
        log("agent-router ERR " + repr(exc))
        print("[AGENT-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ").")


def mcp_routing(event, prompt):
    """[MCP-ROUTING]-Zeile per mcp-router.py (bester MCP-Server fuer die
    Aufgabe; Suchreihfolge erst lokaler MCP-Katalog, dann Internet).
    Unabhaengig vom Modell-Router; Fehler werden nie blockierend
    (Exit-0-Disziplin)."""
    try:
        mr = SourceFileLoader("mcp_router_hook", MCP_ROUTER).load_module()
        print(mr.route_line(event, prompt))
    except Exception as exc:
        log("mcp-router ERR " + repr(exc))
        print("[MCP-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ").")


def capability_primary(prompt):
    """Catalog-driven best capability (WP16 unpinning).

    Asks the capability router for the single coherent 'best capability' of
    the task across all five dimensions. A live catalog provider that beats
    the 0.85 gate always wins over the seed defaults. Returns None when the
    capability router is unavailable or finds no provider - the caller then
    falls back to the seed pointer (graceful, never blocking).
    """
    try:
        cr = SourceFileLoader("capability_router", CAPABILITY_ROUTER).load_module()
        cd = cr.decide(str(prompt)[:2000])
        p = cd.get("primary") or {}
        if p.get("provider") and not p.get("gap"):
            return {
                "provider": p["provider"],
                "dimension": p.get("dimension") or "mcp",
                "operation": p.get("operation"),
                "confidence": float(p.get("confidence") or 0.0),
                "source": p.get("source") or "catalog",
                "concept": p.get("concept"),
                "call_path": cd.get("call_path") or ('tool_search("mcp__' + p["provider"] + '")'),
            }
    except Exception as exc:
        log("capability-router ERR " + repr(exc))
    return None


def capability_routing(event, prompt):
    """[CAPABILITY-ROUTING]-Zeile (WP16: authoritative PRIMARY line, printed
    before the per-dimension detail lines). Catalog-driven across all five
    dimensions for every domain; seeds are fallback only. Errors never block
    a chat (Exit-0 discipline)."""
    if event == "SessionStart":
        print(
            "[CAPABILITY-ROUTING SessionStart] Capability-Router aktiv: waehlt vollautomatisch die "
            "beste Capability ueber alle 5 Dimensionen (Modell, MCP, Skill, Plugin, Agent) fuer "
            "JEDEN Aufgabentyp - alle Themengebiete, kataloggetrieben (Katalog uebersteuert Seeds, "
            "nichts ist festgepinnt). Details: python " + CAPABILITY_ROUTER +
            " --task \"...\" | --list-capabilities"
        )
        return
    try:
        cr = SourceFileLoader("capability_router", CAPABILITY_ROUTER).load_module()
        print(cr.capability_line(prompt))
    except Exception as exc:
        log("capability-router ERR " + repr(exc))
        print("[CAPABILITY-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ + ").")


def main():
    payload = read_payload()
    event = str(payload.get("hook_event_name") or "?")

    if event == "SessionStart":
        capability_routing("SessionStart", "")
        print(
            "[MODELL-ROUTING SessionStart] Modell-Router aktiv: Fuer jede Aufgabe wird automatisch "
            "das beste gesunde Nicht-FreeLLMAPI-Modell empfohlen (Kontextzeile [MODELL-ROUTING] pro "
            "Nachricht). Details/Alternativen: python " + ROUTER + " --task \"...\"; "
            "Matrix-Refresh: python " + PROBE
        )
        log("SessionStart ok")
        agent_routing("SessionStart", "")
        mcp_routing("SessionStart", "")
        return 0

    prompt = payload.get("prompt") or ""
    if not isinstance(prompt, str):
        prompt = str(prompt)
    prompt = prompt.strip()
    sid = payload.get("session_id") or payload.get("sessionId")

    if not prompt:
        print(
            "[MODELL-ROUTING] Kein Prompt im Hook-Payload lesbar - Empfehlung nicht moeglich. "
            "Manuell: python " + ROUTER + " --task \"<Aufgabe>\""
        )
        log("no prompt, sid=" + str(sid) + " keys=" + ",".join(sorted(payload.keys())))
        return 0

    # WP17: automatic brain recall first - the model must not decide whether to search.
    brain_recall(payload, prompt)

    # WP16: the [CAPABILITY-ROUTING] line is the authoritative PRIMARY line;
    # it is printed before the per-dimension detail lines.
    capability_routing(event, prompt)

    try:
        mr = SourceFileLoader("model_router", ROUTER).load_module()
        models = mr.load_config()
        health, age_h, warn = mr.load_matrix()
        try:
            refresh_note = mr.maybe_autorefresh(age_h)
        except Exception:
            refresh_note = None
        if health is None:
            print(
                "[MODELL-ROUTING] Gesundheitsmatrix fehlt - erst messen mit: python " + PROBE
            )
            log("matrix missing")
            agent_routing(event, prompt)
            mcp_routing(event, prompt)
            return 0
        cls, hits, ranked = mr.route(prompt[:2000], models, health)
        media = None
        if hasattr(mr, "media_pointer"):
            media = mr.media_pointer(cls)
        if media:
            analysis = ranked[0] if ranked else None
            extra = (" Analyse vorhandener Medien: " + analysis + ".") if analysis else ""
            # WP16 unpinning: the live capability router (catalog-driven,
            # catalog beats seed) decides which provider actually serves the
            # media class. The seed pointer from model-router stays the
            # graceful fallback.
            cap = capability_primary(prompt)
            if cap:
                print(
                    "[MODELL-ROUTING] Klasse=" + cls + ": generiert ueber beste Capability " +
                    cap["dimension"] + ":" + cap["provider"] + " (" +
                    str(int(round(cap["confidence"] * 100))) + "%, " + cap["source"] +
                    (", Operation=" + cap["operation"] if cap.get("operation") else "") +
                    "). Aufruf: " + cap["call_path"] +
                    ". Kein Text-Modell erforderlich - nicht an LLM delegieren." + extra
                )
                log("media_served cls=" + cls + " provider=" + cap["provider"] +
                    " dim=" + cap["dimension"] + " source=" + cap["source"] +
                    " (capability-router, catalog-driven)")
            else:
                enabled_txt = "" if media["enabled"] else " (ACHTUNG: deaktiviert - erst aktivieren)"
                print(
                    "[MODELL-ROUTING] Klasse=" + cls + ": Generierung/Media per MCP-Server " +
                    media["server"] + " (Operation: " + media["operation"] + ", Zugriff: " +
                    media["discover"] + ")" + enabled_txt +
                    ". Kein Text-Modell erforderlich - nicht an LLM delegieren." + extra
                )
                log("media_served cls=" + cls + " server=" + media["server"] +
                    " enabled=" + str(media["enabled"]) + " (seed-fallback)")
            agent_routing(event, prompt)
            mcp_routing(event, prompt)
            return 0
        if not ranked:
            print(
                "[MODELL-ROUTING] Kein gesundes Modell fuer Klasse '" + cls + "' - "
                "Session-Standardmodell verwenden."
            )
            log("no ranked for " + cls)
            agent_routing(event, prompt)
            mcp_routing(event, prompt)
            return 0
        best = ranked[0]
        m = models[best]
        effort = m.get("effort")
        effort_txt = ("effort: " + str(effort)) if effort else "kein effort noetig"
        cur = session_model(sid)
        parts = [
            "[MODELL-ROUTING] Klasse=" + cls + ". Bestes Modell: " + best +
            " (MCode-ID: " + m["mcode_id"] + ", " + effort_txt + ")."
        ]
        if cur and cur == best:
            parts.append(
                "Die Session laeuft bereits auf dem empfohlenen Modell - Aufgabe direkt "
                "hier bearbeiten, kein Modell-Override noetig."
            )
        elif cur:
            eff_part = (" und effort=\"" + str(effort) + "\"") if effort else " (kein effort-Parameter)"
            parts.append(
                "Session-Modell: " + cur + ". Beim Delegieren per task immer model=\"" +
                m["mcode_id"] + "\"" + eff_part + " verwenden. "
                "Einen Wechsel der Root-Session dem Nutzer nur vorschlagen, wenn das "
                "Session-Modell fuer die Aufgabe ungeeignet ist (z.B. Attachment fehlt)."
            )
        else:
            eff_part = (" effort=\"" + str(effort) + "\"") if effort else " (kein effort-Parameter)"
            parts.append(
                "Beim Delegieren per task model=\"" + m["mcode_id"] + "\"" + eff_part + " verwenden."
            )
        if m["provider"] in mr.CONSTRAINTS:
            parts.append("Achtung: " + mr.CONSTRAINTS[m["provider"]] + ".")
        if warn:
            parts.append(warn + ".")
        if refresh_note:
            parts.append(refresh_note + ".")
        print(" ".join(parts))
        log("event=" + event + " sid=" + str(sid) + " cls=" + cls + " best=" + best + " cur=" + str(cur))
        agent_routing(event, prompt)
        mcp_routing(event, prompt)
    except Exception as exc:
        log("ERR " + repr(exc))
        print(
            "[MODELL-ROUTING] Auswertung fehlgeschlagen (" + type(exc).__name__ +
            "). Manuell: python " + ROUTER + " --task \"<Aufgabe>\""
        )
        agent_routing(event, prompt)
        mcp_routing(event, prompt)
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
