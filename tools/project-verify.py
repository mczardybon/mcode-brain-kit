#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end acceptance for project registration (invariant I-1).

Checks the four registration criteria for one project folder and, in
system mode, the I-1a..d invariants over the whole registry plus the file
system. Designed as a cron/CI gate: exit 0 means compliant, exit 1 means
a violation that needs reconciliation.

Commands:
  --dir <abs>   criteria 1-4 for one project folder:
                c1 folder exists
                c2 registry row: hidden=0, kind=workspace, workspaceRoots
                c3 at least one countable conversation (trigger-consistent)
                c4 brain valid (preflight fast+deep, validator FULL PASS)
                plus: .projekt-brain tracked in git; remote has master
  --system      I-1a..d over all registry rows and the disk scan root:
                I-1a every hidden=0 row has session_count >= 1
                I-1b no project folder without a visible registry row
                I-1c hidden=1 rows are pure tombstones (no folder, no chats)
                I-1d no orphan rows and no orphan folders

Exit codes: 0 compliant, 1 violation found, 2 usage or environment error.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))


def load_registry_module():
    path = os.path.join(TOOLS_DIR, "project-registry.py")
    spec = importlib.util.spec_from_file_location("project_registry", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Registration acceptance gate (invariant I-1).")
    parser.add_argument("--dir", default=None,
                        help="project folder to check (criteria 1-4)")
    parser.add_argument("--system", action="store_true",
                        help="check I-1a..d over registry and disk")
    parser.add_argument("--scan-root", default=None,
                        help="disk scan root for --system (default: user home)")
    parser.add_argument("--scan-depth", type=int, default=5,
                        help="max directory depth for the disk scan")
    parser.add_argument("--no-brain", action="store_true",
                        help="skip brain checks for --dir")
    parser.add_argument("--no-git", action="store_true",
                        help="skip git checks for --dir")
    parser.add_argument("--no-remote", action="store_true",
                        help="skip the git remote check for --dir")
    args = parser.parse_args(argv)

    if not args.dir and not args.system:
        parser.print_help()
        return 2

    registry = load_registry_module()
    conn = registry.open_readonly()
    try:
        failures = []
        if args.dir:
            target = os.path.abspath(os.path.expanduser(args.dir))
            c1 = os.path.isdir(target)
            row = registry.find_row_for_dir(conn, target)
            c2 = False
            if row is not None and not row["hidden"]:
                extra = row.get("extra_data_json")
                try:
                    has_roots = bool(
                        json.loads(extra).get("workspaceRoots")) if extra else False
                except (ValueError, TypeError):
                    has_roots = False
                c2 = row.get("project_kind") == "workspace" and has_roots
            computed = registry.count_sessions(conn, row["project_id"]) if row else 0
            c3 = c1 and computed >= 1 and computed == (
                row["session_count"] if row else 0)
            if args.no_brain:
                c4, brain = True, {"skipped": True}
            else:
                c4, brain = registry.run_brain_checks(target)
            result = {"dir": target,
                      "criteria": {"c1_folder": c1, "c2_row": c2,
                                   "c3_chat": c3, "c4_brain": c4},
                      "computed_count": computed, "brain": brain}
            if not args.no_git:
                proc = subprocess.run(["git", "-C", target, "ls-files", "--",
                                       ".projekt-brain"],
                                      capture_output=True, text=True, timeout=60)
                result["git_tracks_brain"] = (
                    proc.returncode == 0 and bool(proc.stdout.strip()))
                failures.extend([k for k, v in result["criteria"].items()
                                  if not v] + (
                    ["git_tracks_brain"] if not result["git_tracks_brain"] else []))
            if not args.no_remote:
                proc = subprocess.run(["git", "-C", target, "ls-remote",
                                       "--heads", "origin", "master"],
                                      capture_output=True, text=True, timeout=60)
                result["remote_has_master"] = (
                    proc.returncode == 0 and bool(proc.stdout.strip()))
                failures.append("remote_has_master")
                if result["remote_has_master"]:
                    failures.remove("remote_has_master")
            print(json.dumps(result, indent=2))
        if args.system:
            rows = registry.read_registry(conn)
            i1a = []
            i1c = []
            for row in rows:
                computed = registry.count_sessions(conn, row["project_id"])
                flags = registry.row_flags(row, computed)
                if not row["hidden"] and "NO_CHAT" in flags:
                    i1a.append({"project_id": row["project_id"],
                                "name": row.get("display_name")})
                if row["hidden"] and "TOMBSTONE_WITH_DIR" in flags:
                    i1c.append({"project_id": row["project_id"],
                                "name": row.get("display_name")})
                if "ORPHAN_ROW" in flags:
                    i1a.append({"project_id": row["project_id"],
                                "name": row.get("display_name"),
                                "class": "ORPHAN_ROW"})
            i1b, i1d = [], []
            scan_root = args.scan_root or os.path.expanduser("~")
            scanned = registry.scan_project_dirs(scan_root, args.scan_depth)
            ref = {}
            for row in rows:
                if row.get("workspace_dir"):
                    ref[os.path.normcase(os.path.abspath(
                        row["workspace_dir"]))] = row
            for d in sorted(scanned):
                row = ref.get(os.path.normcase(d))
                if row is None:
                    i1d.append({"path": d, "class": "STRAY_DIR_REPORTED"})
                elif row["hidden"]:
                    i1b.append({"path": d, "project_id": row["project_id"]})
            system = {
                "I-1a_no_registered_invisible": i1a,
                "I-1b_no_folder_without_visible_row": i1b,
                "I-1c_tombstones_pure": i1c,
                "I-1d_no_orphans": i1d,
            }
            violations = [k for k, v in system.items() if v]
            print(json.dumps(
                {"I-1": {k: {"violations": len(v)} for k, v in system.items()},
                 "compliant": not violations,
                 "violating": violations}, indent=2))
            if violations:
                print("I-1 DETAIL: %s" % json.dumps(
                    {k: v for k, v in system.items() if v}, indent=2))
            if violations:
                return 1
        return 1 if failures else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
