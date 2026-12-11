# -*- coding: utf-8 -*-
"""capability-refresh.py - rebuild all five catalogs + the capability index.

WP16: makes a freshly installed provider visible to the capability router
IMMEDIATELY (instead of waiting for the next 6 h TTL cycle). Called
best-effort by install-skill.py after a successful install, and usable
manually.

Exit-0 discipline: every step is best-effort and logged; the script always
exits 0 and reports its outcome with a single RESULT line
(RESULT: REFRESH OK / RESULT: REFRESH PARTIAL).

Usage:
  python capability-refresh.py             # rebuild catalogs + capability index
  python capability-refresh.py --no-probe # skip the background model-matrix probe
"""
import io
import json
import os
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader

HOME = os.path.expanduser("~")
TOOLS = os.path.join(HOME, ".minimax", "tools")
LOG = os.path.join(TOOLS, "capability-refresh.log")
PROBE_LOCK = os.path.join(TOOLS, "model-matrix.probe.lock")
PROBE_MAX_LOCK_AGE_S = 900
STEP_TIMEOUT = 120


def log(msg):
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 65536:
            try:
                os.replace(LOG, LOG + ".1")
            except Exception:
                pass
        with io.open(LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def step(name, args, timeout=STEP_TIMEOUT):
    """Run one catalog rebuild. Returns True on success (never raises)."""
    script = os.path.join(TOOLS, name)
    try:
        p = subprocess.run([sys.executable, script] + args,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=timeout)
        ok = (p.returncode == 0)
        log("%s -> exit=%s" % (name, p.returncode))
        return ok
    except Exception as exc:
        log("%s -> error %s" % (name, type(exc).__name__))
        return False


def start_probe_detached():
    """Detached router-probe.py (model matrix), with lock de-duplication
    identical to model-router.maybe_autorefresh. Never blocks the caller."""
    probe = os.path.join(TOOLS, "router-probe.py")
    if not os.path.exists(probe):
        return "probe missing"
    try:
        now = time.time()
        if os.path.exists(PROBE_LOCK):
            with io.open(PROBE_LOCK, "r", encoding="utf-8") as fh:
                ts = float((fh.read().strip() or "0"))
            if now - ts < PROBE_MAX_LOCK_AGE_S:
                return "probe skipped (fresh lock)"
        with io.open(PROBE_LOCK, "w", encoding="utf-8") as fh:
            fh.write(str(now))
    except Exception:
        pass
    try:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS if os.name == "nt" else 0
        logf = open(os.path.join(TOOLS, "router-probe.log"), "ab")
        subprocess.Popen([sys.executable, probe], stdin=subprocess.DEVNULL,
                         stdout=logf, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=flags)
        return "probe started"
    except Exception as exc:
        return "probe error " + type(exc).__name__


def rebuild_index():
    """Rebuild capability-index.json via capability-router.build_index()."""
    try:
        cr = SourceFileLoader("capability_router_refresh",
                              os.path.join(TOOLS, "capability-router.py")).load_module()
        index = cr.build_index()
        prov = (index.get("providers") or {})
        return "index ok (mcp=%s skill=%s agent=%s plugin=%s model=%s)" % (
            len(prov.get("mcp") or []), len(prov.get("skill") or []),
            len(prov.get("agent") or []), len(prov.get("plugin") or []),
            len(prov.get("model") or []))
    except Exception as exc:
        log("index -> error " + type(exc).__name__)
        return "index FAILED (" + type(exc).__name__ + ")"


def main(argv):
    notes = []
    ok_all = True
    # 1) The three signature-cached catalogs (skill catalog also carries the
    #    plugin catalog; mcp and agent are separate).
    for name, args in (("skill-router.py", ["--refresh"]),
                       ("mcp-router.py", ["--refresh"]),
                       ("agent-router.py", ["--refresh"])):
        if step(name, args):
            notes.append(name + " ok")
        else:
            ok_all = False
            notes.append(name + " FAILED")
    # 2) Model matrix: detached probe only when the lock allows it.
    if "--no-probe" not in argv:
        probe_note = start_probe_detached()
        if probe_note.startswith("probe started"):
            notes.append("matrix probe started (detached)")
        else:
            notes.append(probe_note)
    # 3) Capability index aggregate.
    index_note = rebuild_index()
    ok_all = ok_all and index_note.startswith("index ok")
    notes.append(index_note)
    print("capability-refresh: " + "; ".join(notes))
    print("RESULT: REFRESH " + ("OK" if ok_all else "PARTIAL"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:  # never produce Exit 2
        log("FATAL " + repr(exc))
        print("RESULT: REFRESH PARTIAL (fatal: " + type(exc).__name__ + ")")
        sys.exit(0)
