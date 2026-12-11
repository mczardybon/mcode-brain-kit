#!/usr/bin/env python3
"""Maintain the core context block inside brain.yaml.

The block is the short, automatically maintained project summary that every
prompt loads. It lives in brain.yaml (no second file, no new level) and is
fenced by two markers:

    # >>> core (automatisch gepflegt: tools/brain-core.py)
    core:
      ...
    # <<< core

Only the fenced region is ever replaced; every byte outside it stays identical.
The write is atomic (temp file + replace) and is verified before it lands: if
the rewritten brain.yaml does not parse, the original is restored.

Usage:
    python3 tools/brain-core.py --project-root . --write
    python3 tools/brain-core.py --project-root . --print
    python3 tools/brain-core.py --project-root . --json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

START = "# >>> core (automatisch gepflegt: tools/brain-core.py)"
END = "# <<< core"
LINE_BUDGET = 320
STALE_HOURS = 12
SKIP_PARTS = {"__pycache__", "templates", "projections", "sources/raw", "tools"}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def brain_dir(project_root) -> Path:
    return Path(project_root).expanduser().resolve() / ".projekt-brain"


def _scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def read_head(path: Path, max_lines: int = 200) -> dict:
    """Tolerant top-level field reader (no YAML dependency)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    fields: dict[str, object] = {}
    current_list = None
    for index, line in enumerate(lines):
        if index >= max_lines:
            break
        if not line.strip() or line.lstrip().startswith("#") or line.strip() == "---":
            continue
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and current_list:
            fields.setdefault(current_list, [])
            assert isinstance(fields[current_list], list)
            fields[current_list].append(_scalar(item.group(1)))
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if not match:
            continue
        key, value = match.group(1), match.group(2)
        if value == "":
            current_list = key
            fields.setdefault(key, [])
            continue
        current_list = None
        fields[key] = _scalar(value)
    return fields


def record_files(brain: Path, rel: str) -> list[Path]:
    base = brain / rel
    if not base.is_dir():
        return []
    return [path for path in sorted(base.rglob("*.yaml"))
            if not any(part in SKIP_PARTS for part in path.parts)]


def last_event(brain: Path) -> str:
    log = brain / "log.yaml"
    if not log.is_file():
        return ""
    event_id, in_events = "", False
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if re.match(r"^events\s*:", line):
            in_events = True
        if not in_events:
            continue
        match = re.match(r"^\s*-\s+id\s*:\s*(.+?)\s*$", line)
        if match:
            event_id = match.group(1).strip()
    return event_id


def collect(brain: Path) -> dict:
    knowledge = record_files(brain, "knowledge")
    sources = record_files(brain, "sources/records")
    open_items: list[str] = []
    key_records: list[str] = []
    review_due: list[str] = []
    today = dt.date.today()
    for path in knowledge:
        head = read_head(path)
        ident = str(head.get("id") or "").strip()
        if not ident:
            continue
        status = str(head.get("status") or "active")
        if status != "active":
            continue
        for item in head.get("open_items") or []:
            text = str(item).strip()
            if text:
                open_items.append(text)
        due = str(head.get("review_after") or "").strip()
        if due:
            try:
                if dt.date.fromisoformat(due) <= today:
                    review_due.append(ident)
            except ValueError:
                pass
        key_records.append(ident + ": " + str(head.get("title") or "").strip())
    return {
        "knowledge": len(knowledge),
        "sources": len(sources),
        "open_items": open_items,
        "review_due": review_due,
        "key_records": key_records[:8],
        "last_event": last_event(brain),
    }


