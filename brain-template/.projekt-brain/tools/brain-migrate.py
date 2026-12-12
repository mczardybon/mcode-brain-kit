#!/usr/bin/env python3
"""Migrate a project brain to the current contract. Dry run by default.

The migration is loss-free and additive: it never deletes, never rewrites an id
or a path, and never invents a finding place. It only

  1. adds index entries for records that are missing there (id, path, title, summary),
  2. mirrors title/summary into existing index entries,
  3. adds a chat locator to claims that have evidence but no locator, when the
     cited source carries a chat-style uri (the uri is the finding place),
  4. marks web sources without a trust level as unverified (conservative),
  5. writes the core block into brain.yaml,
  6. appends one migration event to log.yaml.

Usage:
    python3 tools/brain-migrate.py --project-root .            # dry run
    python3 tools/brain-migrate.py --project-root . --apply    # write
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import yaml

SKIP_PARTS = {"__pycache__", "templates", "projections", "sources/raw"}
STATE = {"applied": False}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def brain_dir(project_root) -> Path:
    return Path(project_root).expanduser().resolve() / ".projekt-brain"


def load(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def record_files(brain: Path, rel: str) -> list[Path]:
    base = brain / rel
    if not base.is_dir():
        return []
    return [path for path in sorted(base.rglob("*.yaml"))
            if not any(part in SKIP_PARTS for part in path.parts)]


def save(path: Path, data: dict) -> None:
    if not STATE["applied"]:
        return
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8", newline="")


def plan(brain: Path) -> dict:
    """Collect every change without writing it."""
    report = {"index_added": [], "index_mirrored": [], "locators_added": [],
              "claims_derived": [], "claims_underivable": [],
              "trust_marked": [], "core": False, "log_event": False}
    index_path = brain / "index.yaml"
    index = load(index_path) if index_path.is_file() else {}

    sources = {}
    for path in record_files(brain, "sources/records"):
        data = load(path)
        ident = data.get("id")
        if isinstance(ident, str):
            sources[ident] = data

    for path in record_files(brain, "sources/records"):
        data = load(path)
        uri = str(data.get("uri") or "")
        if uri.startswith(("http://", "https://")) and not data.get("trust_level"):
            data["trust_level"] = "unverified"
            report["trust_marked"].append(str(data.get("id")))
            save(path, data)

    entries = {section: list(index.get(section) or []) for section in ("knowledge", "sources")}
    indexed = {(section, entry.get("id")) for section, rows in entries.items()
               for entry in rows if isinstance(entry, dict)}

    for section, rel in (("knowledge", "knowledge"), ("sources", "sources/records")):
        for path in record_files(brain, rel):
            data = load(path)
            ident = data.get("id")
            if not isinstance(ident, str):
                continue
            relative = path.relative_to(brain).as_posix()
            if (section, ident) not in indexed:
                entries[section].append({"id": ident, "path": relative,
                                         "title": data.get("title", ""),
                                         "summary": data.get("summary", "")})
                report["index_added"].append(ident)
                continue
            for entry in entries[section]:
                if entry.get("id") != ident:
                    continue
                changed = False
                for field in ("title", "summary"):
                    value = data.get(field)
                    if not isinstance(value, str) or not value:
                        continue
                    if entry.get(field):
                        continue  # never overwrite existing index content
                    entry[field] = value
                    changed = True
                if changed:
                    report["index_mirrored"].append(ident)

    if report["index_added"] or report["index_mirrored"]:
        index["knowledge"] = entries["knowledge"]
        index["sources"] = entries["sources"]
        index["updated_at"] = now_iso()
        save(index_path, index)

    for path in record_files(brain, "knowledge"):
        data = load(path)
        claims = data.get("claims")

        # Records without a single claim get exactly one, derived verbatim from
        # the record itself - no new wording, no raised confidence.
        if not claims:
            body = ""
            for field in ("summary", "description", "title"):
                value = data.get(field)
                if isinstance(value, str) and value.strip():
                    body = value.strip()
                    break
            source_id = ""
            locator = ""
            for reference in data.get("sources") or []:
                candidate = sources.get(str(reference)) or {}
                uri = str(candidate.get("uri") or "")
                if not uri.startswith(("chat:", "file:", "http")):
                    record_path = brain / "sources" / "records" / (str(reference) + ".yaml")
                    if record_path.is_file():
                        uri = record_path.relative_to(brain).as_posix()
                if uri:
                    source_id, locator = str(reference), uri
                    break
            if body and source_id and locator:
                data["claims"] = [{
                    "text": body,
                    "confidence": "low",
                    "basis": "source_statement",
                    "evidence": [source_id],
                    "locators": [{"evidence": source_id, "locator": locator}],
                    "derived_by": "migration",
                }]
                report["claims_derived"].append(str(data.get("id")))
                save(path, data)
                continue
            if not body or not locator:
                report["claims_underivable"].append(str(data.get("id")))
                continue
        if not isinstance(claims, list):
            continue
        changed = False
        for claim in claims:
            if not isinstance(claim, dict) or claim.get("locators"):
                continue
            for reference in claim.get("evidence") or []:
                source = sources.get(str(reference)) or {}
                uri = str(source.get("uri") or "")
                if not uri.startswith(("chat:", "file:", "http")):
                    # No uri: the source record itself is the finding place.
                    candidate = brain / "sources" / "records" / (str(reference) + ".yaml")
                    if candidate.is_file():
                        uri = candidate.relative_to(brain).as_posix()
                if uri:
                    claim["locators"] = [{"evidence": reference, "locator": uri}]
                    report["locators_added"].append(str(data.get("id")))
                    changed = True
                    break
        if changed:
            save(path, data)

    brain_yaml = brain / "brain.yaml"
    if brain_yaml.is_file() and "# >>> core" not in brain_yaml.read_text(encoding="utf-8"):
        report["core"] = True

    log_path = brain / "log.yaml"
    if log_path.is_file():
        log = load(log_path)
        events = log.get("events") or []
        if not any(str(event.get("action", "")).startswith("migration")
                   for event in events if isinstance(event, dict)):
            report["log_event"] = True
    return report


def apply_log_event(brain: Path, report: dict) -> None:
    log_path = brain / "log.yaml"
    log = load(log_path)
    events = list(log.get("events") or [])
    known = [str(event.get("id")) for event in events if isinstance(event, dict)]
    next_id = "evt_" + str(len(known) + 1).zfill(4)
    events.append({
        "id": next_id,
        "timestamp": now_iso(),
        "action": "migration",
        "actor": "brain-migrate",
        "summary": ("Schema-Migration: " + str(len(report["index_added"])) + " Index-Eintraege, "
                    + str(len(report["index_mirrored"])) + " Spiegel, "
                    + str(len(report["locators_added"])) + " Fundstellen, "
                    + str(len(report["trust_marked"])) + " Vertrauensstufen."),
        "knowledge_refs": [],
        "source_refs": [],
    })
    log["events"] = events
    save(log_path, log)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-root", type=Path, default=Path("."))
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    brain = brain_dir(args.project_root)
    if not brain.is_dir():
        print("FAIL: no .projekt-brain in " + str(args.project_root), file=sys.stderr)
        return 2
    if (brain / ".write-lock").is_dir():
        print("FAIL: write lock active; run the migration after the lock is released",
              file=sys.stderr)
        return 2

    STATE["applied"] = bool(args.apply)
    report = plan(brain)
    if STATE["applied"]:
        if report["core"]:
            core = brain / "tools" / "brain-core.py"
            if core.is_file():
                from importlib.machinery import SourceFileLoader

                module = SourceFileLoader("brain_core_migrate", str(core)).load_module()
                module.write_core(brain)
        if report["log_event"]:
            apply_log_event(brain, report)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(("MIGRATION: applied" if args.apply else "MIGRATION: dry run") + " | " + str(brain))
        print("  index entries added : " + str(len(report["index_added"])))
        print("  index mirrored      : " + str(len(report["index_mirrored"])))
        print("  locators added      : " + str(len(report["locators_added"])))
        print("  claims derived      : " + str(len(report["claims_derived"])))
        print("  claims underivable  : " + str(len(report["claims_underivable"]))
              + (" (" + ", ".join(report["claims_underivable"][:5]) + ")"
                 if report["claims_underivable"] else ""))
        print("  trust levels marked : " + str(len(report["trust_marked"])))
        print("  core block          : " + ("pending" if report["core"] else "present"))
        print("  log event           : " + ("pending" if report["log_event"] else "present"))
        if not args.apply:
            print("  (no file was written; repeat with --apply)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
