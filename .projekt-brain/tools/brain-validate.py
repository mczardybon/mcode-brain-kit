#!/usr/bin/env python3
"""Validate the canonical project-brain contract without new dependencies."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
    HAS_YAML = True
except ImportError:
    yaml = None
    HAS_YAML = False

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import yaml_min  # bundled subset parser, no installation needed
except ImportError:  # pragma: no cover
    yaml_min = None

CORE_FILES = ("brain.yaml", "schema.yaml", "index.yaml", "inbox.yaml", "log.yaml", "usage.yaml", "agents/protocol.yaml")
SOURCE_REQUIRED = ("id", "type", "title", "uri", "status", "captured_at", "capture", "privacy")
KNOWLEDGE_REQUIRED = ("id", "type", "title", "summary", "status", "updated_at", "sources", "related", "tags", "claims", "privacy")
CLAIM_REQUIRED = ("text", "confidence", "evidence")
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]+$")
SECRET_PATTERNS = (
    (re.compile(r"password\s*[:=]", re.I), "password assignment"),
    (re.compile(r"passwd\s*[:=]", re.I), "passwd assignment"),
    (re.compile(r"api[_-]?key\s*[:=]\s*\S+", re.I), "api key assignment"),
    (re.compile(r"bearer\s+[A-Za-z0-9._-]{16,}", re.I), "bearer token"),
    (re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"), "openai-style key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "aws access key id"),
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "github token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key material"),
)


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def path_has_symlink(root: Path, path: Path) -> bool:
    """Return true when any component below root is a symlink."""
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def resolved_within(root: Path, target: Path) -> bool:
    try:
        root_resolved = root.resolve()
        target_resolved = target.resolve()
        target_resolved.relative_to(root_resolved)
    except (OSError, ValueError):
        return False
    return True


def snapshot_path_is_safe(root: Path, relative: str) -> bool:
    candidate = Path(relative)
    raw_root = root / "sources/raw"
    target = root / candidate
    if candidate.is_absolute() or path_has_symlink(root, raw_root) or path_has_symlink(root, target):
        return False
    try:
        target.resolve().relative_to(raw_root.resolve())
    except (OSError, ValueError):
        return False
    return target.is_file()


def yaml_files(root: Path) -> list[Path]:
    result: list[Path] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in {".write-lock", "projections", ".git"}]
        for name in files:
            candidate = Path(current) / name
            if name.endswith((".yaml", ".yml")) and not path_has_symlink(root, candidate):
                result.append(candidate)
    return sorted(result, key=lambda p: rel(root, p))


def record_files(root: Path) -> list[Path]:
    result: list[Path] = []
    for subdir in ("knowledge", "sources/records"):
        base = root / subdir
        if base.is_dir():
            result.extend(p for p in base.rglob("*") if p.is_file() and p.suffix in {".yaml", ".yml"})
    return sorted(result, key=lambda p: rel(root, p))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def structural_yaml_errors(text: str) -> list[str]:
    errors: list[str] = []
    balance = {"[": 0, "{": 0}
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("\t"):
            errors.append(f"line {number}: tab indentation")
        code = line.split("#", 1)[0]
        # Apostrophes in plain scalars (for example agent's) are not quote delimiters.
        code = re.sub(r'"[^"\n]*"|\'[^\'\n]*\'', "", code)
        for char in code:
            if char in "[{":
                balance[char] += 1
            elif char == "]":
                balance["["] -= 1
                if balance["["] < 0:
                    errors.append(f"line {number}: unmatched ]")
                    balance["["] = 0
            elif char == "}":
                balance["{"] -= 1
                if balance["{"] < 0:
                    errors.append(f"line {number}: unmatched }}")
                    balance["{"] = 0
    if balance["["] or balance["{"]:
        errors.append("unclosed collection marker")
    return errors
def top_fields(text: str) -> set[str]:
    return {m.group(1) for m in (re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s|$)", line) for line in text.splitlines()) if m}


def scalar_id(text: str) -> str | None:
    match = re.search(r"^id:\s*([^#\s]+)", text, re.M)
    return match.group(1).strip("\"'") if match else None


def parse_index_structural(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        match = re.match(r"^\s{2}-\s+id:\s*([^#\s]+)", line)
        if match:
            if current:
                entries.append(current)
            current = {"id": match.group(1).strip("\"'")}
            continue
        if current:
            path_match = re.match(r"^\s+path:\s*([^#\s]+)", line)
            if path_match:
                current["path"] = path_match.group(1).strip("\"'")
    if current:
        entries.append(current)
    return entries


def refs_structural(text: str) -> list[str]:
    refs: list[str] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)(sources|related|evidence|superseded_by|contradicted_by):\s*(.*)$", line)
        if not match:
            continue
        inline = match.group(3)
        refs.extend(re.findall(r"[A-Za-z][A-Za-z0-9_-]+", inline))
        indent = len(match.group(1))
        for following in lines[index + 1:]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            item = re.match(r"^\s*-\s*([^#\s,\]]+)", following)
            if item:
                refs.append(item.group(1).strip("\"'"))
    return refs


def privacy_hits(text: str) -> list[str]:
    result: list[str] = []
    for pattern, description in SECRET_PATTERNS:
        match = pattern.search(text)
        if match:
            result.append(f"{description}: {match.group(0)[:40]}")
    return result


def path_is_safe(root: Path, relative: str) -> bool:
    path = Path(relative)
    target = root / path
    return (
        not path.is_absolute()
        and ".." not in path.parts
        and resolved_within(root, target)
        and not path_has_symlink(root, target)
    )


def iso_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def parse_yaml(text: str):
    if HAS_YAML:
        return yaml.safe_load(text)
    if yaml_min is None:
        raise RuntimeError(no_parser_msg)
    return yaml_min.load(text)


def load(path: Path):
    return parse_yaml(read(path))


def add_issue(issues: list[str], label: str, detail: str) -> None:
    issues.append(f"{label}: {detail}")


def validate_structural(root: Path, issues: list[str]) -> None:
    parsed: dict[str, str] = {}
    for path in yaml_files(root):
        text = read(path)
        for error in structural_yaml_errors(text):
            add_issue(issues, rel(root, path), error)
        parsed[rel(root, path)] = text

    for name in CORE_FILES:
        if not (root / name).is_file():
            add_issue(issues, "manifest", f"missing {name}")
    index_text = parsed.get("index.yaml", "")
    entries = parse_index_structural(index_text)
    index_ids = {entry.get("id") for entry in entries if entry.get("id")}
    index_paths = {entry.get("path") for entry in entries if entry.get("path")}
    if len(index_ids) != len(entries):
        add_issue(issues, "index", "duplicate or missing entry IDs")
    known_ids: set[str] = set(index_ids)
    files = record_files(root)
    for path in files:
        rel_path = rel(root, path)
        if path_has_symlink(root, path):
            add_issue(issues, rel_path, "record/source target is a symlink")
            continue
        text = read(path)
        record_id = scalar_id(text)
        if not record_id or not ID_RE.match(record_id):
            add_issue(issues, rel_path, "missing or invalid id")
        else:
            if record_id in known_ids and rel_path not in index_paths:
                add_issue(issues, rel_path, f"duplicate/unindexed id {record_id}")
            known_ids.add(record_id)
        required = SOURCE_REQUIRED if rel_path.startswith("sources/records/") else KNOWLEDGE_REQUIRED
        missing = sorted(set(required) - top_fields(text))
        if missing:
            add_issue(issues, rel_path, "missing required fields: " + ", ".join(missing))
        if rel_path.startswith("knowledge/") and "claims:" in text:
            for field in CLAIM_REQUIRED:
                if not re.search(r"^\s*(?:-\s+)?" + re.escape(field) + r":", text, re.M):
                    add_issue(issues, rel_path, "claims missing field: " + field)
        for reference in refs_structural(text):
            if reference not in known_ids:
                add_issue(issues, rel_path, "dangling reference " + reference)
    for entry in entries:
        entry_path = entry.get("path", "")
        if not entry.get("id") or not entry_path:
            add_issue(issues, "index", "entry missing id or path")
            continue
        if not path_is_safe(root, entry_path):
            add_issue(issues, "index", "unsafe path " + entry_path)
        elif not (root / entry_path).is_file():
            add_issue(issues, "index", "missing record path " + entry_path)
        elif entry_path not in {rel(root, p) for p in files}:
            add_issue(issues, "index", "entry is not a record path " + entry_path)
    record_paths = {rel(root, path) for path in files}
    for missing in sorted(record_paths - index_paths):
        add_issue(issues, "index", "orphan record " + missing)
    for path in root.joinpath("sources/raw").rglob("*") if root.joinpath("sources/raw").is_dir() else []:
        if path.is_file() and path.is_symlink():
            add_issue(issues, "raw immutability", "raw snapshot is a symlink " + rel(root, path))
    for text in parsed.values():
        for snapshot in re.findall(r"^\s+snapshot_path:\s*([^#\s]+)", text, re.M):
            snapshot = snapshot.strip("\"'")
            if snapshot in {"null", "~"}:
                continue
            if not snapshot_path_is_safe(root, snapshot):
                add_issue(issues, "raw immutability", "snapshot missing, outside sources/raw, or symlinked: " + snapshot)
    log_text = parsed.get("log.yaml", "")
    event_ids = re.findall(r"^\s*-\s+id:\s*([^#\s]+)", log_text, re.M)
    if len(event_ids) != len(set(event_ids)):
        add_issue(issues, "log", "duplicate event id")
    if "events:" not in log_text:
        add_issue(issues, "log", "events list missing")


CONFIDENCE_VALUES = {"high", "medium", "low", "disputed"}
TRUST_VALUES = {"verified", "unverified"}
NEGATIONS = ("nicht", "kein", "keine", "nie", "niemals", "verboten", "fehlt", "ohne")


def _tokens(text: str) -> set[str]:
    import re as _re
    import unicodedata as _ud

    folded = _ud.normalize("NFKC", str(text)).lower()
    return {word for word in _re.split(r"[^0-9a-z\u00c0-\u024f]+", folded) if len(word) >= 4}


def _polarity(item: dict[str, Any]) -> bool:
    """True when the record's assertions are predominantly negative."""
    text = " ".join(str(claim.get("text") or "") for claim in (item.get("claims") or [])
                    if isinstance(claim, dict)).lower()
    hits = sum(1 for word in NEGATIONS if word in text)
    return hits > 0


