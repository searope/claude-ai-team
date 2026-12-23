#!/usr/bin/env python3
"""Tests of tools/compare-sessions.py. No model runs, so they cost nothing.

  python tools/test_compare_sessions.py     from the repository's root; -v names each test
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "compare-sessions.py")


def run(*args: str, **env: str) -> str:
    done = subprocess.run([sys.executable, TOOL, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env={**os.environ, **env})
    said = done.stdout.decode("utf-8", "replace")
    if done.returncode != 0:
        raise AssertionError(said)
    return said


class CompareTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="compare-test-")
        self.addCleanup(folder.cleanup)
        self.dir = folder.name

    def path(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                        "-c", "core.autocrlf=false", *args], cwd=self.path("repo"), check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_a_time_without_a_zone_is_utc(self):
        with open(self.path("log.jsonl"), "w", encoding="utf-8") as fh:
            for number, minute in enumerate((0, 10, 20)):
                fh.write(json.dumps({"type": "assistant", "timestamp": f"2026-10-06T12:{minute:02d}:00.000Z",
                                     "message": {"id": f"m{number}", "model": "a-model", "usage": {"output_tokens": 1},
                                                 "content": []}}) + "\n")
        for until, calls in (("2026-10-06T12:15:00Z", 2), ("2026-10-06T12:15:00", 2), ("2026-10-06T14:05:00+02:00", 1)):
            for option, row in (("--until-a", f"| model calls | {calls} | 3 |"),
                                ("--until-b", f"| model calls | 3 | {calls} |")):
                self.assertIn(row, run("measure", self.path("log.jsonl"), self.path("log.jsonl"), option, until), until)

    def test_a_session_and_a_worktree_are_found_where_claude_config_dir_points(self):
        os.makedirs(self.path("projects/p-worktrees-demo"))
        with open(self.path("projects/p-worktrees-demo/a-session.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "timestamp": "2026-10-06T12:00:00.000Z",
                                 "message": {"id": "m", "model": "a-model", "usage": {"output_tokens": 1},
                                             "content": []}}) + "\n")
        said = run("measure", "a-session", "demo", CLAUDE_CONFIG_DIR=self.dir)
        self.assertIn("| model calls | 1 | 1 |", said)

    def test_the_blind_diffs_are_what_git_gives(self):
        os.makedirs(self.path("repo"))
        self.git("init", "-q", "-b", "main")
        texts = {"main": b"one\n", "first": b"one\ntwo \xc3\xa9\n", "second": b"one\nended as on Windows\r\n\xe9 is no UTF-8\n"}
        for branch, data in texts.items():
            if branch != "main":
                self.git("switch", "-q", "-c", branch, "main")
            with open(os.path.join(self.path("repo"), "a.txt"), "wb") as fh:
                fh.write(data)
            self.git("add", "a.txt")
            self.git("commit", "-q", "-m", branch)
        run("blind", "--repo", self.path("repo"), "--base", "main", "first", "second", "--out", self.path("out"))
        with open(os.path.join(self.path("out"), "key.txt"), encoding="utf-8") as fh:
            key = dict(line.split(" = ") for line in fh.read().splitlines())
        for letter, side in key.items():
            with open(os.path.join(self.path("out"), letter + ".diff"), "rb") as fh:
                diff = fh.read()
            branch = side.split("(")[1].rstrip(")")
            added = b"".join(b"+" + line for line in texts[branch].splitlines(True)[1:])
            self.assertTrue(diff.endswith(b" one\n" + added), diff)
            self.assertEqual(diff.count(b"\r"), texts[branch].count(b"\r"), diff)


if __name__ == "__main__":
    unittest.main()
