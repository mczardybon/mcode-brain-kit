#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only diagnostics and host-tool plan emitter for the MiniMax Code
project registry.

The runtime database ~/.minimax/v2/sqlite/runtime-state.sqlite is owned by the
running MiniMax Code app. This tool opens it strictly read-only and derives:

* the visible/invisible state of every registered project
* defect classes: NO_CHAT, DIR_MISSING, ORPHAN_ROW, ORPHAN_DIR,
  TOMBSTONE_WITH_DIR, NO_BRAIN, BRAIN_INVALID, COUNT_MISMATCH, STRAY_DIR
* ready-to-execute host-tool payloads (project_create, session_create,
  project_list) for completing a registration, without touching the database

Visibility model (evidence: brain record knowledge-sidebar-chat-reparatur,
app code predicate/activity/drl migration-0006): a project shows up in the
mobile/remote view only if it has at least one countable conversation,
i.e. session_count >= 1 as maintained by the project aggregate triggers.
A registry row without a chat is registered but invisible.

Commands:
  list   tabular overview of all projects
  audit  defect-class report; exit 1 when any defect is present
  plan   --dir <abs>  emit JSON steps to complete a registration
  verify --dir <abs>  check criteria 1-4, exit 0 when all hold

Exit codes: 0 green, 1 findings or criteria violated, 2 usage or
environment error.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys

DB_RELATIVE = os.path.join("~", ".minimax", "v2", "sqlite", "runtime-state.sqlite")

# Countable-session definition of the project aggregate triggers
# (migration-0006-session-storage-ddl.js, PROJECT_AGGREGATE_ASSIGNMENTS):
# these sessions feed session_count.
COUNTABLE_SESSION_WHERE = (
    "s.columnar_version = 3 "
    "AND s.archived = 0 "
    "AND s.visibility <> 'hidden' "
    "AND s.session_kind NOT IN ('peek','channel','cron') "
    "AND s.parent_session_id IS NULL"
)

INIT_CHAT_CONTENT = (
    "Project initialization chat for '{name}'. This chat exists so the project "
    "has at least one countable conversation and therefore stays visible in the "
    "sidebar and mobile view. No further work is required in this chat; simply "
    "reply with 'Project {name} initialized'."
)

PRUNE_DIRS = {"node_modules", ".git", "__pycache__", "venv", ".venv", "dist", "build"}


class RegistryError(Exception):
    """Environment or usage problem (missing database, bad path)."""


def db_path() -> str:
    return os.path.abspath(os.path.expanduser(DB_RELATIVE))


class RegistryConnection:
    """Wrapper around the read-only connection.

    stale_snapshot=True marks the immutable fallback, where uncheckpointed
    WAL frames are invisible and the data may be stale.
    """

    def __init__(self, conn, stale: bool):
        self._conn = conn
        self.stale_snapshot = stale

    def execute(self, sql, params=()):
        return self._conn.execute(sql, params if params is not None else ())

    def close(self):
        self._conn.close()


def open_readonly() -> "RegistryConnection":
    """Open the runtime database read-only.

    Uses mode=ro (not immutable=1) so that uncheckpointed frames in the
    WAL file remain visible; immutable mode would return a stale snapshot.
    Falls back to immutable only if the WAL read path is blocked.
    """
    path = db_path()
    if not os.path.isfile(path):
        raise RegistryError("runtime database not found: %s" % path)
    base = "file:" + path.replace("\\", "/")
    for suffix, stale in (("?mode=ro", False), ("?mode=ro&immutable=1", True)):
        try:
            conn = sqlite3.connect(base + suffix, uri=True)
            conn.execute("SELECT count(*) FROM local_runtime_projects")
            return RegistryConnection(conn, stale)
        except sqlite3.OperationalError:
            continue
    raise RegistryError("cannot open runtime database read-only: %s" % path)


