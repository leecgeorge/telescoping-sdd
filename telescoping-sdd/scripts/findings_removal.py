"""Findings removal (Set 1, C1).

A successful `--approve` removes the approved artifact's own panel findings
files from its findings scope, and nothing else. No other validator run removes
findings: they stay until the loop's re-entry clear or this approval.

A leaf module: imports only the standard library and
`approval_records.display_text`.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import List, Literal, Optional, Tuple

from approval_records import display_text

FINDINGS_DIR_RELPATH = ".sdd/panel-findings"


@dataclass(frozen=True)
class FindingsRemoval:  # DM1
    artifact_name: str
    scope_dir: Path
    removed: Tuple[str, ...]
    not_removed: Tuple[Tuple[str, str], ...]


def findings_scope(tier: Literal["sdd", "blueprint"], artifact_dir: Path) -> str:
    """The findings scope: `sdd/<dir name>` or `blueprint`.

    `artifact_dir` must already be resolved; only then does the value equal
    `archive_pass.scratch_scope()` for `.`, relative or symlinked invocations.

    Raises:
        ValueError: tier is not "sdd" or "blueprint".
    """
    if tier == "sdd":
        return f"sdd/{Path(artifact_dir).name}"
    if tier == "blueprint":
        return "blueprint"
    raise ValueError(f"unknown tier: {tier!r}")


def _scope_dir(panel_findings: Path, scope: str) -> Optional[Path]:
    """Join `scope` under `panel_findings`, or None when the scope is unsafe:
    absolute, or holding an empty, `.` or `..` segment (backslashes count as
    separators). Built by path-join, so `sdd/foo` never reaches `sdd/foo-bar/`."""
    scope = str(scope)
    if not scope or os.path.isabs(scope) or scope.startswith(("/", "\\")):
        return None
    parts = scope.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    target = panel_findings
    for p in parts:
        target = target / p
    return target


def _artifact_stem(artifact: Path) -> str:
    name = Path(artifact).name
    return name[:-3] if name.endswith(".md") else Path(name).stem


def remove_artifact_findings(marker_root: Path, scope: str, artifact: Path) -> FindingsRemoval:
    """Remove the approved artifact's findings files from its scope.

    Matches entries directly in `<marker_root>/.sdd/panel-findings/<scope>/`
    whose name fully matches `<stem>-p<N>-<panelist>.md` for the artifact's
    filename stem. Each entry is tested with lstat (a symlink is unlinked, its
    target left intact); a matching directory is reported, never descended
    into. Creates and removes no directory. Returns an empty result when the
    scope is unsafe, absent, not a directory, or resolves outside
    `.sdd/panel-findings/`. Never raises: a per-file OSError becomes a
    `not_removed` entry, and any other exception returns what was done so far.
    """
    artifact_name = Path(artifact).name
    removed: List[str] = []
    not_removed: List[Tuple[str, str]] = []
    scope_dir = Path(FINDINGS_DIR_RELPATH)
    try:
        root = Path(marker_root).resolve()
        panel_findings = root / FINDINGS_DIR_RELPATH
        scope_dir = panel_findings
        target = _scope_dir(panel_findings, scope)
        if target is None:
            return FindingsRemoval(artifact_name, scope_dir, (), ())
        scope_dir = target
        if not target.is_dir():
            return FindingsRemoval(artifact_name, scope_dir, (), ())
        resolved = target.resolve()
        try:
            resolved.relative_to(panel_findings.resolve())
        except ValueError:
            return FindingsRemoval(artifact_name, scope_dir, (), ())
        scope_dir = resolved
        pattern = re.compile(re.escape(_artifact_stem(artifact)) + r"-p[0-9]+-[a-z0-9][a-z0-9-]*\.md")
        for name in sorted(os.listdir(resolved)):
            if not pattern.fullmatch(name):
                continue
            entry = resolved / name
            try:
                if stat.S_ISDIR(os.lstat(entry).st_mode):
                    not_removed.append((name, "is a directory"))
                    continue
                entry.unlink()
                removed.append(name)
            except OSError as exc:
                not_removed.append((name, type(exc).__name__))
    except Exception:  # noqa: BLE001 - the approval is already stamped; never raise
        pass
    return FindingsRemoval(artifact_name, scope_dir, tuple(removed), tuple(not_removed))


def format_findings_removal(removal: FindingsRemoval) -> List[str]:
    """The removal line (only when something was removed), then one
    not-removed line per failure. Every line is one physical line."""
    shown_scope = display_text(str(removal.scope_dir))
    lines: List[str] = []
    if removal.removed:
        lines.append(
            f"Removed {len(removal.removed)} panel findings file(s) for "
            f"{display_text(removal.artifact_name)} from {shown_scope}/"
        )
    for name, reason in removal.not_removed:
        lines.append(
            f"Not removed: {display_text(name)} ({display_text(reason)}) in {shown_scope}/; "
            f"delete it by hand if it is no longer needed."
        )
    return lines
