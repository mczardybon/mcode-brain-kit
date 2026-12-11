#!/usr/bin/env python3
"""Budgeted recall for the project brain: scores records, renders a context block.

The recall engine is the single place that decides which records belong to a
prompt. The router hook calls it on every prompt; the CLI serves debugging and
tests. Standard library only, tolerant of broken YAML.

Rules:
  * project brain only - no cross-project knowledge, no search reordering
  * archived/stale/rejected records and privacy: restricted are never injected
  * every hit names id, title, short text and source path (citation duty)

Usage:
    python3 tools/brain-recall.py "keyword"
    python3 tools/brain-recall.py "keyword" --brain-root . --limit 5 --json
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

DEFAULT_DIRS = ("knowledge", "sources/records")
SKIP_PARTS = {"sources/raw", "projections", "templates", "tools", ".write-lock", "__pycache__"}
MAX_LINES_PER_FILE = 120
MAX_FILES = 400
STOPWORDS = {
    "der", "die", "das", "den", "dem", "des", "und", "oder", "ist", "sind", "war",
    "mit", "ohne", "fuer", "für", "auf", "ein", "eine", "einen", "einem", "eines",
    "nicht", "auch", "als", "wie", "im", "in", "am", "an", "zu", "zur", "zum",
    "es", "werden", "wird", "soll", "sollen", "kann", "kannst", "muss", "dass",
    "the", "and", "or", "for", "with", "that", "this", "from", "into", "was",
    "you", "your", "are", "but", "all", "any", "can", "has", "have", "how",
}
WEIGHTS = {"id": 6, "aliases": 5, "tags": 4, "title": 3, "summary": 2}
MIN_SCORE = 3


def _messages():
    """German agent-facing texts live in messages.yaml (code stays English)."""
    path = Path(__file__).resolve().parent / "brain-messages.py"
    try:
        from importlib.machinery import SourceFileLoader

        return SourceFileLoader("brain_messages_recall", str(path)).load_module()
    except Exception:
        class _Fallback:
            @staticmethod
            def get(name, default=""):
                return default

        return _Fallback()


def fold(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).lower()


def tokens(text: str) -> list[str]:
    """Word tokens of a query; very short queries fall back to the raw string.

    A single character (or a query made only of stopwords) must still be
    searchable - the kit's own search test relies on that. The fallback keeps
    the same scoring, so only id/tag/title matches reach the minimum score.
    """
    out = []
    for raw in re.split(r"[^0-9A-Za-z\u00c0-\u024f]+", fold(text)):
        if len(raw) >= 3 and raw not in STOPWORDS:
            out.append(raw)
    if not out:
        raw_query = fold(text).strip()
        if raw_query:
            out.append(raw_query)
    return out


def _scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _inline_list(value: str) -> list[str]:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in inner.split(",") if _scalar(part)]
    return []


def read_fields(path: Path) -> dict:
    """Tolerant top-level field reader (no YAML dependency)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    fields: dict[str, object] = {"_path": str(path)}
    block_key = None
    block: list[str] = []
    for index, line in enumerate(text.splitlines()):
        if index >= MAX_LINES_PER_FILE:
            break
        if not line.strip() or line.lstrip().startswith("#") or line.strip() == "---":
            continue
        if block_key is not None:
            if line.startswith((" ", "\t", "-")):
                block.append(line.strip())
                continue
            fields[block_key] = " ".join(part for part in block if part)
            block_key, block = None, []
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if not match:
            continue
        key, value = match.group(1), match.group(2)
        if value in (">", "|", ">-", "|-"):
            block_key, block = key, []
            continue
        if value == "":
            fields.setdefault(key, [])
            continue
        inline = _inline_list(value)
        fields[key] = inline if inline else _scalar(value)
    if block_key is not None:
        fields[block_key] = " ".join(part for part in block if part)
    for key in ("tags", "aliases", "sources", "related"):
        value = fields.get(key)
        if isinstance(value, list):
            continue
        if isinstance(value, str) and value:
            fields[key] = _inline_list(value) or [value]
        else:
            fields[key] = []
    return fields


def record_paths(brain_root: Path) -> list[Path]:
    paths: list[Path] = []
    for rel in DEFAULT_DIRS:
        base = Path(brain_root) / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.yaml")):
            if len(paths) >= MAX_FILES:
                return paths
            if any(part in SKIP_PARTS for part in path.parts):
                continue
            paths.append(path)
    return paths


