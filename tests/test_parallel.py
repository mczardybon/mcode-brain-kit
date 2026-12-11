#!/usr/bin/env python3
"""T17: parallel writers - 50 rounds x 4 processes without corruption or a stuck lock.

Every round writes one record through the documented lock path and logs a JSON
line. The test fails when a worker times out, a release is blocked (the brain
became invalid), a lock is left behind or the validator does not pass.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
WORKER = Path(__file__).resolve().parent / "parallel_worker.py"
ROUNDS = 50
PROCS = 4


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not WORKER.is_file():
        errors.append("parallel_worker.py missing")
        skipped = 5
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmp = Path(tempfile.mkdtemp(prefix="t17-parallel-"))
    try:
        brain = tmp / "project" / ".projekt-brain"
        brain.parent.mkdir(parents=True)
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))
        log_path = tmp / "rounds.jsonl"

        procs = [subprocess.Popen(
            [sys.executable, str(WORKER), str(brain), "w" + str(i), str(ROUNDS), str(log_path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(PROCS)]
        outs = [proc.communicate(timeout=3000) for proc in procs]
        codes = [proc.returncode for proc in procs]

        # --- 1: every worker finished its rounds ---
        if all(code == 0 for code in codes):
            passed += 1
            print("  [PASS] all " + str(PROCS) + " workers finished " + str(ROUNDS) + " rounds")
        else:
            failed += 1
            detail = [line for _out, err in outs for line in (err or "").splitlines()[:2]]
            errors.append("worker rc=" + str(codes) + " " + " ".join(detail)[:200])
            print("  [FAIL] " + errors[-1])

        # --- 2: 200 successful write rounds were logged ---
        entries = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()
                   if line.strip()]
        ok_rounds = [entry for entry in entries if entry.get("event") == "ok"]
        if len(ok_rounds) == ROUNDS * PROCS:
            passed += 1
            print("  [PASS] " + str(len(ok_rounds)) + " write rounds logged")
        else:
            failed += 1
            blocked = [entry for entry in entries if entry.get("event") != "ok"]
            errors.append("only " + str(len(ok_rounds)) + " rounds; " + str(blocked[:1])[:200])
            print("  [FAIL] " + errors[-1])

        # --- 3: no lock left behind ---
        lock_dir = brain / ".write-lock"
        if not lock_dir.exists():
            passed += 1
            print("  [PASS] no lock left behind")
        else:
            failed += 1
            errors.append("stuck lock: " + (lock_dir / "owner.yaml").read_text(encoding="utf-8")[:80]
                          if (lock_dir / "owner.yaml").is_file() else "stuck lock without owner")
            print("  [FAIL] " + errors[-1])

        # --- 4: validator FULL PASS on the resulting brain ---
        done = subprocess.run([sys.executable, str(brain / "tools" / "brain-validate.py"),
                               "--brain-root", str(brain)], capture_output=True, text=True,
                              timeout=600)
        if "FULL PASS" in (done.stdout or ""):
            passed += 1
            print("  [PASS] validator FULL PASS after 200 writes")
        else:
            failed += 1
            issues = [line for line in (done.stdout or "").splitlines() if line.startswith("  - ")]
            errors.append("validator: " + " ".join(issues[:3])[:200])
            print("  [FAIL] " + errors[-1])

        # --- 5: every record is intact YAML with its own id ---
        import yaml

        broken = []
        seen = set()
        duplicates = []
        for path in sorted((brain / "knowledge" / "parallel").glob("*.yaml")):
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
            except Exception:
                broken.append(path.name)
                continue
            ident = (data or {}).get("id")
            if ident in seen:
                duplicates.append(ident)
            seen.add(ident)
        if not broken and not duplicates and len(seen) == ROUNDS * PROCS:
            passed += 1
            print("  [PASS] " + str(len(seen)) + " records intact, no duplicate ids")
        else:
            failed += 1
            errors.append("broken=" + str(broken[:3]) + " dup=" + str(duplicates[:3])
                          + " count=" + str(len(seen)))
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)

    return passed, failed, skipped, errors
