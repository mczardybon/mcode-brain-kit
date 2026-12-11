#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""brain_preflight_bundle.py — Content-Gating: the ONLY way to read brain.yaml,
index.yaml, schema.yaml, agents/protocol.yaml, and last log event.
Runs preflight, sets PREFLIGHT_DONE in session state, returns bundle.
Exit 0 on success, exit 2 on preflight failure (structured deny)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path


# ---- Constants (mirror brain-gate.py) ----
PREFLIGHT_TIMEOUT = 8
TTL_SECONDS = 300
STARTUP_YAML = ("brain.yaml", "index.yaml", "schema.yaml", "agents/protocol.yaml")
LOG_FILE = "log.yaml"


def force_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def emit(text: str):
    if text:
        try:
            sys.stdout.write(text.rstrip("\n") + "\n")
            sys.stdout.flush()
        except Exception:
            pass


def fail(text: str):
    try:
        sys.stderr.write(text.rstrip("\n") + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def run_preflight(root: Path, fast: bool = True) -> tuple[bool, str, int]:
    script = root / ".projekt-brain" / "tools" / "brain-preflight.py"
    if not script.is_file():
        return False, f"brain-preflight.py missing at {script}", 0
    cmd = [sys.executable, str(script), "--project-root", str(root)]
    if fast:
        cmd.append("--fast")
    else:
        cmd.append("--deep")
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=PREFLIGHT_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"preflight timeout after {PREFLIGHT_TIMEOUT}s", 0
    except Exception as exc:
        return False, f"preflight error: {type(exc).__name__}", 0
    output = (done.stdout or "") + (done.stderr or "")
    ok = done.returncode == 0 and "PREFLIGHT: PASS" in output
    last = [line for line in output.splitlines() if line.strip()][-1:] or ["no output"]
    detail = last[0]
    if not ok:
        issues = [line.strip(" -") for line in output.splitlines() if line.strip().startswith("- ")]
        if issues:
            detail = "; ".join(issues[:3])
    return ok, detail, 0


def read_brain_file(root: Path, rel: str) -> str:
    path = root / rel
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def last_log_event(root: Path) -> str:
    log_path = root / LOG_FILE
    if not log_path.is_file():
        return "unavailable (log.yaml missing)"
    try:
        import re
        event_id = None
        timestamp = None
        in_events = False
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if re.match(r"^events\s*:", line):
                in_events = True
            if in_events:
                match = re.match(r"^\s*-\s+id\s*:\s*(.+?)\s*$", line)
                if match:
                    event_id = match.group(1).strip()
                    timestamp = None
                match = re.match(r"^\s+timestamp\s*:\s*(.+?)\s*$", line)
                if match and event_id:
                    timestamp = match.group(1).strip()
        if event_id is None:
            return "unavailable (no event found)"
        return event_id + (" @ " + timestamp if timestamp else "")
    except Exception:
        return "unavailable (log parse error)"


def project_hash(root: Path) -> str:
    return hashlib.sha1(str(root).lower().encode("utf-8")).hexdigest()[:12]


def data_dir() -> Path:
    base = os.environ.get("MINIMAX_HOOKS_DATA")
    if not base:
        base = os.path.join(os.environ.get("TEMP", os.path.expanduser("~")), "mcode-hooks-state")
    path = Path(base)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception:
        path = Path(os.environ.get("TEMP", ".")) / "mcode-hooks-state"
        path.mkdir(parents=True, exist_ok=True)
    return path


def session_state_path(root: Path, session_id: str) -> Path:
    session = session_id.replace("/", "_").replace("\\", "_")
    folder = data_dir() / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (project_hash(root) + "-" + session + ".json")


def read_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(path: Path, payload: dict):
    try:
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except Exception:
        pass


def generate_token(root: Path, session_id: str) -> str:
    data = f"{root}|{session_id}|{time.time()}".encode("utf-8")
    return "preflight_v2_" + hashlib.sha1(data).hexdigest()[:24]


def emit_structured_deny(reason: str):
    """Emit a structured deny payload for the host to evaluate."""
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason[:800],
        }
    }
    emit(json.dumps(payload, ensure_ascii=False))


def main() -> int:
    force_utf8()

    import argparse
    parser = argparse.ArgumentParser(description="Brain preflight bundle - content gating tool")
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--session-id", required=True)
    args = parser.parse_args()

    root = args.project_root.expanduser().resolve()
    session_id = args.session_id

    # Verify brain exists
    brain_root = root / ".projekt-brain"
    if not brain_root.is_dir():
        reason = f"Project brain not found at {brain_root}. Run brain-preflight.py first."
        emit_structured_deny(reason)
        return 2

    # Run fast preflight
    ok, detail, _ = run_preflight(root, fast=True)
    if not ok:
        reason = f"Preflight failed: {detail}. Cannot read brain content."
        emit_structured_deny(reason)
        return 2

    # Generate token and update session state
    token = generate_token(root, session_id)
    state_path = session_state_path(root, session_id)
    state = read_state(state_path)
    state.update({
        "preflight_done": True,
        "preflight_token": token,
        "checked_at": int(time.time()),
        "ttl": TTL_SECONDS,
        "detail": detail,
        "source": "bundle",
    })
    write_state(state_path, state)

    # Read all startup YAML files
    bundle = {}
    for rel in STARTUP_YAML:
        bundle[rel] = read_brain_file(brain_root, rel)
    bundle["last_log_event"] = last_log_event(brain_root)

    # Output JSON bundle
    result = {
        "preflight_ok": True,
        "token": token,
        "bundle": bundle,
        "state": "PREFLIGHT_DONE",
    }
    emit(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        fail(f"brain_preflight_bundle fatal: {exc}")
        sys.exit(1)