def load_records(brain_root, include_archived: bool = False) -> list[dict]:
    records = []
    root = Path(brain_root)
    for path in record_paths(root):
        fields = read_fields(path)
        if not fields.get("id"):
            continue
        status = str(fields.get("status") or "active")
        if not include_archived and status in ("archived", "stale", "rejected"):
            continue
        if str(fields.get("privacy") or "private") == "restricted":
            continue
        fields["status"] = status
        try:
            fields["_rel"] = str(path.relative_to(root)).replace("\\", "/")
        except ValueError:
            fields["_rel"] = str(path)
        records.append(fields)
    return records


def score_record(fields: dict, query_tokens: list[str]) -> int:
    if not query_tokens:
        return 0
    ident = fold(fields.get("id", ""))
    title = fold(fields.get("title", ""))
    summary = fold(fields.get("summary", ""))
    tags = " ".join(fold(tag) for tag in fields.get("tags") or [])
    aliases = " ".join(fold(alias) for alias in fields.get("aliases") or [])
    total = 0
    for token in query_tokens:
        if token in ident:
            total += WEIGHTS["id"]
        if token in aliases:
            total += WEIGHTS["aliases"]
        if token in tags:
            total += WEIGHTS["tags"]
        if token in title:
            total += WEIGHTS["title"]
        if token in summary:
            total += WEIGHTS["summary"]
    return total


def recall(brain_root, query: str, limit: int = 3, include_archived: bool = False) -> list[dict]:
    """Return the highest scoring records of the project brain, best first."""
    root = Path(brain_root)
    if not root.is_dir() or not str(query or "").strip():
        return []
    query_tokens = tokens(query)
    if not query_tokens:
        return []
    hits = []
    for fields in load_records(root, include_archived=include_archived):
        value = score_record(fields, query_tokens)
        if value < MIN_SCORE:
            continue
        hits.append({
            "id": fields["id"],
            "title": str(fields.get("title") or ""),
            "summary": str(fields.get("summary") or ""),
            "tags": fields.get("tags") or [],
            "aliases": fields.get("aliases") or [],
            "status": fields.get("status") or "active",
            "source": fields.get("_rel") or "",
            "score": value,
        })
    raw = " ".join(fold(query).split())
    for hit in hits:
        names = {fold(hit["id"])}
        names.update(fold(alias) for alias in hit.get("aliases") or [])
        names.add(fold(hit.get("title") or ""))
        if raw and raw in names:
            # An exact id, alias or title names the record - it ranks first.
            hit["score"] += 100
    hits.sort(key=lambda hit: (-hit["score"], hit["id"]))
    return hits[: max(1, int(limit))]


def render_line(hit: dict, summary_chars: int = 160) -> str:
    summary = " ".join(str(hit.get("summary") or "").split())
    if len(summary) > summary_chars:
        summary = summary[: summary_chars - 1].rstrip() + "…"
    parts = ["- " + str(hit.get("id")), str(hit.get("title") or "").strip()]
    if summary:
        parts.append("Kurz: " + summary)
    if hit.get("source"):
        parts.append("Quelle: " + str(hit["source"]))
    return " · ".join(part for part in parts if part)


def apply_budget(hits: list[dict], budget: int) -> list[dict]:
    kept: list[dict] = []
    used = 0
    for hit in hits:
        cost = len(render_line(hit)) + 1
        if kept and used + cost > max(200, int(budget)):
            break
        kept.append(hit)
        used += cost
    return kept


def render(hits: list[dict], budget: int = 1200) -> str:
    """Compact injection block. Empty string when there is nothing to inject."""
    hits = apply_budget(list(hits), budget)
    if not hits:
        return ""
    lines = [
        "[BRAIN-RECALL] " + str(len(hits)) + " " + _messages().get("recall_header")
    ]
    lines.extend(render_line(hit) for hit in hits)
    lines.append(_messages().get("recall_footer"))
    return "\n".join(lines)


def default_brain_root() -> Path:
    return Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="Budgeted project-brain recall")
    parser.add_argument("query")
    parser.add_argument("--brain-root", type=Path, default=default_brain_root())
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--budget", type=int, default=1200)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--include-archived", action="store_true")
    args = parser.parse_args()

    hits = recall(args.brain_root, args.query, limit=args.limit,
                  include_archived=args.include_archived)
    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0
    block = render(hits, budget=args.budget)
    print(block if block else "BRAIN-RECALL: no hits")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