def read_registry(conn):
    """Return all project rows as a list of dicts."""
    cur = conn.execute(
        """SELECT project_id, project_kind, display_name, workspace_dir,
                  pinned, hidden, session_count, latest_activity_at_ms,
                  recent_at_ms, extra_data_json
           FROM local_runtime_projects
           ORDER BY project_id"""
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, raw)) for raw in cur.fetchall()]


def count_sessions(conn, project_id: int) -> int:
    """Recompute the trigger-maintained session_count for one project."""
    cur = conn.execute(
        "SELECT COUNT(*) FROM local_runtime_sessions s "
        "WHERE s.project_id = ? AND " + COUNTABLE_SESSION_WHERE,
        (project_id,),
    )
    return int(cur.fetchone()[0])


def row_flags(row, computed: int):
    """Defect flags for a single registry row (empty list = compliant)."""
    flags = []
    folder = row.get("workspace_dir")
    folder_exists = bool(folder) and os.path.isdir(folder)
    if row["hidden"]:
        if folder_exists:
            flags.append("TOMBSTONE_WITH_DIR")
        # hidden=1 without a folder is the target tombstone state: no flag.
    else:
        if computed < 1:
            flags.append("NO_CHAT")
        if computed != row["session_count"]:
            flags.append("COUNT_MISMATCH")
        if row.get("project_kind") == "workspace" and folder:
            if not folder_exists:
                flags.append("ORPHAN_ROW")
            else:
                brain_dir = os.path.join(folder, ".projekt-brain")
                if not os.path.isdir(brain_dir):
                    flags.append("NO_BRAIN")
                elif not os.path.isfile(os.path.join(brain_dir, "brain.yaml")):
                    flags.append("BRAIN_INVALID")
    return flags


def scan_project_dirs(scan_root: str, max_depth: int = 5) -> dict:
    """Find directories that look like project folders on disk.

    A project folder is a directory containing a .projekt-brain directory.
    Returns {abs_dir: None}. Prunes noise trees and stops at max_depth.
    """
    found = {}
    base = os.path.abspath(scan_root)
    if not os.path.isdir(base):
        return found
    for root, dirs, _files in os.walk(base):
        depth = len(os.path.relpath(root, base).split(os.sep)) - 1
        if depth >= max_depth:
            dirs[:] = []
            continue
        kept = [d for d in dirs if d not in PRUNE_DIRS]
        dirs[:] = kept
        if ".projekt-brain" in kept:
            found[os.path.abspath(root)] = None
    return found


def cmd_list(conn) -> int:
    rows = read_registry(conn)
    print("%-8s %-10s %-4s %-6s %-12s %-14s %s" % (
        "ID", "KIND", "PIN", "HIDDEN", "SESSIONS", "LATEST_MS", "NAME / DIR"))
    for row in rows:
        computed = count_sessions(conn, row["project_id"])
        sessions = str(row.get("session_count") or 0)
        if computed != row["session_count"]:
            sessions += "/%d" % computed
        name = row.get("display_name") or row.get("workspace_dir") or "-"
        print("%-8s %-10s %-4s %-6s %-12s %-14s %s" % (
            row["project_id"], row.get("project_kind") or "-",
            row.get("pinned") or 0, row.get("hidden") or 0,
            sessions, row.get("latest_activity_at_ms") or 0, name))
    print("total rows: %d" % len(rows))
    return 0


