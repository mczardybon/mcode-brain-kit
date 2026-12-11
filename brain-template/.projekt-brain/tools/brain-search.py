#!/usr/bin/env python3
"""Keyword search for the project brain. Python standard library only, no packages.

Usage:
    python3 tools/brain-search.py "keyword"
    python3 tools/brain-search.py "keyword" --dir knowledge --limit 30

Searches YAML records under knowledge/ and sources/records/
(case- and diacritic-insensitive) and reports file, line, stable record id,
and the matched line. Results are candidates only: open the YAML record and
its evidence before answering.
"""
import argparse
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIRS = ("knowledge", "sources/records")
ID_RE = re.compile(r"^id:\s*(\S+)")


def fold(text):
    return unicodedata.normalize("NFKC", text).lower()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--dir", choices=list(DEFAULT_DIRS) + ["all"], default="all")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument(
        "--include-restricted",
        action="store_true",
        help="Include records marked privacy: restricted (default: excluded)",
    )
    parser.add_argument(
        "--include-archived",
        action="store_true",
        help="Include archived records (default: excluded, they are history only)",
    )
    args = parser.parse_args()

    if (ROOT / ".write-lock").exists():
        raise SystemExit("brain is being written (.write-lock present); retry after commit.")

    query = fold(args.query)
    dirs = [d for d in DEFAULT_DIRS if args.dir in (d, "all")]
    shown = 0
    for rel in dirs:
        base = ROOT / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.yaml")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, start=1):
                if query not in fold(line):
                    continue
                record_id = ""
                for probe in lines[max(0, lineno - 40):lineno]:
                    match = ID_RE.match(probe)
                    if match:
                        record_id = match.group(1)
                        break
                record_text = "\n".join(lines)
                if not args.include_restricted and "privacy: restricted" in record_text:
                    continue
                if not args.include_archived and "status: archived" in record_text:
                    continue
                print(f"{path.relative_to(ROOT)}:{lineno}  [{record_id}]  {line.strip()}")
                shown += 1
                if shown >= args.limit:
                    raise SystemExit(0)
    print(f"{shown} candidate hits in {ROOT.name} (limit {args.limit})")
    print("Open the YAML record and its evidence before answering.")


if __name__ == "__main__":
    main()
