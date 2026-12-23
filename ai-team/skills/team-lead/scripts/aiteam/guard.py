"""Write allowlists of dispatched stages, and the decisions of the PreToolUse guard.

The guard is a seat belt, not a sandbox: an agent is told not to work around it,
and the per-stage snapshot (snapshot.py) finds what it changed anyway. Within that
limit it is strict by default:

- the file tools write only the dispatched stage's allowlist and the scratch folder;
- a shell command may write only into a temp folder or that allowlist, through
  any writer the guard can see (redirection, cp/mv/tee/curl -o, Out-File, ...),
  also behind a loop, a block, a PowerShell pipe or a leading `cd <folder>`; it may
  delete, or move away, only what lies there or an untracked file that the stage's
  own run made;
- git and gh run only in their known read-only forms; everything else is denied,
  aliases, variables and `-c` tricks included, also inside `$(...)` and backticks;
- files that hold secrets are not read, printed, copied, sourced or searched, and
  the pipeline's state and snapshots are not read;
- shells fed from a pipe, a here-string or a process substitution, `eval` and
  `Invoke-Expression`, a command name held in a variable, inline code that runs
  git, writes files or comes from the network (a heredoc fed to an interpreter
  included), links and junctions, and in-place editors are denied.
"""

from __future__ import annotations

import fnmatch
import functools
import json
import os
import re
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import model
from .project import PathPattern, norm_key, to_posix

ACTIVE_MAX_AGE = 72 * 3600
FORBIDDEN_PREFIXES = (".git/", ".claude/", ".ai-team/state/", ".ai-team/snapshots/")
UNREADABLE_PREFIXES = (".ai-team/state/", ".ai-team/snapshots/")  # the orchestrator's: no agent reads them

# --- allowlists ----------------------------------------------------------------------------------


def _dedupe(items: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for item in items:
        key = norm_key(item)
        if item and key not in seen:
            seen.add(key)
            out.append(to_posix(item).strip("/"))
    return out


def forbidden_path(rel: str) -> bool:
    """A project path no stage may ever write, whatever an ADR says."""
    rel = to_posix(rel).strip()
    if not rel or os.path.isabs(rel) or re.match(r"^[A-Za-z]:", rel) or rel.startswith(("//", "\\\\")):
        return True
    parts = rel.split("/")
    if ".." in parts:
        return True
    low = rel.lower() + "/"
    if low == ".git/" or low.startswith(FORBIDDEN_PREFIXES) or rel == model.PROJECT_FILE:
        return True
    return False


def stage_allowlist(ctx: Any, number: int) -> Dict[str, List[str]]:
    """What the stage may write in the project with its file tools and its shell."""
    slug, proj, led = ctx.slug, ctx.project, ctx.led
    exact: List[str] = []
    dirs: List[str] = []
    patterns: List[str] = []
    if number == 2:
        exact += [model.artifact_path("Copy file", slug), model.artifact_path("Copy audit", slug)]
    elif number == 3:
        exact.append(model.artifact_path("UI spec", slug))
        dirs.append(model.mockup_dir(slug))
    elif number == 4:
        exact.append(model.artifact_path("ADR", slug))
    elif number == 5:
        exact += ctx.radius_files("Source")
    elif number == 6:
        exact += ctx.radius_files("Infra")
    elif number == 7:
        patterns += [p.token for p in proj.tests]
    merge = led.get("merge") or {}
    for item in merge.get("files", []):
        if item.get("owner") == number:
            exact.append(item["path"])
    handoff = model.handoff_path(slug, number)
    if handoff and not model.is_review(number):
        exact.append(handoff)
    deny_read: List[str] = []
    if number == 9:  # the second review stays independent of the first
        deny_read.append(model.handoff_path(slug, model.REVIEW_STAGE))
    exact = [e for e in exact if not forbidden_path(e)]
    return {"exact": _dedupe(exact), "dirs": _dedupe(dirs), "patterns": patterns, "deny_read": deny_read}


def is_allowed(allow: Dict[str, List[str]], rel: str) -> bool:
    rel = to_posix(rel).strip("/")
    if forbidden_path(rel):
        return False
    key = norm_key(rel)
    if key in {norm_key(e) for e in allow.get("exact", [])}:
        return True
    for d in allow.get("dirs", []):
        if key.startswith(norm_key(d).rstrip("/") + "/"):
            return True
    return any(PathPattern.compile(tok).matches(rel) for tok in allow.get("patterns", []))


def write_active(root: str, payload: Dict[str, Any]) -> None:
    path = os.path.join(root, *model.ACTIVE_DISPATCH.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2)


def read_active(root: str) -> Optional[Dict[str, Any]]:
    path = os.path.join(root, *model.ACTIVE_DISPATCH.split("/"))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        old = time.time() - float(data.get("created", 0)) > ACTIVE_MAX_AGE
    except (OSError, ValueError, TypeError, AttributeError):    # none there, or not what write_active wrote
        return None
    return None if old else data


def clear_active(root: str) -> None:
    path = os.path.join(root, *model.ACTIVE_DISPATCH.split("/"))
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


# --- path helpers --------------------------------------------------------------------------------


def _norm_abs(path: str) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except OSError:
        return os.path.normcase(os.path.abspath(path))


def inside(path: str, folder: str) -> bool:
    p, f = _norm_abs(path), _norm_abs(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def find_root(cwd: str) -> str:
    """The feature folder: the nearest folder up from cwd that holds .git or an active dispatch.

    A worktree's folder holds a .git file, so the search never climbs out of it into
    the main folder.
    """
    cur = os.path.abspath(cwd)
    while True:
        if os.path.isfile(os.path.join(cur, *model.ACTIVE_DISPATCH.split("/"))) or \
                os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return os.path.abspath(cwd)
        cur = parent


def temp_dirs(event: Dict[str, Any]) -> List[str]:
    dirs = [tempfile.gettempdir()]
    for var in ("TMP", "TEMP", "TMPDIR"):
        if os.environ.get(var):
            dirs.append(os.environ[var])
    if event.get("scratchpad_dir"):
        dirs.append(event["scratchpad_dir"])
    if os.name != "nt":
        dirs.append("/tmp")
    return dirs


# --- secrets -------------------------------------------------------------------------------------

_SECRET_NAME = (r"(?:\.env(?:\.[\w.-]+)?|[\w.-]*\.(?:pem|key|pfx|p12|kdbx|jks|keystore)|"
                r"id_(?:rsa|dsa|ecdsa|ed25519)|secrets?\.(?:json|ya?ml|toml)|[\w.-]*\.secrets?\.[\w]+|"
                r"credentials(?:\.json)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|"
                r"appsettings\.(?:development|local|secrets)\.json|local\.settings\.json|"
                r"terraform\.tfvars|[\w.-]*\.auto\.tfvars|\.htpasswd|"
                r"gh/hosts\.yml|\.docker/config\.json|\.kube/config|\.azure/(?:accessTokens|msal_token_cache)\.\w+)")
_SECRET = re.compile(rf"(?:^|/){_SECRET_NAME}$", re.IGNORECASE)
_NOT_SECRET = re.compile(r"\.env\.(?:example|sample|template|dist|defaults|schema)$|(?:^|/)public\.pem$",
                         re.IGNORECASE)
_SECRET_IN_TEXT = re.compile(rf"(?<![\w.-]){_SECRET_NAME}(?![\w-])", re.IGNORECASE)
_SECRET_GLOB = re.compile(r"\.env\b|\.pem\b|\.key\b|\.pfx\b|\.p12\b|id_rsa|id_ed25519|secrets?\.|"
                          r"credentials|\.npmrc|\.pypirc|\.netrc", re.IGNORECASE)


def is_secret_path(path: str) -> bool:
    p = to_posix(path).rstrip("/")
    return bool(_SECRET.search(p)) and not _NOT_SECRET.search(p)


def secret_names_in(text: str) -> List[str]:
    found = [m.group(0) for m in _SECRET_IN_TEXT.finditer(text)]
    return [f for f in found if not _NOT_SECRET.search(f)]


# What a glob with a pattern is tried on. secrets.yml and secrets.toml are left out: `*.yml` and `*.toml` look
# for CI and project files most often, and each such search would have to run twice.
_SECRET_SAMPLES = (".env", ".env.local", "x.pem", "x.key", "x.pfx", "x.p12", "x.jks", "id_rsa", "id_ed25519",
                   "credentials", "credentials.json", "secrets.json", "secrets.yaml", ".npmrc", ".netrc",
                   ".pypirc", "terraform.tfvars")


def _expand_braces(glob: str) -> List[str]:
    m = re.search(r"\{([^{}]*)\}", glob)   # the innermost pair first
    if not m:
        return [glob]
    return [g for part in m.group(1).split(",") for g in _expand_braces(glob[:m.start()] + part + glob[m.end():])]


def _glob_parts(glob: str) -> List[str]:
    """The globs in one Grep `glob`: it is split on spaces and on the commas outside braces."""
    return re.findall(r"(?:\{(?:[^{}]|\{[^{}]*\})*\}|[^\s,])+", glob)


def _glob_finds(glob: str, name: str) -> bool:
    """Whether a Grep `glob` finds a file of that name, and also True where that is not plain to see. The last
    part that matches decides, a glob that only leaves files out finds all the others, and a part that starts
    with # is a comment."""
    if glob.count("{") > 5 or not glob.isascii():
        return True
    parts = [part for part in _glob_parts(glob) if not part.startswith("#")]
    found = all(part.startswith("!") for part in parts)
    for part in parts:
        for plain in _expand_braces(part[1:] if part.startswith("!") else part):
            odd = re.search(r"[\[\]{}\\]", plain) or re.search(r"[{,][,}]", part)
            if not part.startswith("!"):
                last = plain.rstrip("/").rsplit("/", 1)[-1].lower()
                found = found or bool(odd) or fnmatch.fnmatchcase(name.lower(), last)
            elif not odd and "/" not in plain and fnmatch.fnmatchcase(name, plain):
                found = False
    return found


def _secret_of_glob(glob: str) -> Optional[str]:
    """A file holding secrets that a Grep glob finds: such a glob overrides .gitignore."""
    if glob.count("{") > 5:
        return ".env"  # too many forms to try: no plain search needs them
    for part in _glob_parts(glob):
        if part.startswith("!"):
            continue  # it leaves files out
        for plain in _expand_braces(part):
            last = plain.rstrip("/").rsplit("/", 1)[-1].lower()
            if re.search(r"[*?\[{}]", plain.replace("**/", "")):
                named = _SECRET_GLOB.search(plain) or secret_names_in(plain)
            else:
                named = is_secret_path(plain)   # one name: it is judged as Read judges it
            found = plain if named else next((n for n in _SECRET_SAMPLES if fnmatch.fnmatchcase(n, last)), None)
            if found:
                return found
    return None


# Commands that name a file without reading what it holds. Any other command that names a file
# holding secrets is denied: the list of commands that can read a file has no end.
_LISTERS = {"ls", "dir", "test", "[", "stat", "file", "wc", "du", "echo", "printf", "find", "test-path", "[[",
            "get-childitem", "gci", "get-item", "gi", "get-filehash", "write-output", "write-host", "export"}

# --- shell parsing -------------------------------------------------------------------------------
#
# One scanner reads a command the way its shell would split it. Bash and PowerShell differ in their
# escape character, comments, braces and here-documents, so it is told which one runs. Quotes,
# comments, line continuations and operators are recognised where they stand, so a quoted `>` is a
# word and an unquoted one is not. The bodies of heredocs and here-strings are data, kept beside the
# command they are fed to. What `$(...)`, backticks and `<(...)` run is read as commands of its own,
# and so is a script handed to `bash -c`, `pwsh -Command` or `cmd /c`.


class _Op(str):
    """A redirection operator, as opposed to a quoted word with the same text."""


class _Segment(list):
    """The words of one command, with its redirections: an _Op and the word after it."""

    def __init__(self, before: str = "") -> None:
        super().__init__()
        self.before = before       # the operators between the command before it and this one
        self.fed: List[str] = []   # the text its input holds, as far as the command line shows it
        # PowerShell only, see _ps_link:
        self.args: List[str] = []                  # its words, those in brackets included
        self.feeder: Optional["_Segment"] = None   # the command whose output its pipe brings
        self.item: Optional["_Segment"] = None     # the command whose output `$_` stands for
        self.files: Optional[List[str]] = None     # what _ps_files and _ps_listed found for it
        self.listed: Optional[List[str]] = None


class _Arg(str):
    """A PowerShell word: a list `a,b`, a quoted text, or `$(...)` for an argument in brackets."""

    parts: List["_Arg"]                 # the items of a list, or the word itself
    quoted: bool
    inner: Optional[List[_Segment]]     # the statements in the brackets

    def __new__(cls, text: str, quoted: bool = False, inner: Optional[List[_Segment]] = None) -> "_Arg":
        arg = super().__new__(cls, text.replace("\0", ","))   # the scanner writes a quoted comma as \0
        arg.quoted = quoted
        arg.inner = inner
        arg.parts = [arg] if "," not in text else [_Arg(part, quoted) for part in text.split(",")]
        return arg


_OPERATORS = {
    "Bash": re.compile(r"&>>|&>|<<<|<<-|<<|<>|<&|>>|>\||>&|&&|\|\||\|&|;;&|;;|;&|[<>&|;()]"),
    "PowerShell": re.compile(r">>|>&|&&|\|\||[<>&|;(){}]"),
}
_REDIRECTIONS = {">", ">>", ">|", ">&", "&>", "&>>", "<", "<>", "<&", "<<<"}
_PLAIN_RUN = re.compile(r"[^\s\\\"'`$#@<>&|;(){}]+")
_HEREDOC_WORD = re.compile(r"[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[^\s<>|;&()'\"\\])+)")
_HERESTRING = re.compile(r"@(['\"])[ \t]*\r?\n(.*?)(?:(?<=\n)|\r?\n)\1@", re.DOTALL)
_ANSI_C = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
_TEST_END = re.compile(r"\s\]\](?=[\s;&|)]|$)")
# After these operators a `'` in a double-quoted `"${x:-can't}"` is an ordinary character.
_DEFAULT_VALUE = re.compile(r"\$\{!?\w+(?:\[[^\]]*\])?:?[-+=?]")
_PS_QUOTES = {**dict.fromkeys(range(0x2018, 0x201C), "'"), **dict.fromkeys(range(0x201C, 0x201F), '"')}
_PS_PARAM = re.compile(r"(-[A-Za-z]+):(.+)$", re.DOTALL)   # -FilePath:x  ->  -FilePath x
_PS_ASSIGN = re.compile(r"(?:(?:^|,)(?:\[[\w.\[\]]+\])?\$[\w:.{}\[\]]+?)+(?:\?\?|[-+*/%])?=(.*)$", re.DOTALL)
_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "}", "try", "finally", "return"}
_CONDITIONS = {"if", "elif", "while", "until", "!"}
_PS_OPERATOR = re.compile(r"(?:[,=+]|^-[ci]?(?:eq|ne|(?:not)?(?:like|match|in|contains)|replace|split|join|and|or))$",
                          re.IGNORECASE)
_FIND_ACTIONS = {"-exec", "-execdir", "-ok", "-okdir", "-delete"}
_WRAPPERS = {"env", "time", "nice", "nohup", "command", "builtin", "exec", "sudo", "doas", "busybox", "timeout",
             "stdbuf", "ionice", "caffeinate", "uv", "uvx", "pipenv", "poetry", "npx", "pnpm", "bunx", "yarn"}
# The options of a wrapper whose value is the next word: without them that value is taken for the command.
_WRAPPER_VALUES = {"timeout": {"-k", "--kill-after", "-s", "--signal"}, "nice": {"-n", "--adjustment"},
                   "ionice": {"-c", "--class", "-n", "--classdata", "-p"},
                   "env": {"-u", "--unset", "-C", "--chdir"}, "sudo": {"-u", "--user", "-g", "--group"},
                   "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
                   "xargs": {"-I", "-n", "--max-args", "-P", "--max-procs", "-L", "--max-lines", "-d",
                             "--delimiter", "-a", "--arg-file", "-s", "--max-chars", "-E"}}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "pwsh", "powershell", "cmd"}
