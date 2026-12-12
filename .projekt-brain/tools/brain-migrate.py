#!/usr/bin/env python3
"""Migrate a project brain to the current contract. Dry run by default.

The migration is loss-free and strictly additive: it never deletes, never
rewrites an existing value, and never invents wording. It only

  1. adds index entries for records that are missing there (id, path, title,
     summary),
  2. mirrors title/summary into existing index entries,
  3. derives a missing record-level summary verbatim from the record's own
     content and marks it: chain summary -> description -> first sentence of
     the text field (at most 300 characters) -> title. The first field that
     exists wins; the origin is recorded in the optional marker field
     summary_migrated_from,
  4. derives missing claim text from the same verbatim chain and marks it
     with derived_by: migration plus the origin marker migrated_from,
  5. adds the required evidence refs to claims that lack them (the record's
     existing source list, verbatim),
  6. adds a locator to claims that have no locator: the cited source's uri
     when it is a locator-style value (chat:, mavis:, file:, http),
     otherwise the source record path; dict-style evidence falls back to the
     record's own source list,
  7. adds exactly one derived claim to records that have no claims at all,
  8. marks web sources without a trust level as unverified (conservative),
  9. writes the core block into brain.yaml,
  10. appends one migration event to log.yaml.

Derived content is always taken verbatim from existing fields; confidence
and trust_level are never touched. If a record needs a claim but carries
neither a source nor a title, the migration aborts with exit code 2, writes
nothing, and lists the record.

Usage:
    python3 tools/brain-migrate.py --project-root .            # dry run
    python3 tools/brain-migrate.py --project-root . --apply    # write
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import yaml

SKIP_PARTS = {"__pycache__", "templates", "projections", "sources/raw"}
STATE = {"applied": False}
URI_PREFIXES = ("chat:", "mavis:", "file:", "http")
SUMMARY_CHAIN = ("summary", "description", "text", "title")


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
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8", newline="")


def first_sentence(value: str, limit: int = 300) -> str:
    """First sentence of a text field, verbatim prefix, at most `limit` chars."""
    match = re.search(r"[.!?](?:\s+|\Z)", value)
    end = match.end() if match else len(value)
    return value[:end].strip()[:limit]


def derive_verbatim(data: dict) -> tuple[str, str]:
    """Verbatim derivation chain over SUMMARY_CHAIN.

    Returns (text, origin field); ("", "") when the chain yields nothing.
    No new wording, no rewording, ever.
    """
    for field in SUMMARY_CHAIN:
        value = data.get(field)
        if not isinstance(value, str):
            continue
        value = value.strip()
        if not value:
            continue
        if field == "text":
            value = first_sentence(value)
            if not value:
                continue
        return value, field
    return "", ""


def resolve_locator(sources: dict, reference: str, brain: Path) -> str:
    """Finding place for a cited source: its uri when the uri is a
    locator-style value (chat:, mavis:, file:, http), otherwise the source
    record path. Empty string when neither is resolvable."""
    candidate = sources.get(reference) or {}
    uri = str(candidate.get("uri") or "")
    if uri.startswith(URI_PREFIXES):
        return uri
    record_path = brain / "sources" / "records" / (reference + ".yaml")
    if record_path.is_file():
        return record_path.relative_to(brain).as_posix()
    return ""


def claim_locator_ref(sources: dict, claim: dict, data: dict, brain: Path) -> str:
    """Source id that can carry a locator for this claim. String evidence
    first, then the record's own source list (covers dict-style evidence)."""
    for reference in claim.get("evidence") or []:
        if isinstance(reference, str) and resolve_locator(sources, reference, brain):
            return reference
    for reference in data.get("sources") or []:
        if isinstance(reference, str) and resolve_locator(sources, reference, brain):
            return reference
    return ""


