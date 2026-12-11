#!/usr/bin/env python3
"""Write lock for one project brain: atomic acquire, validated release, recovery.

Rules (replaces the old --force overwrite):
  * acquire  - one atomic step (mkdir + owner.yaml), never overwrites a holder
  * guard    - a lock held by another session is reported, never taken over
  * release  - validates first and only releases on FULL PASS; a FAIL keeps the
               lock and demands re-work (repair, validate again, then release)
  * recover  - releases a stuck lock only when the caller names the recorded
               owner exactly; no --force flag exists any more

Usage:
    python3 tools/brain-lock.py --brain-root . status
    python3 tools/brain-lock.py --brain-root . acquire --session <id> --task "<...>"
    python3 tools/brain-lock.py --brain-root . release --session <id>
    python3 tools/brain-lock.py --brain-root . recover --confirm "<owner>"
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import socket
import time
import subprocess
import sys
from pathlib import Path

def _messages():
    """German agent-facing texts live in messages.yaml (code stays English)."""
    path = Path(__file__).resolve().parent / "brain-messages.py"
    try:
        from importlib.machinery import SourceFileLoader

        return SourceFileLoader("brain_messages_lock", str(path)).load_module()
    except Exception:
        return None


_MESSAGES = _messages()
REWORK = (_MESSAGES.get("rework") if _MESSAGES
          else "RE-WORK: validation failed; repair, validate again, keep the lock.")



def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def owner_fields(text: str) -> dict:
    fields = {}
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if match:
            fields[match.group(1)] = match.group(2).strip().strip("\"'")
    return fields


def read_owner(lock: Path) -> tuple[str, dict]:
    owner = lock / "owner.yaml"
    if not owner.is_file():
        return "", {}
    try:
        text = owner.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", {}
    fields = owner_fields(text)
    return text, fields


def holder_id(fields: dict) -> str:
    return str(fields.get("session") or fields.get("actor") or "(unknown)")


def remove_lock(lock: Path, attempts: int = 40) -> tuple[bool, str]:
    """Remove a lock directory, tolerating Windows sharing violations.

    A concurrent reader keeps owner.yaml open; Windows then refuses the delete
    with PermissionError. Retrying with a short backoff closes that race instead
    of leaving a lock behind.
    """
    last = ""
    for attempt in range(attempts):
        try:
            if not lock.exists():
                return True, ""
            owner_file = lock / "owner.yaml"
            if owner_file.is_file():
                owner_file.unlink()
            for child in lock.iterdir():
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
            lock.rmdir()
            return True, ""
        except FileNotFoundError:
            return True, ""
        except OSError as exc:
            last = type(exc).__name__
            time.sleep(0.01 + 0.005 * (attempt % 8))
    return False, last or "unknown"


def lock_age(fields: dict):
    """Minutes since the lock was acquired, or None when unknown."""
    stamp = str(fields.get("acquired_at") or "")
    if not stamp:
        return None
    try:
        when = dt.datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    delta = dt.datetime.now(dt.timezone.utc) - when
    return int(delta.total_seconds() // 60)


def pid_alive(pid: str) -> bool:
    """True when the recorded process still exists (platform tolerant)."""
    try:
        number = int(pid)
    except ValueError:
        return False
    try:
        if os.name == "nt":
            done = subprocess.run(["tasklist", "/FI", "PID eq " + str(number), "/NH"],
                                  capture_output=True, text=True, timeout=10)
            return str(number) in (done.stdout or "")
        os.kill(number, 0)
        return True
    except Exception:
        return False


def acquire(brain: Path, session: str, task: str = "") -> int:
    lock = brain / ".write-lock"
    if lock.is_dir():
        text, fields = read_owner(lock)
        holder = holder_id(fields)
        if holder == session:
            print("LOCK: already held by this session (" + session + ")")
            return 0
        print("LOCK: held by " + holder + " - not taken over.")
        if text.strip():
            print(text.strip())
        print("Parallel session guard: do not write, report the conflict. "
              "A stuck lock is released with: recover --confirm \"" + holder + "\"")
        return 3
    try:
        lock.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        print("LOCK: race lost - another session acquired it first.")
        return 3
    except OSError as exc:
        print("LOCK: cannot create lock (" + type(exc).__name__ + ")")
        return 2
    owner = lock / "owner.yaml"
    body = (
        "session: " + session + "\n"
        "actor: " + session + "\n"
        "acquired_at: \"" + now_iso() + "\"\n"
        "task: \"" + str(task).replace('"', "'")[:200] + "\"\n"
        "pid: " + str(os.getpid()) + "\n"
        "host: " + socket.gethostname() + "\n"
    )
    try:
        owner.write_text(body, encoding="utf-8", newline="\n")
    except OSError as exc:
        shutil.rmtree(lock, ignore_errors=True)
        print("LOCK: owner could not be written, lock rolled back (" + type(exc).__name__ + ")")
        return 2
    print("LOCK: acquired by " + session)
    return 0


def validate(brain: Path, session: str) -> tuple[bool, str]:
    script = brain / "tools" / "brain-validate.py"
    if not script.is_file():
        # Fail-closed: no release without a proven FULL PASS.
        return False, "no validator in this brain - repair tools/ before releasing"
    try:
        done = subprocess.run(
            [sys.executable, str(script), "--brain-root", str(brain),
             "--lock-session", session],
            capture_output=True, text=True, timeout=60,
        )
    except Exception as exc:
        # Fail-closed: an unrunnable validator must not release a write lock.
        return False, "validator unavailable (" + type(exc).__name__ + ") - lock kept"
    output = ((done.stdout or "") + (done.stderr or "")).strip()
    return done.returncode == 0, output


def release(brain: Path, session: str) -> int:
    lock = brain / ".write-lock"
    if not lock.is_dir():
        print("LOCK: none")
        return 0
    text, fields = read_owner(lock)
    holder = holder_id(fields)
    if session and holder not in ("(unknown)", session):
        print("LOCK: held by " + holder + " - release refused for " + session)
        return 3
    sid = session or holder
    ok, output = validate(brain, sid)
    if not ok:
        print(REWORK)
        print(output[-800:])
        return 2
    owner = lock / "owner.yaml"
    try:
        if owner.is_file():
            owner.write_text(text + "released_at: \"" + now_iso() + "\"\n",
                             encoding="utf-8", newline="\n")
    except OSError:
        pass
    removed, reason = remove_lock(lock)
    if not removed:
        print("LOCK: release could not remove the lock (" + reason + "); "
              "retry, or recover --confirm \"" + holder + "\"")
        return 2
    print("LOCK: released after FULL PASS (" + (sid or "unknown session") + ")")
    return 0


def append_event(brain: Path, actor: str, summary: str) -> None:
    """Append one recovery event inside the events list (never after the file)."""
    log = brain / "log.yaml"
    if not log.is_file():
        return
    text = log.read_text(encoding="utf-8", errors="replace")
    ids = re.findall(r"^\s*-\s+id:\s*(evt_\d+)", text, re.M)
    next_id = "evt_" + str(len(ids) + 1).zfill(4)
    entry = (
        "  - id: " + next_id + "\n"
        "    timestamp: \"" + now_iso() + "\"\n"
        "    action: recovery\n"
        "    actor: " + actor + "\n"
        "    summary: \"" + summary.replace('"', "'") + "\"\n"
        "    knowledge_refs: []\n"
        "    source_refs: []\n"
    )
    if re.search(r"^events:\s*\[\]\s*$", text, re.M):
        text = re.sub(r"^events:\s*\[\]\s*$", "events:\n" + entry.rstrip("\n"),
                      text, count=1, flags=re.M)
    elif re.search(r"^events:\s*$", text, re.M):
        lines = text.splitlines()
        start = next(i for i, line in enumerate(lines) if re.match(r"^events:\s*$", line))
        end = len(lines)
        for index in range(start + 1, len(lines)):
            if lines[index] and not lines[index].startswith((" ", "\t")):
                end = index
                break
        block = entry.rstrip("\n").splitlines()
        lines[end:end] = block
        text = "\n".join(lines) + "\n"
    else:
        text = text.rstrip("\n") + "\nevents:\n" + entry
    log.write_text(text, encoding="utf-8", newline="\n")


def recover(brain: Path, confirm: str, reason: str = "") -> int:
    lock = brain / ".write-lock"
    if not lock.is_dir():
        print("LOCK: none")
        return 0
    text, fields = read_owner(lock)
    holder = holder_id(fields)
    if confirm.strip() != holder:
        print("FAIL: --confirm must name the recorded owner exactly (" + holder + ")",
              file=sys.stderr)
        return 2
    removed, reason = remove_lock(lock)
    if not removed:
        print("LOCK: recovery failed (" + reason + ")")
        return 2
    append_event(brain, "brain-lock", "stuck lock released (owner " + holder + ")"
                 + (": " + reason if reason else ""))
    print("LOCK: recovered from " + holder + " (logged)")
    return 0


def status(brain: Path) -> int:
    lock = brain / ".write-lock"
    if not lock.exists():
        print("LOCK: none")
        return 0
    if not lock.is_dir():
        print("LOCK: INVALID (path is not a directory)")
        return 2
    text, fields = read_owner(lock)
    print("LOCK: present")
    print("owner: " + holder_id(fields))
    if text.strip():
        print(text.strip())
    age = lock_age(fields)
    if age is not None:
        print("age: " + str(age) + " min")
    pid = str(fields.get("pid") or "")
    if pid:
        print("process: pid " + pid + " " + ("alive" if pid_alive(pid) else "not running"))
    print("reads are not blocked: recall, core context and normal work continue; "
          "only brain writes wait.")
    print("ACTION: none (read-only). Release with: release --session <id>; "
          "a stuck lock with: recover --confirm \"" + holder_id(fields) + "\"")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--brain-root", type=Path, default=Path("."))
    parser.add_argument("--force", action="store_true",
                        help="removed; use recover --confirm <owner>")
    parser.add_argument("--confirm", default=None)
    parser.add_argument("--session", default="")
    parser.add_argument("--task", default="")
    parser.add_argument("--reason", default="")
    parser.add_argument("command", nargs="?", default="status",
                        choices=("status", "acquire", "release", "recover"))
    args = parser.parse_args()
    brain = args.brain_root.expanduser().resolve()

    if args.force:
        print("FAIL: --force was removed. A lock is released only by naming its owner: "
              "recover --confirm \"<owner>\". Held-up writes are not overwritten.",
              file=sys.stderr)
        return 2

    if args.command == "acquire":
        if not args.session:
            print("FAIL: acquire needs --session <id>", file=sys.stderr)
            return 2
        return acquire(brain, args.session, args.task)
    if args.command == "release":
        return release(brain, args.session)
    if args.command == "recover":
        if not args.confirm:
            print("FAIL: recover needs --confirm <owner>", file=sys.stderr)
            return 2
        return recover(brain, args.confirm, args.reason)
    return status(brain)


if __name__ == "__main__":
    raise SystemExit(main())