_UNRESOLVABLE = re.compile(r"[$`{}*?\[]")


def _heredoc_end(text: str, delimiter: str, tabs: bool, start: int) -> Optional["re.Match[str]"]:
    indent = r"\t*" if tabs else ""
    return re.compile(rf"^{indent}{re.escape(delimiter)}\r?$", re.MULTILINE).search(text, start)


def _end(text: str, i: int, close: str, shell: str, stop: int, in_quotes: bool = False) -> int:
    """Where the `close` stands that ends a quote, `$(` or `${` opened just before i, or -1."""
    if close == "'":
        return text.find("'", i, stop)
    bash = shell == "Bash"
    quoted = close in "\"`"
    while i < stop:
        c = text[i]
        step = 1
        inner = ""
        if c == close:
            return i
        if c == ("\\" if bash else "`"):
            step = 2
        elif text.startswith("$(", i):
            step, inner = 2, ")"
        elif text.startswith("${", i):
            step, inner = 2, "}"
        elif bash and c == "`":
            inner = "`"
        elif not quoted and c in "'\"" and not (in_quotes and c == "'"):
            inner = c
        elif close == ")" and c == "(":
            inner = ")"
        elif close == ")" and c == "#" and text[i - 1] in " \t\n;":
            step = max(text.find("\n", i, stop) - i, 1)  # an apostrophe in a comment opens no quote
        elif bash and close == ")" and text.startswith("<<", i) and text[i - 1] != "<":
            word = _HEREDOC_WORD.match(text, i + 2 + text.startswith("<<-", i))
            line_end = text.find("\n", i, stop)
            if word and line_end >= 0 and not text[word.end():line_end].strip():
                last = _heredoc_end(text, re.sub(r"['\"\\]", "", word.group(1)), text[i + 2] == "-", line_end + 1)
                step = last.end() - i if last else 2
            else:
                step = 2
        if inner:
            default = bash and inner == "}" and (close == '"' or in_quotes) and _DEFAULT_VALUE.match(text, i)
            i = _end(text, i + step, inner, shell, stop, bool(default))
            if i < 0:
                return -1
            step = 1
        i += step
    return -1


def _inner_scripts(text: str, shell: str) -> List[str]:
    """The scripts of `$(...)` and backticks in text that is data otherwise: a double-quoted string, a heredoc."""
    bash = shell == "Bash"
    scripts: List[str] = []
    i = 0
    for m in re.finditer(r"\\.|`|\$\(" if bash else r"`.|\$\(", text, re.DOTALL):
        if m.start() < i or len(m.group()) == 2 and m.group() != "$(":
            continue
        close = ")" if m.group() == "$(" else "`"
        end = _end(text, m.end(), close, shell, len(text))
        script = text[m.end():end if end >= 0 else len(text)]
        scripts += _script(script, shell) if close == ")" else [re.sub(r"\\([\\`$])", r"\1", script)]
        i = end + 1 if end >= 0 else len(text)
    return scripts


def _script(text: str, shell: str) -> List[str]:
    """The content of `$(...)` as a script, or only the scripts within it when it is arithmetic, `$((...))`."""
    if shell == "Bash" and text.startswith("(") and _end(text, 1, ")", shell, len(text)) == len(text) - 1:
        return _inner_scripts(text, shell)
    return [text]


def _scan(command: str, shell: str, by_line: bool = False) -> Optional[Tuple[List[_Segment], List[str], str]]:
    """The commands of a text, the scripts inside them, and the text without comments and bodies.

    None when a quote or a parenthesis never closes. Read again `by_line`, one that does not close on
    its own line is an ordinary character, so that a single odd quote cannot hide the lines after it.
    """
    bash = shell == "Bash"
    if not bash:
        command = command.translate(_PS_QUOTES)   # PowerShell takes curly quotes for straight ones
    escape = "\\" if bash else "`"
    operators = _OPERATORS["Bash" if bash else "PowerShell"]
    segments: List[_Segment] = []
    scripts: List[str] = []
    kept: List[str] = []        # the text, piece by piece
    copied = 0                  # what of the command `kept` holds so far
    bodies: List[str] = []      # PowerShell here-strings
    waiting: List[Tuple[_Segment, str, bool, bool]] = []   # heredocs whose body starts on the next line
    current = _Segment()
    word: Optional[List[str]] = None
    plain = True                # no part of the word is quoted or escaped
    text_word = False           # it begins with a quote
    i, n = 0, len(command)

    def add(piece: str, literal: bool = False) -> None:
        nonlocal word, plain, text_word
        if word is None:
            word, plain, text_word = [], True, command[i] in "'\""
        word.append(piece.replace(",", "\0") if literal and not bash else piece)
        plain = plain and not literal

    def end_word() -> None:
        nonlocal word, current
        if word is None:
            return
        text, word = "".join(word), None
        if bash and (text == ";" or text == "+" and current[-1:] == ["{}"]) and _FIND_ACTIONS & set(current):
            first = min(current.index(a) for a in _FIND_ACTIONS if a in current)
            head = current[:first]            # the end of find's -exec: its next action is read as a find again
            end_segment("")
            current.extend(head)
            return
        param = None if bash else _PS_PARAM.match(text)
        words = param.groups() if param else [text]
        current.extend(words if bash else [_Arg(w, text_word) for w in words])

    def end_segment(op: str) -> None:
        nonlocal current
        end_word()
        if current:
            segments.append(current)
            current = _Segment(op)
        else:
            current.before += op

    while i < n:
        c = command[i]
        if by_line:
            stop = command.find("\n", i)
            stop = n if stop < 0 else stop
        else:
            stop = n
        run = _PLAIN_RUN.match(command, i)
        if run:
            add(run.group())
            i = run.end()
            continue
        if c == "\n":
            end_word()
            i += 1
            if not bash and current and current[-1].endswith(",") and current[-1].parts[-1] == "":
                continue       # a PowerShell list goes on in the next line
            end_segment("\n")
            for seg, delimiter, quoted, tabs in waiting:
                last = _heredoc_end(command, delimiter, tabs, i)
                if not last:
                    break  # no end line: what follows is read as commands
                body = command[i:last.start()]
                seg.fed.append(body)
                if not quoted:
                    scripts += _inner_scripts(body, shell)
                kept.append(command[copied:i])
                i = copied = min(last.end() + 1, n)
            waiting = []
            continue
        if c.isspace():
            end_word()
            if bash and current[-1:] == ["[["] and all(w in _KEYWORDS for w in current[:-1]):
                # `(`, `|`, `<` and `>` are no operators in a test
                last_test = _TEST_END.search(command, i)
                if last_test:
                    scripts += _inner_scripts(command[i:last_test.start()], shell)
                    current.append(command[i:last_test.start()].strip())
                    i = last_test.start()
            i += 1
            continue
        if c == escape:
            follows = command[i + 1:i + 2]
            if follows == "\n" or command[i + 1:i + 3] == "\r\n":
                i += 2 if follows == "\n" else 3
            elif bash and os.name == "nt" and i and re.match(r"[\w.:~]", command[i - 1]) and \
                    re.match(r"[\w.\-~]", follows):
                # Git Bash commands on Windows carry Windows paths (C:\Users\...). A backslash
                # between two path characters is a separator here, not an escape: spell it as one.
                add("/")
                i += 1
            else:
                add(follows, True)
                i += 2
            continue
        if c == "#" and word is None:
            end = command.find("\n", i)
            kept.append(command[copied:i])
            i = copied = n if end < 0 else end
            continue
        if not bash and command.startswith("<#", i):
            end = command.find("#>", i + 2)
            if end >= 0:
                kept.append(command[copied:i])
                i = copied = end + 2
                continue
        here = None if bash or c != "@" else _HERESTRING.match(command, i)
        if here:
            bodies.append(here.group(2))
            if here.group(1) == '"':
                scripts += _inner_scripts(here.group(2), shell)
            add("", True)
            current.fed.append(here.group(2))
            kept += [command[copied:i], "''"]
            i = copied = here.end()
            continue
        ansi = _ANSI_C.match(command, i) if bash and command.startswith("$'", i) else None
        if ansi:
            coded = re.search(r"\\[xuU0-7c]", ansi.group(1))   # a character by its number: not to be read here
            add(("$" if coded else "") + re.sub(r"\\(.)", r"\1", ansi.group(1), flags=re.DOTALL), True)
            i = ansi.end()
            continue
        if bash and command.startswith('$"', i):
            i += 1
            continue
        opened, close = "", ""
        if c in "'\"" or bash and c == "`":
            opened = close = c
        elif command.startswith("$(", i) or bash and word is None and command.startswith(("<(", ">("), i):
            opened, close = command[i:i + 2], ")"
        elif command.startswith("${", i):
            opened, close = "${", "}"
        elif bash and c == "(" and (word and word[-1].endswith("=") or word is None and command.startswith("((", i)
                                    and all(w in _KEYWORDS or w == "for" for w in current)
                                    and command.startswith("))", _end(command, i + 2, ")", shell, stop))):
            opened, close = "(", ")"      # an array, or arithmetic
        if opened:
            if not bash and word and word[-1].endswith("=") and _PS_ASSIGN.match("".join(word)):
                end_word()                # `$x='git'` reads like `$x = 'git'`
            end = _end(command, i + len(opened), close, shell, stop)
            if end < 0 and not by_line:
                return None
            if end < 0:
                i += 1                    # the odd quote itself is dropped
                if opened not in "'\"`":
                    add(opened[0])
                continue
            content = command[i + len(opened):end]
            if c == "'":
                add(content, True)
            elif c == '"':
                scripts += _inner_scripts(content, shell)
                add(re.sub(r"\\([\\\"$`])|\\\n", r"\1", content) if bash
                    else re.sub(r"`(.)", r"\1", content, flags=re.DOTALL), True)
            else:
                if opened == "`":
                    scripts.append(re.sub(r"\\([\\`$])", r"\1", content))
                elif close == ")" and opened != "(":
                    scripts += _script(content, shell) if opened == "$(" else [content]
                else:
                    scripts += _inner_scripts(content, shell)
                add(command[i:end + 1], True)
            i = end + 1
            continue
        found_op = operators.match(command, i)
        if not found_op:
            add(c)
            i += 1
            continue
        op = found_op.group()
        i = found_op.end()
        if op in _REDIRECTIONS or op in ("<<", "<<-"):
            if word and plain and re.match(r"\d+$" if bash else r"[\d*]$", "".join(word)):
                word = None               # the stream's number, as in `2>`
            end_word()
            if op in _REDIRECTIONS:
                current.append(_Op(op))
                continue
            mark = _HEREDOC_WORD.match(command, i)
            if mark:
                delimiter = re.sub(r"['\"\\]", "", mark.group(1))
                waiting.append((current, delimiter, delimiter != mark.group(1), op == "<<-"))
                i = mark.end()
        else:
            end_segment(op)
    end_segment("")
    kept.append(command[copied:])
    for seg in segments:
        seg.fed += [w for op, w in zip(seg, seg[1:]) if isinstance(op, _Op) and op == "<<<"]
    for k, seg in enumerate(segments[1:]):
        if seg.before[:1] == "|" and seg.before[:2] != "||":   # a pipe feeds it what the command before gives
            giver = segments[k]
            seg.fed = giver.fed + [" ".join(giver)] + seg.fed
            if any(w.startswith("$") for w in giver):
                seg.fed = bodies + seg.fed        # `$code | python -`, with the here-string held in $code
    if not bash:
        _ps_link(segments + [current])            # the last one is empty and holds the operators at the end
    return segments, scripts, "".join(kept)


