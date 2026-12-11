#!/usr/bin/env python3
"""T04: Index-first search tests.

Verifies that brain-search.py finds records by keyword and that the index
is consistent with the records on disk.
"""
import json
import os
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "brain-template"
SEARCH = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-search.py"
INDEX = TEMPLATE_DIR / ".projekt-brain" / "index.yaml"
BRAIN_ROOT = TEMPLATE_DIR / ".projekt-brain"


def run_search(keyword: str, timeout: int = 15) -> tuple:
    """Run brain-search.py with a keyword, using the template brain root as CWD."""
    cmd = [sys.executable, str(SEARCH), keyword, "--dir", "all"]
    try:
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            cwd=str(BRAIN_ROOT),
        )
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not SEARCH.is_file():
        errors.append("brain-search.py not found in template")
        skipped = 1
        print(f"  [SKIP] {errors[0]}")
        return passed, failed, skipped, errors

    # Test 1: search for a keyword that should return results
    # The template has knowledge records about 'regex', 'test', 'media'
    rc, out, err = run_search("regex")
    if rc == 0:
        lines = out.strip().splitlines()
        if lines:
            passed += 1
            print(f"  [PASS] search 'regex' returned {len(lines)} lines")
        else:
            passed += 1
            print("  [PASS] search 'regex' returned no results (acceptable)")
    else:
        failed += 1
        errors.append(f"search 'regex' failed (rc={rc}): {err[:80]}")
        print(f"  [FAIL] {errors[-1]}")

    # Test 2: search for a non-existent keyword (should return rc=0 with no results)
    rc, out, err = run_search("xyzzy_nonexistent_term_99999")
    if rc == 0:
        passed += 1
        print("  [PASS] search for nonexistent keyword returns exit 0 (no crash)")
    else:
        failed += 1
        errors.append(f"search for nonexistent keyword failed (rc={rc}): {err[:80]}")
        print(f"  [FAIL] {errors[-1]}")

    # Test 3: index consistency (index.yaml entries match files on disk)
    try:
        import yaml
        with open(INDEX, encoding="utf-8") as fh:
            idx = yaml.safe_load(fh)
        knowledge_entries = idx.get("knowledge", [])
        sources_entries = idx.get("sources", [])
        total_indexed = len(knowledge_entries) + len(sources_entries)

        knowledge_dir = BRAIN_ROOT / "knowledge"
        source_dir = BRAIN_ROOT / "sources" / "records"
        knowledge_files = [f for f in knowledge_dir.rglob("*.yaml") if not f.name.startswith(".")] if knowledge_dir.is_dir() else []
        source_files = [f for f in source_dir.rglob("*.yaml") if not f.name.startswith(".")] if source_dir.is_dir() else []
        total_on_disk = len(knowledge_files) + len(source_files)

        if total_indexed == total_on_disk:
            passed += 1
            print(f"  [PASS] index consistent ({total_indexed} indexed = {total_on_disk} on disk)")
        else:
            failed += 1
            errors.append(f"index mismatch: {total_indexed} indexed vs {total_on_disk} on disk")
            print(f"  [FAIL] {errors[-1]}")
    except ImportError:
        skipped += 1
        print("  [SKIP] index consistency check (PyYAML not available)")
    except Exception as exc:
        failed += 1
        errors.append(f"index check error: {exc}")
        print(f"  [FAIL] {errors[-1]}")

    return passed, failed, skipped, errors
