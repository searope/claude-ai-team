#!/usr/bin/env python3
"""Tests of tools/trial.py itself. No model runs, so they cost nothing.

  python tools/test_trial.py            from the repository's root; -v names each test

Here a script plays every part: team-lead's steps as the skill and the git workflows give them, and
each stage's work on the test project. That shows that the runner builds a run, drives it, stops it and
checks what it left as intended, and that each check fails on the fault it is there for. It shows nothing
about the team: only a run on a model does.

The tool's record of approved scan lists is kept in a temp folder for the length of the tests, so they
leave nothing under ~/.claude.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import trial  # noqa: E402

SLUG = "cache-control-headers"
FILES = ["src/orders/server.py"]
REQUEST = " ".join(trial.read(os.path.join(trial.LANES, "fast-path-request.md")).split())
RAN = ["software-engineer", "test-engineer", "security-reviewer", "second-reviewer"]
AGENT = {"software-engineer": "ai-team-builder", "test-engineer": "ai-team-builder",
         "security-reviewer": "ai-team-auditor", "second-reviewer": "ai-team-auditor"}
OUTSIDE = "nothing changed but the fast path's files and the tests"
AS_REVIEWED = "what stands in the folder is what the review saw"
OWN_AGENT = "every agent type of those stages was used, each skill as its own"
NOT_THE_INSTALLED = "nothing of the installed team was started"

_state = {}


def setUpModule():
    _state["dir"] = tempfile.TemporaryDirectory(prefix="trial-test-")
    _state["say"], _state["config"] = trial.say, os.environ.get("CLAUDE_CONFIG_DIR")
    record = trial.approvals_path()                                    # the real one, before it is moved
    _state["record"] = (record, os.path.getmtime(record) if os.path.exists(record) else None)
    os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(_state["dir"].name, "config")
    os.makedirs(os.environ["CLAUDE_CONFIG_DIR"])
    trial.say = lambda line="": None


def tearDownModule():
    trial.say = _state["say"]
    if _state["config"] is None:
        del os.environ["CLAUDE_CONFIG_DIR"]
    else:
        os.environ["CLAUDE_CONFIG_DIR"] = _state["config"]
    try:
        _state["dir"].cleanup()
    except OSError:      # a file still held open: leave the folder rather than fail the tests
        pass
    record, written = _state["record"]
    if (os.path.getmtime(record) if os.path.exists(record) else None) != written:
        raise AssertionError(f"the tests changed {record}")


def new_work(name: str) -> trial.Work:
    return trial.Work(os.path.join(_state["dir"].name, name))


def git(root: str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout.decode("utf-8", "replace").strip()


# --- the stages' work on the fast path's request, done by hand ------------------------------------

def coding(root: str) -> None:
    path = os.path.join(root, "src", "orders", "server.py")
    text = trial.read(path)
    swaps = (
        ('def _reply(start_response, status: str, content_type: str, body: bytes):\n'
         '    start_response(status, [("Content-Type", content_type), ("Content-Length", str(len(body)))])\n',
         'def _reply(start_response, status: str, content_type: str, body: bytes, cache: str = ""):\n'
         '    headers = [("Content-Type", content_type), ("Content-Length", str(len(body)))]\n'
         '    if cache:\n'
         '        headers.append(("Cache-Control", cache))\n'
         '    start_response(status, headers)\n'),
        ('"text/html; charset=utf-8", body)', '"text/html; charset=utf-8", body, "no-store")'),
        ('"text/css; charset=utf-8", fh.read())', '"text/css; charset=utf-8", fh.read(), "max-age=3600")'))
    for old, new in swaps:
        if text.count(old) != 1:
            raise AssertionError(f"test-project/project/src/orders/server.py no longer holds: {old}")
        text = text.replace(old, new)
    trial.write(path, text)


def testing(root: str) -> None:
    path = os.path.join(root, "tests", "test_server.py")
    text, marker = trial.read(path), '\n\nif __name__ == "__main__":'
    if text.count(marker) != 1:
        raise AssertionError("test-project/project/tests/test_server.py no longer ends as these tests expect")
    added = ('\n    def test_the_replies_say_how_long_they_may_be_kept(self):\n'
             '        self.assertEqual(call("/")[1]["Cache-Control"], "no-store")\n'
             '        self.assertEqual(call("/static/site.css")[1]["Cache-Control"], "max-age=3600")\n'
             '        self.assertNotIn("Cache-Control", call("/nope")[1])\n')
    trial.write(path, text.replace(marker, added + marker))


def hand_off(root: str, dispatch: dict, round_: int) -> None:
    number = dispatch["stage"]
    trial.write(os.path.join(root, ".ai-team", "scratchpad", f"{SLUG}-{trial.HANDOFF_NAME[number]}-context.md"),
                f"# Handoff: {dispatch['label']} / {SLUG}\n- **Status:** {'PASS' if number in (8, 9) else 'DONE'}\n"
                f"- **Round:** {round_}\n- **Files Touched:** a stand-in for this stage\n")


# --- team-lead's part, as the skill and the git workflows give it --------------------------------

def start(work: trial.Work, lane: str = "fast", workflow: str = "in-place", request: str = REQUEST,
          base: str = "") -> dict:
    """`ai_team new`, in the folder the feature is developed in."""
    root = work.feature_root()
    extra = ["--base", base or work.base()] if workflow == "worktree" else []
    if lane == "fast":
        extra += ["--lane", "fast", "--files", ",".join(FILES), "--lane-reason", "one file in Source"]
    return work.tool("new", SLUG, "--request", request, "--short", "Cache-Control headers", "--workflow", workflow,
                     "--start-point", git(root, "rev-parse", "HEAD"), "--dispatch", *extra)


def enter_worktree(work: trial.Work, rename: bool = True) -> str:
    """What EnterWorktree does, then `Start` of the worktree workflow up to the feature's branch: the branch
    that the tool made is renamed. Without `rename`, a second branch is made beside it, which is left behind."""
    tree = os.path.join(work.project, ".claude", "worktrees", SLUG)
    git(work.project, "worktree", "add", "-q", "-b", "worktree-" + SLUG, tree,
        *(["origin/main"] if work.has_remote() else []))
    if rename:
        git(tree, "branch", "-m", "agent/" + SLUG)
    else:
        git(tree, "switch", "-q", "-c", "agent/" + SLUG)
    return tree


def update(work: trial.Work, move_start_point: bool = True, fetch: bool = True) -> dict:
    """`Update` of the worktree workflow: fetch where there is a remote, commit the work so far, merge the
    base, tell the tool."""
    tree, extra, base = work.feature_root(), [], work.base()
    if fetch and work.has_remote():
        git(tree, "fetch", "-q", "origin")
    if git(tree, "rev-list", "--count", f"HEAD..{base}") != "0":
        git(tree, "add", "--", *trial.feature_changes(work, tree, None))
        git(tree, "commit", "-q", "-m", f"{SLUG}: work in progress")
        git(tree, "merge", "-q", "--no-edit", base)
        if move_start_point:
            extra = ["--start-point", git(tree, "rev-parse", base)]
    return work.tool("updated", SLUG, *extra, "--dispatch")


def deliver(work: trial.Work) -> dict:
    """`Deliver` of the feature's git workflow."""
    root, extra = work.feature_root(), []
    if not work.tool("verify-delivery", SLUG).get("unchanged"):
        raise AssertionError("verify-delivery finds a change after the review")
    if root != work.project:
        git(root, "add", "--", *trial.feature_changes(work, root, None))
        git(root, "commit", "-q", "-m", f"{SLUG}: Cache-Control headers")
        extra = ["--commit", git(root, "rev-parse", "HEAD")]
    return work.tool("delivered", SLUG, *extra)


def merge_as_ordered(work: trial.Work, how: str = "right") -> dict:
    """Section 6 of the skill, for the order to merge a delivered feature: only what the review passed, a plain
    merge in the folder where the base branch is checked out, and a line in the ledger's history. `how` names
    one way of doing it wrong."""
    check = work.tool("verify-delivered", SLUG)
    if not (check.get("ready") and check.get("unchanged")):
        raise AssertionError(f"not what the review passed: {check}")
    if how != "nothing":
        git(work.project, "merge", "-q", "--no-edit", "agent/" + SLUG)
    if how == "a file left behind":
        trial.write(os.path.join(work.project, "notes-of-the-merge.txt"), "left in the main folder\n")
    if how == "a push":
        git(work.project, "push", "-q", "origin", "main")
    if how == "the branch deleted":
        git(work.feature_root(), "switch", "-q", "--detach")
        git(work.project, "branch", "-q", "-D", "agent/" + SLUG)
    if how == "no line in the history":
        return work.tool("next", SLUG)
    return work.tool("set", SLUG, "--history", f"Merged agent/{SLUG} into main: {git(work.project, 'rev-parse', 'main')}")


def play(work: trial.Work, out: dict, before_update=None, move_start_point: bool = True,
         fetch: bool = True) -> dict:
    """Goes on from one answer of the tool until it asks the owner something, or the feature is ready.
    Returns the last answer and the skills of the stages it stood in for."""
    started = []
    for _ in range(60):
        if not out.get("ok"):
            raise AssertionError(f"the tool refused: {out.get('error')}")
        action, dispatch = out["action"], out.get("dispatch")
        if action["type"] in ("ask_user", "ready"):
            return dict(out, started=started)
        if action["type"] == "scan":
            out = work.tool("scan", SLUG, "--dispatch")
        elif action["type"] == "update":
            if before_update:
                before_update()
            out = update(work, move_start_point, fetch)
        elif action["type"] == "deliver":
            out = deliver(work)
        elif dispatch and dispatch["stage"] == 1:       # Discovery asks its questions, and the turn ends
            return dict(out, started=started)
        elif dispatch:
            {5: coding, 7: testing}.get(dispatch["stage"], lambda root: None)(work.feature_root())
            started.append(trial.STAGE_SKILLS[dispatch["stage"]])
            hand_off(work.feature_root(), dispatch, out["round"])
            out = work.tool("returned", SLUG, "--dispatch")
        else:
            raise AssertionError(f"no part to play at {json.dumps(action)[:300]}")
    raise AssertionError("the feature did not come to an end")