def quote(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_block(brain: Path) -> list[str]:
    data = collect(brain)
    summary = (str(data["knowledge"]) + " Wissens-Records, " + str(data["sources"])
               + " Quellen, " + str(len(data["open_items"])) + " offene Punkte")
    if data["last_event"]:
        summary += ", letzter Logeintrag " + data["last_event"]
    if data["review_due"]:
        summary += ", Review faellig: " + ", ".join(data["review_due"][:3])
    lines = [START, "core:", "  updated_at: " + quote(now_iso()), "  summary: " + quote(summary)]
    lines.append("  records:")
    lines.append("    knowledge: " + str(data["knowledge"]))
    lines.append("    sources: " + str(data["sources"]))
    lines.append("  open_items:")
    if data["open_items"]:
        lines.extend("    - " + quote(item) for item in data["open_items"])
    else:
        lines.append("    []")
    lines.append("  key_records:")
    if data["key_records"]:
        lines.extend("    - " + quote(item) for item in data["key_records"])
    else:
        lines.append("    []")
    lines.append(END)
    return lines


def _parse_ok(text: str) -> bool:
    """Verify the rewritten brain.yaml still parses."""
    try:
        import yaml  # type: ignore
    except ImportError:
        return True
    try:
        yaml.safe_load(text.replace("\ufeff", ""))
        return True
    except Exception:
        return False


def _dominant_newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def write_core(brain: Path) -> tuple[bool, str]:
    if not brain.is_dir():
        return False, "brain root missing"
    if (brain / ".write-lock").is_dir():
        return False, "write lock active; core not regenerated"
    target = brain / "brain.yaml"
    if not target.is_file():
        return False, "brain.yaml missing"
    original = target.read_text(encoding="utf-8")
    newline = _dominant_newline(original)
    block = newline.join(build_block(brain)) + newline
    lines = original.splitlines(keepends=True)
    start_index = next((i for i, line in enumerate(lines) if line.strip() == START), None)
    end_index = None
    if start_index is not None:
        end_index = next((i for i, line in enumerate(lines) if i > start_index
                          and line.strip() == END), None)
    if start_index is not None and end_index is not None:
        updated = "".join(lines[:start_index]) + block + "".join(lines[end_index + 1:])
    else:
        base = original if original.endswith(("\n", "\r\n")) else original + newline
        updated = base + newline + block
    if not _parse_ok(updated):
        return False, "brain.yaml would not parse; original kept"
    if updated == original:
        return True, "unchanged"
    temp = target.with_name("brain.yaml.core-tmp")
    try:
        temp.write_text(updated, encoding="utf-8", newline="")
        os.replace(str(temp), str(target))
    except OSError as exc:
        try:
            temp.unlink()
        except OSError:
            pass
        return False, "write failed: " + type(exc).__name__
    return True, "written"


def read_core(brain: Path) -> dict:
    """Read the core block (top-level keys below 'core:')."""
    target = brain / "brain.yaml"
    if not target.is_file():
        return {}
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    inside, data = False, {}
    for line in lines:
        if line.strip() == START:
            inside = True
            continue
        if line.strip() == END:
            break
        if not inside:
            continue
        match = re.match(r"^  ([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2)
            data[key] = _scalar(value) if value not in ("", "[]") else []
    return data


def core_line(project_root, budget: int = LINE_BUDGET) -> str:
    brain = brain_dir(project_root)
    data = read_core(brain)
    summary = data.get("summary")
    if not summary:
        return ""
    text = "[BRAIN-CORE] " + str(summary)
    open_items = data.get("open_items") or []
    if isinstance(open_items, list) and open_items:
        first = str(open_items[0]).strip()
        if len(first) > 110:
            first = first[:109].rstrip() + "…"
        text += " | offen: " + first
        if len(open_items) > 1:
            text += " (+" + str(len(open_items) - 1) + ")"
    if len(text) > budget:
        text = text[: budget - 1].rstrip() + "…"
    return text


def core_stale(brain: Path, hours: int = STALE_HOURS) -> bool:
    data = read_core(brain)
    stamp = str(data.get("updated_at") or "")
    if not stamp:
        return True
    try:
        when = dt.datetime.fromisoformat(stamp)
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    age = dt.datetime.now(dt.timezone.utc) - when
    return age.total_seconds() > hours * 3600


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintain the core block in brain.yaml")
    parser.add_argument("--project-root", type=Path, default=Path("."))
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--print", dest="print_line", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    brain = brain_dir(args.project_root)

    if args.write:
        ok, detail = write_core(brain)
        print("CORE: " + detail)
        return 0 if ok else 2
    if args.print_line:
        line = core_line(args.project_root)
        print(line if line else "BRAIN-CORE: missing")
        return 0
    data = read_core(brain)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
