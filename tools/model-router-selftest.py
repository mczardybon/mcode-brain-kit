# -*- coding: utf-8 -*-
"""model-router-selftest.py - Selftest fuer maybe_autorefresh (TTL-gated Lazy Background-Refresh).

Muster: agent-router-selftest.py (In-Process-Import + Subprocess-CLI).
Hermetisch: MATRIX/PROBE/PROBE_LOCK/PROBE_LOG werden auf Temp-Pfade gesetzt und
subprocess.Popen rekorderisch gepatcht (keine echten Provider-Requests, kein
echtes Popen, keine writes in den echten tools-Baum).

Benutzung:
  python model-router-selftest.py <model-router.py> <router-hook.py>
"""
import ast
import importlib.machinery
import io
import os
import shutil
import subprocess
import sys
import time


def load_module(path, name):
    return importlib.machinery.SourceFileLoader(name, path).load_module()


class FakeSub:
    """Rekorderisches subprocess-Doppel: faengt Popen ab, liefert Fake-Flags."""
    DEVNULL = -3
    STDOUT = -1
    CREATE_NEW_PROCESS_GROUP = 0x200
    DETACHED_PROCESS = 0x8

    def __init__(self):
        self.calls = []

    def Popen(self, args, **kw):
        self.calls.append((list(args), dict(kw)))

        class _P:
            pid = 4242
        return _P()


def set_mtime(path, ts):
    os.utime(path, (ts, ts))


