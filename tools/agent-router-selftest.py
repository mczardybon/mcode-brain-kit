#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""agent-router-selftest.py - regression test suite for the agent-router.

Two layers (same shape as stop-guard-selftest.py):
  1. Unit: decide()/route_line() checked in-process against the live
     agent catalog - alias rules per domain, exact-name dispatch,
     internet fallback, threshold flip, empty-prompt guard,
     SessionStart banner.
  2. Integration: CLI + hook-mode exit codes via subprocess
     (--task, --task --json, --list, --refresh, stdin payload, usage).

Discipline: every layer expects exit code 0 / no exception - the router
must never block a chat.

Usage:
  python agent-router-selftest.py            test ./agent-router.py
  python agent-router-selftest.py <path>     test a specific router file

Exit code 0 = ALL PASS, 1 = any mismatch.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# One prompt per domain. The internet prompt must have NO alias hit and NO
# token overlap with any agent description - if a case ever misfires,
# adjust the prompt text, not the router logic.
KICAD_PROMPT = "Kicad: Schaltung fuer das LED-Board, PCB-Layout und Gerber exportieren"
PRINT_PROMPT = "G-Code auf Overhangs pruefen, FDM-Drucktauglichkeit und DFAM-Check"
BRAIN_PROMPT = "Projekt-Brain pflegen: Preflight ausfuehren und Praferenzen ingested"
RESEARCH_PROMPT = "Recherchiere aktuelle Marktpreise fuer 18650er Zellen und pruefe die Quelle"
QA_PROMPT = "Audit und Abnahme: Review der Artefakte mit Evidenz"
# English acceptance wording (WP15 campaign task): carries none of the German
# alias words and no review/audit token, so it only passes when the alias
# table covers the English QA vocabulary as well.
QA_EN_PROMPT = "Verify QA test results for a production release candidate"
# English research wording (WP15-014 campaign task): carries no German alias
# word, so it only passes when the alias table covers the English research
# vocabulary as well.
RESEARCH_EN_PROMPT = "Research latest WebGPU adoption statistics for 2025"
WORKER_PROMPT = "Implementiere die Funktion im Code und behebe den Bug"
# Exact agent name in the prompt wins over any alias (0.99, "exakter Name").
# "brain-maintainer" is used because no other catalog name is a substring of it
# (unlike "qa-verifier", which contains the builtin name "verifier").
EXPLICIT_PROMPT = "Lass den Agenten brain-maintainer das Projekt-Brain pruefen"
INTERNET_PROMPT = "Vergleichen wir das Familien-Urlaubsbudget fuer den Sommer 2027"
# WP15-049 regression: a bare deploy verb names an external hosting provider
# that no local agent knows, so the task must fall back to the internet. The
# CI/CD counterpart below must stay local (WP15-020) - both directions are
# pinned so that narrowing the alias rule cannot silently flip either side.
DEPLOY_INTERNET_PROMPT = "Deploy the web application to Flapjack Cloud hosting"
CICD_LOCAL_PROMPT = "Configure CI/CD pipeline for monorepo with multiple deploy targets"

# (id, event, prompt, expected_mode, expected_top_agent, line_substrings)
UNIT_CASES = (
    ("u-circuit", "UserPromptSubmit", KICAD_PROMPT, "local", "circuit-designer",
     ("[AGENT-ROUTING", "Beste Agent", "circuit-designer")),
    ("u-print", "UserPromptSubmit", PRINT_PROMPT, "local", "print-checker",
     ("[AGENT-ROUTING", "print-checker")),
    ("u-brain", "UserPromptSubmit", BRAIN_PROMPT, "local", "brain-maintainer",
     ("[AGENT-ROUTING", "brain-maintainer")),
    ("u-research", "UserPromptSubmit", RESEARCH_PROMPT, "local", "research-scout",
     ("[AGENT-ROUTING", "research-scout")),
    ("u-research-en", "UserPromptSubmit", RESEARCH_EN_PROMPT, "local", "research-scout",
     ("[AGENT-ROUTING", "research-scout", "muster")),
    ("u-qa", "UserPromptSubmit", QA_PROMPT, "local", "qa-verifier",
     ("[AGENT-ROUTING", "qa-verifier")),
    ("u-qa-en", "UserPromptSubmit", QA_EN_PROMPT, "local", "qa-verifier",
     ("[AGENT-ROUTING", "qa-verifier")),
    ("u-worker", "UserPromptSubmit", WORKER_PROMPT, "local", "worker",
     ("[AGENT-ROUTING", "worker")),
    ("u-explicit", "UserPromptSubmit", EXPLICIT_PROMPT, "local", "brain-maintainer",
     ("[AGENT-ROUTING", "brain-maintainer", "exakter Name")),
    ("u-internet", "UserPromptSubmit", INTERNET_PROMPT, "internet", None,
     ("KEIN lokaler Agent", "Internet: search_plugins", "web_search")),
    ("u-deploy-internet", "UserPromptSubmit", DEPLOY_INTERNET_PROMPT, "internet", None,
     ("KEIN lokaler Agent", "Internet: search_plugins", "web_search")),
    ("u-cicd-local", "UserPromptSubmit", CICD_LOCAL_PROMPT, "local", "worker",
     ("[AGENT-ROUTING", "worker", "muster")),
    ("u-empty", "UserPromptSubmit", "", None, None,
     ("Kein Prompt im Hook-Payload",)),
    ("u-session", "SessionStart", "irgendeine Aufgabe", None, None,
     ("Agent-Router aktiv",)),
)


