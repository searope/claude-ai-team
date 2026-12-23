"""Per-stage snapshots: which files did a stage change, and were they its own?

Before an isolated stage is dispatched, the hash of every file git reports as
changed or new is recorded, together with every file under .ai-team/ and .claude/
(git ignores most of those, so a change record would never show them). Small
files are copied, so that a change outside the stage's area can be put back.

Files that ai_team.py writes itself (the ledger, the notes, the change record, the
scan report) are left out: the orchestrator may write them while a stage runs.
A file that cannot be read (locked, a folder, a path too long) is recorded as such
and never stops the pipeline.

In a worktree, the hooks, info files and settings of git lie in the folder that all
worktrees share. A change there is found by its hash, and is put back by hand: other
features and the user work with the same files.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from typing import Any, Dict, List, Optional

from . import gitio, model
from .guard import is_allowed, is_secret_path
from .project import to_posix

COPY_LIMIT = 5 * 1024 * 1024
EXTRA_ROOTS = (".ai-team", ".claude", ".git/hooks", ".git/info")
EXTRA_FILES = (".git/config", ".git/HEAD")
EXTRA_SKIP = (".ai-team/snapshots", ".claude/worktrees")
LOCK_FILES = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "packages.lock.json",
              "poetry.lock", "uv.lock", "Pipfile.lock", "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock"}
SETTINGS_LOCAL = ".claude/settings.local.json"
UNREADABLE = "<unreadable>"


def _long(path: str) -> str:
    """A path Windows accepts past 260 characters."""
    if os.name == "nt":
        full = os.path.abspath(path)
        if full.startswith("\\\\?\\"):
            return full
        if full.startswith("\\\\"):  # a UNC path: \\server\share -> \\?\UNC\server\share
            return "\\\\?\\UNC\\" + full[2:]
        return "\\\\?\\" + full
    return path


def _sha(path: str) -> Optional[str]:
    try:
        if os.path.isdir(_long(path)):
            return UNREADABLE
        digest = hashlib.sha256()
        with open(_long(path), "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except FileNotFoundError:
        return None
    except (OSError, MemoryError):
        return UNREADABLE


def _copy(src: str, dst: str) -> None:
    shutil.copyfile(_long(src), _long(dst))
    if os.name != "nt":
        shutil.copymode(src, dst)  # a script stays one that can be run


def _abs(root: str, rel: str) -> str:
    return os.path.join(root, *rel.rstrip("/").split("/"))


def owned_by_tool(slug: str) -> set:
    """Working files that ai_team.py writes itself while a stage may be running.

    The active dispatch is not among them: a stage that rewrites its own allowlist
    must be caught.
    """
    return {model.ledger_json_path(slug), model.ledger_md_path(slug), model.notes_path(slug),
            model.change_record_path(slug), model.scan_report_path(slug), *model.stage_notes_paths(slug)}


def _skip(rel: str, slug: str) -> bool:
    own = owned_by_tool(slug)
    if rel in own or (rel.endswith(".tmp") and rel[:-len(".tmp")] in own):
        return True
    if any(rel.startswith(skip + "/") for skip in EXTRA_SKIP):
        return True
    if rel.startswith(f"{model.SCRATCH_DIR}/{slug}-scan-") and rel.endswith(".txt"):
        return True
    if rel.startswith(".git/hooks/") and rel.endswith(".sample"):
        return True  # git's own examples, which never run
    if rel == ".git/info/refs":
        return True  # git's own list, which `git gc` rewrites
    return rel.endswith(".tmp") and rel.startswith(f"{model.STATE_DIR}/")


def _extra_files(root: str) -> List[str]:
    found: List[str] = []
    for top in EXTRA_ROOTS:
        base = _abs(root, top)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            rel_dir = to_posix(os.path.relpath(dirpath, root))
            dirnames[:] = [d for d in dirnames
                           if not any(f"{rel_dir}/{d}".startswith(skip) for skip in EXTRA_SKIP)]
            for name in filenames:
                found.append(f"{rel_dir}/{name}")
    for rel in EXTRA_FILES:
        if os.path.isfile(_abs(root, rel)):
            found.append(rel)
    return found


def _shared_git(root: str) -> Dict[str, Optional[str]]:
    """In a worktree: hashes of the shared git folder's hooks, info files and settings, under `.git/`."""
    if os.path.isdir(_abs(root, ".git")):
        return {}  # the main folder, where _extra_files finds them
    common = gitio.shared_git_dir(root)
    found: Dict[str, Optional[str]] = {}
    for top in ("hooks", "info"):
        for dirpath, _, filenames in os.walk(os.path.join(common, top)):
            for name in filenames:
                full = os.path.join(dirpath, name)
                rel = ".git/" + to_posix(os.path.relpath(full, common))
                if not _skip(rel, ""):
                    found[rel] = _sha(full)
    # Without the sections that git writes when any worktree makes a branch or fetches.
    settings = [s for s in gitio.local_config(root) if not s.startswith(("branch.", "remote."))]
    found[".git/config"] = hashlib.sha256("\0".join(settings).encode("utf-8")).hexdigest()
    return found


