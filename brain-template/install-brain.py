#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adopt the project brain through the canonical installer.

This is a thin wrapper: it calls %USERPROFILE%\\.minimax\\tools\\brain-init.py,
which is the same code path the global hook uses. There is no second
implementation and no project-level hook installation.

Usage:
    python install-brain.py --project PATH [--dry-run] [--force] [--no-commit] [--sync-tools]
"""
import argparse
import os
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-commit", action="store_true")
    parser.add_argument("--sync-tools", action="store_true")
    args = parser.parse_args()

    init = os.path.join(os.path.expanduser("~"), ".minimax", "tools", "brain-init.py")
    if not os.path.isfile(init):
        print("FAIL: canonical installer missing:", init)
        print("Install the stack first: python %USERPROFILE%\\.minimax\\tools\\install-hooks.py")
        return 1
    command = [sys.executable, init, "--project", args.project]
    if args.dry_run:
        command.append("--dry-run")
    if args.force:
        command.append("--force")
    if args.no_commit:
        command.append("--no-commit")
    if args.sync_tools:
        command.append("--sync-tools")
    return subprocess.call(command)


if __name__ == "__main__":
    raise SystemExit(main())
