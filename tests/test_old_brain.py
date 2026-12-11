#!/usr/bin/env python3
"""T18: an older project brain must not break the hooks.

A pre-upgrade brain ships an older brain-validate.py without --lock-session.
The stop-guard must call it without the flag (no 'unrecognized arguments'), and
must not turn a usage error into a block.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
GATE = ROOT_DIR / "tools" / "brain-gate.py"
STOP_GUARD = ROOT_DIR / "tools" / "stop-guard.py"

OLD_VALIDATOR = '''#!/usr/bin/env python3
"""Old validator: knows only --brain-root (pre-upgrade brain)."""
import argparse
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--brain-root", required=True)
parser.add_argument("--degraded-ok", action="store_true")
args = parser.parse_args()
print("RESULT: FULL PASS")
sys.exit(0)
'''


def call(script: Path, mode, payload: dict, env: dict, cwd: Path):
    command = [sys.executable, str(script)] + ([mode] if mode else [])
    done = subprocess.run(command, input=json.dumps(payload).encode("utf-8"),
                          capture_output=True, timeout=120, cwd=str(cwd), env=env)
    return (done.returncode, done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"))


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    for path in (GATE, STOP_GUARD):
        if not path.is_file():
            errors.append(str(path.name) + " missing")
            skipped = 3
            print("  [SKIP] " + errors[0])
            return passed, failed, skipped, errors

    tmp = Path(tempfile.mkdtemp(prefix="t18-oldbrain-"))
    try:
        project = tmp / "project"
        project.mkdir()
        brain = project / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
        validator = brain / "tools" / "brain-validate.py"
        validator.write_text(OLD_VALIDATOR, encoding="utf-8")

        state = tmp / "state"
        env = {**os.environ, "MINIMAX_HOOKS_DATA": str(state),
               "MINIMAX_SUPPLEMENT_STATE": str(state / "supplement.json"),
               "BRAIN_AUTOINIT": "0", "BRAIN_SUPPLEMENT": "0",
               "STOP_GUARD_SIGNATURE": "0"}
        payload = {"session_id": "t18", "cwd": str(project), "project_root": str(project),
                   "prompt": "weiter"}
        call(GATE, "session-start", dict(payload, hook_event_name="SessionStart"), env, project)
        call(GATE, "user-prompt", dict(payload, hook_event_name="UserPromptSubmit"), env, project)

        # --- 1: the old validator is not called with the unknown flag ---
        rc, out, err = call(STOP_GUARD, None,
                            dict(payload, hook_event_name="Stop", stop_hook_active=False,
                                 last_assistant_message="Hier ist die Antwort."), env, project)
        if "unrecognized arguments" not in err:
            passed += 1
            print("  [PASS] no 'unrecognized arguments' on an old validator")
        else:
            failed += 1
            errors.append("old validator was called with --lock-session")
            print("  [FAIL] " + errors[-1])

        # --- 2: the usage error does not become a block ---
        if rc == 0:
            passed += 1
            print("  [PASS] stop is not blocked by an old brain")
        else:
            failed += 1
            errors.append("old brain blocked the stop (rc=" + str(rc) + "): " + err[:120])
            print("  [FAIL] " + errors[-1])

        # --- 3: a current validator still gets the flag (no regression) ---
        source = (TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-validate.py").read_text(
            encoding="utf-8")
        if "--lock-session" in source:
            passed += 1
            print("  [PASS] current validator still supports --lock-session")
        else:
            failed += 1
            errors.append("template validator lost --lock-session")
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)

    return passed, failed, skipped, errors
