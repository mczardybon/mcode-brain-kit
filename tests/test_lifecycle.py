#!/usr/bin/env python3
"""T12: knowledge lifecycle fields and the contradiction report.

Verifies superseded_by/supersedes references, the confidence enum, review_after
(overdue = error), that absent optional fields stay valid, and that the
contradiction report finds opposite-polarity records with the same subject.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
VALIDATOR = TEMPLATE_DIR / ".projekt-brain" / "tools" / "brain-validate.py"


def knowledge(ident, extra="", summary="Sachverhalt.", claims=None):
    claims = claims or ['  - text: "Aussage."\n    confidence: low\n    evidence: [source-wp15-systemfix]\n'
                        '    locators:\n      - evidence: source-wp15-systemfix\n'
                        '        locator: "chat:wp15-systemfix"']
    return (f'---\nid: {ident}\ntype: concept\ntitle: "Thema {ident}"\n'
            f'summary: "{summary}"\nstatus: active\nupdated_at: "2026-12-12T10:00:00+01:00"\n'
            f'sources: [source-wp15-systemfix]\nrelated: []\ntags: [thema]\nprivacy: private\n'
            + extra
            + "claims:\n" + "\n".join(claims) + "\n")


def add(brain: Path, ident: str, text: str, rel: str) -> None:
    import yaml

    target = brain / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    index = brain / "index.yaml"
    data = yaml.safe_load(index.read_text(encoding="utf-8")) or {}
    data.setdefault("knowledge", []).append({"id": ident, "path": rel})
    index.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def validate(brain: Path, *args) -> tuple:
    try:
        done = subprocess.run([sys.executable, str(VALIDATOR), "--brain-root", str(brain), *args],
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

    tmpdir = Path(tempfile.mkdtemp(prefix="t12-life-"))
    try:
        brain = tmpdir / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain))

        # --- 1: baseline still passes without any optional field ---
        rc, out = validate(brain)
        if rc == 0 and "FULL PASS" in out:
            passed += 1
            print("  [PASS] optional fields absent -> FULL PASS")
        else:
            failed += 1
            errors.append("baseline failed: " + out[-200:])
            print("  [FAIL] " + errors[-1])

        # --- 2: superseded_by pointing nowhere is an error ---
        add(brain, "knowledge-life-a", knowledge("knowledge-life-a", "superseded_by: knowledge-ghost\n"),
            "knowledge/patterns/life-a.yaml")
        rc, out = validate(brain)
        if rc == 1 and "superseded_by references unknown record" in out:
            passed += 1
            print("  [PASS] dangling superseded_by rejected")
        else:
            failed += 1
            errors.append("dangling superseded_by not rejected")
            print("  [FAIL] " + errors[-1])

        # --- 3: a valid supersede pair passes ---
        add(brain, "knowledge-life-b", knowledge("knowledge-life-b"), "knowledge/patterns/life-b.yaml")
        (brain / "knowledge/patterns/life-a.yaml").write_text(
            knowledge("knowledge-life-a", "superseded_by: knowledge-life-b\n"),
            encoding="utf-8")
        rc, out = validate(brain)
        if rc == 0 and "FULL PASS" in out:
            passed += 1
            print("  [PASS] valid superseded_by accepted")
        else:
            failed += 1
            errors.append("valid supersede pair rejected: " + out[-160:])
            print("  [FAIL] " + errors[-1])

        # --- 4: overdue review_after on an active record is an error ---
        add(brain, "knowledge-life-due",
            knowledge("knowledge-life-due", "review_after: \"2020-01-01\"\n"),
            "knowledge/patterns/life-due.yaml")
        rc, out = validate(brain)
        if rc == 1 and "review overdue" in out:
            passed += 1
            print("  [PASS] overdue review_after rejected")
        else:
            failed += 1
            errors.append("overdue review not rejected")
            print("  [FAIL] " + errors[-1])

        # --- 5: invalid confidence value is an error ---
        add(brain, "knowledge-life-conf",
            knowledge("knowledge-life-conf", "confidence: vielleicht\n"),
            "knowledge/patterns/life-conf.yaml")
        rc, out = validate(brain)
        if rc == 1 and "confidence not in" in out:
            passed += 1
            print("  [PASS] invalid confidence rejected")
        else:
            failed += 1
            errors.append("invalid confidence not rejected")
            print("  [FAIL] " + errors[-1])

        # --- 6: contradiction report finds opposite polarity, same subject ---
        brain2 = tmpdir / "brain2" / ".projekt-brain"
        shutil.copytree(str(TEMPLATE_DIR / ".projekt-brain"), str(brain2))
        positive = ['  - text: "Der Cache wird beim Start geleert und ist danach leer."\n'
                    '    confidence: low\n    evidence: [source-wp15-systemfix]\n'
                    '    locators:\n      - evidence: source-wp15-systemfix\n'
                    '        locator: "chat:wp15-systemfix"']
        negative = ['  - text: "Der Cache wird beim Start nicht geleert und ist danach gefuellt."\n'
                    '    confidence: low\n    evidence: [source-wp15-systemfix]\n'
                    '    locators:\n      - evidence: source-wp15-systemfix\n'
                    '        locator: "chat:wp15-systemfix"']
        add(brain2, "knowledge-cache-a",
            knowledge("knowledge-cache-a", summary="Cache beim Start geleert.",
                      claims=positive), "knowledge/patterns/cache-a.yaml")
        add(brain2, "knowledge-cache-b",
            knowledge("knowledge-cache-b", summary="Cache beim Start nicht geleert.",
                      claims=negative), "knowledge/patterns/cache-b.yaml")
        rc, out = validate(brain2, "--contradictions")
        if rc == 0 and "knowledge-cache-a" in out and "knowledge-cache-b" in out:
            passed += 1
            print("  [PASS] contradiction report finds the pair")
        else:
            failed += 1
            errors.append("contradiction not reported: " + out[-160:])
            print("  [FAIL] " + errors[-1])
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)

    return passed, failed, skipped, errors
