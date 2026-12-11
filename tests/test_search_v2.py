#!/usr/bin/env python3
"""T11: index-first weighted search.

Verifies weighting (id/alias/tag/title/summary), the index-first record set,
JSON output and the optional semantic reporting.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
SEARCH = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-search.py"


def record(ident, title, summary, tags, aliases, status="active"):
    return f"""---
id: {ident}
type: concept
title: "{title}"
summary: "{summary}"
status: {status}
updated_at: "2026-12-12T10:00:00+01:00"
sources: [source-wp15-systemfix]
related: []
tags: [{", ".join(tags)}]
aliases: [{", ".join(aliases)}]
privacy: private
claims:
  - text: "Aussage zu {ident}."
    confidence: low
    evidence: [source-wp15-systemfix]
"""


def run_search(brain: Path, *args, timeout: int = 30) -> tuple:
    cmd = [sys.executable, str(SEARCH), *args, "--brain-root", str(brain)]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              cwd=str(brain.parent))
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def add_index(brain: Path, ident: str, rel: str) -> None:
    import yaml

    path = brain / "index.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data.setdefault("knowledge", []).append({"id": ident, "path": rel})
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not SEARCH.is_file():
        errors.append("brain-search.py not found")
        skipped = 6
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmpdir = Path(tempfile.mkdtemp(prefix="t11-search-"))
    try:
        brain = tmpdir / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
        # tag hit vs summary hit on the same query term
        (brain / "knowledge" / "patterns" / "k-tag.yaml").write_text(
            record("knowledge-tag-hit", "Allgemeines Thema", "Ohne den Begriff.",
                   ["lokomotiv"], []), encoding="utf-8")
        (brain / "knowledge" / "patterns" / "k-text.yaml").write_text(
            record("knowledge-text-hit", "Lokomotiv im Nebensatz", "Der Text erwaehnt sie nur.",
                   ["nebensache"], []), encoding="utf-8")
        add_index(brain, "knowledge-tag-hit", "knowledge/patterns/k-tag.yaml")
        add_index(brain, "knowledge-text-hit", "knowledge/patterns/k-text.yaml")

        # --- 1: tag hit outranks summary hit ---
        rc, out, _ = run_search(brain, "lokomotiv", "--json")
        order = []
        if rc == 0:
            hits = json.loads(out)["hits"]
            order = [hit["id"] for hit in hits]
        if rc == 0 and order[:2] == ["knowledge-tag-hit", "knowledge-text-hit"]:
            passed += 1
            print("  [PASS] tag hit outranks summary hit")
        else:
            failed += 1
            errors.append("weighting wrong: " + str(order))
            print("  [FAIL] " + errors[-1])

        # --- 2: alias is weighted (score 5 for an alias-only hit) ---
        (brain / "knowledge" / "patterns" / "k-alias.yaml").write_text(
            record("knowledge-alias-hit", "Voellig anderes", "Nichts passendes.",
                   ["sonstiges"], ["Dampfross"]), encoding="utf-8")
        add_index(brain, "knowledge-alias-hit", "knowledge/patterns/k-alias.yaml")
        rc, out, _ = run_search(brain, "dampfross", "--json")
        score = None
        if rc == 0:
            hits = json.loads(out)["hits"]
            score = hits[0]["score"] if hits else None
        if rc == 0 and score == 5:
            passed += 1
            print("  [PASS] alias hit scores 5")
        else:
            failed += 1
            errors.append("alias score wrong: " + str(score))
            print("  [FAIL] " + errors[-1])

        # --- 3: index-first - an unindexed record is not searched ---
        (brain / "knowledge" / "patterns" / "k-ghost.yaml").write_text(
            record("knowledge-ghost", "Geistereintrag", "Steht nicht im Index.",
                   ["lokomotiv"], []), encoding="utf-8")
        rc, out, _ = run_search(brain, "geistereintrag", "--json")
        ids = [hit["id"] for hit in json.loads(out)["hits"]] if rc == 0 else ["?"]
        if rc == 0 and "knowledge-ghost" not in ids:
            passed += 1
            print("  [PASS] unindexed record is not searched (index-first)")
        else:
            failed += 1
            errors.append("unindexed record was searched")
            print("  [FAIL] " + errors[-1])

        # --- 4: --json reports the index size and mode ---
        rc, out, _ = run_search(brain, "lokomotiv", "--json")
        payload = json.loads(out) if rc == 0 else {}
        if rc == 0 and payload.get("indexed", 0) >= 2 and "index-first" in payload.get("mode", ""):
            passed += 1
            print("  [PASS] JSON reports index size and mode")
        else:
            failed += 1
            errors.append("JSON payload incomplete")
            print("  [FAIL] " + errors[-1])

        # --- 5: --semantic reports the optional extension, never fails ---
        rc, out, _ = run_search(brain, "lokomotiv", "--semantic")
        if rc == 0 and "semantic" in out:
            passed += 1
            print("  [PASS] --semantic reports optional status")
        else:
            failed += 1
            errors.append("--semantic did not report")
            print("  [FAIL] " + errors[-1])

        # --- 6: a standing lock does not block reads, it warns ---
        (brain / ".write-lock").mkdir(exist_ok=True)
        rc, out, _ = run_search(brain, "lokomotiv")
        if rc == 0 and "write lock is active" in out and "knowledge-tag-hit" in out:
            passed += 1
            print("  [PASS] active lock warns but still answers the search")
        else:
            failed += 1
            errors.append("lock handling wrong (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
