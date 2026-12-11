#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""brain-upgrade.py - idempotently merge new template content into a project brain.

Merges the canonical template's new WP15-systemfix content (knowledge records,
source records, regex-check.py tool, protocol block, index entries and a log
event) into the target project's .projekt-brain WITHOUT clobbering existing
project-local content. Safe to run repeatedly (idempotent). After the merge it
runs brain-validate.py and reports the result.

Usage:
  python brain-upgrade.py --project <project-root>
  python brain-upgrade.py --project <project-root> --template <template-root>
  python brain-upgrade.py --project <project-root> --dry-run
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_TEMPLATE = r"C:\Users\Marius\.minimax\brain-template"


def load_yaml(path):
    import yaml
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def dump_yaml(obj, path):
    import yaml
    text = yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, default_flow_style=False)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def merge_tree(src, dst, backup_root=None):
    """Copy new/changed files from src into dst additively.

    Files already present in dst are left untouched unless backup_root is set,
    in which case a differing file is backed up before being overwritten.
    Returns (added, backed_up).
    """
    added = 0
    backed_up = 0
    for base, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".write-lock")]
        rel = os.path.relpath(base, src)
        dest_dir = Path(dst) if rel == "." else Path(dst) / rel
        dest_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            sp = os.path.join(base, name)
            dp = str(dest_dir / name)
            if not os.path.isfile(dp):
                shutil.copy2(sp, dp)
                added += 1
            elif backup_root is not None:
                with open(sp, "rb") as f1, open(dp, "rb") as f2:
                    if f1.read() == f2.read():
                        continue
                bk = Path(backup_root) / rel / name
                bk.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dp, bk)
                backed_up += 1
                shutil.copy2(sp, dp)
                added += 1
    return added, backed_up


def index_ids(path):
    data = load_yaml(path)
    out = set()
    for key in ("knowledge", "sources"):
        for entry in data.get(key) or []:
            if isinstance(entry, dict) and entry.get("id"):
                out.add(entry["id"])
    return out


def record_files(dst):
    """Yield (rel_path, record_id) for every record YAML under knowledge/ and sources/records/."""
    found = []
    for rel, prefix in (("knowledge", "knowledge/"), ("sources", "sources/records")):
        base = Path(dst) / rel
        if not base.is_dir():
            continue
        for root, _dirs, files in os.walk(base):
            for name in files:
                if not name.endswith((".yaml", ".yml")):
                    continue
                full = Path(root) / name
                data = load_yaml(full)
                rid = data.get("id")
                rel_path = str(full.relative_to(dst)).replace("\\", "/")
                found.append((rel_path, rid))
    return found


def register_index(dst):
    """Ensure every record file under knowledge/ and sources/records/ is indexed."""
    index_path = Path(dst) / "index.yaml"
    data = load_yaml(index_path)
    if not isinstance(data, dict):
        data = {}
    for key in ("knowledge", "sources"):
        data.setdefault(key, [])
    existing = index_ids(index_path)
    added = 0
    for rel_path, rid in record_files(dst):
        if rid and rid not in existing:
            bucket = "knowledge" if rel_path.startswith("knowledge/") else "sources"
            data[bucket].append({"id": rid, "path": rel_path})
            existing.add(rid)
            added += 1
    if added:
        dump_yaml(data, index_path)
    return added


def add_protocol_block(dst, template):
    """Add the template's wp15_systemfix protocol block if the target lacks it.

    `template` is the brain root (i.e. <...>/.projekt-brain), so the protocol
    file lives at template/agents/protocol.yaml.
    """
    tpl = load_yaml(Path(template) / "agents" / "protocol.yaml")
    block = tpl.get("wp15_systemfix")
    if not isinstance(block, dict):
        return False
    proto_path = Path(dst) / "agents" / "protocol.yaml"
    if not proto_path.is_file():
        return False
    if "wp15_systemfix" in load_yaml(proto_path):
        return False
    data = load_yaml(proto_path)
    data["wp15_systemfix"] = block
    dump_yaml(data, proto_path)
    return True


def append_log(dst, rid, now_iso):
    log_path = Path(dst) / "log.yaml"
    data = load_yaml(log_path)
    if not isinstance(data, dict):
        data = {"version": 1, "events": []}
    events = data.setdefault("events", [])
    if not isinstance(events, list):
        events = data["events"] = []
    if any(isinstance(e, dict) and e.get("id") == rid for e in events):
        return False
    event = {
        "id": rid,
        "timestamp": now_iso,
        "action": "update",
        "actor": "brain-upgrade",
        "knowledge_refs": ["knowledge-regex-verification", "knowledge-test-acceptance-artifact", "knowledge-media-mcp-routing"],
        "source_refs": ["source-wp15-systemfix"],
    }
    events.append(event)
    dump_yaml(data, log_path)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--template", default=DEFAULT_TEMPLATE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    project = Path(args.project).expanduser().resolve()
    template = Path(args.template).expanduser().resolve()
    src_brain = template / ".projekt-brain"
    dst_brain = project / ".projekt-brain"

    print("project :", project)
    print("template:", src_brain)
    if not (src_brain / "tools").is_dir():
        print("FAIL: template tools missing at " + str(src_brain / "tools"))
        return 1
    if not dst_brain.is_dir():
        print("FAIL: no .projekt-brain to upgrade at " + str(dst_brain))
        return 1
    if args.dry_run:
        print("DRY-RUN: would merge knowledge/, sources/records/, tools/, protocol block, index and log")
        return 0

    # additive knowledge + sources
    k_added, _ = merge_tree(src_brain / "knowledge", dst_brain / "knowledge")
    s_added, _ = merge_tree(src_brain / "sources" / "records", dst_brain / "sources" / "records")
    # tools with backup of any differing project-local file
    bak = str(dst_brain / "tools" / (".bak-tools-" + time.strftime("%Y%m%d-%H%M%S")))
    t_added, t_baked = merge_tree(src_brain / "tools", dst_brain / "tools", backup_root=bak)
    idx_added = register_index(dst_brain)
    proto_added = add_protocol_block(dst_brain, src_brain)
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    log_added = append_log(dst_brain, "evt-wp15-systemfix", now_iso)

    print("knowledge added :", k_added)
    print("sources added   :", s_added)
    print("tools added     :", t_added, "| backed up:", t_baked, ("| " + bak) if t_baked else "")
    print("index entries   :", idx_added)
    print("protocol block  :", "added" if proto_added else "already present")
    print("log event       :", "added" if log_added else "already present")

    validator = str(dst_brain / "tools" / "brain-validate.py")
    result = subprocess.run(
        [sys.executable, validator, "--brain-root", str(dst_brain)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    tail = (result.stdout or "").strip().splitlines()
    verdict = tail[-1] if tail else "?"
    print("validate        :", verdict)
    return 0 if result.returncode == 0 else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print("FAIL:", repr(exc))
        raise SystemExit(1)
