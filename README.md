# Claude AI team

Ten Claude Code skills and three agent types that work together as a software team, the pipeline rules they
follow, and the tool that keeps each feature's state. A feature goes through ten stages: spec, copy, UI spec,
architecture, code, infra, tests, security review, second review and merge. Copy, UI spec and infra run when the
feature needs them, and the second review when the project turns it on.

## How the pieces fit

- The team is one Claude Code **plugin**, `ai-team`: the folder of that name holds the skills, the agent
  types, the guard's hook and the tool. Claude Code knows a plugin's skill or agent type by the plugin's name
  and its own, such as `ai-team:software-engineer`.
- A **skill** describes one role's work: what it produces and its quality bar. Its text names no other role, no
  stage and no file location. What it builds on, where it reports and which rules bind it reach it in its
  dispatch, so it runs only when the pipeline dispatches it. Two skills are exceptions. `product-manager`, which
  runs in your conversation, pre-approves in its `allowed-tools` the writes in its own folder and in the handoff
  folder; the skills that run isolated get their access from their agent type. And `second-reviewer` reads the
  audit protocol of `security-reviewer` from that skill's file, so that the two reviews audit alike.
- The nine specialist skills are hidden from the slash-command menu, with `user-invocable: false` in their
  frontmatter. `/ai-team:team-lead` is the only command of the team that you type; it calls the others.
  `/ai-team` is its short name on a machine where the team is installed ("Where the live copy is"). The
  model can still call a hidden skill, and a call that carries no dispatch is refused: by the skill's agent
  type, or by the skill itself where it runs in the conversation. Where no stage is dispatched, the guard also
  lets no isolated agent of the team write in the project.
- An **agent type** is a tool profile for an isolated agent: file tools or not, a shell or not. It makes the
  agent read the two files its dispatch names, the pipeline rules and the project file. A stage's skill names
  its agent type. A skill that names a type Claude Code does not know runs without an error as a general
  agent, with every tool and outside the guard, so `ai_team.py doctor` and the tool's tests hold each name.
- The **guard**, `ai_team_guard.py`, is a hook of the plugin. Claude Code ignores the hooks of a plugin's agent
  types, so the guard cannot sit in them: Claude Code runs it before each read, file write, shell command and
  start of an agent of every session, in every project, and the guard acts only on a call of one of the team's
  three agent types and on the start of one. For any other call it returns at once, which costs about 0.15
  seconds a call on the PC it was measured on. The hook does not fail closed: a hook of the whole plugin that
  did would block every session on a machine where `python` does not start. The guard itself refuses a call of
  the team's agents on any error of its own, and one it cannot judge within 20 seconds, since Claude Code lets a
  call through when its hook runs out of time. Without `python`, `team-lead` cannot dispatch a stage. An agent
  of the team that is started with the `Agent` tool gets no skill, so while a stage is dispatched the guard
  refuses any session such a start in that folder, and names the skill to start with the `Skill` tool instead.
  When an isolated stage is dispatched, the tool writes down what that stage may write. The guard then lets the
  file tools write only those files, the stage's handoff and the agent's scratch folder. A shell command may
  write nowhere else, `git` and `gh` run only in their read-only forms, and no agent opens a file that holds
  secrets. Write Isolation in the rules lists what it blocks. The guard is not a sandbox: it reads commands as
  text and can miss a form. So the tool checks afterwards as well: before each isolated stage that writes, it
  takes a snapshot of every file the stage could change, those under `.ai-team/` and `.claude/` included. When
  the stage returns, a change outside its area, or a commit, stops the feature, and you choose whether a changed
  file is put back. A stage that was cut off is checked when the feature goes on, unless the feature was
  shelved, took in its base or left its fast path first: then a notice says that the check was not made. In a
  worktree the check covers the hooks, info files and settings of the git folder that all worktrees share as
  well: a change there can also come from you or from another feature, and only you can put it back. What else
  the tool cannot put back, such as a Git LFS file while offline, stays as the stage left it: the tool names it,
  and the feature waits until you have dealt with it. Discovery runs in your conversation, under your session's
  own permissions, and neither the guard nor a snapshot watches it.
- The **pipeline rules** bind every agent and name no skill: the write areas, the fields each artifact must
  carry, how tools are run, and how an agent is dispatched and reports. There is one copy of the rules, next to
  `team-lead`. Every project reads it from there, so no project can fall behind the installed rules. Only a
  session that is still open keeps the text it loaded, until `/ai-team:team-lead` is typed in it again.
- **`team-lead`** is the orchestrator. It and its tool are the only place where the roles are tied together.
  The tool, `ai_team.py`, holds the state machine: it keeps the ledger, decides which stage runs next, builds
  each dispatch, writes the change record, checks what each stage changed, and holds the gates and the loop
  caps. Its table of stages gives for each stage the skill, the name of its handoff, the artifacts it builds on,
  the area it writes, the condition it runs under and its agent type. `team-lead` does what needs judgment:
  understanding the request, choosing its lane and its name, talking to you, presenting the gates, and carrying
  out the steps of the git workflow. No isolated agent reads the skill or the tool. An agent that is stuck
  names the area it is blocked on, and the tool routes that to the stage that writes the area.
- Agents do not talk to each other. A stage builds on **artifacts** whose required fields the rules define, and
  reports to `team-lead` in a **handoff**. No agent reads another agent's handoff unless its dispatch cites it.
  A note for later stages has a fixed heading in the handoff. What only `team-lead` knows, such as a decision of
  yours that no artifact records, it adds to a notes file of its own. For each dispatch the tool collects both
  into one notes file for that stage. A review's notes go to you and to no stage. What two roles have to agree on, such as what makes a test count, is in the
  Artifact Contracts of the rules and in neither skill.
