#!/usr/bin/env python3
"""Read-only project inventory for brain onboarding.

Scans the project (never writes into it) and prints a Markdown inventory:
languages, manifests, documentation, configuration, decision-like files and
recent git history. The agent uses it to compile architecture knowledge and
reconstruct decisions with evidence.

Usage:
    python .projekt-brain/tools/brain-scan.py --project-root .
    python .projekt-brain/tools/brain-scan.py --project-root . --json
    python .projekt-brain/tools/brain-scan.py --project-root . --out scan.md
"""
import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", ".venv", "venv",
    "__pycache__", ".next", ".nuxt", "target", "vendor", ".projekt-brain",
    ".write-lock", ".tools", ".cache", ".idea", ".vscode", "coverage",
    ".pytest_cache", ".mypy_cache", "oh-venv", "site-packages",
}
LANGUAGES = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript",
    ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".py": "Python", ".rs": "Rust", ".go": "Go", ".java": "Java",
    ".cs": "C#", ".php": "PHP", ".rb": "Ruby", ".vue": "Vue",
    ".kt": "Kotlin", ".swift": "Swift", ".c": "C", ".cpp": "C++",
    ".h": "C/C++ header", ".sh": "Shell", ".ps1": "PowerShell",
    ".sql": "SQL", ".proto": "Protobuf", ".tf": "Terraform",
}
MANIFEST_NAMES = {
    "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "pyproject.toml", "requirements.txt", "Pipfile", "poetry.lock",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "settings.gradle",
    "composer.json", "Gemfile", "Dockerfile", "docker-compose.yml",
    "docker-compose.yaml", "compose.yml", "compose.yaml", "Makefile",
    ".env.example", "tsconfig.json", "vite.config.ts", "next.config.js",
}
DOC_HINTS = ("readme", "architecture", "design", "contributing", "adr",
             "decision", "decisions", "roadmap", "changelog", "spec")


def walk(root):
    count = 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".git")]
        depth = len(Path(current).relative_to(root).parts)
        if depth >= 6:
            dirs[:] = []
        for name in files:
            count += 1
            if count > 40000:
                return
            yield Path(current) / name


def nested_repos(root, max_depth=3):
    """Git repositories inside the project (each is a separate sub-project)."""
    found = []
    for current, dirs, files in os.walk(root):
        rel_parts = Path(current).relative_to(root).parts
        if len(rel_parts) > max_depth:
            dirs[:] = []
            continue
        if ".git" in dirs and Path(current) != root:
            found.append(Path(current).relative_to(root).as_posix())
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
    return sorted(found)

def git_log(root, limit=60):
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "-n", str(limit),
             "--pretty=format:%h|%ad|%an|%s", "--date=short"],
            text=True, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    rows = []
    for line in out.stdout.splitlines():
        parts = line.split("|", 3)
        if len(parts) == 4:
            rows.append({"hash": parts[0], "date": parts[1], "author": parts[2], "subject": parts[3]})
    return rows


def scan(root):
    langs = Counter()
    manifests = []
    docs = []
    configs = []
    total = 0
    for path in walk(root):
        total += 1
        suffix = path.suffix.lower()
        if suffix in LANGUAGES:
            langs[LANGUAGES[suffix]] += 1
        rel = path.relative_to(root).as_posix()
        if path.name in MANIFEST_NAMES and len(manifests) < 25:
            manifests.append(rel)
        if suffix in (".yml", ".yaml") and len(configs) < 25:
            configs.append(rel)
        lowered = path.name.lower()
        if (suffix in (".md", ".rst", ".adoc") and
                (any(h in lowered for h in DOC_HINTS) or rel.startswith("docs/"))) and len(docs) < 40:
            docs.append(rel)
    return {
        "root": str(root),
        "file_count": total,
        "languages": dict(langs.most_common(10)),
        "manifests": sorted(manifests, key=lambda m: (m.count("/"), m))[:25],
        "configs": sorted(configs),
        "docs": sorted(docs),
        "repos": nested_repos(root),
        "git_log": git_log(root),
    }


def render(data):
    out = ["# Project scan (read-only)", "", "Project root: " + data["root"],
           "", "Files (excluding build/vendor/vcs): " + str(data["file_count"]), ""]
    out.append("## Languages")
    if data["languages"]:
        for name, count in data["languages"].items():
            out.append("- " + name + ": " + str(count) + " files")
    else:
        out.append("- none detected")
    out.append("")
    out.append("## Git sub-projects")
    out.append("\n".join(["- " + r for r in data["repos"]]) if data["repos"] else "- none (project root is the repository)")
    out.append("")
    for title, key in (("Manifests / build", "manifests"), ("Configuration", "configs"),
                       ("Documentation (source candidates)", "docs")):
        out.append("## " + title)
        if data[key]:
            for item in data[key]:
                out.append("- " + item)
        else:
            out.append("- none found")
        out.append("")
    out.append("## Git history (decision candidates)")
    if data["git_log"]:
        for row in data["git_log"]:
            out.append("- " + row["date"] + " " + row["hash"] + " " + row["author"] + ": " + row["subject"])
    else:
        out.append("- no git history available")
    out.extend([
        "",
        "## Next step",
        "",
        "1. Evidence every architecture statement from the files above (path:line).",
        "2. Snapshot documents into sources/raw/ (new files only) and create source records.",
        "3. Reconstruct decisions from git history and documents;",
        "   mark unknown rationale as confidence low; never invent anything.",
        "4. Fill knowledge/, update index and log, validate, commit.",
        "5. Only then start the actual task.",
    ])
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, default=Path("."))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    root = args.project_root.expanduser().resolve()
    if not root.is_dir():
        print("FAIL: project root not found: " + str(root), file=sys.stderr)
        return 2
    data = scan(root)
    text = json.dumps(data, indent=2, ensure_ascii=False) if args.json else render(data)
    if args.out:
        args.out.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        print("written: " + str(args.out))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
