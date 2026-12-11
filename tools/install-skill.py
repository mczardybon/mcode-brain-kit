#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""install-skill.py - install a skill at User level, reusable in every project.

This is the User-level installer that the agent-router / skill-router gap lines
point to: search the web (search_plugins / web_search), then install the found
skill so that every project can reuse it. It writes ONLY under
%USERPROFILE%\\.minimax\\skills\\<name>\\ and never touches the app's own
state (v2 / auth / sqlite / background-tasks).

The hook discipline is honored: the command ALWAYS exits 0, so it can never
block a chat. It reports its outcome on stdout with a single RESULT line.

CLI:
  python install-skill.py --copy <src_dir> [--force]
  python install-skill.py --from-url <skill_md_url> [--name <n>] [--yes]
  python install-skill.py --marketplace <plugin_name>

RESULT lines:
  RESULT: INSTALLED <name>
  RESULT: INSTALLED <name> (unchanged)     # idempotent copy, already present
  RESULT: DRYRUN <name> <dest> <sha1>       # from-url without --yes
  RESULT: MARKETPLACE <plugin> <found|not-found> <path>
  RESULT: FAILED <reason>
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.request

HOME = os.path.expanduser("~")
MINIMAX = os.path.join(HOME, ".minimax")
DEST_ROOT = os.path.join(MINIMAX, "skills")
PLUGIN_CACHE = os.path.join(MINIMAX, "v2", "plugin-cache")

# App-owned state that must NEVER be written to by this tool (mirrors the
# protected prefixes of project-purge.py).
PROTECTED_PREFIXES = [
    os.path.join(MINIMAX, "v2"),
    os.path.join(MINIMAX, "auth"),
    os.path.join(MINIMAX, "background-tasks"),
    os.path.join(MINIMAX, "sqlite"),
]

FETCH_TIMEOUT = 20


def _real(path):
    return os.path.realpath(os.path.abspath(path))


def is_protected(path):
    """True if path lies under any protected (app-owned) prefix."""
    real = _real(path)
    for pref in PROTECTED_PREFIXES:
        if real == _real(pref) or real.startswith(_real(pref) + os.sep):
            return True
    return False


def _safe_name(name):
    """Collapse to a single path-safe segment (no separators, no dot-segments)."""
    name = str(name or "").replace("\\", "/")
    name = os.path.basename(name).strip()
    name = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-.")
    return name or "skill"


