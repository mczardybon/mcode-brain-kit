#!/usr/bin/env python3
"""T14: enforced capture (stop-guard rule 6).

Verifies that an answer stating a new insight without a written record is
blocked once, that the escape marker and a real brain write release it, and
that a plain answer without insight markers is not blocked.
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

SESSION = "t14-session"


def make_env(state_dir: Path) -> dict:
    return {
        **os.environ,
        "MINIMAX_HOOKS_DATA": str(state_dir),
        "MINIMAX_SUPPLEMENT_STATE": str(state_dir / "brain-supplement.json"),
        "BRAIN_AUTOINIT": "0",
        "BRAIN_SUPPLEMENT": "1",
        "STOP_GUARD_SIGNATURE": "0",
    }


def call_hook(script: Path, payload: dict, env: dict, cwd: Path, mode=None,
              timeout: int = 40) -> tuple:
    try:
        command = [sys.executable, str(script)] + ([mode] if mode else [])
        done = subprocess.run(
            command,
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True, timeout=timeout, cwd=str(cwd), env=env,
        )
        return (done.returncode,
                done.stdout.decode("utf-8", "replace"),
                done.stderr.decode("utf-8", "replace"))
    except Exception as exc:
        return 1, "", str(exc)


def payload(project: Path, message: str = "") -> dict:
    data = {
        "hook_event_name": "Stop",
        "session_id": SESSION,
        "cwd": str(project),
        "project_root": str(project),
        "stop_hook_active": False,
    }
    if message:
        data["last_assistant_message"] = message
    return data


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not (GATE.is_file() and STOP_GUARD.is_file()):
        errors.append("brain-gate.py or stop-guard.py missing")
        skipped = 5
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmpdir = Path(tempfile.mkdtemp(prefix="t14-capture-"))
    try:
        project = tmpdir / "project"
        project.mkdir()
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(project / ".projekt-brain"))
        env = make_env(tmpdir / "state")

        # prime the session: the gate records the brain fingerprint and preflight
        gate_payload = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": SESSION,
            "cwd": str(project),
            "project_root": str(project),
            "prompt": "Arbeite weiter.",
        }
        start_payload = dict(gate_payload)
        start_payload["hook_event_name"] = "SessionStart"
        call_hook(GATE, start_payload, env, project, "session-start")
        rc, _, err = call_hook(GATE, gate_payload, env, project, "user-prompt")
        if rc != 0:
            errors.append("gate priming failed rc=" + str(rc) + " " + err[:80])
            print("  [FAIL] " + errors[-1])
            failed += 1
            return passed, failed, skipped, errors

        # --- 1: insight without record is blocked once ---
        rc, out, err = call_hook(STOP_GUARD, payload(project, "Wir haben entschieden: Der Cache bleibt."),
                           env, project)
        if rc == 2 and "BRAIN-ERFASSUNG" in err:
            passed += 1
            print("  [PASS] insight without record blocked (rc=2)")
        else:
            failed += 1
            errors.append("insight not blocked (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 2: the same turn is not blocked twice ---
        rc, out, err = call_hook(STOP_GUARD, payload(project, "Wir haben entschieden: Der Cache bleibt."),
                           env, project)
        if rc == 0:
            passed += 1
            print("  [PASS] second stop is released (once per fingerprint)")
        else:
            failed += 1
            errors.append("guard blocked twice (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 3: a plain answer without markers passes ---
        rc, out, err = call_hook(STOP_GUARD, payload(project, "Hier ist die Antwort auf die Frage."),
                           env, project)
        if rc == 0:
            passed += 1
            print("  [PASS] answer without insight markers passes")
        else:
            failed += 1
            errors.append("plain answer blocked: " + err[:80])
            print("  [FAIL] " + errors[-1])

        # --- 4: a written record releases the guard (fingerprint changes) ---
        new_session = "t14-session-2"
        gate_payload["session_id"] = new_session
        start2 = dict(gate_payload)
        start2["hook_event_name"] = "SessionStart"
        call_hook(GATE, start2, env, project, "session-start")
        call_hook(GATE, gate_payload, env, project, "user-prompt")
        record = (
            "---\nid: knowledge-t14-cache\ntype: decision\ntitle: \"Cache bleibt\"\n"
            "summary: \"Der Cache bleibt erhalten.\"\nstatus: active\n"
            "updated_at: \"2026-12-12T10:00:00+01:00\"\nsources: [source-wp15-systemfix]\n"
            "related: []\ntags: [cache]\nprivacy: private\nclaims:\n"
            "  - text: \"Der Cache bleibt.\"\n    confidence: low\n"
            "    evidence: [source-wp15-systemfix]\n    locators:\n"
            "      - evidence: source-wp15-systemfix\n        locator: \"chat:wp15-systemfix\"\n"
        )
        (project / ".projekt-brain/knowledge/patterns").mkdir(parents=True, exist_ok=True)
        (project / ".projekt-brain/knowledge/patterns/t14-cache.yaml").write_text(
            record, encoding="utf-8")
        import yaml

        index_path = project / ".projekt-brain/index.yaml"
        data = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
        data.setdefault("knowledge", []).append(
            {"id": "knowledge-t14-cache", "path": "knowledge/patterns/t14-cache.yaml"})
        index_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                              encoding="utf-8")
        stop_payload = payload(project, "Wir haben entschieden: Der Cache bleibt.")
        stop_payload["session_id"] = new_session
        rc, out, err = call_hook(STOP_GUARD, stop_payload, env, project)
        if rc == 0:
            passed += 1
            print("  [PASS] written record releases the guard")
        else:
            failed += 1
            errors.append("record did not release the guard (rc=" + str(rc) + "): " + err[:120])
            print("  [FAIL] " + errors[-1])

        # --- 5: the escape marker releases the block ---
        third = "t14-session-3"
        gate_payload["session_id"] = third
        start3 = dict(gate_payload)
        start3["hook_event_name"] = "SessionStart"
        call_hook(GATE, start3, env, project, "session-start")
        call_hook(GATE, gate_payload, env, project, "user-prompt")
        stop_payload = payload(
            project,
            "Wir haben entschieden: Nichts Neues. [brain-aeuffellung] keine neuen Entscheidungen")
        stop_payload["session_id"] = third
        rc, out, err = call_hook(STOP_GUARD, stop_payload, env, project)
        if rc == 0:
            passed += 1
            print("  [PASS] escape marker releases the block")
        else:
            failed += 1
            errors.append("escape marker ignored (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
