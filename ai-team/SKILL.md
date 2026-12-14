---
description: >-
  The short name of /ai-team:team-lead, for the owner to type. It starts or
  continues a feature with the AI team pipeline by starting that skill with the
  same arguments, and does nothing else.
argument-hint: "[description | issue number | feature-slug [direction]]"
# the same model as team-lead, so that the session is not loaded on two models for one start
model: claude-opus-5-5
effort: medium
disable-model-invocation: true
allowed-tools:
  - "Skill(ai-team:team-lead)"
metadata:
  version: "1.0"
---

# The short name of team-lead

This skill does no work of its own. It exists so that the owner can type the
plugin's name alone. The work is the skill `ai-team:team-lead`.

Call the Skill tool now, once, with the skill `ai-team:team-lead`, and pass it
the arguments below exactly as they stand. When there are none, call it without
arguments.

Arguments: $ARGUMENTS

Before that call, read nothing, run nothing and answer nothing of the request
yourself. After it, do what `ai-team:team-lead` says.

Claude Code gives this file a command only where the plugin is installed as a
folder of `~/.claude/skills`. Loaded any other way, the plugin has no short
name, and `/ai-team:team-lead` is the command.
