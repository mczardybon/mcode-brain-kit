# -*- coding: utf-8 -*-
"""regex-check.py - verify a regular expression BEFORE embedding it in code.

This tool exists because generated Python regex strings are the #1 source of
recurring backslash/escaping bugs (e.g. `\\n` vs `\\n`, mangled escapes after
PowerShell + `.replace()` round-trips). Verify every pattern here first:

  compile  : does the pattern compile at all? (exact error + position)
  test     : does it behave on concrete sample strings? (match/groups/spans)
  audit    : heuristics for ambiguous escape syntax (the recurring bug class)
  selftest : built-in pass/fail catalog (no network, no writes)

All output strings are English (code language policy T16).

Usage:
  python regex-check.py compile --pattern "..." [--flags I M S X]
  python regex-check.py test --pattern "..." --sample "a" [--sample "b"]
                                [--mode search|match|fullmatch]
                                [--flags I M S X] [--expect-match 0|1]
  python regex-check.py audit --pattern "..." [--strict]
  python regex-check.py selftest

Add --json anywhere for machine-readable output. Exit codes:
  0 = success / no (blocking) finding
  1 = compile error, expectation mismatch, audit finding (with --strict), or bad usage
  2 = usage error
"""
import argparse
import json
import re
import sys

# Escapes that are valid in Python `re` (letters that follow a backslash and
# have meaning). Unknown `\X` after a backslash is the recurring bug source.
# Characters that may validly follow a backslash in Python `re`. Any other
# `\X` is the recurring silent-bug source (Python treats it as literal, or
# rejects it on 3.12+).
KNOWN_ESCAPES = set(
    "abfnrtv"          # ASCII control escapes
    "dDwWSbBAzZ"      # unicode/digit/word-boundary/anchor classes
    "0123456789"      # backreferences
    "xNuU"           # hex / unicode escapes
    ".\\()[]{}|?+^$-"  # escapable literal punctuation and metacharacters
)


def _flags_from(text):
    flags = 0
    for ch in (text or ""):
        m = {"I": re.I, "M": re.M, "S": re.S, "X": re.X}.get(ch)
        if m is None:
            raise ValueError("unknown flag letter: %r" % ch)
        flags |= m
    return flags


def cmd_compile(pattern, flags):
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        pos = getattr(exc, "position", None)
        return False, "COMPILE ERROR: %s (regex position %s)" % (exc.msg, pos)
    return True, "COMPILE OK; pattern length %d, groups=%d" % (len(pattern), rx.groups)


def _match_check(pattern, sample, mode, flags):
    rx = re.compile(pattern, flags)
    if mode == "fullmatch":
        m = rx.fullmatch(sample)
    elif mode == "match":
        m = rx.match(sample)
    else:
        m = rx.search(sample)
    if not m:
        return None
    groups = [g for g in m.groups() if g is not None]
    return {"match": m.group(0), "span": m.span(), "groups": groups}


def cmd_test(pattern, samples, mode, flags, expect_match):
    try:
        re.compile(pattern, flags)
    except re.error as exc:
        return False, "COMPILE ERROR: %s (regex position %s)" % (exc.msg, getattr(exc, "position", None)), []
    results = []
    for s in samples:
        try:
            r = _match_check(pattern, s, mode, flags)
        except re.error as exc:
            results.append({"sample": s, "error": "COMPILE ERROR: %s" % exc.msg, "match": None})
            continue
        entry = {"sample": s, "match": r is not None}
        if r:
            entry["groups"] = r["groups"]
            entry["span"] = r["span"]
        results.append(entry)
    if expect_match is not None:
        want = (expect_match == 1)
        for entry in results:
            if entry["match"] is not want:
                return False, "EXPECTATION MISMATCH on sample %r: got match=%s, expected match=%s" % (
                    entry["sample"], entry["match"], want), results
    return True, "TEST OK: %d sample(s), mode=%s" % (len(samples), mode), results


def cmd_audit(pattern, strict):
    """Heuristics for the recurring escape-ambiguity bug.

    Flags:
      unknown-escape      : a backslash followed by a letter that `re` does not
                            recognize (Python >=3.12 rejects these; earlier
                            versions silently treat `\\X` as literal backslash+X
                            -- the classic silent bug).
      doubled-backslash   : `\\\\` in the raw pattern that is followed by a
                            letter, which usually means the author double-escaped.
      newline-ambiguity   : a bare `\\n` that may mean newline OR literal backslash+n.
      empty-pattern       : empty pattern.
    """
    warnings = []
    if not pattern:
        warnings.append("empty-pattern: the pattern string is empty")
        return (len(warnings) == 0) if not strict else False, "AUDIT: 1 warning", warnings

    i = 0
    n = len(pattern)
    in_char_class = False
    while i < n:
        ch = pattern[i]
        if ch == "\\":
            nxt = pattern[i + 1] if i + 1 < n else ""
            if nxt == "":
                warnings.append("trailing-backslash: pattern ends with a lone backslash")
                break
            if nxt == "\\":
                # doubled backslash; check whether a letter follows -> likely double-escape bug
                after = pattern[i + 2] if i + 2 < n else ""
                if after.isalpha():
                    warnings.append(
                        "doubled-backslash: at index %d, '\\\\\\\\' followed by '%s' looks like an "
                        "over-escaped sequence; did you mean a single backslash?" % (i, after))
                i += 2
                continue
            if nxt in KNOWN_ESCAPES:
                i += 2
                continue
            if nxt.isdigit():
                i += 2
                continue
            # unknown escape -> the recurring silent bug
            warnings.append(
                "unknown-escape: '\\%s' at index %d is not a recognized re escape; "
                "Python treats it as literal backslash+char (or rejects it). "
                "Use \\\\<char> for a literal, or the intended escape." % (nxt, i))
            i += 2
            continue
        if ch == "[":
            in_char_class = True
        elif ch == "]":
            in_char_class = False
        i += 1

    # newline ambiguity: a `\n` that is not inside the doubled case
    if "\\n" in pattern:
        # count bare `\n` occurrences that are a single backslash + n
        j = 0
        bare_n = 0
        while j < n:
            if pattern[j] == "\\" and j + 1 < n and pattern[j + 1] == "n" and pattern[j - 1:j] != "\\":
                bare_n += 1
                j += 2
                continue
            j += 1
        if bare_n:
            warnings.append(
                "newline-ambiguity: %d occurrence(s) of '\\n'; confirm you mean newline, "
                "not a literal backslash+n (use '\\\\n' for a literal)." % bare_n)

    ok = len(warnings) == 0
    return ok, ("AUDIT: OK" if ok else "AUDIT: %d warning(s)" % len(warnings)), warnings