def _state(root: str, slug: str, entries: Optional[List[Any]] = None) -> Dict[str, Optional[str]]:
    """Hash of every file that could carry a stage's change: changed, new, git-ignored
    (as single files; a whole ignored folder such as bin/ is one entry and not hashed),
    and the working folders git never sees."""
    paths = {p.rstrip("/") for p in gitio.changed_paths(root, True, entries)} | set(_extra_files(root))
    return {p: _sha(_abs(root, p)) for p in sorted(paths) if not _skip(p, slug)}


def folder_for(slug: str, seq: int, number: int) -> str:
    return f"{model.snapshot_dir(slug)}/{seq:04d}-s{number}"


def take(root: str, slug: str, number: int, seq: int) -> str:
    folder_rel = folder_for(slug, seq, number)
    folder = _abs(root, folder_rel)
    if os.path.isdir(_long(folder)):
        shutil.rmtree(_long(folder), ignore_errors=True)
    os.makedirs(_long(os.path.join(folder, "f")), exist_ok=True)
    entries = gitio.status_entries(root, ignored=True)
    state = _state(root, slug, entries)
    # No copy of a file git ignores one by one (build output, caches: many, and no stage's work), of a file
    # that holds secrets, or of what a link points at: they are checked by hash, and put back by hand if need be.
    ignored = {p for xy, p, _ in entries if xy == "!!"}
    copies: Dict[str, str] = {}
    for index, (rel, sha) in enumerate(state.items()):
        src = _abs(root, rel)
        if sha in (None, UNREADABLE) or rel in ignored or is_secret_path(rel) or os.path.islink(_long(src)):
            continue
        try:
            if os.path.getsize(_long(src)) > COPY_LIMIT:
                continue
            _copy(src, os.path.join(folder, "f", str(index)))
        except OSError:
            continue
        copies[rel] = f"f/{index}"
    manifest = {"slug": slug, "stage": number, "seq": seq, "head": gitio.head(root),
                "merge_head": gitio.rev_parse(root, "MERGE_HEAD"),  # the copies hold what this merge brought in
                # the files in them are older than the stage, also when it makes git ignore them no more
                "ignored_folders": sorted(p for p in ignored if p.endswith("/")),
                "state": state, "copies": copies, "shared_git": _shared_git(root)}
    with open(_long(os.path.join(folder, "manifest.json")), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1)
    return folder_rel


