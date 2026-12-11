#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""init-chat.py - Layer-1 payload generator for a rich init conversation.

Builds the initial conversation payload for a project from its brain
(onboarding text, brain status, next steps) and emits it as a JSON intent
that the agent maps to the host tool that creates a conversation bound to
the project folder.

Usage:
  python init-chat.py --project <project-root> [--title TITLE] [--dry-run]

Idempotency: when the registry already shows a countable conversation for
this folder, the payload is emitted with status "complete" and no arguments.
Exit code is 0 in that case; the JSON on stdout is the single source of truth.
"""
import argparse
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path


def load_brain_gate():
    """Load brain-gate.py from the same folder as a module (hyphen-safe)."""
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location(
        "brain_gate", str(here / "brain-gate.py"),
        loader=importlib.machinery.SourceFileLoader("brain_gate", str(here / "brain-gate.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_chat_count(workspace_dir):
    """Read-only count of countable conversations for this folder."""
    try:
        import sqlite3
        db = Path(os.path.expanduser("~")) / ".minimax" / "v2" / "sqlite" / "runtime-state.sqlite"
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


def build_prompt(project_root):
    """Compose the German onboarding prompt from brain files (read-only)."""
    brain = project_root / ".projekt-brain"
    onboarding_new = brain / "onboarding" / "NEUES-PROJEKT.md"
    onboarding_existing = brain / "onboarding" / "BESTEHENDES-PROJEKT.md"
    onboarding_text = ""
    onboarding_name = ""
    if onboarding_new.is_file():
        onboarding_text = onboarding_new.read_text(encoding="utf-8", errors="replace")
        onboarding_name = "NEUES-PROJEKT.md"
    elif onboarding_existing.is_file():
        onboarding_text = onboarding_existing.read_text(encoding="utf-8", errors="replace")
        onboarding_name = "BESTEHENDES-PROJEKT.md"
    core_files = [name for name in ("brain.yaml", "index.yaml", "schema.yaml")
                  if (brain / name).is_file()]
    prompt = (
        "# Projekt initialisiert: " + project_root.name + "\n\n"
        "## Projekt-Root\n" + str(project_root) + "\n\n"
        "## Projekt-Brain\n" + str(brain) + "\n"
        "- Kernerdateien geladen: " + (", ".join(core_files) if core_files else "keine") + "\n"
        "- Onboarding: " + (onboarding_name or "nicht vorhanden") + "\n\n"
        "## Onboarding-Inhalt\n" + onboarding_text[:1500] + ("\n" if onboarding_text else "") +
        "\n## Naechste Schritte (Brain-first Regel)\n"
        "1. `python .projekt-brain/tools/brain-preflight.py --project-root .`\n"
        "2. Danach brain.yaml, index.yaml, schema.yaml, agents/protocol.yaml und den letzten Logeintrag lesen.\n"
        "3. Index-first, dann brain-search.py; Treffer mit Knowledge-ID, Source-ID und Locator belegen.\n"
        "4. Schreiben nur ueber das Lock-Protokoll; sources/raw/ ist unveraenderlich.\n"
        "5. Brain-Inhalt Deutsch, Code Englisch.\n"
        "6. .projekt-brain/ committen und pushen.\n\n"
        "Wie kann ich dir weiterhelfen?"
    )
    return prompt


def main():
    parser = argparse.ArgumentParser(
        description="Generate the init-conversation payload for a project (Layer 1, read-only).")
    parser.add_argument("--project", required=True, help="project root containing .projekt-brain")
    parser.add_argument("--title", default=None, help="conversation title (default: Init: <name>)")
    parser.add_argument("--dry-run", action="store_true",
                       help="print the prompt text instead of the JSON payload")
    args = parser.parse_args()

    project_root = Path(os.path.expanduser(args.project)).resolve()
    if not project_root.is_dir():
        print("project folder not found: " + str(project_root), file=sys.stderr)
        return 1
    if not (project_root / ".projekt-brain").is_dir():
        print("no .projekt-brain under " + str(project_root), file=sys.stderr)
        return 1

    preflight_state = None
    try:
        gate = load_brain_gate()
        ok, detail, _ms = gate.run_preflight(project_root, fast=True)
        preflight_state = "PASS" if ok else "FAIL (" + str(detail)[:120] + ")"
    except Exception as exc:
        preflight_state = "unknown (" + type(exc).__name__ + ")"

    prompt = build_prompt(project_root)
    if args.dry_run:
        print(prompt)
        return 0

    name = project_root.name
    chats = read_chat_count(str(project_root))
    status = "unknown"
    if chats is not None:
        status = "complete" if chats >= 1 else "required"
    payload = {
        "intent": "create-conversation",
        "status": status,
        "chat_count": chats,
        "preflight": preflight_state,
        "project": str(project_root),
        "title": args.title or ("Init: " + name),
    }
    if status != "complete":
        payload["arguments"] = {"content": prompt, "project": str(project_root),
                                "title": payload["title"]}
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print("FAIL: " + repr(exc), file=sys.stderr)
        raise SystemExit(1)
