"""T-git-status-clean: git status must be clean after the suite runs.

Regression: a lock created outside a temp dir (e.g. a smoke test running
brain-lock.py with CWD = repo root) left .write-lock/ untracked in the repo.
Runtime artifacts (.write-lock/, test_results.json, __pycache__) are gitignored,
so a clean working tree must hold after every suite run.
"""
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def run(ctx: dict):
    passed = 0
    failed = 0
    skipped = 0
    errors = []

    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    if result.returncode != 0:
        errors.append("git status failed: " + result.stderr)
        failed = 1
    else:
        dirty = [line for line in result.stdout.splitlines() if line.strip()]
        if dirty:
            errors.append("git status not clean after suite run: " + "; ".join(dirty))
            failed = 1
        else:
            passed = 1
            print("  [PASS] git-status-clean: working tree clean")

    return passed, failed, skipped, errors


if __name__ == "__main__":
    import sys
    ctx = {}
    p, f, s, e = run(ctx)
    if f:
        sys.exit(1)
    sys.exit(0)
