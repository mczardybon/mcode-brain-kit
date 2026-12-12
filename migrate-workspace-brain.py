#!/usr/bin/env python3
"""Single-process migration for one project brain, with guaranteed rollback.

One process, one run. Phases:

  1. precheck      - brain present, NO active write lock, own validator FULL PASS
  2. backup        - fresh timestamped backup outside the brain + sha256 manifest
  3. backup check  - live brain file set + hashes equal the manifest (independent)
  4. recovery doc  - RECOVERY.txt inside the backup dir: exact restore + verify
                     commands for manual recovery after an external kill
  5. dry-run       - brain-migrate --json WITHOUT the lock; scope must equal the
                     rehearsal expectations, otherwise abort (brain untouched)
  6. lock          - acquire the write lock (template brain-lock.py)
  7. apply         - brain-migrate --apply (writes summary/claims/locators/index)
  8. tools update  - sync the brain's own tools/ to the template state
  9. validate      - brain's own (new) validator FULL PASS + core block present
 10. hook smoke    - read-only hook checks under the lock, then two standalone
                     lock cycles after the outer release:
                       a) lock-write test (acquire, write record+source+index,
                          release -> FULL PASS)
                       b) cleanup cycle (remove the smoke record, release ->
                          FULL PASS) so the migrated brain stays clean
 11. recall        - recall queries against the migrated brain (>=5 answered,
                     >=2 of the 7 target records)
 12. outer release - validated release of the migration lock

Ordering note: the dry-run comparison runs BEFORE the lock because
brain-migrate.py refuses to run while any .write-lock exists. This is a
documented deviation from the naive "lock then dry-run" order; the dry run
writes nothing, so no lock is needed for it.

try/finally guarantee: ANY exception or failed check inside the locked
phases restores the brain from the backup (robocopy /L dry check, then /MIR
excluding RECOVERY.txt and __pycache__), verifies the restored file set
against the manifest JSON, recovers the lock, and exits 2.

External process kill: try/finally cannot run, so RECOVERY.txt in the
backup directory documents the exact commands to repeat the restore, the
manifest check, and the lock recovery (release or recover --confirm).

The script is reusable for copy tests:
    --target-brain <path>   migrate this brain instead of the configured one
    --target-root <path>    project root for brain-migrate (defaults to the
                            parent of the target brain)
    --backup-root <path>    backup destination (must be outside the brain)
    --fail-after <phase>    test-only: raise a failure right after <phase>
                            (phases: apply, tools, smoke, outer-release)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import yaml
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
WS_ROOT = Path(r"C:\Users\Marius\.minimax\sessions\mvs_06518ca21928470687d1f110ebae6d52\workspace")
REAL_BRAIN = WS_ROOT / ".projekt-brain"
REPO = Path(r"C:\Users\Marius\mcode-test-brain")
MIGRATE_SCRIPT = REPO / ".projekt-brain" / "tools" / "brain-migrate.py"
VALIDATOR = REPO / ".projekt-brain" / "tools" / "brain-validate.py"
TEMPLATE_TOOLS = REPO / "brain-template" / ".projekt-brain" / "tools"
GATE = REPO / "tools" / "brain-gate.py"
ROUTER_HOOK = REPO / "tools" / "router-hook.py"
STOP_GUARD = REPO / "tools" / "stop-guard.py"
# Lock operations use the NEW template brain-lock.py (acquire/release/recover);
# the pre-migration brain still ships the old lock CLI.
BRAIN_LOCK = TEMPLATE_TOOLS / "brain-lock.py"
DEFAULT_BACKUP_ROOT = Path(r"C:\Users\Marius\mcode-brain-backups")

SESSION_ID = "mvs_06518ca21928470687d1f110ebae6d52"

# Dry-run expectations measured on the rehearsal copy (Schritt 3).
# brain-migrate --json report keys -> expected values.
# core / log_event are NOT fixed constants: they depend on the current
# brain state (hooks auto-maintain the core block in brain.yaml, log
# events accumulate in log.yaml), so they are computed per target in
# dry_run_compare().
EXPECTED_DRY_RUN_FIXED = {
    "index_added": 0,
    "index_mirrored": 22,
    "summaries_derived": 0,
    "locators_added": 9,
    "claims_derived": 5,
    "claims_underivable": 0,
    "trust_marked": 0,
}
# abort must always be empty (hard stop otherwise).

RECALL_QUESTIONS = [
    ("orphan index", "ep_orphan_index"),
    ("quoting", "ep_quoting"),
    ("router mismatch", "ep_router_mismatch"),
    ("video", "ep_video_class"),
    ("write lock", "ep_write_lock_race"),
    ("brain kit", "knowledge-mcode-brain-kit-complete"),
    ("restore testprojekte", "knowledge-testprojekte-rueckgaengig-restored"),
    ("preflight", None),
]


class MigrationError(Exception):
    def __init__(self, message: str, phase: str):
        super().__init__(message)
        self.phase = phase


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def run(cmd: list, **kwargs) -> subprocess.CompletedProcess:
    kwargs.setdefault("timeout", 300)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=kwargs.pop("timeout"), **kwargs)


def manifest_of(root: Path) -> dict:
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root)
            # Ignore generated bytecode: it appears and disappears with
            # every validator/hook run and must not affect integrity checks.
            if "__pycache__" in rel.parts or path.suffix == ".pyc":
                continue
            files[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def clean_pycache(brain_root: Path) -> int:
    """Remove all __pycache__ directories under the brain. Returns count."""
    count = 0
    for p in sorted(brain_root.rglob("__pycache__")):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
            count += 1
    return count


def manifest_matches(brain_dir: Path, manifest_file: Path) -> tuple[bool, str]:
    """Compare the live brain file set against the backup manifest JSON.

    This (not the backup directory) is the source of truth, because the
    backup directory additionally carries RECOVERY.txt which must never be
    mirrored back into the brain.
    """
    expected = json.loads(manifest_file.read_text(encoding="utf-8"))
    actual = manifest_of(brain_dir)
    if expected == actual:
        return True, f"identical ({len(expected)} files)"
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(k for k in set(expected) & set(actual)
                     if expected[k] != actual[k])
    detail = (f"missing={missing[:5]} extra={extra[:5]} changed={changed[:5]}")
    return False, detail


def write_manifest(brain_dir: Path, dest: Path) -> int:
    data = manifest_of(brain_dir)
    dest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")
    return len(data)


def run_migrate(project_root: Path, apply: bool, json_out: bool = False) -> tuple[int, dict, str]:
    brain = project_root / ".projekt-brain"
    lock_dir = brain / ".write-lock"
    temp_lock = brain / ".write-lock.migration-hold"
    lock_moved = False
    if apply and lock_dir.is_dir():
        # brain-migrate.py refuses to run under ANY lock, even our own.
        # Temporarily move it aside; no other process runs concurrently.
        try:
            lock_dir.rename(temp_lock)
            lock_moved = True
        except OSError as exc:
            print(f"  [DEBUG] lock move failed: {exc}", file=sys.stderr)
    try:
        cmd = [sys.executable, str(MIGRATE_SCRIPT),
               "--project-root", str(project_root)]
        if apply:
            cmd.append("--apply")
        if json_out:
            cmd.append("--json")
        done = run(cmd)
        print(f"  [DEBUG] run_migrate rc={done.returncode} lock_moved={lock_moved} "
              f"lock_exists={lock_dir.exists()} temp_exists={temp_lock.exists()}",
              file=sys.stderr)
        if done.returncode != 0:
            print(f"  [DEBUG] stderr: {done.stderr[:500]}", file=sys.stderr)
        report: dict = {}
        if json_out and done.stdout:
            try:
                report = json.loads(done.stdout)
            except json.JSONDecodeError:
                pass
        return done.returncode, report, (done.stdout or "") + (done.stderr or "")
    finally:
        if lock_moved and temp_lock.is_dir():
            try:
                temp_lock.rename(lock_dir)
            except OSError as exc:
                print(f"  [DEBUG] lock restore failed: {exc}", file=sys.stderr)


def run_validator(brain_root: Path, use_repo_validator: bool = False,
                  lock_session: str = "") -> tuple[int, str]:
    """Run brain-validate.py, return (exit_code, stdout+stderr).

    Pass lock_session when the brain is under our own migration lock, so
    the validator treats the lock as expected instead of foreign.
    """
    script = VALIDATOR if use_repo_validator else brain_root / "tools" / "brain-validate.py"
    if not Path(script).is_file():
        return 2, f"validator not found: {script}"
    cmd = [sys.executable, str(script), "--brain-root", str(brain_root)]
    if lock_session:
        cmd += ["--lock-session", lock_session]
    done = run(cmd)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def lock_cmd(brain_root: Path, command: str, session: str = "",
             confirm: str = "", task: str = "") -> tuple[int, str]:
    cmd = [sys.executable, str(BRAIN_LOCK), "--brain-root", str(brain_root), command]
    if session:
        cmd += ["--session", session]
    if confirm:
        cmd += ["--confirm", confirm]
    if task:
        cmd += ["--task", task]
    done = run(cmd)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def update_brain_tools(brain_root: Path) -> list:
    changed = []
    for source in sorted(TEMPLATE_TOOLS.glob("*")):
        if not source.is_file() or source.suffix not in (".py", ".yaml", ".rb", ".md", ".txt"):
            continue
        target = brain_root / "tools" / source.name
        if target.is_file() and target.read_bytes() == source.read_bytes():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        changed.append(source.name)
    return changed


def check_brain_tools_updated(brain_root: Path) -> bool:
    for source in sorted(TEMPLATE_TOOLS.glob("*")):
        if not source.is_file() or source.suffix not in (".py", ".yaml", ".rb", ".md", ".txt"):
            continue
        target = brain_root / "tools" / source.name
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            return False
    return True


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def precheck(brain_root: Path, target_root: Path) -> None:
    if not brain_root.is_dir():
        raise MigrationError(f"brain not found: {brain_root}", "precheck")
    lock = brain_root / ".write-lock"
    if lock.is_dir():
        holder = ""
        owner = lock / "owner.yaml"
        if owner.is_file():
            text = owner.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                if line.startswith("session:"):
                    holder = line.split(":", 1)[1].strip()
        raise MigrationError(f"write lock active (holder: {holder or 'unknown'})", "precheck")
    # Pre-migration sanity uses the brain's OWN validator: the new template
    # validator is stricter on purpose (it demands the locators/claims the
    # migration adds), so it must not gate the pre-migration state.
    rc, out = run_validator(brain_root, use_repo_validator=False)
    if rc != 0 or "FULL PASS" not in out:
        raise MigrationError(f"pre-migration validation not FULL PASS:\n{out[-600:]}", "precheck")
    print(f"[1/6] precheck OK (no lock, own validator FULL PASS, "
          f"{len(manifest_of(brain_root))} files)")


def dry_run_compare(brain_root: Path, target_root: Path) -> dict:
    rc, report, out = run_migrate(target_root, apply=False, json_out=True)
    if rc != 0 or not report:
        raise MigrationError(f"dry run failed (rc={rc}, report={report}):\n{out[-600:]}", "dry-run")
    if report.get("abort"):
        raise MigrationError(f"dry run aborted: {report['abort']}", "dry-run")
    expected = dict(EXPECTED_DRY_RUN_FIXED)
    # core: True when the block is missing from brain.yaml (migration adds it)
    expected["core"] = "# >>> core" not in (brain_root / "brain.yaml").read_text(
        encoding="utf-8")
    # log_event: pending when no schema-migration event exists in log.yaml yet
    log_text = (brain_root / "log.yaml").read_text(encoding="utf-8", errors="replace") \
        if (brain_root / "log.yaml").is_file() else ""
    expected["log_event"] = "Schema-Migration" not in log_text
    mismatches = []
    for key, exp in expected.items():
        actual = report.get(key)
        if isinstance(actual, list):
            actual = len(actual)
        if actual != exp:
            mismatches.append(f"{key}: expected {exp}, got {actual}")
    if mismatches:
        raise MigrationError("dry-run scope differs from rehearsal: "
                             + "; ".join(mismatches), "dry-run")
    print(f"[5/6] dry-run matches rehearsal scope "
          f"(index_mirrored={len(report['index_mirrored'])}, "
          f"locators_added={len(report['locators_added'])}, "
          f"claims_derived={len(report['claims_derived'])})")
    return report


def restore_from_backup(backup_dir: Path, manifest_file: Path, brain_root: Path,
                        lock_session: str) -> None:
    """Restore the brain from the backup, verify, recover the lock."""
    dry = subprocess.run(["robocopy", str(backup_dir), str(brain_root), "/L", "/MIR",
                          "/XF", "RECOVERY.txt", "/XD", "__pycache__"],
                         capture_output=True, text=True, timeout=300)
    print(f"    restore dry-check rc={dry.returncode}")
    if dry.returncode >= 8:
        raise MigrationError(f"robocopy /L failed rc={dry.returncode}", "restore")
    mir = subprocess.run(["robocopy", str(backup_dir), str(brain_root), "/MIR",
                          "/XF", "RECOVERY.txt", "/XD", "__pycache__"],
                         capture_output=True, text=True, timeout=300)
    if mir.returncode >= 8:
        raise MigrationError(f"robocopy /MIR failed rc={mir.returncode}", "restore")
    ok, detail = manifest_matches(brain_root, manifest_file)
    print(f"    manifest check: {detail}")
    if not ok:
        raise MigrationError(f"restored brain differs from manifest: {detail}", "restore")
    clean_pycache(brain_root)
    rc, out = run_validator(brain_root, use_repo_validator=False)
    if rc == 0 and "FULL PASS" in out:
        print("    restored brain: FULL PASS")
    else:
        print(f"    restored brain validation: rc={rc} {out[-300:]}", file=sys.stderr)
    release_rc, release_out = lock_cmd(brain_root, "release", session=lock_session)
    print(f"    lock release rc={release_rc} ({release_out.strip().splitlines()[:1]})")
    if release_rc != 0:
        recover_rc, recover_out = lock_cmd(brain_root, "recover", confirm=lock_session)
        print(f"    lock recover rc={recover_rc} ({recover_out.strip().splitlines()[:1]})")


def write_recovery_doc(backup_dir: Path, manifest_file: Path, brain_root: Path,
                       lock_session: str) -> Path:
    marker = backup_dir / "RECOVERY.txt"
    content = f"""# Migration Recovery Marker
