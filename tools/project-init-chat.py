#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""project-init-chat.py - Layer-1 payload generator for the project init chat.

Registration of a project is a two-step process on the application side:
step 1 registers the project row, step 2 creates the first countable
conversation, which is what keeps the project visible on phone and remote.
This script generates the step-2 payload. It never executes it: the payload
is an intent that the agent maps to the host tool that creates a
conversation bound to the project folder.

Modes:
  CLI   python project-init-chat.py --project <folder> [--name NAME] [--title TITLE]
  HOOK  <json> python project-init-chat.py        (stdin JSON of a project_create
                                                   PostToolUse event)

Output: one JSON line
  {"intent": "create-conversation", "status": "required|complete|unknown",
   "chat_count": N, "arguments": {...}}
The arguments are exactly the host-tool arguments for creating one
conversation bound to the project (never two project parameters at once).

Exit code is always 0 in hook mode: a generator must never break the
conversation that just created a project.
"""
import json
import os
import re
import sys
from pathlib import Path

INTENT = "create-conversation"


def force_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def read_stdin_json():
    try:
        raw = sys.stdin.buffer.read()
    except Exception:
        return {}
    if not raw:
        return {}
    text = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(encoding)
            break
        except Exception:
            continue
    if text is None:
        return {}
    text = text.strip()
    start = text.find("{")
    if start < 0:
        return {}
    try:
        data = json.loads(text[start:])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def database_path():
    home = Path(os.path.expanduser("~"))
    return home / ".minimax" / "v2" / "sqlite" / "runtime-state.sqlite"


def count_chats_for_workspace(workspace_dir):
    """Read-only count of countable conversations of the project whose
    workspace_dir matches. Mirrors the trigger definition of the project
    aggregate maintenance. Returns None when the database is unavailable.
    """
    try:
        import sqlite3
        db = database_path()
        if not db.is_file():
            return None
        uri = "file:" + str(db).replace("\\", "/") + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            cur = conn.execute(
                "SELECT COUNT(*) FROM local_runtime_sessions s "
                "JOIN local_runtime_projects p ON p.project_id = s.project_id "
                "WHERE p.hidden = 0 "
                "AND lower(replace(p.workspace_dir, char(92), char(47))) = "
                "lower(replace(?, char(92), char(47))) "
                "AND s.columnar_version = 3 AND s.archived = 0 "
                "AND s.visibility <> 'hidden' "
                "AND s.session_kind NOT IN ('peek','channel','cron') "
                "AND s.parent_session_id IS NULL",
                (str(workspace_dir),))
            return int(cur.fetchone()[0])
        finally:
            conn.close()
    except Exception:
        return None


def init_content(project_name):
    return (
        "Dies ist der Initial-Chat des Projekts '" + project_name + "'. Er stellt sicher, "
        "dass das Projekt mindestens eine zaehlbare Konversation besitzt und damit in der "
        "Leiste (Desktop, Handy, Remote) sichtbar bleibt. Weitere Aktionen sind in diesem "
        "Chat nicht erforderlich - antworte einfach: 'Projekt " + project_name
        + " initialisiert'."
    )


def build_payload(project_name, workspace_dir, title, chats):
    arguments = {
        "content": init_content(project_name),
        "project": str(workspace_dir),
        "title": title or ("Init: " + project_name),
    }
    status = "unknown"
    if chats is not None:
        status = "complete" if chats >= 1 else "required"
    result = {"intent": INTENT, "status": status, "chat_count": chats}
    if status != "complete":
        result["arguments"] = arguments
    return result


def run_cli(argv):
    name = None
    project = None
    title = None
    args = list(argv)
    while args:
        flag = args.pop(0)
        if flag == "--project" and args:
            project = args.pop(0)
        elif flag == "--name" and args:
            name = args.pop(0)
        elif flag == "--title" and args:
            title = args.pop(0)
        else:
            print("unknown flag: " + flag, file=sys.stderr)
            return 2
    if not project:
        print("usage: project-init-chat.py --project <folder> [--name NAME] [--title TITLE]",
              file=sys.stderr)
        return 2
    folder = Path(os.path.expanduser(project))
    if name is None:
        name = folder.name.rstrip("/\\")
    chats = count_chats_for_workspace(str(folder))
    print(json.dumps(build_payload(name, str(folder), title, chats), ensure_ascii=False))
    return 0


def run_hook():
    data = read_stdin_json()
    if str(data.get("tool_name") or "") != "project_create":
        return 0
    tool_input = data.get("tool_input") or {}
    tool_result = data.get("tool_result") or {}
    if isinstance(tool_result, dict) and tool_result.get("error"):
        return 0
    name = tool_input.get("name")
    workspace = tool_input.get("workspace_dir")
    if not name or not workspace:
        return 0
    chats = count_chats_for_workspace(str(workspace))
    payload = build_payload(str(name), str(workspace), None, chats)
    if payload["status"] == "complete":
        return 0
    print(json.dumps(
        {"additionalContext": json.dumps(payload, ensure_ascii=False)},
        ensure_ascii=False))
    return 0


def main():
    force_utf8()
    args = [a for a in sys.argv[1:]]
    if args and args[0] == "--hook":
        return run_hook()
    if args:
        return run_cli(args)
    print("usage: project-init-chat.py --project <folder> [--name NAME] [--title TITLE]",
          file=sys.stderr)
    print("       project-init-chat.py --hook   (stdin JSON of a project_create event)",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
