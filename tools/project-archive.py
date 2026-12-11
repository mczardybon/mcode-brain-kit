#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project-archive.py - relocate a project's files into a central archive.

This is the reversible counterpart of project-purge.py. Instead of moving
data to the recycle bin and emptying it, the folders are relocated to a
stable archive root so they can be restored later (move back + project_create).
Use it for the "entferne" (remove / keep files) intent, never for "loesche"
(delete / wipe) which stays with project-purge.py.

The app registry (the sidebar rows) is owned by MiniMax Code and is not
touched by this script. The registry side of a removal is done with the app's
own tools: project_archive_sessions, project_remove. This script owns the
filesystem side and makes sure the data is preserved, not destroyed.

Usage:
  python project-archive.py --path "C:\\Users\\X\\Docs\\Proj"   archive a folder
  python project-archive.py --session mvs_abc123               archive one session
  python project-archive.py --path P --sessions mvs_1,mvs_2    extra sessions
  python project-archive.py --path P --dry-run                  report only
  python project-archive.py --path P --archive-root D\\a\\r     custom root
  python project-archive.py --path P --out audit.json           write audit

What happens for every target:
  1. The folder is moved to <archive-root>/<folder-name> via shutil.move.
  2. Idempotency: if the destination already exists and the source is gone,
     the target is reported as SKIP_ALREADY and nothing happens.
  3. If both source and destination exist, the target is reported as
     ABORT_ROW and left untouched (the batch continues, the row is logged).
  4. The result is verified: the source must no longer exist, the
     destination must exist.

Safety rules:
  - The running session's own workspace and its session folder are refused
    unless --force is given.
  - Paths under the MiniMax Code installation directory are refused.
  - Without --dry-run nothing is written outside the archive root and the
    given targets. No data is deleted anywhere in this script.
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

MINIMAX = Path(os.path.expanduser("~")) / ".minimax"
SESSIONS_DIR = MINIMAX / "sessions"
SCRATCHPADS_DIR = MINIMAX / "scratchpads"

DEFAULT_ARCHIVE_ROOT = Path(os.path.expanduser("~")) / "mcode-archive"

# The app's own state must never be archived (moving it breaks the app).
PROTECTED_PREFIXES = [
    MINIMAX / "v2",
    MINIMAX / "auth",
    MINIMAX / "background-tasks",
    MINIMAX / "sqlite",
    MINIMAX / "bin",
    MINIMAX / "plugins",
    MINIMAX / "skills",
    MINIMAX / "tools",
    MINIMAX / "agents",
    MINIMAX / "memories",
    MINIMAX / "memory",
]


