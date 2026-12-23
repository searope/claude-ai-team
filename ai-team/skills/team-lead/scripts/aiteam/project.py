"""The project file (.claude/ai-team-project.md) and the areas of paths."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import model

IGNORE_CASE = os.name == "nt"


def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return None


def to_posix(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def norm_key(rel: str) -> str:
    """Comparison key for a project-relative path (case-insensitive on Windows)."""
    rel = to_posix(rel).strip("/")
    return rel.lower() if IGNORE_CASE else rel


def _glob_to_regex(glob: str) -> str:
    out = []
    i = 0
    while i < len(glob):
        ch = glob[i]
        if ch == "*":
            if glob[i:i + 2] == "**":
                i += 2
                if glob[i:i + 1] == "/":
                    out.append("(?:.*/)?")
                    i += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[":
            end = glob.find("]", i + 1)
            if end == -1:
                out.append(re.escape(ch))
            else:
                out.append(glob[i:end + 1])
                i = end + 1
                continue
        else:
            out.append(re.escape(ch))
        i += 1
    return "".join(out)


@dataclass
class PathPattern:
    """A path written in backticks in the project file, matched like a .gitignore line.

    `src/` matches a folder named src at any depth, `/src/` only at the root,
    `*.test.*` a file name anywhere, and `src/**/Migrations/` a path from the root.
    """

    token: str
    regex: "re.Pattern[str]" = field(repr=False, default=None)  # type: ignore[assignment]

    @classmethod
    def compile(cls, token: str) -> "PathPattern":
        tok = to_posix(token.strip())
        dir_only = tok.endswith("/")
        body = tok.strip("/") if tok.startswith("/") else tok.rstrip("/")
        anchored = tok.startswith("/") or "/" in body
        body = body.lstrip("/")
        prefix = "^" if anchored else "^(?:.*/)?"
        suffix = "/.*$" if dir_only else "(?:/.*)?$"
        flags = re.IGNORECASE if IGNORE_CASE else 0
        return cls(token=token, regex=re.compile(prefix + _glob_to_regex(body) + suffix, flags))

    def matches(self, rel: str) -> bool:
        return bool(self.regex.match(to_posix(rel).strip("/")))


@dataclass
class Scan:
    """A command of the project file's `Scans` section."""

    command: str
    fails_when: Optional[str] = None


def norm_command(command: str) -> str:
    """A command as Gates and Scans are compared: one spelling for both path separators.

    A scan runs in the system's shell and a gate in the agent's, so the same command
    can be written `.venv\\Scripts\\python` in one place and `.venv/Scripts/python` in the other.
    """
    return " ".join(command.replace("\\", "/").split())


def same_check(gate: str, scan: str) -> bool:
    """A scan runs a gate when it is the same command, or the same arguments through another program.

    A project may write its gates with a shorthand it defines in words, such as `py` for the
    interpreter of its environment, and the scan with that interpreter's full path. Two or more
    arguments have to agree, so that `pytest -q` is not taken for `pip-audit -q`.
    """
    g, s = norm_command(gate).split(), norm_command(scan).split()
    return g == s or (len(g) >= 3 and g[1:] == s[1:])