def validate_lifecycle(records: dict[str, dict[str, Any]], id_paths: dict[str, str],
                       known_ids: set[str], issues: list[str]) -> None:
    """Lifecycle fields: optional, but enforced once they are set."""
    for rid, item in records.items():
        where = id_paths.get(rid, rid)
        level = item.get("confidence")
        if level is not None and str(level) not in CONFIDENCE_VALUES:
            add_issue(issues, where, "confidence not in " + ", ".join(sorted(CONFIDENCE_VALUES)))
        due = item.get("review_after")
        if due:
            when = None
            try:
                when = dt.date.fromisoformat(str(due))
            except ValueError:
                add_issue(issues, where, "review_after is not an ISO date")
            if when and str(item.get("status") or "active") == "active" and when <= dt.date.today():
                add_issue(issues, where, "review overdue since " + str(when))
        for key in ("superseded_by", "supersedes"):
            value = item.get(key)
            refs = value if isinstance(value, list) else ([value] if value else [])
            for ref in refs:
                if not isinstance(ref, str) or ref not in known_ids:
                    add_issue(issues, where, key + " references unknown record " + str(ref))


def validate_provenance(records: dict[str, dict[str, Any]], id_paths: dict[str, str],
                        issues: list[str]) -> None:
    """Every knowledge record needs a source with a finding place; web trust is explicit."""
    trust: dict[str, str] = {}
    for rid, item in records.items():
        where = id_paths.get(rid, rid)
        uri = str(item.get("uri") or "")
        level = item.get("trust_level")
        trust[rid] = str(level or "")
        if uri.startswith(("http://", "https://")):
            if str(level or "") not in TRUST_VALUES:
                add_issue(issues, where, "web source needs trust_level (verified|unverified)")
            elif str(level) == "verified" and not item.get("verified_at"):
                add_issue(issues, where, "verified web source needs verified_at")
    for rid, item in records.items():
        where = id_paths.get(rid, rid)
        if not where.startswith("knowledge/"):
            continue
        if not [s for s in (item.get("sources") or []) if isinstance(s, str) and s.strip()]:
            add_issue(issues, where, "knowledge record has no source")
        claims = [c for c in (item.get("claims") or []) if isinstance(c, dict)]
        if not any(loc for claim in claims for loc in (claim.get("locators") or [])):
            add_issue(issues, where, "no claim carries a locator (source without finding place)")
        for claim in claims:
            if str(claim.get("confidence")) != "high":
                continue
            evidence = [e for e in (claim.get("evidence") or []) if isinstance(e, str)]
            if not evidence:
                continue
            levels = [trust.get(ref) for ref in evidence]
            web_levels = [value for value in levels if value]
            others = [ref for ref in evidence if trust.get(ref) is None]
            if "unverified" in web_levels and "verified" not in web_levels and not others:
                add_issue(issues, where,
                          "high confidence resting only on unverified web sources")


