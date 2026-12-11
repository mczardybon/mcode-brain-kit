#!/usr/bin/env python3
"""T09: automatic brain recall.

Verifies that the router hook injects the top project-brain hits on every
prompt and that the recall engine honours limit, budget, status and privacy.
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
RECALL = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-recall.py"
ROUTER_HOOK = ROOT_DIR / "tools" / "router-hook.py"

RECORD = """---
id: knowledge-marker-file
type: concept
title: Marker-Datei im Build-Ordner
summary: Die Marker-Datei markiert fertige Builds und wird beim Deploy kopiert.
status: active
updated_at: "2026-12-12T10:00:00+01:00"
sources: [source-marker]
related: []
tags: [marker, build, deploy]
aliases: [Buildmarker, Fertigstempel]
privacy: private
claims:
  - text: "Die Marker-Datei wird beim Deploy kopiert."
    confidence: high
    evidence: [source-marker]
"""

ARCHIVED = """---
id: knowledge-old-marker
type: concept
title: Alter Marker
summary: Veralteter Marker im Build-Ordner.
status: archived
updated_at: "2026-01-01T00:00:00+01:00"
sources: [source-marker]
related: []
tags: [marker]
aliases: []
privacy: private
archive_reason: "abgeloest"
claims:
  - text: "Alt."
    confidence: low
    evidence: [source-marker]
"""

RESTRICTED = """---
id: knowledge-secret-marker
type: concept
title: Marker mit Geheimnis
summary: Nicht injizieren.
status: active
updated_at: "2026-12-12T10:00:00+01:00"
sources: [source-marker]
related: []
tags: [marker]
aliases: []
privacy: restricted
claims:
  - text: "Geheim."
    confidence: low
    evidence: [source-marker]
"""


def make_project(tmpdir: Path) -> Path:
    """Create a project with a brain that carries one searchable record."""
    brain = tmpdir / ".projekt-brain"
    shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
    (brain / "knowledge" / "k-marker.yaml").write_text(RECORD, encoding="utf-8")
    (brain / "knowledge" / "k-old.yaml").write_text(ARCHIVED, encoding="utf-8")
    (brain / "knowledge" / "k-secret.yaml").write_text(RESTRICTED, encoding="utf-8")
    return brain


def run_recall(brain: Path, query: str, *args, timeout: int = 30) -> tuple:
    cmd = [sys.executable, str(RECALL), query, "--brain-root", str(brain)] + list(args)
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def run_hook(project: Path, prompt: str, env_extra=None, timeout: int = 40) -> tuple:
    payload = {
        "hook_event_name": "UserPromptSubmit",
        "session_id": "t09-session",
        "cwd": str(project),
        "project_root": str(project),
        "prompt": prompt,
    }
    env = {
        **os.environ,
        "MINIMAX_HOOKS_DATA": tempfile.mkdtemp(prefix="t09-hooks-"),
        "BRAIN_RECALL": "1",
    }
    env.update(env_extra or {})
    try:
        done = subprocess.run(
            [sys.executable, str(ROUTER_HOOK)],
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True, timeout=timeout, cwd=str(project), env=env,
        )
        return (done.returncode,
                done.stdout.decode("utf-8", "replace"),
                done.stderr.decode("utf-8", "replace"))
    except Exception as exc:
        return 1, "", str(exc)


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not RECALL.is_file():
        errors.append("brain-recall.py not found in template")
        skipped = 6
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmpdir = Path(tempfile.mkdtemp(prefix="t09-recall-"))
    try:
        brain = make_project(tmpdir)

        # --- 1: the engine finds a record by tag/alias/title ---
        rc, out, err = run_recall(brain, "marker build")
        if rc == 0 and "knowledge-marker-file" in out:
            passed += 1
            print("  [PASS] recall finds record by tag/title")
        else:
            failed += 1
            errors.append("recall did not find the record (rc=" + str(rc) + ": " + err[:80] + ")")
            print("  [FAIL] " + errors[-1])

        # --- 2: an exact alias names the record and ranks first ---
        rc, out, _ = run_recall(brain, "fertigstempel", "--json")
        first = {}
        if rc == 0 and out.strip():
            try:
                first = json.loads(out)[0]
            except Exception:
                first = {}
        if first.get("id") == "knowledge-marker-file" and int(first.get("score", 0)) >= 100:
            passed += 1
            print("  [PASS] exact alias ranks first (score >= 100)")
        else:
            failed += 1
            errors.append("alias hit missing or not ranked first: " + str(first.get("id")))
            print("  [FAIL] " + errors[-1])

        # --- 3: archived and restricted are not injected ---
        rc, out, _ = run_recall(brain, "marker alter", "--limit", "10")
        if rc == 0 and "knowledge-old-marker" not in out and "knowledge-secret-marker" not in out:
            passed += 1
            print("  [PASS] archived and restricted excluded")
        else:
            failed += 1
            errors.append("archived or restricted record was injected")
            print("  [FAIL] " + errors[-1])

        # --- 4: limit is honoured ---
        rc, out, _ = run_recall(brain, "marker", "--limit", "1", "--json")
        if rc == 0 and out.count('"id"') == 1:
            passed += 1
            print("  [PASS] limit=1 returns exactly one hit")
        else:
            failed += 1
            errors.append("limit not honoured")
            print("  [FAIL] " + errors[-1])

        # --- 5: router hook injects the block on every prompt ---
        rc, out, err = run_hook(tmpdir, "Wie funktioniert der Marker im Build?")
        if rc == 0 and "[BRAIN-RECALL]" in out and "knowledge-marker-file" in out:
            passed += 1
            print("  [PASS] router-hook injects [BRAIN-RECALL]")
        else:
            failed += 1
            errors.append("no injection (rc=" + str(rc) + ", err=" + err[:100] + ")")
            print("  [FAIL] " + errors[-1])

        # --- 6: BRAIN_RECALL=0 disables the injection ---
        rc, out, _ = run_hook(tmpdir, "Wie funktioniert der Marker im Build?",
                              env_extra={"BRAIN_RECALL": "0"})
        if rc == 0 and "[BRAIN-RECALL]" not in out:
            passed += 1
            print("  [PASS] BRAIN_RECALL=0 disables injection")
        else:
            failed += 1
            errors.append("BRAIN_RECALL=0 did not disable injection")
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