@dataclass
class Project:
    root: str
    path: str
    exists: bool
    text: str = ""
    source: List[PathPattern] = field(default_factory=list)
    tests: List[PathPattern] = field(default_factory=list)
    infra: List[PathPattern] = field(default_factory=list)
    workflow: str = ""
    worktree_setup: str = ""
    mockup: str = ""
    overrides: str = ""
    scans: List[Scan] = field(default_factory=list)
    gate_commands: List[str] = field(default_factory=list)
    second_review: Optional[bool] = None
    second_review_raw: str = ""

    @property
    def has_gates(self) -> bool:
        """The overrides set gates: under a `**Gates:**` label, or under a heading named Gates."""
        text = self.overrides or ""
        return bool(re.search(r"\*\*Gates:?\*\*", text)
                    or any(_GATES_HEADING.match(line) for line in text.splitlines()))

    @property
    def unscanned_gates(self) -> List[str]:
        """The gate commands that no scan runs: that these pass is the word of the stage that ran them."""
        return [c for c in self.gate_commands if not any(same_check(c, s.command) for s in self.scans)]

    @property
    def scan_problems(self) -> List[str]:
        """What the file says about scans and ai_team cannot read or use."""
        found: List[str] = []
        if len(re.findall(r"^##[ \t]+Scans[ \t]*$", self.text, re.MULTILINE | re.IGNORECASE)) > 1:
            found.append("the project file has more than one `## Scans` section, and only the first is read: put "
                         "every scan under the first and delete the others")
        for item in _scan_items(self.text):
            scan = _scan(item)
            if scan.fails_when is None and re.search(r"fails\s+when", re.sub(r"`[^`]*`", "", item), re.IGNORECASE):
                found.append(f"the scan `{scan.command}` says `fails when`, but no pattern in backticks follows it, "
                             f"so only its exit code counts. Where its output counts too, write fails when "
                             f"`<pattern>`")
            problem = pattern_problem(scan)
            if problem:
                found.append(f"the scan `{scan.command}` cannot run: {problem}")
        return found

    def area_of(self, rel: str, slug: Optional[str] = None) -> Optional[str]:
        """The area a project-relative path lies in, or None."""
        rel = to_posix(rel).strip("/")
        key = norm_key(rel)
        if slug:
            for area, names in model.AREA_ARTIFACTS.items():
                for name in names:
                    if key == norm_key(model.artifact_path(name, slug)):
                        return area
        for area, patterns in (("Tests", self.tests), ("Infra", self.infra), ("Source", self.source)):
            if any(p.matches(rel) for p in patterns):
                return area
        return None

    def describe(self) -> Dict[str, object]:
        return {
            "path": self.path,
            "exists": self.exists,
            "source": [p.token for p in self.source],
            "tests": [p.token for p in self.tests],
            "infra": [p.token for p in self.infra],
            "workflow": self.workflow,
            "worktree_setup": self.worktree_setup,
            "mockup": self.mockup,
            "scans": [{"command": s.command, "fails_when": s.fails_when} for s in self.scans],
            "second_review": self.second_review,
            "gates": self.has_gates,
            "gate_commands": self.gate_commands,
        }


_FIELD = re.compile(r"^\s*[-*]\s+\*\*(?P<name>[^*:]+):?\*\*:?\s*(?P<rest>.*)$")


def _fields(text: str) -> Dict[str, str]:
    """Collect `- **Name:** value` lines, joining wrapped continuation lines."""
    found: Dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _FIELD.match(lines[i])
        if not m:
            i += 1
            continue
        name = m.group("name").strip().lower()
        parts = [m.group("rest").strip()]
        i += 1
        while i < len(lines):
            nxt = lines[i]
            if not nxt.strip() or re.match(r"^\s*([-*]\s|#)", nxt) or not nxt.startswith((" ", "\t")):
                break
            parts.append(nxt.strip())
            i += 1
        found.setdefault(name, " ".join(p for p in parts if p))
    return found


def _section(text: str, heading: str) -> str:
    pattern = re.compile(rf"^##\s+{re.escape(heading)}\s*$(?P<body>.*?)(?=^##\s|\Z)",
                         re.MULTILINE | re.DOTALL | re.IGNORECASE)
    m = pattern.search(text)
    return m.group("body").strip() if m else ""


def _patterns(value: str) -> List[PathPattern]:
    return [PathPattern.compile(tok) for tok in re.findall(r"`([^`]+)`", value or "") if tok.strip()]


def _scan_items(text: str) -> List[str]:
    """The list items of the `## Scans` section that start with a command in backticks, each with
    its wrapped continuation lines."""
    items: List[str] = []
    in_item = False
    for line in _section(text, "Scans").splitlines():
        if not line.strip() or re.match(r"^\s*([-*+]\s|#)", line) or not line.startswith((" ", "\t")):
            in_item = bool(re.match(r"^\s*[-*+]\s+`", line))
            if in_item:
                items.append(line.strip())
        elif in_item:
            items[-1] += " " + line.strip()
    return [item for item in items if re.search(r"`[^`]+`", item)]


def _scan(item: str) -> Scan:
    """A command in backticks, then optionally `fails when` and a pattern in backticks."""
    m = re.search(r"fails\s+when\s+`([^`]+)`", item, re.IGNORECASE)
    return Scan(command=re.findall(r"`([^`]+)`", item)[0].strip(), fails_when=m.group(1) if m else None)


