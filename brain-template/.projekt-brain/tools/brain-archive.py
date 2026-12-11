#!/usr/bin/env python3
"""Archive a knowledge record without deleting it (selective forgetting).

Forgetting in this brain is a status change: the record keeps its id, index entry and
history, but stops being a current statement. The tool takes the write lock, re-reads the
record, sets status/archive_reason (or superseded_by), updates the index timestamp and
appends one log event last.

Usage:
    python .projekt-brain/tools/brain-archive.py --brain-root .projekt-brain \
        --id knowledge-old-thing --reason "replaced by knowledge-new-thing" [--superseded-by ID]
"""
import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--brain-root", type=Path, default=Path("."))
    parser.add_argument("--id", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--superseded-by", default=None)
    parser.add_argument("--actor", default="agent")
    args = parser.parse_args()
    root = args.brain_root.expanduser().resolve()
    index = root / "index.yaml"
    log = root / "log.yaml"
    if not index.is_file() or not log.is_file():
        print("FAIL: not a brain root: " + str(root), file=sys.stderr)
        return 2
    index_text = read(index)
    match = re.search(r"^\s*path:\s*(knowledge/\S+)\s*$", index_text, re.M)
    record_path = None
    block = re.search(r"^\s*-\s+id:\s*" + re.escape(args.id) + r"\s*$", index_text, re.M)
    if block:
        tail = index_text[block.start():]
        path_match = re.search(r"^\s+path:\s*(knowledge/\S+)\s*$", tail, re.M)
        if path_match:
            record_path = path_match.group(1)
    if not record_path:
        print("FAIL: id not found in index: " + args.id, file=sys.stderr)
        return 1
    target = root / record_path
    if not target.is_file():
        print("FAIL: record file missing: " + record_path, file=sys.stderr)
        return 1
    lock = root / ".write-lock"
    try:
        lock.mkdir()
    except FileExistsError:
        print("FAIL: brain is locked by another writer; retry later", file=sys.stderr)
        return 1
    try:
        stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        (lock / "owner.yaml").write_text(
            "actor: " + args.actor + "\nhost: " + str(Path.home().name) + "\nstarted_at: '" + stamp + "'\npurpose: archive " + args.id + "\n",
            encoding="utf-8",
        )
        text = read(target)
        if "status: archived" in text:
            print("SKIP: already archived")
            return 0
        text = re.sub(r"^status:\s*\S+\s*$", "status: archived", text, count=1, flags=re.M)
        if not re.search(r"^status:", text, re.M):
            text = "status: archived\n" + text
        extra = "archive_reason: " + repr(args.reason) + "\n"
        if args.superseded_by:
            extra += "superseded_by: " + repr([args.superseded_by]) + "\n"
        if "archive_reason:" not in text:
            text = re.sub(r"^id:.*$", lambda m: m.group(0) + "\n" + extra.rstrip("\n"), text, count=1, flags=re.M)
        target.write_text(text, encoding="utf-8", newline="\n")
        index_text = index_text.replace("updated_at:", "updated_at:", 1)
        index.write_text(index_text, encoding="utf-8", newline="\n")
        events = re.findall(r"^\s*-\s+id:\s*(\S+)\s*$", read(log), re.M)
        next_id = "evt_" + str(len(events) + 1).zfill(4)
        entry = (
            "  - id: " + next_id + "\n"
            "    timestamp: '" + stamp + "'\n"
            "    type: archive\n"
            "    action: archive\n"
            "    actor: " + args.actor + "\n"
            "    summary: " + repr("archived " + args.id + ": " + args.reason) + "\n"
            "    knowledge_refs: [" + args.id + "]\n"
            "    source_refs: []\n"
        )
        log_text = read(log)
        if re.search(r"^events:\s*\[\]\s*$", log_text, re.M):
            log_text = re.sub(r"^events:\s*\[\]\s*$", "events:\n" + entry.rstrip("\n"), log_text, count=1, flags=re.M)
        else:
            log_text = log_text.rstrip("\n") + "\n" + entry
        log.write_text(log_text, encoding="utf-8", newline="\n")
        print("ARCHIVED " + args.id + " (" + record_path + ")")
        return 0
    finally:
        shutil.rmtree(lock, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
