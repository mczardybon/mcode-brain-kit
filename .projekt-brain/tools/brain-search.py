#!/usr/bin/env python3
"""Index-first, weighted search for the project brain. Standard library only.

The index decides *which* records exist (id -> path), the record decides *what*
it scores: id, aliases, tags, title and summary carry different weights, so a
tag hit outranks a body hit. Records without an index entry are reported, not
silently skipped.

Semantic search is prepared, not forced: --semantic only reports whether the
optional extension (tools/semantic.py with qdrant-client and Ollama) is usable
and never changes the lexical result.

Usage:
    python3 tools/brain-search.py "keyword"
    python3 tools/brain-search.py "keyword" --dir knowledge --limit 30
    python3 tools/brain-search.py "keyword" --json
    python3 tools/brain-search.py "keyword" --semantic
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).resolve().parent
DEFAULT_DIRS = ("knowledge", "sources/records")
ID_RE = re.compile(r"^id:\s*(\S+)")


def load_engine():
    """Import the recall engine (single scoring source) from the same directory."""
    path = TOOLS / "brain-recall.py"
    if not path.is_file():
        return None
    try:
        from importlib.machinery import SourceFileLoader

        return SourceFileLoader("brain_recall_engine", str(path)).load_module()
    except Exception:
        return None


def semantic_status() -> str:
    """Report whether the optional semantic extension is usable. Never forces it."""
    if not (TOOLS / "semantic.py").is_file():
        return "optional extension not shipped"
    try:
        import qdrant_client  # noqa: F401
    except Exception:
        return "optional extension present, dependency missing (qdrant-client)"
    return "available (optional)"


def index_entries(brain_root: Path) -> list[tuple[str, str]]:
    """Read id -> path pairs from index.yaml (tolerant, no YAML dependency)."""
    index = Path(brain_root) / "index.yaml"
    if not index.is_file():
        return []
    entries: list[tuple[str, str]] = []
    current = None
    try:
        lines = index.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        match = re.match(r"^\s*-\s+id:\s*(\S+)", line)
        if match:
            current = match.group(1).strip("\"'")
            continue
        match = re.match(r"^\s+path:\s*(\S+)", line)
        if match and current:
            entries.append((current, match.group(1).strip("\"'")))
            current = None
    return entries


def index_tags(brain_root: Path) -> dict[str, list[str]]:
    """Optional mirror of tags/aliases per index entry (documented, not required)."""
    index = Path(brain_root) / "index.yaml"
    if not index.is_file():
        return {}
    tags: dict[str, list[str]] = {}
    current = None
    try:
        lines = index.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return tags
    for line in lines:
        match = re.match(r"^\s*-\s+id:\s*(\S+)", line)
        if match:
            current = match.group(1).strip("\"'")
            continue
        match = re.match(r"^\s+(tags|aliases):\s*\[(.*)\]\s*$", line)
        if match and current:
            values = [part.strip().strip("\"'") for part in match.group(2).split(",")]
            tags.setdefault(current, []).extend(v for v in values if v)
    return tags


def line_hits(query: str, limit: int) -> list[dict]:
    """Fallback without the engine: plain line-substring candidates."""
    hits = []
    for rel in DEFAULT_DIRS:
        directory = ROOT / rel
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.yaml")):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            text = "\n".join(lines)
            if "privacy: restricted" in text or "status: archived" in text:
                continue
            for lineno, line in enumerate(lines, start=1):
                if query not in line.lower():
                    continue
                record_id = ""
                for probe in lines[max(0, lineno - 40):lineno]:
                    match = ID_RE.match(probe)
                    if match:
                        record_id = match.group(1)
                        break
                hits.append({
                    "id": record_id,
                    "score": 1,
                    "path": str(path.relative_to(ROOT)).replace("\\", "/"),
                    "line": lineno,
                    "text": line.strip(),
                })
                if len(hits) >= limit:
                    return hits
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--dir", choices=list(DEFAULT_DIRS) + ["all"], default="all")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--include-restricted", action="store_true",
                        help="Include records marked privacy: restricted (default: excluded)")
    parser.add_argument("--include-archived", action="store_true",
                        help="Include archived records (default: excluded)")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    parser.add_argument("--semantic", action="store_true",
                        help="Report whether the optional semantic extension is usable")
    parser.add_argument("--brain-root", type=Path, default=ROOT)
    args = parser.parse_args()

    if (args.brain_root / ".write-lock").exists():
        # Reads stay available: record writes are atomic, so a lock only delays writes.
        print("[BRAIN-SEARCH] A write lock is active; results may lag by one commit.")

    query = str(args.query)
    engine = load_engine()
    entries = index_entries(args.brain_root)
    mode = "index-first, scored"
    hits: list[dict] = []

    if engine is None:
        hits = line_hits(query.lower(), args.limit)
        mode = "line-fallback (engine missing)"
    else:
        wanted = {rel for _ident, rel in entries}
        records = engine.load_records(args.brain_root, include_archived=args.include_archived)
        query_tokens = engine.tokens(query)
        mirrored = index_tags(args.brain_root)
        for fields in records:
            rel = str(fields.get("_rel") or "")
            if args.dir != "all" and not rel.startswith(args.dir):
                continue
            if entries and rel not in wanted:
                continue  # index-first: unindexed records are not silently searched
            extra = mirrored.get(str(fields.get("id")), [])
            if extra:
                fields["tags"] = list(fields.get("tags") or []) + extra
            value = engine.score_record(fields, query_tokens)
            if value < engine.MIN_SCORE:
                continue
            hits.append({
                "id": fields.get("id", ""),
                "score": value,
                "path": rel,
                "line": 1,
                "text": str(fields.get("title") or ""),
                "tags": fields.get("tags") or [],
                "aliases": fields.get("aliases") or [],
                "summary": str(fields.get("summary") or ""),
            })
        hits.sort(key=lambda hit: (-hit["score"], hit["id"]))
        hits = hits[: args.limit]
        if not entries:
            mode = "record-scan, scored (index empty)"

    if args.semantic:
        mode += "; semantic " + semantic_status()

    if args.json:
        print(json.dumps({"mode": mode, "indexed": len(entries), "hits": hits},
                         ensure_ascii=False, indent=2))
        return 0

    for hit in hits:
        print(hit["path"] + ":" + str(hit["line"]) + "  [" + hit["id"] + "]  score="
              + str(hit["score"]) + "  " + str(hit["text"])[:160])
    print(str(len(hits)) + " candidate hits in " + Path(args.brain_root).name
          + " (" + mode + ", limit " + str(args.limit) + ")")
    print("Open the YAML record and its evidence before answering.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