def _selftest_cases():
    # (name, callable, expected_ok, expected_substring_in_msg)
    cases = []

    def good_compile():
        ok, msg = cmd_compile(r"\b\d{4}-\d{2}-\d{2}\b", 0)
        assert ok, msg
    cases.append(("good compile", good_compile, True))

    def bad_compile():
        ok, msg = cmd_compile(r"(\d+[0-9]*", 0)
        assert not ok and "COMPILE ERROR" in msg, msg
    cases.append(("bad compile detected", bad_compile, True))

    def test_ok():
        ok, msg, res = cmd_test(r"(?P<y>\d{4})", ["2026-01-02"], "search", 0, 1)
        assert ok and res[0]["match"] and res[0]["groups"] == ["2026"], msg
    cases.append(("test expect-match=1", test_ok, True))

    def test_mismatch():
        ok, msg, _res = cmd_test(r"^abc$", ["abc"], "fullmatch", 0, 0)
        assert not ok and "MISMATCH" in msg, msg
    cases.append(("test expect-mismatch detected", test_mismatch, True))

    def audit_unknown_escape():
        ok, msg, warns = cmd_audit(r"\q bad", False)
        assert not ok and any("unknown-escape" in w for w in warns), msg
    cases.append(("audit unknown escape flagged", audit_unknown_escape, True))

    def audit_doubled_backslash():
        ok, msg, warns = cmd_audit(r"a\\\\nb", False)  # raw: a \\ n b  -> doubled
        assert not ok and any("doubled-backslash" in w for w in warns), msg
    cases.append(("audit doubled-backslash flagged", audit_doubled_backslash, True))

    def audit_clean():
        ok, msg, warns = cmd_audit(r"\d{4}-\d{2}-\d{2}", False)
        assert ok and warns == [], msg
    cases.append(("audit clean pattern", audit_clean, True))

    results = []
    for name, fn, _exp in cases:
        try:
            fn()
            results.append((name, True, ""))
        except AssertionError as e:
            results.append((name, False, str(e)))
        except Exception as e:
            results.append((name, False, "UNEXPECTED %r" % e))
    passed = sum(1 for _n, ok, _m in results if ok)
    for name, ok, msg in results:
        line = "[%s] %s" % ("PASS" if ok else "FAIL", name)
        if msg and not ok:
            line += "  " + msg
        print(line)
    print("=" * 60)
    if passed == len(results):
        print("SELFTEST: ALL PASS (%d/%d)" % (passed, len(results)))
        return 0
    print("SELFTEST: %d/%d PASS" % (passed, len(results)))
    return 1


def main(argv):
    parser = argparse.ArgumentParser(prog="regex-check.py", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["compile", "test", "audit", "selftest"])
    parser.add_argument("--pattern", default="")
    parser.add_argument("--flags", default="", help="any of I M S X")
    parser.add_argument("--sample", action="append", default=[], help="repeatable sample string")
    parser.add_argument("--mode", default="search", choices=["search", "match", "fullmatch"])
    parser.add_argument("--expect-match", default=None, choices=["0", "1"])
    parser.add_argument("--strict", action="store_true", help="audit: exit 1 on any warning")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    flags = _flags_from(args.flags)

    if args.command == "selftest":
        return _selftest_cases()

    if args.command == "compile":
        ok, msg = cmd_compile(args.pattern, flags)
        payload = {"command": "compile", "pattern": args.pattern, "ok": ok, "message": msg}
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(msg)
        return 0 if ok else 1

    if args.command == "test":
        if not args.sample:
            print("test requires at least one --sample", file=sys.stderr)
            return 2
        expect = None if args.expect_match is None else int(args.expect_match)
        ok, msg, results = cmd_test(args.pattern, args.sample, args.mode, flags, expect)
        if args.as_json:
            print(json.dumps({"command": "test", "ok": ok, "message": msg, "results": results},
                             ensure_ascii=False, indent=1))
        else:
            for r in results:
                if "error" in r:
                    print("sample %r -> ERROR: %s" % (r["sample"], r["error"]))
                elif r["match"]:
                    print("sample %r -> MATCH span=%s groups=%s" % (r["sample"], r["span"], r["groups"]))
                else:
                    print("sample %r -> no match" % (r["sample"]))
            print(msg)
        return 0 if ok else 1

    if args.command == "audit":
        ok, msg, warns = cmd_audit(args.pattern, args.strict)
        if args.as_json:
            print(json.dumps({"command": "audit", "ok": ok, "message": msg, "warnings": warns},
                             ensure_ascii=False, indent=1))
        else:
            if warns:
                for w in warns:
                    print("WARN: " + w)
            print(msg)
        if args.strict and not ok:
            return 1
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
