#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""threshold-calibration.py - empirical check of the local/internet threshold.

Read-only: imports the skill-router, agent-router and project-router and
reports which mode each would choose at T in {0.55, 0.85} (plus a 0.90
probe in agent mode). It writes NO router files and ALWAYS exits 0 (a
calibration report must never block a chat, even on an error).

Modes:
  default    skill-router grid 0.55/0.85 over the task corpus
             (agent-router column reported at a fixed 0.85 for context)
  --agent    agent-router grid 0.55/0.85 (+ 0.90 probe) over the task
             corpus - the per-router calibration of MIN_LOCAL_SCORE
  --mcp      mcp-router grid 0.55/0.85 (+ 0.90 probe) over the task
             corpus - the per-router calibration of mcp-router.MIN_LOCAL_SCORE
  --project  project-router intent-coverage check (INFO ONLY, no gate)

Gate summary lines (decide the threshold):
  skill:   RESULT: CALIBRATED local_skill_085=<n> gap_delta_055_085=<m> alias_stays_local=<ok|fail>
  agent:   RESULT: CALIBRATED-AGENT local_085=<n> gap_delta_055_085=<m> alias_stays_local=<ok|fail>
  mcp:     RESULT: CALIBRATED-MCP local_085=<n> gap_delta_055_085=<m> alias_stays_local=<ok|fail>
  project: RESULT: PROJECT-COVERAGE tasks_with_intent=<k>/<total> (info only, no gate)

Metrics (skill, agent and mcp):
  - local_085         tasks covered (not a gap) at 0.85
  - gap_delta_055_085 tasks that flip local->gap between 0.55 and 0.85
  - alias_stays_local "ok" iff no alias_domain task is a gap at 0.85

Usage:
  python threshold-calibration.py --corpus <path.json>
  python threshold-calibration.py --corpus <agent-corpus.json> --agent
  python threshold-calibration.py --corpus <mcp-corpus.json> --mcp
  python threshold-calibration.py --corpus <path.json> --project
