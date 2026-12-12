#!/usr/bin/env python3
"""Master test runner for the mcode-test-brain distribution package.

Runs all test modules T01-T14 and reports a summary.
Exit code: 0 if all tests pass, 1 if any test fails.
"""
import importlib
import json
import os
import sys
import time
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
ROOT_DIR = TEST_DIR.parent
TEMPLATE_DIR = ROOT_DIR / "brain-template"
TOOLS_DIR = ROOT_DIR / "tools"
GLOBAL_TOOLS = os.path.join(os.path.expanduser("~"), ".minimax", "tools")

# Make test modules importable as top-level modules
sys.path.insert(0, str(TEST_DIR))

RESULTS = []


def run_module(module_name: str) -> dict:
    """Import and run a single test module, return result dict."""
    result = {"module": module_name, "passed": 0, "failed": 0, "skipped": 0, "errors": []}
    try:
        module = importlib.import_module(module_name)
        passed, failed, skipped, errors = module.run(result)
        result["passed"] = passed
        result["failed"] = failed
        result["skipped"] = skipped
        result["errors"] = errors
    except Exception as exc:
        result["errors"].append(f"module import error: {type(exc).__name__}: {exc}")
        result["failed"] = 1
    return result


def main():
    print("=" * 60)
    print("mcode-test-brain | Master Test Runner")
    print("=" * 60)
    print(f"Root:       {ROOT_DIR}")
    print(f"Template:   {TEMPLATE_DIR}")
    print(f"Global:     {GLOBAL_TOOLS}")
    print()

    modules = [
        "test_template_integrity",
        "test_bootstrap",
        "test_lock_protocol",
        "test_search",
        "test_records",
        "test_hooks",
        "test_routers",
        "test_e2e_lifecycle",
        "test_recall",
        "test_core",
        "test_search_v2",
        "test_lifecycle",
        "test_provenance",
        "test_capture_guard",
        "test_lock_v2",
        "test_migration",
        "test_parallel",
        "test_old_brain",
        "test_git_status_clean",
        "test_core_refresh",
    ]

    total_passed = 0
    total_failed = 0
    total_skipped = 0
    start = time.time()

    for mod in modules:
        print(f"-- {mod} --")
        result = run_module(mod)
        RESULTS.append(result)
        for err in result["errors"]:
            print(f"  [ERROR] {err}")
        if result["failed"] == 0:
            print(f"  [PASS] {result['passed']} passed, {result['skipped']} skipped")
        else:
            print(f"  [FAIL] {result['passed']} passed, {result['failed']} failed, {result['skipped']} skipped")
        total_passed += result["passed"]
        total_failed += result["failed"]
        total_skipped += result["skipped"]
        print()

    elapsed = time.time() - start
    print("=" * 60)
    print(f"Result: {total_passed} passed, {total_failed} failed, {total_skipped} skipped in {elapsed:.1f}s")
    all_pass = total_failed == 0
    print(f"RESULT: {'PASS' if all_pass else 'FAIL'}")
    print("=" * 60)

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(ROOT_DIR),
        "summary": {
            "total_passed": total_passed,
            "total_failed": total_failed,
            "total_skipped": total_skipped,
            "result": "PASS" if all_pass else "FAIL",
        },
        "modules": RESULTS,
    }
    report_path = ROOT_DIR / "test_results.json"
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
    print(f"Report: {report_path}")

    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