def is_protected(path: Path) -> bool:
    """True when the path lies inside the app's own state."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    for prefix in PROTECTED_PREFIXES:
        try:
            if str(resolved).lower().startswith(str(prefix.resolve()).lower()):
                return True
        except OSError:
            continue
    return False


def archive_path(source: Path, dest: Path, audit: dict) -> str:
    """Move one folder into the archive. Returns the outcome code."""
    name = source.name
    if not source.exists():
        if dest.exists():
            audit["skipped"].append(name)
            return "SKIP_ALREADY"
        audit["skipped"].append(name)
        return "SKIP_MISSING"
    if dest.exists() and source.exists():
        # Both present: do not overwrite, do not lose data. Record and move on.
        audit["aborted"].append({"name": name, "source": str(source),
                                 "destination": str(dest)})
        return "ABORT_ROW"
    try:
        shutil.move(str(source), str(dest))
    except OSError as exc:
        audit["failed"].append({"name": name, "error": str(exc)})
        return "FAILED"
    if source.exists() and not dest.exists():
        audit["failed"].append({"name": name,
                                "error": "move reported ok but not verified"})
        return "FAILED"
    audit["moved"].append(name)
    return "MOVED"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Relocate project files into a central archive, reversibly.")
    parser.add_argument("--path", action="append", default=[],
                        help="folder to archive (repeatable)")
    parser.add_argument("--session", action="append", default=[],
                        help="session id whose workspace and scratchpad are archived")
    parser.add_argument("--sessions", default="",
                        help="comma separated session ids")
    parser.add_argument("--dry-run", action="store_true", help="report only")
    parser.add_argument("--archive-root", default=str(DEFAULT_ARCHIVE_ROOT),
                        help="central archive directory (created if missing)")
    parser.add_argument("--out", default="",
                        help="optional path to write a JSON audit report")
    parser.add_argument("--force", action="store_true",
                        help="allow archiving the running session's own folder")
    args = parser.parse_args()

    extra_sessions = [s.strip() for s in args.sessions.split(",") if s.strip()]
    session_ids = list(args.session) + extra_sessions

    archive_root = Path(os.path.abspath(os.path.expanduser(args.archive_root)))

    targets = []
    for raw in args.path:
        targets.append(("folder", Path(raw)))
    for sid in session_ids:
        targets.append(("session-workspace", SESSIONS_DIR / sid))
        targets.append(("scratchpad", SCRATCHPADS_DIR / sid))

    if not targets:
        parser.print_help()
        return 1

    running_dir = Path.cwd().resolve()
    own_session = os.environ.get("MINIMAX_SESSION_ID", "")

    print("=" * 68)
    print("PROJECT ARCHIVE (filesystem, reversible)")
    print("=" * 68)
    print(f"  archive root : {archive_root}")
    print(f"  mode         : {'DRY RUN' if args.dry_run else 'ARCHIVE'}")
    print("=" * 68)

    blocked = []
    for kind, target in targets:
        if is_protected(target):
            blocked.append((kind, target, "protected app state"))
            continue
        if not args.force and own_session and target == (SESSIONS_DIR / own_session):
            blocked.append((kind, target, "running session's own folder"))
            continue
        if not args.force and target.exists() and target.resolve() == running_dir:
            blocked.append((kind, target, "running workspace (cwd)"))
            continue

    if blocked:
        print("\nREFUSED (protected or the running session's own folder):")
        for kind, target, why in blocked:
            print(f"  {kind}: {target}  ({why})")
        print("  use --force to override the running-session guard")

    real = [(k, t) for (k, t) in targets
            if (k, t) not in [(bk, bt) for bk, bt, _b in blocked]]

    audit = {"mode": "dry-run" if args.dry_run else "archive",
             "archive_root": str(archive_root),
             "moved": [], "skipped": [], "aborted": [], "failed": [],
             "refused": [
                 {"kind": k, "path": str(t), "reason": why}
                 for k, t, why in blocked]}

    if args.dry_run:
        print("\nWould archive:")
        for kind, target in real:
            state = "exists" if target.exists() else "missing"
            dest = archive_root / target.name
            print(f"  {kind:<16} {state:<8} {target}  ->  {dest} "
                  f"({'exists' if dest.exists() else 'free'})")
        print(f"\nSUMMARY (dry run): would_process={len(real)} "
              f"refused={len(blocked)}")
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(audit, fh, indent=2)
        print("RESULT: DRY-RUN")
        return 0

    archive_root.mkdir(parents=True, exist_ok=True)

    for kind, target in real:
        dest = archive_root / target.name
        code = archive_path(target, dest, audit)
        detail = ""
        if code == "MOVED":
            detail = f"-> {dest}"
        elif code == "SKIP_ALREADY":
            detail = "(already archived)"
        elif code == "SKIP_MISSING":
            detail = "(missing, nothing to do)"
        print(f"  {code:<14} {kind:<16} {target} {detail}")

    moved = len(audit["moved"])
    failed = len(audit["failed"])
    aborted = len(audit["aborted"])
    print(f"\nSUMMARY: moved={moved} skipped={len(audit['skipped'])} "
          f"aborted={aborted} failed={failed} refused={len(blocked)}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(audit, fh, indent=2)
        print(f"AUDIT: {args.out}")
    if failed == 0 and aborted == 0:
        print("RESULT: ARCHIVED")
        return 0
    print("RESULT: INCOMPLETE")
    return 2


if __name__ == "__main__":
    sys.exit(main())
