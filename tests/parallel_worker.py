#!/usr/bin/env python3
"""Parallel writer for the lock stress test (permanent test fixture).

Writes one record per round through the documented path (acquire -> record ->
index -> release) and logs every round as JSON. If a release is blocked, the
validator output is captured and the worker stops: a blocked release means the
brain became invalid, which the test must see as a defect, not as a retry.
"""

import json
import subprocess
import sys
import time
from pathlib import Path

import yaml

brain = Path(sys.argv[1])
session = sys.argv[2]
rounds = int(sys.argv[3])
log_path = Path(sys.argv[4])

lock = brain / "tools" / "brain-lock.py"
validator = brain / "tools" / "brain-validate.py"
index_path = brain / "index.yaml"
log = open(log_path, "a", encoding="utf-8")


def emit(entry: dict) -> None:
    entry["session"] = session
    entry["ts"] = int(time.time() * 1000)
    log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    log.flush()


def validate_snapshot() -> str:
    done = subprocess.run([sys.executable, str(validator), "--brain-root", str(brain),
                           "--lock-session", session], capture_output=True, text=True)
    issues = [line.strip() for line in (done.stdout or "").splitlines() if line.startswith("  - ")]
    return " | ".join(issues[:3])


blocked = False
for i in range(rounds):
    acquired = False
    for attempt in range(240):
        done = subprocess.run([sys.executable, str(lock), "--brain-root", str(brain),
                               "acquire", "--session", session, "--task", "parallel"],
                              capture_output=True, text=True)
        if done.returncode == 0:
            acquired = True
            break
        time.sleep(0.02 + 0.01 * (attempt % 8))
    if not acquired:
        emit({"round": i, "event": "acquire_timeout"})
        blocked = True
        break

    ident = "knowledge-par-" + session + "-" + str(i)
    relative = "knowledge/parallel/" + session + "-" + str(i) + ".yaml"
    target = brain / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "---\n"
        "id: " + ident + "\n"
        "type: concept\n"
        'title: "Parallel ' + session + " " + str(i) + '"\n'
        'summary: "Schreibtest der Sperre."\n'
        "status: active\n"
        'updated_at: "2026-12-12T10:00:00+01:00"\n'
        "sources: [source-wp15-systemfix]\n"
        "related: []\n"
        "tags: [parallel, " + session + "]\n"
        "privacy: private\n"
        "claims:\n"
        '  - text: "Schreibtest."\n'
        "    confidence: low\n"
        "    evidence: [source-wp15-systemfix]\n"
        "    locators:\n"
        "      - evidence: source-wp15-systemfix\n"
        '        locator: "chat:wp15-systemfix"\n',
        encoding="utf-8")

    index = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
    index.setdefault("knowledge", []).append({
        "id": ident,
        "path": relative,
        "title": "Parallel " + session + " " + str(i),
        "summary": "Schreibtest der Sperre.",
    })
    temp = index_path.with_suffix(".tmp")
    temp.write_text(yaml.safe_dump(index, allow_unicode=True, sort_keys=False),
                    encoding="utf-8", newline="")
    temp.replace(index_path)

    released = subprocess.run([sys.executable, str(lock), "--brain-root", str(brain),
                               "release", "--session", session], capture_output=True, text=True)
    if released.returncode != 0:
        emit({"round": i, "event": "release_blocked",
              "detail": (released.stdout or "").strip()[:400],
              "validator": validate_snapshot()})
        blocked = True
        break
    emit({"round": i, "event": "ok"})

log.close()
print("DONE " + session + " rounds=" + str(rounds) + (" blocked" if blocked else " ok"))
sys.exit(1 if blocked else 0)