def plan(brain: Path) -> tuple[dict, list, list[str]]:
    """Collect every change without writing it.

    Returns (report, changes, abort): `changes` is a list of (path, data)
    pairs written only after the abort check passed; `abort` lists records
    that make the migration impossible (no source and no title for a claim
    that must be created).
    """
    report = {"index_added": [], "index_mirrored": [], "summaries_derived": [],
              "locators_added": [], "claims_derived": [], "claims_underivable": [],
              "trust_marked": [], "core": False, "log_event": False, "abort": []}
    changes: list[tuple[Path, dict]] = []
    index_path = brain / "index.yaml"
    index = load(index_path) if index_path.is_file() else {}

    sources: dict[str, dict] = {}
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
            changes.append((path, data))

    knowledge_items: list[tuple[str, str, dict]] = []
    for path in record_files(brain, "knowledge"):
        data = load(path)
        ident = str(data.get("id"))
        if not isinstance(data.get("id"), str):
            continue
        relative = path.relative_to(brain).as_posix()
        changed = False

        # Record-level summary: derive verbatim, mark with the origin field.
        # The chain is evaluated on the original record so the origin marker
        # names the real source field (not a summary derived in the same run).
        had_summary = "summary" in data
        body0, origin0 = derive_verbatim(data)
        if not had_summary and body0:
            data["summary"] = body0
            data["summary_migrated_from"] = origin0
            report["summaries_derived"].append(ident)
            changed = True

        claims = data.get("claims")
        if not isinstance(claims, list):
            claims = [] if claims is None else list(claims)

        for claim in claims:
            if not isinstance(claim, dict):
                continue
            claim_changed = False
            if not (isinstance(claim.get("text"), str) and claim["text"].strip()):
                body, origin = derive_verbatim(data) if had_summary else (body0, origin0)
                if body:
                    claim["text"] = body
                    claim["derived_by"] = "migration"
                    claim["migrated_from"] = origin
                    claim_changed = True
            if not claim.get("evidence"):
                refs = [str(ref) for ref in data.get("sources") or []
                        if isinstance(ref, str)]
                if refs:
                    claim["evidence"] = refs
                    claim_changed = True
            if not claim.get("locators"):
                reference = claim_locator_ref(sources, claim, data, brain)
                if reference:
                    claim["locators"] = [{"evidence": reference,
                                          "locator": resolve_locator(sources, reference, brain)}]
                    report["locators_added"].append(ident)
                    claim_changed = True
            if claim_changed:
                changed = True

        if not claims:
            body, origin = derive_verbatim(data) if had_summary else (body0, origin0)
            reference = claim_locator_ref(sources, {}, data, brain)
            if body and reference:
                data["claims"] = [{
                    "text": body,
                    "confidence": "low",
                    "basis": "source_statement",
                    "evidence": [reference],
                    "locators": [{"evidence": reference,
                                   "locator": resolve_locator(sources, reference, brain)}],
                    "derived_by": "migration",
                    "migrated_from": origin,
                }]
                report["claims_derived"].append(ident)
                changed = True
            else:
                report["claims_underivable"].append(ident)
                has_title = isinstance(data.get("title"), str) and data.get("title").strip()
                has_source = any(isinstance(ref, str) for ref in data.get("sources") or [])
                if not has_title and not has_source:
                    report["abort"].append(ident)

        if changed:
            changes.append((path, data))
        knowledge_items.append((ident, relative, data))

    entries = {section: list(index.get(section) or []) for section in ("knowledge", "sources")}
    indexed = {(section, entry.get("id")) for section, rows in entries.items()
               for entry in rows if isinstance(entry, dict)}

    def add_or_mirror(section: str, ident: str, relative: str, data: dict) -> None:
        if (section, ident) not in indexed:
            entries[section].append({"id": ident, "path": relative,
                                     "title": data.get("title", ""),
                                     "summary": data.get("summary", "")})
            report["index_added"].append(ident)
            return
        for entry in entries[section]:
            if entry.get("id") != ident:
                continue
            changed_entry = False
            for field in ("title", "summary"):
                value = data.get(field)
                if not isinstance(value, str) or not value:
                    continue
                if entry.get(field):
                    continue  # never overwrite existing index content
                entry[field] = value
                changed_entry = True
            if changed_entry:
                report["index_mirrored"].append(ident)

    for ident, relative, data in knowledge_items:
        add_or_mirror("knowledge", ident, relative, data)
    for path in record_files(brain, "sources/records"):
        data = load(path)
        ident = data.get("id")
        if not isinstance(ident, str):
            continue
        add_or_mirror("sources", ident, path.relative_to(brain).as_posix(), data)

    if report["index_added"] or report["index_mirrored"]:
        index["knowledge"] = entries["knowledge"]
        index["sources"] = entries["sources"]
        index["updated_at"] = now_iso()
        changes.append((index_path, index))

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
    return report, changes, report["abort"]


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
                    + str(len(report["claims_derived"])) + " abgeleitete Claims, "
                    + str(len(report["summaries_derived"])) + " abgeleitete Summaries, "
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
    report, changes, abort = plan(brain)

    if abort:
        print("FAIL: migration aborted; no file was written.", file=sys.stderr)
        print("Records that need a claim but have neither a source nor a title:",
              file=sys.stderr)
        for ident in abort:
            print("  - " + ident, file=sys.stderr)
        print("Add a source and/or a title to these records, then re-run.", file=sys.stderr)
        return 2

    if STATE["applied"]:
        for path, data in changes:
            save(path, data)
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
        print("  summaries derived   : " + str(len(report["summaries_derived"])))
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
