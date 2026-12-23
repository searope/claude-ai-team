#!/usr/bin/env python3
"""Runs the two long test suites over several processes: the tool's and the guard's, and the trial runner's.

  python tools/run_tests.py [engine] [trial] [--jobs N]        no name: both

engine  ai-team/skills/team-lead/scripts/tests
trial   tools/test_trial.py

The tests are the same ones that `python -m unittest discover -s tests` and `python tools/test_trial.py` run one
after the other. Here each test goes to the next free process. The tests of a class with a `setUpClass` stay
together, since they share what it builds. The output of whatever fails is printed, and the exit code is 0
only when every test ran and none failed. No model runs.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import time
import unittest
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor, as_completed
from typing import Dict, Iterator, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
# Each suite: the folder its test files lie in, and the pattern of their names.
SUITES = {"engine": (os.path.join(REPO, "ai-team", "skills", "team-lead", "scripts", "tests"), "test*.py"),
          "trial": (HERE, "test_trial.py")}
JOBS = 8    # more gained nothing where it was measured
MOST_JOBS = 61  # Windows allows a pool of processes no more


def single_tests(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from single_tests(item)
        else:
            yield item


def units(folder: str, pattern: str) -> Tuple[List[str], int]:
    """What the processes are handed, classes with a `setUpClass` first since they take longest, and how many
    tests that is. A test file that cannot be imported ends the run."""
    loader = unittest.TestLoader()
    suite = loader.discover(folder, pattern)
    if loader.errors:
        raise SystemExit("\n".join(loader.errors))
    if not suite.countTestCases():
        raise SystemExit(f"no tests in {os.path.join(folder, pattern)}: SUITES in tools/run_tests.py says where they are")
    whole, single = [], []
    for test in single_tests(suite):
        cls = type(test)
        if cls.setUpClass.__func__ is unittest.TestCase.setUpClass.__func__:
            single.append(test.id())
        elif f"{cls.__module__}.{cls.__qualname__}" not in whole:
            whole.append(f"{cls.__module__}.{cls.__qualname__}")
    return whole + single, suite.countTestCases()


def run_unit(folder: str, name: str) -> Tuple[bool, int, str]:
    """In a process of the pool: whether all went well, how many tests ran, and what they printed."""
    if folder not in sys.path:
        sys.path.insert(0, folder)
    out = io.StringIO()
    result = unittest.TextTestRunner(stream=out, buffer=True).run(unittest.defaultTestLoader.loadTestsFromName(name))
    return result.wasSuccessful(), result.testsRun, out.getvalue()


def main(argv: Optional[List[str]] = None, suites: Dict[str, Tuple[str, str]] = SUITES) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("suite", nargs="*", help=f"which to run: {', '.join(suites)} (default: all)")
    parser.add_argument("--jobs", type=int, default=JOBS, help=f"how many processes (default: {JOBS})")
    args = parser.parse_args(argv)
    unknown = sorted(set(args.suite) - set(suites))
    if unknown:
        parser.error(f"no such suite: {', '.join(unknown)}. There are: {', '.join(suites)}")
    if not 1 <= args.jobs <= MOST_JOBS:
        parser.error(f"--jobs needs a number from 1 to {MOST_JOBS}")

    started, work, expected = time.time(), [], 0
    for name in args.suite or suites:
        names, count = units(*suites[name])
        work += [(suites[name][0], unit) for unit in names]
        expected += count
    ran, failed, lost = 0, [], set()
    with ProcessPoolExecutor(args.jobs) as pool:
        waiting = {pool.submit(run_unit, *unit): unit[1] for unit in work}
        for done in as_completed(waiting):
            try:
                ok, count, said = done.result()
            except BrokenExecutor:  # a process died, which ends all that is not done yet
                lost.add(done)
                continue
            except Exception as exc:    # the process could not load the test
                ok, count, said = False, 0, f"it did not run to its end: {type(exc).__name__}: {exc}\n"
            ran += count
            if not ok:
                failed.append(waiting[done])
                print(f"FAILED {waiting[done]}\n{said}", flush=True)
    print(f"{ran} of {expected} tests ran in {time.time() - started:.0f} s on {args.jobs} processes")
    if failed:
        print("FAILED: " + ", ".join(sorted(failed)))
    if lost:
        # they are handed out in this order, so what was running stands first
        names = [name for future, name in waiting.items() if future in lost]
        print(f"FAILED: a process died, and {len(names)} did not run to their end. It was running one of: "
              f"{', '.join(names[:args.jobs])} (--jobs 1 names just that one)")
    if not failed and not lost:
        print("OK" if ran == expected else
              "FAILED: not every test ran. Run the suite with unittest to see which one is left out")
    return 1 if failed or ran != expected else 0


if __name__ == "__main__":
    sys.exit(main())
