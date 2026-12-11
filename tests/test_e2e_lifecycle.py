#!/usr/bin/env python3
"""T08: End-to-end lifecycle test.

Simulates the full project lifecycle:
1. Create a real project dir (NOT in temp - eligible() excludes temp paths)
2. Run brain-init.py to initialize the brain from the local template
3. Run preflight on the new brain
4. Create a knowledge record + source record
5. Run validator on the new brain
"""
import datetime
import json
import os
import subprocess
import sys
import shutil
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
LOCAL_TOOLS = ROOT_DIR / "tools"
BRAIN_INIT = LOCAL_TOOLS / "brain-init.py"

# E2E project is a real sub-directory of mcode-test-brain (not in temp,
# because brain-gate.eligible() excludes the Windows temp path).
# It is cleaned up at the end of the test and excluded from .gitignore.
E2E_PROJECT = ROOT_DIR / "_e2e_project"


def run_cmd(cmd: list, cwd: str = None, timeout: int = 30) -> tuple:
    try:
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            cwd=cwd, env={**os.environ, "BRAIN_AUTOINIT_COMMIT": "0"},
        )
        return done.returncode, done.stdout or "", done.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not BRAIN_INIT.is_file():
        errors.append("brain-init.py not found in local tools/")
        skipped = 5
        print(f"  [SKIP] {errors[0]}")
        return passed, failed, skipped, errors

    # Clean up any leftover from a previous run
    if E2E_PROJECT.is_dir():
        shutil.rmtree(str(E2E_PROJECT), ignore_errors=True)

    try:
        # Step 1: Create a project with a requirements.txt (makes it eligible)
        E2E_PROJECT.mkdir(parents=True, exist_ok=True)
        (E2E_PROJECT / "requirements.txt").write_text("pyyaml\n", encoding="utf-8")
        (E2E_PROJECT / "main.py").write_text("print('hello')\n", encoding="utf-8")

        # Step 2: Run brain-init.py with the local template
        rc, out, err = run_cmd(
            [sys.executable, str(BRAIN_INIT),
             "--project", str(E2E_PROJECT),
             "--template", str(TEMPLATE_DIR),
             "--no-commit"],
            timeout=30,
        )
        brain_dir = E2E_PROJECT / ".projekt-brain"
        if rc == 0 and brain_dir.is_dir():
            passed += 1
            print(f"  [PASS] brain-init: created .projekt-brain (rc=0, {len(out)} chars)")
        else:
            failed += 1
            errors.append(f"brain-init failed rc={rc} brain_exists={brain_dir.is_dir()}: {(out + err)[:150]}")
            print(f"  [FAIL] {errors[-1]}")
            return passed, failed, skipped, errors

        # Step 3: Run preflight on the new brain
        preflight = brain_dir / "tools" / "brain-preflight.py"
        if preflight.is_file():
            rc, out, err = run_cmd(
                [sys.executable, str(preflight),
                 "--project-root", str(E2E_PROJECT), "--fast"],
                timeout=15,
            )
            if rc == 0 and "PREFLIGHT: PASS" in out:
                passed += 1
                print("  [PASS] preflight on new brain: PASS")
            else:
                failed += 1
                errors.append(f"preflight on new brain failed rc={rc}: {(out + err)[:120]}")
                print(f"  [FAIL] {errors[-1]}")
        else:
            failed += 1
            errors.append("preflight script not found in new brain")
            print(f"  [FAIL] {errors[-1]}")

        # Step 4: Create knowledge + source records and update index
        try:
            import yaml
        except ImportError:
            skipped += 1
            print("  [SKIP] record creation (PyYAML not available)")
            return passed, failed, skipped, errors

        now = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

        # Knowledge record
        k_dir = brain_dir / "knowledge" / "decision"
        k_dir.mkdir(parents=True, exist_ok=True)
        k_record = {
            "id": "knowledge-e2e-decision",
            "type": "decision",
            "title": "E2E-Test: Brain-Lebenszyklus abgeschlossen",
            "summary": "Automatischer E2E-Test des kompletten Brain-Lebenszyklus.",
            "status": "active",
            "updated_at": now,
            "sources": ["source-e2e-auto"],
            "related": [],
            "tags": ["e2e", "auto"],
            "claims": [{
                "text": "Der E2E-Test wurde automatisch ausgefuehrt.",
                "confidence": "high",
                "basis": "local_observation",
                "evidence": ["source-e2e-auto"],
                "locators": [{"evidence": "source-e2e-auto", "locator": "chat:e2e-auto"}],
            }],
            "privacy": "private",
        }
        with open(k_dir / "e2e-decision.yaml", "w", encoding="utf-8") as fh:
            yaml.dump(k_record, fh, default_flow_style=False, allow_unicode=True, sort_keys=False)

        # Source record
        s_dir = brain_dir / "sources" / "records"
        s_dir.mkdir(parents=True, exist_ok=True)
        s_record = {
            "id": "source-e2e-auto",
            "type": "other",
            "title": "E2E Auto-Source",
            "uri": "e2e-auto",
            "status": "processed",
            "captured_at": now,
            "capture": {
                "kind": "agent_report",
                "snapshot_path": None,
                "completeness": "full",
                "notes": "Automatisch vom E2E-Test erstellt.",
            },
            "privacy": "private",
        }
        with open(s_dir / "source-e2e-auto.yaml", "w", encoding="utf-8") as fh:
            yaml.dump(s_record, fh, default_flow_style=False, allow_unicode=True, sort_keys=False)

        # Update index
        index_path = brain_dir / "index.yaml"
        with open(index_path, encoding="utf-8") as fh:
            idx = yaml.safe_load(fh) or {}
        idx.setdefault("knowledge", [])
        idx.setdefault("sources", [])
        idx["knowledge"].append({"id": "knowledge-e2e-decision", "path": "knowledge/decision/e2e-decision.yaml"})
        idx["sources"].append({"id": "source-e2e-auto", "path": "sources/records/source-e2e-auto.yaml"})
        idx["updated_at"] = now
        with open(index_path, "w", encoding="utf-8") as fh:
            yaml.dump(idx, fh, default_flow_style=False, allow_unicode=True, sort_keys=False)

        passed += 1
        print("  [PASS] records created (knowledge + source + index updated)")

        # Step 5: Run validator on the new brain
        validate_script = brain_dir / "tools" / "brain-validate.py"
        if validate_script.is_file():
            rc, out, err = run_cmd(
                [sys.executable, str(validate_script),
                 "--brain-root", str(brain_dir), "--degraded-ok"],
                timeout=20,
            )
            combined = out + err
            if "PASS" in combined:
                passed += 1
                print(f"  [PASS] validator on new brain: {combined.strip()[-60:]}")
            else:
                failed += 1
                errors.append(f"validator on new brain: {combined[:150]}")
                print(f"  [FAIL] {errors[-1]}")
        else:
            skipped += 1
            print("  [SKIP] validator not in new brain")

    finally:
        # Clean up the E2E project directory
        if E2E_PROJECT.is_dir():
            shutil.rmtree(str(E2E_PROJECT), ignore_errors=True)

    return passed, failed, skipped, errors
