# -*- coding: utf-8 -*-
"""subagent-route.py - gibt Sub-Agenten das Routing automatisch mit.

Hook-Event: SubagentStart (matcher worker|verifier|explore).
Ausgabe: strukturiertes JSON mit hookSpecificOutput.additionalContext.
Immer Exit 0; bei jedem Fehler wird eine generische Policy ausgegeben.
"""
import io
import json
import os
import sys
from importlib.machinery import SourceFileLoader

TOOLS = os.path.join(os.path.expanduser("~"), ".minimax", "tools")
ROUTER = os.path.join(TOOLS, "skill-router.py")

POLICY = (
    "Routing policy for this sub-agent session: before your first substantive action run "
    "`python " + ROUTER.replace("\\", "\\\\") + " --task \"<your assignment>\"` and follow its output. "
    "Load the named skill(s) with the `skill` tool using the exact names. If it names a plugin or an "
    "MCP server, use it: tool_search(\"mcp__<server>\") loads the tool schemas, mcp_invoke calls the "
    "tool. If nothing matches, report the gap to the parent session in the format "
    "\"## Faehigkeits-Luecke\" with a short capability gap description; do not improvise a substitute. "
    "Never install, enable or disable anything yourself."
)


def read_payload():
    try:
        raw = sys.stdin.buffer.read()
    except Exception:
        return {}
    if not raw:
        return {}
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        return {}
    text = text.strip()
    i = text.find("{")
    if i < 0:
        return {}
    try:
        obj = json.loads(text[i:])
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


def build_context(payload):
    sid = payload.get("session_id") or payload.get("sessionId") or "-"
    agent = payload.get("agent_type") or payload.get("agentType") or "subagent"
    parts = ["Agent type: " + str(agent) + ".", POLICY]
    try:
        router = SourceFileLoader("skill_router_sub", ROUTER).load_module()
        route = router.last_route(sid)
    except Exception:
        route = None
    if route:
        bits = []
        if route.get("skills"):
            bits.append("skills " + ", ".join(route["skills"][:4]))
        if route.get("plugins"):
            bits.append("plugins " + ", ".join(route["plugins"][:3]))
        if route.get("mcp"):
            bits.append("MCP " + ", ".join(route["mcp"][:3]))
        if bits:
            parts.append("The parent task routed to: " + "; ".join(bits) + ".")
    return " ".join(parts)


def main():
    payload = read_payload()
    context = build_context(payload)
    sys.stdout.write(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "SubagentStart",
            "additionalContext": context,
        }
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        try:
            sys.stdout.write(json.dumps({
                "hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": POLICY}
            }, ensure_ascii=False))
        except Exception:
            pass
        sys.exit(0)
