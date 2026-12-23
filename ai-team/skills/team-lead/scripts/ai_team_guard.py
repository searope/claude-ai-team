#!/usr/bin/env python3
"""PreToolUse hook for the agents of the AI team pipeline.

Registered once, in the plugin's hooks/hooks.json, without `--agent`: Claude Code ignores
the hooks of a plugin's agent types, so the guard runs before the calls of every session
and acts only where the hook input's `agent_type` is one of the pipeline's three agent
types, or where the call starts an agent of one of them. For every other call it returns at
once, before the guard's own code is loaded.
With `--agent <name>` it decides for that agent type whatever the input says; the tests
and a hook written into an agent definition use that.

It denies, with a reason the agent reads:
- Edit/Write/MultiEdit/NotebookEdit outside the dispatched stage's allowlist
  (.ai-team/state/active-dispatch.json), or anywhere when no stage is dispatched;
- Read of files that hold secrets (.env, keys, credentials);
- shell commands that change the repository (git commit, merge, stash, ...),
  print or copy secrets, edit files in place, or redirect output into the project.
It denies any session the start of one of the three with the Agent tool while a stage is
dispatched: such an agent gets no skill, and the Skill tool is how a stage starts.
Everything else is left to Claude Code's normal permission flow.
"""

from __future__ import annotations

import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Seconds. Claude Code waits 30 for the hook (hooks/hooks.json) and then lets the call through, unchecked.
TIME_LIMIT = 20
_answering = threading.Lock()


def _deny_in_time() -> None:
    """Runs in a thread of its own: denies a call that the guard could not judge within the limit."""
    if not _answering.acquire(blocking=False):
        return  # the guard has decided
    try:
        _deny("Blocked by the AI team guard: it could not read this command in time. Run it as several shorter "
              "commands, or report this in your handoff.")
    except SystemExit:
        os._exit(0)  # ends the process, and with it the thread that still reads the command


def _deny(reason: str) -> None:
    sys.stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
    sys.stdout.flush()
    sys.exit(0)


def _team_prefix() -> str:
    """`<plugin>:`, read from the plugin file without the package, for when the package cannot load."""
    try:
        with open(os.path.join(HERE, "..", "..", "..", ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            return str(json.load(fh)["name"]) + ":"
    except Exception:
        return ""


def _started_type(event: dict) -> str:
    """The agent type that a call of the Agent tool starts, as the call spells it, or "" for any other call."""
    given = event.get("tool_input")
    if event.get("tool_name") not in ("Agent", "Task") or not isinstance(given, dict):  # Task: its older name
        return ""
    return str(given.get("subagent_type") or "")


def main() -> None:
    args = sys.argv[1:]
    agent = args[args.index("--agent") + 1] if "--agent" in args and args.index("--agent") + 1 < len(args) else None
    if "--agent" in args and not agent:
        agent = "(none)"  # a hook line with --agent and no name is a broken one: it is denied below
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        event = json.loads(raw) if raw.strip() else {}
    except ValueError as exc:
        if agent:
            _deny(f"Blocked by the AI team guard: it could not read the hook input ({exc}).")
        sys.exit(0)
    if agent and not event.get("tool_name"):
        _deny("Blocked by the AI team guard: the hook received no tool call to check. Report this in your handoff.")
    try:
        from aiteam import model  # noqa: E402
    except Exception as exc:  # a broken installation denies the team's agents, and only them
        prefix = _team_prefix()
        if agent or (prefix and (str(event.get("agent_type") or "").startswith(prefix)
                                 or _started_type(event).strip().lower().startswith(prefix))):
            _deny(f"Blocked by the AI team guard: it could not load its package ({type(exc).__name__}: {exc}). "
                  "Report this in your handoff.")
        sys.exit(0)

    if agent and agent not in model.PIPELINE_AGENTS:
        _deny(f"Blocked by the AI team guard: its hook names the agent type '{agent}', which is not one of the "
              f"pipeline's. Report this in your handoff.")
    agent = agent or event.get("agent_type")
    if agent not in model.PIPELINE_AGENTS and model.plain(_started_type(event)) not in model.PIPELINE_AGENTS:
        sys.exit(0)  # neither a call of a pipeline agent nor the start of one: no decision
    try:
        from aiteam import guard  # noqa: E402

        watch = threading.Timer(TIME_LIMIT, _deny_in_time)
        watch.daemon = True
        watch.start()
        reason = guard.decide(event, agent)
    except Exception as exc:  # fail closed for pipeline agents
        reason = (f"Blocked by the AI team guard: the guard failed ({type(exc).__name__}: {exc}). "
                  "Report this in your handoff.")
    _answering.acquire()  # from here on the answer is this thread's
    if reason:
        _deny(reason)
    sys.exit(0)


if __name__ == "__main__":
    main()
