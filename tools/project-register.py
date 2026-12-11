#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""File-side, idempotent project registration (layer 1 of the
project-registration architecture).

Completes everything that a script may do on the file system and emits the
exact host-tool payloads (layer 2) that make the project visible:

  1. create the folder
  2. scaffold .projekt-brain from ~/.minimax/brain-template
     (a present brain is never overwritten)
  3. git init when no repository exists
  4. brain-preflight (fast and deep) must print PREFLIGHT: PASS
  5. brain-validate must print FULL PASS
  6. emit the layer-2 payloads from project-registry.py (plan)

Idempotent: a second run changes nothing and prints ALREADY-COMPLETE.
No command writes to the runtime database.

Exit codes: 0 file side complete, 2 usage or environment error.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys

TEMPLATE_BRAIN = os.path.join("~", ".minimax", "brain-template", ".projekt-brain")
TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))


def load_registry_module():
    """Load the sibling project-registry.py (hyphenated module name)."""
    path = os.path.join(TOOLS_DIR, "project-registry.py")
    spec = importlib.util.spec_from_file_location("project_registry", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(args_list, timeout=300):
    proc = subprocess.run(args_list, capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def ensure_folder(target: str) -> None:
    os.makedirs(target, exist_ok=True)


def scaffold_brain(target: str) -> dict:
    brain_dir = os.path.join(target, ".projekt-brain")
    if os.path.isdir(brain_dir):
        return {"brain": "existing (not modified)"}
    template = os.path.abspath(os.path.expanduser(TEMPLATE_BRAIN))
    if not os.path.isdir(template):
        return {"brain": "MISSING-TEMPLATE",
                "template": template,
                "error": "brain template not found; cannot scaffold"}
    shutil.copytree(template, brain_dir)
    return {"brain": "scaffolded from template", "template": template}


def ensure_git(target: str, allow_git: bool) -> dict:
    git_dir = os.path.join(target, ".git")
    if not allow_git:
        return {"git": "skipped (--no-git)"}
    if os.path.isdir(git_dir):
        return {"git": "existing repository (not modified)"}
    proc = subprocess.run(["git", "init"], cwd=target,
                          capture_output=True, text=True, timeout=60)
    return {"git": "initialized" if proc.returncode == 0 else
            "INIT-FAILED: %s" % proc.stderr.strip()[:200]}


def run_brain_checks(target: str) -> dict:
    brain_dir = os.path.join(target, ".projekt-brain")
    results = {}
    preflight = os.path.join(brain_dir, "tools", "brain-preflight.py")
    validator = os.path.join(brain_dir, "tools", "brain-validate.py")
    for mode in ("fast", "deep"):
        argv = [sys.executable, preflight, "--project-root", target]
        if mode == "fast":
            argv.append("--fast")
        if not os.path.isfile(preflight):
            results["preflight_" + mode] = "MISSING-TOOL"
            continue
        code, out, err = run(argv, timeout=180)
        results["preflight_" + mode] = "PASS" if "PREFLIGHT: PASS" in out else "FAIL"
    if not os.path.isfile(validator):
        results["validate"] = "MISSING-TOOL"
    else:
        code, out, err = run([sys.executable, validator,
                              "--brain-root", brain_dir], timeout=180)
        results["validate"] = "PASS" if "FULL PASS" in out else "FAIL"
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="File-side idempotent project registration.")
    p_ensure = parser.add_subparsers(dest="cmd", required=True)
    e = p_ensure.add_parser("ensure", help="complete the file side of a project")
    e.add_argument("--dir", required=True, help="absolute project folder")
    e.add_argument("--name", default=None,
                   help="display name (default: folder basename)")
    e.add_argument("--no-git", action="store_true",
                   help="skip git init")
    args = parser.parse_args(argv)

    target = os.path.abspath(os.path.expanduser(args.dir))
    name = args.name or os.path.basename(target.rstrip("/\\"))

    ensure_folder(target)
    report = {
        "dir": target,
        "name": name,
        "folder": "created" if not os.path.isdir(target) else "exists",
    }
    report.update(scaffold_brain(target))
    if "error" not in report.get("brain", ""):
        report.update(ensure_git(target, not args.no_git))
        report["brain_checks"] = run_brain_checks(target)
        all_pass = (report["brain_checks"].get("preflight_fast") == "PASS"
                    and report["brain_checks"].get("preflight_deep") == "PASS"
                    and report["brain_checks"].get("validate") == "PASS")
        report["file_side_complete"] = all_pass
        registry = load_registry_module()
        plan = None
        try:
            conn = registry.open_readonly()
            try:
                row = registry.find_row_for_dir(conn, target)
                computed = registry.count_sessions(conn, row["project_id"]) if row else 0
                complete = (row is not None and not row["hidden"] and computed >= 1)
                if complete:
                    plan = {"already_registered": True, "steps": []}
                    print("ALREADY-COMPLETE: registry row visible with %d chat(s)"
                          % computed)
                else:
                    plan = json.loads(subprocess.run(
                        [sys.executable, os.path.join(TOOLS_DIR, "project-registry.py"),
                         "plan", "--dir", target, "--name", name],
                        capture_output=True, text=True, timeout=60).stdout)
            finally:
                conn.close()
        except registry.RegistryError as exc:
            plan = {"already_registered": False,
                    "steps": [], "error": "registry unavailable: %s" % exc}
        report["layer2"] = plan
        print(json.dumps(report, indent=2))
        return 0 if all_pass and not plan.get("error") else 2
    print(json.dumps(report, indent=2))
    return 2


if __name__ == "__main__":
    sys.exit(main())
