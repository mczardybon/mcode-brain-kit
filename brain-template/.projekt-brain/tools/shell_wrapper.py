#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shell_wrapper.py - Safe shell command execution for WP15 projects.

This wrapper eliminates PowerShell quoting issues by using Python's subprocess
with explicit argument lists instead of inline shell strings. It provides a
single entry point for all shell operations in project-brain contexts.

Usage:
    from shell_wrapper import run_cmd, run_pwsh_file, run_bash
    run_cmd(["git", "status"])
    run_pwsh_file("script.ps1")
    run_bash(["python", "tests/router-verify.py"])
"""

import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Union


class ShellError(Exception):
    """Raised when a shell command fails."""
    def __init__(self, cmd: List[str], returncode: int, stdout: str, stderr: str):
        self.cmd = cmd
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(f"Command failed: {' '.join(cmd)} (exit {returncode})")


def run_cmd(
    cmd: List[Union[str, Path]],
    cwd: Optional[Union[str, Path]] = None,
    timeout: int = 30,
    check: bool = True,
    capture: bool = True,
    env: Optional[dict] = None,
) -> subprocess.CompletedProcess:
    """Run a command with explicit argument list (no shell parsing).

    Args:
        cmd: Command as list of arguments (e.g., ["git", "add", "."]).
        cwd: Working directory.
        timeout: Timeout in seconds.
        check: If True, raise ShellError on non-zero exit.
        capture: If True, capture stdout/stderr.
        env: Environment variables (merged with current env).

    Returns:
        CompletedProcess with stdout, stderr, returncode.
    """
    cmd_str = [str(c) for c in cmd]
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    try:
        result = subprocess.run(
            cmd_str,
            cwd=str(cwd) if cwd else None,
            timeout=timeout,
            capture_output=capture,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=merged_env,
        )
    except subprocess.TimeoutExpired as e:
        raise ShellError(cmd_str, -1, e.stdout or "", e.stderr or "") from e
    except Exception as e:
        raise ShellError(cmd_str, -1, "", str(e)) from e

    if check and result.returncode != 0:
        raise ShellError(cmd_str, result.returncode, result.stdout or "", result.stderr or "")

    return result


def run_pwsh_file(
    script_path: Union[str, Path],
    cwd: Optional[Union[str, Path]] = None,
    timeout: int = 60,
    args: Optional[List[str]] = None,
) -> subprocess.CompletedProcess:
    """Run a PowerShell script file (avoids inline quoting issues).

    Args:
        script_path: Path to .ps1 file.
        cwd: Working directory.
        timeout: Timeout in seconds.
        args: Additional arguments to pass to the script.

    Returns:
        CompletedProcess with stdout, stderr, returncode.
    """
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        raise ShellError(["pwsh"], -1, "", "PowerShell not found in PATH")

    cmd = [pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script_path)]
    if args:
        cmd.extend(args)

    return run_cmd(cmd, cwd=cwd, timeout=timeout)


def run_bash(
    cmd: List[Union[str, Path]],
    cwd: Optional[Union[str, Path]] = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess:
    """Run a command via bash (for Unix-style commands on Windows with Git Bash/WSL).

    Args:
        cmd: Command as list (e.g., ["python", "script.py"]).
        cwd: Working directory.
        timeout: Timeout in seconds.

    Returns:
        CompletedProcess with stdout, stderr, returncode.
    """
    bash = shutil.which("bash")
    if not bash:
        # Fallback: run directly without bash
        return run_cmd(cmd, cwd=cwd, timeout=timeout)

    # Convert to string for bash -c
    cmd_str = " ".join(shlex.quote(str(c)) for c in cmd)
    return run_cmd([bash, "-c", cmd_str], cwd=cwd, timeout=timeout)


def git_commit_and_push(
    paths: List[Union[str, Path]],
    message: str,
    cwd: Optional[Union[str, Path]] = None,
    remote: str = "origin",
    branch: str = "master",
) -> subprocess.CompletedProcess:
    """Commit specific paths and push to remote.

    Args:
        paths: List of paths to add and commit.
        message: Commit message.
        cwd: Repository root.
        remote: Git remote name.
        branch: Branch name.

    Returns:
        CompletedProcess from push command.
    """
    # Add paths
    run_cmd(["git", "add", "--"] + [str(p) for p in paths], cwd=cwd)
    # Commit
    run_cmd(["git", "-c", "user.name=MiniMax Code", "-c", "user.email=agent@localhost",
             "commit", "-m", message, "--"] + [str(p) for p in paths], cwd=cwd)
    # Push
    return run_cmd(["git", "push", remote, branch], cwd=cwd, timeout=60)


# Import shlex and shutil at module level for run_bash/run_pwsh_file
import shlex
import shutil
import os


if __name__ == "__main__":
    # Simple CLI for testing
    import argparse
    parser = argparse.ArgumentParser(description="Shell wrapper CLI")
    parser.add_argument("command", nargs="+", help="Command to run")
    parser.add_argument("--cwd", help="Working directory")
    parser.add_argument("--timeout", type=int, default=30, help="Timeout in seconds")
    args = parser.parse_args()

    try:
        result = run_cmd(args.command, cwd=args.cwd, timeout=args.timeout)
        if result.stdout:
            print(result.stdout)
        if result.stderr:
            print(result.stderr, file=sys.stderr)
        sys.exit(result.returncode)
    except ShellError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        if e.stdout:
            print(e.stdout, file=sys.stdout)
        if e.stderr:
            print(e.stderr, file=sys.stderr)
        sys.exit(e.returncode)