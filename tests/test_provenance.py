#!/usr/bin/env python3
"""T13: provenance and web trust.

Verifies that every knowledge record needs a source with a finding place, that
web sources carry a trust level, and that high confidence cannot rest on
unverified web sources alone.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
VALIDATOR = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-validate.py"

LOCATOR = ('    locators:\n      - evidence: {ev}\n        locator: "chat:wp15-systemfix"\n')


def knowledge(ident, sources="[source-wp15-systemfix]", with_locator=True, evidence=None):
    evidence = evidence or ["source-wp15-systemfix"]
    claim = ('  - text: "Aussage."\n    confidence: high\n'
             '    evidence: [' + ", ".join(evidence) + "]\n")
    if with_locator:
        claim += LOCATOR.format(ev=evidence[0])
    return (f'---\nid: {ident}\ntype: concept\ntitle: "Thema {ident}"\n'
            f'summary: "Sachverhalt."\nstatus: active\nupdated_at: "2026-12-12T10:00:00+01:00"\n'
            f'sources: {sources}\nrelated: []\ntags: [thema]\nprivacy: private\n'
            f'claims:\n{claim}')


def source(ident, uri, trust=None, verified_at=None):
    text = (f'---\nid: {ident}\ntype: article\ntitle: "Quelle {ident}"\nuri: "{uri}"\n'
            'status: processed\ncaptured_at: "2026-12-12T10:00:00+01:00"\n'
            'capture:\n  kind: reference\n  snapshot_path: null\n  completeness: partial\n'
            '  notes: "Testquelle."\nprivacy: private\n')
    if trust:
        text += "trust_level: " + trust + "\n"
    if verified_at:
        text += 'verified_at: "' + verified_at + '"\n'
    return text


def add_source(brain: Path, ident: str, text: str) -> str:
    import yaml

    rel = "sources/records/" + ident + ".yaml"
    (brain / rel).write_text(text, encoding="utf-8")
    index = brain / "index.yaml"
    data = yaml.safe_load(index.read_text(encoding="utf-8")) or {}
    data.setdefault("sources", []).append({"id": ident, "path": rel})
    index.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return rel


def add_knowledge(brain: Path, ident: str, text: str) -> None:
    import yaml

    rel = "knowledge/patterns/" + ident + ".yaml"
    (brain / rel).write_text(text, encoding="utf-8")
    index = brain / "index.yaml"
    data = yaml.safe_load(index.read_text(encoding="utf-8")) or {}
    entries = [entry for entry in data.get("knowledge", []) if entry.get("id") != ident]
    entries.append({"id": ident, "path": rel})
    data["knowledge"] = entries
    index.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def remove(brain: Path, section: str, ident: str) -> None:
    """Drop a record and its index entry together."""
    import yaml

    index = brain / "index.yaml"
    data = yaml.safe_load(index.read_text(encoding="utf-8")) or {}
    kept = []
    for entry in data.get(section, []):
        if entry.get("id") == ident:
            target = brain / str(entry.get("path"))
            if target.is_file():
                target.unlink()
            continue
        kept.append(entry)
    data[section] = kept
    index.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def validate(brain: Path) -> tuple:
    try:
        done = subprocess.run([sys.executable, str(VALIDATOR), "--brain-root", str(brain)],
                              capture_output=True, text=True, timeout=60)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except Exception as exc:
        return 1, str(exc)


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    if not VALIDATOR.is_file():
        errors.append("brain-validate.py not found")
        skipped = 6
        print("  [SKIP] " + errors[0])
        return passed, failed, skipped, errors

    tmpdir = Path(tempfile.mkdtemp(prefix="t13-prov-"))
    try:
        brain = tmpdir / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))

        # --- 1: knowledge record without a source is rejected ---
        add_knowledge(brain, "knowledge-prov-nosrc",
                      knowledge("knowledge-prov-nosrc", sources="[]"))
        rc, out = validate(brain)
        if rc == 1 and "no source" in out:
            passed += 1
            print("  [PASS] record without source rejected")
        else:
            failed += 1
            errors.append("missing source not rejected")
            print("  [FAIL] " + errors[-1])
        remove(brain, "knowledge", "knowledge-prov-nosrc")

        # --- 2: knowledge record without a locator is rejected ---
        add_knowledge(brain, "knowledge-prov-noloc",
                      knowledge("knowledge-prov-noloc", with_locator=False))
        rc, out = validate(brain)
        if rc == 1 and "no claim carries a locator" in out:
            passed += 1
            print("  [PASS] record without locator rejected")
        else:
            failed += 1
            errors.append("missing locator not rejected")
            print("  [FAIL] " + errors[-1])
        remove(brain, "knowledge", "knowledge-prov-noloc")

        # --- 3: web source without trust_level is rejected ---
        add_source(brain, "source-web-plain", source("source-web-plain", "https://example.org/a"))
        rc, out = validate(brain)
        if rc == 1 and "needs trust_level" in out:
            passed += 1
            print("  [PASS] web source without trust_level rejected")
        else:
            failed += 1
            errors.append("web trust level not enforced")
            print("  [FAIL] " + errors[-1])

        # --- 4: verified without verified_at is rejected ---
        add_source(brain, "source-web-verified",
                   source("source-web-verified", "https://example.org/b", trust="verified"))
        rc, out = validate(brain)
        if rc == 1 and "needs verified_at" in out:
            passed += 1
            print("  [PASS] verified web source without verified_at rejected")
        else:
            failed += 1
            errors.append("verified_at not enforced")
            print("  [FAIL] " + errors[-1])

        # --- 5: high confidence on unverified web evidence is rejected ---
        add_source(brain, "source-web-unverified",
                   source("source-web-unverified", "https://example.org/c", trust="unverified"))
        add_knowledge(brain, "knowledge-prov-high",
                      knowledge("knowledge-prov-high", sources="[source-web-unverified]",
                                evidence=["source-web-unverified"]))
        rc, out = validate(brain)
        if rc == 1 and "unverified web sources" in out:
            passed += 1
            print("  [PASS] high confidence on unverified web rejected")
        else:
            failed += 1
            errors.append("unverified high confidence not rejected")
            print("  [FAIL] " + errors[-1])

        # --- 6: a verified second source lifts the block ---
        add_source(brain, "source-web-good",
                   source("source-web-good", "https://example.org/d", trust="verified",
                          verified_at="2026-12-12T10:00:00+01:00"))
        add_knowledge(brain, "knowledge-prov-high",
                      knowledge("knowledge-prov-high",
                                sources="[source-web-unverified, source-web-good]",
                                evidence=["source-web-unverified", "source-web-good"]))
        remove(brain, "sources", "source-web-plain")
        remove(brain, "sources", "source-web-verified")
        rc, out = validate(brain)
        if rc == 0 and "FULL PASS" in out:
            passed += 1
            print("  [PASS] verified second source lifts the block")
        else:
            failed += 1
            errors.append("verified second source did not lift the block: " + out[-200:])
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
