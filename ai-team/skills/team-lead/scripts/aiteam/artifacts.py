"""Parsers for the parts of the artifacts that the Artifact Contracts fix."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import model
from .project import read_text, to_posix

_REVISION = re.compile(r"^\s*[-*]?\s*\**Revision:?\**:?\s*\**\s*(\d+)", re.IGNORECASE | re.MULTILINE)


def revision(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    m = _REVISION.search(text)
    return int(m.group(1)) if m else None


def _yes_no(text: str, label: str) -> Optional[bool]:
    m = re.search(rf"{re.escape(label)}\W*?\s*\**\s*`?(yes|no)\b", text, re.IGNORECASE)
    if not m:
        return None
    return m.group(1).lower() == "yes"


def topology_flags(spec_text: Optional[str]) -> Dict[str, Optional[bool]]:
    flags: Dict[str, Optional[bool]] = {"User-Facing Text": None, "UI": None}
    if not spec_text:
        return flags
    m = re.search(r"^##\s+Topology Flags\s*$(?P<body>.*?)(?=^##\s|\Z)", spec_text,
                  re.MULTILINE | re.DOTALL | re.IGNORECASE)
    body = m.group("body") if m else spec_text
    flags["User-Facing Text"] = _yes_no(body, "User-Facing Text")
    ui = re.search(r"^\s*[-*]\s*\**UI:?\**:?\s*\**\s*`?(yes|no)\b", body, re.IGNORECASE | re.MULTILINE)
    flags["UI"] = (ui.group(1).lower() == "yes") if ui else None
    if flags["UI"]:
        flags["User-Facing Text"] = True  # the contract: UI yes implies text yes
    return flags


_ASSUMED_HEADING = re.compile(r"\s{0,3}(#{1,6})\s+[\d.)\s*_]*Assumptions(?![^\W_])(.*)$", re.IGNORECASE)
_ASSUMED_BOLD = re.compile(r"\s*(?:[-*+]\s+)?(\*\*|__)[\d.)\s]*Assumptions((?:\s*\([^)]*\))?\s*"
                           r"(?::\s*(?:\*\*|__).*|(?:\*\*|__)\s*(?:[:\u2013\u2014-].*)?))$", re.IGNORECASE)
_BOLD_TITLE = re.compile(r"\s{0,3}(?:\*\*|__)[^*_]+(?:\*\*|__):?\s*$")


def assumptions(text: Optional[str]) -> Optional[str]:
    """The list under the title `Assumptions`, as it stands there; None where there is no list, not even `none`.

    The rules give it a heading. A bold title is taken for one only where no heading holds a list."""
    rows: List[Tuple[str, bool]] = []       # each line, and whether it stands in a code block
    fence = ""
    for line in (text or "").splitlines():
        mark = re.match(r"\s*(```+|~~~+)([^`]*)$", line)
        if mark and (not fence or (mark.group(1).startswith(fence) and not mark.group(2).strip())):
            rows.append((line, True))
            fence = "" if fence else mark.group(1)
        else:
            rows.append((line, bool(fence)))
    for title in (_ASSUMED_HEADING, _ASSUMED_BOLD):
        for idx, (line, fenced) in enumerate(rows):
            m = None if fenced else title.match(line)
            if not m:
                continue
            level = len(m.group(1)) if title is _ASSUMED_HEADING else 6
            said = m.group(2).strip("#*_ :\u2013\u2014-\t")      # what stands on the title's own line
            if _NO_NOTES.fullmatch(said) and said:
                return "none"
            body = [said] if re.search(r"\bBasis\b", said) else []
            for after, inside in rows[idx + 1:]:
                heading = None if inside else re.match(r"\s{0,3}(#{1,6})\s", after)
                if heading and len(heading.group(1)) <= level or not inside and (
                        _LATER_TITLE.match(after) or title is _ASSUMED_BOLD and _BOLD_TITLE.match(after)):
                    break
                body.append(after)
            found = "\n".join(body).strip("\n").rstrip()
            if found:
                return found
    return None


def infra_impact(adr_text: Optional[str]) -> Optional[bool]:
    if not adr_text:
        return None
    return _yes_no(adr_text, "Infra Impact")


# a list item's first word that looks like a path, though not in backticks
_BARE_PATH = re.compile(r"[^\s`]*/[^\s`]*|[\w.@-]*\w\.[A-Za-z]\w{0,7}")
# the same as a whole bold word, which is no label of the next field
_BOLD_PATH = re.compile(r"\*\*[^\s*`]*\w\.[A-Za-z]\w*\*\*")
# an item that starts with one file or several, such as `a`, `b` and `c`, or `old` -> `new`
_FILE_ITEM = re.compile(r"\s*(?P<files>`[^`]+`(?:\s*(?:[,;&+/→]|->|,?\s*\band\b)\s*`[^`]+`)*)\s*(?P<note>.*)$")
# a file without an extension that an item names after another one
_FILE_NAME = re.compile(r"[A-Z][a-z]+file")  # Dockerfile, Makefile, Jenkinsfile
# the lines of a file that its item is about: `src/app.py:12-30`
_LINES = re.compile(r":\d[\d:,-]*$")
# words by which an item may say that its file is left alone, such as `read only` or `must not change`
LEFT_ALONE = re.compile(r"\b(?:no|not|never|nothing|without|unchanged|untouched|unaffected|unmodified|excluded|stays?"
                        r"|remains?|keeps?|for reference|as[ -]is|out of scope|left (?:alone|as|out)"
                        r"|only (?:read|imported|called|used)|(?:read|imported|called|used)[ -]only)\b|n['’]t\b",
                        re.IGNORECASE)
# the name of a group whose files are left alone, such as `Unchanged:` or `Files left alone (read only):`
_LEFT_ALONE_GROUP = re.compile(r"(?:files? )?(?:that )?(?:(?:are|be|do|leave|left|must|stay|remain|to) )*"
                               r"(?:unchanged|untouched|unmodified"
                               r"|excluded|read[- ]only|for reference|out of scope|alone|as (?:is|they are)"
                               r"|(?:not|don['’]t) (?:to )?(?:be )?(?:change|touch|modif)\w*)(?: files?)?\s*(?:$|[-—–:;,(])",
                               re.IGNORECASE)
# the one item of an empty list, with its reason or without: `none`, `none: only CI changes`
_NONE = re.compile(r"[`*_(]*(?:none|nothing)[`*_)]*\s*(?:$|[-—–:;.(])", re.IGNORECASE)
_LABEL_RX = {
    which: re.compile(rf"Allowed Blast Radius\s*\(\s*{which}\s*\)", re.IGNORECASE)
    for which in ("Source", "Infra")
}
_LABEL_LINE = {
    which: re.compile(rf"^\s*(?:#+\s*.*?|(?:[-*+]\s+)?\*\*\s*`?)Allowed Blast Radius\s*\(\s*{which}\s*\)",
                      re.IGNORECASE)
    for which in ("Source", "Infra")
}


def blast_radius_read(adr_text: Optional[str], which: str) -> Dict[str, object]:
    """Read `Allowed Blast Radius (Source|Infra)` as rules 8.0 write it.

    The label is a heading or a bold label; it is followed by a list, one item per
    file, starting with the path in backticks, or the one item `none`. A mention of
    the label in prose is not the label. An item that starts with several files names them all.
    An item may wrap: a line indented deeper than its item belongs to it, and any other line of
    text ends the list. The files under the name of a group are read, unless the name says that
    they are left alone; the name counts as a part of each item's text. `bare` holds the items
    that may name a file to change without backticks, each as its first word and its text: whether
    the word is a path, only the project can tell. An item that goes on in prose, or whose words
    may say that the file is left alone, is not among them.
    """
    result: Dict[str, object] = {"found": False, "none": False, "entries": []}
    if not adr_text:
        return result
    lines = adr_text.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if _LABEL_LINE[which].search(line):
            start = idx
            break
    if start is None:
        return result
    result["found"] = True
    entries: List[Tuple[str, str]] = []
    head = _LABEL_RX[which].split(lines[start], maxsplit=1)[1]
    head = re.sub(r"^[\s*:]+", "", head).strip()
    below = next((line.strip() for line in lines[start + 1:] if line.strip()), "")
    if _NONE.match(head or below):
        result["none"] = True
    elif head:
        toks = re.findall(r"`([^`]+)`", head)
        for tok in toks:
            entries.append((to_posix(tok.strip()), ""))
        if not toks:
            result["unreadable_head"] = head
    in_list = False
    first_indent = item_indent = 0
    wrapped = names_file = False
    items: List[Tuple[List[str], List[str]]] = []  # the files of each item, and the lines of its text
    bare_items: List[Tuple[str, List[str]]] = []
    text: List[str] = []  # the lines of the last item
    group = (0, "")  # the indent of the last group, and its name
    for line in lines[start + 1:]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#") or any(r.search(stripped) for r in _LABEL_LINE.values()):
            break
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        item = re.match(r"^(?:[-*+]|\d+\.)\s+(?P<body>.*)$", stripped)
        if not item:
            if in_list and indent <= item_indent:
                break  # a paragraph after the list ends it
            text.append(stripped)
            wrapped = wrapped or names_file
            continue  # the rest of a wrapped item, or prose between the label and its list
        if wrapped and indent > item_indent:
            continue  # a list inside the wrapped text of a file's item, such as the files it leaves alone
        body = item.group("body")
        if body.startswith("**") and not (body.startswith("**`") or _BOLD_PATH.match(body) or _NONE.match(body)):
            break  # the next labelled field of a flat list
        if not in_list:
            first_indent = indent
        in_list, wrapped, names_file, item_indent, text = True, False, False, indent, []
        body = body.strip("*")
        if _NONE.match(body):
            result["none"] = True
            continue
        m = _FILE_ITEM.match(body)
        bare = _BARE_PATH.fullmatch((body.split() or [""])[0].strip("`\"'*_()[],:;."))
        names_file = bool(m or bare)  # else it is the name of a group, whose files are listed under it
        if not names_file:
            wrapped, group = bool(_LEFT_ALONE_GROUP.match(body)), (indent, body)
        if m:
            first, *more = [_LINES.sub("", name.strip()) for name in re.findall(r"`([^`]+)`", m.group("files"))]
            # what follows the first may also be a name in that file, such as `Save()`, or an address
            more = [name for name in more if _FILE_NAME.fullmatch(name)
                    or _BARE_PATH.fullmatch(name) and not name.startswith("/")]
            text.append(m.group("note").strip(" -—:;,"))
            if indent > group[0]:
                text.append(group[1])
            items.append(([to_posix(name) for name in (first, *more)], text))
        elif indent == first_indent:
            word, _, rest = body.strip().partition(" ")
            if not rest.strip()[:1].isalnum() or word.endswith((",", ":", ";")):  # else it is prose
                word = re.split(r"::|#|:\d", word)[0]  # a function or a line of the file
                text.append(body.strip())
                bare_items.append((to_posix(word.strip("\"'*()[],:;").rstrip(".")), text))
    entries += [(name, " ".join(lines)) for names, lines in items for name in names]
    result["entries"] = entries
    bare_texts = [(word, " ".join(lines)) for word, lines in bare_items]
    result["bare"] = [(word, said) for word, said in bare_texts if not LEFT_ALONE.search(said.partition(" ")[2])]
    if entries or result["none"]:
        result.pop("unreadable_head", None)
    return result


def blast_radius(adr_text: Optional[str], which: str) -> List[Tuple[str, str]]:
    """Entries of `Allowed Blast Radius (Source|Infra)`: (path, note)."""
    return list(blast_radius_read(adr_text, which)["entries"])  # type: ignore[arg-type]


@dataclass
class Handoff:
    path: str
    exists: bool
    status: Optional[str] = None
    round: Optional[int] = None
    blocked_on: List[str] = field(default_factory=list)
    blocked_on_raw: str = ""
    reason: str = ""
    for_later: str = ""
    remarks: str = ""
    mtime: float = 0.0
    text: str = ""

    @property
    def parsed(self) -> bool:
        return self.exists and self.status is not None and self.round is not None


_HFIELD = re.compile(r"^\s*(?:[-*+]\s+)?\*\*(?P<name>[^*:]+):?\*\*:?\s*(?P<value>.*)$")
_HFIELD_NAMES = ("status", "round", "blocked on", "reason", "files touched")


def split_areas(raw: str) -> List[str]:
    """`Source, Tests` -> ['Source', 'Tests']; an unknown name is kept as '?name'."""
    areas: List[str] = []
    raw, before = raw or "", None
    while raw != before:  # what stands in parentheses names no area; the innermost first
        before, raw = raw, re.sub(r"\([^()]*\)", "", raw)
    for part in re.split(r"\s*(?:,|;|&|\band\b|\s/\s)\s*", raw):
        part = re.split(r"\s[-—–:]\s|:\s", part)[0].strip()
        if not part or part.strip("`*_ .").lower() in ("none", "n/a", "-", "nothing"):
            continue
        area = model.normalize_area(part)
        if area is None:
            area = "?" + part
        if area not in areas:
            areas.append(area)
    return areas


# `## For Later Stages`, also numbered, in bold or with the first note on the same line; or a sentence that starts so
_LATER_TITLE = re.compile(r"\s*(?:#{1,6}\s|(?:[-*+]\s+)?(?:\*\*|__))[\W\d_]*(?:notes\s+)?for\s+later\s+stages(?![^\W_])"
                          r"\s*(?:\*\*|__)?\s*:?(?:\*\*|__)?(.*)$", re.IGNORECASE)
_LATER_WORDS = re.compile(r"\s*(?:[-*+]\s+)?(?:Notes for|For)\s+[Ll]ater\s+[Ss]tages\b")
_NO_NOTES = re.compile(r"[\W_]*(?:none|nothing|n/?a)(?:\s+(?:so far|yet|to add|to note))?[\W_]*", re.IGNORECASE)


def for_later_part(text: str) -> str:
    """The notes for later stages: all from their heading to the end of the handoff, whose last part they are.

    Where a handoff goes on after them, that comes along: to guess where the notes end would lose some of them.
    """
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        title = _LATER_TITLE.match(line)
        if title or _LATER_WORDS.match(line):
            first = re.sub(r"(?:^|\s+)#+\s*$", "", title.group(1)).strip() if title else line
            part = "\n".join([first, *lines[idx + 1:]]).strip("\n").rstrip()
            own = re.split(r"^#{1,6}\s", part, maxsplit=1, flags=re.MULTILINE)[0]
            return "" if _NO_NOTES.fullmatch(own) else part
    return ""


def parse_handoff(root: str, rel: str) -> Handoff:
    full = os.path.join(root, *rel.split("/"))
    text = read_text(full)
    if text is None:
        return Handoff(path=rel, exists=False)
    h = Handoff(path=rel, exists=True, text=text, mtime=os.path.getmtime(full))
    lines = text.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if re.match(r"^#{1,3}\s+Handoff\b", line.strip(), re.IGNORECASE):
            start = idx
            break
    if start is None:
        return h
    end = start + 1
    blank_seen = False
    for idx in range(start + 1, len(lines)):
        line = lines[idx]
        if not line.strip():
            blank_seen = True  # a blank line between the fields does not end the block
            continue
        m = _HFIELD.match(line)
        name = m.group("name").strip().lower() if m else ""
        if not m or (blank_seen and name not in _HFIELD_NAMES):
            end = idx  # after a blank line, only a field of the block continues it
            break
        end = idx + 1
        value = m.group("value").strip()
        if name == "status":
            word = re.match(r"([A-Za-z_]+)", value.strip("`*_ "))
            h.status = word.group(1).upper() if word else None
        elif name == "round":
            num = re.search(r"\d+", value)
            h.round = int(num.group()) if num else None
        elif name == "blocked on":
            h.blocked_on_raw = value
            h.blocked_on = split_areas(value)
        elif name == "reason":
            h.reason = value
    rest = "\n".join(lines[end:]).strip()
    h.remarks = rest
    h.for_later = for_later_part(text)
    return h


# Mock-ups -----------------------------------------------------------------------------------

_SHOT = re.compile(r"^(?P<screen>.+)-(?P<kind>before|after)-(?P<width>[^.]+)\.png$", re.IGNORECASE)


def mockup_listing(root: str, slug: str) -> Dict[str, object]:
    folder = os.path.join(root, *model.mockup_dir(slug).split("/"))
    screens: Dict[str, Dict[str, object]] = {}
    others: List[str] = []
    if not os.path.isdir(folder):
        return {"folder": model.mockup_dir(slug), "screens": [], "pages": 0, "others": []}
    for name in sorted(os.listdir(folder)):
        rel = f"{model.mockup_dir(slug)}/{name}"
        if name.lower().endswith(".html"):
            screen = name[:-5]
            screens.setdefault(screen, {"screen": screen, "page": None, "before": [], "after": []})
            screens[screen]["page"] = rel
            continue
        m = _SHOT.match(name)
        if m:
            entry = screens.setdefault(m.group("screen"),
                                       {"screen": m.group("screen"), "page": None, "before": [], "after": []})
            entry[m.group("kind").lower()].append({"width": m.group("width"), "file": rel})
            continue
        others.append(rel)
    pages = sum(1 for s in screens.values() if s["page"])
    return {"folder": model.mockup_dir(slug), "screens": list(screens.values()), "pages": pages,
            "others": others}


def mockup_hash(root: str, slug: str) -> Optional[str]:
    """Hash of the mock-up's pages and assets; screenshots are left out."""
    folder = os.path.join(root, *model.mockup_dir(slug).split("/"))
    if not os.path.isdir(folder):
        return None
    digest = hashlib.sha256()
    found = False
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in sorted(filenames):
            if name.lower().endswith(".png"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, folder).replace("\\", "/")
            digest.update(rel.encode("utf-8") + b"\0")
            with open(full, "rb") as fh:
                digest.update(hashlib.sha256(fh.read()).digest())
            found = True
    return digest.hexdigest() if found else None
