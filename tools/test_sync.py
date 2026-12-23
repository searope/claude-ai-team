#!/usr/bin/env python3
"""Tests of sync.ps1. No model runs, so they cost nothing.

  python tools/test_sync.py             from the repository's root; -v names each test

Each test runs a copy of the script in a temp folder, beside a `team.json` and a small plugin made for the
tests, and always with `-ClaudeDir` on another temp folder: the tests touch nothing under ~/.claude.

Every test runs once in each PowerShell the machine has: the Windows PowerShell 5.1 that comes with
Windows (`powershell`) and PowerShell 7 (`pwsh`). The tests of the one that is missing are skipped, and
the last line of the output says how many were.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, "sync.ps1")
PLUGIN = "team-plugin"
TEAM = {"plugin": PLUGIN, "skills": ["first-role", "second-role"], "agents": ["team-agent.md"]}
FILES = {".claude-plugin/plugin.json": "{}\n", "hooks/hooks.json": "{}\n", "SKILL.md": "the short name\n",
         "skills/first-role/SKILL.md": "---\nname: first-role\n---\n", "skills/first-role/scripts/tool.py": "X = 1\n",
         "skills/second-role/SKILL.md": "---\nname: second-role\n---\n", "agents/team-agent.md": "an agent type\n"}
OLD_SKILL, OLD_AGENT = "skills/old-role/SKILL.md", "agents/old-agent.md"


def write(root: str, rel: str, text: str) -> None:
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


class ScriptFileTests(unittest.TestCase):
    def test_the_script_is_plain_ascii(self):
        # Windows PowerShell reads a script without a byte-order mark in the machine's ANSI code page.
        with open(SCRIPT, "rb") as fh:
            self.assertEqual(sorted({byte for byte in fh.read() if byte > 127}), [], "bytes beyond ASCII in sync.ps1")


class SyncCalls:
    """The tests proper. A subclass names the shell and is the TestCase."""

    shell = ""
    told = ""
    env: dict[str, str] = {}

    @classmethod
    def setUpClass(cls):
        cls.exe = shutil.which(cls.shell)
        if not cls.exe:
            raise unittest.SkipTest(f"{cls.told} ({cls.shell}) is not on this machine")

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="sync-test-")
        self.addCleanup(self.dir.cleanup)
        self.place("repo", "claude")

    def place(self, repo: str, claude: str) -> None:
        """A repository with the test's team in a folder of the name `repo`, and an empty folder `claude`."""
        root = os.path.realpath(self.dir.name)
        self.repo, self.claude = os.path.join(root, repo), os.path.join(root, claude)
        self.plugin, self.live = os.path.join(self.repo, PLUGIN), os.path.join(self.claude, "skills", PLUGIN)
        os.makedirs(self.repo)
        os.makedirs(self.claude)
        shutil.copyfile(SCRIPT, os.path.join(self.repo, "sync.ps1"))
        write(self.repo, "team.json", json.dumps(TEAM))
        for rel, text in FILES.items():
            write(self.plugin, rel, text)

    def sync(self, mode: str, before: str = "") -> tuple[int, str]:
        """Runs the script in a prompt, after the command `before`. Gives $LASTEXITCODE and what was printed,
        or 99 when an error ended the script: that leaves $LASTEXITCODE as it was."""
        env = dict(os.environ, SYNC_SCRIPT=os.path.join(self.repo, "sync.ps1"), SYNC_CLAUDE=self.claude, **self.env)
        command = (f"{before}; try {{ & $env:SYNC_SCRIPT {mode} -ClaudeDir $env:SYNC_CLAUDE }}"
                   " catch { $_ | Out-String; exit 99 }; exit $LASTEXITCODE")
        # a policy that is set for scripts on this machine does not matter to what the script does
        proc = subprocess.run([self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                               command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=120)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    def ends(self, code: int, mode: str, *said: str, before: str = "") -> str:
        got, out = self.sync(mode, before)
        self.assertEqual(got, code, out)
        for text in said:
            self.assertIn(text, out)
        return out

    def there(self, root: str) -> list[str]:
        return sorted(os.path.relpath(os.path.join(folder, name), root).replace("\\", "/")
                      for folder, _dirs, names in os.walk(root) for name in names)

    # --- the tests ---------------------------------------------------------------------------------

    def test_what_was_installed_matches(self):
        write(self.plugin, "skills/first-role/scripts/__pycache__/tool.pyc", "bytecode")
        self.ends(1, "check", "only in the repository: SKILL.md")
        self.ends(0, "install", "Installed into ")
        self.assertEqual(self.there(self.live), sorted(FILES))
        self.ends(0, "check", "match.")

    def test_a_file_that_differs_and_one_that_is_left_over_are_named(self):
        self.ends(0, "install")
        write(self.live, "skills/first-role/SKILL.md", "changed\n")
        write(self.live, "skills/first-role/notes.md", "left over\n")
        out = self.ends(1, "check", "differs: skills/first-role/SKILL.md")
        self.assertRegex(out, r"only in .*: skills/first-role/notes\.md")
        self.ends(0, "install", "left in place, not in the repository: skills/first-role/notes.md")
        self.assertEqual(self.there(self.live), sorted([*FILES, "skills/first-role/notes.md"]))

    def test_save_copies_back_and_removes_what_is_gone(self):
        self.ends(0, "install")
        write(self.live, "skills/first-role/SKILL.md", "changed\n")
        write(self.plugin, "skills/second-role/extra.md", "gone from the installed plugin\n")
        out = self.ends(0, "save", "Saved from ")
        self.assertRegex(out, r"removed, no longer in .*: skills/second-role/extra\.md")
        self.assertEqual(self.there(self.plugin), sorted(FILES))
        self.ends(0, "check", "match.")

    def test_a_removed_role_that_is_still_installed_is_named_and_left_in_place(self):
        self.ends(0, "install")
        write(self.live, OLD_SKILL, "a role that was removed\n")
        write(self.live, OLD_AGENT, "an agent type that was removed\n")
        # neither of these does Claude Code load
        write(self.live, "skills/no-skill/scripts/__pycache__/tool.pyc", "bytecode")
        write(self.live, "agents/notes.txt", "a text\n")
        for mode, code in (("check", 1), ("install", 0)):
            out = self.ends(code, mode)
            named = [line for line in out.splitlines() if "is not in team.json, but Claude Code loads it" in line]
            self.assertEqual(len(named), 2, out)
            self.assertIn("old-role", named[0])
            self.assertIn("old-agent.md", named[1])
        self.assertLess({OLD_SKILL, OLD_AGENT}, set(self.there(self.live)))

    def test_a_role_in_the_repository_that_the_team_does_not_name_is_named(self):
        self.ends(0, "install")
        write(self.plugin, OLD_SKILL, "a role that was removed\n")
        self.ends(1, "check", "in the repository, but not named in team.json, so install leaves it out: skills/old-role")

    def test_every_mode_sets_the_exit_code(self):
        before = f"& '{self.exe}' -NoProfile -Command 'exit 3'"
        self.ends(0, "install", before=before)
        self.ends(0, "check", "match.", before=before)
        self.ends(0, "save", before=before)
        self.ends(0, "retire-old", "Nothing of the old layout is left", before=before)
        write(self.live, "SKILL.md", "changed\n")
        self.ends(1, "check", "differs: SKILL.md", before=before)

    def test_a_relative_claude_dir(self):
        self.ends(0, "install")
        there = f"Set-Location -LiteralPath '{self.claude}'; $env:SYNC_CLAUDE = '.'"
        self.ends(0, "check", "match.", before=there)
        write(self.live, "SKILL.md", "changed\n")
        self.ends(1, "check", "differs: SKILL.md", before=there)

    def test_an_error_ends_the_script(self):
        write(self.repo, "team.json", json.dumps(dict(TEAM, skills=[""])))
        self.ends(99, "check", "Nothing was done.")

    def test_the_old_layout_is_named_and_retired(self):
        write(self.claude, "skills/first-role/SKILL.md", FILES["skills/first-role/SKILL.md"])
        write(self.claude, "skills/second-role/SKILL.md", "---\nname: a-skill-of-your-own\n---\n")
        write(self.claude, "agents/team-agent.md", FILES["agents/team-agent.md"])
        self.ends(0, "install", "retire-old")
        self.ends(1, "check", "retire-old")
        self.ends(0, "retire-old", "removed: ")
        self.assertEqual([rel for rel in self.there(self.claude) if PLUGIN not in rel], ["skills/second-role/SKILL.md"])
        self.ends(0, "check", "match.")

    def test_square_brackets_in_the_paths(self):
        self.place("repo [1]", "claude [ab]")
        write(self.claude, "agents/team-agent.md", FILES["agents/team-agent.md"])
        self.ends(0, "install", "Installed into ")
        self.assertEqual(self.there(self.live), sorted(FILES))
        self.ends(0, "retire-old", "removed: ")
        self.ends(0, "check", "match.")
        write(self.live, "skills/first-role/SKILL.md", "changed\n")
        write(self.live, OLD_SKILL, "a role that was removed\n")
        self.ends(1, "check", "differs: skills/first-role/SKILL.md", "old-role")
        write(self.plugin, "skills/second-role/extra.md", "gone from the installed plugin\n")
        self.ends(0, "save", "extra.md")
        self.assertEqual(self.there(self.plugin), sorted(FILES))


class WindowsPowerShellTests(SyncCalls, unittest.TestCase):
    shell, told = "powershell", "Windows PowerShell"

    def test_started_from_inside_powershell_7(self):
        # With a program between the two, such as Git Bash or Python, Windows PowerShell looks for its modules in
        # PowerShell 7's folders first. This is that version's module as Windows PowerShell sees it: it loads,
        # and the commands that are functions in Windows PowerShell's own module, such as Get-FileHash, are gone.
        modules = os.path.join(os.path.realpath(self.dir.name), "modules")
        write(modules, "Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1",
              "@{ ModuleVersion = '7.0.0.0'; GUID = '1DA87E53-152B-403E-98DC-74D7B4D63D59'; PowerShellVersion = '3.0'\n"
              "CompatiblePSEditions = @('Core'); FunctionsToExport = @(); CmdletsToExport = @('Get-FileHash',\n"
              "'ConvertFrom-Json', 'Sort-Object'); NestedModules = @('Microsoft.PowerShell.Commands.Utility.dll') }\n")
        self.env = {"PSModulePath": os.pathsep.join([modules, os.environ.get("PSModulePath", "")])}
        self.ends(0, "install", "Installed into ")
        self.ends(0, "check", "match.")
        write(self.live, "SKILL.md", "changed\n")
        self.ends(1, "check", "differs: SKILL.md")


class PowerShell7Tests(SyncCalls, unittest.TestCase):
    shell, told = "pwsh", "PowerShell 7"


if __name__ == "__main__":
    unittest.main()
