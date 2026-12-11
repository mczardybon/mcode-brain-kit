#!/usr/bin/env python3
"""T10: core context block in brain.yaml.

Verifies that the core block is generated, fenced, idempotent, parse-safe,
that content outside the markers survives, and that the gate injects it on
every prompt.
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
CORE = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-core.py"
GATE = ROOT_DIR / "tools" / "brain-gate.py"

START = "# >>> core"
END = "# <<< core"


def run_core(project: Path, *args, timeout: int = 30) -> tuple:
    cmd = [sys.executable, str(CORE), "--project-root", str(project)] + list(args)
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def run_gate(project: Path, timeout: int = 40) -> tuple:
    payload = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": "t10-session",
        "cwd": str(project),
        "project_root": str(project),
        "prompt": "Status?",
    }
    env = {**os.environ, "MINIMAX_HOOKS_DATA": tempfile.mkdtemp(prefix="t10-hooks-")}
    try:
        done = subprocess.run(
            [sys.executable, str(GATE), "user-prompt", "--global"],
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True, timeout=timeout, cwd=str(project), env=env,
        )
        return (done.returncode,
                done.stdout.decode("utf-8", "replace"),
                done.stderr.decode("utf-8", "replace"))
    except Exception as exc:
        return 1, "", str(exc)


def parse(text: str):
    import yaml

    return yaml.safe_load(text)


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not CORE.is_file():
        errors.append("brain-core.py not found in template")
        skipped = 6
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmpdir = Path(tempfile.mkdtemp(prefix="t10-core-"))
    try:
        project = tmpdir / "project"
        project.mkdir()
        brain = project / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
        brain_yaml = brain / "brain.yaml"
        before = brain_yaml.read_text(encoding="utf-8")

        # --- 1: write creates a fenced block and the file still parses ---
        rc, out, err = run_core(project, "--write")
        text = brain_yaml.read_text(encoding="utf-8")
        ok = rc == 0 and START in text and END in text
        try:
            data = parse(text)
            ok = ok and isinstance(data.get("core"), dict) and data["core"].get("summary")
        except Exception as exc:
            ok = False
            err = str(exc)
        if ok:
            passed += 1
            print("  [PASS] core block written, brain.yaml parses")
        else:
            failed += 1
            errors.append("core block not written or YAML broken: " + str(err)[:80])
            print("  [FAIL] " + errors[-1])

        # --- 2: content outside the markers survives ---
        custom = text.replace("title: Projekt-Brain", "title: Projekt-Brain\ncustom_key: \"bleibt\"")
        brain_yaml.write_text(custom, encoding="utf-8")
        rc, _, _ = run_core(project, "--write")
        text = brain_yaml.read_text(encoding="utf-8")
        if rc == 0 and "custom_key" in text and text.count(START) == 1:
            passed += 1
            print("  [PASS] content outside markers preserved, exactly one block")
        else:
            failed += 1
            errors.append("outer content lost or block duplicated")
            print("  [FAIL] " + errors[-1])

        # --- 3: regeneration is idempotent (summary stable, one block) ---
        rc, _, _ = run_core(project, "--write")
        text2 = brain_yaml.read_text(encoding="utf-8")
        if rc == 0 and text2.count(START) == 1 and text2.count("core:") == 1:
            passed += 1
            print("  [PASS] regeneration keeps a single block")
        else:
            failed += 1
            errors.append("block duplicated on regeneration")
            print("  [FAIL] " + errors[-1])

        # --- 4: --print yields one capped line ---
        rc, out, _ = run_core(project, "--print")
        line = out.strip().splitlines()[0] if out.strip() else ""
        if rc == 0 and line.startswith("[BRAIN-CORE]") and len(line) <= 320:
            passed += 1
            print("  [PASS] --print returns one capped line")
        else:
            failed += 1
            errors.append("print line missing or too long (" + str(len(line)) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 5: the gate injects the core line on every prompt ---
        rc, out, err = run_gate(project)
        if rc == 0 and "[BRAIN-CORE]" in out:
            passed += 1
            print("  [PASS] gate injects [BRAIN-CORE]")
        else:
            failed += 1
            errors.append("no core injection (rc=" + str(rc) + " " + err[:80] + ")")
            print("  [FAIL] " + errors[-1])

        # --- 6: an active lock blocks the regeneration ---
        lock = brain / ".write-lock"
        lock.mkdir(exist_ok=True)
        snapshot = brain_yaml.read_text(encoding="utf-8")
        rc, out, _ = run_core(project, "--write")
        if rc == 2 and brain_yaml.read_text(encoding="utf-8") == snapshot:
            passed += 1
            print("  [PASS] active lock prevents core write")
        else:
            failed += 1
            errors.append("lock did not prevent core write (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])
        shutil.rmtree(str(lock), ignore_errors=True)

        # keep the fixture honest
        assert before
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
