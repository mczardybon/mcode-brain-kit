#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""brain-gate.py - one gate for the project brain (v2, 2026-12-05).

Runs on SessionStart, SubagentStart, UserPromptSubmit, PreToolUse, Stop and
PostToolUse. Reads one JSON object from stdin.

Design rules:
  * One brain per project, in the project root, never copied elsewhere.
  * A missing brain in a real project root is created from the template
    (%USERPROFILE%\\.minimax\\brain-template) unless BRAIN_AUTOINIT=0.
  * Writes need a successful preflight for this session; brain tools stay
    allowed so a damaged brain can be repaired.
  * State lives in MINIMAX_HOOKS_DATA (fallback %TEMP%\\mcode-hooks-state),
    never inside the project.
  * Every unexpected error exits 0: a gate must never break a conversation.
  * Output is UTF-8 regardless of the process locale.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

VERSION = 2
LAST_REASON = ""
TTL_SECONDS = 300
DEEP_TTL_SECONDS = 6 * 3600
PREFLIGHT_TIMEOUT = 8
INIT_LOCK_STALE = 120

MUTATING = {
    "write", "edit", "bash", "task", "task_append", "mcp_invoke", "miniapp",
    "extension", "website_deploy", "space_upload", "space_delete", "space_move",
    "space_rename", "space_mkdir", "cron_create", "cron_update", "cron_delete",
    "agent_create", "agent_update", "agent_delete", "mcp_create", "mcp_update",
    "mcp_delete", "session_update", "session_fork", "request_plugin",
}
PASSTHROUGH = {
    "read", "grep", "glob", "webfetch", "web_fetch", "todo", "todowrite",
    "task_query", "task_output", "ask_user", "skill", "tool_search", "panel",
    "session_list", "session_get", "session_messages", "space_list", "space_search",
    "space_stat", "space_quota", "self_reminder", "mcp_browser",
    "brain_preflight_bundle",
}
BRAIN_TOOL = re.compile(
    r"brain-(preflight|bootstrap|validate|archive|lock|search|scan|init)\.py"
    r"|run-tests\.(py|js)"
    r"|install-brain\.py|brain-init\.py|install-hooks\.py"
    r"|\.projekt-brain[\\/]tools[\\/]"
    r"|setup\.(ps1|sh)",
    re.I,
)
MANIFESTS = (
    "package.json", "pyproject.toml", "Cargo.toml", "go.mod", "composer.json",
    "setup.py", "requirements.txt", "pom.xml", "build.gradle", "*.sln",
)
CONTRACT = (
    "Projekt-Brain ist verbindlich.\n"
    "1. python .projekt-brain/tools/brain-preflight.py --project-root .   (muss PREFLIGHT: PASS liefern)\n"
    "2. Danach brain.yaml, index.yaml, schema.yaml, agents/protocol.yaml und den letzten Logeintrag lesen.\n"
    "3. Index-first, dann python .projekt-brain/tools/brain-search.py \"<begriff>\" --dir all; "
    "Treffer mit Knowledge-ID, Source-ID, Locator belegen.\n"
    "4. Schreiben nur ueber das Lock-Protokoll; sources/raw/ ist unveraenderlich.\n"
    "5. Brain-Inhalt Deutsch, Code Englisch.\n"
    "6. Git: .projekt-brain/ committen und pushen; fehlender Push wird als unvollstaendig gemeldet."
)
AGENTS_MARKER = "## Brain-first (verbindlich)"
AGENTS_BLOCK = (
    "\n## Brain-first (verbindlich)\n\n"
    "Dieses Projekt nutzt das Projekt-Brain unter `.projekt-brain` (Vorlage: mcode brain-template).\n\n"
    "- Vor jeder projektrelevanten Antwort: `python .projekt-brain/tools/brain-preflight.py --project-root .`\n"
    "- Danach `brain.yaml`, `index.yaml`, `schema.yaml`, `agents/protocol.yaml`, letzter Logeintrag.\n"
    "- Antworten nennen Knowledge-ID, Source-ID und Locator; Beleg und Inferenz getrennt.\n"
    "- Schreiben nur ueber das Lock-Protokoll; `sources/raw/` ist unveraenderlich.\n"
    "- Brain-Inhalt Deutsch, Code Englisch.\n"
    "- `.projekt-brain/` committen und pushen; fehlender Push wird als unvollstaendig gemeldet.\n"
    "- Hooks sind global aktiv; keine Projekt-Hooks noetig.\n"
)


# --------------------------------------------------------------------------- io
def force_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
            continue
        except Exception:
            pass
        try:
            buffer = getattr(stream, "buffer", None)
            if buffer is not None:
                import io as _io
                wrapped = _io.TextIOWrapper(buffer, encoding="utf-8", errors="replace",
                                            line_buffering=True)
                if stream is sys.stdout:
                    sys.stdout = wrapped
                else:
                    sys.stderr = wrapped
        except Exception:
            pass


def hook_input():
    try:
        raw = sys.stdin.buffer.read()
    except Exception:
        return {}
    if not raw:
        return {}
    text = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(encoding)
            break
        except Exception:
            continue
    if text is None:
        return {}
    text = text.strip()
    start = text.find("{")
    if start < 0:
        return {}
    try:
        data = json.loads(text[start:])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def emit(text):
    if not text:
        return
    try:
        sys.stdout.write(text.rstrip("\n") + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def fail(text):
    global LAST_REASON
    LAST_REASON = str(text)
    try:
        sys.stderr.write(text.rstrip("\n") + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def deny(reason, data, root):
    """Deny a tool call twice-safe.

    The live Windows hook runs as `cmd /c "python gate.py pre-tool || py -3 ..."`.
    The `||` fallback swallows exit code 2, so the block must also travel as the
    structured decision the host evaluates regardless of the exit code. The
    second invocation of the same call stays silent, so exactly one JSON object
    reaches stdout.
    """
    key = str(data.get("tool_use_id") or "") + "|" + str(data.get("tool_name") or "") \
        + "|" + hashlib.sha1(reason.encode("utf-8", "replace")).hexdigest()[:12]
    path = state_path(root, data)
    has_call_id = bool(data.get("tool_use_id"))
    state = read_state(path)
    last = state.get("last_deny") or {}
    repeat = (has_call_id and last.get("key") == key
              and time.time() - float(last.get("ts") or 0) < 5)
    if repeat:
        return 0
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason[:800],
        }
    }
    emit(json.dumps(payload, ensure_ascii=False))
    state["last_deny"] = {"key": key, "ts": time.time()}
    write_state(path, state)
    return 2


