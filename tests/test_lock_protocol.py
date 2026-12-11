#!/usr/bin/env python3
"""T03: Lock protocol tests.

Verifies the write-lock mechanism:
- Lock is detected and reported by brain-lock.py
- Lock cannot be released without matching --confirm value
- Lock is released by brain-lock.py --force --confirm <actor>
- Foreign lock is not released by a different actor
"""
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "brain-template"
BRAIN_LOCK = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-lock.py"


def run_lock(brain_root: Path, *args, timeout: int = 15) -> tuple:
    """Run brain-lock.py, return (rc, stdout, stderr)."""
    try:
        done = subprocess.run(
            [sys.executable, str(BRAIN_LOCK), "--brain-root", str(brain_root)] + list(args),
            capture_output=True, text=True, timeout=timeout,
        )
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def make_locked_brain(tmpdir: Path, owner: str = "test-agent") -> Path:
    """Create a brain with an active write lock, return the .write-lock path."""
    lock_dir = tmpdir / ".write-lock"
    lock_dir.mkdir(parents=True, exist_ok=True)
    owner_yaml = lock_dir / "owner.yaml"
    owner_yaml.write_text(
        f"actor: {owner}\ntimestamp: '2026-01-01T00:00:00Z'\npurpose: test\n",
        encoding="utf-8",
    )
    return lock_dir


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    tmpdir = Path(tempfile.mkdtemp(prefix="mcode-lock-test-"))
    try:
        # Copy a minimal brain structure
        brain_src = TEMPLATE_DIR / ".projekt-brain"
        brain_dst = tmpdir / ".projekt-brain"
        shutil.copytree(str(brain_src), str(brain_dst))

        # --- Test 1: No lock present ---
        rc, out, _ = run_lock(brain_dst)
        if rc == 0 and "LOCK: none" in out:
            passed += 1
            print("  [PASS] no lock detected: 'LOCK: none'")
        else:
            failed += 1
            errors.append(f"T03: no-lock check failed rc={rc} out={out[:80]}")
            print(f"  [FAIL] no lock: rc={rc} out={out[:80]}")

        # --- Test 2: Lock present ---
        make_locked_brain(brain_dst, "test-agent")
        rc, out, _ = run_lock(brain_dst)
        if rc == 0 and "LOCK: present" in out and "test-agent" in out:
            passed += 1
            print("  [PASS] lock detected: 'LOCK: present', owner=test-agent")
        else:
            failed += 1
            errors.append(f"T03: lock-detect failed rc={rc} out={out[:80]}")
            print(f"  [FAIL] lock detect: rc={rc} out={out[:80]}")

        # --- Test 3: --force without --confirm (must fail, rc=2) ---
        rc, out, _ = run_lock(brain_dst, "--force")
        lock_dir = brain_dst / ".write-lock"
        if rc == 2 and lock_dir.is_dir():
            passed += 1
            print("  [PASS] --force without --confirm rejected (rc=2, lock intact)")
        else:
            failed += 1
            errors.append(f"T03: --force no-confirm should reject rc={rc}")
            print(f"  [FAIL] --force no-confirm: rc={rc}")

        # --- Test 4: --force with wrong --confirm (must fail) ---
        rc, out, err = run_lock(brain_dst, "--force", "--confirm", "wrong-owner")
        lock_still_there = (brain_dst / ".write-lock" / "owner.yaml").exists()
        if rc == 2 and lock_still_there:
            passed += 1
            print("  [PASS] wrong --confirm rejected (rc=2, lock intact)")
        else:
            failed += 1
            errors.append(f"T03: wrong confirm should fail rc={rc} lock_intact={lock_still_there}")
            print(f"  [FAIL] wrong confirm: rc={rc}")

        # --- Test 5: --force with correct --confirm (must release) ---
        rc, out, err = run_lock(brain_dst, "--force", "--confirm", "test-agent")
        lock_gone = not (brain_dst / ".write-lock" / "owner.yaml").exists()
        if rc == 0 and lock_gone:
            passed += 1
            print("  [PASS] correct --confirm released lock (rc=0, lock removed)")
        else:
            failed += 1
            errors.append(f"T03: correct confirm should release rc={rc} lock_gone={lock_gone}")
            print(f"  [FAIL] correct confirm: rc={rc}")
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