def _ps_link(segments: List[_Segment]) -> None:
    """Give each PowerShell command its arguments in brackets, what its pipe brings and what `$_` stands for."""
    levels: List[Tuple[Optional[_Segment], Optional[_Segment], List[_Segment]]] = []
    last: Optional[_Segment] = None    # the command before on this level, and what stands between: "" for a bracket
    link = ";"
    item: Optional[_Segment] = None
    statements: List[_Segment] = []    # the last command of each statement on this level
    for seg in segments:
        for op in re.findall(r"&&|\|\||.", seg.before, re.DOTALL):
            if op in "({":
                owner = None if link else last
                levels.append((owner, item, statements))
                item = owner.feeder if op == "{" and owner is not None and owner.feeder is not None else item
                last, link, statements = None, ";", []
            elif op in ")}":
                if levels:
                    group = _Arg("$(...)", inner=statements)
                    last, item, statements = levels.pop()
                    if last is None:                     # `(Get-ChildItem src).FullName | ...`
                        last = _Segment()
                        statements.append(last)
                    last.args = [a for a in last.args if a != "@"] + [group]
                    link = ""
            elif op == "|" or link != "|":               # a line may end after its pipe
                link = "|" if op == "|" else ";"
        seg.args, seg.item = list(seg), item
        if seg and not link and last is not None:        # it goes on after a bracket
            last.args += seg[1:] if re.match(r"\.(?:FullName|Path)$|\[-?\d+\]$", seg[0], re.IGNORECASE) else seg
        elif seg:
            seg.feeder = last if link == "|" else None
            statements[len(statements) - (seg.feeder is not None):] = [seg]
            last = seg
        link = "" if seg else link


@functools.lru_cache(maxsize=64)
def _read_command(command: str, shell: str) -> Tuple[List[_Segment], str]:
    """All commands of a text, those inside `$(...)` included, and the text without comments and bodies."""
    segments, scripts, text = _scan(command, shell) or _scan(command, shell, by_line=True)
    for script in scripts:
        segments = segments + _read_command(script, shell)[0]
    return segments, text


def _words(segment: List[str]) -> List[str]:
    """A command's words without its redirections."""
    return [w for k, w in enumerate(segment)
            if not isinstance(w, _Op) and not (k and isinstance(segment[k - 1], _Op))]


def _inputs(segment: List[str]) -> List[str]:
    """The files a command reads by redirection."""
    return [w for op, w in zip(segment, segment[1:]) if isinstance(op, _Op) and op in ("<", "<>")]


def _cmd_name(token: str) -> str:
    name = to_posix(token).rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _ps_assignment(seg: List[str]) -> Optional[List[str]]:
    """What stands right of a PowerShell `$a =`, `$a +=` or `$a, $b =`, or None when it is no assignment."""
    for count in range(1, 6):
        m = _PS_ASSIGN.match("".join(seg[:count]))
        if m:
            return ([_Arg(m.group(1))] if m.group(1) else []) + seg[count:]
    return None


def _called(segment: _Segment) -> bool:
    """Whether PowerShell's call operator stands before a command: `& $g push`, `& ('git') push`."""
    return any(isinstance(w, _Arg) for w in segment) and bool(re.search(r"(?:^|[^&])&\(*$", segment.before))


def _is_text(segment: _Segment, seg: List[str], k: int) -> bool:
    """Whether a word is only a text in PowerShell: `$x = 'git'`, `$_.Name -eq 'git'`, `'git', 'gh'`."""
    if not getattr(seg[k], "quoted", False) or not k and _called(segment):
        return False
    beside = seg[k - 1:k] or seg[1:2]
    return not beside or bool(_PS_OPERATOR.search(beside[0]))


def _unwrap(segment: List[str], shell: str = "Bash") -> Tuple[List[str], List[str]]:
    """Strip redirections, keywords, assignments and wrappers (env, xargs, find -exec): (assignments, command)."""
    assigns: List[str] = []
    seg = _words(segment)
    while seg:
        name = _cmd_name(seg[0])
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", seg[0]):
            assigns.append(seg.pop(0))
            continue
        if seg[0].lower() in _KEYWORDS:
            seg.pop(0)
            continue
        if seg[0] == "function":
            del seg[:2]
            continue
        assigned = None if shell == "Bash" else _ps_assignment(seg)
        if assigned is not None:
            seg = assigned
            continue
        if name == "command" and seg[1:2] in (["-v"], ["-V"]):
            break  # it only looks the name up
        if name in _WRAPPERS or name == "xargs":
            seg.pop(0)
            if name in ("uv", "uvx", "pipenv", "poetry", "npx", "pnpm", "bunx", "yarn") and \
                    seg and seg[0] in ("run", "exec", "x"):
                seg.pop(0)
            values = _WRAPPER_VALUES.get(name, set())
            replaced = ""
            while seg and (seg[0].startswith("-") and seg[0] != "-" or name == "env" and "=" in seg[0]):
                opt = seg.pop(0)
                value = seg.pop(0) if opt in values and seg else ""
                if name == "xargs" and re.match(r"-I|-i|--replace", opt):
                    replaced = value or re.sub(r"^(?:-I|-i|--replace=?)", "", opt) or "{}"
            if name == "timeout" and seg:
                seg.pop(0)
            if name == "xargs":  # whatever the pipe feeds in
                seg = [a.replace(replaced or "{}", "$XARGS_INPUT") for a in seg] + \
                    ([] if replaced else ["$XARGS_INPUT"])
            continue
        if name == "find" and _FIND_ACTIONS & set(seg) - {"-delete"}:
            seg = seg[min(seg.index(a) for a in _FIND_ACTIONS - {"-delete"} if a in seg) + 1:]
            continue
        break
    return assigns, seg


_PWSH_VALUE = re.compile(r"-(?:ep|ex\w*|version|w|window\w*|\w+format|configurationname|settingsfile|wd|"
                         r"workingdirectory)$", re.IGNORECASE)


def _nested(segment: List[str], shell: str) -> List[Tuple[str, str]]:
    """Scripts handed to another shell in this command: (shell, script)."""
    found = []
    words, seg = _words(segment), _unwrap(segment, shell)[1]
    for i, tok in enumerate(words):
        name = _cmd_name(tok)
        rest = words[i + 1:]
        if name in ("bash", "sh", "zsh", "dash", "ksh"):
            for j, arg in enumerate(rest):
                if arg == "-c" or (arg.startswith("-") and not arg.startswith("--") and arg.endswith("c")):
                    if j + 1 < len(rest):
                        found.append(("Bash", rest[j + 1]))
                    break
        elif name in ("pwsh", "powershell"):
            for j, arg in enumerate(rest):
                low = arg.lower()
                if low in ("-command", "-c", "-commandwithargs", "-cwa"):
                    found.append(("PowerShell", " ".join(rest[j + 1:])))
                    break
                if low in ("-file", "-f"):
                    break
                if words[i:] == seg and not low.startswith("-") and not (j and _PWSH_VALUE.match(rest[j - 1])):
                    found.append(("PowerShell", " ".join(rest[j:])))   # -Command is what it takes without a name
                    break
        elif name == "cmd":
            for j, arg in enumerate(rest):
                if re.match(r"//?[ck]$", arg.lower()):   # Git Bash writes `//c`
                    # its options `/s` and `/q` are no paths, and what is left reads much like PowerShell
                    script = re.sub(r"(?<!\S)//?[abd-jl-z](?!\S)", "", " ".join(rest[j + 1:]), flags=re.IGNORECASE)
                    found.append(("PowerShell", script))
                    break
    seg = [w for w in seg if w != "--"]
    if shell == "Bash" and seg[:1] == ["trap"] and len(seg) > 2 and not seg[1].startswith("-"):
        # a variable in it holds most often a temp file made before: `trap 'rm -f "$tmp"' EXIT`
        found.append(("Bash", re.sub(r"\$(?!\{?PWD\b)(?:\w+|\{[^}]*\})", "/tmp/x", seg[1])))
    return found


@functools.lru_cache(maxsize=64)
def _scripts(command: str, shell: str) -> List[Tuple[List[_Segment], str, str]]:
    """The commands of a text, the text itself and its shell, then the same for each script it hands to a shell."""
    found = []
    level = {(shell, command): None}
    for _ in range(4):   # the text and three scripts deep, each script once
        inner: Dict[Tuple[str, str], None] = {}
        for kind, script in level:
            segments, text = _read_command(script, kind)
            found.append((segments, text, kind))
            for segment in segments:
                inner.update(dict.fromkeys(_nested(segment, kind)))
        level = inner
    return found


@functools.lru_cache(maxsize=64)
def _commands(command: str, shell: str) -> List[Tuple[_Segment, List[str], List[str], str]]:
    """Every command in all of these: as it stands, its assignments, its words less the wrappers, its shell."""
    return [(segment, *_unwrap(segment, inner), inner)
            for segments, _, inner in _scripts(command, shell) for segment in segments]


# A program in a folder that is known shows its name: `& "$PWD\.venv\Scripts\python.exe"`.
_PS_KNOWN_FOLDER = re.compile(r"\$\{?(?:env:|PWD\}?[\\/])", re.IGNORECASE)
_STDIN_DEVICE = re.compile(r"^/(?:dev/(?:stdin|fd/\d+|tty|(?:tcp|udp)/.+)|proc/(?:self|\d+)/fd/\d+)$")
_FROM_NETWORK = re.compile(r"(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)(?:\.exe)?\s", re.IGNORECASE)


