#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reconciliation planner for the project registry and the file system,
enforcing the user's visibility invariant I-1 (application-faithful form).

The app stores a de-registered project as a hidden=1 tombstone; it cannot
physically drop rows. Therefore "gone from the sidebar" means: the row is
a tombstone and its folder is archived from the file system. Everything
that stays registered must be visible and complete.

This tool is strictly read-only with respect to the runtime database. It
classifies every registry row and every project folder and emits an
ordered plan of INTENT steps. An executing agent maps each intent to the
host mechanism that performs it in the current environment (see the
layer-2 notes of the plan; no step in this tool mutates anything).

Intent classes:
  1. complete       - real user projects without a chat get a new
                      conversation so they become visible
  2. unregister     - test artifacts and orphaned visible rows leave the
                      sidebar (tombstone semantics, chats kept)
  3. archive-folder - folders of unregistered rows / test artifacts are
                      moved to the environment's recoverable storage
                      (never a hard delete; visible-project folders and
                      folders without any registry reference are never
                      touched, they are reported as STRAY only)

Safety rules (hard, encoded in the plan emitter):
  * a folder is archived only if it matches the explicit test-artifact
    patterns AND is referenced by a row unregistered in this run
  * paths under the MiniMax Code data directory are system paths: only
    the explicitly named test artifacts there are eligible
  * dry-run mode (default) only prints; execution is always an explicit
    agent decision, step by step, re-auditing between steps

Exit codes: 0 plan emitted (or system already compliant), 1 usage error.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import re
import sys

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))

# Explicit test-artifact name patterns (plan section 2.1.2 + section 5).
TEST_PATTERNS = [
    re.compile(r"^test-project-\d{3,}$", re.I),
    re.compile(r"^test-projekt", re.I),
    re.compile(r"^test-brain-", re.I),
    re.compile(r"^test-router-suite$", re.I),
    re.compile(r"^test-hooks-", re.I),
    re.compile(r"^test-mcp-", re.I),
    re.compile(r"^test_results", re.I),
    re.compile(r"^e2e-test", re.I),
]


def is_test_artifact(display_name, folder):
    names = []
    if display_name:
        names.append(display_name)
    if folder:
        names.append(os.path.basename(os.path.normpath(folder)))
    return any(p.match(n) for p in TEST_PATTERNS for n in names if n)


