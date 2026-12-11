#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""model-attribution.py - zeigt, welches Modell eine Antwort WIRKLICH generiert hat.

Warum: Bei einem Router (FreeLLMAPI "auto") kennt das Modell seinen eigenen Namen
nicht. Es raet dann ("Bearbeitet mit MiniMax M3") und liegt falsch. Die Wahrheit
steht an zwei Stellen, die dieses Skript ausliest:

  1. MiniMax Code Session: messages.jsonl, letzte assistant-Nachricht,
     Feld "responseModel" (und "model"/"provider").
  2. FreeLLMAPI Router-DB: freeapi.db, Tabelle requests, Zeilen mit
     client_user_agent='MiniMaxCode' -> model_id + platform.

Benutzung:
  python model-attribution.py                     # neueste Session, kurze Zeile
  python model-attribution.py --long              # mit Provider/Plattform/Zeit
  python model-attribution.py --json              # strukturiert
  python model-attribution.py --session mvs_xxx   # bestimmte Session
  python model-attribution.py --verify "agnes-2.5-flash"
                                                  # Behauptung pruefen (Exit 1 bei Abweichung)
"""
import argparse
import json
import re
import os
import sqlite3
import sys
from datetime import datetime, timezone

SESSIONS_ROOT = r"C:\Users\Marius\.minimax\v2\sessions"
DB_PATH = r"C:\Users\Marius\AppData\Roaming\FreeLLMAPI\freeapi.db"
ROUTER_UA = "MiniMaxCode"


def log(*a):
    print(*a, file=sys.stderr)



ATTR_RE = re.compile(r"Bearbeitet\s+mit\s+(.+?)\s*$", re.IGNORECASE)


def message_text(msg):
    parts = []
    c = msg.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        for item in c:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text") or "")
    return "\n".join(parts)


def claimed_model(msg):
    """Sucht die letzte 'Bearbeitet mit ...'-Zeile im Text einer Nachricht."""
    text = message_text(msg)
    claim = None
    for line in text.splitlines():
        m = ATTR_RE.search(line.strip())
        if m:
            claim = m.group(1).strip().strip(".。").strip()
    return claim


def last_claim_in_transcript(session_dir):
    """Letzte Nachricht MIT Attributionszeile (nicht nur die letzte Nachricht)."""
    path = os.path.join(session_dir, "messages.jsonl")
    found = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            msg = rec.get("message") or {}
            if msg.get("role") != "assistant":
                continue
            claim = claimed_model(msg)
            if claim:
                found = (claim, msg)
    return found


def normalise(name):
    if not name:
        return ""
    name = name.strip()
    for sep in (" \u00b7 ", " (", " - ", ";", ","):
        if sep in name:
            name = name.split(sep)[0].strip()
    return name.lower()


def iso_local(ts_ms):
    if not ts_ms:
        return None
    try:
        return datetime.fromtimestamp(ts_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def utc_to_local(s):
    if not s:
        return None
    try:
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return s


def iter_session_dirs():
    for root, dirs, files in os.walk(SESSIONS_ROOT):
        for d in dirs:
            if "-session_" in d:
                p = os.path.join(root, d)
                mp = os.path.join(p, "messages.jsonl")
                if os.path.exists(mp):
                    yield p, os.path.getmtime(mp)


def resolve_session(session):
    if session:
        if os.path.isdir(session):
            return session
        for p, _ in iter_session_dirs():
            man = os.path.join(p, "manifest.json")
            sid = None
            if os.path.exists(man):
                try:
                    sid = json.load(open(man, encoding="utf-8")).get("sessionId")
                except Exception:
                    sid = None
            if sid == session or os.path.basename(p).endswith("_" + session) or session in p:
                return p
        return None
    best = max(iter_session_dirs(), key=lambda t: t[1], default=None)
    return best[0] if best else None


def last_assistant(session_dir):
    path = os.path.join(session_dir, "messages.jsonl")
    last = None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            msg = rec.get("message") or {}
            if msg.get("role") == "assistant":
                last = msg
    return last


def router_evidence(want_model=None, ts_ms=None):
    """Liest den Router-Request, der zu dieser Nachricht gehoert (Zeitfenster + Modell)."""
    if not os.path.exists(DB_PATH):
        return {"available": False, "reason": "freeapi.db not found"}
    try:
        con = sqlite3.connect("file:" + DB_PATH + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        if ts_ms:
            utc = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
            lo = (utc.timestamp() - 180)
            hi = (utc.timestamp() + 180)
            lo_s = datetime.fromtimestamp(lo, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            hi_s = datetime.fromtimestamp(hi, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            rows = cur.execute(
                "select id, created_at, platform, model_id, status, input_tokens, output_tokens "
                "from requests where client_user_agent=? and created_at between ? and ? "
                "order by abs(strftime('%s', created_at) - ?) asc limit 12",
                (ROUTER_UA, lo_s, hi_s, utc.timestamp()),
            ).fetchall()
        else:
            rows = cur.execute(
                "select id, created_at, platform, model_id, status, input_tokens, output_tokens "
                "from requests where client_user_agent=? order by id desc limit 12",
                (ROUTER_UA,),
            ).fetchall()
        con.close()
    except Exception as exc:
        return {"available": False, "reason": str(exc)}
    if not rows:
        return {"available": False, "reason": "kein Router-Request im Zeitfenster"}
    recent = []
    for r in rows:
        row = dict(r)
        row["created_at_local"] = utc_to_local(row.get("created_at"))
        recent.append(row)
    out = {"available": True, "last": recent[0], "recent": recent[:8]}
    if want_model:
        match = None
        for row in recent:
            if row["model_id"] == want_model:
                match = row
                break
        out["match_for_model"] = match
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--long", action="store_true")
    ap.add_argument("--verify", default=None)
    ap.add_argument("--check-answer", action="store_true",
                    help="prueft die Attributionszeile IM Antworttext gegen responseModel")
    args = ap.parse_args()

    sdir = resolve_session(args.session)
    if not sdir:
        log("FEHLER: keine Session gefunden")
        return 2
    msg = last_assistant(sdir)
    if not msg:
        log("FEHLER: keine Assistant-Nachricht in " + sdir)
        return 2

    session_model = msg.get("model")
    provider = msg.get("provider")
    response_model = msg.get("responseModel")
    actual = response_model or session_model
    routed = bool(provider and "frellmapi" in str(provider).lower())
    evidence = router_evidence(actual if routed else None, msg.get("timestamp"))

    platform = None
    router_check = "n/a"
    if routed and evidence.get("available"):
        m = evidence.get("match_for_model")
        if m:
            platform = m.get("platform")
            router_check = "match (Request #" + str(m.get("id")) + ")"
        else:
            router_check = "Modell nicht in den letzten 6 Router-Requests"
    elif routed:
        router_check = "Router-DB nicht lesbar: " + str(evidence.get("reason"))

    if routed:
        line = "Bearbeitet mit " + str(actual) + " (FreeLLMAPI-Router, Alias " + str(session_model) + ")"
    elif session_model and str(session_model) != str(actual):
        line = "Bearbeitet mit " + str(session_model) + " (Upstream-Name der Antwort: " + str(actual) + ")"
    else:
        line = "Bearbeitet mit " + str(actual)
    if args.long:
        bits = []
        if routed:
            bits.append("FreeLLMAPI-Router auto")
            if platform:
                bits.append("Plattform " + str(platform))
            bits.append("DB-Abgleich: " + router_check)
        else:
            bits.append("Provider " + str(provider))
        ts = iso_local(msg.get("timestamp"))
        if ts:
            bits.append(ts)
        line = line + "  \u00b7  " + " \u00b7 ".join(bits)

    result = {
        "session_dir": sdir,
        "session_model": session_model,
        "provider": provider,
        "response_model": response_model,
        "actual_model": actual,
        "routed_by_frellmapi": routed,
        "platform": platform,
        "router_check": router_check,
        "timestamp": iso_local(msg.get("timestamp")),
        "usage": msg.get("usage"),
        "line": line,
        "router": evidence,
    }

    if args.check_answer:
        found = last_claim_in_transcript(sdir)
        if not found:
            if args.json:
                print(json.dumps({"claimed": None, "actual": str(actual), "ok": False,
                                  "session_dir": sdir}, ensure_ascii=False, indent=2))
            else:
                print("MISSING: keine Antwort mit Zeile 'Bearbeitet mit ...' in dieser Session")
            return 1
        claim, cmsg = found
        wire = cmsg.get("responseModel") or cmsg.get("model")
        ok = normalise(claim) == normalise(wire) and bool(claim)
        if args.json:
            print(json.dumps({"claimed": claim, "actual": wire, "ok": ok,
                              "timestamp": iso_local(cmsg.get("timestamp")),
                              "session_dir": sdir}, ensure_ascii=False, indent=2))
        else:
            if ok:
                print("VERIFIED: Antwortzeile '" + claim + "' == responseModel '" + str(wire) + "'")
            else:
                print("MISMATCH: Antwortzeile '" + str(claim) + "' != responseModel '" + str(wire) + "'")
        return 0 if ok else 1

    if args.verify:
        claimed = args.verify.strip()
        ok = claimed.lower() == str(actual).lower()
        result["verify"] = {"claimed": claimed, "actual": actual, "ok": ok}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(("VERIFIED: " if ok else "MISMATCH: ") + "claimed=" + claimed + " actual=" + str(actual))
        return 0 if ok else 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