def load(root: str, folder_rel: str) -> Optional[Dict[str, Any]]:
    try:
        with open(_long(os.path.join(_abs(root, folder_rel), "manifest.json")), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def changes(root: str, manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    slug = manifest.get("slug", "")
    # the same files are left out on both sides, also when an older version took the snapshot
    before: Dict[str, Optional[str]] = {p: sha for p, sha in manifest["state"].items() if not _skip(p, slug)}
    after = _state(root, slug)
    if "shared_git" in manifest:  # not in a snapshot that an older version took
        before = {**before, **manifest["shared_git"]}
        after.update(_shared_git(root))
    # Listed once: a git process for each new file would take minutes when a stage adds thousands.
    new = set(after) - set(before)
    at_head = gitio.files_at(root, manifest["head"]) if new and manifest.get("head") else {}
    out: List[Dict[str, Any]] = []
    for rel in sorted(set(before) | set(after)):
        if rel not in before:
            # clean (or absent) before the stage: compare with the commit it started from
            a_sha = after.get(rel)
            head_sha = None
            if rel in at_head:
                blob = gitio.show_file(root, manifest["head"], rel)
                # "" for a file that git cannot write out: it was there, and equals nothing on disk
                head_sha = hashlib.sha256(blob).hexdigest() if blob is not None else ""
            if a_sha == head_sha:
                continue
            kind = "deleted" if a_sha is None else ("added" if head_sha is None else "modified")
        elif rel not in after:
            # listed before, gone from the list now: committed as it was, put back to HEAD, or deleted
            if _sha(_abs(root, rel)) == before[rel]:
                continue
            if before[rel] is None:
                kind = "added"
            else:
                kind = "modified" if os.path.exists(_long(_abs(root, rel))) else "deleted"
        else:
            b, a = before[rel], after[rel]
            if b == a:
                continue
            kind = "deleted" if a is None else ("added" if b is None else "modified")
        out.append({"path": rel, "change": kind})
    return out


def violations(root: str, manifest: Dict[str, Any], allow: Dict[str, List[str]], project: Any,
               slug: str) -> Dict[str, List[Dict[str, Any]]]:
    """Changes outside the stage's area, and changes to report without blaming the stage."""
    found: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []
    st = model.stage(int(manifest.get("stage", 1)))
    build_stage = bool(st.writes) and not st.design  # Source, Infra and Tests: where packages get installed
    for item in changes(root, manifest):
        rel = item["path"]
        if is_allowed(allow, rel):
            continue
        if build_stage and rel.rsplit("/", 1)[-1] in LOCK_FILES and item["change"] != "deleted":
            continue  # what a package manager changes when a dependency is installed is its own work
        if rel == SETTINGS_LOCAL:
            notes.append(item)  # an "always allow" answer of the user lands here
            continue
        area = project.area_of(rel, slug)
        if area is None and rel.startswith((".ai-team/", ".claude/")):
            area = "working file"
        item["area"] = area or "no area"
        found.append(item)
    return {"violations": found, "notes": notes}


def _remove(target: str) -> bool:
    """Delete a file or a link; False when what stands there is neither and was left."""
    if os.path.isfile(_long(target)) or os.path.islink(_long(target)):
        os.remove(_long(target))
    return not os.path.lexists(_long(target))


def revert(root: str, folder_rel: str, paths: List[str]) -> Dict[str, List[str]]:
    manifest = load(root, folder_rel)
    done: List[str] = []
    failed: List[str] = []
    if manifest is None:
        return {"reverted": done, "failed": list(paths)}
    folder = _abs(root, folder_rel)
    head = manifest.get("head")
    modes = gitio.files_at(root, head) if head else {}
    sizes = gitio.recorded_sizes(root)
    for rel in paths:
        target = _abs(root, rel)
        if manifest.get("shared_git") and rel.startswith(".git/"):
            failed.append(rel)  # it lies in the folder all worktrees share, which is only watched
            continue
        try:
            if rel in manifest["state"]:
                if manifest["state"][rel] is None:
                    if not _remove(target):
                        failed.append(rel)
                        continue
                elif rel in manifest["copies"]:
                    os.makedirs(_long(os.path.dirname(target)), exist_ok=True)
                    if os.path.islink(_long(target)):
                        _remove(target)  # else the write would go to the file that the link points at
                    _copy(os.path.join(folder, *manifest["copies"][rel].split("/")), target)
                else:
                    failed.append(rel)
                    continue
            else:
                blob = gitio.file_on_disk(root, head, rel, sizes.get(rel)) if rel in modes else None
                if blob is None:
                    # a file of the commit that git cannot write out is left as it is, not deleted
                    if rel in modes or not _remove(target):
                        failed.append(rel)
                        continue
                else:
                    os.makedirs(_long(os.path.dirname(target)), exist_ok=True)
                    link = modes[rel] == "120000" and os.name != "nt"  # Windows: a file that names the target
                    if link or os.path.islink(_long(target)):
                        _remove(target)  # else the write would go to the file that the link points at
                    if link:
                        os.symlink(os.fsdecode(blob), target)
                    else:
                        with open(_long(target), "wb") as fh:
                            fh.write(blob)
                    if modes[rel] == "100755":  # else a script that the stage deleted comes back as a plain file
                        os.chmod(_long(target), os.stat(_long(target)).st_mode | 0o111)
            done.append(rel)
        except OSError:
            failed.append(rel)
    return {"reverted": done, "failed": failed}
