#!/usr/bin/env python3
"""T16: upgrade path - an old brain reaches FULL PASS after the documented migration.

The fixture is a pre-upgrade brain: no core block, index without title mirrors,
claims without locators, a web source without a trust level, and records that
carry no summary at all (some with empty claims). The migration is a dry run
by default; --apply makes it pass without losing a single record and without
touching a single existing value.

Red->green contract of the derivation step:

* a missing record-level summary is derived verbatim from the record's own
  content (chain: summary -> description -> first sentence of the text field,
  at most 300 characters -> title) and marked with summary_migrated_from;
* a missing claim text is derived from the same chain and marked with
  derived_by: migration plus migrated_from;
* claims without a locator get the cited source's uri (chat:, mavis:,
  file:, http) or the source record path;
* a record that needs a claim but has neither a source nor a title aborts
  the migration (exit 2) with nothing written;
* a dry run writes nothing; a second apply changes nothing (idempotence);
* every pre-existing value survives the migration byte for byte.
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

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

# Records without a summary: each one exercises one link of the derivation
# chain (description, first sentence of the text field, title) plus the
# mavis: locator prefix.
LEGACY_NOTE = """---
id: knowledge-legacy-note
type: pattern
title: "Legacy: Notiz ohne Summary"
description: "Diese Notiz stammt aus dem alten Chat."
status: active
updated_at: "2026-11-01T00:00:00+01:00"
sources: [source-legacy-chat]
related: []
tags: [legacy]
privacy: private
claims: []
"""

LEGACY_TEXTREC = """---
id: knowledge-legacy-text
type: pattern
title: "Legacy: Textfeld ohne Summary"
text: "Erster Satz. Zweiter Satz."
status: active
updated_at: "2026-11-01T00:00:00+01:00"
sources: [source-legacy-chat]
related: []
tags: [legacy]
privacy: private
claims: []
"""

LEGACY_TITLEONLY = """---
id: knowledge-legacy-title-only
type: pattern
title: "Nur Titel"
status: active
updated_at: "2026-11-01T00:00:00+01:00"
sources: [source-legacy-chat]
related: []
tags: [legacy]
privacy: private
claims: []
"""

LEGACY_MAVIS_SRC = """---
id: source-legacy-mavis
type: conversation
title: "Legacy-Mavis-Session"
uri: "mavis:session/mvs_test0123"
status: processed
captured_at: "2026-11-01T00:00:00+01:00"
capture:
  kind: user_statement
  snapshot_path: null
  completeness: full
  notes: "Mavis-Session-Quelle."
