#!/usr/bin/env python3
"""T16: upgrade path - an old brain reaches FULL PASS after the documented migration.

The fixture is a pre-upgrade brain: no core block, index without title mirrors,
claims without locators, a web source without a trust level. The migration is a
dry run by default; --apply makes it pass without losing a single record.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
MIGRATE = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-migrate.py"

LEGACY_KNOWLEDGE = """---
id: knowledge-legacy-deploy
type: pattern
title: "Legacy: Deploy ueber Skript"
summary: "Altes Wissen ohne Fundstelle."
status: active
updated_at: "2026-11-01T00:00:00+01:00"
sources: [source-legacy-chat]
related: []
tags: [deploy]
privacy: private
claims:
  - text: "Das Deploy laeuft ueber ein Skript."
    confidence: medium
    evidence: [source-legacy-chat]
"""

LEGACY_SOURCE = """---
id: source-legacy-chat
type: conversation
title: "Legacy-Chat"
uri: "chat:legacy-session"
status: processed
captured_at: "2026-11-01T00:00:00+01:00"
capture:
  kind: user_statement
  snapshot_path: null
  completeness: full
  notes: "Alte Quelle."
privacy: private
"""

LEGACY_WEB = """---
id: source-legacy-web
type: article
title: "Legacy-Web"
uri: "https://example.org/legacy"
status: processed
captured_at: "2026-11-01T00:00:00+01:00"
capture:
  kind: reference
  snapshot_path: null
  completeness: partial
  notes: "Alte Web-Quelle ohne Vertrauensstufe."
privacy: private
"""

LEGACY_INDEX = """---
format: project-brain-index
version: '0.2'
knowledge:
  - id: knowledge-legacy-deploy
    path: "knowledge/patterns/legacy-deploy.yaml"
sources:
  - id: source-legacy-chat
    path: "sources/records/legacy-chat.yaml"
  - id: source-legacy-web
    path: "sources/records/legacy-web.yaml"
"""

LEGACY_LOG = """---
version: 1
events:
  - id: evt_0001
    timestamp: "2026-11-01T00:00:00+01:00"
    action: ingest
    actor: "legacy"
    knowledge_refs: [knowledge-legacy-deploy]
    source_refs: [source-legacy-chat]
"""


def build_legacy(tmp: Path) -> Path:
    brain = tmp / ".projekt-brain"
    shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
    (brain / "knowledge" / "patterns").mkdir(parents=True, exist_ok=True)
    (brain / "knowledge" / "patterns" / "legacy-deploy.yaml").write_text(
        LEGACY_KNOWLEDGE, encoding="utf-8")
    (brain / "sources" / "records" / "legacy-chat.yaml").write_text(
        LEGACY_SOURCE, encoding="utf-8")
    (brain / "sources" / "records" / "legacy-web.yaml").write_text(LEGACY_WEB, encoding="utf-8")
    (brain / "index.yaml").write_text(LEGACY_INDEX, encoding="utf-8")
    (brain / "log.yaml").write_text(LEGACY_LOG, encoding="utf-8")
    # pre-upgrade state: no core block
    text = (brain / "brain.yaml").read_text(encoding="utf-8")
    marker = "# >>> core"
    if marker in text:
        head, tail = text.split(marker, 1)
        end = tail.find("# <<< core")
        text = head.rstrip("\n") + "\n" + (tail[end + len("# <<< core"):].lstrip("\n") if end >= 0 else "")
        (brain / "brain.yaml").write_text(text, encoding="utf-8", newline="")
    return brain


def run_migrate(project: Path, *args) -> tuple:
    done = subprocess.run([sys.executable, str(MIGRATE), "--project-root", str(project), *args],
                          capture_output=True, text=True, timeout=120)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def run_validate(brain: Path) -> tuple:
    done = subprocess.run([sys.executable, str(brain / "tools" / "brain-validate.py"),
                           "--brain-root", str(brain)], capture_output=True, text=True, timeout=120)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def record_ids(brain: Path) -> set:
    ids = set()
    for path in list((brain / "knowledge").rglob("*.yaml")) + \
            list((brain / "sources" / "records").rglob("*.yaml")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("id:"):
                ids.add(line.split(":", 1)[1].strip())
                break
    return ids


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not MIGRATE.is_file():
        errors.append("brain-migrate.py not found")
        skipped = 4
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmp = Path(tempfile.mkdtemp(prefix="t16-migrate-"))
    try:
        project = tmp / "legacy-project"
        project.mkdir()
        brain = build_legacy(project)
        before_ids = record_ids(brain)

        # --- 1: the old brain fails the sharpened contract ---
        rc, out = run_validate(brain)
        if rc == 1 and "RESULT: FAIL" in out:
            passed += 1
            print("  [PASS] legacy brain fails the current contract (as expected)")
        else:
            failed += 1
            errors.append("legacy brain unexpectedly passed")
            print("  [FAIL] " + errors[-1])

        # --- 2: dry run reports changes and writes nothing ---
        snapshot = (brain / "index.yaml").read_text(encoding="utf-8")
        rc, out = run_migrate(project)
        dry_ok = rc == 0 and "dry run" in out and (brain / "index.yaml").read_text(
            encoding="utf-8") == snapshot
        if dry_ok:
            passed += 1
            print("  [PASS] dry run reports without writing")
        else:
            failed += 1
            errors.append("dry run modified files or failed")
            print("  [FAIL] " + errors[-1])

        # --- 3: --apply reaches FULL PASS ---
        rc, out = run_migrate(project, "--apply")
        rc_v, out_v = run_validate(brain)
        if rc == 0 and rc_v == 0 and "FULL PASS" in out_v:
            passed += 1
            print("  [PASS] migration reaches FULL PASS")
        else:
            failed += 1
            errors.append("migration did not reach FULL PASS: " + out_v[-200:])
            print("  [FAIL] " + errors[-1])

        # --- 4: no record lost, ids unchanged ---
        after_ids = record_ids(brain)
        if after_ids == before_ids and len(after_ids) >= 3:
            passed += 1
            print("  [PASS] no record lost (" + str(len(after_ids)) + " ids unchanged)")
        else:
            failed += 1
            errors.append("ids changed: " + str(before_ids ^ after_ids))
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)

    return passed, failed, skipped, errors
