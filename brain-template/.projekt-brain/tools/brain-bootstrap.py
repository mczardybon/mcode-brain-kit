#!/usr/bin/env python3
"""Install and verify everything the project brain needs.

The normal path is installation: PyYAML for Python, js-yaml for Node, and the
interpreters themselves when they are missing (winget/brew/apt). The bundled
parser in tools/yaml_min.py is only a last resort for machines that cannot
install packages; the report always states which parser is actually active.

Usage:
    python .projekt-brain/tools/brain-bootstrap.py             # install + verify
    python .projekt-brain/tools/brain-bootstrap.py --no-install  # verify only
"""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
INSTALLED = []
FAILED = []


def run(cmd, timeout=300):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def package_manager_install(packages):
    """Try the platform package managers for interpreters. Best effort only."""
    system = platform.system()
    attempts = []
    if system == "Windows":
        winget = shutil.which("winget")
        if winget:
            attempts.append([winget, "install", "-e", "--silent",
                             "--accept-package-agreements", "--accept-source-agreements", "--id"])
    elif system == "Darwin":
        brew = shutil.which("brew")
        if brew:
            attempts.append([brew, "install"])
    else:
        apt = shutil.which("apt-get")
        if apt:
            attempts.append([apt, "install", "-y"])
    for base in attempts:
        for package in packages:
            run(base + [package])


def check_python(install):
    ok = sys.version_info >= (3, 8)
    print(("PASS" if ok else "FAIL") + " python " + sys.version.split()[0])
    return ok


def check_yaml(install):
    try:
        import yaml  # noqa: F401
        print("PASS yaml parser: PyYAML " + getattr(yaml, "__version__", ""))
        return "pyyaml"
    except ImportError:
        pass
    if install:
        result = run([sys.executable, "-m", "pip", "install", "--user", "--quiet", "pyyaml"])
        if result is not None and result.returncode == 0:
            try:
                import yaml  # noqa: F401
                INSTALLED.append("PyYAML")
                print("PASS yaml parser: PyYAML installed automatically " + getattr(yaml, "__version__", ""))
                return "pyyaml"
            except ImportError:
                pass
    sys.path.insert(0, str(TOOLS))
    try:
        import yaml_min  # noqa: F401
        FAILED.append("PyYAML not installed; using bundled parser")
        print("WARN yaml parser: bundled yaml_min (install PyYAML for the full path)")
        return "yaml_min"
    except ImportError:
        print("FAIL yaml parser: neither PyYAML nor bundled yaml_min available")
        return "none"


def check_node(install):
    node = shutil.which("node")
    if not node and install:
        package_manager_install(["OpenJS.NodeJS.LTS"] if platform.system() == "Windows" else ["nodejs"])
        node = shutil.which("node")
    if not node:
        FAILED.append("Node.js not installed")
        print("FAIL node: not installed (Python implementation still runs every check)")
        return
    version = run([node, "--version"])
    print("PASS node " + (version.stdout.strip() if version and version.returncode == 0 else "?"))
    probe = run([node, "-e", "require.resolve(" + json.dumps("js-yaml") + ")"], timeout=60)
    if probe is not None and probe.returncode == 0:
        print("PASS js-yaml available")
        return
    if not install:
        FAILED.append("js-yaml missing")
        print("WARN js-yaml missing (verification only; Node runner falls back to Python)")
        return
    npm = shutil.which("npm")
    if not npm:
        FAILED.append("npm missing")
        print("WARN npm missing; cannot install js-yaml (Node runner falls back to Python)")
        return
    target = TOOLS / "test-brain"
    manifest = target / "package.json"
    if not manifest.is_file():
        manifest.write_text(json.dumps({"name": "project-brain-tests", "private": True, "version": "1.0.0"}, indent=2) + "\n", encoding="utf-8")
    result = run([npm, "install", "--no-save", "--silent", "js-yaml"], timeout=420)
    probe = run([node, "-e", "require.resolve(" + json.dumps("js-yaml") + ")"], timeout=60)
    if probe is not None and probe.returncode == 0:
        INSTALLED.append("js-yaml")
        print("PASS js-yaml installed automatically")
    else:
        FAILED.append("js-yaml install failed")
        print("WARN js-yaml install failed (Node runner falls back to Python)")


def check_brain():
    brain = TOOLS.parent
    validator = TOOLS / "brain-validate.py"
    result = run([sys.executable, str(validator), "--brain-root", str(brain)])
    text = ((result.stdout or "") + (result.stderr or "")) if result else ""
    if result is not None and result.returncode == 0:
        last = text.strip().splitlines()[-1] if text.strip() else "ok"
        if "FULL PASS" in text:
            print("PASS brain validation: " + last)
            return True
        else:
            print("WARN brain validation passed but not FULL PASS: " + last)
            return False
    print("FAIL brain validation: " + (text.strip()[-400:] if text.strip() else "no output"))
    return False


def deploy_shell_wrapper(brain: Path) -> bool:
    """Deploy shell_wrapper.py to project's .projekt-brain/tools/."""
    try:
        src = TOOLS / "shell_wrapper.py"
        dst = brain / "tools" / "shell_wrapper.py"
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            return True
        return False
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-install", action="store_true", help="verify only, install nothing")
    parser.add_argument("--offline", action="store_true", help="alias for --no-install")
    args = parser.parse_args()
    install = not (args.no_install or args.offline)
    print("=== project-brain bootstrap (" + ("install" if install else "verify only") + ") ===")
    ok_python = check_python(install)
    yaml_mode = check_yaml(install)
    check_node(install)
    ok_brain = check_brain() if ok_python and yaml_mode != "none" else False

    # Deploy shell_wrapper.py to project brain
    brain = TOOLS.parent
    deploy_shell_wrapper(brain)

    if INSTALLED:
        print("INSTALLED: " + ", ".join(INSTALLED))
    if FAILED:
        print("NOT INSTALLED: " + "; ".join(FAILED))
    ok = ok_python and yaml_mode != "none" and ok_brain
    mode = "full parsers" if yaml_mode == "pyyaml" and not FAILED else "fallback parser"
    print("RESULT: " + ("READY (" + mode + ")" if ok else "NOT READY"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