"""
import argparse
import io
import json
import os
import sys
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CORPUS = os.path.join(HERE, "threshold-corpus.json")


def load(path, alias):
    return SourceFileLoader(alias, path).load_module()


def load_corpus(path):
    with io.open(path, "r", encoding="utf-8-sig") as fh:
        data = json.load(fh)
    items = data.get("tasks") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("corpus must be a list of tasks (or {'tasks': [...]})")
    return items


def iter_tasks(corpus):
    """Yield (task, alias_domain, note) for every corpus item."""
    for item in corpus:
        if isinstance(item, dict):
            task = str(item.get("task", "")).strip()
            alias_dom = bool(item.get("alias_domain"))
            note = str(item.get("note", ""))
        else:
            task, alias_dom, note = str(item).strip(), False, ""
        if task:
            yield task, alias_dom, note


def skill_gap_at(skill, task, scat, sdocs, sidf, splugins, smcps, threshold):
    """Return (is_gap, top_skill_conf) at the given min_conf threshold."""
    picks = skill.recommend(task, scat, sdocs, sidf, min_conf=threshold)
    plugins = skill.recommend_plugins(task, splugins)
    mcps = skill.recommend_mcp(task, smcps)
    unc = skill.uncovered_system(task, picks, plugins, mcps, scat)
    gap = ((not picks and not plugins and not mcps and skill.is_task_like(task))
           or bool(unc))
    top = picks[0][1] if picks else 0.0
    return gap, top


def skill_calibration(corpus_path):
    """Original skill-router grid (0.55/0.85) with an agent@0.85 context
    column. Behaviour byte-comparable with the pre-extension script."""
    try:
        corpus = load_corpus(corpus_path)
    except Exception as exc:
        print("RESULT: FAILED load-corpus (%s)" % exc)
        return 0

    try:
        skill = load(os.path.join(HERE, "skill-router.py"), "sr_calib")
        agent = load(os.path.join(HERE, "agent-router.py"), "ar_calib")
    except Exception as exc:
        print("RESULT: FAILED load-routers (%s)" % exc)
        return 0

    scat = skill.load_catalog()
    sdocs, sidf = skill.build_index(scat)
    splugins = skill.load_plugins(scat)
    smcps = skill.load_mcp()
    acat = agent.load_catalog()
    adocs, aidf = agent.build_index(acat)

    saved_agent = agent.MIN_LOCAL_SCORE
    rows = []
    local_085 = 0
    gap_delta = 0
    alias_fail = 0
    try:
        for task, alias_dom, note in iter_tasks(corpus):
            gap_55, _top55 = skill_gap_at(skill, task, scat, sdocs, sidf,
                                          splugins, smcps, 0.55)
            gap_85, top85 = skill_gap_at(skill, task, scat, sdocs, sidf,
                                         splugins, smcps, 0.85)

            agent.MIN_LOCAL_SCORE = 0.85
            _picks_a, mode_a, _best_a = agent.decide(task, acat, adocs, aidf)

            if not gap_85:
                local_085 += 1
            if (not gap_55) and gap_85:
                gap_delta += 1
            if alias_dom and gap_85:
                alias_fail += 1

            rows.append({
                "task": task, "note": note, "alias_domain": alias_dom,
                "top_conf_085": round(top85, 3),
                "skill_055": "gap" if gap_55 else "local",
                "skill_085": "gap" if gap_85 else "local",
                "gap_085": gap_85,
                "agent_085": mode_a,
            })
    finally:
        agent.MIN_LOCAL_SCORE = saved_agent

    header = "%-36s | %5s | %-6s | %-6s | %-6s | %-9s" % (
        "task", "top", "sk@0.55", "sk@0.85", "gap@0.85", "agent@0.85")
    print(header)
    print("-" * 82)
    for r in rows:
        label = r["task"][:34] + ".." if len(r["task"]) > 36 else r["task"]
        print("%-36s | %5.2f | %-6s | %-6s | %-6s | %-9s" % (
            label, r["top_conf_085"], r["skill_055"], r["skill_085"],
            ("YES" if r["gap_085"] else "no"), r["agent_085"]))
    print("-" * 82)
    alias_state = "fail" if alias_fail else "ok"
    print("RESULT: CALIBRATED local_skill_085=%d gap_delta_055_085=%d "
          "alias_stays_local=%s" % (local_085, gap_delta, alias_state))
    if gap_delta:
        print("Flips local->gap 0.55->0.85:")
        for r in rows:
            if r["skill_055"] == "local" and r["gap_085"]:
                tail = (" [" + r["note"] + "]") if r["note"] else ""
                print("  - %s (top %s)%s" % (r["task"], r["top_conf_085"], tail))
    if alias_fail:
        print("alias_domain tasks that became gaps at 0.85 (gate FAIL):")
        for r in rows:
            if r["alias_domain"] and r["gap_085"]:
                print("  - %s" % r["task"])
    return 0


def agent_calibration(corpus_path):
    """Per-router calibration of agent-router.MIN_LOCAL_SCORE: grid
    0.55 / 0.85 plus a 0.90 probe (informational, not a gate)."""
    try:
        corpus = load_corpus(corpus_path)
    except Exception as exc:
        print("RESULT: FAILED load-corpus (%s)" % exc)
        return 0

    try:
        agent = load(os.path.join(HERE, "agent-router.py"), "ar_agent_calib")
    except Exception as exc:
        print("RESULT: FAILED load-routers (%s)" % exc)
        return 0

    acat = agent.load_catalog()
    adocs, aidf = agent.build_index(acat)

    saved_agent = agent.MIN_LOCAL_SCORE
    rows = []
    local_085 = 0
    gap_delta = 0
    alias_fail = 0
    try:
        for task, alias_dom, note in iter_tasks(corpus):
            states = {}
            for t in (0.55, 0.85, 0.90):
                agent.MIN_LOCAL_SCORE = t
                picks, mode, best_raw = agent.decide(task, acat, adocs, aidf)
                gap = (mode == "internet")
                top = picks[0][1] if picks else best_raw[1]
                states[t] = {"gap": gap, "top": round(top, 3), "mode": mode}

            if not states[0.85]["gap"]:
                local_085 += 1
            if (not states[0.55]["gap"]) and states[0.85]["gap"]:
                gap_delta += 1
            if alias_dom and states[0.85]["gap"]:
                alias_fail += 1

            rows.append({
                "task": task, "note": note, "alias_domain": alias_dom,
                "top_conf_085": states[0.85]["top"],
                "agent_055": "gap" if states[0.55]["gap"] else "local",
                "agent_085": "gap" if states[0.85]["gap"] else "local",
                "agent_090": "gap" if states[0.90]["gap"] else "local",
                "gap_085": states[0.85]["gap"],
            })
    finally:
        agent.MIN_LOCAL_SCORE = saved_agent

    header = "%-36s | %5s | %-6s | %-6s | %-6s | %-6s" % (
        "task", "top", "ag@0.55", "ag@0.85", "ag@0.90", "gap@0.85")
    print(header)
    print("-" * 82)
    for r in rows:
        label = r["task"][:34] + ".." if len(r["task"]) > 36 else r["task"]
        print("%-36s | %5.2f | %-6s | %-6s | %-6s | %-6s" % (
            label, r["top_conf_085"], r["agent_055"], r["agent_085"],
            r["agent_090"], ("YES" if r["gap_085"] else "no")))
    print("-" * 82)
    alias_state = "fail" if alias_fail else "ok"
    print("RESULT: CALIBRATED-AGENT local_085=%d gap_delta_055_085=%d "
          "alias_stays_local=%s" % (local_085, gap_delta, alias_state))
    if gap_delta:
        print("Flips local->gap 0.55->0.85:")
        for r in rows:
            if r["agent_055"] == "local" and r["gap_085"]:
                tail = (" [" + r["note"] + "]") if r["note"] else ""
                print("  - %s (top %s)%s" % (r["task"], r["top_conf_085"], tail))
    if alias_fail:
        print("alias_domain tasks that became gaps at 0.85 (gate FAIL):")
        for r in rows:
            if r["alias_domain"] and r["gap_085"]:
                print("  - %s" % r["task"])
    return 0


def mcp_calibration(corpus_path):
    """Per-router calibration of mcp-router.MIN_LOCAL_SCORE: grid
    0.55 / 0.85 plus a 0.90 probe (informational, not a gate). Curated
    MCP_RULE hits and exact server names are alias-bypass and stay local
    at any threshold."""
    try:
        corpus = load_corpus(corpus_path)
    except Exception as exc:
        print("RESULT: FAILED load-corpus (%s)" % exc)
        return 0

    try:
        mcp = load(os.path.join(HERE, "mcp-router.py"), "mr_mcp_calib")
    except Exception as exc:
        print("RESULT: FAILED load-routers (%s)" % exc)
        return 0

    mcat = mcp.load_catalog()
    mdocs, midf = mcp.build_index(mcat)

    saved_mcp = mcp.MIN_LOCAL_SCORE
    rows = []
    local_085 = 0
    gap_delta = 0
    alias_fail = 0
    try:
        for task, alias_dom, note in iter_tasks(corpus):
            states = {}
            for t in (0.55, 0.85, 0.90):
                mcp.MIN_LOCAL_SCORE = t
                picks, mode, best_raw = mcp.decide(task, mcat, mdocs, midf)
                gap = (mode == "internet")
                top = picks[0][1] if picks else (
                    best_raw[1] if best_raw and best_raw[0] else 0.0)
                states[t] = {"gap": gap, "top": round(top, 3), "mode": mode}

            if not states[0.85]["gap"]:
                local_085 += 1
            if (not states[0.55]["gap"]) and states[0.85]["gap"]:
                gap_delta += 1
            if alias_dom and states[0.85]["gap"]:
                alias_fail += 1

            rows.append({
                "task": task, "note": note, "alias_domain": alias_dom,
                "top_conf_085": states[0.85]["top"],
                "mcp_055": "gap" if states[0.55]["gap"] else "local",
                "mcp_085": "gap" if states[0.85]["gap"] else "local",
                "mcp_090": "gap" if states[0.90]["gap"] else "local",
                "gap_085": states[0.85]["gap"],
            })
    finally:
        mcp.MIN_LOCAL_SCORE = saved_mcp

    header = "%-36s | %5s | %-6s | %-6s | %-6s | %-6s" % (
        "task", "top", "mcp@0.55", "mcp@0.85", "mcp@0.90", "gap@0.85")
    print(header)
    print("-" * 82)
    for r in rows:
        label = r["task"][:34] + ".." if len(r["task"]) > 36 else r["task"]
        print("%-36s | %5.2f | %-6s | %-6s | %-6s | %-6s" % (
            label, r["top_conf_085"], r["mcp_055"], r["mcp_085"],
            r["mcp_090"], ("YES" if r["gap_085"] else "no")))
    print("-" * 82)
    alias_state = "fail" if alias_fail else "ok"
    print("RESULT: CALIBRATED-MCP local_085=%d gap_delta_055_085=%d "
          "alias_stays_local=%s" % (local_085, gap_delta, alias_state))
    if gap_delta:
        print("Flips local->gap 0.55->0.85:")
        for r in rows:
            if r["mcp_055"] == "local" and r["gap_085"]:
                tail = (" [" + r["note"] + "]") if r["note"] else ""
                print("  - %s (top %s)%s" % (r["task"], r["top_conf_085"], tail))
    if alias_fail:
        print("alias_domain tasks that became gaps at 0.85 (gate FAIL):")
        for r in rows:
            if r["alias_domain"] and r["gap_085"]:
                print("  - %s" % r["task"])
    return 0


def project_coverage(corpus_path):
    """INFO ONLY: which project-router intents fire per corpus task.
    No threshold, no gate - documents intent coverage for the record."""
    try:
        corpus = load_corpus(corpus_path)
    except Exception as exc:
        print("RESULT: FAILED load-corpus (%s)" % exc)
        return 0

    try:
        project = load(os.path.join(HERE, "project-router.py"), "pr_calib")
    except Exception as exc:
        print("RESULT: FAILED load-routers (%s)" % exc)
        return 0

    total = 0
    with_intent = 0
    print("%-36s | %s" % ("task", "intents"))
    print("-" * 82)
    for task, _alias_dom, note in iter_tasks(corpus):
        total += 1
        scored = project.route(task)
        if scored:
            with_intent += 1
            fired = ", ".join("%s (%.0f%%)" % (i, c * 100) for i, c in scored[:3])
        else:
            fired = "-"
        tail = (" [" + note + "]") if note else ""
        label = task[:34] + ".." if len(task) > 36 else task
        print("%-36s | %-28s%s" % (label, fired[:26], tail))
    print("-" * 82)
    print("RESULT: PROJECT-COVERAGE tasks_with_intent=%d/%d (info only)" %
          (with_intent, total))
    return 0


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default=DEFAULT_CORPUS)
    parser.add_argument("--agent", action="store_true",
                        help="agent-router grid mode (0.55/0.85 + 0.90 probe)")
    parser.add_argument("--mcp", action="store_true",
                        help="mcp-router grid mode (0.55/0.85 + 0.90 probe)")
    parser.add_argument("--project", action="store_true",
                        help="project-router intent-coverage check (info only)")
    args = parser.parse_args(argv)

    if args.project:
        return project_coverage(args.corpus)
    if args.agent:
        return agent_calibration(args.corpus)
    if args.mcp:
        return mcp_calibration(args.corpus)
    return skill_calibration(args.corpus)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:
        print("RESULT: FAILED %s" % repr(exc))
        sys.exit(0)
