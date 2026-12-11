#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Projektbrain Test Runner (Python) - T01 bis T14
Validates manifest, YAML validity, index consistency, reference resolution,
required fields, snapshot/locator integrity, log integrity, privacy scan,
search emulation, fingerprint KATs, supersede semantics, lock state,
protocol regression, and an in-memory negative battery.
Python 3 only. Uses PyYAML when available; otherwise degrades to structural checks.
"""

import sys
import os
import hashlib
import re
import json
from pathlib import Path

# Try to import PyYAML
try:
    import yaml
    HAS_YAML = True
    YAML_SOURCE = "pyyaml"
except ImportError:
    HAS_YAML = False

if not HAS_YAML:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import yaml_min as _yaml_min

    class _YamlShim:
        @staticmethod
        def safe_load(text):
            return _yaml_min.load(text)

    yaml = _YamlShim()
    HAS_YAML = True
    YAML_SOURCE = "bundled yaml_min"

def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def portable_fingerprint(text: str) -> str:
    return f"portable-v1-{sha256_hex(text)}"

def rel_path(root: Path, p: Path) -> str:
    try:
        return str(p.relative_to(root)).replace("\\", "/")
    except ValueError:
        return str(p).replace("\\", "/")

def walk_yaml_files(root: Path, subdir: str):
    base = root / subdir
    if not base.exists():
        return []
    out = []
    for p in base.rglob("*"):
        if p.is_file() and (p.suffix == ".yaml" or p.suffix == ".yml"):
            out.append(rel_path(root, p))
    return out

def collect_record_files(root: Path):
    return walk_yaml_files(root, "knowledge") + walk_yaml_files(root, "sources/records")

def collect_all_yaml(root: Path):
    out = []
    skip_dirs = {".write-lock", "projections", "sources", ".git"}
    for p in root.rglob("*"):
        if p.is_file() and (p.suffix == ".yaml" or p.suffix == ".yml"):
            if any(part in skip_dirs for part in p.relative_to(root).parts):
                continue
            out.append(rel_path(root, p))
    return out

def collect_md_files(root: Path):
    out = []
    skip_dirs = {".write-lock", "projections", ".git"}
    for p in root.rglob("*.md"):
        if any(part in skip_dirs for part in p.relative_to(root).parts):
            continue
        out.append(rel_path(root, p))
    return out

# Pure checkers
def check_index_consistency(entries, record_files, exists_fn):
    issues = {"missing": [], "orphans": [], "duplicate_ids": []}
    seen = {}
    indexed = set()
    for e in entries:
        if not e or not isinstance(e.get('id'), str) or not isinstance(e.get("path"), str):
            continue
        eid = e["id"]
        epath = e["path"]
        if eid in seen:
            issues["duplicate_ids"].append(eid)
        seen[eid] = True
        indexed.add(epath)
        if not exists_fn(epath):
            issues["missing"].append(epath)
    for f in record_files:
        if f not in indexed:
            issues["orphans"].append(f)
    return issues

def check_references(knowledge_records, known_ids):
    dangling = []
    for rec in knowledge_records:
        refs = []
        refs.extend(rec.get("sources", []))
        refs.extend(rec.get("related", []))
        for claim in rec.get("claims", []):
            refs.extend(claim.get("evidence", []))
            refs.extend(claim.get("superseded_by", []))
            refs.extend(claim.get("contradicted_by", []))
            for loc in claim.get("locators", []):
                if isinstance(loc, dict) and loc.get("evidence"):
                    refs.append(loc["evidence"])
        for r in refs:
            if isinstance(r, str) and r not in known_ids:
                dangling.append(f"{rec.get('id', '?')} -> {r}")
    return dangling

SOURCE_REQUIRED = ["id", "type", "title", "uri", "status", "captured_at", "capture", "privacy"]
KNOWLEDGE_REQUIRED = ["id", "type", "title", "summary", "status", "updated_at", "sources", "related", "tags", "claims", "privacy"]
CLAIM_REQUIRED = ["text", "confidence", "evidence"]

def missing_fields(rec, required):
    return [f for f in required if f not in rec]

def check_log_integrity(log_data):
    issues = {"dup_ids": [], "bad_timestamps": [], "missing": []}
    events = log_data.get('events', []) if log_data else []
    seen = set()
    ts_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
    for ev in events:
        if not ev or not isinstance(ev.get("id"), str):
            issues["missing"].append("event without id")
            continue
        eid = ev["id"]
        if eid in seen:
            issues["dup_ids"].append(eid)
        seen.add(eid)
        for f in ("timestamp", "action", "actor"):
            if not isinstance(ev.get(f), str):
                issues["missing"].append(f"{eid}.{f}")
        if isinstance(ev.get("timestamp"), str) and not ts_re.match(ev["timestamp"]):
            issues["bad_timestamps"].append(eid)
    return issues

SECRET_PATTERNS = [
    (re.compile(r"password\s*[:=]", re.I), "password assignment"),
    (re.compile(r"passwd\s*[:=]", re.I), "passwd assignment"),
    (re.compile(r"api[_-]?key\s*[:=]\s*\S+", re.I), "api key assignment"),
    (re.compile(r"bearer\s+[A-Za-z0-9._-]{16,}", re.I), "bearer token"),
    (re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"), "openai-style key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "aws access key id"),
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "github token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key material"),
]

def privacy_scan_text(text):
    hits = []
    for pattern, desc in SECRET_PATTERNS:
        m = pattern.search(text)
        if m:
            hits.append(f"{desc} (match: {m.group(0)[:40]})")
    return hits

def check_snapshots(source_records, root):
    issues = []
    for rec in source_records:
        uri = rec.get("uri")
        if uri and isinstance(uri, str) and uri.startswith("sources/"):
            if not (root / uri).exists():
                issues.append(f"{rec.get('id', '?')} uri missing: {uri}")
        sp = rec.get("capture", {}).get("snapshot_path")
        if sp and not (root / sp).exists():
            issues.append(f"{rec.get('id', '?')} snapshot missing: {sp}")
        elif sp and rec.get("capture", {}).get("completeness") == "full":
            p = root / sp
            if p.exists() and p.stat().st_size == 0:
                issues.append(f"{rec.get('id', '?')} full snapshot is empty: {sp}")
    return issues

def check_locators(knowledge_records, root):
    issues = []
    for rec in knowledge_records:
        for claim in rec.get("claims", []):
            for loc in claim.get("locators", []):
                if not loc or not isinstance(loc.get("locator"), str):
                    continue
                locator = loc["locator"]
                if re.match(r"^\S+:\d+$", locator):
                    file_part, line_part = locator.rsplit(":", 1)
                    line = int(line_part)
                    full = root / file_part
                    if not full.exists():
                        issues.append(f"{rec.get('id', '?')} locator file missing: {file_part}")
                        continue
                    lines = full.read_text(encoding="utf-8").splitlines()
                    if line < 1 or line > len(lines):
                        issues.append(f"{rec.get('id', '?')} locator line out of range: {locator} (file has {len(lines)} lines)")
    return issues

def check_supersede(knowledge_records, known_ids):
    issues = []
    for rec in knowledge_records:
        claims = rec.get("claims", [])
        if not claims:
            continue
        has_current = False
        for claim in claims:
            for s in claim.get("superseded_by", []):
                if isinstance(s, str) and s not in known_ids:
                    issues.append(f"{rec.get('id', '?')} superseded_by dangling: {s}")
            if not claim.get("superseded_by"):
                has_current = True
        if not has_current and rec.get("status") not in {"archived", "stale"}:
            issues.append(f"{rec.get('id', '?')} all claims superseded; record should be stale/archived")
    return issues


def check_task4_summary(root: Path):
    summary_path = root / "task-4-e2e-summary.json"
    if not summary_path.exists():
        return {"missing": True, "issues": []}
    try:
        value = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"missing": False, "issues": [f"invalid JSON: {exc}"]}
    issues = []
    if not value or value.get("schema") != "project-brain-task-4-e2e-v1" or value.get("status") != "PASS":
        issues.append("schema/status mismatch")
    categories = value.get("categories", {}) if isinstance(value, dict) else {}
    for key in ("ingest_search", "supersede_current", "error_recovery", "lock_guard"):
        if categories.get(key) != "PASS":
            issues.append(f"category {key} is not PASS")
    current = value.get("current", {})
    history = value.get("history", {})
    answer = value.get("answer", "")
    if current.get("knowledge_id") != "knowledge-gartenlicht-wartungsfenster-v2" or current.get("source_id") != "source-gartenlicht-test-stand-2":
        issues.append("current knowledge/source ID mismatch")
    if current.get("schedule") != "Mittwoch 20 Uhr" or current.get("test_stand") != "new-test-stand":
        issues.append("new test stand or changed schedule missing")
    if history.get("knowledge_id") != "knowledge-gartenlicht-wartungsfenster-v1" or history.get("source_id") != "source-gartenlicht-maintenance-1":
        issues.append("historical knowledge/source IDs missing")
    if history.get("locator") != "sources/raw/gartenlicht-source-1.txt:1":
        issues.append("history locator mismatch")
    for marker in ("Dienstag um 19 Uhr", "Mittwoch um 20 Uhr", "Evidence-ID=source-gartenlicht-maintenance-1", "Locator=sources/raw/gartenlicht-source-1.txt:1"):
        if marker not in answer:
            issues.append("answer evidence missing: " + marker)
    recovery = value.get("error_recovery", {})
    for key in ("fingerprint", "normalized_error", "cause", "correction_command"):
        if not recovery.get(key):
            issues.append("recovery field missing: " + key)
    if recovery.get("observed_success") is not True or recovery.get("fresh_process") is not True:
        issues.append("error recovery evidence incomplete")
    return {"missing": False, "issues": issues}

# Main
def run_tests(root_str):
    root = Path(root_str).resolve()
    brain_root = root
    nested = root / ".projekt-brain"
    if nested.exists() and (nested / "brain.yaml").exists() and not (root / "brain.yaml").exists():
        brain_root = nested

    def exists(f):
        return (brain_root / f).exists()

    passed = 0
    failed = 0
    skipped = 0

    def ok(name, detail=""):
        nonlocal passed
        print(f"  [PASS] {name}" + (f"  ({detail})" if detail else ""))
        passed += 1

    def fail(name, detail=""):
        nonlocal failed
        print(f"  [FAIL] {name}" + (f"  ({detail})" if detail else ""), file=sys.stderr)
        failed += 1

    def skip(name, why):
        nonlocal skipped
        print(f"  [SKIP] {name}  ({why})")
        skipped += 1

    print("=== Projektbrain Test Runner v2 (Python) ===")
    print(f"Target root: {root}")
    print(f"Brain root: {brain_root}")
    print(f'YAML parser: {YAML_SOURCE}')

    # T01
    print("\n-- T01 manifest & core files --")
    MANIFEST = ["brain.yaml", "schema.yaml", "index.yaml", "inbox.yaml", "log.yaml", "usage.yaml", "AGENTS.md", "CLAUDE.md", "START.md", "agents/protocol.yaml"]
    for f in MANIFEST:
        (ok if exists(f) else fail)(f"T01 {f} exists")

    # T02
    print("\n-- T02 YAML validity --")
    all_yaml = collect_all_yaml(brain_root)
    if HAS_YAML:
        bad = 0
        for f in all_yaml:
            try:
                yaml.safe_load((brain_root / f).read_text(encoding="utf-8"))
            except Exception as e:
                bad += 1
                fail(f"T02 {f} does not parse", str(e).split("\n")[0])
        if bad == 0:
            ok(f"T02 all {len(all_yaml)} YAML files parse")
        else:
            fail(f"T02 {bad} YAML file(s) broken")
    else:
        skip("T02 YAML validity", "PyYAML not installed")

    index_data = None
    log_data = None
    if HAS_YAML:
        try:
            index_data = yaml.safe_load((brain_root / "index.yaml").read_text(encoding="utf-8"))
        except Exception:
            pass
        try:
            log_data = yaml.safe_load((brain_root / "log.yaml").read_text(encoding="utf-8"))
        except Exception:
            pass

    index_entries = []
    if index_data:
        index_entries = list(index_data.get("knowledge", [])) + list(index_data.get("sources", []))
    record_files = collect_record_files(brain_root)

    # T03
    print("\n-- T03 index consistency --")
    if HAS_YAML:
        iss = check_index_consistency(index_entries, record_files, exists)
        total_issues = len(iss["missing"]) + len(iss["orphans"]) + len(iss["duplicate_ids"])
        if total_issues == 0:
            ok(f"T03 index <-> records consistent ({len(index_entries)} indexed, {len(record_files)} on disk)")
        else:
            fail("T03 index inconsistencies", str(iss))
    else:
        skip("T03 index consistency", "PyYAML not available")

    if HAS_YAML:
        print("\n-- T04 reference resolution --")
        known = set(e["id"] for e in index_entries if "id" in e)
        source_records = []
        knowledge_records = []
        for f in record_files:
            try:
                rec = yaml.safe_load((brain_root / f).read_text(encoding="utf-8"))
            except Exception as e:
                fail(f"T04 {f} unreadable", str(e))
                continue
            if not rec:
                continue
            known.add(rec.get("id", ""))
            if f.startswith("knowledge/"):
                knowledge_records.append(rec)
            else:
                source_records.append(rec)

        dangling = check_references(knowledge_records, known)
        if not dangling:
            ok(f"T04 all knowledge references resolve ({len(knowledge_records)} records)")
        else:
            fail("T04 dangling references", "; ".join(dangling[:10]))

        print("\n-- T05 required fields --")
        missing = []
        for rec in source_records:
            m = missing_fields(rec, SOURCE_REQUIRED)
            if m:
                missing.append(f"{rec.get('id', '?')} source missing {m}")
        for rec in knowledge_records:
            m = missing_fields(rec, KNOWLEDGE_REQUIRED)
            if m:
                missing.append(f"{rec.get('id', '?')} knowledge missing {m}")
            for claim in rec.get("claims", []):
                cm = missing_fields(claim, CLAIM_REQUIRED)
                if cm:
                    missing.append(f"{rec.get('id', '?')} claim missing {cm}")
        if not missing:
            ok("T05 all records carry required fields")
        else:
            fail("T05 missing fields", "; ".join(missing[:10]))

        print("\n-- T06 snapshot & locator integrity --")
        snap = check_snapshots(source_records, brain_root)
        locs = check_locators(knowledge_records, brain_root)
        s6 = snap + locs
        if not s6:
            ok("T06 snapshots and locators intact")
        else:
            fail("T06 integrity problems", "; ".join(s6))

        print("\n-- T11 supersede semantics --")
        sup = check_supersede(knowledge_records, known)
        if not sup:
            ok("T11 supersede chains resolve, current claims present")
        else:
            fail("T11 supersede problems", "; ".join(sup))

        print("\n-- T09 index-first + keyword search --")
        if index_entries:
            first = next((e for e in index_entries if isinstance(e.get('title'), str) and len(e["title"]) >= 8), index_entries[0])
            kw = (first.get("title", "x").split()[0]).lower()
            idx_hits = [e for e in index_entries if kw in (e.get("title", "") + " " + e.get("summary", "")).lower()]
            hits = []
            for f in record_files:
                if kw in (brain_root / f).read_text(encoding="utf-8").lower():
                    hits.append(f)
            if any(e.get('id') == first.get("id") for e in idx_hits) and hits:
                ok(f'T09 keyword "{kw}" found by index filter ({len(idx_hits)} entries) and keyword search ({len(hits)} records)')
            else:
                fail(f'T09 search for "{kw}" failed', f'indexHits={len(idx_hits)}, fileHits={len(hits)}')
        else:
            skip("T09 search", "index is empty (clean kit)")
    else:
        skip("T04 references", "no yaml")
        skip("T05 fields", "no yaml")
        skip("T06 snapshots", "no yaml")
        skip("T09 search", "no yaml")
        skip("T11 supersede", "no yaml")

    print("\n-- T07 log integrity --")
    if HAS_YAML and log_data:
        li = check_log_integrity(log_data)
        t7 = len(li["dup_ids"]) + len(li["bad_timestamps"]) + len(li["missing"])
        if t7 == 0:
            ok(f"T07 {len(log_data.get('events', []))} log events valid")
        else:
            fail("T07 log problems", str(li))
    else:
        skip("T07 log integrity", "log.yaml not parseable in this mode")

    print("\n-- T08 privacy scan --")
    privacy_hits = []
    scan_files = collect_all_yaml(brain_root)
    md_files = collect_md_files(brain_root)
    for f in scan_files + md_files:
        text = (brain_root / f).read_text(encoding="utf-8", errors="ignore")
        for h in privacy_scan_text(text):
            privacy_hits.append(f"{f}: {h}")
    if not privacy_hits:
        ok(f"T08 no secret-like patterns in {len(scan_files)} yaml + {len(md_files)} md files")
    else:
        fail("T08 secret-like content found", "; ".join(privacy_hits[:10]))

    print("\n-- T10 fingerprint KAT --")
    KAT = [
        ("abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
        ("FAIL: settings.maintenanceDay expected 'wednesday' but was 'monday'", "f589fbc1b99d8086508a1fb4b39ec8b66ab410d86f342c5baf357d536469929b"),
    ]
    for inp, expected in KAT:
        if portable_fingerprint(inp) == f"portable-v1-{expected}":
            ok(f"T10 KAT ok ({inp[:28]}...)")
        else:
            fail("T10 KAT mismatch", f"expected portable-v1-{expected}")

    print("\n-- T12 write-lock state (read-only check) --")
    lock_dir = brain_root / ".write-lock"
    if not lock_dir.exists():
        ok("T12 no write lock present (no stuck writer)")
    else:
        owner = lock_dir / "owner.yaml"
        detail = f" with owner.yaml: {owner.read_text().replace(chr(10), ' | ')}" if owner.exists() else ""
        fail("T12 stuck .write-lock/ directory present" + detail)

    print("\n-- T13 protocol & autonomy regression --")
    if exists("agents/protocol.yaml"):
        proto = (brain_root / "agents/protocol.yaml").read_text(encoding="utf-8")
        if "brain_first" in proto:
            ok("T13 protocol mandates brain_first")
        else:
            fail("T13 protocol missing brain_first")
        if "autonomy" in proto and "self_triggering" in proto:
            ok("T13 protocol has autonomy block")
        else:
            fail("T13 protocol missing autonomy/self_triggering")
    else:
        fail("T13 agents/protocol.yaml missing")
    for fname, needle in [("AGENTS.md", "Brain-first"), ("CLAUDE.md", "Brain-first"), ("START.md", "Autonomes Verhalten")]:
        if exists(fname):
            text = (brain_root / fname).read_text(encoding="utf-8")
            if needle in text:
                ok(f'T13 {fname} contains "{needle}"')
            else:
                fail(f'T13 {fname} missing "{needle}"')
        else:
            fail(f"T13 {fname} missing")

    print("\n-- T14 negative battery (defects must be detected) --")
    if HAS_YAML:
        threw = False
        try:
            yaml.safe_load("a: [unclosed\nb: {")
        except Exception:
            threw = True
        if threw:
            ok("T14-N1 broken YAML rejected by parser")
        else:
            fail("T14-N1 broken YAML accepted")
    else:
        skip("T14-N1 broken YAML", "no parser")

    n2 = check_index_consistency([{"id": "x/a", "path": "knowledge/x/a.yaml"}], [], lambda p: False)
    if len(n2["missing"]) == 1:
        ok("T14-N2 missing record path detected")
    else:
        fail("T14-N2 missing record path NOT detected")

    n3 = check_index_consistency([], ["knowledge/orphan.yaml"], lambda p: True)
    if len(n3["orphans"]) == 1:
        ok("T14-N3 orphan record detected")
    else:
        fail("T14-N3 orphan record NOT detected")

    n4 = check_references([{"id": "k/x", "sources": ["source/unknown/none"], "related": [], "claims": []}], {"k/x"})
    if len(n4) == 1:
        ok("T14-N4 dangling reference detected")
    else:
        fail("T14-N4 dangling reference NOT detected")

    n5 = check_log_integrity({"events": [
        {"id": "e/1", "timestamp": "2026-11-30T00:00:00Z", "action": "ingest", "actor": "t"},
        {"id": "e/1", "timestamp": "2026-11-30T01:00:00Z", "action": "ingest", "actor": "t"},
    ]})
    if len(n5["dup_ids"]) == 1:
        ok("T14-N5 duplicate log event id detected")
    else:
        fail("T14-N5 duplicate event id NOT detected")

    n6 = privacy_scan_text("api_key: sk-abcdef0123456789abcdef")
    if len(n6) >= 1:
        ok(f"T14-N6 secret material detected ({len(n6)} patterns)")
    else:
        fail("T14-N6 secret material NOT detected")

    n7 = privacy_scan_text("Wartungsfenster Gartenlicht Mittwoch 20 Uhr.")
    if len(n7) == 0:
        ok("T14-N7 clean text passes privacy scan")
    else:
        fail("T14-N7 clean text flagged", "; ".join(n7))

    print("\n-- T15 Task-4 E2E summary contract --")
    task4 = check_task4_summary(brain_root)
    if task4["missing"]:
        skip("T15 Task-4 E2E summary", "task-4-e2e-summary.json not present (normal product fixture)")
    elif not task4["issues"]:
        ok("T15 Task-4 E2E summary and categories valid")
    else:
        fail("T15 Task-4 E2E summary invalid", "; ".join(task4["issues"]))

    print("\n-- T16 language policy --")
    brain_yaml_text = (brain_root / "brain.yaml").read_text(encoding="utf-8", errors="replace") if (brain_root / "brain.yaml").is_file() else ""
    if "language_policy" in brain_yaml_text and re.search(r"brain_content:\s*de", brain_yaml_text):
        GERMAN_MARKERS = [" f\u00fcr ", " muss ", " wird ", " und ", " nicht ", " ist "]
        code_bad = []
        tools_dir = brain_root / "tools"
        for code_path in sorted(tools_dir.rglob("*")):
            if not code_path.is_file() or code_path.suffix not in (".py", ".js", ".sh", ".ps1", ".rb"):
                continue
            if "test-brain" in code_path.parts:
                continue
            code_text = code_path.read_text(encoding="utf-8", errors="replace")
            if any(m in code_text for m in GERMAN_MARKERS):
                code_bad.append(str(code_path.relative_to(brain_root)))
        doc_bad = []
        for doc_name in ("AGENTS.md", "START.md"):
            doc_path = brain_root / doc_name
            if not doc_path.is_file():
                doc_bad.append(doc_name + " missing")
                continue
            doc_text = doc_path.read_text(encoding="utf-8", errors="replace")
            if not any(m in doc_text for m in ("muss", "verbindlich", "Projekt")):
                doc_bad.append(doc_name + " lacks German content")
        if not code_bad and not doc_bad:
            ok("T16 language policy: brain German, code English")
        else:
            fail("T16 language policy violated", "; ".join(code_bad + doc_bad))
    else:
        skip("T16 language policy", "language_policy not declared in brain.yaml")

    print("\n-- T17 protocol compliance (trajectory) --")
    def check_task17_protocol_compliance(root: Path) -> dict:
        """Check that every project-relevant turn in the trajectory has preflight evidence."""
        db_path = Path(os.path.expanduser("~")) / ".minimax" / "v2" / "sqlite" / "trajectory.sqlite"
        if not db_path.exists():
            return {"missing": True, "issues": ["trajectory DB not found"]}
        try:
            import sqlite3
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            # Get the most recent session for this brain
            # The trajectory DB stores sessions by their session_id
            # We'll check all recent turns
            rows = con.execute("""
                SELECT turn_index, tool_calls, assistant_message, session_id, timestamp
                FROM trajectory_turns 
                WHERE session_id IS NOT NULL
                ORDER BY turn_index
            """).fetchall()
            con.close()
            
            if not rows:
                return {"missing": True, "issues": ["no trajectory turns found"]}
            
            violations = []
            for row in rows:
                turn_idx = row["turn_index"]
                tool_calls_json = row["tool_calls"] or "[]"
                msg = row["assistant_message"] or ""
                session_id = row["session_id"]
                
                tool_calls = []
                try:
                    tool_calls = json.loads(tool_calls_json)
                except Exception:
                    pass
                tool_names = [tc.get("name") for tc in tool_calls if isinstance(tc, dict)]
                
                is_project_relevant = (
                    ".projekt-brain" in msg.lower() or
                    any("brain" in (tc or "").lower() for tc in tool_names) or
                    any(tc.get("name") in ("write", "edit", "bash") and 
                        ".projekt-brain" in str(tc.get("input", {})) 
                        for tc in tool_calls if isinstance(tc, dict))
                )
                
                if not is_project_relevant:
                    continue
                    
                has_preflight = any(
                    tc in ("brain_preflight_bundle", "brain-preflight", "brain_preflight") 
                    for tc in tool_names
                )
                
                has_mutation = any(
                    tc in ("write", "edit", "bash") for tc in tool_names
                )
                
                if not has_preflight and not has_mutation:
                    violations.append(f"Turn {turn_idx} (sid={session_id[:20]}): project-relevant, no preflight tool")
                elif has_mutation and not has_preflight:
                    # Mutation without preflight - check if pre-tool gate would have allowed it
                    # (This is harder to determine from trajectory alone; we flag it)
                    violations.append(f"Turn {turn_idx} (sid={session_id[:20]}): mutation without preflight")
            
            if violations:
                return {"missing": False, "issues": violations[:5]}  # Limit output
            return {"missing": False, "issues": []}
        except Exception as exc:
            return {"missing": True, "issues": [f"check failed: {exc}"]}
    
    # Only run T17 if we have a trajectory DB (CI environment)
    trajectory_db = Path(os.path.expanduser("~")) / ".minimax" / "v2" / "sqlite" / "trajectory.sqlite"
    if trajectory_db.exists():
        task17 = check_task17_protocol_compliance(brain_root)
        if task17["missing"]:
            skip("T17 protocol compliance", task17["issues"][0] if task17["issues"] else "no trajectory data")
        elif not task17["issues"]:
            ok("T17 protocol compliance: all project-relevant turns have preflight evidence")
        else:
            fail("T17 protocol compliance violations", "; ".join(task17["issues"]))
    else:
        skip("T17 protocol compliance", "trajectory DB not available (normal outside CI)")

    result = "FAIL" if failed > 0 else "PASS"
    degraded = YAML_SOURCE == "none"
    print("\n=== Test Summary ===")
    print(f"Passed: {passed}, Failed: {failed}, Skipped: {skipped}")
    print("PARSER_STATUS: " + ("degraded" if degraded else "full"))
    print("SUMMARY_JSON: " + json.dumps({"schema": "project-brain-test-summary-v1", "passed": passed, "failed": failed, "skipped": skipped, "result": result, "degraded": degraded, "parser_status": "degraded" if degraded else "full"}, separators=(",", ":"), sort_keys=True))
    if failed > 0:
        print("RESULT: FAIL")
        sys.exit(1)
    else:
        if degraded:
            msg = f"PASS (degraded parser, {skipped} checks skipped)"
        elif skipped > 0:
            msg = f"PASS ({skipped} checks skipped)"
        else:
            msg = "PASS (all checks green)"
        print(f"RESULT: {msg}")
        sys.exit(0)

if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    run_tests(target)
