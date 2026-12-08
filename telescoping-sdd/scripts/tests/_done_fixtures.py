"""Shared test helper for the Set 15 Done tests (T5; owner ruling 2026-12-06, Q1).

A plain module, not a conftest: `telescoping-sdd/scripts/tests/` and
`skills/project-blueprint/scripts/tests/` each have a `conftest.py`, so a
fixture cannot be shared between them. Both import this module by name with
this directory on `sys.path`.

* `build_project(root, **knobs)` writes `blueprint/PLAN.md` and
  `specs/<dir>/` (spec, design and tasks stamped by `compute_content_hash`)
  and returns a `Project` of paths.
* `snapshot_tree(root)` maps every entry under `root`, directories, links,
  `.sdd/*.tmp` and `pending-review.lock` included, so R3's byte-identical
  claim can be checked (the run-state snapshot excludes sweep targets).
* `MATRIX` lists named cases covering each dimension value at least once.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import arch_config  # noqa: E402
from content_hash import compute_content_hash  # noqa: E402

CLOSED = ("Done", "Withdrawn", "Skipped")
LANGUAGES = ("python", "java", "generic")

_APPROVAL = "## Approval\n\n- [{box}] Approved to proceed\n- **Content Hash:** `pending`\n"
_PLAN_APPROVAL = "## Approval\n\n- [{box}] Approved to proceed to implementation\n- **Content Hash:** `pending`\n"

DEV_HEADER = (
    "| Date | Task | What spec/design said | What was actually done | Why | "
    "Classification | Backport status |\n"
    "|------|------|------|------|-----|------|------|\n"
)
TDD_HEADER = "| Date | Task | Skip Reason | Resolution |\n|------|------|------|------|\n"


@dataclass(frozen=True)
class Project:
    root: Path
    blueprint: Path
    plan: Path
    specs: Path
    spec_dir: Path
    other_root: Optional[Path]


def stamp(text: str, *, approved: bool = True) -> str:
    """`text` with its Approval box set and `pending` replaced by its hash."""
    text = re.sub(r"- \[[ xX]\] Approved", f"- [{'x' if approved else ' '}] Approved", text, count=1)
    return text.replace("`pending`", f"`{compute_content_hash(text)}`", 1)


def _spec_text(feature: Optional[int]) -> str:
    ident = f"`F{feature}`" if feature else "`n/a`"
    return (
        "# Spec: Demo\n\n"
        f"**PLAN feature identifier:** {ident}\n\n"
        "## Objective\n\nDemo.\n\n"
        "## Requirements\n\n- R1: demo\n\n"
        "## Panel Review\n\n### Trajectory\n\n### Sealed dispositions\n\n"
        "### Latest pass detail\n\n"
        + _APPROVAL.format(box=" ")
    )


def _design_text() -> str:
    return (
        "# Design: Demo\n\n## Goals and Non-Goals\n\nDemo.\n\n"
        "## Panel Review\n\n### Trajectory\n\n### Sealed dispositions\n\n"
        "### Latest pass detail\n\n"
        + _APPROVAL.format(box=" ")
    )


def _ledger(title: str, header: str, rows: Sequence[Tuple[str, str]], *, wide: bool) -> str:
    out = [f"## {title}\n\n", header]
    for task, value in rows:
        if wide:
            out.append(f"| 2026-12-07 | {task} | a | b | c | minor | {value} |\n")
        else:
            out.append(f"| 2026-12-07 | {task} | reason | {value} |\n")
    out.append("\n")
    return "".join(out)


def tasks_text(statuses: Mapping[str, str], *, ticked: Optional[Mapping[str, bool]] = None,
               declared: Optional[Mapping[str, Sequence[str]]] = None,
               dev_rows: Sequence[Tuple[str, str]] = (), tdd_rows: Sequence[Tuple[str, str]] = (),
               dev_header: Optional[str] = DEV_HEADER, tdd_header: Optional[str] = TDD_HEADER,
               divergences: Optional[str] = None, extra: str = "") -> str:
    """An unstamped tasks.md. `ticked` defaults to closed-by-Status;
    `declared` maps task id to the test names its **Tests:** field declares."""
    declared = declared or {}
    parts = ["# Tasks: Demo\n\n## Summary\n\n",
             "| Task | Description | Requirement | Dependencies | Parallel | Status |\n",
             "|------|-------------|-------------|--------------|----------|--------|\n"]
    for tid, status in statuses.items():
        parts.append(f"| {tid} | demo | R1 | None | No | {status} |\n")
    parts.append("\n## Phase 1\n\n")
    for tid, status in statuses.items():
        box = (ticked or {}).get(tid, status in CLOSED)
        parts.append(f"### - [{'x' if box else ' '}] {tid}: Title {tid}\n\n")
        parts.append("- **Requirement:** R1\n- **Description:** demo\n")
        parts.append("- **Files:**\n  - Create: `src/x.py`\n")
        parts.append("- **Dependencies:** None\n- **Parallel:** No\n")
        parts.append("- **Acceptance Criteria:**\n  - GIVEN a\n    WHEN b\n    THEN c\n")
        names = declared.get(tid, ())
        if names:
            parts.append("- **Tests:**\n" + "".join(f"  - `{n}` — checks\n" for n in names))
        else:
            parts.append("- **Tests:** none — demo task\n")
        parts.append("- **Verification:** `pytest -q`\n\n")
    if dev_header is not None:
        parts.append(_ledger("Implementation Deviations", dev_header, dev_rows, wide=True))
    if tdd_header is not None:
        parts.append(_ledger("TDD Exceptions", tdd_header, tdd_rows, wide=False))
    if divergences is not None:
        parts.append(f"## Accepted Divergences\n\n{divergences}\n\n")
    parts.append(extra)
    parts.append("## Panel Review\n\n### Trajectory\n\n### Sealed dispositions\n\n"
                 "### Latest pass detail\n\n")
    parts.append(_APPROVAL.format(box=" "))
    return "".join(parts)


def plan_text(feature: int, *, milestones: Sequence[Tuple[int, int, bool]],
              implemented_by: Optional[Mapping[int, str]] = None,
              decorated: Sequence[int] = (), milestones_extra: str = "") -> str:
    """An unstamped PLAN. `milestones` is (block, feature, ticked) rows in
    order; block 0 rows precede the first `### Milestone N:` heading."""
    implemented_by = implemented_by or {}
    feats = sorted({f for _b, f, _t in milestones} | {feature} | set(decorated))
    parts = ["# Implementation Plan: Demo\n\n## Feature Breakdown\n\n"]
    for f in feats:
        parts.append(f"### F{f}: Feature {f}\n\n- **Description:** demo\n")
        if f in implemented_by:
            parts.append(f"- **Implemented by:** {implemented_by[f]}\n")
        parts.append("- **Acceptance Criteria:**\n  - It works.\n\n")
    parts.append("## Milestones\n\n")
    current = 0
    for block, f, ticked in milestones:
        if block != current and block > 0:
            parts.append(f"### Milestone {block}: Block {block}\n\n")
            current = block
        parts.append(f"- [{'x' if ticked else ' '}] F{f} Feature {f}\n")
    parts.append(milestones_extra)
    parts.append("\n")
    if decorated:
        parts.append("## Milestones (Q3)\n\n")
        parts.extend(f"- [ ] F{f} Feature {f}\n" for f in decorated)
        parts.append("\n")
    parts.append("## Panel Review\n\n### Trajectory\n\n### Sealed dispositions\n\n"
                 "### Latest pass detail\n\n")
    parts.append(_PLAN_APPROVAL.format(box=" "))
    return "".join(parts)


def _write_artifact(spec_dir: Path, bare: str, text: str, *, prefixed: bool) -> Path:
    prefix = {"spec.md": "01_", "design.md": "02_", "tasks.md": "03_"}[bare] if prefixed else ""
    path = spec_dir / f"{prefix}{bare}"
    path.write_text(text, encoding="utf-8")
    return path


def build_project(
    root: Path,
    *,
    feature: int = 3,
    dirname: Optional[str] = None,
    statuses: Optional[Mapping[str, str]] = None,
    ticked: Optional[Mapping[str, bool]] = None,
    dev_rows: Sequence[Tuple[str, str]] = (),
    tdd_rows: Sequence[Tuple[str, str]] = (),
    dev_header: Optional[str] = DEV_HEADER,
    tdd_header: Optional[str] = TDD_HEADER,
    divergences: Optional[str] = None,
    tasks_extra: str = "",
    prefixed: bool = False,
    second_form: Optional[str] = None,
    non_utf8: Optional[str] = None,
    absent: Sequence[str] = (),
    unapproved: Sequence[str] = (),
    stale: Sequence[str] = (),
    stack: Optional[str] = "python",
    declared_tests: Optional[Mapping[str, Sequence[str]]] = None,
    missing_tests: Iterable[str] = (),
    second_root_stack: Optional[str] = None,
    milestones: Optional[Sequence[Tuple[int, int, bool]]] = None,
    milestones_extra: str = "",
    implemented_by: Optional[Mapping[int, str]] = None,
    decorated: Sequence[int] = (),
    plan_state: Optional[str] = "approved",
    plan_newline: str = "\n",
    plan_bom: bool = False,
    plan_trailing_newline: bool = True,
    plan_separator: Optional[str] = None,
    plan_mode: Optional[int] = None,
    plan_symlink: bool = False,
    planted_validate_spec: bool = False,
    with_spec_dir: bool = True,
) -> Project:
    """Write a synthetic project under `root`; every knob defaults to a
    shipped `F3-demo` with an approved, unticked PLAN row in Milestone 1.

    `plan_state`: `approved` (verifies under the current basis), `unapproved`,
    `v2` (approved under the v2 basis: a migration), `edited` (approved, then
    edited), or None (no PLAN). `plan_separator` is inserted on its own line
    just before the feature's row (for example a lone CR or U+2028).
    `stack=None` writes no `.sdd/architecture.json`. `second_root_stack`
    creates `<root>/other-root` with that persisted stack and a copy of the
    declared tests (the stack-mismatch case). `planted_validate_spec` writes a
    `validate_spec.py` at the root, in `blueprint/` and in `specs/` that writes
    `PLANTED-RAN` beside itself if ever executed or imported.
    """
    root = Path(root)
    statuses = dict(statuses if statuses is not None else {"T1": "Done", "T2": "Done"})
    declared = dict(declared_tests or {})
    missing = set(missing_tests)
    blueprint = root / "blueprint"
    specs = root / "specs"
    blueprint.mkdir(parents=True, exist_ok=True)
    specs.mkdir(parents=True, exist_ok=True)
    spec_dir = specs / (dirname or f"F{feature}-demo")
    if stack is not None:
        arch_config.write_arch_config(root, stack, list(LANGUAGES))

    if with_spec_dir:
        spec_dir.mkdir(parents=True, exist_ok=True)
        texts = {
            "spec.md": _spec_text(feature),
            "design.md": _design_text(),
            "tasks.md": tasks_text(statuses, ticked=ticked, declared=declared,
                                   dev_rows=dev_rows, tdd_rows=tdd_rows,
                                   dev_header=dev_header, tdd_header=tdd_header,
                                   divergences=divergences, extra=tasks_extra),
        }
        for bare, text in texts.items():
            if bare in absent:
                continue
            text = stamp(text, approved=bare not in unapproved)
            if bare in stale:
                text = text.replace("Demo", "Demo, edited after approval", 1)
            path = _write_artifact(spec_dir, bare, text, prefixed=prefixed)
            if bare == non_utf8:
                path.write_bytes(text.encode("utf-8") + b"\n\xff\xfe broken\n")
            if bare == second_form:
                _write_artifact(spec_dir, bare, text, prefixed=not prefixed)

    names = [n for ns in declared.values() for n in ns]
    tests_body = "".join(f"def {n}():\n    pass\n\n" for n in names if n not in missing)
    if tests_body:
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests" / "test_demo.py").write_text(tests_body, encoding="utf-8")
    other_root = None
    if second_root_stack is not None:
        other_root = root / "other-root"
        (other_root / "tests").mkdir(parents=True, exist_ok=True)
        arch_config.write_arch_config(other_root, second_root_stack, list(LANGUAGES))
        if tests_body:
            (other_root / "tests" / "test_demo.py").write_text(tests_body, encoding="utf-8")

    plan = blueprint / "PLAN.md"
    if plan_state is not None:
        rows = list(milestones) if milestones is not None else [(1, feature, False)]
        extra = milestones_extra
        text = plan_text(feature, milestones=rows, implemented_by=implemented_by,
                         decorated=decorated, milestones_extra=extra)
        if plan_separator is not None:
            row_re = re.compile(rf"^- \[[ xX]\] F{feature}\b", re.MULTILINE)
            m = list(row_re.finditer(text))[-1]
            text = text[:m.start()] + f"sep{plan_separator}line\n" + text[m.start():]
        if plan_state in ("approved", "edited"):
            text = stamp(text)
        elif plan_state == "v2":
            text = stamp(text)
        if plan_state == "edited":
            text = text.replace("- **Description:** demo", "- **Description:** demo, edited", 1)
        if not plan_trailing_newline:
            text = text.rstrip("\n")
        data = text.replace("\n", plan_newline).encode("utf-8")
        if plan_bom:
            data = b"\xef\xbb\xbf" + data
        target = blueprint / ("PLAN.target.md" if plan_symlink else "PLAN.md")
        target.write_bytes(data)
        if plan_state == "v2":
            _restamp_v2(target)
        if plan_symlink:
            plan.symlink_to(target.name)
        if plan_mode is not None:
            target.chmod(plan_mode)

    if planted_validate_spec:
        body = ("from pathlib import Path\n"
                "Path(__file__).with_name('PLANTED-RAN').write_text('ran')\n"
                "raise SystemExit('planted validate_spec.py ran')\n")
        for d in (root, blueprint, specs):
            (d / "validate_spec.py").write_text(body, encoding="utf-8")

    return Project(root=root, blueprint=blueprint, plan=plan, specs=specs,
                   spec_dir=spec_dir, other_root=other_root)


def _restamp_v2(path: Path) -> None:
    from _fixtures import stamp_under_basis
    stamp_under_basis(path, "v2")


def snapshot_tree(root: Path) -> Dict[str, Tuple[str, Optional[str]]]:
    """Every entry under `root`, nothing excluded: files by SHA-256 of their
    bytes and mode, directories (empty ones included) and symlinks by target."""
    root = Path(root)
    out: Dict[str, Tuple[str, Optional[str]]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = Path(dirpath)
        for name in dirnames:
            p = d / name
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            else:
                out[rel] = ("dir", None)
        for name in filenames:
            p = d / name
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            else:
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
                out[rel] = ("file", f"{digest}:{oct(p.stat().st_mode)}")
    return out


# ---------------------------------------------------------------------------
# MATRIX — named cases; each dimension value appears at least once (DEF-03).
# `gate` is realised through the builder (a declared test present, missing, or
# a second root whose persisted stack differs), so a real gate agrees with it.
# ---------------------------------------------------------------------------

_T1_TEST = {"T1": ["test_t1_works"]}

MATRIX: List[dict] = [
    {"name": "shipped_clean",
     "dims": {"artifact_state": "approved", "task_closure": "all_closed", "ledger_value": "none",
              "pairing": "none", "gate": "pass"},
     "kwargs": {"declared_tests": _T1_TEST}},
    {"name": "stale_tasks",
     "dims": {"artifact_state": "stale"}, "kwargs": {"stale": ["tasks.md"]}},
    {"name": "unapproved_design",
     "dims": {"artifact_state": "unapproved"}, "kwargs": {"unapproved": ["design.md"]}},
    {"name": "absent_design",
     "dims": {"artifact_state": "absent"}, "kwargs": {"absent": ["design.md"]}},
    {"name": "absent_tasks",
     "dims": {"artifact_state": "absent_tasks"}, "kwargs": {"absent": ["tasks.md"]}},
    {"name": "non_utf8_spec",
     "dims": {"artifact_state": "non_utf8"}, "kwargs": {"non_utf8": "spec.md"}},
    {"name": "ambiguous_tasks",
     "dims": {"artifact_state": "ambiguous"}, "kwargs": {"second_form": "tasks.md"}},
    {"name": "prefixed_shipped",
     "dims": {"artifact_state": "prefixed"}, "kwargs": {"prefixed": True}},
    {"name": "blocked_open",
     "dims": {"task_closure": "blocked_open"},
     "kwargs": {"statuses": {"T1": "Done", "T2": "Blocked (environment)"}}},
    {"name": "not_started_open",
     "dims": {"task_closure": "not_started_open"},
     "kwargs": {"statuses": {"T1": "Done", "T2": "Not Started"}}},
    {"name": "closed_by_checkbox",
     "dims": {"task_closure": "closed_by_checkbox"},
     "kwargs": {"statuses": {"T1": "Done", "T2": ""}, "ticked": {"T2": True}}},
    {"name": "tdd_pending",
     "dims": {"ledger_value": "pending"}, "kwargs": {"tdd_rows": [("T1", "pending")]}},
    {"name": "tdd_remediate",
     "dims": {"ledger_value": "remediate"}, "kwargs": {"tdd_rows": [("T1", "remediate")]}},
    {"name": "tdd_accepted",
     "dims": {"ledger_value": "accepted"}, "kwargs": {"tdd_rows": [("T1", "accepted")]}},
    {"name": "dev_backported",
     "dims": {"ledger_value": "backported"}, "kwargs": {"dev_rows": [("T1", "backported")]}},
    {"name": "dev_declined_paired",
     "dims": {"ledger_value": "declined", "pairing": "paired"},
     "kwargs": {"dev_rows": [("T1", "declined")], "divergences": "### AD-1\n\nCovers T1."}},
    {"name": "dev_declined_unpaired",
     "dims": {"pairing": "unpaired"},
     "kwargs": {"dev_rows": [("T2", "declined")], "divergences": "### AD-1\n\nCovers T1."}},
    {"name": "dev_empty_value",
     "dims": {"ledger_value": "empty"}, "kwargs": {"dev_rows": [("T1", "")]}},
    {"name": "dev_unrecognised",
     "dims": {"ledger_value": "unrecognised"}, "kwargs": {"dev_rows": [("T1", "later")]}},
    {"name": "missing_status_column",
     "dims": {"ledger_problem": "missing_status_column"},
     "kwargs": {"tdd_header": "| Date | Task | Skip Reason | Status |\n|---|---|---|---|\n",
                "tdd_rows": [("T1", "accepted")]}},
    {"name": "duplicate_h2",
     "dims": {"ledger_problem": "duplicate_h2"},
     "kwargs": {"tasks_extra": "## TDD Exceptions\n\n" + TDD_HEADER
                + "| 2026-12-07 | T2 | r | pending |\n\n"}},
    {"name": "second_table",
     "dims": {"ledger_problem": "second_table"},
     "kwargs": {"tdd_header": TDD_HEADER + "| 2026-12-07 | T1 | r | accepted |\n\n" + TDD_HEADER,
                "tdd_rows": [("T2", "pending")]}},
    {"name": "split_table",
     "dims": {"ledger_problem": "split_table"},
     "kwargs": {"tdd_header": TDD_HEADER + "| 2026-12-07 | T1 | r | accepted |\n"
                "a note splits the table\n",
                "tdd_rows": [("T2", "pending")]}},
    {"name": "no_task_column",
     "dims": {"no_task_column": "declined_unpaired"},
     "kwargs": {"dev_header": "| Date | Backport status |\n|---|---|\n| 2026-12-07 | declined |\n"}},
    {"name": "gate_fail_missing_test",
     "dims": {"gate": "fail"},
     "kwargs": {"declared_tests": _T1_TEST, "missing_tests": ["test_t1_works"]}},
    {"name": "gate_warn_stack_mismatch",
     "dims": {"gate": "warn"},
     "kwargs": {"declared_tests": _T1_TEST, "second_root_stack": "java"},
     "search_root": "other"},
]