def load_router(path):
    from importlib.machinery import SourceFileLoader
    return SourceFileLoader("agent_router_test", path).load_module()


def threshold_case(router):
    """The same synthetic prompt flips mode across MIN_LOCAL_SCORE.

    Synthetic single-agent catalog: two rare tokens -> IDF 2.0 each,
    total 4.0 -> conf 4/13 ~= 0.31. For thresholds above that value the
    router must fall back to internet mode and still keep the raw best
    candidate for display; below, it stays local.
    """
    cat = [{
        "name": "test-agent", "display": "Test Agent", "source": "synthetic",
        "description": "xylophone quartett", "system_prompt": "",
        "dispatchable": True,
    }]
    docs, idf = router.build_index(cat)
    saved = router.MIN_LOCAL_SCORE
    failures = []
    # Constant regression: the module ships the chosen local threshold (0.85;
    # the conservative fallback 0.55 is documented in the brain decision
    # record router-schwelle-085). Fails while the constant is still 0.15.
    if router.MIN_LOCAL_SCORE != 0.85:
        failures.append("constant MIN_LOCAL_SCORE=%r (want 0.85)" % (router.MIN_LOCAL_SCORE,))
    try:
        for threshold, want in ((0.15, "local"), (0.20, "local"), (0.50, "internet"),
                                (0.65, "internet"), (0.85, "internet")):
            router.MIN_LOCAL_SCORE = threshold
            picks, mode, best = router.decide("xylophone quartett", cat, docs, idf)
            if mode != want:
                failures.append("threshold %.2f -> mode=%s (want %s)" % (threshold, mode, want))
            if want == "internet" and (picks or best[0] != "test-agent"):
                failures.append("threshold %.2f: internet mode lost raw best (%r)" % (threshold, best))
            if want == "local" and (not picks or picks[0][0] != "test-agent"):
                failures.append("threshold %.2f: local top agent wrong (%r)" % (threshold, picks))
    finally:
        router.MIN_LOCAL_SCORE = saved
    return failures


def unit_layer(router):
    failures = []
    cat = router.load_catalog()
    if not cat:
        return ["catalog empty (no agents under ~/.minimax/agents)"]
    docs, idf = router.build_index(cat)
    for cid, event, prompt, mode_expect, top_expect, subs in UNIT_CASES:
        if top_expect is not None:
            picks, mode, _best = router.decide(prompt, cat, docs, idf)
            if mode != mode_expect:
                failures.append("%s (mode=%s want=%s)" % (cid, mode, mode_expect))
                continue
            if not picks or picks[0][0] != top_expect:
                failures.append("%s (top=%s want=%s)" %
                               (cid, picks[0][0] if picks else None, top_expect))
        line = router.route_line(event, prompt)
        for sub in subs:
            if sub not in line:
                failures.append("%s (missing %r in routing line)" % (cid, sub))
    failures.extend(threshold_case(router))
    return failures


def run_cli(target, args, stdin_bytes=None):
    proc = subprocess.run([sys.executable, target] + args, input=stdin_bytes,
                          capture_output=True, timeout=60)
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    return proc.returncode, out, err


# --- Integration cases: each returns a list of failure strings. ---

def i_task_local(target):
    code, out, err = run_cli(target, ["--task", KICAD_PROMPT])
    if code != 0:
        return ["i-task-local exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[AGENT-ROUTING", "circuit-designer"):
        if sub not in out:
            problems.append("missing %r" % sub)
    return ["i-task-local (%s)" % "; ".join(problems)] if problems else []


def i_task_fallback(target):
    code, out, err = run_cli(target, ["--task", INTERNET_PROMPT])
    if code != 0:
        return ["i-task-fallback exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[AGENT-ROUTING", "KEIN lokaler Agent", "Internet: search_plugins", "web_search"):
        if sub not in out:
            problems.append("missing %r" % sub)
    return ["i-task-fallback (%s)" % "; ".join(problems)] if problems else []


