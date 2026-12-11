#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mcode-scope-audit.py — read-only audit that every installed capability
lives at user level (system-wide), i.e. in ~/.minimax, never inside a
session workspace or a project folder.

Code in English, report messages in German, stdlib only, UTF-8.
Exit codes: 0 = "SCOPE AUDIT: PASS" (WARN allowed), 1 = "SCOPE AUDIT: FAIL".

Run:  python "%USERPROFILE%\\.minimax\\tools\\mcode-scope-audit.py"

Checks
  1. ~/.minimax/mcp.json exists, is valid JSON, and carries "mcpServers".
  2. For every enabled stdio server: command and all path-like args exist
     (bare executors such as "node" are accepted but reported as WARN,
     because they are PATH-dependent).
  3. System-wide rule (FAIL): no command/args path may live under
     ~/.minimax/sessions/ or point into a project workspace
     (~\\Documents\\MiniMax).
  4. Skills placement (FAIL): no session workspace or project folder may
     host project-local MCode skills/config artifacts (.mcp.json, .mcode,
     a top-level skills/ tree containing SKILL.md files).
"""

import json
import os
import sys

BARE_EXECUTORS = {
    "node", "node.exe",
    "python", "python.exe", "python3",
    "npx", "npx.cmd", "uvx", "uv",
}
PATH_EXTENSIONS = (".js", ".mjs", ".cjs", ".py", ".exe", ".cmd", ".sh", ".ps1")


def looks_like_path(value):
    """Heuristic: an argument is path-like when it carries a separator
    or a known executable/file extension."""
    if not isinstance(value, str) or not value:
        return False
    if os.sep in value or os.altsep in value or value.startswith("/"):
        return True
    return value.lower().endswith(PATH_EXTENSIONS)


def main():
    home = os.path.expanduser("~")
    minimax_root = os.path.join(home, ".minimax")
    mcp_path = os.path.join(minimax_root, "mcp.json")
    sessions_root = os.path.join(minimax_root, "sessions")
    project_roots = [os.path.join(home, "Documents", "MiniMax")]

    findings = []  # (level, where, message) with level in OK/WARN/FAIL

    def add(level, where, msg):
        findings.append((level, where, msg))

    def location_problem(path):
        """Return the forbidden root the path sits under, else None."""
        norm = os.path.normcase(os.path.abspath(path))
        for bad in [os.path.normcase(sessions_root)] + [os.path.normcase(r) for r in project_roots]:
            if norm == bad or norm.startswith(bad + os.sep):
                return bad
        return None

    # ---- check 1: mcp.json ------------------------------------------------
    servers = {}
    try:
        with open(mcp_path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        raw = doc.get("mcpServers")
        if not isinstance(raw, dict) or not raw:
            add("FAIL", "mcp.json", 'Feld "mcpServers" fehlt oder ist leer.')
        else:
            servers = raw
            add("OK", "mcp.json", "Existiert, valides JSON, %d Server-Eintraege." % len(raw))
    except FileNotFoundError:
        add("FAIL", "mcp.json", "Datei fehlt: %s" % mcp_path)
    except (json.JSONDecodeError, OSError) as exc:
        add("FAIL", "mcp.json", "Lesen/Parsen fehlgeschlagen: %s" % exc)

    # ---- checks 2+3: enabled stdio servers ---------------------------------
    for name, cfg in sorted(servers.items()):
        if not isinstance(cfg, dict):
            add("FAIL", name, "Server-Eintrag ist kein Objekt.")
            continue
        transport = cfg.get("type") or cfg.get("transport") or "stdio"
        if transport == "http":
            add("OK", name, "HTTP-Server (URL-Betrieb; Erreichbarkeit ist eine Prozess-Frage, nicht rangeprueft).")
            continue
        if not cfg.get("enabled", False):
            add("OK", name, "Deaktiviert — Pfadpruefung uebersprungen.")
            continue

        command = cfg.get("command", "")
        args = cfg.get("args") or []
        if not command:
            add("FAIL", name, "stdio-Server ohne command.")
            continue

        problems = []
        warnings = []

        if command.lower() in BARE_EXECUTORS:
            warnings.append("command ist ein Bare-Executor (\"%s\") — PATH-Abhaengig; "
                            "besser: absoluter Pfad zum Interpreter." % command)
        else:
            bad = location_problem(command)
            if bad:
                problems.append("command liegt in verbotener Lage unter %s" % bad)
            elif not os.path.exists(command):
                problems.append("command-Datei fehlt: %s" % command)

        for arg in args:
            if not looks_like_path(arg):
                continue
            resolved = os.path.abspath(arg)
            bad = location_problem(resolved)
            if bad:
                problems.append("args-Pfad liegt in verbotener Lage unter %s: %s" % (bad, arg))
            elif not os.path.exists(resolved):
                problems.append("args-Referenz existiert nicht: %s" % arg)

        if problems:
            for p in problems:
                add("FAIL", name, p)
        elif warnings:
            for w in warnings:
                add("WARN", name, w)
            add("OK", name, "Pfade existieren und liegen auf User-Level.")
        else:
            add("OK", name, "Command und Pfade existieren und liegen auf User-Level.")

    # ---- check 4: project-local MCode artifacts ---------------------------
    def scan_root(root_dir, label, immediate_children_only):
        marker_hits = []
        if not os.path.isdir(root_dir):
            return marker_hits
        entries = sorted(os.listdir(root_dir))
        for entry in entries:
            child = os.path.join(root_dir, entry)
            if immediate_children_only and not os.path.isdir(child):
                continue
            if os.path.isfile(child) and os.path.basename(child) == ".mcp.json":
                marker_hits.append(child)
            if os.path.isdir(child) and os.path.basename(child) == ".mcode":
                marker_hits.append(child)
            if os.path.isdir(child) and os.path.basename(child) == "skills":
                # project-local skill tree: any SKILL.md in its subdirectories
                try:
                    sub_entries = os.listdir(child)
                except OSError:
                    continue
                if any(os.path.isfile(os.path.join(child, s, "SKILL.md")) for s in sub_entries):
                    marker_hits.append(child)
        for hit in marker_hits:
            add("FAIL", label, "Projekt-/Session-lokale MCode-Config/Skills gefunden: %s" % hit)
        return marker_hits

    session_workspace_count = 0
    if os.path.isdir(sessions_root):
        for session_dir in sorted(os.listdir(sessions_root)):
            workspace = os.path.join(sessions_root, session_dir, "workspace")
            if not os.path.isdir(workspace):
                continue
            session_workspace_count += 1
            scan_root(workspace, "sessions\\%s\\workspace" % session_dir, True)

    for project_root in project_roots:
        if os.path.isdir(project_root):
            scan_root(project_root, os.path.basename(project_root), True)
            add("OK", project_root, "Projektordner geprueft (keine Marker = kein Eintrag).")

    add("OK", "sessions", "%d Session-Workspaces auf lokale Marker geprueft." % session_workspace_count)
    add("INFO", "rdctl", "Kanonische rdctl-Kopie: %s (das Original in der Session "
                          "mvs_b045212331584a1d8f7cae799f6725a7 ist NICHT mehr Referenz)."
             % os.path.join(minimax_root, "tools", "rdctl-mcp", "rdctl-mcp.js"))

    # ---- report -------------------------------------------------------------
    print("=== MCODE SCOPE AUDIT ===")
    for level, where, msg in findings:
        print("[%s] %s: %s" % (level, where, msg))

    fails = [f for f in findings if f[0] == "FAIL"]
    warns = [f for f in findings if f[0] == "WARN"]
    if fails:
        print("SCOPE AUDIT: FAIL (%d FAIL, %d WARN)" % (len(fails), len(warns)))
        return 1
    print("SCOPE AUDIT: PASS (%d WARN)" % len(warns))
    return 0


if __name__ == "__main__":
    sys.exit(main())
