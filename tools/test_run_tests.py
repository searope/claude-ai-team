#!/usr/bin/env python3
"""Tests of tools/run_tests.py, on small test files made for them.

  python tools/test_run_tests.py        from the repository's root; -v names each test
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_tests  # noqa: E402

GOOD = '''import os
import unittest


class SingleTests(unittest.TestCase):
    def test_one(self):
        pass

    def test_two(self):
        pass


class SharedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seen = []

    def test_a_first(self):
        self.seen.append(os.getpid())

    def test_b_second(self):
        self.assertEqual(self.seen, [os.getpid()])
'''


class RunTests(unittest.TestCase):
    def run_on(self, text: str, *args: str):
        """The exit code and the output of a run on one test file, named so that no other test's is loaded."""
        sys.modules.pop("test_" + self._testMethodName, None)  # of an earlier run in the same test
        with tempfile.TemporaryDirectory(prefix="run-tests-test-") as folder:
            name = "test_" + self._testMethodName + ".py"
            with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = run_tests.main(["--jobs", "2", *args], {"sample": (folder, name)})
        return code, out.getvalue()

    def test_every_test_runs_and_a_class_with_a_set_up_stays_together(self):
        code, said = self.run_on(GOOD)
        self.assertEqual(code, 0, said)
        self.assertIn("4 of 4 tests ran", said)

    def test_a_failure_is_printed_and_ends_with_1(self):
        code, said = self.run_on(GOOD + '''
    def test_c_third(self):
        print("printed by the test")
        self.fail("the planted fault")
''')
        self.assertEqual(code, 1, said)
        for text in ("5 of 5 tests ran", "the planted fault", "printed by the test", "SharedTests\n"):
            self.assertIn(text, said)

    def test_a_process_that_dies_is_a_failure_and_names_what_it_ran(self):
        text = "import os\nimport time\nimport unittest\n\n\nclass DyingTests(unittest.TestCase):\n" + "".join(
            f"    def test_{i}(self):\n        {'os._exit(0)' if i == 3 else 'time.sleep(0.1)'}\n" for i in range(9))
        for jobs, others in (("1", 0), ("2", 1)):
            code, said = self.run_on(text, "--jobs", jobs)
            self.assertEqual(code, 1, said)
            self.assertEqual(said.count("FAILED"), 1, said)
            self.assertIn("a process died", said)
            self.assertIn("DyingTests.test_3", said)
            self.assertEqual(said.count("DyingTests.test_"), 1 + others, said)

    def test_a_test_that_is_left_out_is_noticed(self):
        # a set-up that skips its whole class: the tests are there and none of them ran
        code, said = self.run_on(GOOD.replace("cls.seen = []", 'raise unittest.SkipTest("not here")'))
        self.assertEqual(code, 1, said)
        self.assertIn("2 of 4 tests ran", said)
        self.assertIn("not every test ran", said)

    def test_a_file_that_cannot_be_loaded_or_holds_no_test_ends_the_run(self):
        for text, why in (("import no_such_module\n", "no_such_module"), ("X = 1\n", "no tests in ")):
            with self.assertRaises(SystemExit) as stopped:
                self.run_on(text)
            self.assertIn(why, str(stopped.exception.code))

    def test_a_number_of_processes_that_cannot_be_is_refused(self):
        for jobs in ("0", "62"):
            said = io.StringIO()
            with contextlib.redirect_stderr(said), self.assertRaises(SystemExit) as stopped:
                self.run_on(GOOD, "--jobs", jobs)
            self.assertEqual(stopped.exception.code, 2)
            self.assertIn("--jobs needs a number from 1 to 61", said.getvalue())


if __name__ == "__main__":
    unittest.main()