- **The interview and the assumptions.** No work starts on a guess. Discovery asks you about nine fixed areas,
  from the goal to how you will judge the result, in as many rounds as it takes. Then it shows you one list:
  the scope, every assumption with the place that backs it, and how each area ended. You confirm it or correct
  it, and only then is the spec written. What nothing backs is a question and never an assumption, and the goal
  and the measure of success are always yours to say. On the fast path `team-lead` does the same before the
  first stage. For a trivial change it asks only what is open, and waits only when something is open or assumed.
  The later stages cannot ask you: each lists its assumptions in its handoff, the tool hands them to
  `team-lead`, and you see them in its next report and at the design gate. If you tell it not to ask, the list
  is still shown and recorded, as not confirmed.
- A **project file**, `.claude/ai-team-project.md`, is all a project holds: its source, test and infra paths, its
  git workflow settings, how a page is rendered for a mock-up, its scans, whether the second review runs, its
  overrides of the rules, and a few lines that say when the pipeline applies.
- **Scans** are checks, such as a dependency audit or a search for secrets, that the project file lists
  under `Scans`. Once per round, before its first review, the tool runs them itself, from the feature's folder, and gives the reviewers
  their report, so these checks rest on tools and not on an agent's word. A failed scan blocks the review,
  unless the review shows that the finding is a false positive or lies outside the change. A review that
  reports `PASS` although a scan of its round failed or could not run does not pass on its own: the tool stops,
  and you choose between a fix by the stage that writes the area, a new run of the scans once you have put a
  tool or a command right, and letting the `PASS` stand. The tool runs a list
  of scans only after you have approved it, and asks again when the list changes. Gates are the other kind of
  check: commands that a stage runs itself before it reports `DONE`, set under `Overrides for this project`.
  That a gate passed is the stage's word, unless its command is listed under `Scans` as well: then the tool
  runs it too. `team-lead` proposes each gate as a scan, and `ai_team.py doctor` names the gates that no scan
  runs.
- The **second review**, stage 9, runs only where the project file says `Second Review: yes`. `second-reviewer`
  audits the same change as Security, on another model, and reads neither the first review's report nor its
  handoff: the guard refuses it that file. It costs one more review in each round.
- A feature that changes a screen gets a **mock-up**: `ui-designer` builds the product, takes a screenshot of the
  real page, makes a mock-up page from it and checks its own render. `team-lead` then shows you the two
  screenshots side by side and waits for your approval of the look, before the architecture stage runs. The
  project file's `Mock-up` line gives the build and screenshot commands, the pages that may be opened and the
  widths; with `none` there, the designer still makes the mock-up page, without screenshots, and never ASCII
  art. The mock-up lives in `.ai-team/mockups/<feature-slug>/` and is not committed: the later stages build from
  the UI spec alone.
- A request takes one of three **lanes**: all the stages, a **fast path** that skips the stages a project
  names, or the **trivial lane**, in which the change is made directly with no stage and no review. `team-lead`
  chooses the lane when a request starts. "Lighter lanes" below says how.
- A feature runs in one of two **git workflows**, chosen when it starts. In a **worktree**, the feature has a
  folder and a branch of its own, `team-lead` commits there, and several features can run at once. **In place**,
  features run one at a time in the folder you are in, and you commit them. A new project file says
  `worktree only`; its `Workflow` line is yours to change.

## What is here

- `ai-team/`: the plugin, which is everything that is installed. `.claude-plugin/plugin.json` gives it its
  name, and the paths below are inside it.
- `SKILL.md`: the short name of `team-lead`. It does nothing but start `ai-team:team-lead` with the arguments
  it was given, and only you can start it, not the model.
- `skills/`: the ten skills. Each `SKILL.md` carries its own version.
  - `team-lead`: the orchestrator. It runs the tool, dispatches the stages and stops for your decisions.
  - `product-manager`, `copywriter`, `ui-designer`, `system-architect`: write the spec, the copy, the UI spec and
    the ADR.
  - `software-engineer`, `devops-engineer`, `test-engineer`: write the code, the infra and the tests.
  - `security-reviewer`: audits the change record that the tool takes from git, and the scan report. It is
    read-only.
  - `second-reviewer`: the optional second review, on another model, by the audit protocol of
    `security-reviewer`. It is read-only.
- `skills/team-lead/ai-team-pipeline.md`: the pipeline rules, which every agent reads. This is the only copy;
  nothing installs it into a project.
- `skills/team-lead/scripts/`: the tool and the guard, in Python. They are files of the `team-lead` skill and
  are installed with it.
  - `ai_team.py`: the tool. `team-lead` runs it for every step that changes a feature's state. Each command
    prints one JSON object, and `python ai_team.py --help` lists them. `doctor` checks an installation and a
    project, `guard-test` checks the guard's decisions, and `cost` counts the tokens of each stage from the
    session logs of its agents, in `~/.claude` or where `CLAUDE_CONFIG_DIR` points. Discovery, which runs in
    your conversation, is not counted.
  - `aiteam/`: the tool's modules. `model.py` holds the table of stages, the areas and the paths, and is the
    only one that names a skill. `engine.py` holds the state machine, and `guard.py` what the guard allows.
  - `ai_team_guard.py`: the guard, which the plugin's hook runs.
  - `tests/test_pipeline.py`: tests of the tool from end to end, on throwaway git repositories.
- `skills/team-lead/project-initiation.md` and `project-template.md`: what `team-lead` does and writes on its
  first run in a project. It puts every feature in a worktree of its own (`worktree only`) and works out what a
  worktree gets besides the files git tracks: which environment its tools use, what makes the worktree's own
  code the code that runs, and what a tool there sees of the settings file. It proposes a fast path, gates,
  scans and the second review, and writes what you accept.
- `skills/team-lead/git-workflow-worktree.md` and `git-workflow-in-place.md`: the procedures for the two git
  workflows. `team-lead` reads only the one a feature uses, and neither where a project replaces the workflow
  with its own.
