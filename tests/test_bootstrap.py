#!/usr/bin/env python3
"""T02: Bootstrap & Preflight tests.

Verifies that brain-bootstrap.py reports READY, brain-preflight.py passes
in both fast and deep modes, and brain_preflight_bundle.py returns valid JSON.
"""
import json
import os
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "brain-template"
PREFLIGHT = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-preflight.py"
BOOTSTRAP = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-bootstrap.py"
BUNDLE = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain_preflight_bundle.py"


def run_script(script: Path, *args, timeout: int = 30) -> tuple:
    """Run a Python script, return (returncode, stdout, stderr)."""
    try:
        done = subprocess.run(
            [sys.executable, str(script)] + list(args),
            capture_output=True, text=True, timeout=timeout
        )
        return done.returncode, done.stdout or "", done.stderr or ""
    except subprocess.TimeoutExpired:
        return 1, "", f"timeout after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def test_bootstrap() -> tuple:
    """Check that brain-bootstrap.py reports READY."""
    rc, out, err = run_script(BOOTSTRAP)
    combined = out + err
    if "READY" in combined:
        return True, f"bootstrap reports READY ({combined.strip()[-60:]})"
    if rc != 0:
        return False, f"bootstrap failed (rc={rc}): {err[:100]}"
    return False, f"bootstrap did not report READY: {combined[:100]}"


def test_preflight_fast(project_root: str) -> tuple:
    """Check that brain-preflight.py --fast passes."""
    rc, out, err = run_script(PREFLIGHT, "--project-root", project_root, "--fast")
    if rc == 0 and "PREFLIGHT: PASS" in out:
        return True, "preflight --fast: PASS"
    return False, f"preflight --fast failed (rc={rc}): {(out + err)[:120]}"


def test_preflight_deep(project_root: str) -> tuple:
    """Check that brain-preflight.py --deep passes."""
    rc, out, err = run_script(PREFLIGHT, "--project-root", project_root, "--deep")
    if rc == 0 and "PREFLIGHT: PASS" in out:
        return True, "preflight --deep: PASS"
    return False, f"preflight --deep failed (rc={rc}): {(out + err)[:120]}"


def test_preflight_bundle(project_root: str) -> tuple:
    """Check that brain_preflight_bundle.py returns valid JSON with preflight_ok."""
    rc, out, err = run_script(
        BUNDLE, "--project-root", project_root, "--session-id", "test-session"
    )
    if rc != 0:
        return False, f"bundle failed (rc={rc}): {(out + err)[:100]}"
    try:
        data = json.loads(out.strip())
    except json.JSONDecodeError as exc:
        return False, f"bundle output not valid JSON: {exc}; first 80 chars: {out[:80]}"
    if data.get("preflight_ok"):
        return True, f"bundle: preflight_ok=True, token={str(data.get('token', ''))[:30]}..."
    return False, f"bundle: preflight_ok={data.get('preflight_ok')}"


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    # Test bootstrap
    ok, msg = test_bootstrap()
    if ok:
        passed += 1
        print(f"  [PASS] {msg}")
    else:
        failed += 1
        errors.append(msg)
        print(f"  [FAIL] {msg}")

    # Create a temp project dir with the brain copied in for preflight tests
    tmpdir = tempfile.mkdtemp(prefix="mcode-test-")
    try:
        brain_src = TEMPLATE_DIR / ".projekt-brain"
        brain_dst = Path(tmpdir) / ".projekt-brain"
        if brain_src.is_dir():
            shutil.copytree(str(brain_src), str(brain_dst))

        ok, msg = test_preflight_fast(tmpdir)
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")

        ok, msg = test_preflight_deep(tmpdir)
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")

        ok, msg = test_preflight_bundle(tmpdir)
        if ok:
            passed += 1
            print(f"  [PASS] {msg}")
        else:
            failed += 1
            errors.append(msg)
            print(f"  [FAIL] {msg}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    return passed, failed, skipped, errors