def contradiction_report(records: dict[str, dict[str, Any]], id_paths: dict[str, str]) -> list[dict]:
    """Candidate contradictions: overlapping subject, opposite polarity. Report only."""
    findings: list[dict] = []
    items = [(rid, item) for rid, item in records.items()
             if id_paths.get(rid, "").startswith("knowledge/")
             and str(item.get("status") or "active") == "active"]
    for index, (rid_a, item_a) in enumerate(items):
        text_a = str(item_a.get("title") or "") + " " + str(item_a.get("summary") or "")
        set_a = _tokens(text_a)
        for rid_b, item_b in items[index + 1:]:
            set_b = _tokens(str(item_b.get("title") or "") + " " + str(item_b.get("summary") or ""))
            if not set_a or not set_b:
                continue
            overlap = len(set_a & set_b) / len(set_a | set_b)
            if overlap < 0.5:
                continue
            if _polarity(item_a) != _polarity(item_b):
                findings.append({
                    "a": rid_a,
                    "b": rid_b,
                    "overlap": round(overlap, 2),
                    "hint": _message("contradiction_hint"),
                })
    return findings


def _message(name: str) -> str:
    """German agent-facing texts live in messages.yaml (code stays English)."""
    path = Path(__file__).resolve().parent / "brain-messages.py"
    try:
        from importlib.machinery import SourceFileLoader

        return SourceFileLoader("brain_messages_validate", str(path)).load_module().get(name)
    except Exception:
        return "Check the superseded record and mark it via superseded_by/status stale."