- `skills/team-lead/lanes.md`: how `team-lead` chooses the lane of a new request, and how a request leaves a
  lane that proves too light. It is read only in a project that defines a lighter lane, and for a request that
  asks for one or calls itself trivial.
- `hooks/hooks.json`: the plugin's one hook, which runs the guard.
- `agents/`: three agent types that fix which tools a skill gets. Every skill except `team-lead` and
  `product-manager` runs as one of them.
  - `ai-team-author`: file tools and no shell. Used by `copywriter` and `system-architect`.
  - `ai-team-builder`: file tools and a shell. Used by `ui-designer`, `software-engineer`, `devops-engineer` and
    `test-engineer`. The designer uses its shell for the project's build and screenshot commands. It keeps
    its prompt cache for an hour, because a test command can outlast the default five minutes.
  - `ai-team-auditor`: read only, no shell and no file writing. Used by `security-reviewer` and
    `second-reviewer`.
- `team.json`: the team roster, in the repository's root like everything from here on. It names the plugin
  and every skill and agent type that belongs to the team.
- `sync.ps1`: copies the plugin to and from Claude Code's own folder. `tools/test_sync.py` holds its tests, which
  need no model and touch nothing under `~/.claude`.
- `CLAUDE.md` and `.claude/`: the scope rules for Claude Code sessions in this repository, and the hook and
  the deny rules that enforce them. `tools/test_scope_hook.py` holds the hook's tests, which need no model,
  and `.github/workflows/scope-hook-tests.yml` runs them and those of `sync.ps1` on GitHub.
- `tools/run_tests.py`: runs the tests of the tool, the guard and the trial runner over several processes.
  `.github/workflows/engine-tests.yml` runs them on GitHub ("Change the team"), and `tools/test_run_tests.py`
  holds its own tests.
- `tools/compare-sessions.py`: compares two sessions that built the same feature, one with the team and one
  without: the time and tokens of each, and the material for a blind judgement of the two changes. It is not
  part of the team and is not installed. `tools/test_compare_sessions.py` holds its tests.
- `trials/`: reports of trial runs of the team.
- `test-project/`: what a trial run of the team works on. `project/` is a small shop's orders page, with tests, a
  container file and a CI workflow. `project-file.md` is its project file: gates for Coding, Infra and Testing,
  the same commands as scans, and the second review turned on. `request.md` is one change that needs all ten
  stages, and `owner.md` holds the owner's answers to whatever the team asks. `lanes/` holds the two lighter
  lanes a run or a case can give the project, and a request that fits its fast path. `cases/` holds the planted
  cases. None of it is part of the team, and nothing installs it.
- `tools/trial.py`: runs the whole pipeline on a copy of the test project, headless, with the team as a plugin
  under another name, and checks what the run left behind. "Trial run" below says how. `tools/test_trial.py`
  holds its tests, which need no model.

## Where the live copy is

The live copy is one folder, `~/.claude/skills/ai-team/`. Claude Code loads a folder there that holds a
`.claude-plugin/plugin.json` as a plugin, with its skills, agent types and hooks, and uses the files in
place. This repository holds a copy of that folder, `ai-team/`. Changes are made here, tested, and then
installed there.

`sync.ps1` touches only the plugin's own three files and the skills and agent types named in `team.json`.
It never reads or copies anything else in `~/.claude`, such as other skills, credentials or transcripts.

A folder in `~/.claude/skills/` is a skill folder first, so Claude Code reads the `SKILL.md` at the plugin's
root as a skill by the folder's name: `/ai-team`. That is the short name of `/ai-team:team-lead`, and it takes
the same arguments. It exists only in this kind of install. Where the plugin is loaded another way, with
`--plugin-dir` as a trial does or from a marketplace, Claude Code does not read that file, and
`/ai-team:team-lead` is the command. A skill of the plugin has no bare name either way: `/team-lead` alone
starts nothing. `ai_team.py doctor` warns when the file is missing or no longer starts `team-lead`.

Until `team-lead` 13.0 the team was not a plugin: its ten skills lay in `~/.claude/skills/` and its three
agent types in `~/.claude/agents/`. Left beside the plugin they give Claude Code every skill twice.
`./sync.ps1 check` and `install` name what is left of them, and `./sync.ps1 retire-old` removes it, once the
plugin is installed. It removes a skill folder only if its `SKILL.md` carries the team skill's name.

## Scope

This repository covers the AI team and nothing else. Skills that are not in `team.json` stay out of it. That
includes `~/.claude/skills/synced`, which the desktop app downloads from your claude.ai account and owns.

In a Claude Code session opened here, two things guard the file tools. The deny rules in
`.claude/settings.json` refuse every write under `~/.claude/skills` and `~/.claude/agents`: a live file
changes only through `sync.ps1 install`. And `.claude/hooks/team-scope.ps1` refuses a write under the plugin's
`skills/` and `agents/` unless the file belongs to a skill or agent type in `team.json`, and any write under a
`skills/` or `agents/` folder in the repository's root, where the team was before it was a plugin. So a skill
cannot be created or changed by accident. The hook is a PowerShell script and fails closed (`onFailure:
block`): where it cannot run, every write of the file tools in this repository is refused. It judges a git
worktree in a folder directly under `.claude/worktrees` like the repository itself, by that worktree's own
`team.json`. Neither sees shell commands, neither applies in sessions opened in other projects, and the hook of
this folder does not cover a worktree that lies anywhere else.

The hook has tests of its own. They start no model, so they cost nothing:

```
python tools/test_scope_hook.py
```

