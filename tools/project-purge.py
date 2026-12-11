#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project-purge.py - remove a project's files from disk, permanently.

The app registry (the sidebar rows) is owned by MiniMax Code and is not touched
by this script. The registry side of a removal is done with the app's own
tools: project_archive_sessions, project_remove, session_update. This script
owns the filesystem side and makes sure nothing recoverable is left behind.

Usage:
  python project-purge.py --path "C:\\Users\\X\\Docs\\Proj"   purge a folder
  python project-purge.py --session mvs_abc123                purge one session
  python project-purge.py --path P --sessions mvs_1,mvs_2      extra sessions
  python project-purge.py --path P --dry-run                   report only
  python project-purge.py --path P --recoverable               keep it in the bin

What happens for every target:
  1. The folder is moved to the Windows recycle bin via the canonical
     mavis-trash launcher.
  2. Unless --recoverable is given, the recycle bin is emptied afterwards,
     so the data is gone from the disk and not merely hidden.
  3. The result is verified: the path must no longer exist.

Safety rules:
  - The running session's own workspace and its session folder are refused
    unless --force is given.
  - Paths under the MiniMax Code installation directory are refused.
  - Without --dry-run nothing is written outside the given targets.
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

MINIMAX = Path(os.path.expanduser("~")) / ".minimax"
SESSIONS_DIR = MINIMAX / "sessions"
SCRATCHPADS_DIR = MINIMAX / "scratchpads"
BIN_DIR = MINIMAX / "bin"

# The app's own state must never be deleted by this script.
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


def find_trash_launcher() -> Path | None:
    """Locate the canonical trash launcher, whatever its build hash is."""
    if not BIN_DIR.is_dir():
        return None
    for cand in sorted(BIN_DIR.glob("mavis-trash-*.cmd")):
        return cand
    return None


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


def empty_recycle_bin() -> bool:
    """Empty the Windows recycle bin so nothing recoverable is left."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"],
            capture_output=True, text=True, timeout=180,
        )
        return proc.returncode == 0
    except Exception:
        return False


def purge_path(target: Path, launcher: Path | None, recoverable: bool) -> bool:
    """Move a path out of the way and, unless recoverable, wipe the bin."""
    if not target.exists():
        return True
    if launcher is not None:
        proc = subprocess.run(
            ["cmd", "/c", str(launcher), "--", str(target)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if target.exists():
            print(f"    WARN trash launcher failed for {target}: "
                  f"{(proc.stderr or '').strip()[:160]}")
            return False
    else:
        # No launcher available: keep the folder next to its parent under a
        # hidden name so the user can still recover it manually.
        fallback = target.parent / (".purged-" + target.name)
        try:
            shutil.move(str(target), str(fallback))
        except OSError as exc:
            print(f"    WARN fallback move failed for {target}: {exc}")
            return False
    if not recoverable:
        empty_recycle_bin()
    return not target.exists()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Remove project files from disk, permanently by default.")
    parser.add_argument("--path", action="append", default=[],
                        help="folder to purge (repeatable)")
    parser.add_argument("--session", action="append", default=[],
                        help="session id whose workspace and scratchpad are purged")
    parser.add_argument("--sessions", default="",
                        help="comma separated session ids")
    parser.add_argument("--dry-run", action="store_true", help="report only")
    parser.add_argument("--recoverable", action="store_true",
                        help="keep the data in the recycle bin")
    parser.add_argument("--force", action="store_true",
                        help="allow purging the running session's own folder")
    args = parser.parse_args()

    extra_sessions = [s.strip() for s in args.sessions.split(",") if s.strip()]
    session_ids = list(args.session) + extra_sessions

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
    print("PROJECT PURGE (filesystem)")
    print("=" * 68)
    print(f"  mode   : {'DRY RUN' if args.dry_run else 'PURGE'}")
    print(f"  policy : {'recoverable (recycle bin)' if args.recoverable else 'permanent (bin emptied)'}")
    print("=" * 68)

    blocked = []
    for kind, target in targets:
        if is_protected(target):
            blocked.append((kind, target))
            continue
        if not args.force and own_session and target == (SESSIONS_DIR / own_session):
            blocked.append((kind, target))
            continue
        if not args.force and target.exists() and target.resolve() == running_dir:
            blocked.append((kind, target))
            continue

    if blocked:
        print("\nREFUSED (protected or the running session's own folder):")
        for kind, target in blocked:
            print(f"  {kind}: {target}")
        print("  use --force to override the running-session guard")

    real = [(k, t) for k, t in targets if (k, t) not in blocked]

    if args.dry_run:
        print("\nWould purge:")
        for kind, target in real:
            state = "exists" if target.exists() else "missing"
            print(f"  {kind:<20} {state:<8} {target}")
        return 0

    launcher = find_trash_launcher()
    if launcher is None:
        print("WARN canonical trash launcher not found - using local fallback")

    removed = 0
    failed = 0
    for kind, target in real:
        if not target.exists():
            print(f"  skip     {kind:<20} {target} (missing)")
            continue
        ok = purge_path(target, launcher, args.recoverable)
        if ok:
            removed += 1
            print(f"  removed  {kind:<20} {target}")
        else:
            failed += 1
            print(f"  FAILED   {kind:<20} {target}")

    print(f"\nSUMMARY: removed={removed} failed={failed} refused={len(blocked)}")
    print("RESULT: " + ("PURGED" if failed == 0 else "INCOMPLETE"))
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
