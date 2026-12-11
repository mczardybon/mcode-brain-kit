#!/usr/bin/env python3
"""T01: Template integrity check.

Verifies that all files listed in manifest.json exist in the brain-template
directory and that no forbidden files (.pyc, .log, .backup-*) are present.
"""
import json
import os
import sys
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "brain-template"
MANIFEST = TEMPLATE_DIR / "manifest.json"

# Paths to ignore when checking for forbidden files
SKIP_PARTS = ("__pycache__", "node_modules", ".git")


def check_file_exists(rel_path: str) -> str:
    """Return '' if file exists, else error message."""
    full = TEMPLATE_DIR / rel_path
    if full.is_file():
        return ""
    return f"missing file: {rel_path}"


def _skip(path: Path) -> bool:
    """Return True if this path should be excluded from forbidden-file check."""
    return any(part in SKIP_PARTS for part in path.parts)


def check_no_forbidden() -> list:
    """Find forbidden files in the template, excluding allowed build dirs."""
    forbidden_patterns = ("*.pyc", "*.log", "*.log.*", "*.backup-*", "*.bak-*")
    found = []
    for pattern in forbidden_patterns:
        for f in TEMPLATE_DIR.rglob(pattern):
            if f.is_file() and not _skip(f):
                found.append(str(f.relative_to(TEMPLATE_DIR)))
    return found


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not MANIFEST.is_file():
        errors.append("manifest.json not found in brain-template")
        failed = 1
        return passed, failed, skipped, errors

    with open(MANIFEST, encoding="utf-8") as fh:
        manifest = json.load(fh)

    # manifest can use either "entries" or "files"
    entries = manifest.get("entries", manifest.get("files", []))
    print(f"  manifest lists {len(entries)} files")

    for entry in entries:
        if isinstance(entry, dict):
            rel = entry.get("path", "")
        else:
            rel = str(entry)
        if not rel:
            continue
        err = check_file_exists(rel)
        if err:
            errors.append(err)
            failed += 1
        else:
            passed += 1

    forbidden = check_no_forbidden()
    if forbidden:
        errors.append(f"forbidden files present: {forbidden[:5]}")
        failed += 1
    else:
        passed += 1
        print("  no forbidden files (.pyc/.log/.backup) in template")

    return passed, failed, skipped, errors
