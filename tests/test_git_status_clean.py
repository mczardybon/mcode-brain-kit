"""T-git-status-clean: git status must be clean after the suite runs.

Regression: a lock created outside a temp dir (e.g. a smoke test running
brain-lock.py with CWD = repo root) left .write-lock/ untracked in the repo.
Runtime artifacts (.write-lock/, test_results.json, __pycache__) are gitignored,
so a clean working tree must hold after every suite run.
"""
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_git_status_clean():
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, "git status failed: " + result.stderr
    dirty = [line for line in result.stdout.splitlines() if line.strip()]
    assert not dirty, "git status not clean after suite run: " + "; ".join(dirty)
    print("PASS git-status-clean: working tree clean")


if __name__ == "__main__":
    test_git_status_clean()