def _unseen_script(segment: _Segment, seg: List[str], shell: str) -> Optional[str]:
    """Text the guard cannot read: eval, `| sh`, `<(...)`, `curl ... | python`, encoded commands, `$x` as a command."""
    if shell != "Bash":
        called = _words(segment)[:1] if _called(segment) else seg[1:2] if seg[:1] == ["."] else []
        if called and called[0].startswith("$") and not _PS_KNOWN_FOLDER.match(called[0]):
            return f"{called[0]} (a command name held in a variable)"
    if not seg or _is_text(segment, seg, 0):
        return None
    if shell == "Bash" and seg[0].startswith(("$", "`")):
        if not (re.match(r"\$\w+$", seg[0]) and len(seg) == 1 and _CONDITIONS & set(_words(segment)[-2:-1])):
            return f"{seg[0]} (a command name held in a variable)"
    name = _cmd_name(seg[0])
    if name in ("eval", "invoke-expression", "iex", "alias", "set-alias", "sal", "new-alias", "nal"):
        return name
    if _script_from_input(segment, seg) and any(_FROM_NETWORK.match(text) for text in segment.fed):
        return f"{name} reading a script from the network"
    inputs = _inputs(segment)
    if name in ("source", "."):
        for a in seg[1:]:
            if "<(" in a or _STDIN_DEVICE.match(a):
                return f"{name} {a}"
    if name in _SHELLS:
        lowered = [a.lower() for a in seg[1:]]
        if name in ("pwsh", "powershell") and any(a in ("-encodedcommand", "-e", "-ec", "-enc") for a in lowered):
            return f"{name} -EncodedCommand"
        posix = name not in ("pwsh", "powershell", "cmd")
        inline_at = [k for k, a in enumerate(lowered)
                     if a in ("-c", "-command", "/c", "/k", "//c", "//k", "-commandwithargs", "-cwa")
                     or (posix and re.match(r"^-[a-z]*c$", a))]
        if inline_at and lowered[inline_at[0] + 1:inline_at[0] + 2] in (["-"], ["$xargs_input"]):
            return f"{name} reading a script from its input"
        if not inline_at and any("<(" in a for a in seg[1:] + inputs):
            return f"{name} <("
        strip = ("-", "/") if name == "cmd" else ("-",)
        rest = [a for k, a in enumerate(seg[1:])   # less the value of `-o pipefail`
                if not (posix and k and re.match(r"[-+][a-z]*o$", lowered[k - 1]))]
        args = [a for a in rest + inputs if not a.startswith(strip) and not _STDIN_DEVICE.match(a)]
        if not inline_at and (not args or posix and "-s" in rest):
            return f"{name} reading a script from its input"
    return None


def unseen_script(command: str, shell: str = "Bash") -> Optional[str]:
    """The first such text in a command, also in a script it hands to another shell."""
    found = (_unseen_script(segment, seg, inner) for segment, _, seg, inner in _commands(command, shell))
    return next(filter(None, found), None)


# Interpreters' inline code, and what in it runs a command or writes a file.
_INLINE_FLAGS = {"python": {"-c"}, "py": {"-c"}, "node": {"-e", "-p", "--eval", "--print"},
                 "ruby": {"-e"}, "perl": {"-e", "-E"}, "php": {"-r"}, "bun": {"-e", "--eval"}, "deno": {"eval"}}
_CODE_RISK = re.compile(
    r"\b(?:subprocess|os\s*\.\s*(?:system|popen|exec\w*|spawn\w*|remove|unlink|rename|replace|rmdir|makedirs|"
    r"mkdir|symlink|link)|child_process|(?<!\.)exec\s*\(|exec(?:Sync|File\w*)\s*\(|spawn(?:Sync)?\s*\(|"
    r"(?<!platform\.)system\s*\(|popen\s*\(|shutil|write_text|write_bytes|writeFile\w*|appendFile\w*|"
    r"fs\s*\.\s*(?:write|append|copy|rename|unlink|rm|mkdir|symlink|link|truncate|create)\w*|"
    r"(?:copyFile|cp|rename|unlink|rm|rmdir|mkdir|symlink|link|truncate)Sync|(?:unlink|rmdir|touch)\s*\(|"
    r"open\s*\([^)]*['\"][rbt+]*[wax][rbt+]*['\"]|git\b|gh\b)")


# The same for a script read from a heredoc, less the bare words git and gh: Python and JavaScript run those
# only through a call that stands in the list already, and a script may well print them.
_BODY_RISK = re.compile(_CODE_RISK.pattern.replace(r"|git\b|gh\b)", ")"))
_NO_SHELL_WORDS = {"python", "py", "node", "bun", "deno"}


def _interpreter(token: str) -> str:
    """The command's name, `python` for python3 and python3.12."""
    return re.sub(r"^python[\d.]+$", "python", _cmd_name(token))


def _module(seg: List[str]) -> Tuple[str, List[str]]:
    """The command's name and arguments, where `python -m black src` is black's."""
    name, rest = _interpreter(seg[0]), seg[1:]
    k = 0
    while name in ("python", "py") and k < len(rest) and rest[k].startswith("-"):
        if rest[k] == "-m" and k + 1 < len(rest):
            return rest[k + 1].lower(), rest[k + 2:]
        k += 2 if rest[k] in ("-W", "-X") else 1
    return name, rest


def _script_from_input(segment: _Segment, seg: List[str]) -> str:
    """The heredoc, here-string or piped text that an interpreter in this command runs as its script."""
    name, rest = _module(seg) if seg else ("", [])
    if not segment.fed or name not in _INLINE_FLAGS or any(a in _INLINE_FLAGS[name] for a in rest):
        return ""
    files = [a for k, a in enumerate(rest) if (not a.startswith("-") or a == "-")
             and not (k and rest[k - 1] in ("-W", "-X", "-r", "--require")) and a != "run"]
    return "\n".join(segment.fed) if not files or files[0] == "-" or _STDIN_DEVICE.match(files[0]) else ""


def inline_code_risk(command: str, shell: str = "Bash") -> Optional[str]:
    """Inline code (python -c, node -e, a script in a heredoc) that runs a command or writes a file."""
    for segment, _, seg, _ in _commands(command, shell):
        if not seg:
            continue
        name = _interpreter(seg[0])
        flags = _INLINE_FLAGS.get(name, set())
        for a, code in zip(seg[1:], seg[2:]):
            m = _CODE_RISK.search(code) if a in flags else None
            if m:
                return f"{_cmd_name(seg[0])} {a} with `{m.group(0)}`"
        m = (_BODY_RISK if name in _NO_SHELL_WORDS else _CODE_RISK).search(_script_from_input(segment, seg))
        if m:
            return f"{_cmd_name(seg[0])} reading a script with `{m.group(0)}`"
    return None


def makes_link(command: str, shell: str = "Bash") -> Optional[str]:
    """A command that makes a link or a junction: removing a worktree can delete through one."""
    for _, _, seg, inner in _commands(command, shell):
        name = _cmd_name(seg[0]) if seg else ""
        rest = [a.lower() for a in seg[1:]]
        if name in ("ln", "mklink", "link"):
            return name
        if name == "cp" and inner == "Bash" and any(
                a in ("--link", "--symbolic-link") or re.match(r"^-[a-z]*[ls][a-z]*$", a) for a in rest):
            return "cp making a link"
        if name == "fsutil" and rest[:1] in (["hardlink"], ["reparsepoint"]):
            return f"fsutil {rest[0]}"
        if name in ("new-item", "ni") and any(a in ("junction", "symboliclink", "hardlink") for a in rest):
            return "New-Item making a link"
    return None


# --- git and gh: allowlists of read-only forms -----------------------------------------------------

_GIT_GLOBAL_WITH_ARG = {"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix"}
_GIT_READ_ONLY = {
    "status", "log", "diff", "show", "rev-parse", "rev-list", "merge-base", "ls-files", "ls-tree", "blame",
    "grep", "describe", "name-rev", "shortlog", "check-ignore", "check-attr", "var", "version", "help",
    "count-objects", "for-each-ref", "diff-tree", "diff-index", "diff-files", "whatchanged", "cat-file",
    "show-ref", "branch", "tag", "stash", "worktree", "remote", "config", "notes", "reflog", "lfs",
    "submodule", "symbolic-ref", "annotate", "range-diff", "cherry", "show-branch", "ls-remote",
    "verify-commit", "verify-tag",
}
_GIT_LISTERS = {"check-ignore", "check-attr", "ls-files", "status"}   # they name a file without reading it
_GIT_WRITE_FLAGS = {"--output", "-o", "--ext-diff", "--edit", "-e"}
_GIT_FLAGS_THAT_READ = {"ls-files": {"-o"}, "grep": {"-o", "-e"}, "blame": {"-e"}}
# After these prefixes a brace or a pattern is part of the value and cannot become another option.
_GIT_TEXT_OPTION = re.compile(r"--(?:author|committer|grep|format|pretty)=|-[GS]")
# Commands whose arguments are only words, names or files, so that `git` among them runs nothing.
_WORD_ONLY = _LISTERS | {"grep", "egrep", "fgrep", "rg", "which", "where", "command", "type", "get-command", "gcm",
                         "select-string", "sls", "cat", "head", "tail", "cd", "for"}


def _after_options(rest: List[str], valued: set) -> List[str]:
    """The subcommand of git or gh and what follows it, less the options before it."""
    j = 0
    while j < len(rest) and rest[j].startswith("-"):
        j += 2 if (rest[j].split("=", 1)[0] in valued and "=" not in rest[j]) else 1
    return rest[j:]


def _git_read_only(sub: str, args: List[str]) -> bool:
    flags = [a for a in args if a.startswith("-")]
    positional = [a for a in args if not a.startswith("-")]
    if sub not in _GIT_READ_ONLY:
        return False
    if any(f.split("=", 1)[0] in _GIT_WRITE_FLAGS - _GIT_FLAGS_THAT_READ.get(sub, set()) for f in flags):
        return False
    if sub == "grep" and any(f.startswith(("-O", "--open-files-in-pager")) for f in flags):
        return False  # it opens the matches in a program
    if sub == "stash":
        return bool(positional) and positional[0] in ("list", "show")
    if sub == "worktree":
        return bool(positional) and positional[0] == "list"
    if sub == "branch":
        writes = {"-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-f", "--force",
                  "-u", "--set-upstream-to", "--unset-upstream", "--edit-description", "--track",
                  "--no-track"}
        if any(f.split("=", 1)[0] in writes for f in flags):
            return False
        # with a name, only these put branch in list mode; -v, --sort or --format with a name create it
        listing = {"--list", "-l", "--show-current", "--contains", "--no-contains", "--merged", "--no-merged",
                   "--points-at"}
        return not positional or any(f.split("=", 1)[0] in listing for f in flags)
    if sub == "tag":
        return not positional or any(f in ("-l", "--list") for f in flags)
    if sub == "config":
        if any(f.split("=", 1)[0] in ("--get", "--get-all", "--get-regexp", "--list", "-l") for f in flags):
            return True
        writes = {"--unset", "--unset-all", "--add", "--replace-all", "--edit", "-e", "--rename-section",
                  "--remove-section"}
        return len(positional) == 1 and not any(f in writes for f in flags)
    if sub == "remote":
        return not positional or positional[0] in ("show", "get-url")
    if sub == "notes":
        return not positional or positional[0] in ("list", "show")
    if sub == "reflog":
        return not positional or positional[0] == "show"
    if sub == "lfs":
        return bool(positional) and positional[0] in ("ls-files", "status", "env", "version")
    if sub == "submodule":
        return not positional or positional[0] in ("status", "summary")
    if sub == "symbolic-ref":
        return len(positional) <= 1 and all(f in ("-q", "--quiet", "--short", "--recurse", "--no-recurse")
                                            for f in flags)
    if sub == "cat-file":
        return "-w" not in flags
    return True


