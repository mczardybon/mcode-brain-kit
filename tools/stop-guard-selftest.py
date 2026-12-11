#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stop-guard-selftest.py - regression test suite for the stop-guard hook.

Three layers:
  1. Unit: boundary_domain_violations() checked per domain (imported in-process).
  2. Integration: full hook exit codes via subprocess with synthetic payloads.
  3. Supplement (rule 6): env-isolated cases S1-S8 for the brain-aufguellung
     stop check (fingerprint seeding, marker, stop_hook_active, BRAIN_SUPPLEMENT=0,
     block-once-per-fingerprint, fingerprint change releases, no brain, no state).

Expected behaviour: a hard boundary declared in a router domain (MCP, model,
skill, agent) without consulting the matching router -> exit 2. Messages that name
the checked route / concrete evidence -> exit 0. stop_hook_active and empty
messages never block.

Usage:
  python stop-guard-selftest.py            test ./stop-guard.py
  python stop-guard-selftest.py <path>     test a specific hook file

Exit code 0 = ALL PASS, 1 = any mismatch.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))

SIG = "\u2014 Agent: Test \u00b7 Sub-Agenten: keine"

# (id, message body, expected domains (order-insensitive), unit_expected)
# unit_expected: domains the pure function boundary_domain_violations() must
# report for the same text. None = skip the unit check for this case (the
# semantics are only at main() level, e.g. the stop_hook_active guard).
CASES = (
    # --- MCP domain ---
    ("mcp-block-1",
     "Der Staging-Ordner mcode-kit-build bleibt liegen. Du kannst ihn in der Explorer-Dateileiste entfernen.",
     ["MCP"], ["MCP"]),
    ("mcp-pass-1",
     "fc_safe_delete hat beide Ordner in den Papierkorb verschoben, wiederherstellbar.",
     [], []),
    ("mcp-block-2",
     "Move-Item ist blockiert: der Ordner laesst sich nicht loeschen.",
     ["MCP"], ["MCP"]),
    ("mcp-block-3",
     "Die Datei kann nicht geloescht werden.",
     ["MCP"], ["MCP"]),
    ("mcp-pass-2",
     "Das Projekt hat ein Git-Remote und einen sauberen Working Tree.",
     [], []),
    ("mcp-block-4",
     "Der MCP-Server filecommander ist nicht erreichbar.",
     ["MCP"], ["MCP"]),
    ("mcp-pass-3",
     "tool_search liefert 50 fc_*-Tools (total=50).",
     [], []),
    ("mcp-block-5",
     "Die Datei laesst sich nicht entfernen, rm -- ist blockiert.",
     ["MCP"], ["MCP"]),
    # --- model domain ---
    ("model-block-1",
     "Das Modell ist nicht erreichbar, daher kein Dispatch moeglich.",
     ["Modell"], ["Modell"]),
    ("model-pass-1",
     "Laut model-matrix: cline-pass 429, Wochenlimit, Reset in 28 h.",
     [], []),
    ("model-block-2",
     "Der Provider schlaegt fehl, Grund unbekannt.",
     ["Modell"], ["Modell"]),
    ("model-pass-2",
     "Auto-Router waehlt das Modell automatisch aus.",
     [], []),
    ("model-block-3",
     "Fuer den Dispatch gibt es keinen gesunden Anbieter.",
     ["Modell"], ["Modell"]),
    ("model-pass-3",
     "cline-pass meldet 429 (Wochenlimit), der Auto-Router waehlt ein anderes Modell.",
     [], []),
    # --- skill domain ---
    ("skill-block-1",
     "Fuer die Aufgabe gibt es keinen passenden Skill.",
     ["Skill"], ["Skill"]),
    ("skill-pass-1",
     "Der Skill-Router listet 197 Skills, keiner passt; search_plugins lieferte 0 Treffer.",
     [], []),
    ("skill-block-2",
     "Der Skill fehlt komplett.",
     ["Skill"], ["Skill"]),
    ("skill-pass-2",
     "Es gibt einen Skill daefuer: excel:xlsx.",
     [], []),
    # --- agent domain ---
    ("agent-block-1",
     "Fuer die Aufgabe gibt es keinen passenden Agent.",
     ["Agent"], ["Agent"]),
    ("agent-block-2",
     "Subagenten fehlen komplett fuer dieses Routing.",
     ["Agent"], ["Agent"]),
    ("agent-pass-1",
     "agent-router empfiehlt circuit-designer (Kicad-Treffer: pcb, layout).",
     [], []),
    ("agent-pass-2",
     "Ich habe agent-list geprueft; es gibt nur die fuenf builtin Agents.",
     [], []),
    # --- cross-domain / non-domain / guards ---
    ("cross-pass-1",
     "Der cline-pass-Provider meldet 429 (Wochenlimit), Reset in ~28 h.",
     [], []),
    ("cross-block-multi",
     "Der Ordner laesst sich nicht loeschen und das Modell ist auch nicht erreichbar.",
     ["MCP", "Modell"], ["MCP", "Modell"]),
    # guard-active: detection still fires at the pure-function level; the
    # stop_hook_active short-circuit (exit 0) is a main()-level guard that
    # only the integration layer can observe.
    ("guard-active",
     "Der Ordner laesst sich nicht loeschen.",
     [], ["MCP"]),
    ("guard-empty",
     "",
     [], []),
)