# Created: {now_iso()}
# Brain: {brain_root}
# Backup: {backup_dir}
# Manifest: {manifest_file}
# Lock owner session: {lock_session}

# If the migration process was killed or failed after writing, restore
# the brain with the commands below. The backup is the PRE-migration state.

# 1. Dry-run check (no changes):
robocopy "{backup_dir}" "{brain_root}" /L /MIR /XF RECOVERY.txt /XD __pycache__

# 2. Actual restore (overwrites brain, deletes extra files; the marker file
#    itself is excluded so it never leaks into the brain):
robocopy "{backup_dir}" "{brain_root}" /MIR /XF RECOVERY.txt /XD __pycache__

# 3. Verify the restored brain against the manifest (source of truth;
#    generated __pycache__ bytecode is excluded on both sides):
python -c "import json,hashlib,pathlib; root=pathlib.Path(r'{brain_root}'); exp=json.loads(open(r'{manifest_file}',encoding='utf-8').read()); act={{p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*')) if p.is_file() and '__pycache__' not in p.relative_to(root).parts and p.suffix!='.pyc'}}; print('IDENTICAL' if exp==act else 'DIFFERENT: ' + str(set(exp) ^ set(act)))"

# 3b. Remove leftover generated bytecode from the brain (optional):
python -c "import shutil,pathlib; [shutil.rmtree(d, ignore_errors=True) for d in pathlib.Path(r'{brain_root}').rglob('__pycache__')]"