# ----------------------------------------------------------------------- paths
def norm(path):
    try:
        return Path(path).expanduser().resolve()
    except Exception:
        return Path(str(path)).expanduser()


def project_root(data):
    candidate = os.environ.get("MINIMAX_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    return norm(candidate)


def data_dir():
    base = os.environ.get("MINIMAX_HOOKS_DATA")
    if not base:
        base = os.path.join(os.environ.get("TEMP", os.path.expanduser("~")), "mcode-hooks-state")
    path = Path(base)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception:
        path = Path(os.environ.get("TEMP", ".")) / "mcode-hooks-state"
        path.mkdir(parents=True, exist_ok=True)
    return path


def project_hash(root):
    return hashlib.sha1(str(root).lower().encode("utf-8")).hexdigest()[:12]


def state_path(root, data):
    session = re.sub(r"[^A-Za-z0-9_.-]", "_", str(data.get("session_id") or "unknown"))
    folder = data_dir() / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (project_hash(root) + "-" + session + ".json")


def read_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(path, payload):
    try:
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except Exception:
        pass


def log(message):
    try:
        path = data_dir() / "brain-gate.log"
        if path.exists() and path.stat().st_size > 256 * 1024:
            os.replace(str(path), str(path) + ".1")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(stamp + " " + str(message).replace("\n", " ")[:400] + "\n")
    except Exception:
        pass


# ------------------------------------------------- brain supplement (rule 6)
def supplement_state_path():
    override = os.environ.get("MINIMAX_SUPPLEMENT_STATE")
    if override:
        return Path(override)
    return norm(os.path.expanduser("~")) / ".minimax" / "state" / "brain-supplement.json"


def supplement_write_state(state):
    path = supplement_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except Exception as exc:
        log("supplement write error " + type(exc).__name__)


def supplement_fingerprint(brain):
    """SHA1 over the decision-carrying brain records (log, index, inbox, knowledge).

    Deliberately narrower than the stop-guard validator fingerprint: the
    supplement rule tracks whether the session recorded anything new.
    """
    brain = Path(brain)
    items = []
    for name in ("log.yaml", "index.yaml", "inbox.yaml"):
        try:
            stat = (brain / name).stat()
            items.append((name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            items.append((name, 0, 0))
    kdir = brain / "knowledge"
    if kdir.is_dir():
        for base, dirs, files in os.walk(kdir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            for name in sorted(files):
                if name.startswith(".") or ".bak-" in name or ".backup-" in name or name.endswith(".pyc"):
                    continue
                try:
                    stat = (Path(base) / name).stat()
                except OSError:
                    continue
                items.append(((Path(base) / name).relative_to(brain).as_posix(),
                              stat.st_mtime_ns, stat.st_size))
    items.sort()
    return hashlib.sha1(json.dumps(items).encode("utf-8")).hexdigest()[:16]


def record_supplement(root, data):
    """Record this session's brain fingerprint for the stop-check rule 6.

    The blocked flag is cleared only when the fingerprint actually changes,
    so an unchanged brain blocks at most once per content state.
    """
    sid = str(data.get("session_id") or data.get("sessionId") or "unknown")
    brain = Path(root) / ".projekt-brain"
    if not brain.is_dir():
        return
    try:
        fp = supplement_fingerprint(brain)
        path = supplement_state_path()
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        sessions = state.get("sessions") or {}
        entry = sessions.get(sid) or {}
        if entry.get("fingerprint") != fp:
            entry["blocked"] = False
        entry["fingerprint"] = fp
        entry["ts"] = int(time.time())
        sessions[sid] = entry
        state["sessions"] = sessions
        supplement_write_state(state)
        log("supplement recorded sid=%s fp=%s" % (sid[:32], fp))
    except Exception as exc:
        log("supplement record error " + type(exc).__name__)


# ------------------------------------------------------------------- preflight
def preflight_script(root):
    return Path(root) / ".projekt-brain" / "tools" / "brain-preflight.py"


def run_preflight(root, fast=True, timeout=PREFLIGHT_TIMEOUT):
    script = preflight_script(root)
    if not script.is_file():
        return False, "brain missing: " + str(Path(root) / ".projekt-brain"), 0
    command = [sys.executable, str(script), "--project-root", str(root)]
    if fast:
        command.append("--fast")
    else:
        command.append("--deep")
    started = time.perf_counter()
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "preflight timeout after %ds" % timeout, int((time.perf_counter() - started) * 1000)
    except Exception as exc:
        return False, "preflight error: " + type(exc).__name__, 0
    elapsed = int((time.perf_counter() - started) * 1000)
    output = (done.stdout or "") + (done.stderr or "")
    ok = done.returncode == 0 and "PREFLIGHT: PASS" in output
    if not ok and "unrecognized arguments" in output:
        # Older project brains ship a preflight without --fast/--deep; fall back
        # to the plain invocation so an existing project keeps working.
        try:
            done = subprocess.run([sys.executable, str(script), "--project-root", str(root)],
                                  capture_output=True, text=True, timeout=timeout)
        except Exception as exc:
            return False, "preflight error: " + type(exc).__name__, elapsed
        output = (done.stdout or "") + (done.stderr or "")
        ok = done.returncode == 0 and "PREFLIGHT: PASS" in output
    last = [line for line in output.splitlines() if line.strip()][-1:] or ["no output"]
    detail = last[0]
    if not ok:
        issues = [line.strip(" -") for line in output.splitlines() if line.strip().startswith("- ")]
        if issues:
            detail = "; ".join(issues[:3])
    return ok, detail, elapsed


def record(root, data, ok, detail, source, **extra):
    previous = read_state(state_path(root, data))
    payload = {
        "version": VERSION,
        "project_root": str(root),
        "preflight_ok": bool(ok),
        "fast_ok": bool(ok),
        "deep_ok": bool(extra.pop("deep_ok", previous.get("deep_ok", False))),
        "checked_at": int(time.time()),
        "ttl": TTL_SECONDS,
        "detail": detail,
        "source": source,
        "preflight_done": bool(ok),
        "preflight_token": extra.pop("preflight_token", previous.get("preflight_token", "")),
    }
    payload.update(extra)
    write_state(state_path(root, data), payload)
    return payload


def fresh(path):
    state = read_state(path)
    if not state.get("preflight_ok"):
        return False, state
    if time.time() - int(state.get("checked_at", 0)) > TTL_SECONDS:
        return False, state
    return True, state


def extract_token_from_tool_input(data) -> str:
    """Extract preflight token from tool input if present."""
    tool_input = data.get("tool_input")
    if isinstance(tool_input, dict):
        # Check common token fields
        for key in ("preflight_token", "token", "brain_token"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.startswith("preflight_v2_"):
                return val
        # Check if tool_input has a nested input with token
        for v in tool_input.values():
            if isinstance(v, dict):
                for key in ("preflight_token", "token", "brain_token"):
                    val = v.get(key)
                    if isinstance(val, str) and val.startswith("preflight_v2_"):
                        return val
    return ""


def ensure_deep(root, data, state):
    """Run the duplicate scan once per session when only a fast result exists."""
    if state.get("deep_ok"):
        return True, state
    deep_ok, deep_detail, deep_ms = run_preflight(root, fast=False)
    detail = deep_detail if not deep_ok else state.get("detail", "PREFLIGHT: PASS")
    updated = record(root, data, bool(deep_ok), detail, "deep-check", deep_ok=deep_ok)
    log("deep-check ok=%s ms=%d detail=%s" % (deep_ok, deep_ms, str(detail)[:120]))
    return bool(deep_ok), updated


# ------------------------------------------------------------------ eligibility
def under(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def eligible(root):
    """True when this looks like a real project root that should get a brain.

    ANY eligible folder (except excluded system paths) gets a brain.
    This implements the BRAIN-ALWAYS rule: .projekt-brain always created
    on first eligible folder opened.
    """
    try:
        root = Path(root)  # Ensure Path-type for pathlib operations
        if not root.is_dir():
            return False
        if root.parent == root:
            return False
        data_root = norm(os.path.expanduser("~")) / ".minimax"
        # Exception: sessions/*/workspace IS eligible
        is_session_ws = "sessions" in root.parts and "workspace" in root.parts
        if under(root, data_root) and not is_session_ws:
            return False
        temp_root = norm(os.environ.get("TEMP", os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")))
        if under(root, temp_root):
            return False
        windows = norm(os.environ.get("WINDIR", r"C:\Windows"))
        if under(root, windows):
            return False

        # Exclude user home itself (but allow subdirectories of home)
        user_home = norm(os.path.expanduser("~"))
        if root == user_home:
            return False

        # BRAIN-ALWAYS: Any eligible folder gets a brain, even without markers.
        # Just return True after negative checks if no excluded system path is under root.
        return True
    except Exception:
        return False


# --------------------------------------------------------------- brain creation
def template_dir():
    env = os.environ.get("BRAIN_TEMPLATE")
    if env and Path(env).is_dir():
        return Path(env)
    return norm(os.path.expanduser("~")) / ".minimax" / "brain-template"


def copy_item(source, target):
    if source.is_dir():
        for base, dirs, files in os.walk(source):
            dirs[:] = [d for d in dirs if d not in {"__pycache__", ".git"}]
            rel = os.path.relpath(base, source)
            dest = target if rel == "." else target / rel
            dest.mkdir(parents=True, exist_ok=True)
            for name in files:
                if name.endswith(".pyc"):
                    continue
                shutil.copy2(os.path.join(base, name), dest / name)
    elif source.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def append_contract(path, template_file):
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        if AGENTS_MARKER in text:
            return "already present"
        shutil.copy2(path, str(path) + ".bak-brain")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text.rstrip("\n") + "\n" + AGENTS_BLOCK)
        return "appended (backup .bak-brain)"
    if template_file.is_file():
        shutil.copy2(template_file, path)
        return "created from template"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("# Agenten-Anweisungen\n" + AGENTS_BLOCK)
    return "created"


def git_run(root, args, timeout=15):
    try:
        done = subprocess.run(["git", "-C", str(root)] + args, capture_output=True, text=True,
                              timeout=timeout)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except Exception as exc:
        return 1, "git error: " + type(exc).__name__


def git_commit(root):
    status = {}
    code, out = git_run(root, ["rev-parse", "--is-inside-work-tree"])
    if code != 0 or "true" not in out.lower():
        status["commit"] = "not-a-repo"
        return status
    code, out = git_run(root, ["check-ignore", "-q", ".projekt-brain"])
    if code == 0:
        gitignore = Path(root) / ".gitignore"
        try:
            with open(gitignore, "a", encoding="utf-8", newline="\n") as handle:
                handle.write("\n# project brain must be tracked\n!.projekt-brain/\n")
            status["gitignore"] = "negated"
        except Exception:
            status["gitignore"] = "failed"
    targets = [".projekt-brain", "AGENTS.md", "CLAUDE.md", "HANDOFF.md", "onboarding",
               "setup.ps1", "setup.sh", "install-brain.py", ".gitignore"]
    present = [name for name in targets if (Path(root) / name).exists()]
    code, out = git_run(root, ["add", "--"] + present)
    if code != 0:
        status["commit"] = "add failed"
        return status
    code, out = git_run(root, ["diff", "--cached", "--name-only"])
    if code == 0 and not out.strip():
        status["commit"] = "nothing to commit"
    else:
        code, out = git_run(root, ["-c", "user.name=MiniMax Code", "-c", "user.email=agent@localhost",
                                   "commit", "-m", "chore(brain): add project brain", "--"] + present)
        status["commit"] = "ok" if code == 0 else ("failed: " + out.strip().splitlines()[-1][:120] if out.strip() else "failed")
    code, out = git_run(root, ["rev-parse", "--short", "HEAD"])
    if code == 0:
        status["hash"] = out.strip()
    code, _ = git_run(root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
    if code != 0:
        status["push"] = "no-upstream"
        return status
    code, out = git_run(root, ["push"], timeout=60)
    status["push"] = "ok" if code == 0 else ("failed: " + (out.strip().splitlines()[-1][:120] if out.strip() else "failed"))
    return status


def is_session_workspace(root):
    """True for the ephemeral workspace of a chat session, not for real projects."""
    try:
        p = Path(root)
        return p.name == "workspace" and p.parent.parent.name == "sessions"
    except Exception:
        return False


def project_registration(root):
    """Read-only lookup of the app registry row for this folder.

    Returns None when the registry cannot be read. Never raises: this runs
    inside the hook path and must never break the contract gate.
    """
    try:
        import sqlite3
        db = Path(os.path.expanduser("~")) / ".minimax" / "v2" / "sqlite" / "runtime-state.sqlite"
        if not db.is_file():
            return None
        target = os.path.normcase(os.path.abspath(str(root)))
        uri = "file:" + str(db).replace("\\", "/") + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=2)
        try:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT project_id, display_name, workspace_dir, hidden "
                "FROM local_runtime_projects WHERE workspace_dir IS NOT NULL"
            ).fetchall()
        finally:
            con.close()
        for row in rows:
            folder = os.path.normcase(os.path.abspath(str(row["workspace_dir"])))
            if folder == target:
                return {"registered": not bool(row["hidden"]),
                        "project_id": row["project_id"],
                        "name": row["display_name"],
                        "hidden": bool(row["hidden"])}
        return {"registered": False, "project_id": None, "name": None, "hidden": False}
    except Exception:
        return None


def project_notice(root, state=None):
    """Notice for a freshly created brain that is not a registered project.

    A folder on disk is not a project: without project_create the user sees
    nothing under "Projects" even though the chat reported success.
    """
    if is_session_workspace(root):
        return ""
    if not (state and isinstance(state, dict) and state.get("autoinit") == "created"):
        return ""
    reg = project_registration(root)
    if not isinstance(reg, dict) or reg.get("registered"):
        return ""
    return ("[PROJEKT-REGISTRIERUNG] Brain angelegt, aber dieser Ordner ist noch KEIN "
            "Sidebar-Projekt. Ein Ordner auf der Platte ist kein Projekt - unter 'Projects' "
            "wird nichts erscheinen. Rufe project_create(name=..., workspace_dir=...) auf und "
            "pruefe das Ergebnis mit project_list, BEVOR du Erfolg meldest (Skill: project-create).")


def ensure_brain(root, data):
    """Create the brain from the template. Returns a dict with status details."""
    result = {"autoinit": "skipped", "detail": ""}
    if os.environ.get("BRAIN_AUTOINIT") == "0":
        result.update(autoinit="disabled", detail="BRAIN_AUTOINIT=0")
        return result
    allowed = eligible(root)
    if not allowed:
        result.update(autoinit="not-applicable", detail="folder not eligible")
        return result
    template = template_dir()
    if not (template / ".projekt-brain").is_dir():
        result.update(autoinit="failed", detail="brain-template missing: " + str(template))
        return result

    lock_dir = Path(os.environ.get("TEMP", ".")) / "mcode-brain-init"
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    lock = lock_dir / (project_hash(root) + ".lock")
    try:
        lock.mkdir()
        owns_lock = True
    except FileExistsError:
        owns_lock = False
        try:
            age = time.time() - lock.stat().st_mtime
        except Exception:
            age = 0
        if age < INIT_LOCK_STALE:
            result.update(autoinit="in-progress", detail="init lock younger than %ds" % INIT_LOCK_STALE)
            return result
        result["detail"] = "stale init lock ignored"
        # Reclaim the stale lock so it is cleaned up instead of blocking forever.
        owns_lock = True
    except Exception as exc:
        owns_lock = False
        result["detail"] = "lock error: " + type(exc).__name__

    try:
        try:
            (lock / "owner.txt").write_text(
                "pid=%d\nproject=%s\ntime=%s\n" % (os.getpid(), root, time.strftime("%Y-%m-%dT%H:%M:%S")),
                encoding="utf-8")
        except Exception:
            pass

        for name in (".projekt-brain", "onboarding"):
            source = template / name
            if source.is_dir() and not (Path(root) / name).exists():
                copy_item(source, Path(root) / name)
        for name in ("setup.ps1", "setup.sh", "install-brain.py", ".gitignore"):
            source = template / name
            if source.is_file() and not (Path(root) / name).is_file():
                copy_item(source, Path(root) / name)
        handoff = template / "HANDOFF.md"
        if handoff.is_file() and not (Path(root) / "HANDOFF.md").is_file():
            copy_item(handoff, Path(root) / "HANDOFF.md")
        agents_state = append_contract(Path(root) / "AGENTS.md", template / "AGENTS.md")
        claude_state = append_contract(Path(root) / "CLAUDE.md", template / "CLAUDE.md")

        fast_ok, fast_detail, fast_ms = run_preflight(root, fast=True)
        deep_ok, deep_detail, deep_ms = (False, "skipped", 0)
        if fast_ok:
            deep_ok, deep_detail, deep_ms = run_preflight(root, fast=False, timeout=PREFLIGHT_TIMEOUT)

        result.update(
            autoinit="created" if fast_ok else "failed",
            detail=(fast_detail if not fast_ok else deep_detail),
            fast_ok=fast_ok,
            deep_ok=deep_ok,
            agents=agents_state,
            claude=claude_state,
            fast_ms=fast_ms,
            deep_ms=deep_ms,
        )
        result["project"] = project_registration(root)
        if os.environ.get("BRAIN_AUTOINIT_COMMIT") != "0" and fast_ok:
            result["git"] = git_commit(root)
        return result
    finally:
        if owns_lock:
            try:
                # The lock directory carries owner.txt, so a bare rmdir() always
                # failed and left the lock behind. That blocked every following
                # brain creation in this folder for INIT_LOCK_STALE seconds.
                for child in list(lock.iterdir()):
                    try:
                        if child.is_dir():
                            shutil.rmtree(str(child), ignore_errors=True)
                        else:
                            child.unlink()
                    except Exception:
                        pass
                lock.rmdir()
            except Exception:
                pass


# ----------------------------------------------------------------------- modes
# ------------------------------------------------------- core context (WP17-3)
def core_module(root):
    """Load the brain's core helper; older brains simply have none."""
    path = Path(root) / ".projekt-brain" / "tools" / "brain-core.py"
    if not path.is_file():
        return None
    try:
        return SourceFileLoader("brain_core_gate", str(path)).load_module()
    except Exception:
        log("core module load failed")
        return None


def emit_core(root):
    """Inject the short project summary on every prompt (one line, capped)."""
    module = core_module(root)
    if module is None:
        return
    try:
        line = module.core_line(root)
    except Exception:
        return
    if line:
        emit(line)


def refresh_core(root, force=False):
    """Regenerate the core block when it is missing or stale (12h)."""
    module = core_module(root)
    if module is None:
        return
    brain = Path(root) / ".projekt-brain"
    try:
        if not force and not module.core_stale(brain):
            return
        ok, detail = module.write_core(brain)
        log("core refresh ok=%s detail=%s" % (ok, detail))
    except Exception:
        log("core refresh failed")


def status_line(root, state, extra=""):
    if not (Path(root) / ".projekt-brain").is_dir():
        if state.get("autoinit") == "disabled":
            return "Brain: FEHLT - Auto-Anlage aus (BRAIN_AUTOINIT=0); python brain-init.py --project ."
        if state.get("autoinit") in ("in-progress", "failed"):
            return "Brain: FEHLT - " + str(state.get("detail"))[:160]
        if state.get("autoinit") == "not-applicable":
            return "Brain: nicht anwendbar (" + str(state.get("detail")) + ")"
        return "Brain: FEHLT - " + str(state.get("detail") or "kein Brain im Projekt")
    ok = state.get("preflight_ok")
    mode = "fast"
    if state.get("deep_ok"):
        mode = "deep"
    text = "Brain: " + ("PASS" if ok else "FAIL") + " (" + mode + ")"
    if not ok and state.get("detail"):
        text += " - " + str(state.get("detail"))[:200]
    if extra:
        text += " | " + extra
    return text


def git_suffix(state):
    git = state.get("git") or {}
    if not git:
        return ""
    parts = []
    if git.get("hash"):
        parts.append("Commit " + str(git["hash"]))
    if git.get("commit") and git["commit"] not in ("ok", "nothing to commit"):
        parts.append("Commit " + str(git["commit"])[:40])
    if git.get("push"):
        parts.append("Push " + ("ok" if git["push"] == "ok" else str(git["push"])[:60]))
    return ", ".join(parts)


def inject_violation_summary(root, data):
    """Inject summary of unresolved discipline violations at SessionStart."""
    log_path = Path(root) / ".projekt-brain" / ".discipline-violations.jsonl"
    if not log_path.is_file():
        return
    try:
        lines = log_path.read_text(encoding="utf-8").strip().splitlines()
        if not lines:
            return
        recent = [json.loads(l) for l in lines[-10:]]
        unblocked = [r for r in recent if not r.get("resolved")]
        if unblocked:
            last = unblocked[-1]
            emit(f"[DISZIPLIN] {len(unblocked)} ungepruefte Antwort(en) in den letzten 10 Turns "
                 f"(letzte: {last.get('rule', '?')} @ Turn {last.get('turn', '?')}). "
                 "Preflight vor jeder projektrelevanten Antwort ausfuehren.")
    except Exception:
        pass


def record_violation(root, data, rule: str, detail: str):
    """Append a violation entry to the discipline violations log."""
    log_path = Path(root) / ".projekt-brain" / ".discipline-violations.jsonl"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": int(time.time()),
            "session": str(data.get("session_id") or data.get("sessionId") or "unknown"),
            "turn": int(data.get("turn_index") or 0),
            "rule": rule,
            "detail": detail,
            "resolved": False,
        }
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def resolve_latest_violation(root, data):
    """Mark the latest unresolved violation for this session as resolved."""
    log_path = Path(root) / ".projekt-brain" / ".discipline-violations.jsonl"
    if not log_path.is_file():
        return
    try:
        lines = log_path.read_text(encoding="utf-8").strip().splitlines()
        if not lines:
            return
        entries = [json.loads(l) for l in lines]
        sid = str(data.get("session_id") or data.get("sessionId") or "")
        # Find latest unresolved for this session
        for i in range(len(entries) - 1, -1, -1):
            if entries[i].get("session") == sid and not entries[i].get("resolved"):
                entries[i]["resolved"] = True
                entries[i]["resolved_ts"] = int(time.time())
                break
        # Rewrite file (cap at 1000 lines)
        if len(entries) > 1000:
            entries = entries[-1000:]
        with open(log_path, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
    except Exception:
        pass


def mode_contract(root, data, event):
    created_state = None
    if not (Path(root) / ".projekt-brain").is_dir():
        # BRAIN-ALWAYS: create brain on both session-start AND subagent-start
        if event in ("session-start", "subagent-start"):
            state = ensure_brain(root, data)
            created_state = state
        else:
            state = read_state(state_path(root, data))
        if not (Path(root) / ".projekt-brain").is_dir():
            if state.get("autoinit") in ("disabled", "failed", "in-progress"):
                emit(CONTRACT)
                emit(status_line(root, state))
            return 0
    state = read_state(state_path(root, data))
    fast_ok, detail, ms = run_preflight(root, fast=True)
    deep_ok = bool(state.get("deep_ok"))
    if fast_ok and not deep_ok:
        deep_ok, deep_detail, deep_ms = run_preflight(root, fast=False)
        if not deep_ok:
            detail = deep_detail
    ok = fast_ok and deep_ok
    # Generate token on successful preflight
    token = ""
    if ok:
        import hashlib
        session_id = str(data.get("session_id") or data.get("sessionId") or "unknown")
        token = "preflight_v2_" + hashlib.sha1(f"{root}|{session_id}|{time.time()}".encode("utf-8")).hexdigest()[:24]
    state = record(root, data, ok, detail, event, deep_ok=deep_ok, preflight_token=token if ok else state.get("preflight_token", ""))
    emit(CONTRACT)
    # Emit token in status line for visibility
    suffix = git_suffix(state) if event == "session-start" else ""
    if token:
        suffix = (suffix + " | " if suffix else "") + f"token={token}"
    emit(status_line(root, state, suffix))
    # Inject violation summary at SessionStart/SubagentStart
    if event in ("session-start", "subagent-start"):
        inject_violation_summary(root, data)
    notice = project_notice(root, created_state)
    if notice:
        emit(notice)
    refresh_core(root)
    log("event=%s mode=%s fast=%s deep=%s ms=%d root=%s" % (event, "fast+deep", fast_ok, deep_ok, ms, root))
    return 0


def mode_user_prompt(root, data):
    created_state = None
    if not (Path(root) / ".projekt-brain").is_dir():
        allowed = eligible(root)
        if allowed:
            created_state = ensure_brain(root, data)
        else:
            return 0
    record_supplement(root, data)
    emit_core(root)
    path = state_path(root, data)
    ok, state = fresh(path)
    if ok:
        # Resolve any pending violation on fresh preflight
        resolve_latest_violation(root, data)
        return 0
    # Refresh instead of only nagging: a stale state is refreshed here for the
    # price of one fast preflight (~60 ms), so the Stop guard rarely has to block.
    fast_ok, detail, ms = run_preflight(root, fast=True)
    deep_ok = bool(state.get("deep_ok")) and fast_ok
    notice = project_notice(root, created_state)
    if notice:
        emit(notice)
    # Generate token on successful refresh
    token = ""
    if fast_ok:
        import hashlib
        session_id = str(data.get("session_id") or data.get("sessionId") or "unknown")
        token = "preflight_v2_" + hashlib.sha1(f"{root}|{session_id}|{time.time()}".encode("utf-8")).hexdigest()[:24]
    record(root, data, fast_ok, detail, "user-prompt-refresh", deep_ok=deep_ok, preflight_token=token if fast_ok else state.get("preflight_token", ""))
    if fast_ok:
        resolve_latest_violation(root, data)
        return 0
    emit("Projekt-Brain: Preflight fehlgeschlagen (" + str(detail)[:160] + "). "
         "Reparatur erlaubt; Schreiben bleibt blockiert.")
    return 0


def mode_stop_check(root, data):
    if data.get("stop_hook_active"):
        return 0
    if not (Path(root) / ".projekt-brain").is_dir():
        return 0
    ok, state = fresh(state_path(root, data))
    if ok:
        ok, state = ensure_deep(root, data, state)
    if ok:
        resolve_latest_violation(root, data)
        return 0
    fail("Preflight fehlt oder ist unvollstaendig vor dem Abschluss. Fuehre "
         "python .projekt-brain/tools/brain-preflight.py --project-root . aus und zitiere "
         "Knowledge-ID, Source-ID und Locator.")
    return 2


def pre_tool(root, data):
    tool = str(data.get("tool_name") or "")
    if tool in PASSTHROUGH:
        return 0
    if tool not in MUTATING:
        log("unknown tool passthrough: " + tool)
        return 0
    brain = Path(root) / ".projekt-brain"
    if not brain.is_dir():
        allowed = eligible(root)
        if not allowed:
            return 0
        state = ensure_brain(root, data)
        notice = project_notice(root, state)
        if notice:
            emit(notice)
        if not brain.is_dir():
            fail("Projekt-Brain fehlt und konnte nicht angelegt werden (" + str(state.get("detail"))[:120] +
                 "). Lies das README oder setze BRAIN_AUTOINIT=0.")
            return 2
        ok, detail, _ms = run_preflight(root, fast=True)
        record(root, data, ok, detail, "pre-tool")
        if ok:
            # On fresh brain creation, mark preflight as done and resolve any pending violation
            resolve_latest_violation(root, data)
            return 0
        fail("Projekt-Brain nicht bereit: " + detail[:160] + ". Reparatur erlaubt, Schreiben blockiert.")
        return 2

    command = ""
    tool_input = data.get("tool_input")
    if isinstance(tool_input, dict):
        command = str(tool_input.get("command") or tool_input.get("file_path") or "")
    if tool == "bash" and BRAIN_TOOL.search(command):
        ok, detail, _ms = run_preflight(root, fast=True)
        record(root, data, ok, detail, "brain-tool")
        if ok:
            resolve_latest_violation(root, data)
        return 0

    # MUTATION GATE: Block first mutation if PREFLIGHT_DONE not set
    state = read_state(state_path(root, data))
    if not state.get("preflight_done"):
        # Allow brain tools to pass (repair path)
        tool_input_text = json.dumps(data.get("tool_input") or {}, ensure_ascii=False).lower()
        if ".projekt-brain" in tool_input_text or BRAIN_TOOL.search(command):
            return 0  # brain tools always allowed
        
        # Log violation
        record_violation(root, data, "MUTATION_GATE", 
            f"Mutation blocked: preflight not done. Tool: {tool}")
        
        # Block with structured deny
        return deny(
            "Mutation blocked: Preflight not completed this session. "
            "Run brain_preflight_bundle.py first to read brain content and set PREFLIGHT_DONE.",
            data, root
        )

    # Token freshness check (optional: TTL aligned with preflight TTL)
    if state.get("preflight_token"):
        caller_token = extract_token_from_tool_input(data)
        if caller_token and caller_token != state["preflight_token"]:
            record_violation(root, data, "MUTATION_GATE",
                f"Stale preflight token. Tool: {tool}")
            return deny("Stale preflight token. Re-run brain_preflight_bundle.py.", data, root)

    ok, state = fresh(state_path(root, data))
    if ok:
        # Resolve violation on successful preflight-gated mutation
        resolve_latest_violation(root, data)
        missing = [name for name in ("brain.yaml", "index.yaml", "schema.yaml", "agents/protocol.yaml")
                   if not (brain / name).is_file()]
        if not missing:
            deep_ok, state = ensure_deep(root, data, state)
            if deep_ok:
                tool_input_text = json.dumps(data.get("tool_input") or {}, ensure_ascii=False).lower()
                if ".projekt-brain" in tool_input_text:
                    lock = brain / ".write-lock"
                    if lock.is_dir():
                        owner = ""
                        try:
                            owner = (lock / "owner.yaml").read_text(encoding="utf-8", errors="replace")
                        except Exception:
                            owner = ""
                        if str(data.get("session_id") or "") not in owner:
                            fail("Fremder Schreib-Lock aktiv in .projekt-brain"
                                 + (" (owner.yaml vorhanden)" if owner else "")
                                 + ". Nicht schreiben, Konflikt melden; der Lock wird nie geloescht.")
                            return 2
                return 0
            fail("Projekt-Brain nicht eindeutig: " + str(state.get("detail"))[:220] +
                 ". Schreiben blockiert; ein zweites Brain wird gemeldet, nie geloescht.")
            return 2
        record(root, data, False, "brain damaged: missing " + ", ".join(missing), "pre-tool")
        fail("Projekt-Brain beschaedigt (fehlt: " + ", ".join(missing) +
             "). Schreiben blockiert; Brain-Werkzeuge bleiben erlaubt.")
        return 2
    detail = str(state.get("detail") or "")
    if detail and detail != "PREFLIGHT: PASS":
        fail("Projekt-Brain nicht bereit: " + detail[:220] +
             ". Schreiben blockiert; Brain-Werkzeuge bleiben erlaubt, ein zweites Brain wird nie geloescht.")
        return 2
    fail("Vor Schreibzugriffen ist ein erfolgreiches Preflight noetig: "
         "python .projekt-brain/tools/brain-preflight.py --project-root .")
    return 2


def mode_post_tool(root, data):
    tool_name = str(data.get("tool_name") or "")
    if tool_name not in {"write", "edit", "bash", "project_create"}:
        return 0

    # Handle project_create: auto-create init chat
    if tool_name == "project_create":
        return mode_post_project_create(root, data)

    if not (Path(root) / ".projekt-brain").is_dir():
        return 0
    tool_input = json.dumps(data.get("tool_input") or {}, ensure_ascii=False).lower()
    if ".projekt-brain" not in tool_input:
        return 0
    script = Path(root) / ".projekt-brain" / "tools" / "brain-validate.py"
    if not script.is_file():
        return 0
    started = time.perf_counter()
    try:
        done = subprocess.run([sys.executable, str(script), "--brain-root", str(Path(root) / ".projekt-brain")],
                              capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired:
        log("post-tool validator timeout")
        return 0
    except Exception as exc:
        log("post-tool validator error " + type(exc).__name__)
        return 0
    elapsed = int((time.perf_counter() - started) * 1000)
    log("post-tool validator rc=%d ms=%d" % (done.returncode, elapsed))
    if done.returncode != 0:
        fail("Brain-Validator meldet Probleme (nur Hinweis, keine Blockade):\n"
             + ((done.stdout or "") + (done.stderr or ""))[-500:])
        return 0
    refresh_core(root, force=True)
    return 0


def count_chats_for_workspace(workspace_dir):
    """Read-only count of countable conversations of the project whose
    workspace_dir matches (trigger definition of the project aggregate
    maintenance). Returns None when the database is unavailable."""
    try:
        import sqlite3
        db = os.path.join(os.path.expanduser("~"), ".minimax", "v2", "sqlite",
                          "runtime-state.sqlite")
        if not os.path.isfile(db):
            return None
        uri = "file:" + db.replace("\\", "/") + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            cur = conn.execute(
                "SELECT COUNT(*) FROM local_runtime_sessions s "
                "JOIN local_runtime_projects p ON p.project_id = s.project_id "
                "WHERE p.hidden = 0 "
                "AND lower(replace(p.workspace_dir, char(92), char(47))) = "
                "lower(replace(?, char(92), char(47))) "
                "AND s.columnar_version = 3 AND s.archived = 0 "
                "AND s.visibility <> 'hidden' "
                "AND s.session_kind NOT IN ('peek','channel','cron') "
                "AND s.parent_session_id IS NULL",
                (workspace_dir,))
            return int(cur.fetchone()[0])
        finally:
            conn.close()
    except Exception:
        return None


def build_step2_instruction(project_name, workspace_dir, project_id, chats):
    """Registration step-2 text injected to the model (top-level
    additionalContext of the PostToolUse hook)."""
    init_content = (
        "Dies ist der Initial-Chat des Projekts '" + project_name + "'. Er stellt sicher, "
        "dass das Projekt mindestens eine zaehlbare Konversation besitzt und damit in der "
        "Leiste (Desktop, Handy, Remote) sichtbar bleibt. Weitere Aktionen sind in diesem "
        "Chat nicht erforderlich - antworte einfach: 'Projekt " + project_name
        + " initialisiert'."
    )
    return (
        "[PROJEKT-REGISTRIERUNG SCHRITT 2 - PFLICHT] Projekt '" + project_name + "' "
        "(ID: " + (str(project_id) if project_id else "unknown") + ") ist registriert, "
        "hat aber " + ("keine" if not chats else "nur " + str(chats)) + " Chat(s). "
        "Ein Projekt ohne Chat bleibt in der Handy-/Remote-Ansicht UNSICHTBAR "
        "(Invariante I-1a). Lege JETZT in diesem Turn genau EINEN Chat an mit "
        "session_create und exakt diesen Argumenten:\n"
        "  {\n"
        "    \"content\": \"" + init_content + "\",\n"
        "    \"project\": \"" + workspace_dir + "\",\n"
        "    \"title\": \"Init: " + project_name + "\"\n"
        "  }\n"
        "Danach project_list aufrufen und verifizieren, dass die Chat-Zahl des Projekts "
        ">= 1 ist. Niemals project und workspace_dir gleichzeitig setzen (Host lehnt "
        "die Kombination ab)."
    )


def mode_post_project_create(root, data):
    """Emit the registration step-2 instruction after project_create.

    The PostToolUse hook contract accepts only a top-level
    additionalContext field; the previous hookSpecificOutput payload was
    ignored by the host and never reached the model.
    """
    tool_input = data.get("tool_input") or {}
    tool_result = data.get("tool_result") or {}
    if isinstance(tool_result, dict) and tool_result.get("error"):
        return 0

    project_name = tool_input.get("name")
    workspace_dir = tool_input.get("workspace_dir")
    project_id = tool_result.get("project_id") if isinstance(tool_result, dict) else None

    if not project_name or not workspace_dir:
        return 0

    chats = count_chats_for_workspace(workspace_dir)
    if chats is not None and chats >= 1:
        log("post-project-create: chats=%d for %s (registration complete)"
            % (chats, project_name))
        return 0

    payload = {"additionalContext": build_step2_instruction(
        project_name, workspace_dir, project_id, chats)}
    emit(json.dumps(payload, ensure_ascii=False))
    log("post-project-create: emitted init-chat request for %s; chats=%s"
        % (project_name, "0" if not chats else str(chats)))
    return 0


def mode_post_session_create(root, data):
    """Verify that a session_create really produced a countable chat in
    its project; when the count is still 0, request a retry."""
    tool_input = data.get("tool_input") or {}
    tool_result = data.get("tool_result") or {}
    if isinstance(tool_result, dict) and tool_result.get("error"):
        return 0
    project = tool_input.get("project") or tool_input.get("workspace_dir")
    if not project:
        return 0
    chats = count_chats_for_workspace(project)
    if chats is None:
        log("post-session-create: chat count unavailable for %s" % project)
        return 0
    if chats >= 1:
        log("post-session-create: chats=%d for %s (visible)"
            % (chats, os.path.basename(str(project).rstrip("/\\"))))
        return 0
    name = os.path.basename(str(project).rstrip("/\\"))
    instruction = (
        "[PROJEKT-REGISTRIERUNG RETRY] Die Chat-Anlage fuer Projekt '" + name + "' "
        "zhaelt noch nicht (chats=0). Pruefe: session_create muss den Parameter "
        "\"project\" = \"" + str(project) + "\" erhalten (NICHT project und "
        "workspace_dir gleichzeitig). Lege den Chat erneut mit session_create an "
        "und verifiziere danach per project_list, dass die Chat-Zahl >= 1 ist."
    )
    emit(json.dumps({"additionalContext": instruction}, ensure_ascii=False))
    log("post-session-create: chats=0 retry requested for %s" % name)
    return 0


def main():
    force_utf8()
    data = hook_input()
    root = project_root(data)
    event = str(data.get("hook_event_name") or "")
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre-tool"

    if mode == "session-start" or mode == "subagent-start":
        return mode_contract(root, data, "session-start" if mode == "session-start" else "subagent-start")
    if mode == "user-prompt":
        return mode_user_prompt(root, data)
    if mode == "stop-check":
        return mode_stop_check(root, data)
    if mode == "post-tool":
        return mode_post_tool(root, data)
    if mode == "post-project-create":
        # Called directly for project_create PostToolUse hook
        return mode_post_project_create(root, data)
    if mode == "post-session-create":
        # Verifies the session_create result really counts into visibility
        return mode_post_session_create(root, data)
    result = pre_tool(root, data)
    if result == 2:
        # The live Windows hook is `cmd /c "python gate.py pre-tool || py -3 ..."`.
        # The `||` fallback swallows exit code 2, so the deny must also leave as
        # the structured decision the host evaluates regardless of the exit code.
        return deny(LAST_REASON or "blocked by the project brain gate", data, root)
    return result


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # never break a conversation
        try:
            log("FATAL " + repr(exc))
        except Exception:
            pass
        raise SystemExit(0)