def _git_problem(segment: _Segment, assigns: List[str], seg: List[str]) -> Optional[str]:
    """Why this git invocation is not a known read-only form, or None."""
    if seg and _cmd_name(seg[0]) in _WORD_ONLY and not _called(segment):   # `& (Get-Command git) push` calls it
        return None
    for a in assigns:
        key = a.split("=", 1)[0].upper()
        if key.startswith("GIT_") and key not in ("GIT_PAGER", "GIT_TERMINAL_PROMPT", "GIT_LFS_SKIP_SMUDGE"):
            return f"git with {key} set"
    for idx, tok in enumerate(seg):
        if _cmd_name(tok) != "git" or _is_text(segment, seg, idx):
            continue
        rest = _after_options(seg[idx + 1:], _GIT_GLOBAL_WITH_ARG)
        for opt in seg[idx + 1:len(seg) - len(rest)]:
            if opt == "-c" or opt.startswith("--config-env"):
                return "git -c"
            if opt.startswith("--exec-path="):
                return "git --exec-path="
        if not rest and seg[idx + 1:] == ["--version"]:
            return None
        if not rest:
            return "git with no subcommand the guard can read"
        sub = rest[0].lower()
        if _UNRESOLVABLE.search(sub):
            return "git with a subcommand the guard cannot read"
        if any(re.search(r"`|\$[A-Za-z_{(]", a) if _GIT_TEXT_OPTION.match(a) else _UNRESOLVABLE.search(a)
               for a in rest[1:] if a.startswith("-")):
            return f"git {sub} with options the guard cannot read"
        if not _git_read_only(sub, rest[1:]):
            return f"git {sub}"
        return None
    return None


_GH_READ_ONLY = {
    "pr": {"view", "list", "diff", "status", "checks"},
    "issue": {"view", "list", "status"},
    "repo": {"view", "list"},
    "run": {"view", "list", "watch"},
    "release": {"view", "list"},
    "workflow": {"view", "list"},
    "label": {"list"},
    "search": {"repos", "issues", "prs", "commits", "code"},
    "auth": {"status"},
    "gist": {"view", "list"},
    "cache": {"list"},
    "variable": {"list"},
    "secret": {"list"},
}
_GH_GLOBAL_WITH_ARG = {"-R", "--repo", "--hostname"}


def _gh_api_writes(args: List[str]) -> bool:
    k = 0
    while k < len(args):
        a = args[k]
        low = a.lower()
        if low in ("-x", "--method"):
            if k + 1 >= len(args) or args[k + 1].upper() != "GET":
                return True
            k += 2
            continue
        if low.startswith("--method="):
            if low.split("=", 1)[1].upper() != "GET":
                return True
        elif low.startswith("-x") and len(low) > 2:
            if low[2:].upper() != "GET":
                return True
        elif low in ("-f", "--field", "--raw-field", "--input") or low.startswith(("--field=", "--raw-field=",
                                                                                     "--input=", "-f=")):
            return True
        elif len(a) == 2 and a[0] == "-" and a[1] == "F":
            return True
        k += 1
    return False


def _gh_problem(segment: _Segment, seg: List[str]) -> Optional[str]:
    if seg and _cmd_name(seg[0]) in _WORD_ONLY:
        return None
    for idx, tok in enumerate(seg):
        if _cmd_name(tok) != "gh" or _is_text(segment, seg, idx):
            continue
        rest = _after_options(seg[idx + 1:], _GH_GLOBAL_WITH_ARG)
        if not rest or _UNRESOLVABLE.search(rest[0]):
            return "gh with a command the guard cannot read"
        sub = rest[0].lower()
        if sub in ("version", "help"):
            return None
        if sub == "api":
            return "gh api (writing)" if _gh_api_writes(rest[1:]) else None
        actions = _GH_READ_ONLY.get(sub)
        words = [w for w in rest[1:] if not w.startswith("-")]
        if actions and words and not _UNRESOLVABLE.search(words[0]) and words[0].lower() in actions:
            return None
        return f"gh {sub}" + (f" {words[0]}" if words else "")
    return None


def git_mutation(command: str, shell: str = "Bash") -> Optional[str]:
    """A git or gh invocation that is not a known read-only form, if the command runs one."""
    found = (_git_problem(segment, assigns, seg) or _gh_problem(segment, seg)
             for segment, assigns, seg, _ in _commands(command, shell))
    return next(filter(None, found), None)


# --- secrets in commands ---------------------------------------------------------------------------

_UNKNOWN_FILE = "and the guard cannot tell which file that is"
_FILE_ARG_READERS = {"cat", "type", "gc", "get-content", "source", ".", "less", "more", "head", "tail"}
# Without an argument these print it all; `env` is seen by the empty command that is left of it.
_PRINTS_ENVIRONMENT = {("printenv",), ("set",), ("export",), ("export", "-p"), ("declare", "-p"), ("declare", "-x")}
_PS_ENV_DRIVE = r"\s+(?:-(?:literal)?path[\s:]+)?['\"]?env:"
_PS_ENVIRONMENT = re.compile(rf"\b(?:gci|dir|ls|get-childitem){_PS_ENV_DRIVE}|"
                             rf"\b(?:gi|get-item){_PS_ENV_DRIVE}[\\/]?(?:[*'\")}};|\s]|$)", re.IGNORECASE)
_PS_LISTINGS = {"get-childitem", "gci", "ls", "dir", "get-item", "gi", "resolve-path"}
# `$_.Key` is a property. In quotes it is one only as `$($_.Key)`: `"$name.key"` is a file.
_PS_PROPERTY = re.compile(r"(?:^|(?<=[,\[]))\$\w+(?:\.\w+)+")
_PS_QUOTED_PROPERTY = re.compile(r"(?<=\$\()\$\w+(?:\.\w+)+")
_PS_REGEX_OPERATOR = re.compile(r"-[ci]?(?:(?:not)?match|replace|split)$", re.IGNORECASE)


def _without_env_files(segment: List[str]) -> List[str]:
    """The segment less the value of an --env-file option: a tool that loads the file itself is allowed."""
    out: List[str] = []
    skip = False
    for tok in segment:
        if skip:
            skip = False
            continue
        low = tok.lower()
        if low in ("--env-file", "--envfile"):
            skip = True
            continue
        if low.startswith(("--env-file=", "--envfile=")):
            continue
        out.append(tok)
    return out


# Arguments that are text and not files: a search pattern or a filter. For each command: the options whose
# value is such text, the options whose value is something else, and the options without a value. Its first
# positional argument is text too, but only while every option is a known one: `rg -g .env KEY` reads .env.
# A word must fit a pattern in one way only: one that tries every split holds up even the hook's own time limit.
_GREP_LONG = (r"--(?:ignore-case|line-number|recursive|count|files-with(?:out)?-match(?:es)?|only-matching|quiet|"
              r"word-regexp|fixed-strings|extended-regexp|perl-regexp|invert-match|no-messages|with-filename|"
              r"no-filename|no-heading|hidden|color|cached|untracked|(?!file)[a-z-]+=.*)")
_GREP_TEXT = (r"-[A-Za-dg-z]*e|--regexp",
              r"-[A-Za-dg-z]*[ABCm]|--(?:(?:after-|before-)?context|max-count|include|exclude|exclude-dir)",
              rf"-(?:[EFGHILPRTUVZabchilnoqrsvwxyz0-9]|[ABCm]\d)+|--|{_GREP_LONG}")
_TEXT_ARGS = {
    "grep": _GREP_TEXT, "egrep": _GREP_TEXT, "fgrep": _GREP_TEXT, "git grep": _GREP_TEXT,
    "rg": (_GREP_TEXT[0], _GREP_TEXT[1] + r"|-[gtTj]|--(?:glob|iglob|type|type-not)",
           rf"-(?:[FHILNPSUacilnopqsuvwxz0-9]|[ABCm]\d)+|-[gtTj].+|--|{_GREP_LONG}"),
    "jq": (r"(?!)", r"--indent", r"-[rcnsSeajCMR]+|--(?:raw-output|compact-output|null-input|raw-input|slurp|"
                                r"exit-status|sort-keys|ascii-output|join-output|tab)"),
    "select-string": (r"(?i:-pattern)", r"(?i:-(?:path|literalpath|include|exclude|encoding|context|inputobject))",
                      r"(?i:-(?:simplematch|casesensitive|quiet|list|notmatch|allmatches|raw|noemphasis))"),
}
_TEXT_ARGS["sls"] = _TEXT_ARGS["select-string"]
_TEXT_ARGS["awk"] = _TEXT_ARGS["gawk"] = (r"(?!)", r"-[Fv]", r"-[Fv].+|--")
_TEXT_ARGS["sed"] = (r"-[nErsuz]*e|--expression", r"(?!)", r"-[nErsuz]+|--")
_TEXT_OPTIONS = {"gh": {"-q", "--jq"}, "pytest": {"-k", "-m"}, "py.test": {"-k", "-m"}}


def _without_text_args(toks: List[str], seg: List[str]) -> List[str]:
    """The words less the patterns and filters among the arguments of the command `seg`: they name no file."""
    name, rest = _module(seg)
    if name == "git" and "grep" in rest:
        name, rest = "git grep", rest[rest.index("grep") + 1:]
    if rest[-1:] == ["$XARGS_INPUT"] and toks[-1:] != rest[-1:]:
        rest = rest[:-1]
    start = len(toks) - len(rest)
    if toks[start:] != rest:
        return toks
    drop = {start + k + 1 for k, a in enumerate(rest) if a in _TEXT_OPTIONS.get(name, ())}
    drop |= {start + k for k, a in enumerate(rest) if name == "gh" and a.startswith("--jq=")}
    if name in _TEXT_ARGS:
        text, valued, bare = (re.compile(rf"(?:{p})$", re.DOTALL) for p in _TEXT_ARGS[name])
        first, known, k = None, True, 0
        while k < len(rest):
            a = rest[k]
            if not a.startswith("-") or a == "-":
                first = k if first is None else first
            elif text.match(a) or a.startswith("--regexp="):
                known = False  # the pattern is named: every positional argument is a file
                k += 0 if "=" in a else 1
                drop.add(start + k)
            elif name == "jq" and a in ("--arg", "--argjson"):
                k += 2
            elif valued.match(a):
                k += 1
            elif not bare.match(a):
                known = False
            k += 1
        if known and first is not None:
            drop.add(start + first)
    if name in ("awk", "gawk", "sed"):   # a program may open files: only the patterns in it are no names
        return [re.sub(r"/(?:\\.|[^/\\\n])+(/?)", lambda m: " " if m.group(1) else m.group(), t) if k in drop else t
                for k, t in enumerate(toks)]
    if name == "rg":                     # `-g.env` reads it, `-g '!.env'` leaves it out
        toks = [re.sub(r"^(?:-g=?|--i?glob=)?!.*|^-g=?(?=.)", "", t) for t in toks]
    return [t for k, t in enumerate(toks) if k not in drop]


# A quoted text with a dot in a script, but not the key in `config['api.key']` or `config.get('api.key')`.
_QUOTED_NAME = re.compile(r"(?<!\[)(?<!\.get\()['\"]([^'\".\n]*\.[^'\"\n]*)['\"]")


# A value that shows which file it names: text, and variables that more of the name follows, as in
# `"$PWD/src/$name.py"`. A variable that is the whole name, or part of a hidden one (`.e$x`), does not show it.
_SHOWN_NAME = re.compile(r"(?!(?:.*[/\\])?\.[^/\\]*\$)(?:[^$`{}*?\[]|"
                         r"\$(?:\{(?:env:)?\w+\}|(?:env:)?\w+\b)(?=[\w./\\-]))*$", re.DOTALL)


def _known_names(segments: List[_Segment], shell: str) -> set:
    """The variables that a loop over files sets, or whose value shows its file. Both are checked where they stand."""
    names = set() if shell == "Bash" else {"_"}
    plain, other = set(), set()
    for segment in segments:
        assigns, seg = _unwrap(segment, shell)
        values = [a.split("=", 1) for a in assigns]
        if shell != "Bash" and _ps_assignment(segment) is not None:
            value = seg[0] if len(seg) == 1 and _is_text(segment, seg, 0) else "$"
            values = [(segment[0].lstrip("$").split("=")[0], value)]
        for name, value in values:
            (plain if _SHOWN_NAME.match(value) and not secret_names_in(value) else other).add(name)
        if seg[:1] == ["for"] and seg[2:3] == ["in"]:
            names.add(seg[1])
        elif seg[:1] == ["read"] and _CONDITIONS & set(segment):
            names.update(seg[1:])
        elif shell != "Bash" and seg[1:2] == ["in"]:
            names.add(seg[0].lstrip("$"))
    return names | plain - other


