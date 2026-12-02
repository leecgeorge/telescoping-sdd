"""Working-state checks (Set 1, C2).

Two read-only checks the validators run to warn about `.sdd/` working state:

* `find_gitignore_gaps` asks git which `.sdd/` working-state entries a new
  file would not be ignored at (R6).
* `find_stray_sdd_dirs` finds a stray `.sdd/` directory inside an artifact
  directory or its `specs/` parent, which moves the project root the
  validators resolve (R5).

Both are advisory: they never raise, never change anything on disk, and never
change a run's exit code. A leaf module: imports only the standard library and
`approval_records.display_text`.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Literal, Optional, Sequence, Tuple

from approval_records import display_text

# Per git call. Two calls run in sequence on a plain validation run, so the
# worst case is twice this; a failed or timed-out rev-parse skips the second.
GIT_TIMEOUT_SECS = 3.0

# Repository-locating variables removed from each git call's environment, so an
# outer hook's GIT_DIR (or similar) cannot redirect the check away from the
# project root. The list mirrors `git rev-parse --local-env-vars`.
GIT_SCRUB_ENV: Tuple[str, ...] = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_REPLACE_REF_BASE",
    "GIT_PREFIX",
    "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
)

# DM3: (ignore-file entry at the root, root-relative probe path for check-ignore).
WORKING_STATE_ENTRIES: Tuple[Tuple[str, str], ...] = (
    ("/.sdd/panel-findings/", ".sdd/panel-findings/probe"),
    ("/.sdd/scratch/", ".sdd/scratch/probe"),
    ("/.sdd/posture-notice", ".sdd/posture-notice"),
    ("/.sdd/panel-log.jsonl", ".sdd/panel-log.jsonl"),
    ("/.sdd/pending-review.json", ".sdd/pending-review.json"),
    ("/.sdd/pending-review.lock", ".sdd/pending-review.lock"),
    ("/.sdd/*.tmp", ".sdd/probe.tmp"),
)


@dataclass(frozen=True)
class GitignoreGaps:  # DM4
    toplevel: Path
    missing: Tuple[str, ...]


def _git_env() -> dict:
    scrub = set(GIT_SCRUB_ENV)
    return {k: v for k, v in os.environ.items() if k not in scrub}


def _run_git(root: Path, args: List[str], timeout: float):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        env=_git_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )


def find_gitignore_gaps(project_root: Path, *, timeout: float = GIT_TIMEOUT_SECS) -> Optional[GitignoreGaps]:
    """The DM3 entries git would not ignore for a new file under `project_root`.

    Returns `GitignoreGaps` when at least one entry is uncovered; None when
    every entry is covered, `project_root` is not in a git work tree, `git`
    cannot be run, `rev-parse` fails, `check-ignore` exits with neither 0 nor
    1, or a call times out. Every ignore source git consults counts as
    coverage. Never raises.
    """
    try:
        rev = _run_git(project_root, ["rev-parse", "--show-toplevel", "--show-prefix"], timeout)
        if rev.returncode != 0:
            return None
        lines = rev.stdout.splitlines()
        if not lines or not lines[0].strip():
            return None
        toplevel = Path(lines[0].strip()).resolve()
        prefix = lines[1].strip() if len(lines) > 1 else ""
        probes = [p for _e, p in WORKING_STATE_ENTRIES]
        ci = _run_git(project_root, ["check-ignore", "--no-index", "--", *probes], timeout)
        if ci.returncode not in (0, 1):
            return None
        ignored = {ln.strip() for ln in ci.stdout.splitlines() if ln.strip()}
        missing = tuple(
            "/" + prefix + entry.lstrip("/")
            for entry, probe in WORKING_STATE_ENTRIES
            if probe not in ignored
        )
        if not missing:
            return None
        return GitignoreGaps(toplevel=toplevel, missing=missing)
    except Exception:  # noqa: BLE001 - advisory check; never raise
        return None


def format_gitignore_warning(gaps: GitignoreGaps) -> str:
    """AD14's one-line ignore WARN."""
    entries = ", ".join(display_text(e) for e in gaps.missing)
    target = display_text(f"{gaps.toplevel}/.gitignore")
    return (
        f"WARNING: git does not ignore these .sdd/ working-state entries: {entries}; "
        f"a broad git add may commit them. Add them, as written, to {target} "
        f"(no tool edits it)."
    )


def find_stray_sdd_dirs(
    artifact_dir: Path,
    *,
    tier: Literal["sdd", "blueprint"],
    explicit_root: Optional[Path],
) -> List[Path]:
    """Stray `.sdd/` directories as resolved paths, artifact-directory candidate first.

    Candidates are `<artifact dir>/.sdd` and, for the SDD tier only,
    `<artifact dir>/../.sdd` when that parent is named `specs`. A candidate is
    stray when it is a directory whose parent holds no `.git` entry of any kind
    (a directory, or the file a worktree or submodule uses). Returns [] when
    `explicit_root` is given, since an explicit root ends the marker walk a
    stray `.sdd/` would otherwise capture. Never raises; an OSError on a
    candidate treats it as absent.
    """
    if explicit_root is not None:
        return []
    try:
        d = Path(artifact_dir).resolve()
        candidates = [d / ".sdd"]
        if tier == "sdd" and d.parent.name == "specs":
            candidates.append(d.parent / ".sdd")
        found: List[Path] = []
        for cand in candidates:
            try:
                if cand.is_dir() and not os.path.lexists(cand.parent / ".git"):
                    found.append(cand.resolve())
            except OSError:
                continue
        return found
    except Exception:  # noqa: BLE001 - advisory check; never raise
        return []


def format_stray_sdd_warning(path: Path) -> str:
    """AD14's one-line stray-`.sdd/` warning."""
    return (
        f"WARNING: stray .sdd/ directory at {display_text(str(path))} changes which "
        f"project root the validators use; remove it if it holds nothing you need."
    )


def advisory_records(stray: Sequence[Path], gaps: Optional[GitignoreGaps]) -> List[dict]:
    """DM5: one `stray-sdd` record per path, then at most one `gitignore` record.

    Each `message` is the text-mode line. Returns [] when nothing was found.
    """
    records: List[dict] = [
        {"kind": "stray-sdd", "message": format_stray_sdd_warning(p), "path": str(p)}
        for p in stray
    ]
    if gaps is not None:
        records.append({
            "kind": "gitignore",
            "message": format_gitignore_warning(gaps),
            "missing": list(gaps.missing),
        })
    return records