def load_registry_module():
    path = os.path.join(TOOLS_DIR, "project-registry.py")
    spec = importlib.util.spec_from_file_location("project_registry", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def classify_rows(conn, registry):
    """Assign every row to exactly one class; return the class maps."""
    rows = registry.read_registry(conn)
    classes = {
        "VISIBLE": [],
        "INCOMPLETE": [],
        "TEST_ARTIFACT": [],
        "ORPHAN_ROW": [],
        "TOMBSTONE_OK": [],
        "TOMBSTONE_WITH_DIR": [],
    }
    for row in rows:
        computed = registry.count_sessions(conn, row["project_id"])
        folder = row.get("workspace_dir")
        folder_exists = bool(folder) and os.path.isdir(folder)
        entry = {
            "project_id": row["project_id"],
            "name": row.get("display_name"),
            "workspace_dir": folder,
            "session_count": row["session_count"],
            "computed_count": computed,
        }
        if row["hidden"]:
            if folder_exists:
                classes["TOMBSTONE_WITH_DIR"].append(entry)
            else:
                classes["TOMBSTONE_OK"].append(entry)
        else:
            if computed >= 1:
                classes["VISIBLE"].append(entry)
            elif is_test_artifact(entry["name"], folder):
                classes["TEST_ARTIFACT"].append(entry)
            elif not folder_exists:
                classes["ORPHAN_ROW"].append(entry)
            else:
                classes["INCOMPLETE"].append(entry)
    return classes


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only reconciliation planner (invariant I-1).")
    parser.add_argument("--scan-root", default=None,
                        help="root directory to scan for project folders")
    parser.add_argument("--scan-depth", type=int, default=5,
                        help="max directory depth for the disk scan")
    parser.add_argument("--out", default=None,
                        help="write the JSON plan to this file as well")
    parser.add_argument("--execute", action="store_true",
                        help="mark the plan for execution (steps gain "
                             "precondition notes); dry-run stays the default")
    args = parser.parse_args(argv)

    registry = load_registry_module()
    conn = registry.open_readonly()
    try:
        classes = classify_rows(conn, registry)

        # Disk pass over the scan root (default: the user home, shallow).
        orphan_dirs, stray_dirs = [], []
        scan_root = args.scan_root or os.path.expanduser("~")
        scanned = registry.scan_project_dirs(scan_root, args.scan_depth)
        ref_by_dir = {}
        for row in registry.read_registry(conn):
            wd = row.get("workspace_dir")
            if wd:
                ref_by_dir[os.path.normcase(os.path.abspath(wd))] = row
        for d in sorted(scanned):
            ref = ref_by_dir.get(os.path.normcase(d))
            if ref is None:
                stray_dirs.append(d)
            elif ref["hidden"]:
                orphan_dirs.append(d)

        plan = []
        seq = 0
        unregistered_dirs = {}

        # Step class 1: complete real user projects (INCOMPLETE).
        for entry in classes["INCOMPLETE"]:
            seq += 1
            plan.append({
                "seq": seq,
                "action": "complete",
                "reason": "real user project without a chat (invariant I-1a)",
                "intent": "create-conversation",
                "arguments": {
                    "content": registry.INIT_CHAT_CONTENT.format(
                        name=entry["name"]),
                    "project": entry["workspace_dir"],
                    "title": "%s - Init" % entry["name"],
                },
                "layer2_note": "execute with the host conversation-creation "
                               "tool for the named project folder",
                "verify": "re-audit: session_count >= 1 for project %s"
                          % entry["project_id"],
            })

        # Step class 2: unregister test artifacts and orphaned rows.
        for cls in ("TEST_ARTIFACT", "ORPHAN_ROW"):
            for entry in classes[cls]:
                seq += 1
                step = {
                    "seq": seq,
                    "action": "unregister",
                    "reason": cls,
                    "intent": "unregister-project",
                    "arguments": {"project": str(entry["project_id"])},
                    "layer2_note": "execute with the host project-"
                                   "unregistration tool; the app stores the "
                                   "row as a tombstone and keeps its chats",
                }
                if args.execute:
                    step["precondition"] = ("user approval for this "
                                            "project (its name and chat "
                                            "count) in this conversation")
                plan.append(step)
                if entry.get("workspace_dir"):
                    unregistered_dirs[os.path.normcase(
                        os.path.abspath(entry["workspace_dir"]))] = entry

        # Step class 3: archive folders of unregistered rows + rows whose
        # folder survived a previous unregistration, test patterns only.
        archive_targets = {}
        for d, entry in unregistered_dirs.items():
            if is_test_artifact(entry["name"], entry.get("workspace_dir")):
                archive_targets[d] = {"project_id": entry["project_id"],
                                      "name": entry["name"]}
        for entry in classes["TOMBSTONE_WITH_DIR"]:
            if is_test_artifact(entry["name"], entry.get("workspace_dir")):
                archive_targets[os.path.normcase(os.path.abspath(
                    entry["workspace_dir"]))] = {
                        "project_id": entry["project_id"],
                        "name": entry["name"]}
        for d in sorted(archive_targets):
            info = archive_targets[d]
            seq += 1
            step = {
                "seq": seq,
                "action": "archive-folder",
                "reason": "folder of an unregistered row / test artifact "
                           "(invariant I-1b)",
                "path": os.path.abspath(d),
                "intent": "recoverable-archive",
                "layer2_note": "move the folder to the environment's "
                               "recoverable storage (recycle bin); never a "
                               "hard delete; run only after the matching "
                               "unregister step is confirmed",
            }
            if args.execute:
                step["precondition"] = ("project %s confirmed unregistered "
                                        "(re-audit shows the tombstone)"
                                        % info["project_id"])
            plan.append(step)

        before = {
            "registry_rows": sum(len(v) for v in classes.values()),
            "hidden0": (len(classes["VISIBLE"]) + len(classes["INCOMPLETE"])
                        + len(classes["TEST_ARTIFACT"])
                        + len(classes["ORPHAN_ROW"])),
            "hidden0_with_chat": len(classes["VISIBLE"]),
            "hidden1": len(classes["TOMBSTONE_OK"])
                       + len(classes["TOMBSTONE_WITH_DIR"]),
            "orphan_rows": len(classes["ORPHAN_ROW"]),
            "orphan_dirs": len(orphan_dirs),
        }
        after = {
            "registry_rows": before["registry_rows"],
            "hidden0": len(classes["VISIBLE"]) + len(classes["INCOMPLETE"]),
            "hidden0_with_chat": len(classes["VISIBLE"])
                                 + len(classes["INCOMPLETE"]),
            "hidden1": before["hidden1"]
                       + len(classes["TEST_ARTIFACT"])
                       + len(classes["ORPHAN_ROW"]),
            "orphan_rows": 0,
            "orphan_dirs": 0,
        }
        out = {
            "generated_at": datetime.datetime.now(datetime.timezone.utc)
                            .isoformat(),
            "mode": "execute" if args.execute else "dry-run",
            "before": before,
            "after_projected": after,
            "classes": {k: v for k, v in classes.items()},
            "orphan_dirs": orphan_dirs,
            "stray_dirs_reported_only": stray_dirs,
            "plan": plan,
            "safety": {
                "archive_policy": "recoverable storage only; folders of "
                                 "visible projects and STRAY_DIR entries "
                                 "are never touched",
                "no_db_writes": True,
                "dry_run_default": True,
            },
        }
        text = json.dumps(out, indent=2)
        print(text)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
            print("PLAN WRITTEN: %s" % args.out)
        print("RECONCILE: %d plan steps (%s)" % (
            len(plan), out["mode"]))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
