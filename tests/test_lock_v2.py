#!/usr/bin/env python3
"""T15: atomic lock with parallel-session guard and validated release.

Verifies: acquire writes owner in one step, a second session is refused,
release validates first (FAIL keeps the lock = re-work), release after FULL PASS,
recover needs the exact owner, and --force no longer exists.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
LOCK = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-lock.py"


def run_lock(brain: Path, *args, timeout: int = 60) -> tuple:
    cmd = [sys.executable, str(LOCK), "--brain-root", str(brain), *args]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except Exception as exc:
        return 1, str(exc)


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not LOCK.is_file():
        errors.append("brain-lock.py not found")
        skipped = 8
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmpdir = Path(tempfile.mkdtemp(prefix="t15-lock-"))
    try:
        brain = tmpdir / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
        lock_dir = brain / ".write-lock"

        # --- 1: acquire is atomic (owner written with the directory) ---
        rc, out = run_lock(brain, "acquire", "--session", "sess-a", "--task", "t15")
        owner = lock_dir / "owner.yaml"
        if rc == 0 and owner.is_file() and "sess-a" in owner.read_text(encoding="utf-8"):
            passed += 1
            print("  [PASS] acquire writes owner in one step")
        else:
            failed += 1
            errors.append("acquire incomplete (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 2: a second session is refused and does not take over ---
        rc, out = run_lock(brain, "acquire", "--session", "sess-b")
        if rc == 3 and "sess-a" in owner.read_text(encoding="utf-8"):
            passed += 1
            print("  [PASS] parallel session refused (rc=3)")
        else:
            failed += 1
            errors.append("parallel session not refused (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 3: the holder may re-acquire (idempotent) ---
        rc, out = run_lock(brain, "acquire", "--session", "sess-a")
        if rc == 0 and "already held" in out:
            passed += 1
            print("  [PASS] re-acquire by the holder is idempotent")
        else:
            failed += 1
            errors.append("re-acquire not idempotent (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 4: release validates first; a broken record keeps the lock ---
        broken = brain / "knowledge" / "patterns" / "t15-broken.yaml"
        broken.write_text(
            "---\nid: knowledge-t15-broken\ntype: concept\ntitle: \"Kaputt\"\n"
            "summary: \"Ohne Quelle.\"\nstatus: active\nupdated_at: \"2026-12-12T10:00:00+01:00\"\n"
            "sources: []\nrelated: []\ntags: [x]\nprivacy: private\nclaims:\n"
            "  - text: \"Aussage.\"\n    confidence: low\n    evidence: []\n",
            encoding="utf-8")
        import yaml

        index_path = brain / "index.yaml"
        data = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
        data.setdefault("knowledge", []).append(
            {"id": "knowledge-t15-broken", "path": "knowledge/patterns/t15-broken.yaml"})
        index_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                              encoding="utf-8")
        rc, out = run_lock(brain, "release", "--session", "sess-a")
        if rc == 2 and "RE-WORK" in out and lock_dir.is_dir():
            passed += 1
            print("  [PASS] release refused on FAIL, lock intact (re-work)")
        else:
            failed += 1
            errors.append("release did not enforce validation (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 5: release after FULL PASS ---
        broken.unlink()
        data = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
        data["knowledge"] = [entry for entry in data.get("knowledge", [])
                             if entry.get("id") != "knowledge-t15-broken"]
        index_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                              encoding="utf-8")
        rc, out = run_lock(brain, "release", "--session", "sess-a")
        if rc == 0 and not lock_dir.exists() and "FULL PASS" in out:
            passed += 1
            print("  [PASS] release after FULL PASS removes the lock")
        else:
            failed += 1
            errors.append("release after PASS failed (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 6: recover needs the exact owner ---
        lock_dir.mkdir()
        (lock_dir / "owner.yaml").write_text("session: sess-stuck\nactor: sess-stuck\n",
                                             encoding="utf-8")
        rc, out = run_lock(brain, "recover", "--confirm", "wrong-owner")
        if rc == 2 and lock_dir.is_dir():
            passed += 1
            print("  [PASS] wrong recover confirmation refused")
        else:
            failed += 1
            errors.append("wrong confirmation accepted (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 7: recover with the owner releases and logs inside events ---
        log_before = (brain / "log.yaml").read_text(encoding="utf-8")
        rc, out = run_lock(brain, "recover", "--confirm", "sess-stuck", "--reason", "T15")
        log_after = (brain / "log.yaml").read_text(encoding="utf-8")
        try:
            parsed = yaml.safe_load(log_after)
            events = parsed.get("events")
        except Exception:
            events = None
        if (rc == 0 and not lock_dir.exists() and isinstance(events, list)
                and len(events) == len(yaml.safe_load(log_before).get("events") or []) + 1):
            passed += 1
            print("  [PASS] recover releases and appends a log event inside events")
        else:
            failed += 1
            errors.append("recover did not log inside events (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])

        # --- 8: --force is refused with guidance ---
        rc, out = run_lock(brain, "--force", "--confirm", "sess-stuck")
        if rc == 2 and "removed" in out:
            passed += 1
            print("  [PASS] --force refused (replaced by recover)")
        else:
            failed += 1
            errors.append("--force still accepted (rc=" + str(rc) + ")")
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