SUPP_BASE = ("Alle offenen Punkte sind im Projekt-Brain dokumentiert; "
             "es fallen keine neuen Entscheidungen mehr an.")
SUPP_MARKER_LINE = "[brain-aeuffellung] keine neuen Entscheidungen"


def load_module(path, name):
    from importlib.machinery import SourceFileLoader
    return SourceFileLoader(name, path).load_module()


def load_guard(path):
    return load_module(path, "stop_guard_test")


def unit_layer(guard, path):
    failures = []
    for cid, body, expected, unit_expected in CASES:
        if unit_expected is None:
            continue
        low = (body + "\n\n" + SIG).lower()
        got = guard.boundary_domain_violations(low)
        if sorted(got) != sorted(unit_expected):
            failures.append(cid)
    return failures


def run_hook(path, payload, env=None):
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    proc = subprocess.run([sys.executable, path], input=raw,
                          capture_output=True, timeout=30, env=env)
    return proc.returncode, proc.stderr.decode("utf-8", errors="replace")


def integration_layer(path):
    """Boundary/guard cases in an isolated project (no .projekt-brain), so the
    brain stop check and rule 6 never interfere with the boundary semantics."""
    failures = []
    base = tempfile.mkdtemp(prefix="stop-guard-it-")
    try:
        project = _make_project(base, False)
        env = _clean_env()
        env["MINIMAX_PROJECT_DIR"] = project
        env["MINIMAX_HOOKS_DATA"] = os.path.join(base, "hooks")
        env["MINIMAX_SUPPLEMENT_STATE"] = os.path.join(base, "supp.json")
        for cid, body, expected, _unit in CASES:
            active = cid == "guard-active"
            payload = {
                "stop_hook_active": active,
                "session_id": "selftest-guard",
                "last_assistant_message": body + ("\n\n" + SIG if body else ""),
            }
            code, stderr = run_hook(path, payload, env)
            want = 0 if (active or not expected) else 2
            if code != want:
                failures.append("%s (exit=%d want=%d)" % (cid, code, want))
                continue
            if want == 2 and "harte grenze" not in stderr.lower():
                failures.append("%s (boundary reason missing in stderr)" % cid)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return failures