def _scans(text: str) -> List[Scan]:
    return [_scan(item) for item in _scan_items(text)]


def pattern_problem(scan: Scan) -> Optional[str]:
    try:
        re.compile(scan.fails_when or "")
    except (re.error, OverflowError) as exc:  # OverflowError: a repetition such as {99999999999}
        return (f"its `fails when` pattern `{scan.fails_when}` is not a valid regular expression ({exc}). Correct "
                f"it in the project file's Scans section")
    return None


_GATES_LABEL = re.compile(r"^(?P<indent>\s*)(?:[-*+]\s+)?\*\*Gates:?\*\*")
_GATES_HEADING = re.compile(r"^\s{0,3}(?P<level>#{2,6})\s+Gates\s*$", re.IGNORECASE)
_HEADING = re.compile(r"^\s{0,3}(?P<level>#{1,6})\s+\S")
_FENCE = re.compile(r"^\s*(?P<mark>`{3,}|~{3,})")


def _label_gate_commands(lines: List[str]) -> List[str]:
    """The line of the `**Gates:**` label and the lines indented under it: what stands in backticks."""
    for idx, line in enumerate(lines):
        m = _GATES_LABEL.match(line)
        if not m:
            continue
        indent = len(m.group("indent").expandtabs(4))
        block = [line]
        for nxt in lines[idx + 1:]:
            text = nxt.expandtabs(4)
            if text.strip() and len(text) - len(text.lstrip()) <= indent:
                break  # the next override, or text after the block
            block.append(nxt)
        return re.findall(r"`([^`]+)`", "\n".join(block))
    return []


def _heading_gate_commands(lines: List[str]) -> List[str]:
    """A part headed `Gates`, up to the next heading of its level: the lines of its code blocks.

    A project that writes its gates this way puts paths and other names in backticks in the
    text around them, so only a part with no code block is read by its backticks.
    """
    for idx, line in enumerate(lines):
        m = _GATES_HEADING.match(line)
        if not m:
            continue
        level = len(m.group("level"))
        text: List[str] = []
        fenced: List[str] = []
        fence = ""
        for nxt in lines[idx + 1:]:
            mark = _FENCE.match(nxt)
            if fence:
                if mark and nxt.strip() == mark.group("mark") and mark.group("mark").startswith(fence):
                    fence = ""
                elif nxt.strip() and not nxt.lstrip().startswith("#"):
                    fenced.append(nxt.strip())
                continue
            if mark:
                fence = mark.group("mark")
                continue
            heading = _HEADING.match(nxt)
            if heading and len(heading.group("level")) <= level:
                break
            text.append(nxt)
        return fenced or re.findall(r"`([^`]+)`", "\n".join(text))
    return []


def _gate_commands(overrides: str) -> List[str]:
    """The commands of the `Gates` override, which the stages run.

    The override is written in one of two ways: a `**Gates:**` label with the commands in
    backticks on the lines under it, or a heading named Gates with the commands in code blocks.
    """
    lines = (overrides or "").splitlines()
    found = _label_gate_commands(lines) + _heading_gate_commands(lines)
    return list(dict.fromkeys(c.strip() for c in found if c.strip()))


def _yes_no(value: str) -> Optional[bool]:
    m = re.match(r"\W*(yes|no)\b", value or "", re.IGNORECASE)
    return (m.group(1).lower() == "yes") if m else None


def load(root: str) -> Project:
    path = os.path.join(root, *model.PROJECT_FILE.split("/"))
    text = read_text(path)
    if text is None:
        return Project(root=root, path=model.PROJECT_FILE, exists=False)
    fields = _fields(text)
    overrides = _section(text, "Overrides for this project")
    return Project(
        root=root,
        path=model.PROJECT_FILE,
        exists=True,
        text=text,
        source=_patterns(fields.get("source", "")),
        tests=_patterns(fields.get("tests", "")),
        infra=_patterns(fields.get("infra", "")),
        workflow=fields.get("workflow", "").strip("` "),
        worktree_setup=fields.get("worktree setup", ""),
        mockup=fields.get("mock-up", ""),
        overrides=overrides,
        scans=_scans(text),
        gate_commands=_gate_commands(overrides),
        second_review=_yes_no(fields.get("second review", "")),
        second_review_raw=fields.get("second review", ""),
    )