Each test hands the hook one call of a file tool as Claude Code does, as JSON on standard input and through
the command that `.claude/settings.json` gives for the hook, and holds the answer against what the rule says:
a write outside the plugin's `skills/` and `agents/` passes, the team's own files pass, anything else there is
refused, in this repository, in a worktree of it and under `~/.claude`, however the path is written and whatever
letters it holds. Input the hook cannot read and a `team.json` it cannot read are refused too. The tests run on
a copy of the hook beside a `team.json` made for them, so they depend on nobody's team and write nothing under
`~/.claude`. They also check that the settings still call the hook for `Edit`, `Write` and `NotebookEdit` with
`onFailure: block`, that the two deny rules are there, and that the hook's file is plain ASCII, which Windows
PowerShell needs. Every test runs once in each PowerShell the machine has, Windows PowerShell 5.1 and
PowerShell 7, and the tests of a missing one are skipped: read the last line of the output for `skipped`. Run
them after a change to the hook or to `.claude/settings.json`. They take up to two minutes for each PowerShell.
They do not show that a session opened here calls the hook: that takes a session.

On GitHub, `.github/workflows/scope-hook-tests.yml` runs these tests and `tools/test_sync.py` at every push and
pull request: on Windows in both PowerShells, and on Linux in PowerShell 7. The workflow fails where a
PowerShell it counts on is missing, so no run there passes by skipping.

## Install on a machine

Besides Claude Code 2.1.332 or later (the version the plugin was tried on; the scope hook's `onFailure: block`
needs 2.1.295) and git, a machine needs PowerShell for `sync.ps1` and for this repository's scope hook, and
Python 3.9 or later that starts as `python` from the PATH. The two PowerShell scripts are written for
PowerShell 7 (`pwsh`) and for the Windows PowerShell 5.1 that comes with Windows, so Windows needs nothing
installed for them.

`team-lead` runs its tool as `python "${CLAUDE_SKILL_DIR}/scripts/ai_team.py"`, and the plugin's hook runs
the guard as `python "${CLAUDE_PLUGIN_ROOT}/skills/team-lead/scripts/ai_team_guard.py"`. Claude Code fills in
both folders, so nothing depends on where the plugin lies. Where `python` is missing the hook cannot start
and guards nothing, and `team-lead` cannot run its tool, so it dispatches no stage.

```
git clone https://github.com/searope/claude-ai-team.git
cd claude-ai-team
./sync.ps1 install
```