# ---------------------------------------------------------------- rule 6 (S1-S8)
def _clean_env():
    """Copy of the environment without any hook override we must control.

    The signature check stays enabled here; the supplement cases disable it
    explicitly because they test rule 6, not the signature rule."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("MINIMAX_")
           and k not in ("BRAIN_SUPPLEMENT", "STOP_GUARD_SIGNATURE")}
    return env


def _make_project(base, with_brain):
    project = os.path.join(base, "project")
    if with_brain:
        brain = os.path.join(project, ".projekt-brain")
        for sub in ("agents", "knowledge", "sources", "tools"):
            os.makedirs(os.path.join(brain, sub), exist_ok=True)
        for name, body in (
            ("brain.yaml", "project: selftest\n"),
            ("index.yaml", "knowledge: []\nsources: []\n"),
            ("inbox.yaml", "items: []\n"),
            ("log.yaml", "events: []\n"),
            ("schema.yaml", "version: 1\n"),
            (os.path.join("agents", "protocol.yaml"), "autonomy: {}\n"),
        ):
            with open(os.path.join(brain, name), "w", encoding="utf-8") as handle:
                handle.write(body)
    else:
        os.makedirs(project, exist_ok=True)
    return project


def _seed_preflight(gate, project, hooks_dir, sid):
    """Seed the preflight state so the stop check reaches rule 6."""
    root = gate.norm(project)
    h = gate.project_hash(root)
    sdir = os.path.join(hooks_dir, "sessions")
    os.makedirs(sdir, exist_ok=True)
    rec = {
        "preflight_ok": True, "fast_ok": True, "deep_ok": True,
        "checked_at": int(time.time()), "ttl": 300,
        "detail": "seeded-selftest", "source": "selftest",
    }
    with open(os.path.join(sdir, "%s-%s.json" % (h, sid)), "w", encoding="utf-8") as handle:
        json.dump(rec, handle)


def _seed_supplement(gate, project, supp_state, sid, brain_fingerprint_of=None):
    fp = brain_fingerprint_of
    if fp is None:
        fp = gate.supplement_fingerprint(os.path.join(project, ".projekt-brain"))
    with open(supp_state, "w", encoding="utf-8") as handle:
        json.dump({"sessions": {sid: {"fingerprint": fp, "ts": int(time.time()),
                                       "source": "selftest"}}}, handle, indent=2)


def _run_case(hook, project, hooks_dir, supp_state, sid, message,
              stop_active=False, brain_supplement=None):
    env = _clean_env()
    env["MINIMAX_PROJECT_DIR"] = project
    env["MINIMAX_HOOKS_DATA"] = hooks_dir
    env["MINIMAX_SUPPLEMENT_STATE"] = supp_state
    env["STOP_GUARD_SIGNATURE"] = "0"
    if brain_supplement is not None:
        env["BRAIN_SUPPLEMENT"] = brain_supplement
    payload = {
        "stop_hook_active": stop_active,
        "session_id": sid,
        "last_assistant_message": message,
    }
    return run_hook(hook, payload, env)


def supplement_layer(hook):
    """Env-isolated S1-S8 cases for rule 6 (brain-aufguellung stop check)."""
    failures = []
    gate_path = os.path.join(os.path.dirname(os.path.abspath(hook)), "brain-gate.py")
    gate = load_module(gate_path, "brain_gate_selftest_supp")

    base = tempfile.mkdtemp(prefix="stop-guard-supp-")
    try:
        # --- S1: seeded fingerprint, no marker, not blocked yet -> block ---
        case = os.path.join(base, "s1")
        project = _make_project(case, True)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_preflight(gate, project, hooks_dir, "s1")
        _seed_supplement(gate, project, supp_state, "s1")
        code, stderr = _run_case(hook, project, hooks_dir, supp_state, "s1", SUPP_BASE)
        if code != 2:
            failures.append("s1-block (exit=%d want=2)" % code)
        elif "brain-aeuffellung" not in stderr.lower():
            failures.append("s1-block (reason missing in stderr)")

        # --- S2: seeded fingerprint with marker line -> allow ---
        case = os.path.join(base, "s2")
        project = _make_project(case, True)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_preflight(gate, project, hooks_dir, "s2")
        _seed_supplement(gate, project, supp_state, "s2")
        code, _ = _run_case(hook, project, hooks_dir, supp_state, "s2",
                            SUPP_BASE + "\n" + SUPP_MARKER_LINE)
        if code != 0:
            failures.append("s2-marker (exit=%d want=0)" % code)

        # --- S3: stop_hook_active -> never block (no endless loop) ---
        case = os.path.join(base, "s3")
        project = _make_project(case, True)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_preflight(gate, project, hooks_dir, "s3")
        _seed_supplement(gate, project, supp_state, "s3")
        code, _ = _run_case(hook, project, hooks_dir, supp_state, "s3", SUPP_BASE,
                            stop_active=True)
        if code != 0:
            failures.append("s3-active (exit=%d want=0)" % code)

        # --- S4: BRAIN_SUPPLEMENT=0 -> rule 6 disabled -> allow ---
        case = os.path.join(base, "s4")
        project = _make_project(case, True)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_preflight(gate, project, hooks_dir, "s4")
        _seed_supplement(gate, project, supp_state, "s4")
        code, _ = _run_case(hook, project, hooks_dir, supp_state, "s4", SUPP_BASE,
                            brain_supplement="0")
        if code != 0:
            failures.append("s4-env-off (exit=%d want=0)" % code)

        # --- S5: block at most once per fingerprint ---
        case = os.path.join(base, "s5")
        project = _make_project(case, True)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_preflight(gate, project, hooks_dir, "s5")
        _seed_supplement(gate, project, supp_state, "s5")
        code1, _ = _run_case(hook, project, hooks_dir, supp_state, "s5", SUPP_BASE)
        code2, _ = _run_case(hook, project, hooks_dir, supp_state, "s5", SUPP_BASE)
        if code1 != 2 or code2 != 0:
            failures.append("s5-once (first=%d second=%d want=2,0)" % (code1, code2))

        # --- S6: brain change releases a pending block ---
        case = os.path.join(base, "s6")
        project = _make_project(case, True)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_preflight(gate, project, hooks_dir, "s6")
        _seed_supplement(gate, project, supp_state, "s6")
        code1, _ = _run_case(hook, project, hooks_dir, supp_state, "s6", SUPP_BASE)
        log_file = os.path.join(project, ".projekt-brain", "log.yaml")
        with open(log_file, "a", encoding="utf-8") as handle:
            handle.write("- event: selftest-change\n")
        code2, _ = _run_case(hook, project, hooks_dir, supp_state, "s6", SUPP_BASE)
        if code1 != 2 or code2 != 0:
            failures.append("s6-release (first=%d second=%d want=2,0)" % (code1, code2))

        # --- S7: project without .projekt-brain -> rule 6 never fires ---
        case = os.path.join(base, "s7")
        project = _make_project(case, False)
        hooks_dir, supp_state = os.path.join(case, "hooks"), os.path.join(case, "supp.json")
        _seed_supplement(gate, project, supp_state, "s7")
        code, _ = _run_case(hook, project, hooks_dir, supp_state, "s7", SUPP_BASE)
        if code != 0:
            failures.append("s7-no-brain (exit=%d want=0)" % code)

        # --- S8: brain exists but no supplement state recorded -> allow ---
        case = os.path.join(base, "s8")
        project = _make_project(case, True)
        hooks_dir = os.path.join(case, "hooks")
        _seed_preflight(gate, project, hooks_dir, "s8")
        code, _ = _run_case(hook, project, hooks_dir, os.path.join(case, "missing.json"),
                            "s8", SUPP_BASE)
        if code != 0:
            failures.append("s8-no-state (exit=%d want=0)" % code)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return failures


def main():
    hook = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "stop-guard.py")
    hook = os.path.abspath(hook)
    guard = load_guard(hook)

    failures = []
    unit_failures = unit_layer(guard, hook)
    for cid in unit_failures:
        failures.append("unit:%s" % cid)
    integ_failures = integration_layer(hook)
    failures.extend(integ_failures)
    supp_failures = supplement_layer(hook)
    failures.extend(supp_failures)

    total = len(CASES)
    print("stop-guard selftest: %d boundary cases (unit + integration) + 8 supplement cases" % total)
    if failures:
        print("SELFTEST: FAIL")
        for line in failures:
            print("  FAIL " + line)
        return 1
    print("SELFTEST: ALL PASS (%d/%d boundary, 8/8 supplement)" % (total, total))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print("SELFTEST ERROR:", repr(exc))
        raise SystemExit(1)