def cmd_audit(conn, args) -> int:
    rows = read_registry(conn)
    defects = []
    summary = {"registry_rows": len(rows), "hidden0": 0, "hidden1": 0,
               "hidden0_with_chat": 0}
    for row in rows:
        computed = count_sessions(conn, row["project_id"])
        flags = row_flags(row, computed)
        if row["hidden"]:
            summary["hidden1"] += 1
        else:
            summary["hidden0"] += 1
            if computed >= 1:
                summary["hidden0_with_chat"] += 1
        if flags:
            defects.append({"project_id": row["project_id"],
                            "name": row.get("display_name"),
                            "workspace_dir": row.get("workspace_dir"),
                            "hidden": row["hidden"],
                            "session_count": row["session_count"],
                            "computed_count": computed,
                            "flags": flags})
    orphan_dir_count = 0
    stray_dir_count = 0
    if args.scan_root:
        scanned = scan_project_dirs(args.scan_root, args.scan_depth)
        by_dir = {}
        for row in rows:
            wd = row.get("workspace_dir")
            if wd:
                by_dir[os.path.normcase(os.path.abspath(wd))] = row
        for d in sorted(scanned):
            ref = by_dir.get(os.path.normcase(d))
            if ref is None:
                stray_dir_count += 1
                defects.append({"project_id": None, "name": None,
                                "workspace_dir": d, "hidden": None,
                                "flags": ["STRAY_DIR"]})
            elif ref["hidden"]:
                orphan_dir_count += 1
                defects.append({"project_id": ref["project_id"],
                                "name": ref.get("display_name"),
                                "workspace_dir": d, "hidden": 1,
                                "flags": ["ORPHAN_DIR"]})
        summary["orphan_dirs"] = orphan_dir_count
        summary["stray_dirs"] = stray_dir_count
    stale = getattr(conn, "stale_snapshot", False)
    print("AUDIT SUMMARY: %s" % json.dumps(summary, sort_keys=True))
    if stale:
        print("WARNING: read via immutable fallback; snapshot may be stale")
    for d in defects:
        print("DEFECT %s %s %s" % (
            json.dumps(d.get("project_id")), d.get("name") or "",
            ",".join(d["flags"])))
    ok = not defects
    print("AUDIT: %s" % ("PASS" if ok else "FAIL (%d defect entries)" % len(defects)))
    return 0 if ok else 1


def find_row_for_dir(conn, target: str):
    target_norm = os.path.normcase(os.path.abspath(target))
    for row in read_registry(conn):
        wd = row.get("workspace_dir")
        if wd and os.path.normcase(os.path.abspath(wd)) == target_norm:
            return row
    return None


def cmd_plan(conn, args) -> int:
    target = os.path.abspath(os.path.expanduser(args.dir))
    if not os.path.isdir(target):
        print("PLAN: FAIL (folder does not exist: %s)" % target, file=sys.stderr)
        return 2
    name = args.name or os.path.basename(target.rstrip("/\\"))
    row = find_row_for_dir(conn, target)
    computed = count_sessions(conn, row["project_id"]) if row else 0
    row_state = "missing"
    if row is not None:
        row_state = "hidden" if row["hidden"] else "visible"
    steps = []
    if row is None or row["hidden"]:
        steps.append({"tool": "project_create",
                      "arguments": {"name": name, "workspace_dir": target}})
    if row is None or row["hidden"] or computed < 1:
        steps.append({"tool": "session_create",
                      "arguments": {
                          "content": INIT_CHAT_CONTENT.format(name=name),
                          "project": target,
                          "title": "%s - Init" % name,
                      }})
    steps.append({"tool": "project_list", "arguments": {}})
    out = {
        "dir": target,
        "name": name,
        "state": {"folder_exists": True, "registry_row": row_state,
                  "session_count": row["session_count"] if row else 0,
                  "computed_count": computed,
                  "complete": row is not None and not row["hidden"] and computed >= 1},
        "steps": steps,
    }
    print(json.dumps(out, indent=2))
    return 0


def run_brain_checks(target: str):
    """Run the project-local brain toolchain; return (ok, details dict)."""
    brain_dir = os.path.join(target, ".projekt-brain")
    details = {"brain_dir": brain_dir}
    if not os.path.isdir(brain_dir):
        return False, details
    preflight = os.path.join(brain_dir, "tools", "brain-preflight.py")
    validator = os.path.join(brain_dir, "tools", "brain-validate.py")
    ok = True
    for mode in ("fast", "deep"):
        argv = [sys.executable, preflight, "--project-root", target]
        if mode == "fast":
            argv.append("--fast")
        if not os.path.isfile(preflight):
            ok = False
            details["preflight_" + mode] = "missing tool"
            continue
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=180)
        passed = "PREFLIGHT: PASS" in proc.stdout
        ok = ok and passed
        details["preflight_" + mode] = "PASS" if passed else "FAIL"
    if not os.path.isfile(validator):
        ok = False
        details["validate"] = "missing tool"
    else:
        proc = subprocess.run(
            [sys.executable, validator, "--brain-root", brain_dir],
            capture_output=True, text=True, timeout=180)
        passed = "FULL PASS" in proc.stdout
        ok = ok and passed
        details["validate"] = "PASS" if passed else "FAIL"
    return ok, details