def main():
    if len(sys.argv) < 3:
        print("Benutzung: python model-router-selftest.py <model-router.py> <router-hook.py>")
        return 2
    mr_path, hook_path = sys.argv[1], sys.argv[2]

    mr = load_module(mr_path, "model_router_test")
    fake = FakeSub()
    mr.subprocess = fake

    tmp = tempfile_dir()
    matrix = os.path.join(tmp, "model-matrix.json")
    lock = os.path.join(tmp, "model-matrix.probe.lock")
    probe = os.path.join(tmp, "router-probe.py")
    plog = os.path.join(tmp, "router-probe.log")

    # Module-Globalen auf hermetische Pfade rebinden
    mr.MATRIX = matrix
    mr.PROBE_LOCK = lock
    mr.PROBE_LOG = plog
    mr.PROBE = probe

    with open(matrix, "w", encoding="utf-8") as fh:
        fh.write('{"generated":"x","models":[]}')
    now = time.time()
    results = []

    def check(name, fn):
        try:
            fn()
            results.append((name, True, ""))
        except AssertionError as e:
            results.append((name, False, str(e)))
        except Exception as e:
            results.append((name, False, "UNEXPECTED " + repr(e)))

    def reset():
        fake.calls = []
        if os.path.exists(lock):
            os.remove(lock)

    # 1) frische Matrix (< TTL) -> None, kein Spawn
    def c1():
        reset()
        set_mtime(matrix, now)
        note = mr.maybe_autorefresh(age_h=0.5)
        assert note is None, "expected None for fresh matrix, got %r" % note
        assert len(fake.calls) == 0, "no spawn expected for fresh matrix"
        assert not os.path.exists(lock), "no lock expected for fresh matrix"
    check("fresh matrix -> no spawn", c1)

    # 2) stale (>TTL) ohne Lock -> Spawn + Lock + Hinweis
    def c2():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Hintergrund" in note, "expected spawn note, got %r" % note
        assert len(fake.calls) == 1, "expected 1 spawn"
        assert os.path.exists(lock), "lock should be written"
        with open(lock, encoding="utf-8") as fh:
            assert float(fh.read().strip()) > 0, "lock ts should be positive"
    check("stale no-lock -> spawn+lock", c2)

    # 3) stale + frisches Lock (< 15 min) -> Skip (keine neue Spawn)
    def c3():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        with open(lock, "w", encoding="utf-8") as fh:
            fh.write(str(now - 100))
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Lock aktiv" in note, "expected lock note, got %r" % note
        assert len(fake.calls) == 0, "no new spawn expected (fresh lock)"
    check("stale + fresh lock -> skip", c3)

    # 4) stale + altes Lock (> 15 min) -> Re-Spawn + Lock neu geschrieben
    def c4():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        with open(lock, "w", encoding="utf-8") as fh:
            fh.write(str(now - 1000))
        before = len(fake.calls)
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Hintergrund" in note, "expected respawn note, got %r" % note
        assert len(fake.calls) == before + 1, "expected a new spawn"
        with open(lock, encoding="utf-8") as fh:
            assert float(fh.read().strip()) > now - 1000, "lock should be rewritten to ~now"
    check("stale + stale lock -> respawn", c4)

    # 5) fehlende Matrix -> Spawn
    def c5():
        reset()
        if os.path.exists(matrix):
            os.remove(matrix)
        note = mr.maybe_autorefresh(age_h=None)
        assert note is not None and "Hintergrund" in note, "expected spawn for missing matrix, got %r" % note
        assert len(fake.calls) == 1, "expected 1 spawn for missing matrix"
    check("missing matrix -> spawn", c5)

    # 6) force=True bei frischer Matrix -> Spawn
    def c6():
        reset()
        with open(matrix, "w", encoding="utf-8") as fh:
            fh.write("{}")
        set_mtime(matrix, now)
        note = mr.maybe_autorefresh(age_h=0.5, force=True)
        assert note is not None and "Hintergrund" in note, "expected spawn with force, got %r" % note
        assert len(fake.calls) == 1, "expected 1 spawn with force"
    check("force fresh -> spawn", c6)

    # 7) Hinweis-Text bei Spawn (Hintergrund + Alter)
    def c7():
        reset()
        with open(matrix, "w", encoding="utf-8") as fh:
            fh.write("{}")
        set_mtime(matrix, now - 7 * 3600)
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Hintergrund" in note and ("Alter" in note or "vor" in note), "note text"
    check("spawn note content", c7)

    # 8) _matrix_age_h Helper (fehlend / frisch / stale)
    def c8():
        if os.path.exists(matrix):
            os.remove(matrix)
        assert mr._matrix_age_h() > 1e8, "missing matrix should be very old"
        with open(matrix, "w", encoding="utf-8") as fh:
            fh.write("{}")
        set_mtime(matrix, now)
        assert mr._matrix_age_h() < 1.0, "fresh matrix age < 1h"
        set_mtime(matrix, now - 7 * 3600)
        age = mr._matrix_age_h()
        assert 6.5 < age < 7.5, "stale matrix age ~7h, got %.2f" % age
    check("_matrix_age_h helper", c8)

    # 9) ast.parse model-router
    def c9():
        ast.parse(io.open(mr_path, encoding="utf-8").read())
    check("ast.parse model-router", c9)

    # 10) ast.parse router-hook
    def c10():
        ast.parse(io.open(hook_path, encoding="utf-8").read())
    check("ast.parse router-hook", c10)

    # 11) Integrations-Marker im router-hook-Source
    def c11():
        src = io.open(hook_path, encoding="utf-8").read()
        assert "maybe_autorefresh" in src, "hook must call maybe_autorefresh"
        assert "refresh_note" in src, "hook must append refresh_note"
    check("hook integration marker", c11)

    # 12) Modulkohärenz (callable + REFRESH_TTL_H)
    def c12():
        assert callable(mr.maybe_autorefresh), "maybe_autorefresh must be callable"
        assert abs(mr.REFRESH_TTL_H - 6.0) < 1e-9, "REFRESH_TTL_H should be 6.0"
    check("module coherence (callable + REFRESH_TTL_H)", c12)

    # 13) korruptes Lock (nicht-numerisch) -> lock_ts=0, Spawn, kein Crash
    def c13():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        with open(lock, "w", encoding="utf-8") as fh:
            fh.write("not-a-number")
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Hintergrund" in note, "corrupt lock must be treated as 0 -> spawn, got %r" % note
        assert len(fake.calls) == 1, "corrupt lock must allow a new spawn"
    check("corrupt lock -> spawn", c13)

    # 14) leeres Lock (0 B) -> Spawn, kein Crash
    def c14():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        with open(lock, "w", encoding="utf-8") as fh:
            fh.write("")
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Hintergrund" in note, "empty lock must be treated as 0 -> spawn, got %r" % note
        assert len(fake.calls) == 1, "empty lock must allow a new spawn"
    check("empty lock -> spawn", c14)

    # 15) 0-Byte-Matrix (stale mtime) -> Alter kommt aus mtime, Spawn
    def c15():
        reset()
        with open(matrix, "w", encoding="utf-8") as fh:
            fh.write("")
        set_mtime(matrix, now - 7 * 3600)
        note = mr.maybe_autorefresh(age_h=None)
        assert note is not None and "Hintergrund" in note, "stale 0-byte matrix must spawn"
    check("0-byte matrix -> spawn", c15)

    # 16) defekte Matrix (ungueltiges JSON, stale mtime) -> Spawn, Inhalt blockiert nicht
    def c16():
        reset()
        with open(matrix, "w", encoding="utf-8") as fh:
            fh.write("{broken json !!")
        set_mtime(matrix, now - 7 * 3600)
        note = mr.maybe_autorefresh(age_h=None)
        assert note is not None and "Hintergrund" in note, "malformed matrix must not block spawn"
    check("malformed matrix -> spawn", c16)

    # 17) TTL-Grenze: age == REFRESH_TTL_H -> kein Spawn; age = TTL+eps -> Spawn
    def c17():
        reset()
        set_mtime(matrix, now - 6 * 3600)
        assert mr.maybe_autorefresh(age_h=6.0) is None, "age == TTL must not spawn"
        assert len(fake.calls) == 0, "no spawn at exactly TTL"
        note = mr.maybe_autorefresh(age_h=6.0 + 0.001)
        assert note is not None and "Hintergrund" in note, "age just above TTL must spawn"
    check("TTL boundary (== / +eps)", c17)

    # 18) Popen-Vertrag: [python, PROBE], Detach-Flags, DEVNULL, close_fds, stdout-Redirect
    def c18():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        mr.maybe_autorefresh(age_h=7.0)
        args, kw = fake.calls[-1]
        assert args[0] and args[1] == mr.PROBE, "Popen must target [python, PROBE]"
        if os.name == "nt":
            wanted = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            assert (kw.get("creationflags", 0) & wanted) == wanted, "detach flags missing on Windows"
        assert kw.get("stdin") == subprocess.DEVNULL, "stdin must be DEVNULL"
        assert kw.get("close_fds") is True, "close_fds must be True"
        assert kw.get("stdout") is not None, "stdout must be redirected to the probe log"
    check("Popen contract (flags/stdin/close_fds/stdout)", c18)

    # 19) Doppel-Trigger innerhalb des Lock-Fensters -> exakt 1 Spawn gesamt
    def c19():
        reset()
        set_mtime(matrix, now - 7 * 3600)
        n1 = mr.maybe_autorefresh(age_h=7.0)
        n2 = mr.maybe_autorefresh(age_h=7.0)
        assert n1 is not None and n2 is not None, "both calls must return a note"
        assert len(fake.calls) == 1, "double trigger must spawn exactly once, got %d" % len(fake.calls)
    check("double trigger -> 1 spawn", c19)

    # 20) fehlender Probe-Pfad -> Spawn wird trotzdem protokolliert, kein Crash
    def c20():
        reset()
        if os.path.exists(probe):
            os.remove(probe)
        set_mtime(matrix, now - 7 * 3600)
        note = mr.maybe_autorefresh(age_h=7.0)
        assert note is not None and "Hintergrund" in note, "missing probe target must not block spawn"
        assert len(fake.calls) == 1, "missing probe target must still record the spawn"
    check("missing probe target -> spawn recorded", c20)

    passed = sum(1 for _n, ok, _m in results if ok)
    total = len(results)
    print("=" * 60)
    for name, ok, msg in results:
        line = "[%s] %s" % ("PASS" if ok else "FAIL", name)
        if msg and not ok:
            line += "  " + msg
        print(line)
    print("=" * 60)
    shutil.rmtree(tmp, ignore_errors=True)
    if passed == total:
        print("SELFTEST: ALL PASS (%d/%d)" % (passed, total))
        return 0
    print("SELFTEST: %d/%d PASS" % (passed, total))
    return 1


def tempfile_dir():
    import tempfile
    return tempfile.mkdtemp(prefix="mr-selftest-")


if __name__ == "__main__":
    sys.exit(main())