def validate_full(root: Path, issues: list[str]) -> None:
    data: dict[Path, Any] = {}
    for path in yaml_files(root):
        try:
            data[path] = load(path)
        except Exception as exc:
            add_issue(issues, rel(root, path), "invalid YAML: " + str(exc).splitlines()[0])
    for name in CORE_FILES:
        if not (root / name).is_file():
            add_issue(issues, "manifest", f"missing {name}")
    index = data.get(root / "index.yaml")
    if not isinstance(index, dict):
        add_issue(issues, "index", "index.yaml is not a mapping")
        index = {}
    entries = list(index.get("knowledge") or []) + list(index.get("sources") or [])
    known_ids: set[str] = set()
    index_paths: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            add_issue(issues, "index", "entry is not a mapping")
            continue
        entry_id, entry_path = entry.get("id"), entry.get("path")
        if not isinstance(entry_id, str) or not ID_RE.match(entry_id):
            add_issue(issues, "index", "missing or invalid entry id")
        elif entry_id in known_ids:
            add_issue(issues, "index", "duplicate entry id " + entry_id)
        known_ids.add(entry_id)
        if not isinstance(entry_path, str) or not path_is_safe(root, entry_path):
            add_issue(issues, "index", "missing or unsafe entry path")
            continue
        if entry_path in index_paths:
            add_issue(issues, "index", "duplicate entry path " + entry_path)
        index_paths.add(entry_path)
        target = root / entry_path
        if not target.is_file():
            add_issue(issues, "index", "missing record path " + entry_path)
        elif target not in data:
            add_issue(issues, "index", "record path does not point to YAML " + entry_path)
    records = record_files(root)
    record_data: dict[str, dict[str, Any]] = {}
    id_paths: dict[str, str] = {}
    for path in records:
        if path_has_symlink(root, path):
            add_issue(issues, rel(root, path), "record/source target is a symlink")
            continue
        item = data.get(path)
        if not isinstance(item, dict):
            add_issue(issues, rel(root, path), "record is not a YAML mapping")
            continue
        record_id = item.get("id")
        if not isinstance(record_id, str) or not ID_RE.match(record_id):
            add_issue(issues, rel(root, path), "missing or invalid id")
        elif record_id in record_data:
            add_issue(issues, rel(root, path), "duplicate record id " + record_id)
        record_data[record_id] = item
        if isinstance(record_id, str):
            id_paths[record_id] = rel(root, path)
        required = SOURCE_REQUIRED if rel(root, path).startswith("sources/records/") else KNOWLEDGE_REQUIRED
        for field in required:
            if field not in item:
                add_issue(issues, rel(root, path), "missing required field " + field)
        if rel(root, path).startswith("knowledge/"):
            for claim in item.get("claims") or []:
                if not isinstance(claim, dict):
                    add_issue(issues, rel(root, path), "claim is not a mapping")
                    continue
                for field in CLAIM_REQUIRED:
                    if field not in claim:
                        add_issue(issues, rel(root, path), "claim missing required field " + field)
        actual = rel(root, path)
        if actual not in index_paths:
            add_issue(issues, "index", "orphan record " + actual)
    known_ids.update(record_data)
    validate_lifecycle(record_data, id_paths, known_ids, issues)
    validate_provenance(record_data, id_paths, issues)
    for entry_path in index_paths:
        target = root / entry_path
        if target.is_file() and target in record_data:
            entry_id = next((e.get("id") for e in entries if isinstance(e, dict) and e.get("path") == entry_path), None)
            if entry_id != record_data[target].get("id"):
                add_issue(issues, "index", "id/path mismatch " + entry_path)
    def references(item: dict[str, Any]):
        refs = []
        for key in ("sources", "related"):
            refs.extend(item.get(key) or [])
        for claim in item.get("claims") or []:
            if isinstance(claim, dict):
                for key in ("evidence", "superseded_by", "contradicted_by"):
                    refs.extend(claim.get(key) or [])
                for locator in claim.get("locators") or []:
                    if isinstance(locator, dict) and locator.get("evidence"):
                        refs.append(locator["evidence"])
        return refs
    for path, item in record_data.items():
        rid = str(item.get("id", "?"))
        for ref in references(item):
            if isinstance(ref, str) and ref not in known_ids:
                add_issue(issues, "references", rid + " -> " + ref)
        for claim in item.get("claims") or []:
            if not isinstance(claim, dict):
                continue
            for locator in claim.get("locators") or []:
                if not isinstance(locator, dict):
                    continue
                value = locator.get("locator")
                if not isinstance(value, str) or ":" not in value:
                    continue
                file_part, _, line_part = value.rpartition(":")
                if not line_part.isdigit() or not file_part:
                    continue
                target = root / file_part
                if path_has_symlink(root, target) or not resolved_within(root, target):
                    add_issue(issues, "locators", rid + " locator outside brain: " + value)
                    continue
                if not target.is_file():
                    add_issue(issues, "locators", rid + " locator file missing: " + value)
                    continue
                total = len(read(target).splitlines())
                if int(line_part) < 1 or int(line_part) > max(total, 1):
                    add_issue(issues, "locators", rid + " locator line out of range: " + value)
        status_value = item.get("status")
        if status_value == "archived" and not (item.get("archive_reason") or item.get("superseded_by")):
            add_issue(issues, "archive", rid + " archived without archive_reason or superseded_by")
        if status_value == "stale" and not item.get("superseded_by"):
            add_issue(issues, "archive", rid + " stale without superseded_by")
    log = data.get(root / "log.yaml")
    if not isinstance(log, dict) or not isinstance(log.get("events"), list):
        add_issue(issues, "log", "events list missing")
    else:
        seen: set[str] = set()
        previous: dt.datetime | None = None
        for event in log["events"]:
            if not isinstance(event, dict):
                add_issue(issues, "log", "event is not a mapping")
                continue
            event_id = event.get("id")
            if not isinstance(event_id, str) or not event_id:
                add_issue(issues, "log", "event id missing")
            elif event_id in seen:
                add_issue(issues, "log", "duplicate event id " + event_id)
            seen.add(event_id)
            for field in ("timestamp", "action", "actor"):
                if not isinstance(event.get(field), str) or not event.get(field):
                    add_issue(issues, "log", f"{event_id or '?'} missing {field}")
            timestamp = event.get("timestamp")
            if not iso_timestamp(timestamp):
                add_issue(issues, "log", f"{event_id or '?'} invalid timestamp")
            else:
                current = dt.datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if previous and current < previous:
                    add_issue(issues, "log", "timestamps are not chronological")
                previous = current
            for key in ("knowledge_refs", "source_refs"):
                for ref in event.get(key) or []:
                    if isinstance(ref, str) and ref not in known_ids:
                        add_issue(issues, "log", f"{event_id or '?'} dangling {key}: {ref}")
    raw_dir = root / "sources/raw"
    if raw_dir.is_dir():
        for path in raw_dir.rglob("*"):
            if path_has_symlink(root, path):
                add_issue(issues, "raw immutability", "raw snapshot path contains symlink: " + rel(root, path))
    for item in data.values():
        if isinstance(item, dict):
            capture = item.get("capture")
            snapshot = capture.get("snapshot_path") if isinstance(capture, dict) else None
            if snapshot not in (None, "null", "~") and (not isinstance(snapshot, str) or not snapshot_path_is_safe(root, snapshot)):
                add_issue(issues, "raw immutability", "snapshot missing, outside sources/raw, or symlinked: " + str(snapshot))
    for path in yaml_files(root):
        for description in privacy_hits(read(path)):
            add_issue(issues, "privacy", rel(root, path) + " " + description)
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in {".write-lock", "projections", ".git"}]
        for name in files:
            if name.endswith(".md"):
                for description in privacy_hits(read(Path(current) / name)):
                    add_issue(issues, "privacy", rel(root, Path(current) / name) + " " + description)


