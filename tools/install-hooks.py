# -*- coding: utf-8 -*-
"""install-hooks.py - write the global user hooks for the brain + router stack.

Writes exactly one file: <target>\\hooks.json (default %USERPROFILE%\\.minimax).
Foreign hooks are kept; our own entries are replaced in a fixed order with
brain-gate first. The file is byte-identical after a second run.

Usage:
  python install-hooks.py --target %USERPROFILE%\\.minimax
  python install-hooks.py --target ... --dry-run
  python install-hooks.py --target ... --remove
  python install-hooks.py --target ... --keep-project-hooks
"""
import argparse
import json
import os
import re
import shutil
import sys
import time

MANAGED = {
    "attribution-hook.py", "router-hook.py", "skill-router.py",
    "subagent-route.py", "stop-guard.py", "brain-gate.py",
}
PROJECT_HOOK_FILES = ("hooks.json", "brain-gate.py")


def script_of(command):
    tokens = str(command or "").replace('"', " ").split()
    for token in reversed(tokens):
        if token.lower().endswith(".py"):
            return os.path.basename(token)
    return ""


def command_for(tools, script, args=()):
    path = os.path.join(tools, script)
    parts = ['python', '"' + path + '"'] + list(args)
    if script == "brain-gate.py":
        # Live global hooks carry --global: the gate applies to every session
        # and resolves the project root from the payload CWD.
        parts.append("--global")
    return " ".join(parts)


def handler(tools, name, script, args=(), timeout=8, matcher=None):
    entry = {
        "type": "command",
        "name": name,
        "command": command_for(tools, script, args),
        "commandWindows": command_for(tools, script, args),
        "timeout": timeout,
    }
    group = {"hooks": [entry]}
    if matcher:
        group = {"matcher": matcher, "hooks": [entry]}
    return group


def layout(tools):
    return {
        "SessionStart": [
            handler(tools, "Brain Vertrag (SessionStart)", "brain-gate.py", ["session-start"], 10),
            handler(tools, "Modell-Attribution (SessionStart)", "attribution-hook.py", [], 8),
            handler(tools, "Modell-Routing (SessionStart)", "router-hook.py", [], 8),
            handler(tools, "Skill-Routing (SessionStart)", "skill-router.py", [], 8),
        ],
        "UserPromptSubmit": [
            handler(tools, "Brain Erinnerung (jede Anfrage)", "brain-gate.py", ["user-prompt"], 8),
            handler(tools, "Modell-Attribution (jede Anfrage)", "attribution-hook.py", [], 8),
            handler(tools, "Modell-Routing (jede Anfrage)", "router-hook.py", [], 8),
            handler(tools, "Skill-Routing (jede Anfrage)", "skill-router.py", [], 8),
        ],
        "SubagentStart": [
            handler(tools, "Brain Subagent", "brain-gate.py", ["subagent-start"], 10, "worker|verifier|explore"),
            handler(tools, "Skill-Routing (SubagentStart)", "subagent-route.py", [], 5, "worker|verifier|explore"),
        ],
        "PreToolUse": [
            handler(tools, "Brain Gate (Schreiben)", "brain-gate.py", ["pre-tool"], 10),
        ],
        "PostToolUse": [
            handler(tools, "Brain Validator (nach Schreiben)", "brain-gate.py", ["post-tool"], 8, "write|edit|bash"),
            handler(tools, "Auto Init-Chat (nach project_create)", "brain-gate.py",
                    ["post-project-create"], 10, "project_create"),
            handler(tools, "Sichtbarkeits-Pruefung (nach session_create)", "brain-gate.py",
                    ["post-session-create"], 10, "session_create"),
        ],
        "Stop": [
            handler(tools, "Stop-Guard (Luecke, Brain, Signatur)", "stop-guard.py", [], 8),
        ],
    }


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("hooks.json is not an object")
    data.setdefault("hooks", {})
    return data


def strip_ours(data):
    removed = 0
    hooks = data.get("hooks") or {}
    for event in list(hooks.keys()):
        groups = []
        for group in hooks[event]:
            kept = [h for h in group.get("hooks", []) if script_of(h.get("command")) not in MANAGED]
            removed += len(group.get("hooks", [])) - len(kept)
            if kept:
                group = dict(group)
                group["hooks"] = kept
                groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    return removed


