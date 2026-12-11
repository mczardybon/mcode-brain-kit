#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mcp-router-selftest.py - regression test suite for the mcp-router.

Two layers (same shape as agent-router-selftest.py / stop-guard-selftest.py):
  1. Unit: decide()/route_line() checked in-process against the live
     MCP catalog - curated rules per domain, exact-name dispatch,
     internet fallback, threshold flip, empty-prompt guard.
  2. Integration: CLI + hook-mode exit codes via subprocess
     (--task, --task --json, --list, --refresh, stdin payload, usage).

Discipline: every layer expects exit code 0 / no exception - the router
must never block a chat.

Usage:
  python mcp-router-selftest.py            test ./mcp-router.py
  python mcp-router-selftest.py <path>     test a specific router file

Exit code 0 = ALL PASS, 1 = any mismatch.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# One prompt per domain. The internet prompt must have NO alias hit and NO
# token overlap with any catalog description - if a case ever misfires,
# adjust the prompt text, not the router logic.
# KICAD_PROMPT must NOT contain a server name - "Kicad:" would trigger the
# exact-name branch (0.99) instead of the curated rule hit ("muster").
KICAD_PROMPT = "Schaltung fuer das LED-Board entwerfen: PCB-Layout und Gerber exportieren"
FREECAD_PROMPT = "Parametrisches CAD-Modell entwerfen und STL exportieren"
DOCKER_PROMPT = "Container-Image pullen und Tags auf dem Hub vergleichen"
KUBECTL_PROMPT = "K8s-Cluster: Deployment und Pods ueberwachen"
RDCTL_PROMPT = "Rancher Desktop VM neu starten und Einstellungen pruefen"
FILECOMMANDER_PROMPT = "fc_safe_delete: Ordner in den Recycler-Bin legen"
EXPLICIT_KICAD = "Nutze kicad fuer die Platine"
EXPLICIT_FILECOMMANDER = "filecommander: fc_safe_delete ausfuehren"
INTERNET_PROMPT = "Zahnarzt-Termin fuer die naechste Woche finden"

# (id, event, prompt, expected_mode, expected_top_server, line_substrings)
UNIT_CASES = (
    ("u-kicad-rule", "UserPromptSubmit", KICAD_PROMPT, "local", "kicad",
     ("[MCP-ROUTING", "kicad", "muster")),
    ("u-freecad-rule", "UserPromptSubmit", FREECAD_PROMPT, "local", "freecad",
     ("[MCP-ROUTING", "freecad")),
    ("u-docker-rule", "UserPromptSubmit", DOCKER_PROMPT, "local", "docker-hub",
     ("[MCP-ROUTING", "docker-hub", "muster")),
    ("u-kubectl-rule", "UserPromptSubmit", KUBECTL_PROMPT, "local", "kubectl-mcp",
     ("[MCP-ROUTING", "kubectl-mcp")),
    ("u-rdctl-rule", "UserPromptSubmit", RDCTL_PROMPT, "local", "rdctl",
     ("[MCP-ROUTING", "rdctl")),
    ("u-filecommander-rule", "UserPromptSubmit", FILECOMMANDER_PROMPT, "local",
     "filecommander",
     ("[MCP-ROUTING", "filecommander")),
    ("u-explicit-kicad", "UserPromptSubmit", EXPLICIT_KICAD, "local", "kicad",
     ("[MCP-ROUTING", "kicad", "exakter Name")),
    ("u-explicit-filecommander", "UserPromptSubmit", EXPLICIT_FILECOMMANDER,
     "local", "filecommander",
     ("[MCP-ROUTING", "filecommander", "exakter Name")),
    ("u-internet", "UserPromptSubmit", INTERNET_PROMPT, "internet", None,
     ("KEIN lokaler MCP-Server", "Internet: search_plugins", "web_search")),
    ("u-empty", "UserPromptSubmit", "", None, None,
     ("Kein Prompt im Hook-Payload",)),
    # WP2: the 5 tool-name-less servers become reachable (curated rules
    # idx 16/17 + SERVER_NOTES token notes); one extra gap case proves the
    # new note tokens do not contaminate a genuine long-tail gap.
    ("u-cutline2-rule", "UserPromptSubmit",
     "Erstelle einen Video-Schnitt mit Untertiteln aus dem Rohmaterial",
     "local", "cutline",
     ("[MCP-ROUTING", "cutline")),
    ("u-nowledge2-rule", "UserPromptSubmit",
     "Merken: Speichere diese Wiedervorlage fuer die naechste Session",
     "local", "nowledge-mem",
     ("[MCP-ROUTING", "nowledge-mem")),
    ("u-powercontext2-rule", "UserPromptSubmit",
     "Nutze powercontext: fruehere Projektentscheidungen zurueckholen",
     "local", "powercontext",
     ("[MCP-ROUTING", "powercontext")),
    ("u-retouch-rule", "UserPromptSubmit",
     "Retusche dieses Produktfoto: Farben und Lichthuebung verbessern",
     "local", "retouch-images",
     ("[MCP-ROUTING", "retouch-images")),
    ("u-openchatcut-rule", "UserPromptSubmit",
     "Video-Projekt bearbeiten mit Remotion-Rendering und MP4-Export",
     "local", "openchatcut",
     ("[MCP-ROUTING", "openchatcut")),
    ("u-gap-zahnarzt2", "UserPromptSubmit", "Zahnarzt-Termin suchen und buchen",
     "internet", None,
     ("KEIN lokaler MCP-Server",)),
)