def validate(root: Path, degraded_ok: bool, lock_session: str = "") -> int:
    issues: list[str] = []
    if not root.is_dir():
        print("Brain root: " + str(root))
        print("RESULT: FAIL (brain root missing)")
        return 1
    lock = root / ".write-lock"
    if lock.exists():
        owner = lock / "owner.yaml"
        owner_text = ""
        if owner.is_file():
            try:
                owner_text = owner.read_text(encoding="utf-8", errors="replace")
            except OSError:
                owner_text = ""
        own = bool(lock_session) and lock_session in owner_text
        if not own:
            add_issue(issues, "lock", "active foreign/stuck .write-lock"
                      + (" (owner.yaml present)" if owner.is_file() else ""))
        else:
            print("Lock: held by this session (" + lock_session + "), validation allowed")
    validate_full(root, issues)
    mode = "FULL (pyyaml)" if HAS_YAML else "FULL (bundled yaml_min)"
    print("Brain root: " + str(root))
    print("Validation mode: " + mode)
    print("Checks: YAML, required fields, IDs, index/record coverage, evidence/related references, "
          "lifecycle fields, provenance/web trust, privacy, raw immutability, log invariants, lock state")
    if issues:
        print("RESULT: FAIL")
        for issue in issues:
            print("  - " + issue)
        return 1
    print("RESULT: FULL PASS")
    return 0