def i_json(target):
    code, out, err = run_cli(target, ["--task", KICAD_PROMPT, "--json"])
    if code != 0:
        return ["i-json exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    try:
        data = json.loads(out)
    except Exception as exc:
        return ["i-json (output not JSON: %s)" % exc]
    problems = []
    for key in ("task", "catalog_count", "mode", "agent", "confidence",
                "best_local", "model", "keyword"):
        if key not in data:
            problems.append("missing key %s" % key)
    if data.get("mode") != "local":
        problems.append("mode=%r want local" % (data.get("mode"),))
    if data.get("agent") != "circuit-designer":
        problems.append("agent=%r want circuit-designer" % (data.get("agent"),))
    if not isinstance(data.get("catalog_count"), int) or data["catalog_count"] < 8:
        problems.append("catalog_count=%r (want int >= 8)" % (data.get("catalog_count"),))
    return ["i-json (%s)" % "; ".join(problems)] if problems else []


def i_json_fallback(target):
    code, out, err = run_cli(target, ["--task", INTERNET_PROMPT, "--json"])
    if code != 0:
        return ["i-json-fallback exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    try:
        data = json.loads(out)
    except Exception as exc:
        return ["i-json-fallback (output not JSON: %s)" % exc]
    problems = []
    if data.get("mode") != "internet":
        problems.append("mode=%r want internet" % (data.get("mode"),))
    if data.get("agent") is not None:
        problems.append("agent=%r want null in internet mode" % (data.get("agent"),))
    if not data.get("keyword"):
        problems.append("keyword missing in internet mode")
    return ["i-json-fallback (%s)" % "; ".join(problems)] if problems else []


def i_list(target):
    code, out, err = run_cli(target, ["--list"])
    if code != 0:
        return ["i-list exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    first = out.splitlines()[0] if out else ""
    if not first.startswith("AGENTS "):
        return ["i-list (first line %r, want 'AGENTS <n> ...')" % first[:40]]
    try:
        count = int(first.split()[1])
    except Exception:
        return ["i-list (count not an integer: %r)" % first[:40]]
    problems = []
    if count < 8:
        problems.append("count=%d want >= 8" % count)
    for name in ("circuit-designer", "qa-verifier", "worker"):
        if name not in out:
            problems.append("agent %s missing" % name)
    return ["i-list (%s)" % "; ".join(problems)] if problems else []


def i_refresh(target):
    code, out, err = run_cli(target, ["--refresh"])
    if code != 0:
        return ["i-refresh exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    if "AGENTS " not in out:
        return ["i-refresh (missing 'AGENTS' line)"]
    return []


def i_hook_stdin(target):
    payload = json.dumps({
        "hook_event_name": "UserPromptSubmit",
        "session_id": "selftest",
        "prompt": BRAIN_PROMPT,
    }).encode("utf-8")
    code, out, err = run_cli(target, [], stdin_bytes=payload)
    if code != 0:
        return ["i-hook-stdin exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[AGENT-ROUTING", "brain-maintainer"):
        if sub not in out:
            problems.append("missing %r" % sub)
    return ["i-hook-stdin (%s)" % "; ".join(problems)] if problems else []


def i_hook_empty(target):
    payload = json.dumps({}).encode("utf-8")
    code, out, err = run_cli(target, [], stdin_bytes=payload)
    if code != 0:
        return ["i-hook-empty exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[AGENT-ROUTING", "Kein Prompt"):
        if sub not in out:
            problems.append("missing %r" % sub)
    return ["i-hook-empty (%s)" % "; ".join(problems)] if problems else []


def i_task_usage(target):
    code, out, err = run_cli(target, ["--task"])
    if code != 0:
        return ["i-task-usage exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    if "Aufruf:" not in out:
        return ["i-task-usage (usage line missing)"]
    return []


INTEGRATION_TESTS = (
    i_task_local, i_task_fallback, i_json, i_json_fallback,
    i_list, i_refresh, i_hook_stdin, i_hook_empty, i_task_usage,
)


def integration_layer(target):
    failures = []
    for case in INTEGRATION_TESTS:
        failures.extend(case(target))
    return failures


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "agent-router.py")
    target = os.path.abspath(target)
    if not os.path.isfile(target):
        print("SELFTEST ERROR: router not found: %s" % target)
        return 1
    router = load_router(target)
    failures = []
    failures.extend("unit:" + f for f in unit_layer(router))
    failures.extend("integration:" + f for f in integration_layer(target))

    total = len(UNIT_CASES) + 1 + len(INTEGRATION_TESTS)
    unit_total = len(UNIT_CASES) + 1
    print("agent-router selftest: %d cases (%d unit + %d integration)" %
          (total, unit_total, len(INTEGRATION_TESTS)))
    if failures:
        print("SELFTEST: FAIL")
        for line in failures:
            print("  FAIL " + line)
        return 1
    print("SELFTEST: ALL PASS (%d/%d)" % (total, total))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print("SELFTEST ERROR:", repr(exc))
        raise SystemExit(1)
