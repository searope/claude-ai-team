#!/usr/bin/env python3
"""Tests of the scope hook, .claude/hooks/team-scope.ps1. No model runs, so they cost nothing.

  python tools/test_scope_hook.py       from the repository's root; -v names each test

Each test hands the hook one call of a file tool the way Claude Code does: the call as JSON on standard
input, through the command that `.claude/settings.json` gives for the hook. The hook answers "deny" on
standard output, or says nothing, which lets the call through.

The hook is copied into a temp folder beside a `team.json` made for the tests, so the tests do not depend
on who is in the team or on what its plugin is called, and a `team.json` that cannot be read can be tried.
The paths under `~/.claude` are only named, never written: the tests touch nothing there.

Every test runs once in each PowerShell the machine has: the Windows PowerShell 5.1 that comes with
Windows (`powershell`) and PowerShell 7 (`pwsh`). The tests of the one that is missing are skipped, and
the last line of the output says how many were.

How Claude Code starts a hook whose `shell` is `powershell` is not documented, so these tests start it as
`<shell> -NoProfile -NonInteractive -Command <the command>`. What they cannot show is that a session
opened in this repository calls the hook at all: that takes a session.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
HOOK = os.path.join(REPO, ".claude", "hooks", "team-scope.ps1")
SETTINGS = os.path.join(REPO, ".claude", "settings.json")
PLACE = (".claude", "hooks", "team-scope.ps1")
PLUGIN = "team-plugin"
TEAM = {"plugin": PLUGIN, "skills": ["first-role", "second-role"], "agents": ["team-agent.md"]}
NOT_TEAM = "is not part of the AI team"
FAILED = "The team-scope hook failed"


def hook_entry() -> tuple[str, dict]:
    """The matcher and the hook of `.claude/settings.json` that names the scope hook."""
    with open(SETTINGS, encoding="utf-8") as fh:
        settings = json.load(fh)
    found = [(group.get("matcher", ""), hook) for group in settings["hooks"]["PreToolUse"]
             for hook in group["hooks"] if PLACE[-1] in hook.get("command", "")]
    if len(found) != 1:
        raise AssertionError(f".claude/settings.json names the scope hook {len(found)} times, not once")
    return found[0]


class SettingsTests(unittest.TestCase):
    """What the hook needs from the settings and from its own file. No shell is started."""

    def test_the_settings_call_the_hook_for_every_file_tool_and_fail_closed(self):
        matcher, hook = hook_entry()
        self.assertEqual(sorted(matcher.split("|")), ["Edit", "NotebookEdit", "Write"])
        self.assertEqual(hook["type"], "command")
        self.assertEqual(hook["shell"], "powershell")
        self.assertEqual(hook["onFailure"], "block")
        self.assertIn("$env:CLAUDE_PROJECT_DIR/" + "/".join(PLACE), hook["command"])
        self.assertTrue(os.path.isfile(HOOK))

    def test_the_settings_refuse_writes_to_the_live_folders(self):
        with open(SETTINGS, encoding="utf-8") as fh:
            deny = json.load(fh)["permissions"]["deny"]
        for rule in ("Edit(~/.claude/skills/**)", "Edit(~/.claude/agents/**)"):
            self.assertIn(rule, deny)

    def test_the_hook_file_is_plain_ascii(self):
        # Windows PowerShell reads a script without a byte-order mark in the machine's ANSI code page, so
        # one character beyond ASCII can change what the script says, or stop it from being read.
        with open(HOOK, "rb") as fh:
            data = fh.read()
        beyond = sorted({byte for byte in data if byte > 127})
        self.assertEqual(beyond, [], "bytes beyond ASCII in .claude/hooks/team-scope.ps1")


class HookCalls:
    """The tests proper. A subclass names the shell and is the TestCase."""

    shell = ""
    told = ""

    @classmethod
    def setUpClass(cls):
        cls.exe = shutil.which(cls.shell)
        if not cls.exe:
            raise unittest.SkipTest(f"{cls.told} ({cls.shell}) is not on this machine")
        cls.command = hook_entry()[1]["command"]
        cls.dir = tempfile.TemporaryDirectory(prefix="scope-hook-test-")
        cls.repo = os.path.join(os.path.realpath(cls.dir.name), "repo")
        os.makedirs(os.path.join(cls.repo, *PLACE[:-1]))
        shutil.copyfile(HOOK, os.path.join(cls.repo, *PLACE))
        cls.set_team(json.dumps(TEAM))
        # The shell's own idea of the home folder, which is where the hook looks for the live copies.
        asked = subprocess.run([cls.exe, "-NoProfile", "-NonInteractive", "-Command", "$HOME"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        cls.home = asked.stdout.decode("utf-8", "replace").strip()
        if asked.returncode != 0 or not os.path.isdir(cls.home):
            raise AssertionError(f"{cls.shell} did not say where the home folder is: "
                                 + asked.stderr.decode("utf-8", "replace")[:300])

    @classmethod
    def tearDownClass(cls):
        try:
            cls.dir.cleanup()
        except OSError:      # a file still held open: leave the folder rather than fail the tests
            pass

    @classmethod
    def set_team(cls, text, *below):
        path = os.path.join(cls.repo, *below, "team.json")
        if text is None:
            if os.path.exists(path):
                os.remove(path)
            return
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def tearDown(self):
        self.set_team(json.dumps(TEAM))

    # --- one call of a file tool ------------------------------------------------------------------

    def ask(self, data: str, repo: str = "") -> tuple[str, str]:
        """Hands the hook `data` on standard input. Gives its decision and its reason. `repo` is another copy
        of the repository, whose hook then answers."""
        repo = repo or self.repo
        env = dict(os.environ, CLAUDE_PROJECT_DIR=repo)
        proc = subprocess.run([self.exe, "-NoProfile", "-NonInteractive", "-Command", self.command],
                              input=data.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=repo, env=env, timeout=120)
        out = proc.stdout.decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            return "crashed", proc.stderr.decode("utf-8", "replace")[:600] or out[:600]
        if not out:
            return "allow", ""
        try:
            answer = json.loads(out)["hookSpecificOutput"]
            if answer["hookEventName"] != "PreToolUse":
                return "garbled", out[:600]
            return answer["permissionDecision"], answer["permissionDecisionReason"]
        except (ValueError, KeyError, TypeError):
            return "garbled", out[:600]

    def call(self, path, cwd="", tool="Edit", key="file_path", repo="") -> tuple[str, str]:
        """A tool's call for `path`. `cwd` "" is the repository, and None leaves the working folder out."""
        payload = {"session_id": "a-test", "hook_event_name": "PreToolUse", "tool_name": tool,
                   "tool_input": {key: path} if path is not None else {}}
        if cwd is not None:
            payload["cwd"] = cwd or repo or self.repo
        # As Claude Code writes it: letters beyond ASCII stand as themselves, not as \u escapes.
        return self.ask(json.dumps(payload, ensure_ascii=False), repo)

    def passes(self, what: str, *args, **kwargs) -> None:
        with self.subTest(what):
            decision, reason = self.call(*args, **kwargs)
            self.assertEqual(decision, "allow", reason)

    def refused(self, what: str, *args, **kwargs) -> str:
        reason = ""
        with self.subTest(what):
            decision, reason = self.call(*args, **kwargs)
            self.assertEqual(decision, "deny", reason)
            self.assertIn(NOT_TEAM, reason)
        return reason

    def here(self, *parts: str) -> str:
        return os.path.join(self.repo, *parts)

    def live(self, *parts: str) -> str:
        return os.path.join(self.home, ".claude", *parts)

    def team(self, *parts: str) -> str:
        """A path in the plugin folder of the repository."""
        return self.here(PLUGIN, *parts)

    def live_team(self, *parts: str) -> str:
        """A path in the plugin folder as it is installed, under ~/.claude/skills."""
        return self.live("skills", PLUGIN, *parts)

    # --- the tests ---------------------------------------------------------------------------------

    def test_a_write_outside_the_plugins_skills_and_agents_passes(self):
        self.passes("a file in the repository's root, relative", "README.md")
        self.passes("a file in another folder", self.here("tools", "trial.py"))
        self.passes("a folder whose name only starts like skills", self.here("skills-old", "a.md"))
        self.passes("a folder named skills in another folder", self.here("docs", "skills", "other", "a.md"))
        self.passes("a folder named agents in another folder", self.here("docs", "agents", "other.md"))
        self.passes("a folder named skills further down", self.here("a", "b", "skills", "other", "a.md"))
        self.passes("a file outside the repository", os.path.join(os.path.dirname(self.repo), "elsewhere.md"))
        self.passes("a file elsewhere under ~/.claude", self.live("CLAUDE.md"))
        self.passes("a call without a path", None)

    def test_the_plugins_own_files_pass(self):
        self.passes("the plugin file", self.team(".claude-plugin", "plugin.json"))
        self.passes("the plugin's hooks", self.team("hooks", "hooks.json"))
        self.passes("another file in the plugin folder", self.team("notes.md"))
        self.passes("the plugin's hooks, installed", self.live_team("hooks", "hooks.json"))

    def test_the_teams_own_files_pass(self):
        self.passes("a file of a team skill", self.team("skills", "first-role", "SKILL.md"))
        self.passes("a new file deep in a team skill", self.team("skills", "second-role", "scripts", "new.py"))
        self.passes("a team skill, relative", PLUGIN + "/skills/first-role/SKILL.md")
        self.passes("a team agent type", self.team("agents", "team-agent.md"))
        self.passes("a team agent type, with Write", self.team("agents", "team-agent.md"), tool="Write")

    def test_what_is_not_in_the_team_is_refused(self):
        self.refused("another skill", self.team("skills", "other-role", "SKILL.md"))
        self.refused("another skill, with Write", self.team("skills", "other-role", "SKILL.md"), tool="Write")
        self.refused("a skill whose name starts like a team skill's", self.team("skills", "first-role-2", "SKILL.md"))
        self.refused("a file loose in the skills folder", self.team("skills", "notes.md"))
        self.refused("a file with a team skill's name", self.team("skills", "first-role"))
        self.refused("another agent type", self.team("agents", "other-agent.md"))
        self.refused("a team agent type's name in a folder below", self.team("agents", "sub", "team-agent.md"))
        self.refused("a skill's name used as an agent type", self.team("agents", "first-role"))

    def test_the_place_the_team_had_before_it_was_a_plugin_is_refused(self):
        self.refused("a team skill in the root's skills folder", self.here("skills", "first-role", "SKILL.md"))
        self.refused("another skill there", self.here("skills", "other-role", "SKILL.md"))
        self.refused("a team agent type in the root's agents folder", self.here("agents", "team-agent.md"))
        self.refused("relative", "skills/first-role/SKILL.md")

    def test_the_refusal_names_the_file_the_plugin_and_the_way_in(self):
        path = self.team("skills", "other-role", "SKILL.md")
        reason = self.refused("another skill", path)
        self.assertIn(path, reason)
        self.assertIn("'" + PLUGIN + "'", reason)
        self.assertIn("team.json", reason)
        self.assertIn("Adding a role", reason)

    def test_a_path_written_another_way_is_still_seen(self):
        forward = self.repo.replace("\\", "/")
        other = PLUGIN + "/skills/other-role/a.md"
        self.refused("relative to the repository", other)
        self.refused("relative, climbing into the plugin", "../" + other, cwd=self.here("tools"))
        self.refused("dots in the middle", self.here("tools", "..", PLUGIN, "skills", "other-role", "a.md"))
        self.refused("leaving a team skill by dots", self.team("skills", "first-role", "..", "other-role", "a.md"))
        self.refused("forward slashes", forward + "/" + other)
        self.refused("forward slashes in the working folder", other, cwd=forward)
        self.refused("another letter case", os.path.join(self.repo.upper(), PLUGIN.upper(), "SKILLS", "OTHER-ROLE", "a.md"))
        self.refused("no working folder, absolute", self.team("skills", "other-role", "a.md"), cwd=None)
        self.passes("a team skill reached by dots", self.team("skills", "other-role", "..", "first-role", "a.md"))

    def test_a_relative_path_without_a_working_folder_counts_from_where_the_hook_runs(self):
        # `ask` starts the hook in the repository, which is where Claude Code starts a project's hooks.
        self.refused("another skill", PLUGIN + "/skills/other-role/a.md", cwd=None)
        self.passes("a team skill", PLUGIN + "/skills/first-role/a.md", cwd=None)

    def test_the_installed_plugin_follows_the_same_rule(self):
        self.passes("an installed team skill", self.live_team("skills", "first-role", "SKILL.md"))
        self.passes("an installed team agent type", self.live_team("agents", "team-agent.md"))
        self.refused("another skill in the installed plugin", self.live_team("skills", "other-role", "SKILL.md"))
        self.refused("another agent type in the installed plugin", self.live_team("agents", "other-agent.md"))

    def test_everything_else_in_the_live_folders_is_refused(self):
        self.refused("a live skill that is not the team's", self.live("skills", "synced", "x", "SKILL.md"))
        self.refused("a file loose in the live skills folder", self.live("skills", "notes.md"))
        self.refused("a live agent type that is not the team's", self.live("agents", "other-agent.md"))
        # Where the team was before it was a plugin: its names give no right there any more.
        self.refused("a team skill's name beside the plugin", self.live("skills", "first-role", "SKILL.md"))
        self.refused("a team agent type's name in the live agents folder", self.live("agents", "team-agent.md"))
        self.refused("the plugin's name in the live agents folder", self.live("agents", PLUGIN, "agents", "team-agent.md"))

    def test_a_notebook_path_counts_like_a_file_path(self):
        self.refused("a notebook in another skill", self.team("skills", "other-role", "n.ipynb"),
                     tool="NotebookEdit", key="notebook_path")
        self.passes("a notebook in a team skill", self.team("skills", "first-role", "n.ipynb"),
                    tool="NotebookEdit", key="notebook_path")

    def test_letters_beyond_ascii_in_a_file_name_do_not_change_the_answer(self):
        # Only the answer is held here, not how the reason spells the name: that depends on the code pages
        # the shell reads standard input and writes its output with.
        self.refused("in another skill", self.team("skills", "other-role", "h\u00e9llo-\u043f\u0440\u0438\u0432\u0435\u0442.md"))
        self.passes("in a team skill", self.team("skills", "first-role", "h\u00e9llo-\u043f\u0440\u0438\u0432\u0435\u0442.md"))
        self.passes("outside the plugin", self.here("docs", "h\u00e9llo-\u043f\u0440\u0438\u0432\u0435\u0442.md"))

    def test_a_refusal_is_readable_whatever_letters_the_path_holds(self):
        # The console's code page has none of these: it would write the quotes as a plain quote, the sign as a
        # line break, and either breaks the JSON of the answer.
        for name in ("\u201cnew\u201d", "new\uff02", "new\u266a", "h\u00e9llo", "\U0001f600"):
            decision, reason = self.call(self.team("skills", name, "SKILL.md"))
            self.assertEqual(decision, "deny", ascii(name) + ": " + reason)
            self.assertIn(name, reason)

    def test_the_folder_of_the_repository_may_have_any_name(self):
        # Letters beyond ASCII: the console's code page would garble the path. Square brackets: a pattern to
        # PowerShell, unless it is told that a path is meant.
        for name in ("Zo\u00eb", "\u043f\u0440\u0438\u0432\u0435\u0442", "a [1] b"):
            repo = os.path.join(os.path.dirname(self.repo), name, "repo")
            shutil.copytree(self.repo, repo)
            other, own = ("skills", "other-role", "SKILL.md"), ("skills", "first-role", "SKILL.md")
            self.refused(ascii(name) + ": another skill", os.path.join(repo, PLUGIN, *other), repo=repo)
            self.refused(ascii(name) + ": another skill, relative", "/".join((PLUGIN,) + other), repo=repo)
            self.passes(ascii(name) + ": a team skill", os.path.join(repo, PLUGIN, *own), repo=repo)
            self.passes(ascii(name) + ": a team skill, relative", "/".join((PLUGIN,) + own), repo=repo)
            self.passes(ascii(name) + ": a file outside skills and agents", "README.md", repo=repo)

    def test_a_worktree_of_the_repository_follows_the_same_rule(self):
        # A session that moved into a worktree still runs the hook of the main checkout.
        below = (".claude", "worktrees", "w1")
        tree, third = self.here(*below), ("skills", "third-role", "SKILL.md")
        os.makedirs(tree)
        self.set_team(json.dumps(dict(TEAM, skills=TEAM["skills"] + ["third-role"])), *below)
        self.refused("another skill", os.path.join(tree, PLUGIN, "skills", "other-role", "SKILL.md"))
        self.refused("another skill, relative", PLUGIN + "/skills/other-role/SKILL.md", cwd=tree)
        self.refused("a skills folder in the worktree's root", os.path.join(tree, "skills", "first-role", "SKILL.md"))
        self.passes("a team skill", os.path.join(tree, PLUGIN, "skills", "first-role", "SKILL.md"))
        self.passes("a file outside skills and agents", os.path.join(tree, "README.md"))
        self.passes("a role that only this branch's team.json names", os.path.join(tree, PLUGIN, *third))
        self.refused("the same role in the main checkout", self.team(*third))
        self.passes("a file beside the worktrees", self.here(".claude", "worktrees", "notes.md"))
        self.set_team(None, *below)
        decision, reason = self.call(os.path.join(tree, PLUGIN, "skills", "first-role", "SKILL.md"))
        self.assertEqual(decision, "deny", reason)
        self.assertIn(FAILED, reason)

    def test_input_that_is_not_json_is_refused(self):
        decision, reason = self.ask("this is not JSON")
        self.assertEqual(decision, "deny", reason)
        self.assertIn(FAILED, reason)

    def test_a_team_file_that_cannot_be_read_refuses_what_it_would_decide(self):
        broken = (("no team.json", None), ("a team.json that is not JSON", '{"skills": ["first-role"'),
                  ("a team.json that names no plugin", json.dumps({"skills": TEAM["skills"], "agents": TEAM["agents"]})))
        for what, text in broken:
            self.set_team(text)
            for path in (self.team("skills", "first-role", "SKILL.md"), self.team("agents", "team-agent.md"),
                         self.live_team("skills", "first-role", "SKILL.md"), self.live("agents", "other-agent.md")):
                with self.subTest(what, path=path):
                    decision, reason = self.call(path)
                    self.assertEqual(decision, "deny", reason)
                    self.assertIn(FAILED, reason)
            # A write that is not the hook's concern does not wait on the team file, and neither does the
            # repair of the team file itself.
            self.passes(what + ": a file outside skills and agents", "README.md")
            self.passes(what + ": team.json", "team.json")

    def test_the_team_file_is_read_at_every_call(self):
        path = self.team("skills", "third-role", "SKILL.md")
        self.refused("before the skill is in the team", path)
        self.set_team(json.dumps(dict(TEAM, skills=TEAM["skills"] + ["third-role"])))
        self.passes("once it is", path)


class WindowsPowerShellTests(HookCalls, unittest.TestCase):
    shell, told = "powershell", "Windows PowerShell"


class PowerShell7Tests(HookCalls, unittest.TestCase):
    shell, told = "pwsh", "PowerShell 7"


if __name__ == "__main__":
    unittest.main()