def report_contradictions(root: Path) -> int:
    """Report only: candidate contradictions between active knowledge records."""
    data: dict[Path, Any] = {}
    for path in record_files(root):
        try:
            data[path] = load(path)
        except Exception:
            continue
    records: dict[str, dict[str, Any]] = {}
    id_paths: dict[str, str] = {}
    for path, item in data.items():
        if not isinstance(item, dict):
            continue
        rid = item.get("id")
        if isinstance(rid, str):
            records[rid] = item
            id_paths[rid] = rel(root, path)
    findings = contradiction_report(records, id_paths)
    if not findings:
        print("CONTRADICTIONS: none")
        return 0
    print("CONTRADICTIONS: " + str(len(findings)))
    for finding in findings:
        print("  - " + finding["a"] + " <> " + finding["b"]
              + " (overlap " + str(finding["overlap"]) + "): " + finding["hint"])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brain-root", required=True, type=Path)
    parser.add_argument("--degraded-ok", action="store_true", help="Allow a structural-only result when PyYAML is unavailable")
    parser.add_argument("--lock-session", default="",
                        help="Session id whose own write lock does not fail validation")
    parser.add_argument("--contradictions", action="store_true",
                        help="Report candidate contradictions instead of validating")
    args = parser.parse_args()
    root = args.brain_root.expanduser().resolve()
    if args.contradictions:
        return report_contradictions(root)
    return validate(root, args.degraded_ok, args.lock_session)


if __name__ == "__main__":
    raise SystemExit(main())