def validate(data, target):
    problems = []
    text = json.dumps(data)
    # Six backslashes in the JSON text = three in the decoded command. Two
    # consecutive backslashes are the working live brain-gate form (Windows
    # treats \\ as one separator), so only three-plus are reported.
    if "\\\\\\\\\\\\" in text:
        problems.append("dreifache oder staerke Backslash-Escape in einem Kommando")
    count = 0
    for event, groups in data.get("hooks", {}).items():
        if not isinstance(groups, list):
            problems.append(event + " ist keine Liste")
            continue
        for group in groups:
            for hook in group.get("hooks", []):
                count += 1
                command = hook.get("command", "")
                if not command:
                    problems.append("leeres Kommando in " + event)
                    continue
                if re.search(r"\\{3,}", command):
                    problems.append("dreifache oder staerke Trenner: " + command[:80])
                if int(hook.get("timeout", 5)) > 10:
                    problems.append("Timeout > 10 s: " + command[:60])
                script = script_of(command)
                if script in MANAGED:
                    path = os.path.join(target, "tools", script)
                    if not os.path.isfile(path):
                        problems.append("Skript fehlt: " + path)
    if count > 64:
        problems.append("mehr als 64 Handler")
    return problems


def write_json(path, data):
    tmp = path + ".tmp-install"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)


def remove_project_hooks(project_root):
    """Neutralize project hook files that would double-run the global gate."""
    removed = []
    folder = os.path.join(project_root, ".minimax")
    for name in PROJECT_HOOK_FILES:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            backup = path + ".backup-global-" + time.strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, backup)
            os.remove(path)
            removed.append((os.path.basename(path), os.path.basename(backup)))
    return removed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), ".minimax"))
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep-project-hooks", action="store_true")
    parser.add_argument("--project", action="append", default=[],
                        help="Projektwurzel, deren Projekt-Hooks neutralisiert werden")
    args = parser.parse_args()

    target = os.path.abspath(os.path.expanduser(args.target))
    tools = os.path.join(target, "tools")
    hooks_path = os.path.join(target, "hooks.json")

    if not os.path.isdir(tools):
        print("FAIL: tools directory missing:", tools)
        return 1

    existing = load(hooks_path) if os.path.exists(hooks_path) else {"enabled": True, "hooks": {}}
    removed = strip_ours(existing)

    if args.remove:
        if args.dry_run:
            print("DRY-RUN: would remove %d own entries" % removed)
            return 0
        backup = hooks_path + ".backup-" + time.strftime("%Y%m%d-%H%M%S")
        if os.path.exists(hooks_path):
            shutil.copy2(hooks_path, backup)
        existing["enabled"] = True
        write_json(hooks_path, existing)
        print("removed own entries:", removed, "| backup:", os.path.basename(backup))
        return 0

    for event, groups in layout(tools).items():
        existing.setdefault("hooks", {})
        existing["hooks"][event] = groups + existing["hooks"].get(event, [])
    existing["enabled"] = True

    problems = validate(existing, target)
    if problems:
        for problem in problems:
            print("FAIL:", problem)
        return 1

    if args.dry_run:
        total = sum(len(g["hooks"]) for groups in existing["hooks"].values() for g in groups)
        print("DRY-RUN ok: %d events, %d handlers, %d replaced" % (len(existing["hooks"]), total, removed))
        return 0

    backup = None
    if os.path.exists(hooks_path):
        backup = hooks_path + ".backup-" + time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(hooks_path, backup)
    write_json(hooks_path, existing)

    print("hooks.json:", hooks_path)
    print("backup    :", os.path.basename(backup) if backup else "-")
    print("replaced  :", removed)
    for event, groups in existing["hooks"].items():
        for group in groups:
            for hook in group["hooks"]:
                print("  %-16s %s" % (event, hook["name"]))

    if not args.keep_project_hooks:
        for project in args.project:
            for name, backup_name in remove_project_hooks(os.path.abspath(project)):
                print("neutralized project hook %s (backup %s)" % (name, backup_name))

    verify = load(hooks_path)
    if json.dumps(verify, sort_keys=True) != json.dumps(existing, sort_keys=True):
        print("FAIL: verification mismatch after write")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print("FAIL:", repr(exc))
        sys.exit(1)
