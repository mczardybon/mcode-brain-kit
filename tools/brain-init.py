#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""brain-init.py - create the project brain from the canonical template.

Same code path as the hook: this script loads brain-gate.py and calls
ensure_brain(), so a manual run and an automatic run behave identically.

Usage:
  python brain-init.py --project .            create/repair, commit and push
  python brain-init.py --project . --dry-run  only report what would happen
  python brain-init.py --project . --no-commit
  python brain-init.py --project . --template PATH
"""
import argparse
import importlib.machinery
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_gate():
    loader = importlib.machinery.SourceFileLoader("brain_gate_lib", str(HERE / "brain-gate.py"))
    return loader.load_module()


def deploy_shell_wrapper(root: Path, template: Path) -> bool:
    """Deploy shell_wrapper.py to project's .projekt-brain/tools/."""
    try:
        src = template / ".projekt-brain" / "tools" / "shell_wrapper.py"
        dst = root / ".projekt-brain" / "tools" / "shell_wrapper.py"
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            return True
        return False
    except Exception:
        return False


def generate_run_all(root: Path) -> bool:
    """Generate tests/run_all.py with unified JSON output for router verification."""
    try:
        tests_dir = root / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        run_all = tests_dir / "run_all.py"
        content = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_all.py - Unified test runner for WP15 router verification.

Runs router-verify.py and outputs structured JSON for aggregation.
"""
import json
import subprocess
import sys
from pathlib import Path

def main():
    project_root = Path(__file__).parent.parent
    verify_script = project_root / "tests" / "router-verify.py"

    if not verify_script.exists():
        result = {
            "project": project_root.name,
            "status": "MISSING_VERIFY",
            "detail": "router-verify.py not found",
            "exit_code": -1,
        }
        print(json.dumps(result, ensure_ascii=False))
        return 1

    try:
        r = subprocess.run(
            [sys.executable, str(verify_script)],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=project_root,
        )
        out = r.stdout.strip()
        err = r.stderr.strip()

        # Parse PASS/FAIL from stdout
        if out.startswith("PASS:"):
            status = "PASS"
            detail = out
        elif out.startswith("FAIL:"):
            status = "FAIL"
            detail = out
        else:
            status = "UNKNOWN"
            detail = out

        result = {
            "project": project_root.name,
            "status": status,
            "detail": detail,
            "exit_code": r.returncode,
            "stdout": out,
            "stderr": err,
        }
        print(json.dumps(result, ensure_ascii=False))
        return 0 if status == "PASS" else 1

    except subprocess.TimeoutExpired:
        result = {"project": project_root.name, "status": "TIMEOUT", "exit_code": -1}
        print(json.dumps(result, ensure_ascii=False))
        return 1
    except Exception as e:
        result = {"project": project_root.name, "status": "ERROR", "error": str(e), "exit_code": -1}
        print(json.dumps(result, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
'''
        run_all.write_text(content, encoding="utf-8", newline="\n")
        return True
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--template")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--sync-tools", action="store_true",
                        help="update .projekt-brain/tools from the template (with backups)")
    args = parser.parse_args()

    if args.template:
        os.environ["BRAIN_TEMPLATE"] = str(Path(args.template).expanduser().resolve())
    if args.no_commit:
        os.environ["BRAIN_AUTOINIT_COMMIT"] = "0"

    gate = load_gate()
    root = gate.norm(args.project)
    template = gate.template_dir()
    # eligible() returns a plain bool; it used to be unpacked into a tuple here,
    # which crashed every run with TypeError: cannot unpack non-iterable bool object.
    allowed = bool(gate.eligible(root))
    reason = "folder eligible" if allowed else "folder not eligible"

    print("project :", root)
    print("template:", template)
    print("eligible:", "yes" if allowed else "no", "(" + reason + ")")
    if not (template / ".projekt-brain").is_dir():
        print("FAIL: template missing:", template / ".projekt-brain")
        return 1
    if not allowed and not (root / ".projekt-brain").is_dir():
        if args.sync_tools:
            print("FAIL: no brain to sync at " + str(root))
            return 1
        print("SKIP: no brain created (reason: " + reason + ")")
        return 0
    if args.dry_run:
        print("DRY-RUN: would copy .projekt-brain, onboarding, setup scripts, AGENTS.md contract")
        return 0

    if args.sync_tools:
        source = template / ".projekt-brain" / "tools"
        target = root / ".projekt-brain" / "tools"
        if not source.is_dir() or not target.is_dir():
            print("FAIL: template or project tools directory missing")
            return 1
        backup_root = target / (".bak-tools-" + time.strftime("%Y%m%d-%H%M%S"))
        copied = backed_up = 0
        for base, dirs, files in os.walk(source):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            rel = os.path.relpath(base, source)
            dest_dir = target if rel == "." else target / rel
            dest_dir.mkdir(parents=True, exist_ok=True)
            for name in files:
                if name.endswith(".pyc"):
                    continue
                src = os.path.join(base, name)
                dst = os.path.join(dest_dir, name)
                if os.path.isfile(dst):
                    with open(src, "rb") as f1, open(dst, "rb") as f2:
                        if f1.read() == f2.read():
                            continue
                    backup = backup_root / rel / name
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, backup)
                    backed_up += 1
                shutil.copy2(src, dst)
                copied += 1
        print("tools synced:", copied, "| backups:", backed_up,
              "| backup dir:", backup_root if backed_up else "-")
        ok, detail, ms = gate.run_preflight(root, fast=True)
        print("preflight fast:", "PASS" if ok else "FAIL", "(%d ms)" % ms, "|", detail[:140])
        return 0 if ok else 1

    result = gate.ensure_brain(root, {"session_id": "cli"})
    brain = root / ".projekt-brain"
    print("autoinit:", result.get("autoinit"))
    print("detail  :", str(result.get("detail"))[:200])
    print("brain   :", brain, "exists" if brain.is_dir() else "MISSING")
    print("agents  :", result.get("agents", "-"))
    print("claude  :", result.get("claude", "-"))

    # Deploy shell_wrapper.py and generate run_all.py for WP15 projects
    if brain.is_dir():
        deploy_shell_wrapper(root, template)
        generate_run_all(root)
        ok, detail, ms = gate.run_preflight(root, fast=True)
        print("preflight fast:", "PASS" if ok else "FAIL", "(%d ms)" % ms, "|", detail[:120])
        ok_deep, detail_deep, ms_deep = gate.run_preflight(root, fast=False)
        print("preflight deep:", "PASS" if ok_deep else "FAIL", "(%d ms)" % ms_deep, "|", detail_deep[:120])
    reg = getattr(gate, "project_registration", None)
    if callable(reg):
        state = reg(root)
        if isinstance(state, dict):
            if state.get("registered"):
                print("project  : registered (id=%s, name=%s)" % (
                    state.get("project_id"), state.get("name")))
            else:
                print("project  : NOT REGISTERED - kein Eintrag unter 'Projects' in der Sidebar.")
                print("           Ein Ordner auf der Platte ist kein Projekt. Rufe "
                      "project_create(name=..., workspace_dir=...) auf und pruefe das Ergebnis "
                      "mit project_list, BEVOR du Erfolg meldest (Skill: project-create).")
    git = result.get("git") or {}
    if git:
        print("git     :", ", ".join("%s=%s" % (k, git[k]) for k in ("commit", "hash", "push") if k in git))
    return 0 if result.get("autoinit") in ("created", "skipped", "not-applicable", "in-progress") else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print("FAIL:", repr(exc))
        raise SystemExit(1)
