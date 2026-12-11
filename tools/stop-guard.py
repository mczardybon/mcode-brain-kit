# -*- coding: utf-8 -*-
"""stop-guard.py - erzwingt die Lueckenmeldung (Hook-Event Stop / SubagentStop).

Regeln:
  1. stop_hook_active == true  -> Exit 0 (Pflicht: sonst bis zu 8 Fortsetzungen).
  2. Offene Luecke fuer diese Session und die Antwort nennt weder Block noch
     Vorschlag -> Exit 2 mit knapper Anweisung (genau einmal je Luecke).
  3. Projekt-Brain vorhanden, aber kein frisches Preflight -> einmal Exit 2.
  4. Optional (STOP_GUARD_SIGNATURE=1): Signatur "— Agent: ... · Sub-Agenten: ..."
     fehlt -> einmal Exit 2.
  5. Harte Grenze in einer Faehigkeits-Domain (MCP, Modell, Skill) wird
     erklaert, ohne den zugaerigen eingebauten Router geprueft oder erwahnt
     zu haben -> Exit 2 mit knapper Anweisung (genau einmal je Antwort,
     stop_hook_active sichert die Schleife).
  6. Brain-Auffuellung: Projekt mit Brain, aber die Session hat das Brain
     nicht beruehrt (Fingerprint unveraendert, kein Marker) -> einmal Exit 2.
     Der Marker "[brain-aeuffellung] keine neuen Entscheidungen" in der
     letzten Antwort oder ein Brain-Write (Fingerprint-Wechsel) loest die
     Blockade. BRAIN_SUPPLEMENT=0 schaltet die Pruefung ab.

Immer Exit 0, ausser der bewussten Blockade. Niemals Ausgabe auf stdout:
Stop-Kontext kommt ausschliesslich ueber stderr + Exit 2.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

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


TOOLS = os.path.join(os.path.expanduser("~"), ".minimax", "tools")
ROUTER = os.path.join(TOOLS, "skill-router.py")

GAP_MARKERS = (
    "## faehigkeits-luecke",
    "## fähigkeits-lücke",
    "faehigkeits-luecke",
    "fähigkeits-lücke",
    "search_plugins",
    "request_plugin",
    "install-skill",
    "keine passende faehigkeit",
    "keine passende fähigkeit",
    "kein installiertes skill",
)

GAP_REASON = (
    "Die Aufgabe hat keine passende installierte Faehigkeit und die Antwort nennt keine Luecke. "
    "Nenne die Luecke in einem Satz, frage search_plugins ab, und schlage 1-3 Kandidaten im Format "
    "\"## Faehigkeits-Luecke\" vor - offizielle Plugins per request_plugin-Karte, MCP-Server nur "
    "nach Zustimmung."
)

SIGNATURE_REASON = (
    "Die Antwort endet nicht mit der vorgeschriebenen Signatur. Ergaenze als letzte Zeile, "
    "kursiv und in einer Zeile: \"— Agent: <Anzeigename> · Sub-Agenten: <bis zu drei Namen>\". "
    "Anzeigenamen aus model-display.json, keine Provider- oder Modell-IDs in der Zeile."
)

SIGNATURE_PREFIXES = ("— agent:", "– agent:", "- agent:")
EMPHASIS = " \t*_`>\u2022"

# Rule 5 (05.12.2026, generalized 06.12.2026): a hard boundary must not be
# declared in a capability domain without consulting the matching built-in
# router. A domain blocks when its claim AND context markers both match while
# no router/evidence marker ("ok") is present. Domains:
#   mcp    -> deferred MCP catalog (tool_search 'mcp__...', fc_safe_delete)
#   model  -> model router / decision matrix (model-router.py, model-matrix.json,
#             router-probe.py)
#   skill  -> skill router / catalog (skill-router.py, skill-catalog.json,
#             search_plugins)
#   agent  -> agent router / catalog (agent-router.py, agent-catalog.json);
#             Suchreihfolge: erst lokaler Agenten-Katalog, dann Internet
#             (search_plugins + web_search)
BOUNDARY_DOMAINS = (
    {
        "name": "MCP",
        "claims": (
            "lässt sich nicht", "lasst sich nicht", "laesst sich nicht",
            "nicht entfernen", "nicht gelöscht", "nicht loescht", "nicht löschen",
            "nicht loeschen", "nicht geloescht", "kann nicht geloescht",
            "kann nicht gelöscht", "kann nicht loesch", "kann nicht entfernt",
            "im explorer", "explorer-dateileiste", "explorer-datei",
            "manuell entfernen", "manuell löschen", "manuell loeschen",
            "bleibt liegen", "harte grenze", "nicht umsetzbar", "nicht machbar",
            "nicht erreichbar", "nicht verfügbar", "nicht auflösbar",
        ),
        "context": (
            "ordner", "datei", "verzeichnis", "staging", "aufräumen",
            "löschen", "loeschen", "entfernen", "dateisystem", "workspace",
            "papierkorb", "recycler", "trash", "delete", "git", "mcp", "tool",
        ),
        "ok": (
            "fc_safe_delete", "tool_search", "tool-search", "deferred", "mcp_",
            "recycler", "papierkorb", "mcp-router", "mcp_router", "mcp-routing",
        ),
    },
    {
        "name": "Modell",
        "claims": (
            "nicht erreichbar", "nicht verfügbar", "nicht nutzbar", "unbrauchbar",
            "nicht funktioniert", "nicht funktioniert",
            "schlaegt fehl", "schlägt fehl", "fehlschlag", "scheitert", "scheiterte",
            "blockiert", "limit erreicht", "wochenlimit",
            "kein gesunde", "keine gesunde", "keinen gesunde", "nicht routet",
        ),
        "context": (
            "modell", "modelle", "provider", "anbieter", "dispatch", "routing",
            "dispatches", "modell-override", "byok",
        ),
        "ok": (
            "model-router", "modell-router", "model-matrix", "modell-matrix",
            "router-probe", "probe", "matrix", "429", "reset", "limit", "quota",
        ),
    },
    {
        "name": "Skill",
        "claims": (
            "kein passender skill", "keinen passenden", "passenden skill",
            "keine passenden skills", "keine passenden faehigkeit",
            "gibt es keinen skill", "gibt es keine skills", "gibt es keine faehigkeit",
            "keine faehigkeit", "keine faehigkeiten", "keine fähigkeit",
            "keine fähigkeiten", "kein skill", "keine skill", "skills fehlen",
            "skill fehlt",
        ),
        "context": (
            "skill", "skills", "faehigkeit", "fähigkeiten", "fähigkeit",
        ),
        "ok": (
            "skill-router", "skill-catalog", "skill-katalog", "search_plugins",
            "search-plugins", "plugin", "install-skill", "install-skill.py",
            "web_search", "internetsuche", "internet",
        ),
    },
    {
        "name": "Agent",
        "claims": (
            "kein passender agent", "keinen passenden agent", "keine passenden agenten",
            "gibt es keinen agent", "gibt es keine agent",
            "keine agenten", "keine agent", "keinen agenten", "keinen agent",
            "kein agent",
            "agent fehlt", "agents fehlen", "agenten fehlen",
            "agenten-entwurf", "agent-entwurf",
        ),
        "context": (
            "agent", "rollen", "dispatch",
        ),
        "ok": (
            "agent-router", "agent_router", "agent-catalog", "agent-catalog.json",
            "agent-manage", "agent_list", "agent-list", "dispatch",
            "search_plugins", "web_search", "internet", "install-skill",
        ),
    },
)


def boundary_domain_violations(low):
    """Return the names of router domains where a boundary is claimed unchecked.

    Per domain: block only when a claim AND a context marker match while no
    router/evidence marker is present. Any match of an ok-marker exempts the
    domain (naming the checked route or a concrete probe result suffices).
    """
    hits = []
    for domain in BOUNDARY_DOMAINS:
        if any(marker in low for marker in domain["ok"]):
            continue
        if not any(marker in low for marker in domain["context"]):
            continue
        if any(marker in low for marker in domain["claims"]):
            hits.append(domain["name"])
    return hits


def boundary_reason(names):
    hints = {
        "MCP": "tool_search('mcp__filecommander') -> fc_safe_delete (Recycler-Bin, "
                "wiederherstellbar)",
        "Modell": "python model-router.py --task '<...>' bzw. model-matrix.json / "
                  "router-probe.py unter %USERPROFILE%\\.minimax\\tools\\",
        "Skill": "python skill-router.py --task '<...>' bzw. skill-catalog.json / "
                 "search_plugins",
        "Agent": "python agent-router.py --task '<...>' bzw. agent-catalog.json; "
                 "Suchreihfolge: erst lokaler Agent, dann Internet "
                 "(search_plugins + web_search)",
    }
    parts = " | ".join(hints.get(name, name) for name in names)
    return (
        "Harte Grenze erklaert, ohne den zugaerigen eingebauten Router zu pruefen ("
        + ", ".join(names) + "). Pruefe zuerst: " + parts + ". Melde eine Grenze erst, "
        "nachdem der Router/Matrix/Pruefweg abgefragt und ausgeschlossen wurde - und "
        "nenne den geprueften Weg in der Antwort."
    )



BRAIN_GATE = os.path.join(TOOLS, "brain-gate.py")
BRAIN_SKIP_DIRS = {"tools", "projections", ".write-lock", "__pycache__"}


def brain_fingerprint(brain):
    """Cheap content fingerprint of the records (no tools, no backups)."""
    items = []
    for base, dirs, files in os.walk(brain):
        dirs[:] = [d for d in dirs if d not in BRAIN_SKIP_DIRS and not d.startswith(".bak")]
        for name in files:
            if name.startswith(".") or ".bak-" in name or ".backup-" in name or name.endswith(".pyc"):
                continue
            path = os.path.join(base, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            items.append((os.path.relpath(path, brain).replace("\\", "/"), stat.st_mtime_ns, stat.st_size))
    items.sort()
    return hashlib.sha1(json.dumps(items).encode("utf-8")).hexdigest()[:16]


def validator_supports(script: Path, flag: str) -> bool:
    """True when the (possibly older) validator knows this flag.

    Older project brains ship an older brain-validate.py; an unknown flag makes
    argparse exit with status 2 and a usage message, which must never be
    mistaken for a brain problem.
    """
    try:
        return flag in script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def brain_validate_once(gate, root, brain, payload):
    """Run the validator when records changed; block at most once per content.

    This replaces the optional PostToolUse handler: external hooks stay the same,
    and a broken brain still stops the turn before it is reported as done.
    """
    validator = brain / "tools" / "brain-validate.py"
    if not validator.is_file():
        return True
    path = gate.state_path(root, payload)
    state = gate.read_state(path)
    fingerprint = brain_fingerprint(brain)
    if state.get("validated_fp") == fingerprint:
        return True
    if state.get("validation_blocked_fp") == fingerprint:
        return True
    try:
        command = [sys.executable, str(validator), "--brain-root", str(brain)]
        session = str(payload.get("session_id") or payload.get("sessionId") or "")
        if session and validator_supports(validator, "--lock-session"):
            command += ["--lock-session", session]
        done = subprocess.run(command, capture_output=True, text=True, timeout=8)
    except Exception:
        return True
    if done.returncode == 0:
        state["validated_fp"] = fingerprint
        state["validated_at"] = int(time.time())
        state.pop("validation_blocked_fp", None)
        gate.write_state(path, state)
        return True
    state["validation_blocked_fp"] = fingerprint
    gate.write_state(path, state)
    output = ((done.stdout or "") + (done.stderr or "")).strip()
    sys.stderr.write("Brain-Validator meldet Fehler:\n" + output[-600:] + "\n")
    return False


def brain_stop_allowed(payload):
    """Freshness first, then record validation. Any error keeps the stop alive."""
    try:
        if not os.path.isfile(BRAIN_GATE):
            return True
        gate = SourceFileLoader("brain_gate_stop", BRAIN_GATE).load_module()
        root = gate.project_root(payload)
        brain = root / ".projekt-brain"
        if not brain.is_dir():
            return True
        if gate.mode_stop_check(root, payload) != 0:
            return False
        return brain_validate_once(gate, root, brain, payload)
    except Exception:
        return True


SUPPLEMENT_MARKER = "brain-aeuffellung"
SUPPLEMENT_REASON = (
    "[BRAIN-AEFFUELLUNG] Diese Session hat das Projekt-Brain nicht beruehrt. Tue GENAU EINES: "
    "(1) halte neue Entscheidungen/Erkenntnisse via Lock-Protokoll in .projekt-brain/log.yaml "
    "(plus knowledge/, index.yaml) fest, oder (2) schliesse die Antwort mit dem Marker: "
    "[brain-aeuffellung] keine neuen Entscheidungen"
)

# Rule 6 sharpened (WP17-2): an answer that states a new insight without a record
# must be captured. Markers are deliberately short and stable; the escape marker
# and one block per fingerprint keep the guard from nagging.
INSIGHT_MARKERS = (
    "entschieden", "entscheidung:", "ursache", "behoben", "kuenftig", "künftig",
    "regel:", "ab jetzt", "gelernt", "wurzel",
)
CAPTURE_REASON = (
    "[BRAIN-ERFASSUNG] Diese Antwort enthaelt eine neue Erkenntnis, aber es wurde kein Record "
    "geschrieben. Tue GENAU EINES: (1) Record anlegen: .projekt-brain/knowledge/<kind>/<slug>.yaml "
    "mit id, type, title, summary, status, updated_at, sources, related, tags, claims "
    "(text/confidence/evidence + locators), privacy; dazu index.yaml-Eintrag und log.yaml-Event, "
    "danach brain-validate.py bis FULL PASS. Oder (2) die Antwort schliessen mit: "
    "[brain-aeuffellung] keine neuen Entscheidungen"
)


def is_project_relevant(payload, low):
    """Heuristic: is this turn project-relevant (has .projekt-brain context)?"""
    try:
        cwd = payload.get("cwd") or ""
        if not cwd:
            return False
        root = Path(cwd)
        # Check if brain exists in cwd or parent dirs
        for parent in [root] + list(root.parents):
            if (parent / ".projekt-brain").is_dir():
                return True
        return False
    except Exception:
        return False


def check_answer_gate(payload, low):
    """Rule 7: Every project-relevant turn must have run preflight.
    
    Blocks at most once per (session, turn) via stop_hook_active guard.
    """
    try:
        if not is_project_relevant(payload, low):
            return True
        
        if not os.path.isfile(BRAIN_GATE):
            return True
        gate = SourceFileLoader("brain_gate_stop", BRAIN_GATE).load_module()
        root = gate.project_root(payload)
        brain = root / ".projekt-brain"
        if not brain.is_dir():
            return True
        
        state = gate.read_state(gate.state_path(root, payload))
        
        # Allow if PREFLIGHT_DONE was set this turn (TTL check)
        if state.get("preflight_done"):
            checked_at = state.get("checked_at", 0)
            if time.time() - checked_at <= 300:  # TTL_SECONDS
                return True
        
        # Check for brain keywords in the answer (project-relevant content)
        brain_keywords = ("brain", "preflight", "knowledge", "source", "log.yaml", 
                          "index.yaml", "brain.yaml", "schema.yaml", "protocol.yaml",
                          "knowledge-id", "source-id", "locator", "evidence")
        has_brain_content = any(kw in low for kw in brain_keywords)
        
        # If no brain content mentioned and no preflight, we might still be in a project
        # but answering something unrelated. Be conservative: only block if brain keywords present.
        if not has_brain_content:
            return True
        
        # BLOCK: no preflight evidence
        sys.stderr.write(
            "[ANSWER-GATE] Projektrelevante Antwort ohne Preflight. "
            "Fuehre brain_preflight_bundle.py aus oder nutze ein Brain-Tool, bevor du antwortest.\n"
        )
        return False
    except Exception:
        # Never block on errors
        return True


def insight_hits(low):
    """Return the insight markers present in the answer (rule 6 gating)."""
    return [marker for marker in INSIGHT_MARKERS if marker in low]


def brain_supplement_allowed(payload, low):
    """Rule 6: a new insight without a record must be captured.

    Blocks at most once per (session, brain-fingerprint). The block fires when the
    brain fingerprint did not change during the turn *and* the answer states an
    insight; the escape marker or a written record releases it. BRAIN_SUPPLEMENT=0
    disables the check. Any error keeps the stop alive (hook problems never block).
    """
    try:
        if os.environ.get("BRAIN_SUPPLEMENT", "1") == "0":
            return True
        sid = str(payload.get("session_id") or payload.get("sessionId") or "")
        if not sid:
            return True
        if not os.path.isfile(BRAIN_GATE):
            return True
        gate = SourceFileLoader("brain_gate_supp", BRAIN_GATE).load_module()
        root = gate.project_root(payload)
        brain = root / ".projekt-brain"
        if not brain.is_dir():
            return True
        state_path = gate.supplement_state_path()
        if not state_path.is_file():
            return True
        state = json.loads(state_path.read_text(encoding="utf-8"))
        entry = (state.get("sessions") or {}).get(sid) or {}
        stored = entry.get("fingerprint")
        if not stored:
            return True
        current = gate.supplement_fingerprint(brain)
        if current != stored:
            # Brain changed since the recording: release a pending block.
            if entry.get("blocked"):
                entry["blocked"] = False
                entry["ts"] = int(time.time())
                gate.supplement_write_state(state)
            return True
        if SUPPLEMENT_MARKER in low:
            return True
        if entry.get("blocked"):
            return True
        hits = insight_hits(low)
        if not hits:
            # Nothing recorded, but nothing claimed either: not a capture case.
            return True
        entry["blocked"] = True
        entry["ts"] = int(time.time())
        gate.supplement_write_state(state)
        sys.stderr.write(CAPTURE_REASON + " (Marker: " + ", ".join(hits) + ")\n")
        return False
    except Exception:
        return True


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
    text = text.strip()
    i = text.find("{")
    if i < 0:
        return {}
    try:
        obj = json.loads(text[i:])
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


def main():
    payload = read_payload()
    if payload.get("stop_hook_active"):
        return 0

    sid = payload.get("session_id") or payload.get("sessionId") or "-"
    message = payload.get("last_assistant_message") or ""
    if not isinstance(message, str):
        message = str(message)
    low = message.lower()

    # Rule 7: Answer Gate - every project-relevant turn must have run preflight
    if not check_answer_gate(payload, low):
        return 2

    # Router-Load-Fehler duerfen die Grenzen-Pruefung nicht aushebeln:
    # die Boundary-Checks brauchen den Router nicht, also weiter damit.
    router = None
    try:
        router = SourceFileLoader("skill_router_stop", ROUTER).load_module()
    except Exception:
        router = None

    gap = None
    if router is not None:
        try:
            gap = router.open_gap(sid)
        except Exception:
            gap = None

    if gap and not gap.get("blocked") and not any(m in low for m in GAP_MARKERS):
        try:
            router.mark_gap_blocked(sid)
        except Exception:
            pass
        sys.stderr.write(GAP_REASON + "\n")
        return 2

    # Regel 5: Router-Grenzen ohne zugaerige Router-Pruefung werden genau
    # einmal blockiert (stop_hook_active verhindert die Endlosschleife im
    # folgenden Stop-Event).
    hits = boundary_domain_violations(low)
    if hits:
        sys.stderr.write(boundary_reason(hits) + "\n")
        return 2

    # Standardmaessig aktiv; STOP_GUARD_SIGNATURE=0 schaltet die Pruefung ab.
    if not brain_stop_allowed(payload):
        return 2

    # Regel 6: Brain-Auffuellung (einmalig pro Fingerprint, Marker loest).
    if not brain_supplement_allowed(payload, low):
        return 2

    if os.environ.get("STOP_GUARD_SIGNATURE", "1") != "0":
        rows = [ln.strip() for ln in message.strip().splitlines() if ln.strip()]
        if rows:  # leerer/kaputter Payload blockiert nie
            last_line = rows[-1].lower().lstrip(EMPHASIS)
            if not last_line.startswith(SIGNATURE_PREFIXES):
                sys.stderr.write(SIGNATURE_REASON + "\n")
                return 2

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # Niemals einen Chat durch einen Hook-Fehler blockieren.
        sys.exit(0)