def _ps_without_regexes(seg: List[str]) -> List[str]:
    """The words less those that `-match` and `-replace` take: a `'\\.py$'` there is no hidden file."""
    out: List[str] = []
    regex = False
    for w in seg:
        if not regex:
            out.append(w)
        regex = bool(_PS_REGEX_OPERATOR.match(w)) or regex and w.endswith(",")
    return out


def _ps_listed(segment: _Segment) -> List[str]:
    """What the listings name that give a PowerShell command its files, in its pipe, in brackets or as `$_`."""
    if segment.listed is None:
        names: List[str] = []
        behind = [segment.feeder, segment.item, *(s for a in segment.args for s in getattr(a, "inner", None) or ())]
        for seg in (s for s in behind if s is not None):   # a leading bracket is an empty one with arguments
            words = _unwrap(seg.args, "PowerShell")[1]
            if words and _cmd_name(words[0]) in _PS_LISTINGS:   # what -Exclude names is left out
                values, positional = _ps_args(words[1:], (*_PS_SOURCES, "-filter", "-include"))
                names += values + [i for items in positional for i in items]
            names += _ps_listed(seg)
        segment.listed = list(dict.fromkeys(names))
    return segment.listed


def secret_read(command: str, shell: str = "Bash") -> Optional[str]:
    """What a command reads, prints or copies that holds secrets, or may hold them."""
    return next(filter(None, (_secret_read(*script) for script in _scripts(command, shell))), None)


def _secret_read(segments: List[_Segment], text: str, shell: str) -> Optional[str]:
    if re.search(r"\buser-secrets\s+list\b", text, re.IGNORECASE):
        return "dotnet user-secrets list"
    if _PS_ENVIRONMENT.search(text):
        return "the process environment"
    if re.search(r"\[(?:System\.)?IO\.File\]::Read\w*\(", text, re.IGNORECASE) and secret_names_in(text):
        return secret_names_in(text)[0]
    known_names = _known_names(segments, shell)
    for segment in segments:
        inputs = _inputs(segment)
        for w in inputs:
            if is_secret_path(w):
                return w
        toks = _without_env_files(_words(segment))
        _, seg = _unwrap(toks, shell)
        if tuple(map(_cmd_name, seg)) in _PRINTS_ENVIRONMENT and not _is_text(segment, seg, 0) or \
                not seg and "env" in map(_cmd_name, toks):
            return "the process environment"
        if not seg:
            continue
        for literal in _QUOTED_NAME.findall(_script_from_input(segment, seg)):
            if is_secret_path(literal):
                return literal
        if _cmd_name(seg[0]) in _LISTERS and not (_FIND_ACTIONS | {"xargs"}) & set(toks):
            continue  # names a file without reading it
        if _cmd_name(seg[0]) == "git" and _GIT_LISTERS & set(_after_options(seg[1:], _GIT_GLOBAL_WITH_ARG)[:1]):
            continue
        toks = _without_text_args(toks, seg) + inputs
        if any(re.match(r"\[(?:System\.)?Environment\]::GetEnvironmentVariables\b", t, re.IGNORECASE) for t in toks):
            return "the process environment"
        literal = [t for t in toks if is_secret_path(t.strip("<>\"'").split(":")[-1])]
        if literal:
            return literal[0]
        if shell != "Bash":
            toks = [(_PS_QUOTED_PROPERTY if getattr(t, "quoted", False) else _PS_PROPERTY).sub("", t) for t in toks]
            if _cmd_name(seg[0]) in _FILE_ARG_READERS | {"select-string", "sls"} or \
                    _PS_WRITERS.get(_cmd_name(seg[0])) in ("copy", "move"):
                toks += _ps_listed(segment)
            seg = _ps_without_regexes(seg)
        hits = secret_names_in(" ".join(toks))
        if hits:
            return hits[0]
        for t in _without_text_args(seg, seg)[1:] + inputs:
            bare = to_posix(t.strip("\"'"))
            base = bare.rsplit("/", 1)[-1]
            if base.startswith(".") and _UNRESOLVABLE.search(base):
                return f"{bare}, {_UNKNOWN_FILE}"
            if re.match(r"^\$\{?\w+\}?$", bare) and _cmd_name(seg[0]) in _FILE_ARG_READERS and \
                    bare.strip("${}") not in known_names:
                return f"{bare}, {_UNKNOWN_FILE}"
    return None


# --- writes from the shell -------------------------------------------------------------------------

_REDIRECT_OPS = {">", ">>", "&>", "&>>", ">|", ">&", "<>"}
_PS_SOURCES = ("-path", "-literalpath", "-pspath", "-filepath", "-source")
_PS_TARGETS = ("-destination", "-destinationpath", "-outfile")
# Parameters of the writing cmdlets that take a value; every other parameter is read as a switch, so that
# an unknown switch never swallows the path after it.
_PS_VALUE_PARAMS = {"-encoding", "-erroraction", "-ea", "-value", "-inputobject", "-width", "-delimiter",
                    "-itemtype", "-type", "-name", "-newname", "-filter", "-include", "-exclude", "-stream",
                    "-credential", "-depth", "-target", "-warningaction", "-wa", "-informationaction", "-infa",
                    "-usequotes", "-quotefields", "-progressaction", "-proga", "-outbuffer", "-ob", "-ev", "-wv",
                    "-iv", "-ov", "-pv", "-uri", "-method", "-body", "-headers", "-contenttype", "-timeoutsec",
                    "-useragent", "-proxy", "-compressionlevel", "-childpath", "-attributes",
                    *_PS_SOURCES, *_PS_TARGETS}
# What a writing cmdlet does with the files it is given. A pipe names the files of all but the last two kinds.
_PS_WRITERS = {name: kind for kind, names in {
    "delete": "remove-item ri rm del erase rd rmdir", "move": "move-item mi move mv", "rename": "rename-item rni ren",
    "copy": "copy-item cpi copy cp expand-archive compress-archive start-bitstransfer",
    "set": "set-content sc add-content ac clear-content clc set-itemproperty",
    "make": "out-file tee-object tee new-item ni export-csv epcsv export-clixml",
    "fetch": "invoke-webrequest iwr invoke-restmethod irm curl wget"}.items() for name in names.split()}
_UNIX_TOO = {"cp", "mv", "rm", "rmdir", "curl", "wget", "tee"}   # in Bash these take the arguments of its own tools
_DEVNULL = {"/dev/null", "/dev/stdout", "/dev/stderr", "nul", "$null", "con", "nul:", "/dev/tty"}
_DOTNET_WRITE = re.compile(r"\[(?:System\.)?IO\.(?:File|Directory)\]::(?:Write|Append|Create|Copy|Move|"
                           r"Delete|Replace|Set|Open)\w*\(", re.IGNORECASE)
_CWD = "<cwd>"
_FOUND = "<found files>"


def _ps_param(name: str, wanted: Iterable[str]) -> str:
    """The full name of a parameter that is cut short, as PowerShell allows: `-Dest`, `-Enc`."""
    if name in _PS_VALUE_PARAMS or len(name) < 4 or name in ("-file", "-con"):   # switches: -File, -Confirm
        return name
    fitting = sorted(p for p in _PS_VALUE_PARAMS if p.startswith(name))
    return next((p for p in fitting if p in wanted), fitting[0] if fitting else name)


def _ps_args(rest: List[str], wanted: Iterable[str]) -> Tuple[List[str], List[List[str]]]:
    """The values of the wanted PowerShell parameters, and the positional arguments, each as the items of its list."""
    values: List[str] = []
    positional: List[List[str]] = []
    j = 0

    def items() -> List[str]:
        nonlocal j
        found = list(getattr(rest[j], "parts", [rest[j]]))
        j += 1
        while j < len(rest):   # `a, b` and `a ,b` go on with the next word
            more = getattr(rest[j], "parts", [rest[j]])
            if not (len(found) > 1 and found[-1] == "" or len(more) > 1 and more[0] == ""):
                break
            found += more if len(found) > 1 else ["", *more]
            j += 1
        return [f for f in found if f]

    while j < len(rest):
        low = rest[j].lower()
        if low.startswith("-") and not re.match(r"-\d", low):
            low = _ps_param(low, wanted)
            j += 1
            if j < len(rest) and (low in wanted or low in _PS_VALUE_PARAMS or low.endswith("variable")):
                value = items()
                values += value if low in wanted else []
        elif low in ("$true", "$false"):
            j += 1  # the value of `-Switch:$false`, split off by the scanner
        else:
            positional.append(items())
    return values, positional


def _ps_paths(args: List[str], segment: _Segment) -> List[str]:
    """The paths that arguments of a PowerShell command name; brackets and `$_` give the files they stand for."""
    paths: List[str] = []
    for a in args:
        inner = getattr(a, "inner", None)
        if inner is not None:
            paths += [f for statement in inner for f in _ps_files(statement)] or [a]
        elif segment.item is not None and re.match(r"\$(?:_|PSItem)(?:\.(?:FullName|Path|PSPath))?$", a, re.IGNORECASE):
            paths += _ps_files(segment.item)
        else:
            paths.append(a)
    return [p for p in paths if not re.match(r"(?:env|variable|function|alias):", p, re.IGNORECASE)]   # no files


def _ps_files(segment: _Segment) -> List[str]:
    """The files that a PowerShell command hands on, or `$(...)` where the command line does not show them."""
    if segment.files is None:   # looked up once: each block of a pipe asks for what comes before it
        segment.files = list(dict.fromkeys(_find_ps_files(segment)))
    return segment.files


def _find_ps_files(segment: _Segment) -> List[str]:
    words = _unwrap(segment.args, "PowerShell")[1]
    name = _cmd_name(words[0]) if words else ""
    low = [w.lower() for w in words[1:]]
    unseen = [f"$({name} ...)"]
    fed = unseen if segment.feeder is None else _ps_files(segment.feeder)
    if name in ("where-object", "where", "?", "sort-object", "sort"):
        return fed
    if name in ("select-object", "select"):
        return unseen if "name" in low else fed
    if name in ("foreach-object", "foreach", "%"):
        one = len(words) == 2 and len(getattr(words[1], "inner", None) or ()) == 1   # a block with one statement
        return fed if low == ["fullname"] else _ps_paths(words[1:], segment) if one else unseen
    if name in _PS_LISTINGS and "-name" not in low:
        values, positional = _ps_args(words[1:], _PS_SOURCES)
        paths = _ps_paths(values or (positional or [[]])[0], segment) or (["."] if segment.feeder is None else fed)
        files = []
        for p in map(to_posix, paths):
            plain = re.split(r"[*?\[]", p, maxsplit=1)[0]
            if plain != p:   # the files lie in the folder before the pattern
                files.append(f"{plain[:plain.rfind('/') + 1] or './'}{_FOUND}")
            else:
                files.append(p if name in ("get-item", "gi", "resolve-path") else f"{p.rstrip('/')}/{_FOUND}")
        return files
    if name == "join-path":
        values, positional = _ps_args(words[1:], _PS_SOURCES)
        pieces = values + [i for items in positional for i in items] + _ps_args(words[1:], ("-childpath",))[0]
        path = "/".join(to_posix(p).rstrip("/") for p in _ps_paths(pieces, segment))
        if segment.feeder is None or values or positional:
            return [path]
        return [f"{to_posix(p).rstrip('/')}/{path}" for p in fed]   # `Join-Path a b | Join-Path -ChildPath c`
    if name in ("get-location", "gl", "pwd"):
        return ["$PWD"]
    if name == "new-temporaryfile" or re.match(r"\[(?:System\.)?IO\.Path\]::GetTemp", words[0] if words else "", re.I):
        return ["$env:TEMP"]
    if words and (words[0].startswith("$") or getattr(words[0], "quoted", False)):   # a text, a variable, brackets
        if len(words) > 2 and set(words[1::2]) == {"+"}:
            return ["".join(words[::2])]
        positional = _ps_args(words, ())[1]
        if len(positional) == 1:
            return _ps_paths(positional[0], segment)
    return unseen


# In a new file's path the name alone, as in `"tests/$($_.Name)"`, leads to no other folder. What is deleted or
# moved away is not read so: the name of a plain text is empty, and `"tests/"` would be the whole folder.
_PS_ITEM_NAME = re.compile(r"\$\(\$(?:_|PSItem)\.(?:Base)?Name\)|(?:^|(?<=/))\$(?:_|PSItem)\.(?:Base)?Name$", re.I)