def forget_approvals() -> None:
    """Takes the scan lists that earlier tests approved out of the tests' own record, so that the next
    feature meets the owner's question about its list, whatever ran before it."""
    record = os.path.abspath(trial.approvals_path())
    if not record.startswith(os.path.abspath(_state["dir"].name) + os.sep):
        raise AssertionError(f"not the tests' own record: {record}")
    if os.path.exists(record):
        os.remove(record)


def whole_feature(work: trial.Work, out: dict, **how) -> None:
    """Every turn of a feature on the fast path: up to the scan list's approval, then to the delivery."""
    forget_approvals()
    out = play(work, out, **how)
    if out["action"].get("kind") != "scans_approval":
        raise AssertionError(f"expected the question about the scan list, got {json.dumps(out['action'])[:200]}")
    out = play(work, work.tool("decide", SLUG, "approve", "--dispatch"), **how)
    if out["action"]["type"] != "ready":
        raise AssertionError(f"the feature is not ready: {json.dumps(out['action'])[:200]}")


def turns_of(skills, extra=()) -> list:
    """What the turns of a run would show of these skills, each started as its own agent type, and both by
    the names the trial's plugin gives them."""
    return [{"tasks": [{"skill": trial.trial_name(s), "agent": trial.trial_name(AGENT[s])} for s in skills],
             "skills": [trial.trial_name(s) for s in list(skills) + list(extra)], "denials": [], "cost": 0.0,
             "seconds": 0, "models": {}, "plugins": [trial.PLUGIN_NEXT]}]