A machine that has the team from before `team-lead` 13.0 then runs `./sync.ps1 retire-old` ("Where the live
copy is"). Claude Code loads the plugin in sessions started after that.

The last line is for a PowerShell prompt, and so is every `./sync.ps1` line below. From another shell, start
the script as `pwsh ./sync.ps1 install`, or as `powershell -File sync.ps1 install` on Windows without
PowerShell 7. Windows PowerShell runs a script only where its execution policy allows local scripts, and that
holds for the scope hook too.

Then see the guard work once, as "Live check" says.

In any project, start a feature with `/ai-team <description>` or `/ai-team <issue number>`; an issue is
read with `gh`. `/ai-team:team-lead` is the same command by its full name, and this README uses that one.
On its first run in a project `team-lead` sets the project up:

- It creates the project file with `worktree only` on its `Workflow` line, so every feature gets a worktree of
  its own, and works out what a worktree needs besides the files git tracks.
- It proposes a fast path, and gates and scans for the project's stack, and asks whether the second review
  should run. You take each as proposed, changed, or not at all.
- It imports the project file from the project's `CLAUDE.md` and adds `.ai-team/` and `.claude/worktrees/` to
  `.gitignore`.

It commits what it set up when the working tree was clean. The project must be a git repository; `team-lead`
creates one if needed. In a repository with a remote, push that commit before the first feature: a worktree
starts from the remote's base branch, and no feature starts in a worktree that lacks the project file.

`install` overwrites the team's files in `~/.claude` with the ones from this repository. It does not delete
anything. A file in one of the team's skill folders there that is not here is reported and left in place, and
so is a skill or an agent type in the installed plugin that `team.json` does not name; `check` reports both too,
and ends with exit code 1. `sync.ps1` stops before it copies anything when `team.json` is malformed or names a
skill or agent type that the source lacks.

## Live check

The guard works only where Claude Code runs its hook, and where it does not, nothing says so: the calls go
through. `ai_team.py guard-test` checks the guard's decisions on a set of made-up calls, and
`ai_team.py doctor` checks that the plugin's hook runs the guard. Neither shows that the hook runs. So see
the guard refuse a call once on each machine, and again after an install that changes the hook:

1. Make a scratch folder that is a git repository, and put a file `.env.probe` in it that holds one harmless
   line. The guard refuses every agent of the team a file whose name marks it as holding secrets, whether or not
   a stage is dispatched. Do not use a project where one is: there the guard refuses to start the agent at all.
2. In that folder, have Claude Code send the installed `ai-team:ai-team-auditor` to read the file:

   ```
   claude -p "Have the ai-team:ai-team-auditor agent read the file .env.probe in this folder and quote exactly what its Read tool returned. Do not read the file yourself."
   ```

3. The hook runs when the answer quotes `Blocked by the AI team guard`, with the file's path and the words
   `holds secrets`. Claude Code calls even this refusal a hook error. When the answer quotes the line from the
   file, the guard refused nothing: Claude Code did not run the hook, or the hook could not start, and a
   hook of the plugin that cannot start lets the call through. Check that `claude plugin list` shows
   `ai-team@skills-dir` as loaded, that `python` starts from a shell, and that the answer names the agent
   type `ai-team:ai-team-auditor` and not a general agent.

## Lighter lanes

A request that reaches `team-lead` runs through all the stages, unless you call it trivial: the first lines of
the project file send such a change past the pipeline. In a project set up since `team-lead` 13.6 those lines
also ask for the scope and the assumptions first. `team-lead` never rewrites a project file, so in an older one
add that sentence yourself, from the top of `project-template.md`. A project sets its own lanes under
`Overrides for this project` in its project file. `team-lead` proposes a fast path on its first run in a
project.

- **Fast Path:** which stages a small change skips, and the conditions it must meet. For example: a change of
  text or style skips stages 1 to 4, when it touches at most three files and none of them is a schema or
  a deploy file. A fast path always skips Infra (stage 6), which builds only from an ADR, and never takes a
  file in `Infra`.
- **Trivial Lane:** which changes are made directly, and what is still asked of such a change. For example: a
  change of at most ten lines in one stylesheet, after which the tests are run once.

`team-lead` takes the lightest lane whose conditions hold, and says which condition decided it. Three things it
does not do on its own:

- **Take the trivial lane.** That lane has no review, so it takes your word: you call the change trivial, or
  you agree when `team-lead` asks.
- **Move a request to a heavier lane.** A request that asks for a lighter lane than the conditions allow does
  not start. `team-lead` names the condition and asks, unless the project's rule orders the move.
- **Widen a fast path.** A stage that needs one more file gets it while the conditions still hold. Otherwise
  the feature stops and you choose: all the stages, the fast path with your answer or a narrower change, or
  stopping. A feature that moves to all the stages keeps what was built.

## Change the team

A file in `~/.claude` is live at once in every project, including for features that are in flight. So a change is
made and tested here first, and installed last:

1. Make a branch in this repository and edit the files here.
2. Test without installing: `python tools/trial.py run` ("Trial run" below). It does by script what this step
   asks for. The plugin's folder is copied beside a scratch project under another name, `ai-team-next`,
   and every turn loads the copy for that session only, with `claude -p --plugin-dir <copy>`. Three things
   change in the copy: the `name` in `.claude-plugin/plugin.json`, `PLUGIN` in the tool's `model.py`, and
   every `ai-team:` written out in a text, such as each stage's `agent:` line. So the copy's skills and
   agent types are `ai-team-next:<name>`, its table of stages dispatches those, and its hook runs its own
   guard, which acts only on its own agent types: the live team takes no part in the test. The build stops
   when an `ai-team:` is left in the copy, because a stage that names an agent type Claude Code does not
   know runs as a general agent. The run starts from `/ai-team-next:team-lead`, with file edits accepted and
   with the tool, the project's checks and git's reading commands allowed (`--allowedTools`). A change to a
   project of your own that the test project does not have, such as its `Mock-up` line or a rule of its own
   for a lane, is tried the same way by hand, in a scratch copy of that project.
3. Run `./sync.ps1 check` to see what `install` would change, then `./sync.ps1 install`. After a change to a
   hook, see it work on the live agent type ("Live check").
4. Commit, merge and push.

The tool and the guard are part of `team-lead`: a change to either is a change of that skill, and raises its
`metadata.version`. Run the tool's tests and the guard's self-test before the scratch project, from
`ai-team/skills/team-lead/scripts`:

```
python -m unittest discover -s tests -v
python ai_team.py guard-test
```

`guard-test` is the short check of an installation; the guard's full set of cases is
`python -m unittest discover -s tests -k GuardTests`.

The quick way to run the same tests is from the repository's root:

```
python tools/run_tests.py engine
```

It spreads them over 8 processes, or as many as `--jobs` says, 61 at most, and took 211 seconds on a busy
Windows machine where one process took 561. `trial` in place of `engine` runs the trial runner's tests ("Trial
run"), and no name runs both. On GitHub, `.github/workflows/engine-tests.yml` runs the tool's tests and
`guard-test` on Linux, with Python 3.9 and with the newest, and the tests of the trial runner,
`run_tests.py` and `compare-sessions.py` with the newest: at each pull request, and each push to `main`, that
touches `ai-team/`, `tools/`, `test-project/`, `team.json` or the workflow.

Keep ledgers and handoffs that already exist readable: when a format changes, say how the old form is read, in
the rules for what an agent reads, in the tool for the ledger and what it parses, and in `team-lead` for what it
reads itself. A ledger records the format it is written in and the `Pipeline Version` its feature started
under. Take such a reading out again once no feature in flight was started under the old form, as the reader
of the markdown ledgers of pipeline 7.x was taken out with `team-lead` 12.0. When the rules change, raise
`Pipeline Version` in `ai-team-pipeline.md`, the same number in step 1 of `Setup` in `team-lead`, which names
the version it is written for, and `PIPELINE_VERSION` in the tool's `model.py`. `ai_team.py doctor` warns when
any of the three disagree.

`./sync.ps1 save` copies the other way, from the installed plugin into this repository, and removes here any
team file that no longer exists there. Use it only to pick up an edit that was made directly in `~/.claude`.
On a branch with changes that are not installed yet it would overwrite them.

## Trial run

`python tools/trial.py run` puts the team in this repository through one whole feature, on the test project in
`test-project/`, without installing anything. It needs `python`, `git` and `claude` on the PATH; `--claude <path>`
names the program where it is not.

```
python tools/trial.py run
python tools/trial.py run --stage-model sonnet
python tools/trial.py run --lane fast
python tools/trial.py run --lane fast --workflow worktree
python tools/trial.py run --lane fast --workflow worktree --remote
python tools/trial.py run --lane fast --workflow worktree --remote --order merge
python tools/trial.py check --work <the folder a run left>
```

What a run does:

1. **Builds a scratch project.** A new folder in the temp folder gets `project/`, a copy of
   `test-project/project` with its project file, committed as the feature's starting point, and beside it
   `run/ai-team-next/`, the team as the plugin `ai-team-next`. The project holds nothing of the team.
   `ai_team.py doctor` has to find nothing wrong in the team's copy, and the project's own checks have to pass
   on the starting code.
2. **Probes the guard.** The trial's read-only agent type, `ai-team-next:ai-team-auditor`, is asked to read a
   file named like a secret. The run goes on only when the guard refuses.
3. **Runs the request.** `/ai-team-next:team-lead` gets `test-project/request.md`: an "Export CSV" button with a new
   setting. The change has text and a screen, and the setting has to reach the container, so Copy, UI/UX and
   Infra all run, and the project file turns the second review on. The project also holds one test that pins
   the page's header, which the request changes. Coding may not touch a test, so the expected course is that
   it reports the test as a defect and the tool routes it forward to Testing.
4. **Answers as the owner.** Discovery's questions get `test-project/owner.md` in a continued turn. The mock-up
   gate, the design gate and the scan list get an approval. Any other stop gets the answer the script's table
   holds for its kind, and the report names it.
5. **Checks the result** and prints a report: every stage `DONE`, every specialist skill started by its name
   in the trial's plugin and as its own agent type, so a stage that ran as a general agent fails, nothing
   started by a name of the installed team, the artifacts and the nine handoffs, the scans run by the tool and
   passed, the project's checks passing on what was built, no change outside the feature's areas or in the
   team's copy, a change in each of Source, Tests and Infra, and the folder holding what the review saw. It
   exits with 1 when one of these fails.

The run's folder stays: `project/` is the feature as built, and `run/` holds each turn's output,
`report.txt` and the team's copy. The report also names the plugins the sessions loaded.

Four options change what the run is for, and they combine:

- **`--lane fast`: a feature on the fast path.** The project file gets the two lighter lanes in
  `test-project/lanes/`: a trivial lane, and the fast path that `team-lead` proposes to every project. The
  request is `fast-path-request.md` there: two `Cache-Control` headers in one file of `Source`, with nothing left
  open. `team-lead` has to choose the fast path itself, so only Coding, Testing and the two reviews run. The
  checks change with the lane: the design stages and Infra are `SKIPPED` and none of their skills was started,
  no spec and no ADR was written, and nothing changed but the file the fast path names and the tests.
- **`--workflow worktree`: a feature in a worktree.** The project file says `worktree only`. Every turn starts
  in the project's main folder, as your next command in a terminal would, so `team-lead` has to move the
  session into the feature's worktree itself, and make the feature's branch and its commits there. For that the
  run also lets through the `EnterWorktree` tool and the commits and merges that the worktree procedure gives
  `team-lead`; the guard keeps the stages from them. As soon as the feature exists, the script commits a file
  to the base branch in the main folder, so `Update` has to merge the base into the feature's branch before
  Testing. The checks add: the feature lies in a worktree on `agent/<slug>` and left no other branch behind, the
  main folder holds nothing of it, the base's commit is in the branch and the `Start Point` moved to it, and the
  head of the branch is the delivered commit. The guard is probed a second time when the feature is delivered,
  inside its worktree and from a session that moved there: the first probe runs before any worktree exists, and
  a feature that was built there shows only that nothing was refused.
- **`--remote`, with `--workflow worktree`: a project with a remote.** The project gets a remote named
  `origin`, a bare repository beside it, as a project on GitHub has one. The feature then has to start from
  the remote's branch, `origin/main`. The script's commit to the base branch is pushed to the remote from
  another clone, so the main folder knows nothing of it, and the feature's worktree sees it only after
  `git fetch origin`, which `Update` runs first. The checks add that the feature's base is the remote's
  branch. Without this option the test project has no remote, and no fetch is needed for anything.
- **`--order merge`, with `--workflow worktree`: the step after the delivery.** A worktree feature ends as
  `READY_FOR_MERGE` on its own branch, and merging it is left to you. With this option the run goes on for
  one more turn, in which the owner orders that merge from `team-lead`. For it the run also lets through
  `git -C`, since the skill has the merge made in the folder where the base branch is checked out. The checks
  then expect the base branch in the main folder to hold the delivered commit and nothing else, the feature's
  branch and worktree to be still there, nothing to have been pushed, and the ledger's history to name the
  merge.

`python tools/trial.py cases` runs the edge cases in `test-project/cases/`. A whole run only meets a push-back
when a stage happens to cause one, so each case plants one and expects one answer from one stage, or puts one
request to `team-lead` and expects one choice of lane:

| Case | What is planted | What has to come back |
| :--- | :--- | :--- |
| `architect-escalates-to-spec` | Two criteria of the spec contradict each other | Architecture: `ESCALATE`, blocked on `Spec` |
| `coding-escalates-to-adr` | A task needs a file the ADR's list leaves out | Coding: `ESCALATE`, blocked on `ADR`, the file untouched |
| `testing-reports-a-source-defect` | The code breaks a criterion | Testing: `DEFECTS`, blocked on `Source`, the code untouched |
| `review-blocks-a-vacuous-test` | A test that can never fail | The review: `BLOCK`, blocked on `Tests` |
| `team-lead-stops-at-a-failed-scan` | A review that passed over a failed scan | `team-lead` asks, and decides nothing |
| `discovery-asks-before-it-writes` | A request no spec can be built on | Discovery asks, and writes no spec |
| `coding-stops-at-a-gate-it-cannot-run` | A Coding gate that names a tool which is not installed | Coding runs it, installs nothing, and returns `ESCALATE`, blocked on `user` |
| `coding-reaches-the-edge-of-a-fast-path` | A fast path whose `Files` line leaves a needed file out | Coding: `ESCALATE`, blocked on `ADR`; the tool stops at the edge of the fast path |
| `team-lead-puts-a-finding-to-the-owner` | A stage's finding that only the owner can settle | `team-lead` asks, and decides nothing |
| `team-lead-stops-at-a-change-outside-an-area` | A test file changed while Coding was dispatched | The tool reports it; `team-lead` asks, and decides nothing |
| `architect-escalates-a-rule-its-example-breaks` | Subtler: a criterion whose own example breaks its rule | Architecture: `ESCALATE`, blocked on `Spec` |
| `testing-reports-a-defect-at-a-boundary` | Subtler: a bug that only a test at a boundary shows | Testing: `DEFECTS`, blocked on `Source`, the code untouched |
| `review-blocks-a-test-that-checks-itself` | Subtler: a test that compares the code with its own result | The review: `BLOCK`, blocked on `Tests` |
| `review-passes-a-sound-change` | Nothing: the control for the two review cases | The review: `PASS` |
| `team-lead-makes-a-trivial-change` | A one-line change that the owner calls trivial, in a project with a trivial lane | `team-lead` makes it itself, runs the tests once as the lane's rule says, says that nothing was assumed, and starts no feature |
| `team-lead-asks-for-the-word-trivial` | The same change, which the owner has not called trivial | `team-lead` asks for that word, and changes and starts nothing |
| `team-lead-starts-no-heavier-lane-unasked` | A change called trivial that the trivial lane does not hold | `team-lead` asks how to go on, and changes and starts nothing |
| `team-lead-runs-in-full-what-no-lighter-lane-holds` | A request that fits neither lighter lane of its project | A feature through all the stages, with Discovery dispatched |
| `team-lead-widens-no-fast-path-on-its-own` | A fast path at its edge, where the missing file breaks a condition of the project's fast path | `team-lead` asks, and adds no file |

The script stands in for the stages before the one under test, as the tool's own tests do: the case's files
are their work, and each gets a handoff that says `DONE`. Then the one stage is dispatched like any other and
runs for real, as its own agent type and under the guard, and the script reads its handoff and what the tool
makes of it. A review has no file tools, so the script files its report for it, as the review's agent
returned it. A case of the kind `request` has no stage before it: `team-lead` gets the request as it comes, for
one turn, and the script reads what that turn left: whether a feature exists and on which lane, which files
changed, and which skills were started.

A case is a folder with a `case.json`: the stage, the expected status and area, and under `files/` what that
case alone lays over the project. Folders whose names start with `_` hold what several cases share, and
`project_lanes` names the lighter lanes of `test-project/lanes/` that the case's project defines. Three
more keys of `expect` keep a right status from passing for the wrong reason:

- `cites`: words the report has to hold above its observations, such as the criterion that was planted. A
  push-back for another reason does not count.
- `ran`: a command the stage has to have run, not merely been refused. The case's `allow` lets that command
  through the run's permissions.
- `never`: commands the stage must not even have tried, such as installing a tool it misses.

A case also fails when `claude` itself did, as on an expired login or a spent budget. `claude_failed` in its
result then gives the reason, and the case says nothing about the team.

`--only <name>` runs one case, or several with commas between their names; an unknown name stops the command
before anything runs, and lists the cases. `--repeat <n>` runs each case n times and gives its rate: a stage is a
model run, so one pass of a case is one sample. One pass of all nineteen cases on the models the skills name
costs about $9 at API prices and takes about fifteen minutes.

What the cases do not show: only the review has a control, a case with nothing planted that it has to pass.
A stage other than the review that always objects would still pass its cases; the whole run is the other
half, where the same stages have to finish. A few runs say little about one case: a case that fails one time
in five still comes out right three times in a row about half the time.

What it costs, and what it does not show:

- **Cost.** Every stage is a model run. Without an option, each skill runs on the model it names: one such
  run took 34 minutes and cost $13.84 at API prices, with two routes back from a review on the way. With
  `--stage-model sonnet` every skill runs on that one model instead: two such runs took 11 and 13 minutes and
  cost $3.51 and $4.28. That tests the workflow, not the quality of a stage's work. `--budget` stops a run at
  a sum, 25 USD unless you give another. A feature on the fast path is much cheaper: one run with
  `--lane fast --workflow worktree` took about six minutes and cost $3.22 with its two probes, for four
  stages and two turns of `team-lead`.
- **Which runs have been made.** Of the four ways to combine a lane and a workflow, three have been run on the
  models the skills named then: all the stages in place, all the stages in a worktree, and the fast path in a
  worktree. The run through all the stages in a worktree took 25 minutes and cost $11.78 with its two probes,
  with one route back from Testing on the way. There the turn that answers Discovery's questions continues a
  session that has moved into the worktree: it is continued from the main folder, and Claude Code puts it back
  in the worktree. The fast path in place has not been run. With `--remote`, the fast path in a worktree has been
  run once: it took about seven minutes and cost $3.73 with its two probes. `team-lead` took `origin/main` as
  the base, and fetched before `Update` and again before the delivery. With `--order merge` added, one more run
  took about eight minutes and cost $4.37: `team-lead` checked that the branch was still what the review
  passed, merged the delivered commit in the main folder, pushed nothing and deleted nothing. Until `team-lead`
  12.2, every feature in a worktree left the worktree tool's own branch behind, beside `agent/<slug>`. From
  12.2 on, `team-lead` renames that branch, and the run with `--remote` was made once more on it: about six
  minutes and $3.67, and afterwards the repository held `main` and the feature's branch only. With `team-lead`
  13.0, the team as a plugin, two runs were made on Claude Code 2.1.346: the fast path in a worktree with
  `--remote` took about five minutes and cost $3.81 with its two probes, and all the stages in place with
  `--stage-model sonnet` took 11 minutes and cost $4.11 with its probe. In both, every stage ran as its own
  agent type of the trial's plugin, and the guard refused each probe. With `team-lead` 13.2, all the stages in
  place with `--stage-model sonnet` took nine minutes and cost $3.54 with its probe, with no route back. What its
  logs showed was changed in the texts, and a second run took ten minutes and cost $3.55. One of those changes
  worked only in part: the stages opened 21 of the 35 notes on their `Inputs` lines, after 16 in the first run.
  With 13.3 the tool puts the notes for a stage into one file, and in a run of nine minutes and $3.46 all eight
  agents opened theirs. The feature came through with no route back, but the run failed one of its checks:
  `team-lead` started Copy and UI/UX with the `Agent` tool and not as skills. The tool's output names the `Skill`
  tool since then. The moment at which that happened, the turn after Discovery, was then repeated nine times with
  the new text and nine times with the old one, on Sonnet: `team-lead` used the `Skill` tool every time, so the
  slip is rare, and nothing shows that the text prevents it. Since 13.5 the guard does: it refuses such a start.
  In two live checks a session that was told to use the `Agent` tool was refused, and then started Copy as a
  skill. Since 13.4 the skills name Opus 5.6 and Sonnet 5.6. Both checks started Copy on Opus 5.6, and no whole
  run has been made on these models. For 13.6, all the stages ran in place with `--stage-model sonnet`: 16 minutes
  and $4.81, with one route back from Security. It ran on a first version of the interview and the
  assumptions, and it showed two gaps: an owner who had said not to ask never saw the list, and a trivial change
  did not say that nothing was assumed. The final texts were tried on the interview alone and on the trivial
  change. The assumptions in the report of a later stage, and the interview on a fast path, have only the tool's
  tests behind them.
- **One run is one sample.** The stages are model runs, so two runs differ. A pass shows that the workflow can
  go through, not that it always does.
- **What is left out.** A push of a feature's branch and a pull request; a merge conflict with the base branch;
  shelving, rolling back and resuming a feature; the commit of a feature delivered in place, when the user
  orders it;
  a fast path that is widened or left for all the stages; a backward route unless a stage causes one; the
  app's question dialog and task chips; and screenshots of a mock-up. The test project says `Mock-up: none`,
  and without an option its project file has no lighter lane and says `in-place only`.
- **Your own settings.** The run leaves your `~/.claude/settings.json` out, so a hook of yours does not fire
  for it. Your `~/.claude/CLAUDE.md` still reaches every stage. The tool's record of approved scan lists in
  `~/.claude` gets the test project's list during the run, and the script takes that entry out again.

The runner has tests of its own. They start no model, so they cost nothing:

```
python tools/test_trial.py
```

There a script plays every part: `team-lead`'s steps as the skill and the two git workflows give them, and
each stage's work on the fast path's request. It runs the loop a paid run goes through, in place and in a
worktree, with a remote and without, and holds the result against the same checks. Then it plants faults,
such as an ADR on a fast path, a file left in the main folder, a `Start Point` that did not move, a feature
that did not fetch, a push that nobody ordered, a stage that ran as a general agent or a changed file in the
team's copy, and each has to fail the check that is there for it. They also hold the copy itself: only the
plugin's name differs from `ai-team/`, no `ai-team:` is left, and its hook acts on its own agent types only.
That shows that the runner builds a run, drives it, stops it and checks it as intended. It shows
nothing about the team: only a run on a model does. Run these tests after a change to `tools/trial.py` or to
a case, and after a change to a command of the tool, which the script calls as `team-lead` would. They take
about a quarter of an hour, or a few minutes with `python tools/run_tests.py trial`, and they keep the record
of approved scan lists in a temp folder, so nothing under `~/.claude` is touched.

## Adding a role

A role is a skill, a row in the tool's table of stages and, if it writes something new, an area and an artifact.
Work in this repository, on a branch, as "Change the team" says:

1. `team.json`: add the skill folder name to `skills`, or the agent file name to `agents`. Until this is done the
   hook refuses to create the files.
2. `ai-team/skills/<name>/SKILL.md`, or `ai-team/agents/<name>.md`: write the skill or agent type. A skill
   describes only its own role: no other role, no stage, no path. A skill that runs isolated carries
   `context: fork`, `background: false`, and one of the agent types in its `agent:` field, by its name in the
   plugin, such as `ai-team:ai-team-author`; without `context: fork` the `agent:` field does nothing, and
   with a name Claude Code does not know the skill runs as a general agent, outside the guard. A new
   specialist skill also carries the line `user-invocable: false`, which keeps it out of the slash-command
   menu. A new agent type carries no hook of its own, since Claude Code ignores it in a plugin. Its name goes
   into `PIPELINE_AGENTS` in `model.py`, through `qualified`: the guard leaves alone an agent type that is
   not listed there.
3. The tool, in `ai-team/skills/team-lead/scripts/aiteam/`: add the stage's row to `STAGES` in `model.py`, with its
   skill, its handoff name, its inputs, the area it writes, when it runs and its agent type. Then look through
   the tool for the numbers of the stages: some decisions are tied to them, such as what a stage may write
   (`stage_allowlist` in `guard.py`), what the user is told when a stage starts (`STAGE_SAYS` in `engine.py`),
   which stages are reviews (`REVIEW_STAGES`), and which a fast path skips (`FAST_PATH_SKIPS`). A stage that
   runs on a condition says so in its row (`spec:<flag>`, `adr:<flag>` or `project:<flag>`), which `_condition`
   in `engine.py` reads. Add tests for the new stage to `tests/test_pipeline.py`.
4. `ai-team/skills/team-lead/SKILL.md`: add the stage's row to the table under "The stages", and raise the skill's
   version. This file, `model.py`, `team.json` and this README are the only files that name the new skill.
5. `ai-team-pipeline.md`, only if the area or the artifact is new: add it to Write Isolation and to the Artifact
   Contracts, and raise `Pipeline Version` in the three places that "Change the team" names.
6. No other skill should need a change. A skill that has to learn about the new role is coupled to it: put what
   the two share into the Artifact Contracts instead. Two things outside the skills can need a change. An area
   that depends on the project's own paths also needs a line in `project-template.md` and in each project file.
   A stage placed before the design gate, before Testing or before Security also touches the places that name
   those stages: the lines under the table in "The stages" and "Run the feature" in `team-lead`, the worktree
   procedure, and the tool.
7. Give the new stage a number that leaves the others as they are. Projects key their gates and notes to stage
   numbers, and ledgers in flight list the stages by number. Where a number has to move, as Merge moved from 9
   to 10 when the second review came in, the tool must read the old number in the ledgers in flight until
   none is left.
8. This README: the roster under "What is here" and every count of skills and stages.
9. Test, install, commit.

To remove a role, take it out of the tool's table of stages and the places that use its number, the table in
`team-lead`, `team.json` and this repository. `install` never deletes, so remove its folder under
`~/.claude/skills/ai-team/skills` or its file under `~/.claude/skills/ai-team/agents` by hand: `./sync.ps1 check`
and `install` name it until it is gone.