def parse_frontmatter(text):
    """Flat key -> value from a YAML frontmatter block (no PyYAML)."""
    data = {}
    lines = str(text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return data
    key = None
    buf = []
    for line in lines[1:]:
        if line.strip() == "---":
            if key:
                data[key] = " ".join(buf).strip()
            return data
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")) and ":" in line:
            if key:
                data[key] = " ".join(buf).strip()
            key, _, val = line.partition(":")
            key = key.strip()
            buf = [val.strip().lstrip(">|").strip()]
        elif key:
            buf.append(line.strip())
    if key:
        data[key] = " ".join(buf).strip()
    return data


def _assert_dest_allowed(dest):
    """Refuse any destination outside the skills root or inside app state."""
    if is_protected(dest):
        raise PermissionError("destination is inside protected app state: %s" % dest)
    root = _real(DEST_ROOT)
    target = _real(dest)
    if not (target == root or target.startswith(root + os.sep)):
        raise PermissionError("destination outside skills root: %s" % dest)


def _insert_provenance(text, url, ts, sha1):
    """Add an x-provenance block (url + installed_at + content sha1)."""
    prov = [
        "x-provenance:",
        "  source_url: %s" % url,
        "  installed_at: %s" % ts,
        "  content_sha1: %s" % sha1,
    ]
    prov_block = "\n".join(prov)
    lines = str(text).splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                lines.insert(i, prov_block)
                return "\n".join(lines) + "\n"
        return "---\n" + prov_block + "\n---\n" + "\n".join(lines)
    return "---\n%s\n---\n%s" % (prov_block, text)


def cmd_copy(src_dir, force):
    src_dir = os.path.abspath(src_dir)
    skill_md = os.path.join(src_dir, "SKILL.md")
    if not os.path.isdir(src_dir):
        return "FAILED source-dir-not-found %s" % src_dir
    if not os.path.isfile(skill_md):
        return "FAILED no-SKILL.md-in %s" % src_dir
    with io.open(skill_md, "r", encoding="utf-8", errors="replace") as fh:
        head = fh.read(1600)
    name = _safe_name(parse_frontmatter(head).get("name") or os.path.basename(src_dir))
    dest = os.path.join(DEST_ROOT, name)
    _assert_dest_allowed(dest)
    dest_skill = os.path.join(dest, "SKILL.md")
    if os.path.isfile(dest_skill) and not force:
        return "INSTALLED %s (unchanged)" % name
    os.makedirs(dest, exist_ok=True)
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src_dir, dest)
    if not os.path.isfile(os.path.join(dest, "SKILL.md")):
        return "FAILED copy-incomplete %s" % name
    return "INSTALLED %s" % name


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "mcode-install-skill"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        raw = resp.read()
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def cmd_from_url(url, name, yes):
    name = _safe_name(name) if name else None
    dest_name = name or _safe_name(os.path.basename(url).split("?")[0].rsplit(".", 1)[0])
    dest = os.path.join(DEST_ROOT, dest_name)
    _assert_dest_allowed(dest)
    dest_skill = os.path.join(dest, "SKILL.md")
    text = _fetch(url)
    sha1 = hashlib.sha1(text.encode("utf-8")).hexdigest()
    content = _insert_provenance(text, url, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), sha1)
    if not yes:
        return "DRYRUN %s %s %s" % (dest_name, dest_skill, sha1[:12])
    os.makedirs(dest, exist_ok=True)
    if os.path.isfile(dest_skill):
        return "INSTALLED %s (unchanged)" % dest_name
    with io.open(dest_skill, "w", encoding="utf-8") as fh:
        fh.write(content)
    return "INSTALLED %s" % dest_name


def cmd_marketplace(plugin_name):
    """Read-only: does the official plugin cache already hold this plugin?"""
    found = []
    base = os.path.join(PLUGIN_CACHE, "official")
    if os.path.isdir(base):
        for pkg in sorted(os.listdir(base)):
            if pkg.lower() == str(plugin_name).lower():
                found.append(os.path.join(base, pkg))
    if found:
        return "MARKETPLACE %s found %s" % (plugin_name, found[0])
    return "MARKETPLACE %s not-found (install via request_plugin card, then skills land here)" % plugin_name


def main(argv):
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Install a skill at User level (Exit-0 discipline).")
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--copy", metavar="SRC_DIR", help="copy a skill folder containing SKILL.md")
    g.add_argument("--from-url", metavar="URL", help="fetch a SKILL.md from a URL")
    g.add_argument("--marketplace", metavar="PLUGIN", help="read-only: is the plugin in the cache?")
    parser.add_argument("--force", action="store_true", help="overwrite an existing copy")
    parser.add_argument("--name", help="destination skill name (for --from-url)")
    parser.add_argument("--yes", action="store_true", help="actually write (from-url), else dry-run")
    args = parser.parse_args(argv)

    try:
        if args.copy:
            result = cmd_copy(args.copy, args.force)
        elif args.from_url:
            result = cmd_from_url(args.from_url, args.name, args.yes)
        elif args.marketplace:
            result = cmd_marketplace(args.marketplace)
        else:  # pragma: no cover (group is required)
            result = "FAILED no-mode"
    except Exception as exc:
        result = "FAILED %s" % (type(exc).__name__ + ": " + str(exc))
    # WP16: after a successful install, make the new provider visible in the
    # capability index immediately (instead of the next 6 h TTL cycle).
    # Best-effort and non-blocking: the refresh must never change the install
    # result (Exit-0 discipline).
    if result.startswith("INSTALLED"):
        try:
            import subprocess
            refresh = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "capability-refresh.py")
            if os.path.exists(refresh):
                subprocess.run([sys.executable, refresh],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=240)
        except Exception:
            pass
    print("RESULT: " + result)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception:
        print("RESULT: FAILED unexpected")
        sys.exit(0)
