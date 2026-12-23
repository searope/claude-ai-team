# Claude AI team

This repository is the saved copy of the AI team. The team is one Claude Code plugin, the folder `ai-team/`:
the skills and agent types named in `team.json`, the guard's hook, the `SKILL.md` at its root that gives
`team-lead` the short name `/ai-team`, and the pipeline rules and the project-file template in
`ai-team/skills/team-lead/`. Beside it are `sync.ps1` and the tools that test the team. Sessions
here exist to maintain the team and to explore ways to improve and extend it.

## Scope

- Work only on the team's skills and agent types, the pipeline rules, `sync.ps1`, and this repository's own
  files.
- Change nothing under `~/.claude/skills` or `~/.claude/agents` but the installed plugin, and that only
  through `sync.ps1`. `~/.claude/skills/synced` belongs to the desktop app. Its skills may be read and called
  by name, such as `anthropic-skills:skill-creator`, but never edited or copied into this repository.
- `.claude/hooks/team-scope.ps1` enforces this for the file tools. Do not work around it with shell commands.

## Improving and extending the team

- Proposing is welcome: new roles, new agent types, changed stages, merged or split skills. Present them as
  proposals, with the reason and the cost.
- Creating is by explicit request only. Add a skill, role or agent type, or edit `team.json`, only after the user
  asks for that specific addition. Then follow "Adding a role" in `README.md`.

## Where edits go

The live copy is the folder `~/.claude/skills/ai-team`. A file there takes effect at once in every project
that uses the team, including features in flight, and projects hold no copy of the rules. So do not edit
the live copy. The deny rules in `.claude/settings.json` refuse that to the file tools, and `sync.ps1 install` is
the only thing that writes there. Follow "Change the team" in `README.md`:

1. Edit the files in this repository, on a branch.
2. Test them in a scratch project as a copy of the plugin under another name, with headless
   `claude -p` runs. `python tools/trial.py run` does this on the test project in `test-project/` ("Trial run"
   in `README.md`). It spends model time, so say what a run will cost before you start one.
3. Install with `./sync.ps1 install` only when the user has agreed to go live. `sync.ps1` runs in PowerShell:
   in `pwsh`, or in Windows PowerShell where `pwsh` is missing.
4. Never run `./sync.ps1 save` on a branch with changes that are not installed: it overwrites them.

When the pipeline rules change, raise `Pipeline Version` in the three places "Change the team" in `README.md`
names: the rules file, step 1 of `Setup` in `team-lead`, and `PIPELINE_VERSION` in the tool's `model.py`.
`ai_team.py doctor` warns when they disagree. When a skill changes, raise its `metadata.version`. Keep existing
ledgers and handoffs readable. After a change to the tool, the guard or a text of the team, run
`python tools/run_tests.py engine`, the quick way to run the tests. It starts no model.

Claude Code knows the plugin's skills and agent types as `ai-team:<name>`. A stage skill that names an agent
type Claude Code does not know runs without an error as a general agent, with every tool and outside the
guard. So after a change to a name, run `ai_team.py doctor` and the tool's tests, which hold each name.