def load_router(path):
    from importlib.machinery import SourceFileLoader
    return SourceFileLoader("mcp_router_test", path).load_module()


def threshold_case(router):
    """The same synthetic prompt flips mode across MIN_LOCAL_SCORE.

    Synthetic single-server catalog: two rare tokens -> IDF 2.0 each,
    total 4.0 -> conf 4/13 ~= 0.31. For thresholds above that value the
    router must fall back to internet mode and still keep the raw best
    candidate for display; below, it stays local.
    """
    cat = [{
        "name": "test-server", "display": "Test Server", "source": "synthetic",
        "description": "xylophone quartett", "tools": [],
    }]
    docs, idf = router.build_index(cat)
    saved = router.MIN_LOCAL_SCORE
    failures = []
    # Constant regression: the module ships the chosen local threshold (0.85;
    # per-router calibration ran via threshold-calibration.py --mcp, brain
    # decision record mcp-router-eigenstaendig).
    if router.MIN_LOCAL_SCORE != 0.85:
        failures.append("constant MIN_LOCAL_SCORE=%r (want 0.85)"
                        % (router.MIN_LOCAL_SCORE,))
    try:
        for threshold, want in ((0.15, "local"), (0.20, "local"), (0.50, "internet"),
                                (0.65, "internet"), (0.85, "internet")):
            router.MIN_LOCAL_SCORE = threshold
            picks, mode, best = router.decide("xylophone quartett", cat, docs, idf)
            if mode != want:
                failures.append("threshold %.2f -> mode=%s (want %s)"
                                % (threshold, mode, want))
            if want == "internet" and (picks or best[0] != "test-server"):
                failures.append("threshold %.2f: internet mode lost raw best (%r)"
                                % (threshold, best))
            if want == "local" and (not picks or picks[0][0] != "test-server"):
                failures.append("threshold %.2f: local top server wrong (%r)"
                                % (threshold, picks))
    finally:
        router.MIN_LOCAL_SCORE = saved
    return failures


def unit_layer(router):
    failures = []
    cat = router.load_catalog()
    if not cat:
        return ["catalog empty (no servers in mcp.json/mcp-runtime-names.json)"]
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
    for sub in ("[MCP-ROUTING", "kicad"):
        if sub not in out:
            problems.append("missing %r" % sub)
    return ["i-task-local (%s)" % "; ".join(problems)] if problems else []


def i_task_fallback(target):
    code, out, err = run_cli(target, ["--task", INTERNET_PROMPT])
    if code != 0:
        return ["i-task-fallback exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[MCP-ROUTING", "KEIN lokaler MCP-Server",
                "Internet: search_plugins", "web_search"):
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
    for key in ("task", "catalog_count", "mode", "min_local_score", "server",
                "confidence", "reason", "best_local", "top3", "keyword"):
        if key not in data:
            problems.append("missing key %s" % key)
    if data.get("mode") != "local":
        problems.append("mode=%r want local" % (data.get("mode"),))
    if data.get("server") != "kicad":
        problems.append("server=%r want kicad" % (data.get("server"),))
    if data.get("min_local_score") != 0.85:
        problems.append("min_local_score=%r want 0.85" % (data.get("min_local_score"),))
    if not isinstance(data.get("catalog_count"), int) or data["catalog_count"] < 7:
        problems.append("catalog_count=%r (want int >= 7)" % (data.get("catalog_count"),))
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
    if data.get("server") is not None:
        problems.append("server=%r want null in internet mode" % (data.get("server"),))
    if not data.get("keyword"):
        problems.append("keyword missing in internet mode")
    return ["i-json-fallback (%s)" % "; ".join(problems)] if problems else []


def i_list(target):
    code, out, err = run_cli(target, ["--list"])
    if code != 0:
        return ["i-list exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    first = out.splitlines()[0] if out else ""
    if not first.startswith("MCP "):
        return ["i-list (first line %r, want 'MCP <n> ...')" % first[:40]]
    try:
        count = int(first.split()[1])
    except Exception:
        return ["i-list (count not an integer: %r)" % first[:40]]
    problems = []
    if count < 7:
        problems.append("count=%d want >= 7" % count)
    for name in ("kicad", "docker-hub", "rdctl", "filecommander", "minimax-design"):
        if name not in out:
            problems.append("server %s missing" % name)
    return ["i-list (%s)" % "; ".join(problems)] if problems else []


def i_refresh(target):
    code, out, err = run_cli(target, ["--refresh"])
    if code != 0:
        return ["i-refresh exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    if "MCP " not in out:
        return ["i-refresh (missing 'MCP ' line)"]
    return []


def i_hook_stdin(target):
    payload = json.dumps({
        "hook_event_name": "SessionStart",
        "session_id": "selftest",
    }).encode("utf-8")
    code, out, err = run_cli(target, [], stdin_bytes=payload)
    if code != 0:
        return ["i-hook-stdin exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[MCP-ROUTING", "MCP-Router aktiv"):
        if sub not in out:
            problems.append("missing %r" % sub)
    return ["i-hook-stdin (%s)" % "; ".join(problems)] if problems else []


def i_hook_empty(target):
    payload = json.dumps({}).encode("utf-8")
    code, out, err = run_cli(target, [], stdin_bytes=payload)
    if code != 0:
        return ["i-hook-empty exit=%d want=0 (stderr: %s)" % (code, err[:120])]
    problems = []
    for sub in ("[MCP-ROUTING", "Kein Prompt"):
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
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "mcp-router.py")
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
    print("mcp-router selftest: %d cases (%d unit + %d integration)" %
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
