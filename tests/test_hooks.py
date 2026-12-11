#!/usr/bin/env python3
"""T06: Hook tests.

Simulates the brain-gate hook events (SessionStart, UserPromptSubmit, PreToolUse,
PostToolUse, SubagentStart) and the stop-guard, verifying exit codes and
basic behavior.
"""
import json
import shutil
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_TOOLS = ROOT_DIR / "tools"
TEMPLATE_DIR = ROOT_DIR / "brain-template"

BRAIN_GATE = LOCAL_TOOLS / "brain-gate.py"
ROUTER_HOOK = LOCAL_TOOLS / "router-hook.py"
STOP_GUARD = LOCAL_TOOLS / "stop-guard.py"

# Isolated run: temp state dirs AND a temp copy of the template brain, so no
# hook ever writes into brain-template/ (acceptance: clean git status).
_state_dir = tempfile.mkdtemp(prefix="mcode-hooks-test-state-")
_project_dir = Path(tempfile.mkdtemp(prefix="mcode-hooks-project-")) / "project"
_project_dir.mkdir(parents=True, exist_ok=True)
shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(_project_dir / ".projekt-brain"))
TEST_ENV = {
    **os.environ,
    "MINIMAX_HOOKS_DATA": _state_dir,
    "MINIMAX_SUPPLEMENT_STATE": str(Path(_state_dir) / "brain-supplement.json"),
    "BRAIN_AUTOINIT": "0",
    "BRAIN_SUPPLEMENT": "0",
}


def run_hook(script: Path, payload: dict, timeout: int = 20) -> tuple:
    """Run a hook script with a JSON payload on stdin."""
    cmd = [sys.executable, str(script)]
    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(payload),   # string; text=True decodes
            capture_output=True,
            text=True,
            timeout=timeout,
            env=TEST_ENV,
            cwd=str(_project_dir),
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 1, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def make_payload(event: str, tool_name: str = "read", **extra) -> dict:
    return {
        "hook_event_name": event,
        "event": event,
        "session_id": "test-session-001",
        "cwd": str(_project_dir),
        "project_root": str(_project_dir),
        "tool_name": tool_name,
        "tool_input": {"path": str(_project_dir / "README.md")},
        **extra,
    }


def check_hook(name: str, script: Path, payload: dict, expected_rcs: tuple) -> tuple:
    rc, out, err = run_hook(script, payload)
    ok = rc in expected_rcs
    if ok:
        return True, f"{name}: rc={rc}, stdout={len(out)} chars"
    return False, f"{name}: rc={rc} (expected one of {expected_rcs}), stderr={err[:100]!r}"


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not BRAIN_GATE.is_file():
        errors.append("brain-gate.py not found in local tools/")
        skipped = 6
        print(f"  [SKIP] {errors[0]}")
        return passed, failed, skipped, errors

    # --- brain-gate.py events ---
    gate_tests = [
        ("SessionStart",  make_payload("SessionStart"),                    (0,)),
        ("UserPromptSubmit", make_payload("UserPromptSubmit", "read"),     (0,)),
        ("PreToolUse (write)", make_payload("PreToolUse", "write"),        (0, 2)),
        ("PostToolUse",   make_payload("PostToolUse", "read"),             (0,)),
        ("SubagentStart", make_payload("SubagentStart"),                  (0,)),
    ]

    for name, payload, expected_rcs in gate_tests:
        ok, msg = check_hook(name, BRAIN_GATE, payload, expected_rcs)
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")

    # --- router-hook.py ---
    if ROUTER_HOOK.is_file():
        ok, msg = check_hook(
            "router-hook (SessionStart)",
            ROUTER_HOOK,
            make_payload("SessionStart"),
            (0,),
        )
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")
    else:
        skipped += 1
        print("  [SKIP] router-hook.py not found in local tools/")

    # --- stop-guard.py ---
    if STOP_GUARD.is_file():
        ok, msg = check_hook(
            "stop-guard (Stop)",
            STOP_GUARD,
            make_payload("Stop", stop_hook_active=False),
            (0, 2),  # 0 = passed, 2 = blocked (no fresh preflight)
        )
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")
    else:
        skipped += 1
        print("  [SKIP] stop-guard.py not found in local tools/")

    return passed, failed, skipped, errors