def cmd_verify(conn, args) -> int:
    target = os.path.abspath(os.path.expanduser(args.dir))
    c1 = os.path.isdir(target)
    row = find_row_for_dir(conn, target)
    c2 = False
    extra = None
    if row is not None and not row["hidden"]:
        extra = row.get("extra_data_json")
        try:
            has_roots = bool(json.loads(extra).get("workspaceRoots")) if extra else False
        except (ValueError, TypeError):
            has_roots = False
        c2 = row.get("project_kind") == "workspace" and has_roots
    computed = count_sessions(conn, row["project_id"]) if row else 0
    c3 = c1 and computed >= 1 and computed == (row["session_count"] if row else 0)
    if args.no_brain:
        c4, brain_details = True, {"skipped": True}
    else:
        c4, brain_details = run_brain_checks(target)
    git_ok, remote_ok = None, None
    if not args.no_git:
        proc = subprocess.run(
            ["git", "-C", target, "ls-files", "--", ".projekt-brain"],
            capture_output=True, text=True, timeout=60)
        git_ok = proc.returncode == 0 and bool(proc.stdout.strip())
    if not args.no_remote:
        proc = subprocess.run(
            ["git", "-C", target, "ls-remote", "--heads", "origin", "master"],
            capture_output=True, text=True, timeout=60)
        remote_ok = proc.returncode == 0 and bool(proc.stdout.strip())
    out = {
        "dir": target,
        "criteria": {
            "c1_folder_exists": c1,
            "c2_registry_row": c2,
            "c3_at_least_one_chat": c3,
            "c4_brain_valid": c4,
            "git_tracks_brain": git_ok,
            "remote_has_master": remote_ok,
        },
        "session_count": computed,
        "brain": brain_details,
        "ok": c1 and c2 and c3 and c4,
    }
    print(json.dumps(out, indent=2))
    print("VERIFY: %s" % ("PASS" if out["ok"] else "FAIL"))
    return 0 if out["ok"] else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only project registry diagnostics and plan emitter.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="tabular overview of all projects")

    p_audit = sub.add_parser("audit", help="defect-class report")
    p_audit.add_argument("--scan-root", default=None,
                         help="root to scan for project folders on disk")
    p_audit.add_argument("--scan-depth", type=int, default=5,
                         help="max directory depth for the disk scan")

    p_plan = sub.add_parser("plan", help="emit host-tool steps for one folder")
    p_plan.add_argument("--dir", required=True, help="absolute project folder")
    p_plan.add_argument("--name", default=None,
                        help="display name (default: folder basename)")

    p_verify = sub.add_parser("verify", help="check criteria 1-4 for one folder")
    p_verify.add_argument("--dir", required=True, help="absolute project folder")
    p_verify.add_argument("--no-brain", action="store_true",
                          help="skip brain preflight/validate checks")
    p_verify.add_argument("--no-git", action="store_true",
                          help="skip the git tracking check")
    p_verify.add_argument("--no-remote", action="store_true",
                          help="skip the git remote check")

    args = parser.parse_args(argv)
    conn = open_readonly()
    try:
        if args.cmd == "list":
            return cmd_list(conn)
        if args.cmd == "audit":
            return cmd_audit(conn, args)
        if args.cmd == "plan":
            return cmd_plan(conn, args)
        if args.cmd == "verify":
            return cmd_verify(conn, args)
        return 2
    except RegistryError as exc:
        print("REGISTRY: ERROR %s" % exc, file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
