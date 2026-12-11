#!/usr/bin/env python3
"""T07: Router tests.

Runs each of the 7 routers with a sample task and verifies they produce
structured output without crashing (exit 0) and contain expected markers.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

LOCAL_TOOLS = Path(__file__).resolve().parent.parent / "tools"


def run_router(script_name: str, task: str, timeout: int = 20) -> tuple:
    script = LOCAL_TOOLS / script_name
    if not script.is_file():
        return 2, "", f"router not found: {script_name}"
    cmd = [sys.executable, str(script), "--task", task]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def check_router(name: str, script_name: str, task: str,
                 any_of: list = None) -> tuple:
    """Run a router; pass if rc=0 and at least one keyword appears in output."""
    rc, out, err = run_router(script_name, task)
    if rc != 0:
        return False, f"{name}: exit {rc}, stderr={err[:100]}"
    if not out.strip():
        return False, f"{name}: empty output"
    if any_of:
        text = out.lower()
        found = [kw for kw in any_of if kw.lower() in text]
        if not found:
            return False, f"{name}: none of {any_of} found in output; first 80 chars: {out[:80]!r}"
    return True, f"{name}: exit 0, output={len(out)} chars, markers={any_of and [kw for kw in any_of if kw.lower() in out.lower()] or []}"


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    routers = [
        ("model-router", "model-router.py", "code review",
         ["bestes modell", "mcode-id", "effort", "klasse"]),
        ("agent-router", "agent-router.py", "code review",
         ["agent-routing", "agent"]),
        ("mcp-router", "mcp-router.py", "code review",
         ["mcp-routing", "mcp"]),
        ("skill-router", "skill-router.py", "code review",
         ["code-review", "99%", "exakter Name", "keine"]),
        ("project-router", "project-router.py", "create project",
         ["projekt-router", "projekt", "project"]),
        ("plugin-router", "plugin-router.py", "code review",
         ["plugin", "search_plugins"]),
        ("capability-router", "capability-router.py", "code review",
         ["beste capability", "capability", "aufruf-pfad"]),
    ]

    for name, script, task, markers in routers:
        ok, msg = check_router(name, script, task, markers)
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")

    return passed, failed, skipped, errors
