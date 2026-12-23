"""Read-only git helpers. Nothing here changes the repository."""

from __future__ import annotations

import os
import re
import subprocess
from typing import Dict, Iterable, List, Optional, Tuple


class GitError(RuntimeError):
    pass


def _git(root: str, *args: str, check: bool = True, stdin: Optional[bytes] = None) -> Tuple[int, bytes, bytes]:
    cmd = ["git", "-c", "core.quotepath=off", "--no-pager", *args]
    try:
        proc = subprocess.run(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, input=stdin)
    except FileNotFoundError as exc:  # git not installed
        raise GitError("git is not installed or not on PATH") from exc
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.returncode, proc.stdout, proc.stderr


def text(root: str, *args: str, check: bool = True) -> str:
    return _git(root, *args, check=check)[1].decode("utf-8", "replace")


def toplevel(cwd: str) -> Optional[str]:
    code, out, _ = _git(cwd, "rev-parse", "--show-toplevel", check=False)
    if code != 0:
        return None
    return os.path.normpath(out.decode("utf-8", "replace").strip())


def head(root: str) -> Optional[str]:
    code, out, _ = _git(root, "rev-parse", "HEAD", check=False)
    return out.decode().strip() if code == 0 else None


def rev_parse(root: str, ref: str) -> Optional[str]:
    code, out, _ = _git(root, "rev-parse", "--verify", "--quiet", ref, check=False)
    value = out.decode().strip()
    return value if code == 0 and value else None


def branch_exists(root: str, name: str) -> bool:
    return bool(text(root, "branch", "--list", name, check=False).strip())


def current_branch(root: str) -> str:
    return text(root, "branch", "--show-current", check=False).strip()


def _nul_list(root: str, *args: str, check: bool = True) -> List[str]:
    """Paths of a `-z` listing, exactly as git names them (no C-quoting)."""
    out = _git(root, args[0], "-z", *args[1:], check=check)[1]
    return [p.decode("utf-8", "replace") for p in out.split(b"\0") if p]


def status_porcelain(root: str) -> str:
    """The status list exactly as the change record contract defines it."""
    return text(root, "status", "--porcelain", "--untracked-files=all")


def diff_from(root: str, start_point: str) -> str:
    return text(root, "diff", "--no-color", "--no-ext-diff", start_point)


def status_entries(root: str, ignored: bool = False) -> List[Tuple[str, str, Optional[str]]]:
    """Parse `git status --porcelain=v1 -z`: (XY, path, original path for renames).

    With `ignored`, ignored files are listed too (`!!`), a wholly ignored folder as one
    entry ending in `/`."""
    args = ["status", "--porcelain=v1", "-z", "--untracked-files=all"]
    if ignored:
        args.append("--ignored=matching")
    raw = _git(root, *args)[1]
    parts = raw.split(b"\0")
    entries: List[Tuple[str, str, Optional[str]]] = []
    i = 0
    while i < len(parts):
        item = parts[i]
        i += 1
        if not item:
            continue
        xy = item[:2].decode("ascii", "replace")
        path = item[3:].decode("utf-8", "replace")
        orig = None
        if xy[0] in "RC" or xy[1] in "RC":
            if i < len(parts):
                orig = parts[i].decode("utf-8", "replace")
                i += 1
        entries.append((xy, path, orig))
    return entries


def changed_paths(root: str, ignored: bool = False,
                  entries: Optional[List[Tuple[str, str, Optional[str]]]] = None) -> List[str]:
    paths: List[str] = []
    for _, path, orig in status_entries(root, ignored) if entries is None else entries:
        if path.endswith("/"):
            continue  # a wholly ignored folder: its files cannot be followed one by one
        paths.append(path)
        if orig:
            paths.append(orig)
    return paths


def diff_names(root: str, start_point: str) -> List[str]:
    """Paths that differ from the start point; a renamed file is its old path and its new one."""
    return _nul_list(root, "diff", "--name-only", "--no-renames", start_point)


def unmerged_files(root: str) -> List[str]:
    return _nul_list(root, "diff", "--name-only", "--diff-filter=U", check=False)


def show_file(root: str, rev: str, path: str) -> Optional[bytes]:
    """A file of a commit as a checkout writes it: with its line endings and smudge filters.

    None when the commit has no such file, or when a required filter fails, such as Git LFS offline."""
    code, out, _ = _git(root, "cat-file", "--filters", f"{rev}:{path}", check=False)
    return out if code == 0 else None


def stored_file(root: str, rev: str, path: str) -> Optional[bytes]:
    """A file of a commit as git stores it; None when the commit has no such file."""
    code, out, _ = _git(root, "cat-file", "blob", f"{rev}:{path}", check=False)
    return out if code == 0 else None


def recorded_sizes(root: str) -> Dict[str, int]:
    """The size each tracked file had on disk when git last found it unchanged."""
    out = text(root, "ls-files", "--debug", check=False)
    return {m[1]: int(m[2]) for m in re.finditer(r"^(.+)\n(?:  .*\n)*?  size: (\d+)", out, re.MULTILINE)}


def file_on_disk(root: str, rev: str, path: str, size: Optional[int]) -> Optional[bytes]:
    """A file of a commit as it lay on disk with the size git recorded; None as for `show_file`.

    Under core.autocrlf that is not always what a checkout writes: a file stays as it was when it was committed,
    with LF under `true` and with CRLF under `input`. Git compares sizes first, so with the other line endings
    it would stay listed as modified with no diff."""
    out = show_file(root, rev, path)
    if out is None or size in (None, len(out)):
        return out
    stored = stored_file(root, rev, path) or b""
    return next((form for form in (stored, stored.replace(b"\n", b"\r\n")) if len(form) == size), out)


def blob_ids(root: str, paths: Iterable[str]) -> Dict[str, str]:
    """The id each file would have in a commit, after git's line-ending conversion and clean filters.

    Empty when git cannot tell, such as when a required filter fails."""
    files = [p for p in paths if os.path.isfile(os.path.join(root, p)) and "\n" not in p and not p.startswith('"')]
    if not files:
        return {}
    code, out, _ = _git(root, "hash-object", "--stdin-paths", check=False,
                        stdin="".join(p + "\n" for p in files).encode("utf-8"))
    return dict(zip(files, out.decode().split())) if code == 0 else {}


def files_at(root: str, rev: str) -> Dict[str, str]:
    """The files of a commit, each with its mode, such as `100755`."""
    entries = (entry.partition("\t") for entry in _nul_list(root, "ls-tree", "-r", "--full-tree", rev))
    return {path: about.split(" ")[0] for about, _, path in entries}


def shared_git_dir(root: str) -> str:
    """The .git folder that all worktrees of the repository share."""
    return os.path.normpath(os.path.join(root, text(root, "rev-parse", "--git-common-dir").strip()))


def local_config(root: str) -> List[str]:
    """The repository's own settings, each as `name`, a newline and its value."""
    return _nul_list(root, "config", "--local", "--list")


def log_oneline(root: str, rev_range: str) -> List[str]:
    out = text(root, "log", "--oneline", rev_range, check=False)
    return [line for line in out.splitlines() if line.strip()]


def untracked(root: str) -> List[str]:
    return _nul_list(root, "ls-files", "--others", "--exclude-standard", check=False)


def is_ancestor(root: str, ancestor: str, descendant: str = "HEAD") -> bool:
    code, _, _ = _git(root, "merge-base", "--is-ancestor", ancestor, descendant, check=False)
    return code == 0