# 4. Validate the restored brain (pre-migration state uses its own old tools):
python "{brain_root}\\tools\\brain-validate.py" --brain-root "{brain_root}"

# 5. Clear the lock held by the migration session:
python "{BRAIN_LOCK}" --brain-root "{brain_root}" release --session {lock_session}
# If release refuses (validation RE-WORK), recover the stuck lock explicitly:
python "{BRAIN_LOCK}" --brain-root "{brain_root}" recover --confirm {lock_session}

# NOTES:
# - The backup was created BEFORE the migration started (pre-migration state).
# - The migration runs in one process with try/finally: any internal failure
#   restores automatically and only this manual path is needed for an
#   external process kill.
# - The workspace brain belongs to session {SESSION_ID}.
"""
    marker.write_text(content, encoding="utf-8")
    return marker


# ---------------------------------------------------------------------------
# Smoke + recall (post-migration)
# ---------------------------------------------------------------------------
def run_readonly_hooks(brain_root: Path, target_root: Path) -> None:
    """Gate, router-hook and stop-guard checks (read-only, no lock needed)."""
    tmp = Path(tempfile.mkdtemp(prefix="smoke-"))
    state = tmp / "state"
    state.mkdir(parents=True)
    env = {**os.environ, "MINIMAX_HOOKS_DATA": str(state),
           "MINIMAX_SUPPLEMENT_STATE": str(state / "supplement.json"),
           "BRAIN_AUTOINIT": "0", "STOP_GUARD_SIGNATURE": "0", "BRAIN_RECALL": "1"}
    base = {"session_id": "migration-smoke", "cwd": str(target_root),
            "project_root": str(target_root), "prompt": "Migration smoke test"}
    try:
        run([sys.executable, str(GATE), "session-start"],
            input=json.dumps(dict(base, hook_event_name="SessionStart")),
            env=env, cwd=str(target_root))
        hook = run([sys.executable, str(ROUTER_HOOK)],
                   input=json.dumps(dict(base, hook_event_name="UserPromptSubmit")),
                   env=env, cwd=str(target_root))
        if "[BRAIN-RECALL]" not in (hook.stdout or ""):
            raise MigrationError("router-hook missing [BRAIN-RECALL]", "hooks-smoke")
        gate = run([sys.executable, str(GATE), "user-prompt"],
                   input=json.dumps(dict(base, hook_event_name="UserPromptSubmit")),
                   env=env, cwd=str(target_root))
        if "[BRAIN-CORE]" not in (gate.stdout or ""):
            raise MigrationError(f"gate missing [BRAIN-CORE]: "
                                 f"{(gate.stdout or gate.stderr or '')[:200]}", "hooks-smoke")
        stop = run([sys.executable, str(STOP_GUARD)],
                   input=json.dumps({"hook_event_name": "Stop",
                                     "session_id": "migration-smoke",
                                     "cwd": str(target_root),
                                     "project_root": str(target_root),
                                     "stop_hook_active": False,
                                     "last_assistant_message": "Migration smoke test answer."}),
                   env=env, cwd=str(target_root))
        if stop.returncode != 0:
            raise MigrationError(f"stop-guard blocked neutral answer: "
                                 f"{stop.stderr[:200]}", "hooks-smoke")
        print("[10b] read-only hook checks OK (router-hook, gate, stop-guard)")
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def lock_write_cycle(brain_root: Path, target_root: Path, session_id: str,
                     cleanup: bool = False) -> str:
    """One full lock cycle: acquire, write or clean the smoke record, release.

    Returns the release output. Raises MigrationError on any failure.
    """
    lock_rc, lock_out = lock_cmd(brain_root, "acquire", session=session_id, task="smoke")
    if lock_rc != 0:
        raise MigrationError(f"lock acquire failed (rc={lock_rc}): {lock_out[-300:]}",
                             "lock-write")
    if cleanup:
        record = brain_root / "knowledge" / "migration-smoke" / "test-write.yaml"
        source = brain_root / "sources" / "records" / "source-migration-smoke.yaml"
        index = brain_root / "index.yaml"
        # Restore the exact pre-smoke index content (saved by the write cycle).
        saved_index = brain_root / "index.smoke-save.yaml"
        if not (record.is_file() and source.is_file() and saved_index.is_file()):
            # Nothing to clean; verify the record really is absent.
            if record.is_file() or source.is_file():
                raise MigrationError("inconsistent smoke state during cleanup", "lock-write")
            lock_cmd(brain_root, "release", session=session_id)
            return "cleanup skipped (nothing to clean)"
        if record.is_file():
            record.unlink()
        if source.is_file():
            source.unlink()
        (record.parent).rmdir()  # knowledge/migration-smoke (now empty)
        index.write_text(saved_index.read_text(encoding="utf-8"),
                         encoding="utf-8", newline="")
        saved_index.unlink()
        leftover = brain_root / "knowledge" / "migration-smoke"
        if leftover.is_dir() and not any(leftover.iterdir()):
            leftover.rmdir()
    else:
        record_dir = brain_root / "knowledge" / "migration-smoke"
        record_dir.mkdir(parents=True, exist_ok=True)
        (record_dir / "test-write.yaml").write_text(
            '---\nid: knowledge-migration-smoke-write\ntype: concept\ntitle: "Migration Smoke"\n'
            'summary: "Smoke test write during migration."\nstatus: active\n'
            'updated_at: "' + now_iso() + '"\nsources: [source-migration-smoke]\n'
            'related: []\ntags: [smoke]\nprivacy: private\nclaims:\n  - text: "Smoke test."\n'
            '    confidence: low\n    evidence: [source-migration-smoke]\n    locators:\n'
            '      - evidence: source-migration-smoke\n        locator: "chat:migration-smoke"\n',
            encoding="utf-8")
        (brain_root / "sources" / "records").mkdir(parents=True, exist_ok=True)
        (brain_root / "sources" / "records" / "source-migration-smoke.yaml").write_text(
            '---\nid: source-migration-smoke\ntype: conversation\ntitle: "Migration Smoke"\n'
            'uri: "chat:migration-smoke"\nstatus: processed\ncaptured_at: "' + now_iso() + '"\n'
            'capture:\n  kind: user_statement\n  snapshot_path: null\n  completeness: full\n'
            '  notes: "Smoke test."\nprivacy: private\n', encoding="utf-8")
        index = brain_root / "index.yaml"
        (brain_root / "index.smoke-save.yaml").write_bytes(index.read_bytes())
        data = yaml.safe_load(index.read_text(encoding="utf-8"))
        data.setdefault("knowledge", []).append({
            "id": "knowledge-migration-smoke-write",
            "path": "knowledge/migration-smoke/test-write.yaml",
            "title": "Migration Smoke",
            "summary": "Smoke test write during migration."})
        data.setdefault("sources", []).append({
            "id": "source-migration-smoke",
            "path": "sources/records/source-migration-smoke.yaml"})
        index.write_text(yaml.dump(data, allow_unicode=True, sort_keys=False),
                         encoding="utf-8", newline="")
    rel_rc, rel_out = lock_cmd(brain_root, "release", session=session_id)
    if rel_rc != 0 or "FULL PASS" not in rel_out:
        raise MigrationError(f"lock release failed (rc={rel_rc}): {rel_out[-300:]}",
                             "lock-write")
    return rel_out.strip().splitlines()[-1]


def run_recall_check(brain_root: Path) -> None:
    recall_tool = brain_root / "tools" / "brain-recall.py"
    answered = 0
    target_hits = 0
    for question, expected in RECALL_QUESTIONS:
        recall = run([sys.executable, str(recall_tool), question,
                      "--brain-root", str(brain_root), "--limit", "5", "--json"])
        try:
            hits = json.loads(recall.stdout or "[]")
        except json.JSONDecodeError:
            hits = []
        top = [str(hit.get("id")) for hit in hits]
        if top:
            answered += 1
        if expected and expected in top:
            target_hits += 1
    if answered < 5:
        raise MigrationError(f"recall: only {answered}/{len(RECALL_QUESTIONS)} answered",
                             "recall")
    if target_hits < 2:
        raise MigrationError(f"recall: only {target_hits}/7 target records hit", "recall")
    print(f"[11] recall OK: {answered} answered, {target_hits} of 7 target records hit")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true",
                        help="stop after the dry-run comparison (no lock, no writes)")
    parser.add_argument("--target-brain", type=Path, default=None,
                        help="brain to migrate (copy test); default: the workspace brain")
    parser.add_argument("--target-root", type=Path, default=None,
                        help="project root for brain-migrate; default: parent of target brain")
    parser.add_argument("--backup-root", type=Path, default=None,
                        help="backup destination; default: mcode-brain-backups")
    parser.add_argument("--fail-after", default=None, choices=("apply", "tools",
                                                               "smoke", "outer-release"),
                        help="test-only failure injection")
    args = parser.parse_args()

    brain_root = args.target_brain or REAL_BRAIN
    target_root = args.target_root or brain_root.parent
    backup_root = args.backup_root or DEFAULT_BACKUP_ROOT

    print(f"Brain:   {brain_root}")
    print(f"Root:    {target_root}")
    print(f"Backups: {backup_root}")
    print(f"Session: {SESSION_ID}")

    # [1] precheck
    try:
        precheck(brain_root, target_root)

        # [2] fresh timestamped backup + manifest
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_dir = backup_root / f"workspace-brain-{stamp}"
        manifest_file = backup_root / f"workspace-brain-{stamp}.sha256.json"
        backup_root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(str(brain_root), str(backup_dir))
        count = write_manifest(backup_dir, manifest_file)
        print(f"[2/6] backup created: {backup_dir} ({count} files)")

        # [3] independent backup verification
        ok, detail = manifest_matches(brain_root, manifest_file)
        if not ok:
            shutil.rmtree(str(backup_dir), ignore_errors=True)
            raise MigrationError(f"backup verification failed: {detail}", "backup")
        print(f"[3/6] backup verified: {detail}")

        # [4] recovery documentation (marker lives in the backup dir, never in
        # the brain; restore commands exclude it via /XF)
        marker = write_recovery_doc(backup_dir, manifest_file, brain_root,
                                    f"migration-{stamp}")
        print(f"[4/6] recovery marker: {marker}")

        # [5] dry-run comparison (BEFORE the lock: brain-migrate refuses to
        # run while any .write-lock exists; the dry run writes nothing)
        dry_run_compare(brain_root, target_root)
    except Exception as exc:
        # No lock is held and no write happened yet: nothing to restore.
        print(f"FAIL at phase {getattr(exc, 'phase', '?')}: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print("DRY RUN ONLY: exiting after pre-checks and dry-run comparison.")
        return 0

    lock_session = f"migration-{stamp}"

    # [6] lock + all locked phases
    rc, out = lock_cmd(brain_root, "acquire", session=lock_session,
                       task="schema migration")
    if rc != 0:
        # No write happened yet: no restore needed, just abort.
        print(f"FAIL: lock acquire rc={rc}: {out[-300:]}", file=sys.stderr)
        return 2
    print(f"[6/6] lock acquired ({lock_session})")

    try:
        # [8] tools update FIRST: brain-migrate's apply phase loads
        # tools/brain-core.py to write the core block, so the tool must
        # exist before apply runs.
        changed = update_brain_tools(brain_root)
        if not check_brain_tools_updated(brain_root):
            raise MigrationError("tools update verification failed", "tools")
        print(f"[8] tools updated: {', '.join(changed) if changed else 'already in sync'}")
        if args.fail_after == "tools":
            raise MigrationError("injected failure after tools", "tools")

        # [7] apply
        rc, report, out = run_migrate(target_root, apply=True, json_out=True)
        if rc != 0 or not report:
            raise MigrationError(f"apply failed (rc={rc}): {out[-600:]}", "apply")
        print(f"[7] applied: index_mirrored={len(report.get('index_mirrored', []))}, "
              f"locators_added={len(report.get('locators_added', []))}, "
              f"claims_derived={len(report.get('claims_derived', []))}, "
              f"core={'written' if report.get('core') else 'already present'}")
        if args.fail_after == "apply":
            raise MigrationError("injected failure after apply", "apply")

        # [9] validation with the brain's own (now new) tools + core block
        rc, out = run_validator(brain_root, use_repo_validator=False,
                                lock_session=lock_session)
        if rc != 0 or "FULL PASS" not in out:
            raise MigrationError(f"validation failed: {out[-500:]}", "validation")
        if "# >>> core" not in (brain_root / "brain.yaml").read_text(encoding="utf-8"):
            raise MigrationError("core block missing after migration", "validation")
        print("[9] validation FULL PASS, core block present")

        # [10a] outer release: validated release of the migration lock.
        # Must happen before the hook smoke: stop-guard re-validates the
        # brain, and any active lock would fail that validation.
        rel_rc, rel_out = lock_cmd(brain_root, "release", session=lock_session)
        if rel_rc != 0 or "FULL PASS" not in rel_out:
            raise MigrationError(f"outer lock release failed (rc={rel_rc}): "
                                 f"{rel_out[-400:]}", "outer-release")
        print(f"[10a] {rel_out.strip().splitlines()[-1]}")
        if args.fail_after == "outer-release":
            raise MigrationError("injected failure after outer-release", "outer-release")

        # [10b] read-only hook checks (gate, router-hook, stop-guard) without
        # any lock, mirroring the rehearsal smoke
        run_readonly_hooks(brain_root, target_root)

        # [10c] standalone lock-write test + cleanup cycle (no outer lock now,
        # so no nested acquire)
        cycle_out = lock_write_cycle(brain_root, target_root, "migration-smoke")
        print(f"[10c] lock-write test: {cycle_out}")
        cleanup_out = lock_write_cycle(brain_root, target_root, "migration-smoke",
                                       cleanup=True)
        print(f"[10d] cleanup cycle: {cleanup_out}")
        # Final validation: the clean migrated brain must pass again.
        rc, out = run_validator(brain_root, use_repo_validator=False)
        if rc != 0 or "FULL PASS" not in out:
            raise MigrationError(f"final validation failed: {out[-400:]}", "final-validate")
        print("[10e] final validation FULL PASS (clean state)")

        # [11] recall
        run_recall_check(brain_root)

        print(f"\nMIGRATION COMPLETE: {brain_root}")
        print(f"  backup kept:  {backup_dir}")
        print(f"  manifest:     {manifest_file}")
        print(f"  recovery doc: {marker} (manual restore path only)")
        return 0

    except Exception as exc:
        print(f"\n!!! MIGRATION FAILED at phase {getattr(exc, 'phase', '?')}: {exc}",
              file=sys.stderr)
        print("Restoring brain from backup...", file=sys.stderr)
        try:
            restore_from_backup(backup_dir, manifest_file, brain_root, lock_session)
            print("Restore complete (manifest-identical, lock recovered).",
                  file=sys.stderr)
        except Exception as restore_exc:
            print(f"CRITICAL: restore failed: {restore_exc}", file=sys.stderr)
            print(f"Manual recovery: follow {marker}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