def _ps_writes(name: str, segment: _Segment, native: bool) -> Tuple[List[str], List[str]]:
    """What a PowerShell command takes away, and what else it writes."""
    kind = _PS_WRITERS[name]
    rest = _unwrap(segment.args or segment, "PowerShell")[1][1:]
    sources, positional = _ps_args(rest, _PS_SOURCES)
    into = _ps_args(rest, _PS_TARGETS)[0]
    if kind == "fetch":
        if name in ("curl", "wget") and not any(a.lower().startswith("-outf") for a in rest):
            # the real curl; a bare `wget` is one only where it is not the alias, which writes no file by itself
            into += [t for t in _unix_targets(name, rest) if native or name == "curl" or t != _CWD]
        return [], _ps_paths(into, segment)
    if kind == "delete":
        sources = sources or [i for items in positional for i in items]
    elif not sources and positional and (kind in ("set", "make") or segment.feeder is None):
        sources = positional.pop(0)
    sources = _ps_paths(sources, segment)
    if not sources and segment.feeder is not None and kind != "make":
        sources = _ps_files(segment.feeder)
    if kind == "delete":
        return sources, []
    if kind == "set":
        sources = [_PS_ITEM_NAME.sub("<name>", s) for s in sources]
    if kind in ("set", "make"):
        names = _ps_args(rest, ("-name",))[0] if name in ("new-item", "ni") else []
        return [], [f"{s}/{n}" for s in sources or ["."] for n in names] or sources
    if kind == "rename":   # the new name lies in the same folder
        new = _ps_args(rest, ("-newname",))[0] or [i for items in positional for i in items]
        new = ["<new name>" if _UNRESOLVABLE.search(n) else n for n in new]
        return sources, [os.path.join(os.path.dirname(to_posix(s)), n) for s in sources for n in new]
    into = _ps_paths(into or [i for items in positional for i in items], segment) or ([_CWD] if sources else [])
    return (sources if kind == "move" else []), [_PS_ITEM_NAME.sub("<name>", p) for p in into]


def _move_sources(rest: List[str]) -> Tuple[List[str], List[str]]:
    """What a mv takes away, and where it puts it."""
    sources = [a for a in rest if not a.startswith("-")]
    folder = _unix_targets("cp", rest)
    if folder and folder != sources[-1:]:   # named by -t or --target-directory
        return [a for a in sources if a != folder[0]], folder
    return (sources[:-1], sources[-1:]) if len(sources) > 1 else (sources, [])


def _find_deletes(words: List[str]) -> List[str]:
    """What a `find ... -delete` removes: files in its start folders."""
    if "-delete" not in words or "find" not in map(_cmd_name, words):
        return []
    starts: List[str] = []
    for a in words[[_cmd_name(w) for w in words].index("find") + 1:]:
        if a in ("-H", "-L", "-P"):
            continue
        if a.startswith("-") or a in ("(", "!"):
            break
        starts.append(a)
    return [f"{a}/{_FOUND}" for a in starts or ["."]]


def _unix_targets(name: str, rest: List[str]) -> List[str]:
    positional = [a for a in rest if not a.startswith("-") or a == "-"]
    if name in ("cp", "install"):
        for k, a in enumerate(rest):  # a target folder named by option: the sources are only read
            if a.startswith("--target-directory="):
                return [a.split("=", 1)[1]]
            if (a == "--target-directory" or re.match(r"^-[a-zA-Z]*t$", a)) and k + 1 < len(rest):
                return [rest[k + 1]]
            if re.match(r"^-t.", a):
                return [a[2:]]
    if name == "patch":
        return [_CWD]
    if name in ("cp", "install", "rsync", "scp"):
        if name == "install" and "-d" in rest:
            return positional
        return positional[-1:] if len(positional) >= 2 else []
    if name in ("gzip", "gunzip", "bunzip2", "xz") and any(
            re.match(r"-[a-zA-Z0-9]*[clt]|--(?:stdout|to-stdout|list|test)$", a) for a in rest):
        return []  # to the standard output, or only a look into the archive
    if name == "unzip" and any(re.match(r"-[a-zA-Z]*[lptvZ]", a) for a in rest):
        return []
    if name in ("rm", "rmdir", "shred", "unlink", "gzip", "gunzip", "bunzip2", "xz", "touch", "tee"):
        return positional
    if name == "truncate":
        return [p for p in positional if not re.match(r"^\d", p)]
    if name == "dd":
        return [a[3:] for a in rest if a.startswith("of=")]
    if name == "zip":
        return positional[:1]
    if name in ("tar", "unzip", "7z"):
        flags = rest[:1] + [a for a in rest[1:] if a.startswith("-")]
        if name == "tar" and not any(re.match(r"^-?[a-zA-Z]*x", a) or a == "--extract" for a in flags):
            if any(re.match(r"^-?[a-zA-Z]*c", a) or a == "--create" for a in flags):
                for k, a in enumerate(rest):
                    if a.startswith("--file="):
                        return [a[7:]]
                    named = a == "--file" or re.match(r"-[a-zA-Z]*f$", a) or not k and re.match(r"[a-zA-Z]*f", a)
                    if named and k + 1 < len(rest):
                        return [rest[k + 1]] if rest[k + 1] != "-" else []
            return []
        for key in ("-C", "-d", "--directory"):
            if key in rest and rest.index(key) + 1 < len(rest):
                return [rest[rest.index(key) + 1]]
        for a in rest:
            if a.startswith("--directory="):
                return [a.split("=", 1)[1]]
            if name == "7z" and a.startswith("-o") and len(a) > 2:
                return [a[2:]]
        return [_CWD]
    if name in ("robocopy", "xcopy"):   # their options are written `/MIR`, in Git Bash `//MIR`
        return [a for a in positional if not re.match(r"//?[A-Za-z-]+(?::[^/\\]*)?$", a)][1:2]
    if name in ("curl", "wget"):
        out = []
        # the file option may end a group of others, such as -qO and -fsSLo, and may hold its value
        file_flag = re.compile(r"-[a-zA-Z]*?O(.*)$" if name == "wget" else r"-[fsSLkvgiIjNaGRlnq0-9#]*o(.*)$")
        for k, a in enumerate(rest):
            group = file_flag.match(a)
            if group and group.group(1):
                out.append(group.group(1))
            elif group or a in ("-o", "--output", "--output-document", "-P", "--directory-prefix"):
                if k + 1 < len(rest):
                    out.append(rest[k + 1])
            elif name == "curl" and re.match(r"-[a-zA-Z]*O$|--remote-name(?:-all)?$", a):
                out.append(_CWD)
            elif a.startswith(("-o", "--output=", "--output-document=", "-P")) and len(a) > 2:
                out.append(a.split("=", 1)[-1] if "=" in a else a[2:])
        if name == "wget" and not out and not any(a in ("--spider", "-S", "--server-response") for a in rest):
            out.append(_CWD)
        return [t for t in out if t != "-"]
    return []


def write_targets(command: str, shell: str = "Bash") -> List[Tuple[str, bool]]:
    """The files or folders a shell command writes, as far as the guard can tell (best-effort).

    With each comes whether the command only takes it away: rm, rmdir, unlink, find -delete, Remove-Item, and
    the source of a move.
    """
    targets: List[Tuple[str, bool]] = []
    for segment, _, seg, inner in _commands(command, shell):
        taken = _find_deletes(_words(segment))
        written = [target for op, target in zip(segment, segment[1:]) if isinstance(op, _Op)
                   and op in _REDIRECT_OPS and not (op == ">&" and re.match(r"\d*-?$", target))
                   and not (inner == "Bash" and target.startswith(("/dev/tcp/", "/dev/udp/")))]   # a socket, no file
        name, rest = _cmd_name(seg[0]) if seg else "", seg[1:]
        if name in _PS_WRITERS and (inner != "Bash" or name not in _UNIX_TOO):
            more = _ps_writes(name, segment, seg[0].lower().endswith(".exe"))
        elif name == "mv":
            more = _move_sources(rest)
        elif name in ("rm", "rmdir", "unlink"):
            more = _unix_targets(name, rest), []
        else:
            more = [], _unix_targets(name, rest)
        targets += [(t, True) for t in taken + more[0]] + [(t, False) for t in written + more[1]]
    return [t for t in targets if t[0]]


def _untracked(root: str, active: Dict[str, Any]) -> Tuple[set, set]:
    """The untracked files the dispatched stage's own run made, and the paths that are none: older, or ignored.

    Git is asked once for all of them: a process for each file that an `rm` names would use up the hook's time.
    """
    from . import gitio, snapshot  # here, since snapshot imports this module
    manifest = active.get("seq") is not None and snapshot.load(
        root, snapshot.folder_for(active["slug"], int(active["seq"]), int(active["stage"])))
    if not manifest:
        return set(), set()
    try:
        entries = gitio.status_entries(root, ignored=True)
    except gitio.GitError:
        return set(), set()
    before = {norm_key(p) for p in manifest.get("state", {})}
    ignored = tuple(norm_key(p) + "/" for p in manifest.get("ignored_folders", []))
    before |= {key for key in (norm_key(p) for _, p, _ in entries) if key.startswith(ignored)}
    # `?? x/` is a repository of its own: git does not name its files, and the snapshot does not hold them. Nor does
    # it hold the ledger, which is untracked where the project does not ignore .ai-team/.
    new = {norm_key(p) for xy, p, _ in entries if xy == "??" and not (p.endswith("/") or forbidden_path(p))}
    return new - before, before | {norm_key(p) for _, p, _ in entries} - new


def made_by_this_stage(rel: str, root: str, made: set, others: set) -> bool:
    """An untracked path the dispatched stage's own run created: it was not there when the stage began.

    Deleting it is the clean-up of generated files the rules ask for. A path that git tracks or ignores,
    or that existed before the stage, is not.
    """
    key = norm_key(rel)
    if key in made:
        return True
    if not any(p.startswith(key + "/") for p in made) or any((p + "/").startswith(key + "/") for p in others):
        return False
    from . import gitio
    # rel comes in lower case on Windows, and git compares paths by case unless it is told not to
    spec = (":(icase,literal)" if os.name == "nt" else ":(literal)") + rel
    try:
        return not gitio.text(root, "ls-files", "--", spec).strip()
    except gitio.GitError:
        return False


_FORMATTERS = {"black", "isort", "autopep8", "yapf"}


def in_place_editor(command: str, shell: str = "Bash") -> bool:
    for _, _, seg, _ in _commands(command, shell):
        if not seg:
            continue
        name, rest = _module(seg)
        if name in ("sed", "perl", "ruby", "gsed") and any(
                re.match(r"^-(?:[a-zA-Z]*i|-in-place)", t) for t in rest if t.startswith("-")):
            return True
        if name in ("ruff", *_FORMATTERS) and ({"--check", "--check-only", "--diff"} & set(rest)
                                               or name == "isort" and "-c" in rest):
            continue
        if name in ("prettier", "eslint", "ruff", "dotnet") and ("--write" in rest or "--fix" in rest):
            return True
        if name == "dotnet" and rest[:1] == ["format"] and "--verify-no-changes" not in rest:
            return True
        if name == "ruff" and rest[:1] == ["format"]:
            return True
        if name in _FORMATTERS:
            return True
    return False


_UNRESOLVED = "<unresolved>"
_TEMP_VARS = re.compile(r"^(?:\$\{?(?:TMPDIR|TMP|TEMP)\}?|\$env:(?:TMP|TEMP|TMPDIR)|%(?:TMP|TEMP)%)(?:[/\\]|$)",
                        re.IGNORECASE)


def _resolve_target(target: str, cwd: str, root: str) -> Tuple[Optional[str], bool]:
    """(absolute path, or None to ignore; True when it is a temp folder the guard trusts)."""
    t = target.strip()
    if not t or t.lower() in _DEVNULL:
        return None, False
    if t == _CWD:
        return cwd, False
    if _TEMP_VARS.match(t) and ".." not in re.split(r"[/\\]", t):
        return None, True
    posix_tmp = re.match(r"^[\\/]+(?:tmp|var/tmp)(?:/(.*))?$", t.replace("\\", "/"))
    if posix_tmp:  # a Bash /tmp/... on Windows names the MSYS temp folder, not <drive>:\tmp
        rest = posix_tmp.group(1) or ""
        t = os.path.join(tempfile.gettempdir(), *rest.split("/")) if rest else tempfile.gettempdir()
        return t, False
    t = _expand(t, cwd)
    if _UNRESOLVABLE.search(t):
        return os.path.join(root, _UNRESOLVED), False  # a path the guard cannot read: treated as the project
    msys = re.match(r"^/([a-zA-Z])/(.*)$", t)
    if os.name == "nt" and msys:  # Git Bash spelling of C:\...
        t = f"{msys.group(1)}:/{msys.group(2)}"
    return (t if os.path.isabs(t) else os.path.join(cwd, t)), False


