#!/usr/bin/env python3
"""Canonical project-brain root preflight (standard library only).

Two modes:
  --deep (default)  full check including the duplicate scan over the tree
  --fast            no tree walk; for hooks with a tight time budget

The duplicate scan prunes heavy build folders and stops at --max-depth so a
repository with hundreds of thousands of files stays fast.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

STARTUP_YAML = ("brain.yaml", "index.yaml", "schema.yaml", "agents/protocol.yaml")
LOG_FILE = "log.yaml"
DEFAULT_MAX_DEPTH = 6
PRUNE = {
    ".git",
    ".write-lock",
    "node_modules",
    ".tools",
    ".venv",
    "venv",
    "target",
    "dist",
    "build",
    ".next",
    "__pycache__",
    "vendor",
    ".pnpm-store",
    ".cache",
}


def is_link_or_junction(path: Path) -> bool:
    """Detect symbolic links and Windows junctions without resolving first."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def path_has_link_component(path: Path) -> bool:
    """Detect a link/junction in the path before any resolved-root comparison."""
    current = path
    components = list(current.parents)[::-1] + [current]
    return any(is_link_or_junction(component) for component in components)


def resolve(path: Path) -> Path:
    return path.expanduser().resolve()


def within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def candidate_brains(project_root: Path, canonical: Path, max_depth: int = DEFAULT_MAX_DEPTH) -> tuple[list[str], list[str]]:
    """Return (live_candidates, reference_brains).

    A .projekt-brain carrying a .brain-reference marker file is a shipped
    reference/template/example/test brain, not a live second instance. It is
    excluded from live_candidates (so it never fails the one-brain invariant)
    but is returned separately for transparency. Unmarked second brains stay in
    live_candidates, so a genuine duplicate still fails the preflight.
    """
    live: list[str] = []
    references: list[str] = []
    for current, dirs, _files in os.walk(project_root, followlinks=False):
        current_path = Path(current)
        try:
            relative = current_path.relative_to(project_root)
            depth = 0 if str(relative) == "." else len(relative.parts)
        except ValueError:
            depth = max_depth + 1
        dirs[:] = [d for d in dirs if d not in PRUNE]
        if depth >= max_depth:
            dirs[:] = []
            continue
        if current_path.name != ".projekt-brain":
            continue
        candidate = resolve(current_path)
        if candidate == canonical:
            continue
        suffix = " (symlink/junction)" if path_has_link_component(current_path) else ""
        label = str(candidate) + suffix
        if (current_path / ".brain-reference").is_file():
            references.append(label)
        else:
            live.append(label)
    return sorted(set(live), key=str.lower), sorted(set(references), key=str.lower)


def last_log_event(log_path: Path) -> str:
    if not log_path.is_file():
        return "unavailable (log.yaml missing)"
    event_id = None
    timestamp = None
    in_events = False
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if re.match(r"^events\s*:", line):
            in_events = True
        if in_events:
            match = re.match(r"^\s*-\s+id\s*:\s*(.+?)\s*$", line)
            if match:
                event_id = match.group(1).strip()
                timestamp = None
            match = re.match(r"^\s+timestamp\s*:\s*(.+?)\s*$", line)
            if match and event_id:
                timestamp = match.group(1).strip()
    if event_id is None:
        return "unavailable (no event found)"
    return event_id + (" @ " + timestamp if timestamp else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--query", help="Optional query shown in the diagnostic output")
    parser.add_argument("--fast", action="store_true", help="skip the tree walk for duplicates")
    parser.add_argument("--deep", action="store_true", help="force the full duplicate scan")
    parser.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH,
                        help="maximum depth for the duplicate scan (default 4)")
    args = parser.parse_args()

    fast = args.fast and not args.deep
    project_arg = args.project_root.expanduser()
    project_root = resolve(project_arg)
    canonical_arg = project_arg / ".projekt-brain"
    canonical = resolve(canonical_arg)
    issues: list[str] = []
    if not project_root.is_dir():
        issues.append("project root does not exist or is not a directory")
    if path_has_link_component(canonical_arg):
        issues.append("canonical .projekt-brain is a symlink/junction")
    if not within(canonical, project_root):
        issues.append("canonical brain root resolves outside project root")
    if not canonical.is_dir():
        issues.append("canonical .projekt-brain directory is missing")

    missing = [name for name in STARTUP_YAML if not (canonical / name).is_file()]
    if missing:
        issues.append("missing startup YAML: " + ", ".join(missing))

    override = os.environ.get("PROJECT_BRAIN_PATH", "").strip()
    if override:
        override_arg = Path(override).expanduser()
        override_path = resolve(override_arg)
        if path_has_link_component(override_arg):
            issues.append("PROJECT_BRAIN_PATH uses a symlink/junction")
        if not within(override_path, project_root):
            issues.append("PROJECT_BRAIN_PATH resolves outside project root")
        if override_path != canonical:
            issues.append("external PROJECT_BRAIN_PATH is set: " + override)
        override_status = "set to canonical root" if not path_has_link_component(override_arg) and override_path == canonical else "external or linked override present"
    else:
        override_status = "unset"

    if fast:
        candidates: list[str] = []
        references: list[str] = []
        candidate_text = "skipped (fast mode)"
    else:
        candidates, references = (
            candidate_brains(project_root, canonical, max(1, args.max_depth))
            if project_root.is_dir() else ([], [])
        )
        candidate_text = "none" if not candidates else ", ".join(candidates)
        if candidates:
            issues.append("second brain candidate(s): " + ", ".join(candidates)
                          + " (canonical first brain: " + str(canonical) + ")")

    lock = canonical / ".write-lock"
    if lock.is_dir():
        owner = lock / "owner.yaml"
        lock_status = "ACTIVE" + (" (owner.yaml present)" if owner.is_file() else " (owner.yaml missing)")
    elif lock.exists():
        lock_status = "INVALID (lock path is not a directory)"
        issues.append(".write-lock exists but is not a directory")
    else:
        lock_status = "clear"

    print("Project root: " + str(project_root))
    print("Canonical brain root: " + str(canonical))
    print("Startup order: " + " -> ".join(STARTUP_YAML))
    print("Startup YAML: " + ("present" if not missing else "missing: " + ", ".join(missing)))
    print("PROJECT_BRAIN_PATH: " + override_status)
    print("Lock status: " + lock_status)
    print("Last log event: " + last_log_event(canonical / LOG_FILE))
    print("Search candidates: " + candidate_text)
    if references:
        print("Reference brains (marked .brain-reference, shipped "
              + "reference/template/test - skipped, not a live duplicate): "
              + ", ".join(references))
    if fast:
        print("Mode: fast")
    if args.query:
        print("Query: " + args.query)
    if issues:
        print("PREFLIGHT: FAIL")
        for issue in issues:
            print("  - " + issue)
        return 1
    print("PREFLIGHT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