privacy: private
"""

LEGACY_MAVIS = """---
id: knowledge-legacy-mavis
type: pattern
title: "Legacy: Mavis-Referenz"
summary: "Zugriff ueber die Mavis-Session."
status: active
updated_at: "2026-11-01T00:00:00+01:00"
sources: [source-legacy-mavis]
related: []
tags: [legacy]
privacy: private
claims: []
"""

# No title, no source, no summary/description/text: a claim cannot be
# derived at all - the migration must abort and write nothing.
LEGACY_ORPHAN = """---
id: knowledge-legacy-orphan
type: pattern
status: active
updated_at: "2026-11-01T00:00:00+01:00"
sources: []
related: []
tags: []
privacy: private
claims: []
"""


def load_yaml(path: Path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def build_legacy(tmp: Path) -> Path:
    brain = tmp / ".projekt-brain"
    shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
    (brain / "knowledge" / "patterns").mkdir(parents=True, exist_ok=True)
    (brain / "knowledge" / "patterns" / "legacy-deploy.yaml").write_text(
        LEGACY_KNOWLEDGE, encoding="utf-8")
    for name, body in (("note.yaml", LEGACY_NOTE),
                       ("textrec.yaml", LEGACY_TEXTREC),
                       ("title-only.yaml", LEGACY_TITLEONLY),
                       ("mavis-ref.yaml", LEGACY_MAVIS)):
        (brain / "knowledge" / "patterns" / name).write_text(body, encoding="utf-8")
    (brain / "sources" / "records" / "legacy-chat.yaml").write_text(
        LEGACY_SOURCE, encoding="utf-8")
    (brain / "sources" / "records" / "legacy-web.yaml").write_text(LEGACY_WEB, encoding="utf-8")
    (brain / "sources" / "records" / "legacy-mavis.yaml").write_text(
        LEGACY_MAVIS_SRC, encoding="utf-8")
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


def record_snapshot(brain: Path) -> dict:
    """Parsed YAML of every knowledge and source record, keyed by relative path."""
    snap = {}
    for path in list((brain / "knowledge").rglob("*.yaml")) + \
            list((brain / "sources" / "records").rglob("*.yaml")):
        snap[path.relative_to(brain).as_posix()] = load_yaml(path)
    return snap


def brain_manifest(brain: Path) -> dict:
    files = {}
    for path in sorted(brain.rglob("*")):
        if path.is_file():
            files[path.relative_to(brain).as_posix()] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return files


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


def deep_diff_problems(pre: dict, post: dict) -> list:
    """Every pre-existing value must survive; only the documented additions
    are allowed on top of it."""
    allowed_top = {"summary", "summary_migrated_from", "claims"}
    allowed_source_top = allowed_top | {"trust_level"}
    allowed_claim_keys = {"text", "confidence", "basis", "evidence", "locators",
                          "derived_by", "migrated_from"}
    problems = []
    for rel, before in pre.items():
        after = post.get(rel)
        if after is None:
            problems.append("record lost: " + rel)
            continue
        allowed = allowed_source_top if rel.startswith("sources/records/") else allowed_top
        for key, value in before.items():
            if key == "claims":
                before_claims = value or []
                after_claims = after.get("claims") or []
                if len(before_claims) > len(after_claims):
                    problems.append(rel + " lost claims")
                for number, before_claim in enumerate(before_claims):
                    after_claim = after_claims[number]
                    for claim_key, claim_value in before_claim.items():
                        if after_claim.get(claim_key) != claim_value:
                            problems.append(rel + " claims[" + str(number) + "]."
                                            + claim_key + " changed")
            elif after.get(key) != value:
                problems.append(rel + " field " + key + " changed")
        for key in set(after) - set(before):
            if key not in allowed:
                problems.append(rel + " unexpected new key " + key)
        for number, before_claim in enumerate(before.get("claims") or []):
            after_claims = after.get("claims") or []
            if number >= len(after_claims):
                continue
            for claim_key in set(after_claims[number]) - set(before_claim):
                if claim_key not in allowed_claim_keys:
                    problems.append(rel + " claims[" + str(number) + "] unexpected key "
                                    + claim_key)
    return problems


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not MIGRATE.is_file():
        errors.append("brain-migrate.py not found")
        skipped = 9
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmp = Path(tempfile.mkdtemp(prefix="t16-migrate-"))
    try:
        project = tmp / "legacy-project"
        project.mkdir()
        brain = build_legacy(project)
        before_ids = record_ids(brain)
        pre = record_snapshot(brain)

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

        post = record_snapshot(brain)

        # --- 5: verbatim derivation with origin markers and mavis: locators ---
        note = post.get("knowledge/patterns/note.yaml", {})
        description = "Diese Notiz stammt aus dem alten Chat."
        note_claim = (note.get("claims") or [{}])[0]
        textrec = post.get("knowledge/patterns/textrec.yaml", {})
        titleonly = post.get("knowledge/patterns/title-only.yaml", {})
        mavis = post.get("knowledge/patterns/mavis-ref.yaml", {})
        mavis_claim = (mavis.get("claims") or [{}])[0]
        derived_ok = (
            note.get("summary") == description
            and note.get("summary_migrated_from") == "description"
            and note_claim.get("text") == description
            and note_claim.get("derived_by") == "migration"
            and note_claim.get("migrated_from") == "description"
            and note_claim.get("confidence") == "low"
            and note_claim.get("evidence") == ["source-legacy-chat"]
            and note_claim.get("locators") == [{"evidence": "source-legacy-chat",
                                                 "locator": "chat:legacy-session"}]
            and textrec.get("summary") == "Erster Satz."
            and textrec.get("summary_migrated_from") == "text"
            and (textrec.get("claims") or [{}])[0].get("text") == "Erster Satz."
            and titleonly.get("summary") == "Nur Titel"
            and titleonly.get("summary_migrated_from") == "title"
            and mavis_claim.get("locators") == [{"evidence": "source-legacy-mavis",
                                                  "locator": "mavis:session/mvs_test0123"}]
            and mavis_claim.get("text") == "Zugriff ueber die Mavis-Session."
        )
        if derived_ok:
            passed += 1
            print("  [PASS] summary and claims derived verbatim with origin markers")
        else:
            failed += 1
            errors.append("derivation wrong or unmarked: "
                          + json.dumps({k: v.get("summary")
                                        for k, v in (("note", note), ("textrec", textrec),
                                                     ("titleonly", titleonly), ("mavis", mavis))},
                                       ensure_ascii=False))
            print("  [FAIL] " + errors[-1])

        # --- 6: deep diff - original text unchanged, only documented additions ---
        problems = deep_diff_problems(pre, post)
        if not problems:
            passed += 1
            print("  [PASS] deep diff: only documented additions, no value changed")
        else:
            failed += 1
            errors.append("deep diff problems: " + "; ".join(problems[:5]))
            print("  [FAIL] " + errors[-1])

        # --- 7: idempotence - a second apply changes nothing at all ---
        first_manifest = brain_manifest(brain)
        rc_i, out_i = run_migrate(project, "--apply", "--json")
        second_report = json.loads(out_i) if rc_i == 0 else {}
        idempotent = (rc_i == 0
                      and brain_manifest(brain) == first_manifest
                      and not second_report.get("claims_derived")
                      and not second_report.get("summaries_derived")
                      and not second_report.get("index_added")
                      and not second_report.get("index_mirrored"))
        if idempotent:
            passed += 1
            print("  [PASS] second apply is a no-op (idempotent)")
        else:
            failed += 1
            errors.append("second apply changed state: " + str(
                {k: second_report.get(k) for k in ("claims_derived", "summaries_derived",
                                                    "index_added", "index_mirrored")}))
            print("  [FAIL] " + errors[-1])

        # --- 8: a dry run on a fresh copy writes nothing at all ---
        dry_project = tmp / "dry-project"
        dry_project.mkdir()
        dry_brain = build_legacy(dry_project)
        dry_before = brain_manifest(dry_brain)
        rc_d, out_d = run_migrate(dry_project)
        if rc_d == 0 and "dry run" in out_d and brain_manifest(dry_brain) == dry_before:
            passed += 1
            print("  [PASS] dry run on fresh copy writes no file")
        else:
            failed += 1
            errors.append("dry run on fresh copy wrote files or failed")
            print("  [FAIL] " + errors[-1])

        # --- 9: no source and no title -> abort, exit 2, nothing written ---
        abort_project = tmp / "abort-project"
        abort_project.mkdir()
        abort_brain = build_legacy(abort_project)
        (abort_brain / "knowledge" / "patterns" / "orphan.yaml").write_text(
            LEGACY_ORPHAN, encoding="utf-8")
        abort_before = brain_manifest(abort_brain)
        rc_a, out_a = run_migrate(abort_project)
        aborted = (rc_a == 2 and "knowledge-legacy-orphan" in out_a
                   and "abort" in out_a.lower()
                   and brain_manifest(abort_brain) == abort_before)
        if aborted:
            passed += 1
            print("  [PASS] missing source and title aborts the migration cleanly")
        else:
            failed += 1
            errors.append("abort path wrong (rc=" + str(rc_a) + "): " + out_a[-200:])
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)

    return passed, failed, skipped, errors
