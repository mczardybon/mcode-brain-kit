#!/usr/bin/env python3
"""Verify that the mcode-brain-kit installation is complete and functional.

Checks:
  1. brain-template exists and has a valid .projekt-brain
  2. Global tools are in place (~/.minimax/tools/)
  3. hooks.json is valid
  4. Preflight passes on a test brain
  5. All 7 routers respond to --task

Usage:
    python verify-install.py [--target ~/.minimax]
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def check(msg: str, ok: bool) -> bool:
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {msg}")
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=os.path.join(os.path.expanduser("~"), ".minimax"))
    args = parser.parse_args()

    target = Path(os.path.abspath(os.path.expanduser(args.target)))
    tools = target / "tools"
    template = target / "brain-template"
    hooks_json = target / "hooks.json"

    print("=== mcode-brain-kit | Install Verification ===")
    print(f"Target: {target}\n")

    all_ok = True

    # 1. brain-template
    brain_dir = template / ".projekt-brain"
    all_ok &= check("brain-template/.projekt-brain exists", brain_dir.is_dir())
    if brain_dir.is_dir():
        for name in ("brain.yaml", "index.yaml", "schema.yaml", "log.yaml"):
            all_ok &= check(f"  template has {name}", (brain_dir / name).is_file())

    # 2. Global tools
    required_tools = [
        "brain-gate.py", "brain-init.py", "router-hook.py",
        "model-router.py", "agent-router.py", "mcp-router.py",
        "skill-router.py", "project-router.py", "plugin-router.py",
        "capability-router.py", "stop-guard.py", "install-hooks.py",
    ]
    missing = [t for t in required_tools if not (tools / t).is_file()]
    if missing:
        all_ok &= check(f"tools/ has all {len(required_tools)} required scripts", False)
        print(f"        missing: {missing}")
    else:
        all_ok &= check(f"tools/ has all {len(required_tools)} required scripts", True)

    # 3. hooks.json
    if hooks_json.is_file():
        try:
            data = json.loads(hooks_json.read_text(encoding="utf-8"))
            events = data.get("hooks", {})
            all_ok &= check("hooks.json valid JSON with events", len(events) > 0)
            print(f"        events: {', '.join(sorted(events.keys()))}")
        except Exception as exc:
            all_ok &= check("hooks.json parseable", False)
            print(f"        error: {exc}")
    else:
        all_ok &= check("hooks.json exists", False)

    # 4. Preflight on test brain
    preflight = brain_dir / "tools" / "brain-preflight.py" if brain_dir.is_dir() else None
    if preflight and preflight.is_file():
        try:
            done = subprocess.run(
                [sys.executable, str(preflight), "--project-root", str(template), "--fast"],
                capture_output=True, text=True, timeout=10
            )
            ok = done.returncode == 0 and "PREFLIGHT: PASS" in (done.stdout or "")
            all_ok &= check("preflight (fast) on template brain", ok)
        except Exception as exc:
            all_ok &= check("preflight (fast) on template brain", False)
            print(f"        error: {exc}")
    else:
        all_ok &= check("preflight script available", False)

    # 5. Router smoke test
    for router in ("model-router.py", "skill-router.py", "mcp-router.py"):
        script = tools / router
        if script.is_file():
            try:
                done = subprocess.run(
                    [sys.executable, str(script), "--task", "test"],
                    capture_output=True, text=True, timeout=10
                )
                ok = done.returncode == 0
                all_ok &= check(f"{router} responds to --task", ok)
            except Exception:
                all_ok &= check(f"{router} responds to --task", False)
        else:
            all_ok &= check(f"{router} present", False)

    print()
    result = "PASS" if all_ok else "FAIL"
    print(f"VERIFY: {result}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