def _expand(path: str, cwd: str) -> str:
    """A path with its variables filled in, those for the current folder with the command's and not the hook's."""
    def value(m: "re.Match[str]") -> str:
        name = m.group(m.lastindex or 0)
        if name.upper() in ("PWD", "CD"):
            return cwd
        return m.group() if name.upper() in ("OLDPWD", "_") else os.environ.get(name, m.group())

    path = re.sub(r"\$\((?:pwd|Get-Location|\$PWD(?:\.Path)?)\)|`pwd`|\$PWD\.Path\b", "$PWD", path, flags=re.IGNORECASE)
    path = re.sub(r"\$env:(\w+)|\$\{(?:env:)?(\w+)\}|\$(\w+)|%(\w+)%", value, path, flags=re.IGNORECASE)
    return os.path.expanduser(path)


_CD = {"cd", "chdir", "set-location", "sl"}
_CD_WORD = re.compile(r"(?<![\w./%-])(?:cd|chdir|sl|set-location|(?:push|pop)(?:d|-location))(?![\w-])",
                      re.IGNORECASE)


def _folder(command: str, shell: str, cwd: str, root: str) -> str:
    """Where a command works after a leading `cd <literal path>`, or cwd when that cannot be known."""
    segments = _read_command(command, shell)[0]
    here, k = cwd, 0
    while k < len(segments):
        words = [w for w in _words(segments[k]) if shell == "Bash" or w.lower() not in ("-path", "-literalpath")]
        if not words or _cmd_name(words[0]) not in _CD:
            break
        follows = segments[k + 1].before if k + 1 < len(segments) else ""   # not `|` or `&`: those run it aside
        if len(words) != 2 or words[1].startswith("-") or not re.match(r"(?:;|&&|\|\||\n)[\n({]*$", follows) or \
                k == 0 and segments[0].before.strip("\n"):
            return cwd
        path, trusted = _resolve_target(words[1], here, root)
        path = _expand(words[1], here) if trusted else path
        if not path or not os.path.isdir(path):
            return cwd
        here, k = path, k + 1
    return cwd if any(_CD_WORD.search(w) for seg in segments[k:] for w in seg) else here


# --- the decision --------------------------------------------------------------------------------

FILE_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
              "NotebookEdit": "notebook_path"}
SHELL_TOOLS = {"Bash", "PowerShell"}
AGENT_TOOLS = {"Agent", "Task"}     # one tool: Task is its older name

ADVICE = ("Do not retry it in another form. If your work needs it, say so in your handoff as the "
          "pipeline rules say.")
SHELL_ADVICE = ("Do not retry it in another form; only a command that your rules, skill or project file spell out "
                "may run once, as it stands there and on its own. If your work needs more, say so in your handoff as "
                "the pipeline rules say.")
# For a command the guard could not read: the plain spelling of the same command is the one retry it asks for.
ONCE = "If that is blocked too, say so in your handoff as the pipeline rules say."
PLAIN = ("The guard reads only a command spelled out plainly. If your work needs this command, run it once "
         "more spelled out, with no variable, alias, wrapper or inline code in its place, and nothing else. " + ONCE)


def _rel_in_root(path: str, root: str) -> str:
    return to_posix(os.path.relpath(_norm_abs(path), _norm_abs(root)))


def _agent_start(tinput: Any, active: Optional[Dict[str, Any]]) -> Optional[str]:
    """The reason to deny a start with the Agent tool: a dispatched stage would run without its skill."""
    kind = tinput.get("subagent_type") if isinstance(tinput, dict) else None
    if not active or model.plain(kind) not in model.PIPELINE_AGENTS:
        return None
    number = active.get("stage")
    stage = model.STAGE_BY_NUMBER.get(number) if isinstance(number, int) else None
    skill = f"`{model.qualified(stage.skill)}`" if stage and stage.skill else "the dispatch's `skill`"
    return (f"Blocked by the AI team guard: {active.get('label') or 'a stage'} is dispatched in this folder, and an "
            f"agent started with the `Agent` tool gets no skill and cannot load one. If you run the pipeline, start "
            f"the stage with the `Skill` tool: {skill}, with the dispatch's `text` as its arguments, exactly as given. "
            "If you do not, leave the stage alone: this agent type cannot be started here until the stage has returned.")


def decide(event: Dict[str, Any], agent: Optional[str]) -> Optional[str]:
    """None to leave the call to the normal permission flow, or the reason to deny it. `agent` is the type of
    the agent that makes the call; the start of an agent is judged the same whoever makes it."""
    tool = event.get("tool_name") or ""
    tinput = event.get("tool_input") or {}
    cwd = event.get("cwd") or os.getcwd()
    root = find_root(cwd)
    active = read_active(root)
    if tool in AGENT_TOOLS:
        return _agent_start(tinput, active)
    temps = temp_dirs(event)
    deny_read = {norm_key(p) for p in (active or {}).get("allow", {}).get("deny_read", [])}

    if agent == model.AGENT_AUDITOR and (tool in FILE_TOOLS or tool in SHELL_TOOLS):
        return f"Blocked by the AI team guard: a review only reads; it writes nothing and runs no command. {ADVICE}"

    if tool in ("Read", "Grep"):
        raw = tinput.get("file_path" if tool == "Read" else "path") or ""
        if isinstance(raw, str) and raw:
            path = raw if os.path.isabs(raw) else os.path.join(cwd, raw)
            if is_secret_path(raw) or is_secret_path(os.path.realpath(path)):
                return f"Blocked by the AI team guard: {raw} holds secrets, and no agent opens it. {ADVICE}"
            if inside(path, root):
                rel = _rel_in_root(path, root)
                key = norm_key(rel)
                if (key + "/").startswith(UNREADABLE_PREFIXES) or (tool == "Grep" and key == ".ai-team"):
                    return (f"Blocked by the AI team guard: {rel} holds the orchestrator's state, which no agent "
                            f"reads; what you need of it is in your dispatch.")
                if key in deny_read:
                    return (f"Blocked by the AI team guard: {rel} is the first review's report, and the second "
                            f"review stays independent of it. Go on without it.")
                held = [d for d in deny_read if key.startswith(".ai-team") and d.startswith(key + "/")]
                glob = tinput.get("glob") or ""
                if any(not isinstance(glob, str) or _glob_finds(glob, d.rsplit("/", 1)[-1]) for d in held):
                    return (f"Blocked by the AI team guard: {rel} also holds the first review's report, and the "
                            f"second review stays independent of it. Search again with a `glob` that leaves it out, "
                            f"such as `{(active or {}).get('slug')}-notes-for-review2.md`, or read the files your "
                            f"dispatch names.")
        pattern_glob = tinput.get("glob") or ""
        sample = _secret_of_glob(pattern_glob) if tool == "Grep" and isinstance(pattern_glob, str) else None
        if sample:
            return (f"Blocked by the AI team guard: the glob {pattern_glob} also finds files that hold secrets, "
                    f"such as {sample}, and with a glob Grep reads them even where git ignores them. Search again "
                    f"with the folder in `path` and no glob, or with one that names the source files, such as `*.py`.")
        return None

    if tool in FILE_TOOLS:
        key = FILE_TOOLS[tool]
        raw = tinput.get(key) or ""
        if not isinstance(raw, str) or not raw:
            return None
        path = raw if os.path.isabs(raw) else os.path.join(cwd, raw)
        real = os.path.realpath(path)
        if inside(path, root) and inside(real, root):
            rel = _rel_in_root(path, root)
            if not active:
                return ("Blocked by the AI team guard: no stage is dispatched in this folder, so a pipeline "
                        "agent changes nothing. " + ADVICE)
            if is_allowed(active.get("allow", {}), rel):
                return None
            return (f"Blocked by the AI team guard: {rel} is outside the area of stage "
                    f"{active.get('label')}. {ADVICE}")
        if any(inside(real, d) for d in temps):
            return None  # a scratch file is fine with or without a dispatch
        return (f"Blocked by the AI team guard: {raw} is outside the project and outside your scratch "
                f"folder. {ADVICE}")

    if tool in SHELL_TOOLS:
        command = tinput.get("command") or ""
        if not isinstance(command, str):
            return None
        unseen = unseen_script(command, tool)
        if unseen:
            return f"Blocked by the AI team guard: `{unseen}` runs text the guard cannot read. {PLAIN}"
        text = _read_command(command, tool)[1]
        fed = "\n" + "\n".join(_script_from_input(segment, seg) for segment, _, seg, _ in _commands(command, tool))
        if re.search(r"\.ai-team[/\\]+(?:state|snapshots)\b", text + fed, re.IGNORECASE):
            return ("Blocked by the AI team guard: the pipeline's state and snapshots are the orchestrator's, and "
                    f"no agent reads or changes them. {SHELL_ADVICE}")
        code = inline_code_risk(command, tool)
        if code:
            return (f"Blocked by the AI team guard: inline code ({code}) runs a command or writes a file where the "
                    f"guard cannot see it. Write project files with your file tools. {PLAIN}")
        link = makes_link(command, tool)
        if link:
            return (f"Blocked by the AI team guard: `{link}` makes a link or a junction, and removing a worktree "
                    f"can delete through one. {SHELL_ADVICE}")
        mutation = git_mutation(command, tool)
        if mutation:
            return (f"Blocked by the AI team guard: `{mutation}` is not one of the read-only git/gh forms an "
                    f"agent may run; only the orchestrator changes the repository. {SHELL_ADVICE}")
        secret = secret_read(command, tool)
        if secret and secret.endswith(_UNKNOWN_FILE):
            return (f"Blocked by the AI team guard: the command reads {secret}. Run it once more with the file named "
                    f"in the command. {ONCE}")
        if secret:
            return f"Blocked by the AI team guard: the command would read, print or copy secrets ({secret}). {SHELL_ADVICE}"
        if in_place_editor(command, tool):
            return ("Blocked by the AI team guard: edit project files with your file tools, never in place "
                    "from the shell. " + SHELL_ADVICE)
        if _DOTNET_WRITE.search(text):
            return ("Blocked by the AI team guard: write files with your file tools, not with .NET calls from "
                    "the shell. " + SHELL_ADVICE)
        allow = (active or {}).get("allow", {})
        folder = _folder(command, tool, cwd, root)
        untracked = None
        for target, taken in write_targets(command, tool):
            resolved, trusted_temp = _resolve_target(target, folder, root)
            if trusted_temp or resolved is None:
                continue
            if inside(resolved, root):  # the project comes first, even when it lies under a temp folder
                rel = _rel_in_root(resolved, root)
                if active and rel != _UNRESOLVED:
                    if is_allowed(allow, rel) or not taken and is_allowed(allow, f"{rel}/<file>"):
                        continue  # also into the area's own folder, as in `cp /tmp/a.log tests/`
                    if taken:
                        untracked = untracked or _untracked(root, active)
                        if made_by_this_stage(rel.replace(f"/{_FOUND}", ""), root, *untracked):
                            continue  # the clean-up of a file the stage's own run generated
                if rel == _UNRESOLVED or _FOUND in target:
                    return (f"Blocked by the AI team guard: the command writes {target}, a path the guard "
                            f"cannot read. Run it once more with each file named in full, with no variable, pattern, "
                            f"pipe or loop. {ONCE}")
                if active and taken and os.path.isdir(resolved):
                    return (f"Blocked by the AI team guard: the command takes away the folder {target}. A folder goes "
                            f"whole only when your run made every file in it and git ignores none of them. Delete "
                            f"the files your run made, each named in full, and leave the rest. {ONCE}")
                return (f"Blocked by the AI team guard: the command {'takes away' if taken else 'writes'} {target}, "
                        f"which is not in the area of stage "
                        f"{(active or {}).get('label', 'none (no stage is dispatched)')}. "
                        f"{'' if taken else 'Logs go to your scratch folder. '}{SHELL_ADVICE}")
            if any(inside(resolved, d) for d in temps):
                continue
            return (f"Blocked by the AI team guard: the command writes {target}, outside the project and outside "
                    f"your scratch folder. {SHELL_ADVICE}")
        return None
    return None
