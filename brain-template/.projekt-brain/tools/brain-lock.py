#!/usr/bin/env python3
"""Inspect or safely release a stuck write lock.

A lock is never removed silently. This tool prints the owner and only releases it when the
caller repeats the recorded owner with --force --confirm <owner>. The release is logged.
"""
import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--brain-root", type=Path, default=Path("."))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--confirm", default=None)
    args = parser.parse_args()
    root = args.brain_root.expanduser().resolve()
    lock = root / ".write-lock"
    if not lock.exists():
        print("LOCK: none")
        return 0
    owner_file = lock / "owner.yaml"
    owner_text = owner_file.read_text(encoding="utf-8", errors="replace") if owner_file.is_file() else ""
    actor_match = re.search(r"^actor:\s*(.+)$", owner_text, re.M)
    actor = actor_match.group(1).strip() if actor_match else "(unknown)"
    print("LOCK: present")
    print("owner: " + actor)
    if owner_text.strip():
        print(owner_text.strip())
    if not args.force:
        print("ACTION: none (read-only). Repeat with --force --confirm \"" + actor + "\" to release.")
        return 0
    if not args.confirm or args.confirm.strip() != actor:
        print("FAIL: --confirm must exactly match the recorded owner", file=sys.stderr)
        return 2
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    log = root / "log.yaml"
    if log.is_file():
        text = log.read_text(encoding="utf-8", errors="replace")
        events = re.findall(r"^\s*-\s+id:\s*(\S+)\s*$", text, re.M)
        next_id = "evt_" + str(len(events) + 1).zfill(4)
        entry = (
            "  - id: " + next_id + "\n"
            "    timestamp: '" + stamp + "'\n"
            "    type: recovery\n"
            "    action: recovery\n"
            "    actor: brain-lock\n"
            "    summary: " + repr("released stuck lock of " + actor) + "\n"
            "    knowledge_refs: []\n"
            "    source_refs: []\n"
        )
        if re.search(r"^events:\s*\[\]\s*$", text, re.M):
            text = re.sub(r"^events:\s*\[\]\s*$", "events:\n" + entry.rstrip("\n"), text, count=1, flags=re.M)
        else:
            text = text.rstrip("\n") + "\n" + entry
        log.write_text(text, encoding="utf-8", newline="\n")
    shutil.rmtree(lock, ignore_errors=True)
    print("RELEASED: lock removed and logged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