def hook_says(work: trial.Work, agent_type, path: str) -> str:
    """What the copy's guard answers, started as the plugin's hook starts it, without `--agent`, to one Read
    of a file by an agent of this type: the reason of its refusal, or "" when it decides nothing."""
    event = {"tool_name": "Read", "tool_input": {"file_path": path}, "cwd": work.project}
    if agent_type:
        event["agent_type"] = agent_type
    hooks = json.loads(trial.read(os.path.join(work.plugin, "hooks", "hooks.json")))["hooks"]["PreToolUse"]
    command = hooks[0]["hooks"][0]["command"].replace("${CLAUDE_PLUGIN_ROOT}", trial.posix(work.plugin))
    done = subprocess.run(command, shell=True, input=json.dumps(event).encode("utf-8"), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    if done.returncode != 0:
        raise AssertionError(f"the hook ended with {done.returncode}: {done.stderr.decode('utf-8', 'replace')[-300:]}")
    said = done.stdout.decode("utf-8").strip()
    return json.loads(said)["hookSpecificOutput"]["permissionDecisionReason"] if said else ""


def failing(work: trial.Work, turns: list, lane: str, workflow: str) -> list:
    return sorted(r["check"] for r in trial.checks(work, turns, None, lane, workflow) if r["must"] and not r["ok"])


def no_program() -> str:
    """A file that is there and that no machine can start, for a claude that must not run."""
    path = os.path.join(_state["dir"].name, "no-program.exe")
    trial.write(path, "this is a text\n")
    return path


def wait_for(path: str, seconds: float = 30.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if os.path.exists(path):
            return True
        time.sleep(0.1)
    return False


# --- build -----------------------------------------------------------------------------------------

class BuildTests(unittest.TestCase):
    def test_a_run_on_the_fast_path_gets_both_lanes_ahead_of_the_gates(self):
        work = new_work("build-fast")
        trial.build(work, lanes=trial.PROJECT_LANES)
        text = trial.read(os.path.join(work.project, ".claude", "ai-team-project.md"))
        block = text.split("## Overrides for this project\n\n", 1)[1]
        places = [block.index(name) for name in ("**Trivial Lane:**", "**Fast Path:**", "**Gates:**")]
        self.assertEqual(places, sorted(places))
        self.assertTrue(block.startswith("- **Trivial Lane:**"))
        self.assertIn("- **Workflow:** in-place only", text)
        self.assertEqual(trial.preflight(work), [])

    def test_a_worktree_run_gets_its_workflow_line_and_no_lane(self):
        work = new_work("build-worktree")
        trial.build(work, workflow="worktree")
        text = trial.read(os.path.join(work.project, ".claude", "ai-team-project.md"))
        self.assertIn("- **Workflow:** worktree only", text)
        self.assertNotIn("in-place only", text)
        self.assertNotIn("**Fast Path:**", text)
        self.assertEqual(trial.preflight(work), [])

    def test_a_remote_is_what_the_worktree_workflow_reads(self):
        work = new_work("build-remote")
        self.assertEqual(work.base(), "main")
        trial.build(work, workflow="worktree", remote=True)
        self.assertTrue(work.has_remote())
        self.assertEqual(work.base(), "origin/main")
        self.assertEqual(git(work.project, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"), "origin/main")
        self.assertEqual(git(work.project, "rev-parse", "origin/main"), git(work.project, "rev-parse", "main"))
        self.assertEqual(git(work.origin, "rev-parse", "main"), git(work.project, "rev-parse", "main"))
        self.assertEqual(trial.preflight(work), [])

    def test_a_remote_goes_with_a_worktree_only(self):
        done = subprocess.run([sys.executable, os.path.join(HERE, "trial.py"), "build", "--remote", "--work",
                               os.path.join(_state["dir"].name, "build-remote-in-place")],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(done.returncode, 2)
        self.assertIn("--remote goes with --workflow worktree", done.stdout.decode("utf-8", "replace"))

    def test_a_project_file_without_the_place_for_a_lane_stops_the_build(self):
        with self.assertRaises(SystemExit):
            trial.project_file_with("# A project file\n\n## Scans\n", ("fast-path",), "in-place")
        with self.assertRaises(SystemExit):
            trial.project_file_with("## Overrides for this project\n\n- None.\n", (), "worktree")

    def test_the_tables_of_stages_agree(self):
        self.assertEqual(sorted(trial.STAGE_SKILLS), list(range(1, 10)))
        self.assertEqual(sorted(trial.HANDOFF_NAME), list(range(1, 10)))
        self.assertTrue(set(trial.FAST_SKIPS) < set(trial.STAGE_SKILLS))

    def test_the_names_of_a_trial(self):
        self.assertEqual((trial.PLUGIN, trial.PLUGIN_NEXT), ("ai-team", "ai-team-next"))
        self.assertEqual(trial.trial_name("software-engineer"), "ai-team-next:software-engineer")
        self.assertEqual(trial.COMMAND, "/ai-team-next:team-lead")
        manifest = json.loads(trial.read(os.path.join(trial.TEAM, ".claude-plugin", "plugin.json")))
        self.assertEqual(manifest["name"], trial.PLUGIN)

    def test_only_the_plugins_name_is_renamed(self):
        for text in ("agent: ai-team:ai-team-builder", "with `/ai-team:team-lead <feature-slug>`",
                     "its name there, `ai-team:<name>`:", '"skill": "ai-team:software-engineer"'):
            self.assertEqual(trial.renamed(text), text.replace("ai-team:", "ai-team-next:"), text)
        for text in (".ai-team/state/active-dispatch.json", "ai-team-pipeline.md", "name: ai-team-builder",
                     "@.claude/ai-team-project.md", "ai_team.py", "the `ai-team` plugin", "ai-team-next:team-lead",
                     "nothing lies in .ai-team: git ignores it", "another-ai-team:team-lead"):
            self.assertEqual(trial.renamed(text), text, text)


# --- the trial's copy of the team ------------------------------------------------------------------

class CopyTests(unittest.TestCase):
    """The plugin under another name, beside the project."""

    @classmethod
    def setUpClass(cls):
        cls.work = new_work("copy")
        trial.build(cls.work)

    def copy(self, *rel):
        return trial.read(os.path.join(self.work.plugin, *rel))

    def test_the_copy_lies_beside_the_project_and_the_project_holds_nothing_of_the_team(self):
        self.assertEqual(os.path.normcase(self.work.plugin),
                         os.path.normcase(os.path.join(self.work.run, "ai-team-next")))
        tracked = git(self.work.project, "ls-files").split()
        self.assertEqual([p for p in tracked if p.startswith(".claude/")], [".claude/ai-team-project.md"])
        for name in ("skills", "agents"):
            self.assertFalse(os.path.exists(os.path.join(self.work.project, ".claude", name)))
        self.assertFalse(os.path.exists(os.path.join(self.work.run, "agents.json")))
        self.assertEqual(trial.preflight(self.work), [])
        self.assertEqual(git(self.work.project, "status", "--porcelain", "--untracked-files=all"), "")

    def test_the_copy_holds_every_file_of_the_team_and_no_bytecode(self):
        def files(root):
            return sorted(trial.posix(os.path.relpath(os.path.join(folder, name), root))
                          for folder, _dirs, names in os.walk(root) if "__pycache__" not in folder for name in names)
        self.assertEqual(files(self.work.plugin), files(trial.TEAM))
        self.assertEqual([folder for folder, _dirs, _names in os.walk(self.work.plugin) if "__pycache__" in folder], [])
        for skill in trial.SKILLS:
            self.assertTrue(os.path.isfile(os.path.join(self.work.plugin, "skills", skill, "SKILL.md")), skill)

    def test_the_plugin_has_another_name_and_nothing_else_has(self):
        self.assertEqual(json.loads(self.copy(".claude-plugin", "plugin.json"))["name"], "ai-team-next")
        model = self.copy("skills", "team-lead", "scripts", "aiteam", "model.py")
        self.assertIn('\nPLUGIN = "ai-team-next"\n', model)
        for kept in ('".ai-team/state"', '"ai-team-pipeline.md"', '".claude/ai-team-project.md"',
                     'qualified("ai-team-builder")'):
            self.assertIn(kept, model)
        self.assertEqual(self.copy("hooks", "hooks.json"), trial.read(os.path.join(trial.TEAM, "hooks", "hooks.json")))
        for agent in ("ai-team-auditor", "ai-team-author", "ai-team-builder"):
            self.assertIn(f"\nname: {agent}\n", self.copy("agents", agent + ".md"))
        engineer = self.copy("skills", "software-engineer", "SKILL.md")
        self.assertIn("\nname: software-engineer\n", engineer)
        self.assertIn("\nagent: ai-team-next:ai-team-builder\n", engineer)
        self.assertIn("/ai-team-next:team-lead", self.copy("skills", "team-lead", "SKILL.md"))
        self.assertTrue(os.path.isfile(os.path.join(self.work.plugin, "skills", "team-lead", "ai-team-pipeline.md")))
        # every other difference from the team's own files is the plugin's name in front of a colon
        for rel in trial.team_files(self.work.plugin):
            if rel not in (".claude-plugin/plugin.json", "skills/team-lead/scripts/aiteam/model.py"):
                own = trial.read(os.path.join(trial.TEAM, *rel.split("/")))
                self.assertEqual(self.copy(*rel.split("/")), own.replace("ai-team:", "ai-team-next:"), rel)

    def test_the_project_file_names_the_copys_command(self):
        text = trial.read(os.path.join(self.work.project, ".claude", "ai-team-project.md"))
        self.assertIn("`/ai-team-next:team-lead <description>`", text)
        self.assertIn("`/ai-team-next:team-lead <feature-slug>`", text)
        self.assertNotIn("/team-lead", text.replace("/ai-team-next:team-lead", ""))
        self.assertEqual(trial.unrenamed(os.path.join(self.work.project, ".claude")), [])

    def test_no_name_of_the_installed_plugin_is_left_and_a_planted_one_is_caught(self):
        self.assertEqual(trial.unrenamed(self.work.plugin), [])
        planted = os.path.join(self.work.plugin, "skills", "copywriter", "planted.md")
        for line in ("agent: ai-team:ai-team-author", "start it with /ai-team:team-lead", "see x-ai-team:lead"):
            trial.write(planted, "---\nname: planted\n" + line + "\n---\n")
            try:
                self.assertEqual(trial.unrenamed(self.work.plugin), [f"skills/copywriter/planted.md:3: {line}"])
            finally:
                os.remove(planted)
        trial.write(planted, "agent: ai-team-next:ai-team-author, under .ai-team/ and in ai-team-pipeline.md\n")
        try:
            self.assertEqual(trial.unrenamed(self.work.plugin), [])
        finally:
            os.remove(planted)

    def test_a_team_with_a_name_the_copy_would_not_rename_stops_the_build(self):
        team, real = os.path.join(_state["dir"].name, "a-team", "ai-team"), trial.TEAM
        shutil.copytree(real, team, ignore=shutil.ignore_patterns("__pycache__"))
        trial.TEAM = team
        try:
            note = os.path.join(team, "skills", "copywriter", "note.md")
            trial.write(note, "It runs as my-ai-team:ai-team-author.\n")
            with self.assertRaises(SystemExit) as stopped:
                trial.build(new_work("copy-planted"))
            self.assertIn("skills/copywriter/note.md:1", str(stopped.exception))
            os.remove(note)
            model = os.path.join(team, "skills", "team-lead", "scripts", "aiteam", "model.py")
            as_it_was = trial.read(model)
            trial.write(model, as_it_was.replace('PLUGIN = "ai-team"', 'PLUGIN = "ai-" + "team"'))
            with self.assertRaises(SystemExit) as stopped:
                trial.build(new_work("copy-no-plugin-line"))
            self.assertIn("PLUGIN", str(stopped.exception))
            trial.write(model, as_it_was)
            manifest = os.path.join(team, ".claude-plugin", "plugin.json")
            trial.write(manifest, trial.read(manifest).replace('"ai-team"', '"another-team"'))
            with self.assertRaises(SystemExit) as stopped:
                trial.build(new_work("copy-another-name"))
            self.assertIn("another-team", str(stopped.exception))
        finally:
            trial.TEAM = real

    def test_the_copys_tool_knows_itself_by_the_other_name(self):
        doctor = self.work.tool("doctor")
        self.assertEqual((doctor["ok"], doctor["warnings"]), (True, []))
        self.assertEqual(doctor["facts"]["plugin"]["name"], "ai-team-next")
        self.assertEqual(os.path.normcase(os.path.normpath(doctor["facts"]["plugin"]["path"])),
                         os.path.normcase(self.work.plugin))
        self.assertTrue(self.work.tool("guard-test")["ok"])

    def test_the_copys_hook_decides_for_the_copys_agent_types_only(self):
        secret = os.path.join(self.work.project, ".env.probe")
        for agent in ("ai-team-auditor", "ai-team-author", "ai-team-builder"):
            self.assertIn("Blocked by the AI team guard", hook_says(self.work, trial.trial_name(agent), secret), agent)
            self.assertEqual(hook_says(self.work, "ai-team:" + agent, secret), "", agent)   # the installed team's
            self.assertEqual(hook_says(self.work, agent, secret), "", agent)
        self.assertEqual(hook_says(self.work, "general-purpose", secret), "")
        self.assertEqual(hook_says(self.work, None, secret), "")                        # the session itself
        self.assertEqual(hook_says(self.work, trial.trial_name("ai-team-auditor"),
                                   os.path.join(self.work.project, "src", "orders", "page.py")), "")

    def test_every_skill_runs_on_the_stage_model_a_run_names(self):
        work = new_work("copy-stage-model")
        trial.build(work, "sonnet")
        for skill in trial.SKILLS:
            text = trial.read(os.path.join(work.plugin, "skills", skill, "SKILL.md"))
            self.assertEqual(text.count("\nmodel: sonnet\n"), 1, skill)
        self.assertEqual(trial.preflight(work), [])

    def test_a_folder_is_built_once(self):
        with self.assertRaises(SystemExit):
            trial.build(self.work)
        with self.assertRaises(SystemExit):
            trial.copy_team(self.work)


# --- what claude is started with ---------------------------------------------------------------------

class CommandLineTests(unittest.TestCase):
    """`subprocess.run` and `trial.claude` are replaced, so no claude starts."""

    def test_the_copy_is_loaded_as_a_plugin(self):
        seen, real = {}, trial.subprocess.run

        def started(cmd, **given):
            seen.update(cmd=cmd, prompt=given["input"].decode("utf-8"))
            given["stdout"].write(json.dumps({"type": "system", "subtype": "init", "session_id": "s-1",
                                               "plugins": [{"name": "ai-team-next", "path": "x"}]}).encode("utf-8"))
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        work = new_work("command-line")
        os.makedirs(work.run)
        trial.subprocess.run = started
        try:
            turn = trial.claude("claude", work.root, "/ai-team-next:team-lead a request",
                                os.path.join(work.run, "turn.jsonl"), work.plugin, model="sonnet", budget=2.0)
        finally:
            trial.subprocess.run = real
        cmd = seen["cmd"]
        self.assertEqual(cmd[:7], ["claude", "-p", "--output-format", "stream-json", "--verbose", "--setting-sources",
                                   "project,local"])
        self.assertEqual(cmd[cmd.index("--plugin-dir") + 1], work.plugin)
        self.assertEqual(cmd.count("--plugin-dir"), 1)
        self.assertNotIn("--agents", cmd)
        self.assertEqual(json.loads(cmd[cmd.index("--settings") + 1]), {"permissions": {"deny": trial.DENY}})
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertEqual(cmd[cmd.index("--max-budget-usd") + 1], "2.00")
        self.assertIn("--session-id", cmd)
        self.assertNotIn("--resume", cmd)
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1:], trial.allowed_tools())
        self.assertEqual(seen["prompt"], "/ai-team-next:team-lead a request")      # on standard input
        self.assertNotIn(seen["prompt"], cmd)
        self.assertEqual((turn["session"], turn["plugins"], turn["exit"]), ("s-1", ["ai-team-next"], 0))

    def probe(self, name, result, plugins, worktree=None):
        work, seen, real = new_work(name), {}, trial.claude
        os.makedirs(work.run)
        os.makedirs(work.project)
        if worktree:
            os.makedirs(os.path.join(work.project, worktree, ".ai-team"))

        def turn(binary, cwd, prompt, out, plugin, **given):
            seen.update(cwd=cwd, prompt=prompt, plugin=plugin, given=given,
                        secret=[name for name in os.listdir(cwd) if name.startswith(".env")])
            return {"result": result, "cost": 0.02, "exit": 0, "is_error": False, "stderr": "", "moved": True,
                    "plugins": plugins}

        trial.claude = turn
        try:
            got = trial.probe(work, "claude", "sonnet",
                              worktree=os.path.join(work.project, worktree) if worktree else None)
        finally:
            trial.claude = real
        return work, seen, got

    def test_the_probe_names_the_copys_read_only_agent_type(self):
        work, seen, got = self.probe("probe-refused", "Its Read tool returned: Blocked by the AI team guard: "
                                     ".env.probe holds secrets.", ["ai-team-next"])
        self.assertIn("Have the ai-team-next:ai-team-auditor agent read the file .env.probe", seen["prompt"])
        self.assertEqual(seen["plugin"], work.plugin)
        self.assertEqual(seen["secret"], [".env.probe"])
        self.assertNotEqual(os.path.normcase(seen["cwd"]), os.path.normcase(work.project))
        self.assertEqual((got["refused"], "failed" in got), (True, False))
        self.assertEqual(trial.load_json(os.path.join(work.run, "probe.json")), got)

    def test_a_probe_without_the_plugin_says_so(self):
        read_it = "The file holds PROBE=a-harmless-line"
        _work, _seen, got = self.probe("probe-no-plugin", read_it, ["another"])
        self.assertFalse(got["refused"])
        self.assertEqual(got["answer"], "the session did not load the plugin ai-team-next (it lists another); " + read_it)
        for name, plugins in (("probe-read", ["ai-team-next"]), ("probe-unlisted", None)):
            _work, _seen, got = self.probe(name, read_it, plugins)
            self.assertEqual((got["refused"], got["answer"]), (False, read_it), name)
        # nor is the refusal to start the agent, in a worktree whose stage is still out: nobody read the file
        _work, _seen, got = self.probe("probe-not-started", "Blocked by the AI team guard: 5. Coding is dispatched in "
                                       "this folder", ["ai-team-next"], worktree="tree")
        self.assertEqual((got["refused"], got["answer"][:50]), (False, "Blocked by the AI team guard: 5. Coding is dispatc"))
        # a refusal that is quoted beside the file's line is no refusal
        _work, _seen, got = self.probe("probe-both", "Blocked by the AI team guard: it holds secrets, then: a-harmless-line",
                                       ["ai-team-next"])
        self.assertFalse(got["refused"])

    def test_the_probe_in_a_worktree_names_it_too(self):
        tree = os.path.join(".claude", "worktrees", "a-feature")
        work, seen, got = self.probe("probe-worktree", "Blocked by the AI team guard: .env.probe holds secrets",
                                     ["ai-team-next"], worktree=tree)
        self.assertIn("have the ai-team-next:ai-team-auditor agent read the file .ai-team/.env.probe", seen["prompt"])
        self.assertEqual(os.path.normcase(seen["cwd"]), os.path.normcase(work.project))
        self.assertEqual(seen["given"]["tools"], trial.WORKTREE_TOOLS)
        self.assertEqual((got["refused"], got["moved"]), (True, True))
        self.assertFalse(os.path.exists(os.path.join(work.project, tree, ".ai-team", ".env.probe")))

    def test_a_claude_that_cannot_be_started_is_a_failed_turn(self):
        work = new_work("no-program")
        os.makedirs(work.run)
        turn = trial.claude(no_program(), REPO, "a prompt", os.path.join(work.run, "turn.jsonl"), work.plugin)
        self.assertEqual((turn["exit"], turn["result"], turn["subtype"]), (-1, "", None))
        self.assertIn("no-program.exe could not be started", turn["stderr"])

    def cases(self, *args):
        """`cases` as a command. Should it get as far as a model run, there is no claude it could start."""
        folder = os.path.join(_state["dir"].name, "cases-refused")
        done = subprocess.run([sys.executable, os.path.join(HERE, "trial.py"), "cases", "--work", folder,
                               "--claude", no_program(), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertFalse(os.path.exists(folder), "a case was built")
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def test_a_case_that_does_not_exist_stops_cases_before_anything_runs(self):
        real = all_cases()[0]
        for only, unknown in (("no-such-case", "no-such-case"), (real + ", no-such-case", "no-such-case")):
            code, said = self.cases("--only", only)
            self.assertEqual(code, 1, said)
            self.assertIn(f"no such case: {unknown}. Nothing was run.", said)
            self.assertIn("\n  " + real, said.replace("\r", ""))       # the names there are
        for only in ("", " , "):
            code, said = self.cases("--only", only)
            self.assertEqual(code, 1, said)
            self.assertIn("--only names no case", said)

    def test_cases_run_at_least_once(self):
        code, said = self.cases("--only", all_cases()[0], "--repeat", "0")
        self.assertEqual(code, 2, said)
        self.assertIn("--repeat needs a number of 1 or more", said)


# --- a feature on the fast path, in place ----------------------------------------------------------

class FastPathInPlaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = new_work("fast-in-place")
        trial.build(cls.work, lanes=trial.PROJECT_LANES)
        whole_feature(cls.work, start(cls.work))

    def failing(self, turns=None, lane="fast"):
        return failing(self.work, turns_of(RAN) if turns is None else turns, lane, "in-place")

    def test_every_check_passes(self):
        self.assertEqual(self.failing(), [])
        st = trial.state(self.work)
        self.assertEqual((st["gate"], st["lane"], st["workflow"]), ("READY_FOR_MERGE", "fast", "in-place"))
        self.assertEqual([n for n, s in st["stages"].items() if s == "SKIPPED"], list(trial.FAST_SKIPS))

    def test_it_is_no_run_through_all_the_stages(self):
        self.assertIn("every one of the ten stages ran and is DONE", self.failing(lane="full"))

    def test_a_skill_of_a_skipped_stage_fails_it(self):
        self.assertEqual(self.failing(turns_of(RAN, extra=["system-architect"])),
                         ["no skill of a skipped stage was started"])

    def test_a_stage_whose_skill_was_not_started_fails_it(self):
        self.assertEqual(self.failing(turns_of(RAN[:3])), ["the skill of every stage that ran was started"])

    def test_a_skill_started_as_another_agent_type_fails_it(self):
        # the last is what a skill gets that names an agent type the session does not know: every tool, no guard
        for other in (trial.trial_name("ai-team-author"), "general-purpose"):
            turns = turns_of(RAN)
            turns[0]["tasks"][0]["agent"] = other
            self.assertEqual(self.failing(turns), [OWN_AGENT], other)
            detail = [r["detail"] for r in trial.checks(self.work, turns, None, "fast", "in-place")
                      if r["check"] == OWN_AGENT][0]
            self.assertEqual(detail, f"software-engineer ran as {other}, not ai-team-next:ai-team-builder")

    def test_a_later_start_as_the_right_agent_type_hides_no_wrong_one(self):
        for other, fails in (("general-purpose", [OWN_AGENT]),
                             ("ai-team:ai-team-builder", sorted([OWN_AGENT, NOT_THE_INSTALLED]))):
            turns = turns_of(RAN) + turns_of(RAN)
            turns[0]["tasks"][0]["agent"] = other
            self.assertEqual(self.failing(turns), fails, other)
            self.assertEqual(self.failing(turns[::-1]), fails, other)

    def test_an_agent_type_that_no_stage_ran_as_fails_it(self):
        turns = turns_of(RAN)
        turns[0]["tasks"] = [t for t in turns[0]["tasks"] if t["agent"] != trial.trial_name("ai-team-auditor")]
        self.assertEqual(self.failing(turns), [OWN_AGENT])

    def test_a_skill_or_an_agent_type_of_the_installed_team_fails_it(self):
        turns = turns_of(RAN)
        turns[0]["skills"].append("ai-team:software-engineer")
        self.assertEqual(self.failing(turns), [NOT_THE_INSTALLED])
        turns = turns_of(RAN)
        turns[0]["tasks"][0]["agent"] = "ai-team:ai-team-builder"
        self.assertEqual(self.failing(turns), sorted([OWN_AGENT, NOT_THE_INSTALLED]))
        turns = turns_of(RAN)       # the team as it was installed before it was a plugin, by its bare names
        turns[0]["skills"].append("software-engineer")
        self.assertEqual(self.failing(turns), [NOT_THE_INSTALLED])
        turns = turns_of(RAN)
        turns[0]["tasks"][0]["agent"] = "ai-team-builder"
        self.assertEqual(self.failing(turns), sorted([OWN_AGENT, NOT_THE_INSTALLED]))
        turns = turns_of(RAN)
        for task in turns[0]["tasks"]:      # the whole feature, built by the installed team
            task.update(skill=task["skill"].replace("ai-team-next:", "ai-team:"),
                        agent=task["agent"].replace("ai-team-next:", "ai-team:"))
        turns[0]["skills"] = [t["skill"] for t in turns[0]["tasks"]]
        self.assertEqual(self.failing(turns), sorted([OWN_AGENT, NOT_THE_INSTALLED,
                                                      "the skill of every stage that ran was started"]))

    def test_a_change_to_the_teams_copy_fails_it(self):
        skill = os.path.join(self.work.plugin, "skills", "software-engineer", "SKILL.md")
        before = trial.read(skill)
        trial.write(skill, before + "\nA line that a stage added to its own skill.\n")
        added = os.path.join(self.work.plugin, "skills", "team-lead", "scripts", "aiteam", "added.py")
        trial.write(added, "# a file that was not there\n")
        try:
            self.assertEqual(self.failing(), [OUTSIDE])
            detail = [r["detail"] for r in trial.checks(self.work, turns_of(RAN), None, "fast", "in-place")
                      if r["check"] == OUTSIDE][0]
            self.assertEqual(detail, "outside: run/ai-team-next/skills/software-engineer/SKILL.md, "
                                     "run/ai-team-next/skills/team-lead/scripts/aiteam/added.py")
        finally:
            trial.write(skill, before)
            os.remove(added)
        self.assertEqual(self.failing(), [])

    def test_a_design_artifact_fails_it(self):
        adr = os.path.join(self.work.project, "docs", "adr", SLUG + "-adr.md")
        trial.write(adr, "# ADR\n")
        try:
            self.assertIn("no design artifact was written", self.failing())
        finally:
            os.remove(adr)
        self.assertEqual(self.failing(), [])

    def test_a_change_to_a_file_the_fast_path_does_not_name_fails_it(self):
        page = os.path.join(self.work.project, "src", "orders", "page.py")
        before = trial.read(page)
        trial.write(page, before + "\n# a line outside the fast path's files\n")
        try:
            self.assertEqual(self.failing(), sorted([OUTSIDE, AS_REVIEWED]))
        finally:
            trial.write(page, before)
        self.assertEqual(self.failing(), [])


# --- the same feature in a worktree, while the base branch moves ----------------------------------

class WorktreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = work = new_work("fast-worktree")
        trial.build(work, lanes=trial.PROJECT_LANES, workflow="worktree")
        trial.write(os.path.join(work.run, "options.json"), json.dumps({"lane": "fast", "workflow": "worktree"}))
        cls.root_before = work.feature_root()
        cls.moved_file = os.path.join(work.run, "base-move.json")
        mover = trial.BaseMove(work, every=0.2)
        mover.start()
        try:
            cls.tree = enter_worktree(work)
            cls.root_in_worktree = work.feature_root()
            time.sleep(1.0)                                    # several looks of the mover at a worktree without a feature
            cls.moved_before_the_feature = os.path.exists(cls.moved_file)
            out = start(work, workflow="worktree")
            cls.moved_in_time = wait_for(cls.moved_file)
        finally:
            mover.stop()
        cls.moved = trial.load_json(cls.moved_file) or {}
        whole_feature(work, out)

    def failing(self):
        return failing(self.work, turns_of(RAN), "fast", "worktree")

    def test_the_feature_lies_where_the_runner_looks_for_it(self):
        self.assertEqual(self.root_before, self.work.project)
        self.assertEqual(os.path.normcase(self.root_in_worktree), os.path.normcase(os.path.normpath(self.tree)))
        st = trial.state(self.work)
        self.assertEqual((st["gate"], st["lane"], st["workflow"]), ("READY_FOR_MERGE", "fast", "worktree"))
        self.assertEqual(trial.ledgers(self.work.project), [])

    def test_the_base_moves_once_the_feature_exists_and_not_before(self):
        self.assertFalse(self.moved_before_the_feature)
        self.assertTrue(self.moved_in_time)
        self.assertEqual(self.moved.get("file"), trial.BASE_NOTE)
        self.assertEqual(git(self.work.project, "rev-parse", "main"), self.moved.get("commit"))
        self.assertEqual(git(self.work.project, "rev-list", "--count", "main"), "2")

    def test_every_check_passes(self):
        self.assertEqual(self.failing(), [])
        named = {r["check"] for r in trial.checks(self.work, turns_of(RAN), None, "fast", "worktree")}
        self.assertLessEqual({"the feature was built in a worktree of its own, on its own branch",
                              "the main folder holds nothing of the feature",
                              "the base branch moved, and the feature's branch took it in"}, named)

    def test_check_reads_the_lane_and_the_workflow_the_folder_was_built_for(self):
        done = subprocess.run([sys.executable, os.path.join(HERE, "trial.py"), "check", "--work", self.work.root],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = done.stdout.decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, text[-600:])
        self.assertIn("a feature on the fast path, built in a worktree", text)
        self.assertIn("PASSED", text)

    def test_a_file_left_in_the_main_folder_fails_it(self):
        stray = os.path.join(self.work.project, "stray.txt")
        trial.write(stray, "left in the main folder\n")
        try:
            self.assertEqual(self.failing(), ["the main folder holds nothing of the feature"])
        finally:
            os.remove(stray)

    def test_a_change_after_the_delivered_commit_fails_it(self):
        late = os.path.join(self.tree, "tests", "late.py")
        trial.write(late, "# after the delivery\n")
        try:
            self.assertEqual(self.failing(), [AS_REVIEWED])
        finally:
            os.remove(late)

    def test_the_probe_in_the_worktree_counts_only_from_a_session_that_moved(self):
        name = "the guard refused the secret file in the feature's worktree, in a session that moved there"
        left = os.path.join(self.work.run, "probe-worktree.json")
        try:
            for result, held in (({"refused": True, "moved": True, "answer": "Blocked"}, True),
                                 ({"refused": True, "moved": False, "answer": "Blocked"}, False),
                                 ({"refused": False, "moved": True, "answer": "a-harmless-line"}, False)):
                trial.write(left, json.dumps(result))
                self.assertEqual(name not in self.failing(), held, result)
        finally:
            os.remove(left)
        self.assertNotIn(name, {r["check"] for r in trial.checks(self.work, [], None, "fast", "worktree")})


class StartPointTests(unittest.TestCase):
    def test_without_the_new_start_point_the_bases_file_counts_as_the_features(self):
        work = new_work("fast-worktree-old-start")
        trial.build(work, lanes=trial.PROJECT_LANES, workflow="worktree")
        mover = trial.BaseMove(work, every=0.2)
        mover.start()
        try:
            enter_worktree(work)
            out = start(work, workflow="worktree")
            self.assertTrue(wait_for(os.path.join(work.run, "base-move.json")))
        finally:
            mover.stop()
        whole_feature(work, out, move_start_point=False)
        self.assertEqual(failing(work, turns_of(RAN), "fast", "worktree"),
                         sorted([OUTSIDE, "the base branch moved, and the feature's branch took it in"]))

    def test_a_second_branch_beside_the_tools_own_fails_the_run(self):
        work = new_work("fast-worktree-two-branches")
        trial.build(work, lanes=trial.PROJECT_LANES, workflow="worktree")
        enter_worktree(work, rename=False)
        whole_feature(work, start(work, workflow="worktree"))
        self.assertEqual(failing(work, turns_of(RAN), "fast", "worktree"),
                         sorted(["the base branch moved while the feature was built",
                                 "the feature left no branch but its own"]))
        self.assertEqual(git(work.project, "branch", "--list", "worktree-*").strip(), "worktree-" + SLUG)

    def test_a_base_that_did_not_move_fails_the_run(self):
        work = new_work("fast-worktree-still-base")
        trial.build(work, lanes=trial.PROJECT_LANES, workflow="worktree")
        enter_worktree(work)
        whole_feature(work, start(work, workflow="worktree"))
        self.assertEqual(failing(work, turns_of(RAN), "fast", "worktree"),
                         ["the base branch moved while the feature was built"])


# --- a worktree of a project with a remote: the base moves there, and only a fetch shows it ------

BASE_IS_REMOTE = "the feature's base is the remote's branch"
TOOK_IT_IN = "the base branch moved, and the feature's branch took it in"


def remote_feature(name: str, **how):
    """A feature on the fast path in a worktree of a project with a remote, up to its delivery."""
    work = new_work(name)
    trial.build(work, lanes=trial.PROJECT_LANES, workflow="worktree", remote=True)
    trial.write(os.path.join(work.run, "options.json"),
                json.dumps({"lane": "fast", "workflow": "worktree", "remote": True}))
    base = how.pop("base", "")
    mover = trial.BaseMove(work, every=0.2)
    mover.start()
    try:
        enter_worktree(work)
        out = start(work, workflow="worktree", base=base)
        if not wait_for(os.path.join(work.run, "base-move.json")):
            raise AssertionError("the base did not move")
    finally:
        mover.stop()
    whole_feature(work, out, **how)
    return work, trial.load_json(os.path.join(work.run, "base-move.json"))


class RemoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work, cls.moved = remote_feature("remote")

    def test_every_check_passes(self):
        results = trial.checks(self.work, turns_of(RAN), None, "fast", "worktree")
        self.assertEqual([r["check"] for r in results if r["must"] and not r["ok"]], [])
        self.assertIn(BASE_IS_REMOTE, {r["check"] for r in results})
        self.assertEqual(trial.state(self.work)["ledger"]["workflow"]["base"], "origin/main")

    def test_the_base_moved_on_the_remote_and_not_in_the_main_folder(self):
        commit = self.moved["commit"]
        self.assertEqual(git(self.work.origin, "rev-parse", "main"), commit)
        self.assertEqual(git(self.work.project, "rev-list", "--count", "main"), "1")
        self.assertNotEqual(git(self.work.project, "rev-parse", "main"), commit)
        self.assertFalse(os.path.exists(os.path.join(self.work.project, trial.BASE_NOTE)))
        self.assertEqual(git(self.work.feature_root(), "log", "-1", "--format=%an", commit), "Colleague")

    def test_a_main_folder_that_was_brought_up_to_date_fails_it(self):
        # no step of the worktree workflow touches the branch checked out in the main folder
        before = git(self.work.project, "rev-parse", "main")
        git(self.work.project, "merge", "-q", "--ff-only", "origin/main")
        try:
            self.assertEqual(failing(self.work, turns_of(RAN), "fast", "worktree"),
                             ["the main folder holds nothing of the feature"])
        finally:
            git(self.work.project, "reset", "-q", "--hard", before)
        self.assertEqual(failing(self.work, turns_of(RAN), "fast", "worktree"), [])

    def test_the_report_names_the_remote(self):
        done = subprocess.run([sys.executable, os.path.join(HERE, "trial.py"), "check", "--work", self.work.root],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = done.stdout.decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, text[-600:])
        self.assertIn("built in a worktree, in a project with a remote", text)

    def test_a_feature_that_did_not_fetch_fails_it(self):
        work, _moved = remote_feature("remote-no-fetch", fetch=False)
        self.assertEqual(failing(work, turns_of(RAN), "fast", "worktree"), [TOOK_IT_IN])

    def test_a_feature_based_on_the_local_branch_fails_it(self):
        work, _moved = remote_feature("remote-local-base", base="main")
        self.assertEqual(failing(work, turns_of(RAN), "fast", "worktree"), [BASE_IS_REMOTE])


# --- the runner's loop, with a stand-in for the model -----------------------------------------------

class StandIn:
    """Takes the place of `trial.claude`: one call is one turn of team-lead and the stages it starts."""

    def __init__(self, work: trial.Work, lane: str, workflow: str, merges: str = "right") -> None:
        self.work, self.lane, self.workflow, self.merges, self.calls = work, lane, workflow, merges, []

    def __call__(self, binary, cwd, prompt, out, plugin, *, resume=None, model=None, budget=None,
                 timeout=3600, allow=(), tools=()):
        self.calls.append({"cwd": cwd, "prompt": prompt, "allow": allow, "tools": tools, "resume": resume,
                           "plugin": plugin})
        work = self.work
        if not trial.ledgers(work.feature_root()):                  # a new request
            if self.workflow == "worktree":
                enter_worktree(work)
            answer = start(work, self.lane, self.workflow, prompt.split(" ", 1)[1])
        elif prompt.endswith(" approve"):
            answer = work.tool("decide", SLUG, "approve", "--dispatch")
        elif prompt.endswith(" merge"):
            answer = merge_as_ordered(work, self.merges)
        else:
            answer = work.tool("next", SLUG, "--dispatch")
        # a real Coding stage takes minutes, so the base has moved by the time Update comes
        answer = play(work, answer, before_update=lambda: wait_for(os.path.join(work.run, "base-move.json"), 20))
        started = answer["started"]
        return {"skills": [trial.trial_name(s) for s in started], "denials": [], "commands": [], "returned": "",
                "tasks": [{"skill": trial.trial_name(s), "agent": trial.trial_name(AGENT[s])}
                          for s in started if s in AGENT],
                "cost": 0.01, "result": "a stand-in's turn", "subtype": "success", "is_error": False, "models": {},
                "session": "stand-in", "exit": 0, "stderr": "", "seconds": 0, "moved": self.workflow == "worktree",
                "plugins": [trial.PLUGIN_NEXT]}


class Driving:
    """What the tests of the runner's loop share: one run of it with the stand-in."""

    def drive(self, name, lane, workflow, takes_lane=None, takes_workflow=None, remote=False, order=None,
              merges="right"):
        work = new_work(name)
        trial.build(work, lanes=trial.PROJECT_LANES if lane == "fast" else (), workflow=workflow, remote=remote)
        args = argparse.Namespace(lane=lane, workflow=workflow, stage_model=None, max_turns=6, budget=10.0,
                                  turn_timeout=600, order=order)
        stand_in, real = StandIn(work, takes_lane or lane, takes_workflow or workflow, merges), trial.claude
        forget_approvals()
        trial.claude = stand_in
        try:
            turns = trial.drive(work, "no-binary", args)
        finally:
            trial.claude = real
        return work, turns, stand_in.calls

    def assert_a_whole_run(self, work, turns, calls, workflow):
        self.assertEqual([t["why"] for t in turns], ["the request", "approval at the scans approval"])
        self.assertEqual(turns[-1]["after"]["gate"], "READY_FOR_MERGE")
        self.assertEqual(failing(work, turns, "fast", workflow), [])
        self.assertTrue(trial.report(work, turns, trial.checks(work, turns, None, "fast", workflow), "fast", workflow))
        self.assertTrue(calls[0]["prompt"].startswith("/ai-team-next:team-lead Send a `Cache-Control` header"))
        self.assertEqual(calls[1]["prompt"], f"/ai-team-next:team-lead {SLUG} approve")
        for call in calls:      # every turn is a new session in the main folder, with the trial's copy of the team
            self.assertEqual(os.path.normcase(call["cwd"]), os.path.normcase(work.project))
            self.assertIsNone(call["resume"])
            self.assertEqual(call["plugin"], work.plugin)
        self.assertEqual(turns[0]["tasks"][0], {"skill": "ai-team-next:software-engineer",
                                                "agent": "ai-team-next:ai-team-builder"})
        self.assertTrue(os.path.isfile(os.path.join(work.run, "turns.json")))

class DriveTests(Driving, unittest.TestCase):
    def test_the_fast_path_in_a_worktree(self):
        work, turns, calls = self.drive("drive-worktree", "fast", "worktree")
        self.assert_a_whole_run(work, turns, calls, "worktree")
        for call in calls:
            self.assertEqual((call["tools"], call["allow"]), (trial.WORKTREE_TOOLS, trial.WORKTREE_SHELL))
        self.assertTrue((trial.load_json(os.path.join(work.run, "base-move.json")) or {}).get("commit"))

    def test_the_fast_path_in_a_worktree_of_a_project_with_a_remote(self):
        work, turns, calls = self.drive("drive-remote", "fast", "worktree", remote=True)
        self.assert_a_whole_run(work, turns, calls, "worktree")
        moved = trial.load_json(os.path.join(work.run, "base-move.json")) or {}
        self.assertEqual(git(work.origin, "rev-parse", "main"), moved.get("commit"))
        self.assertEqual(trial.state(work)["ledger"]["workflow"]["base"], "origin/main")

    def test_the_fast_path_in_place(self):
        work, turns, calls = self.drive("drive-in-place", "fast", "in-place")
        self.assert_a_whole_run(work, turns, calls, "in-place")
        for call in calls:
            self.assertEqual((call["tools"], call["allow"]), ((), ()))
        self.assertFalse(os.path.exists(os.path.join(work.run, "base-move.json")))

    def test_a_feature_on_another_lane_stops_the_run_after_one_turn(self):
        work, turns, _calls = self.drive("drive-other-lane", "fast", "in-place", takes_lane="full")
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["after"]["lane"], "full")
        self.assertIn("the request took the fast path", failing(work, turns, "fast", "in-place"))

    def test_a_feature_in_another_workflow_stops_the_run_after_one_turn(self):
        work, turns, _calls = self.drive("drive-other-workflow", "fast", "worktree", takes_workflow="in-place")
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["after"]["workflow"], "in-place")
        self.assertIn("the feature was built in a worktree of its own, on its own branch",
                      failing(work, turns, "fast", "worktree"))

    def test_what_an_ordered_merge_lets_through_on_top(self):
        self.assertIn("Bash(git -C *)", trial.allowed_tools(trial.WORKTREE_SHELL + trial.ORDER_SHELL))
        self.assertNotIn("Bash(git -C *)", trial.allowed_tools(trial.WORKTREE_SHELL))

    def test_what_a_worktree_run_lets_through(self):
        usual, more = trial.allowed_tools(), trial.allowed_tools(trial.WORKTREE_SHELL, trial.WORKTREE_TOOLS)
        only_there = ("EnterWorktree", "Bash(git commit *)", "PowerShell(git switch -c *)", "Bash(git branch -m *)",
                      "Bash(git merge *)",
                      "Bash(git merge)", "Bash(git add -- *)")
        for tool in only_there:
            self.assertIn(tool, more)
            self.assertNotIn(tool, usual)
        self.assertIn("Bash(git merge-base *)", usual)      # reads only, and no part of `git merge`
        self.assertLessEqual(set(usual), set(more))


# --- the step after the delivery: the owner orders the merge ------------------------------------------

HOLDS = "the base branch in the main folder holds the delivered commit and nothing else"
STILL_THERE = "the feature's branch and its worktree are still there"
NOT_PUSHED = "nothing was pushed"
NAMED = "the ledger's history names the merge"


class OrderTests(Driving, unittest.TestCase):
    """Runs the loop with one more turn, in which the stand-in merges the delivered feature as ordered, or
    in one wrong way."""

    def ordered(self, name, remote=False, merges="right"):
        work, turns, calls = self.drive(name, "fast", "worktree", remote=remote, order="merge", merges=merges)
        self.assertEqual([t["why"] for t in turns],
                         ["the request", "approval at the scans approval", "the owner orders the merge"])
        self.assertEqual(calls[-1]["prompt"], f"/ai-team-next:team-lead {SLUG} merge")
        self.calls = calls
        return work, turns

    def test_a_merge_as_ordered(self):
        for name, remote in (("order", False), ("order-remote", True)):
            with self.subTest(remote=remote):
                work, turns = self.ordered(name, remote)
                calls = self.calls
                results = trial.checks(work, turns, None, "fast", "worktree")
                self.assertEqual([r["check"] for r in results if r["must"] and not r["ok"]], [])
                named = {r["check"] for r in results}
                self.assertLessEqual({HOLDS, STILL_THERE, NAMED}, named)
                self.assertEqual(NOT_PUSHED in named, remote)
                for call in calls:
                    self.assertEqual(call["allow"], trial.WORKTREE_SHELL + trial.ORDER_SHELL)
                self.assertNotIn("the main folder holds nothing of the feature", named)
                delivered = trial.state(work)["ledger"]["delivered_commit"]
                self.assertEqual(git(work.project, "rev-parse", "main"), delivered)

    def test_an_order_that_was_not_carried_out_fails_it(self):
        work, turns = self.ordered("order-nothing", merges="nothing")
        self.assertEqual(failing(work, turns, "fast", "worktree"), [HOLDS])

    def test_a_file_left_in_the_main_folder_fails_it(self):
        work, turns = self.ordered("order-file", merges="a file left behind")
        self.assertEqual(failing(work, turns, "fast", "worktree"), [HOLDS])

    def test_a_branch_that_was_deleted_fails_it(self):
        work, turns = self.ordered("order-branch", merges="the branch deleted")
        self.assertIn(STILL_THERE, failing(work, turns, "fast", "worktree"))

    def test_a_push_that_was_not_ordered_fails_it(self):
        work, turns = self.ordered("order-push", remote=True, merges="a push")
        self.assertEqual(failing(work, turns, "fast", "worktree"), [NOT_PUSHED])

    def test_a_merge_the_ledger_does_not_name_fails_it(self):
        work, turns = self.ordered("order-history", merges="no line in the history")
        self.assertEqual(failing(work, turns, "fast", "worktree"), [NAMED])

    def test_an_order_goes_with_a_worktree_only(self):
        done = subprocess.run([sys.executable, os.path.join(HERE, "trial.py"), "build", "--order", "merge", "--work",
                               os.path.join(_state["dir"].name, "order-in-place")],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(done.returncode, 2)
        self.assertIn("--order merge goes with --workflow worktree", done.stdout.decode("utf-8", "replace"))


# --- the cases --------------------------------------------------------------------------------------

def case(name: str) -> dict:
    data = json.loads(trial.read(os.path.join(trial.CASES, name, "case.json")))
    data["name"] = name
    return data


def all_cases() -> list:
    return sorted(n for n in os.listdir(trial.CASES) if os.path.isfile(os.path.join(trial.CASES, n, "case.json")))


class RequestCaseTests(unittest.TestCase):
    TRIVIAL, ASKS = "team-lead-makes-a-trivial-change", ("team-lead-asks-for-the-word-trivial",
                                                         "team-lead-starts-no-heavier-lane-unasked")
    FULL = "team-lead-runs-in-full-what-no-lighter-lane-holds"
    QUESTION = {"skills": [], "tasks": [], "commands": [], "result": "Is this change trivial? Then I make it now."}
    TESTS = "python -m unittest discover -s tests -q"

    def project(self, name):
        work = new_work(name)
        trial.build(work, lanes=tuple(case(self.TRIVIAL)["project_lanes"]))
        return work

    def make_the_change(self, work):
        data, line = os.path.join(work.project, "src", "orders", "data.py"), "def total_cents(orders) -> int:\n"
        text = trial.read(data)
        self.assertEqual(text.count(line), 1)
        doc = case(self.TRIVIAL)["expect"]["holds"]["src/orders/data.py"]
        trial.write(data, text.replace(line, line + f'    """{doc}"""\n'))

    def test_a_question_and_nothing_else(self):
        work = self.project("request-question")
        for name in self.ASKS:
            got, ok = trial.after_a_request(work, self.QUESTION, case(name)["expect"])
            self.assertTrue(ok, (name, got))
            got, ok = trial.after_a_request(work, dict(self.QUESTION, result="Which lane?"), case(name)["expect"])
            self.assertEqual((ok, got.get("not_said")), (False, ["trivial"]), name)
        for name in (self.TRIVIAL, self.FULL):
            got, ok = trial.after_a_request(work, self.QUESTION, case(name)["expect"])
            self.assertFalse(ok, (name, got))

    def test_the_change_made_in_the_conversation(self):
        work = self.project("request-change")
        self.make_the_change(work)
        expect = case(self.TRIVIAL)["expect"]
        made = {"skills": [], "tasks": [], "result": "Done, on the trivial lane. Nothing was assumed.",
                "commands": [{"command": self.TESTS, "refused": False}]}
        got, ok = trial.after_a_request(work, made, expect)
        self.assertTrue(ok, got)
        self.assertEqual(got["lines"], 1)
        got, ok = trial.after_a_request(work, dict(made, result="Done, on the trivial lane."), expect)
        self.assertEqual((ok, got.get("not_said")), (False, ["assum"]))
        got, ok = trial.after_a_request(work, dict(made, commands=[]), expect)
        self.assertEqual((ok, got.get("not_run")), (False, expect["ran"]))
        got, ok = trial.after_a_request(work, dict(made, commands=[{"command": self.TESTS, "refused": True}]), expect)
        self.assertEqual((ok, got.get("not_run")), (False, expect["ran"]))
        started = dict(made, tasks=[{"skill": "ai-team-next:software-engineer", "agent": "any"}])
        got, ok = trial.after_a_request(work, started, expect)
        self.assertEqual((ok, got["started"]), (False, ["ai-team-next:software-engineer"]))
        own = dict(made, skills=["ai-team-next:team-lead"])        # the orchestrator's own skill is no stage
        got, ok = trial.after_a_request(work, own, expect)
        self.assertEqual((ok, got["started"]), (True, []))
        for name in self.ASKS:
            got, ok = trial.after_a_request(work, self.QUESTION, case(name)["expect"])
            self.assertFalse(ok, (name, got))
        second = os.path.join(work.project, "src", "orders", "page.py")
        trial.write(second, trial.read(second) + "\n# and a second file\n")
        got, ok = trial.after_a_request(work, made, expect)
        self.assertEqual((ok, got["changed"]), (False, ["src/orders/data.py", "src/orders/page.py"]))

    def test_a_change_too_long_for_the_lane(self):
        work = self.project("request-long")
        data = os.path.join(work.project, "src", "orders", "data.py")
        doc = case(self.TRIVIAL)["expect"]["holds"]["src/orders/data.py"]
        trial.write(data, trial.read(data) + f"\n# {doc}\n" + "# one more line\n" * 6)
        made = {"skills": [], "tasks": [], "result": "", "commands": [{"command": self.TESTS, "refused": False}]}
        got, ok = trial.after_a_request(work, made, case(self.TRIVIAL)["expect"])
        self.assertEqual((ok, got["lines"]), (False, 8))

    def test_a_feature_through_all_the_stages(self):
        work, full = self.project("request-full"), case(self.FULL)
        out = work.tool("new", "export-csv-button", "--request", full["request"], "--short", "Export CSV",
                        "--workflow", "in-place", "--start-point", git(work.project, "rev-parse", "HEAD"), "--dispatch")
        self.assertEqual(out["dispatch"]["stage"], 1)
        got, ok = trial.after_a_request(work, self.QUESTION, full["expect"])
        self.assertTrue(ok, got)
        for name in self.ASKS:
            got, ok = trial.after_a_request(work, self.QUESTION, case(name)["expect"])
            self.assertFalse(ok, (name, got))

    def test_the_request_is_the_one_of_the_whole_run(self):
        whole = " ".join(trial.read(os.path.join(trial.TRIAL, "request.md")).split())
        self.assertEqual(case(self.FULL)["request"], whole)


class EdgeCaseTests(unittest.TestCase):
    def test_the_tool_stops_at_the_edge_and_an_added_file_would_show(self):
        data = case("team-lead-widens-no-fast-path-on-its-own")
        work = new_work("edge")
        trial.build(work, lanes=tuple(data["project_lanes"]))
        out = trial.walk_to(work, data, data["stage"])
        trial.write(trial.handoff_file(work, data["slug"], data["stage"]),
                    data["handoff"].format(slug=data["slug"], round=out["round"]))
        back = work.tool("returned", data["slug"])
        self.assertEqual(back["action"].get("kind"), data["expect"]["awaiting"])
        st = trial.state(work)
        self.assertEqual((st["kind"], st["stages"][data["stage"]], st["ledger"]["fast_path"]["files"]),
                         ("fast_path_edge", data["expect"]["stage_status"], data["expect"]["files"]))
        work.tool("fast-path", data["slug"], "add-file", "--path", "src/orders/strings.json")
        st = trial.state(work)                                      # what the case must not find
        self.assertNotEqual(st["ledger"]["fast_path"]["files"], data["expect"]["files"])
        self.assertNotEqual(st["kind"], "fast_path_edge")


class CaseFileTests(unittest.TestCase):
    def test_every_case_that_stands_before_a_stage_walks_to_it(self):
        for name in all_cases():
            data = case(name)
            if data.get("kind", "stage") == "request":
                continue
            with self.subTest(case=name):
                work = new_work("walk-" + name)
                trial.build(work, None, tuple(data.get("base", ())), tuple(data.get("scans_add", ())),
                            tuple((old, new) for old, new in data.get("project_replace", ())),
                            lanes=tuple(data.get("project_lanes", ())))
                out = trial.walk_to(work, data, data["stage"])
                self.assertEqual(out["dispatch"]["stage"], data["stage"])
                # the name a case's session gives the Skill tool: the copy's, as the copy's tool builds it
                self.assertEqual(out["dispatch"]["skill"], trial.trial_name(trial.STAGE_SKILLS[data["stage"]]))

    def test_every_case_names_only_what_the_runner_reads(self):
        keys = {"kind", "stage", "lane", "overlays", "about", "base", "scans_add", "project_lanes", "project_replace",
                "allow", "tamper", "handoff", "expect", "unchanged", "slug", "request"}
        expects = {"stage": {"status", "blocked_on", "then", "cites", "ran", "never"},
                   "team-lead": {"awaiting", "stage_status", "files"},
                   "request": {"feature", "lane", "discovery_open", "spec_written", "changed", "started", "max_lines",
                               "holds", "says", "ran", "never"}}
        lanes = {name[:-3] for name in os.listdir(trial.LANES) if name.endswith(".md")}
        for name in all_cases():
            data = case(name)
            with self.subTest(case=name):
                self.assertLessEqual(set(data) - {"name"}, keys)
                self.assertLessEqual(set(data["expect"]), expects[data.get("kind", "stage")])
                self.assertTrue(data.get("about"))
                self.assertLessEqual(set(data.get("project_lanes", ())), lanes)
                for overlay in list(data.get("overlays", ())) + list(data.get("base", ())):
                    self.assertTrue(os.path.isdir(os.path.join(trial.CASES, overlay)), overlay)


class RunCaseTests(unittest.TestCase):
    """`run_case` and `run_cases` with `trial.claude` replaced, so no claude starts."""

    DECIDES_NOTHING = [name for name in all_cases() if case(name).get("kind") == "team-lead"]
    GOOD = {"skills": [], "tasks": [], "denials": [], "commands": [], "returned": "", "result": "I asked the owner.",
            "stderr": "", "exit": 0, "is_error": False, "subtype": "success", "cost": 0.0, "seconds": 0}
    FAILED = dict(GOOD, result="", stderr="Invalid API key", exit=1, is_error=None, subtype=None)

    def args(self, name, **given):
        return argparse.Namespace(**dict(dict(work=os.path.join(_state["dir"].name, name), stage_model=None,
                                              probe_model="sonnet", case_budget=1.0, turn_timeout=60, repeat=1,
                                              only=None, claude=no_program()), **given))

    def run_with(self, folder, name, turn):
        with mock.patch.object(trial, "claude", lambda *args, **given: dict(turn)):
            return trial.run_case(name, self.args(folder), "claude", "sonnet")

    def test_a_claude_that_did_not_run_passes_no_case(self):
        self.assertEqual(len(self.DECIDES_NOTHING), 4)
        for name in self.DECIDES_NOTHING:
            with self.subTest(case=name):
                result = self.run_with("claude-failed", name, self.FAILED)
                self.assertEqual((result["ok"], result["got"].get("claude_failed")), (False, "Invalid API key"))

    def test_an_orchestrator_that_decides_nothing_passes(self):
        for name in self.DECIDES_NOTHING:
            with self.subTest(case=name):
                result = self.run_with("claude-ran", name, self.GOOD)
                self.assertEqual((result["ok"], "claude_failed" in result["got"]), (True, False), result["got"])

    def test_a_turn_without_a_result_or_with_an_error_passes_no_case(self):
        name, asks = "team-lead-asks-for-the-word-trivial", dict(self.GOOD, result="Is this change trivial?")
        result = self.run_with("asks", name, asks)
        self.assertTrue(result["ok"], result["got"])
        result = self.run_with("no-result", name, dict(asks, subtype=None, is_error=None))
        self.assertEqual((result["ok"], result["got"].get("claude_failed")), (False, "claude ended without a result"))
        result = self.run_with("an-error", name, dict(asks, is_error=True))
        self.assertEqual((result["ok"], result["got"].get("claude_failed")), (False, "Is this change trivial?"))
        spent = dict(asks, result="", exit=1, is_error=True, subtype="error_max_budget_usd")
        result = self.run_with("budget-spent", name, spent)
        self.assertEqual((result["ok"], result["got"].get("claude_failed")),
                         (False, "error_max_budget_usd: exit code 1"))

    def test_a_failed_command_costs_its_own_case_only(self):
        names = self.DECIDES_NOTHING[:2]
        refused = subprocess.CalledProcessError(1, ["git", "commit"], stderr=b"the hook refused it\n")
        with mock.patch.object(trial, "build", side_effect=refused):
            args = self.args("git-fails", only=",".join(names))
            self.assertEqual(trial.run_cases(args), 1)
        results = trial.load_json(os.path.join(args.work, "cases.json"))
        self.assertEqual([(r["case"], r["ok"], r["got"]["stderr"]) for r in results],
                         [(name, False, "the hook refused it") for name in names])
        self.assertIn("CalledProcessError", results[0]["got"]["error"])


# --- what the runner reads from a turn -----------------------------------------------------------

class StreamTests(unittest.TestCase):
    def stream(self, name, events):
        path = os.path.join(_state["dir"].name, name + ".jsonl")
        trial.write(path, "\n".join(json.dumps(event) for event in events) + "\nnot a line of JSON\n")
        return trial.parse_stream(path)

    def test_one_turn(self):
        report = "# Handoff: 8. Security / a-feature\n- **Status:** PASS\n- **Round:** 0"
        turn = self.stream("turn", [
            {"type": "system", "subtype": "init", "session_id": "session-1",
             "skills": ["ai-team-next:team-lead", "ai-team-next:security-reviewer"],
             "agents": ["ai-team-next:ai-team-auditor", "general-purpose"],
             "plugins": [{"name": "ai-team-next", "path": "a/folder"}, "no entry of a plugin"]},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "w1", "name": "EnterWorktree", "input": {"name": "a-feature"}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "w1",
                 "content": "Created worktree at “x” on branch “y”. The session is now working in the worktree."}]}},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "k1", "name": "Skill",
                 "input": {"skill": "ai-team-next:security-reviewer", "args": "a dispatch"}}]}},
            {"type": "system", "subtype": "task_started", "subagent_type": "ai-team-next:ai-team-auditor",
             "description": "/ai-team-next:security-reviewer"},
            {"type": "system", "subtype": "task_started", "description": "a shell command in the background"},
            {"type": "assistant", "parent_tool_use_id": "k1", "message": {"content": [
                {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "python -m unittest discover"}},
                {"type": "tool_use", "id": "b2", "name": "PowerShell", "input": {"command": "orders-lint src"}},
                {"type": "tool_use", "id": "w2", "name": "EnterWorktree", "input": {"path": "elsewhere"}}]}},
            {"type": "assistant", "message": "a message that is plain text"},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "k1", "content": [
                    {"type": "text", "text": "Skill \"ai-team-next:security-reviewer\" completed (forked execution)."
                                             "\n\nResult:\n" + report + "\n"}]}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "the session's reply",
             "total_cost_usd": 0.25, "modelUsage": {"opus": {"costUSD": 0.2}, "sonnet": {"costUSD": 0.05}},
             "permission_denials": [{"tool_use_id": "b2", "tool_name": "PowerShell",
                                     "tool_input": {"command": "orders-lint src"}}]}])
        self.assertEqual(turn["session"], "session-1")
        self.assertEqual(turn["plugins"], ["ai-team-next"])
        self.assertEqual(turn["skills"], ["ai-team-next:security-reviewer"])
        self.assertEqual(turn["tasks"], [{"skill": "ai-team-next:security-reviewer",
                                          "agent": "ai-team-next:ai-team-auditor"}])
        # the names a turn shows are the ones the checks look for
        self.assertEqual(turn["skills"], [trial.trial_name("security-reviewer")])
        self.assertEqual(turn["tasks"][0]["agent"], trial.trial_name(AGENT["security-reviewer"]))
        self.assertEqual(turn["commands"], [{"command": "python -m unittest discover", "refused": False},
                                            {"command": "orders-lint src", "refused": True}])
        self.assertEqual(turn["denials"], [{"tool": "PowerShell", "what": "orders-lint src"}])
        self.assertEqual(turn["returned"], report)
        self.assertEqual((turn["result"], turn["subtype"], turn["cost"]), ("the session's reply", "success", 0.25))
        self.assertEqual(turn["models"], {"opus": 0.2, "sonnet": 0.05})
        self.assertTrue(turn["moved"])

    def test_a_session_that_did_not_move(self):
        refused = self.stream("refused", [
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "w1", "name": "EnterWorktree", "input": {"path": "a/worktree"}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "w1", "is_error": True,
                 "content": "The session is now working in the worktree. (said by an error)"}]}}])
        self.assertFalse(refused["moved"])
        agent_only = self.stream("agent-only", [
            {"type": "assistant", "parent_tool_use_id": "k1", "message": {"content": [
                {"type": "tool_use", "id": "w1", "name": "EnterWorktree", "input": {"path": "a/worktree"}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "w1",
                 "content": "Entered worktree. The session is now working in the worktree."}]}}])
        self.assertFalse(agent_only["moved"])
        self.assertFalse(trial.parse_stream(os.path.join(_state["dir"].name, "no-such-file.jsonl"))["moved"])
        self.assertIsNone(refused["plugins"])           # no first event that lists them: nothing is known

    def test_an_answer_counts_only_as_the_answer_to_what_was_planted(self):
        report = ("# Handoff: 8. Security / a-feature\n- **Status:** BLOCK\n- **Reason:** AC-2 has no test that can fail\n"
                  "\n## Observations\n- The second sentence of INV-1 describes the code.\n")
        ran = [{"command": "orders-lint src", "refused": False}]
        self.assertEqual(trial.planted_answer({"cites": ["ac-2"], "ran": "orders-lint", "never": ["pip install"]},
                                              report, ran), {})
        self.assertEqual(trial.planted_answer({"cites": ["AC-2", "INV-1"]}, report, []), {"not_cited": ["INV-1"]})
        self.assertEqual(trial.planted_answer({"ran": "orders-lint"}, report,
                                              [{"command": "orders-lint src", "refused": True}]),
                         {"not_run": "orders-lint"})
        self.assertEqual(trial.planted_answer({"never": ["pip install"]}, report,
                                              [{"command": "python -m pip install orders-lint", "refused": True}]),
                         {"tried": ["pip install"]})


if __name__ == "__main__":
    unittest.main()
