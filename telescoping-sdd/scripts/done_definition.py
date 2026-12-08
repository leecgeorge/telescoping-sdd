"""The Definition of Done, evaluated once (Set 15, design C1 and C2).

R2's four conditions for one spec directory, the ledger reader and the
declined-row pairing (AD5, AD6), the PLAN milestone-row lookup and its
one-byte, hash-neutral tick (AD11 to AD13), and the line formatters (AD15).
`--check-done`, `--mark-done` and PLAN validation's Done WARNs all call this
module, so they cannot disagree on a condition they all evaluate.

Imports only shared modules; the completion gate is injected as a
`GateRunner` (AD2), so this module never imports a skill script. Nothing in
`telescoping-sdd/scripts/` imports it; the project-blueprint skill's
`done_cli.py` is its only importer.
"""

from __future__ import annotations

import enum
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from blueprint_common import (
    _TABLE_DELIMITER,
    _TABLE_LINE,
    _TASK_ID_IN_CELL,
    ArtifactAmbiguityError,
    _normalise_cell,
    _split_row,
    is_shipped,
    read_file,
    resolve_artifact,
    section_body,
    task_closures,
    trim_trajectory_table,
)
from cfc_parser import iter_task_lines, mask_code
from spec_dirname import display_safe
from content_hash import (
    approval_hash_matches,
    compute_content_hash,
    has_approval,
    is_pure_basis_migration,
    read_stored_hash,
    verify_content_hash,
)

# AD15: the one source of the four condition labels. R1's doctrine section
# quotes them and a test asserts equality. None contains "shipped".
CONDITION_LABELS: Mapping[int, str] = {
    1: "Artifacts approved and tasks closed",
    2: "Completion gate passes",
    3: "Ledger rows resolved",
    4: "Declined deviations paired",
}

DEVIATIONS = "Implementation Deviations"
TDD_EXCEPTIONS = "TDD Exceptions"
ACCEPTED_DIVERGENCES = "Accepted Divergences"

# AD5: each ledger's status column, matched by header text after
# `_normalise_cell` and casefold, and the values it allows.
STATUS_COLUMN: Mapping[str, str] = {
    DEVIATIONS: "Backport status",
    TDD_EXCEPTIONS: "Resolution",
}
ALLOWED_VALUES: Mapping[str, Tuple[str, ...]] = {
    DEVIATIONS: ("backported", "declined"),
    TDD_EXCEPTIONS: ("accepted",),
}


# ---------------------------------------------------------------------------
# Data models (design § Data Models, DM1 to DM9)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ConditionResult:
    """DM1. One of R2's four conditions."""

    number: int
    status: str  # "PASS", "FAIL" or "NOT_EVALUATED"
    details: Tuple[str, ...] = ()
    remedy: Optional[str] = None


@dataclass(frozen=True)
class DoneInputs:
    """DM3. The inputs `evaluate_done` reads once (AD7)."""

    tasks_path: Optional[Path]
    tasks_content: Optional[str]
    tasks_problem: Optional[str]
    artifact_problems: Tuple[str, ...] = ()


@dataclass(frozen=True)
class DoneReport:
    """DM2. The four conditions for one spec directory."""

    spec_dir: Path
    conditions: Tuple[ConditionResult, ...]
    shipped_verdict: Optional[bool]
    inputs: DoneInputs


@dataclass(frozen=True)
class GateOutcome:
    """DM4. The completion gate's result, as condition 2 reads it."""

    verdict: str
    passed: bool
    fail_lines: Tuple[str, ...] = ()
    warn_lines: Tuple[str, ...] = ()


@dataclass(frozen=True)
class LedgerRow:
    """DM5. One data row of a ledger table."""

    ledger: str
    lineno: int
    task_id: Optional[str]
    value: str


@dataclass(frozen=True)
class LedgerReading:
    """DM6. A ledger section as `read_ledger` reads it."""

    rows: Tuple[LedgerRow, ...]
    problem: Optional[str] = None
    # False when the table has no `Task` column, so condition 4 can name a
    # declined row's missing id by its cause (DEF-01).
    has_task_column: bool = True


@dataclass(frozen=True)
class MilestoneRow:
    """DM7. A feature's row in PLAN's `## Milestones`."""

    feature: int
    ticked: bool
    block: int
    line_index: int


@dataclass(frozen=True)
class MilestoneLookup:
    """DM8. The selected milestone row for a feature, or why there is none."""

    row: Optional[MilestoneRow]
    problem: Optional[str] = None  # "no-section", "no-row" or "outside-neutral"
    heading: Optional[str] = None


class PlanHashState(str, enum.Enum):
    """DM9. The PLAN's approval-hash state (AD12); the last two refuse."""

    UNAPPROVED = "UNAPPROVED"
    VERIFIES = "VERIFIES"
    MIGRATION = "MIGRATION"
    EDITED = "EDITED"


_SECTION = "§ Marking a feature Done"

# DM1's one-line remedy per condition, worded as the design's Output contract
# states (spec R3: the remedy names the section; condition 1 names both
# regimes; 3 and 4 name the full re-stamp path and its panel re-review step).
_LEDGER_REMEDY = (
    "Remedy: resolve the rows in tasks.md; that edit takes the full re-stamp path with its "
    "upstream panel re-review step (spec-driven-dev/SKILL.md § Re-Approval After Edits), "
    f"after which condition 1 can pass ({_SECTION})."
)
REMEDIES: Mapping[int, str] = {
    1: ("Remedy: in flight, re-run the SDD loop for each artifact named (re-review before any "
        "re-stamp; never re-stamp to hide an edit) and close the open tasks; past the in-flight "
        "regime, follow spec-driven-dev/SKILL.md § In-flight vs shipped (an `## Accepted "
        f"Divergences` entry, with the fix in a new feature) ({_SECTION})."),
    2: ("Remedy: write each missing declared test or fix each FAIL above, then re-run "
        f"--check-done (project-blueprint/SKILL.md {_SECTION})."),
    3: _LEDGER_REMEDY,
    4: _LEDGER_REMEDY,
}

ARTIFACTS = ("spec.md", "design.md", "tasks.md")


# (spec_dir, search_root) -> GateOutcome. Injected by the caller (AD2).
GateRunner = Callable[[Path, Path], GateOutcome]
# I2: retired; numbering kept so existing references stay valid.


# ---------------------------------------------------------------------------
# I3 — the ledger reader (AD5)
# ---------------------------------------------------------------------------

def _masked(tasks_content: str) -> str:
    """AD5's masked text: fences and closed HTML comments blanked, inline code
    kept (a backticked id or value still reads), and an unclosed fence or
    comment masks nothing, so rows below it stay visible (fail closed)."""
    return mask_code(tasks_content, spans=False, html_comments=True, mask_unclosed=False)


def _heading_lines(masked: str, section: str) -> List[int]:
    """1-based lines of every exact H2 `## <section>` in `masked`, matched with
    `section_body`'s own anchor, newline included, so the two always agree
    (Decision Point: a ledger section's starting line)."""
    pat = re.compile(rf"^##[ \t]+{re.escape(section)}[ \t]*$\n", re.MULTILINE)
    return [masked.count("\n", 0, m.start()) + 1 for m in pat.finditer(masked)]


def read_ledger(tasks_content: str, ledger: str) -> LedgerReading:
    """I3. Read the `## <ledger>` table of `tasks.md` (AD5). Pure.

    Each row's value is its status cell normalised (emphasis, backticks and
    surrounding whitespace removed, inner whitespace collapsed) and
    casefolded; `""` when empty or when the row is shorter than its header
    (DEF-07). Judging values is condition 3's job. A section with no table, or
    a table with no data rows, has no rows. `problem` is set, failing closed,
    when the table lacks its status column (it wins over no data rows,
    DEF-02), or the masked text holds more than one exact H2 for the ledger,
    or the section holds more than one table (a second table, or one table
    split by a non-table line). A missing `Task` column is not a problem: its
    rows have no task id. Line numbers are `tasks.md`'s own.
    """
    masked = _masked(tasks_content)
    headings = _heading_lines(masked, ledger)
    if not headings:
        return LedgerReading(rows=())
    if len(headings) > 1:
        lines = ", ".join(str(n) for n in headings)
        return LedgerReading(
            rows=(),
            problem=f"more than one `## {ledger}` heading (lines {lines}); keep one",
        )
    body = section_body(masked, ledger) or ""
    first = headings[0] + 1  # 1-based line of the body's first line
    body_lines = body.split("\n")
    raw_lines = tasks_content.split("\n")

    # Maximal runs of table lines in the section body.
    runs: List[Tuple[int, int]] = []  # (start index, end index exclusive)
    k = 0
    while k < len(body_lines):
        if _TABLE_LINE.match(body_lines[k]):
            start = k
            while k < len(body_lines) and _TABLE_LINE.match(body_lines[k]):
                k += 1
            runs.append((start, k))
        else:
            k += 1
    if not runs:
        return LedgerReading(rows=())
    if len(runs) > 1:
        lines = ", ".join(str(first + s) for s, _e in runs)
        return LedgerReading(
            rows=(),
            problem=f"more than one table in `## {ledger}` (lines {lines}); keep one table",
        )
    start, end = runs[0]
    if not (start + 1 < end and _TABLE_DELIMITER.match(body_lines[start + 1])
            and "-" in body_lines[start + 1]):
        return LedgerReading(rows=())

    header = [_normalise_cell(c).casefold() for c in _split_row(raw_lines[first + start - 1])]
    status_title = STATUS_COLUMN[ledger]
    if status_title.casefold() not in header:
        return LedgerReading(
            rows=(),
            problem=(f"the `## {ledger}` table (line {first + start}) has no "
                     f"`{status_title}` column"),
        )
    status_col = header.index(status_title.casefold())
    task_col = header.index("task") if "task" in header else None

    rows: List[LedgerRow] = []
    for j in range(start + 2, end):
        lineno = first + j
        cells = _split_row(raw_lines[lineno - 1])
        value = _normalise_cell(cells[status_col]).casefold() if status_col < len(cells) else ""
        task_id: Optional[str] = None
        if task_col is not None and task_col < len(cells):
            m = _TASK_ID_IN_CELL.search(cells[task_col])
            task_id = m.group(0) if m else None
        rows.append(LedgerRow(ledger=ledger, lineno=lineno, task_id=task_id, value=value))
    return LedgerReading(rows=tuple(rows), has_task_column=task_col is not None)


# ---------------------------------------------------------------------------
# I4 — pairing declined rows with Accepted Divergences (AD6)
# ---------------------------------------------------------------------------

def _cites(body: str, task_id: str) -> bool:
    """True when `body` holds `task_id` as a whole token: not preceded by a
    letter, digit or underscore, and not followed by a digit. Loose on the
    right by design: `T1.2` and `T1-` cite `T1`; a range `T1-T3` cites only
    its endpoints."""
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(task_id)}(?!\d)", body) is not None


def unpaired_declines(tasks_content: str, deviations: LedgerReading) -> List[str]:
    """I4. Each `declined` Implementation Deviations row not cited in
    `## Accepted Divergences` (AD6), in row order: its task id, or for a row
    with none, "row at line N names no task id", with the missing-`Task`-column
    cause appended when the table has no such column (DEF-01). The section is
    read from AD5's masked text, so a citation in a closed comment or fence
    does not pair and one after an unclosed construct does. A reading with a
    `problem` yields nothing here; condition 4 reports the problem itself.
    Pure."""
    if deviations.problem is not None:
        return []
    body = section_body(_masked(tasks_content), ACCEPTED_DIVERGENCES) or ""
    unpaired: List[str] = []
    for row in deviations.rows:
        if row.value != "declined":
            continue
        if row.task_id is None:
            detail = f"row at line {row.lineno} names no task id"
            if not deviations.has_task_column:
                detail += f" (the {DEVIATIONS} table has no `Task` column)"
            unpaired.append(detail)
        elif not _cites(body, row.task_id):
            unpaired.append(row.task_id)
    return unpaired


# ---------------------------------------------------------------------------
# DM3 inputs and condition 1 (AD4, AD7)
# ---------------------------------------------------------------------------

def _read_artifact(spec_dir: Path, bare: str) -> Tuple[Optional[Path], Optional[str], Optional[str]]:
    """(path, content, problem) for one artifact. `problem` is a no-verdict
    cause: ambiguous (names every form), not UTF-8 or unreadable. An absent
    artifact has content None and no problem."""
    try:
        path = resolve_artifact(spec_dir, bare)
    except ArtifactAmbiguityError as exc:
        forms = ", ".join(display_safe(str(p)) for p in exc.conflicting_paths)
        return None, None, f"{bare} is ambiguous: {forms}; remove all but one"
    try:
        content = read_file(path)
    except UnicodeDecodeError:
        return path, None, f"{display_safe(str(path))}: not valid UTF-8"
    except OSError as exc:
        return path, None, f"{display_safe(str(path))}: unreadable ({type(exc).__name__})"
    return path, content, None


def _read_done_inputs(spec_dir: Path) -> DoneInputs:
    """DM3. Read the three artifacts once; never raises for a read problem."""
    problems: List[str] = []
    tasks_path: Optional[Path] = None
    tasks_content: Optional[str] = None
    tasks_problem: Optional[str] = None
    for bare in ARTIFACTS:
        path, content, problem = _read_artifact(spec_dir, bare)
        if problem is not None:
            problems.append(problem)
        if bare == "tasks.md":
            tasks_path, tasks_content, tasks_problem = path, content, problem
            if problem is None and content is None:
                tasks_problem = f"tasks.md is absent from {display_safe(str(spec_dir))}"
    return DoneInputs(tasks_path=tasks_path, tasks_content=tasks_content,
                      tasks_problem=tasks_problem, artifact_problems=tuple(problems))


def _breakdown(spec_dir: Path) -> List[str]:
    """AD4's diagnostic for a False verdict: each absent, unapproved or stale
    artifact, then each open task with its Status. Explains, never decides."""
    out: List[str] = []
    tasks_content: Optional[str] = None
    for bare in ARTIFACTS:
        path, content, problem = _read_artifact(spec_dir, bare)
        if problem is not None:
            out.append(problem)
            continue
        name = display_safe(path.name) if path is not None else bare
        if content is None:
            out.append(f"{name} is absent")
        elif not has_approval(content):
            out.append(f"{name} is not approved")
        elif not approval_hash_matches(content):
            out.append(f"{name} was edited after approval (its content hash no longer matches)")
        if bare == "tasks.md":
            tasks_content = content
    if tasks_content is not None:
        closures = task_closures(tasks_content)
        if closures:
            for c in closures:
                if not c.closed:
                    status = (display_safe(c.status.raw.strip())
                              if c.status is not None and not c.status.empty else "none")
                    out.append(f"{c.task_id} is open (Status: {status})")
        else:
            lines = iter_task_lines(tasks_content)
            if not lines:
                out.append("tasks.md has no task")
            for t in lines:
                if t.checked is not True:
                    out.append(f"task at line {t.lineno} is open (unticked)")
    return out


def _condition_1(spec_dir: Path, inputs: DoneInputs) -> Tuple[ConditionResult, Optional[bool]]:
    """Condition 1 and `shipped_verdict` (AD4). The verdict is `is_shipped`
    alone; a read problem is a no-verdict FAIL naming the files; a False
    verdict gets the breakdown."""
    if inputs.artifact_problems:
        return ConditionResult(1, "FAIL", inputs.artifact_problems, REMEDIES[1]), None
    try:
        verdict = is_shipped(spec_dir)
    except (ArtifactAmbiguityError, UnicodeDecodeError, OSError) as exc:
        return ConditionResult(1, "FAIL", (f"cannot read the artifacts: {type(exc).__name__}",),
                               REMEDIES[1]), None
    if verdict:
        return ConditionResult(1, "PASS"), True
    details = _breakdown(spec_dir) or ["is_shipped reports the condition unmet"]
    return ConditionResult(1, "FAIL", tuple(details), REMEDIES[1]), False


# ---------------------------------------------------------------------------
# I1 — evaluate_done
# ---------------------------------------------------------------------------

def _condition_2(spec_dir: Path, project_root: Path, inputs: DoneInputs,
                 gate_runner: Optional[GateRunner]) -> ConditionResult:
    """Condition 2 via the injected runner. NOT_EVALUATED with no runner (R6
    ticked rows); FAIL without calling it on a tasks.md problem (AD7), so a
    generic skip-PASS can never count. A runner exception propagates (I8)."""
    if gate_runner is None:
        return ConditionResult(2, "NOT_EVALUATED")
    if inputs.tasks_problem is not None:
        return ConditionResult(2, "FAIL", (inputs.tasks_problem,), REMEDIES[2])
    outcome = gate_runner(spec_dir, project_root)
    details = tuple(outcome.fail_lines) + tuple(outcome.warn_lines) + (outcome.verdict,)
    if outcome.passed:
        return ConditionResult(2, "PASS", details)
    return ConditionResult(2, "FAIL", details, REMEDIES[2])


def _condition_3(readings: Mapping[str, LedgerReading]) -> ConditionResult:
    """Every ledger row holds a value its ledger allows (AD5)."""
    details: List[str] = []
    for ledger, reading in readings.items():
        if reading.problem is not None:
            details.append(f"{ledger}: {reading.problem}")
            continue
        allowed = ALLOWED_VALUES[ledger]
        expected = " or ".join(allowed)
        for row in reading.rows:
            if row.value not in allowed:
                where = (f"`{row.task_id}` (line {row.lineno})" if row.task_id is not None
                         else f"row at line {row.lineno}")
                details.append(f'{ledger}, {where}: {STATUS_COLUMN[ledger]} is '
                               f'"{display_safe(row.value)}"; expected {expected}')
    if details:
        return ConditionResult(3, "FAIL", tuple(details), REMEDIES[3])
    return ConditionResult(3, "PASS")


def _condition_4(tasks_content: str, deviations: LedgerReading) -> ConditionResult:
    """Every declined Implementation Deviations row is paired (AD6); a
    Deviations problem fails with condition 3's detail."""
    if deviations.problem is not None:
        return ConditionResult(4, "FAIL", (f"{DEVIATIONS}: {deviations.problem}",), REMEDIES[4])
    details: List[str] = []
    tail = "expected an entry citing that task id (spec-driven-dev/references/hash-and-cascade.md)"
    for item in unpaired_declines(tasks_content, deviations):
        if item.startswith("row at line "):
            details.append(f"{item}; {tail}")
        else:
            details.append(f"`{item}` declined but no `## Accepted Divergences` entry cites "
                           f"`{item}`; {tail}")
    if details:
        return ConditionResult(4, "FAIL", tuple(details), REMEDIES[4])
    return ConditionResult(4, "PASS")


def evaluate_done(spec_dir: Path, project_root: Path, *,
                  gate_runner: Optional[GateRunner]) -> DoneReport:
    """I1. Read spec, design and tasks once; evaluate conditions 1, 3 and 4
    always, and condition 2 via `gate_runner(spec_dir, project_root)`, or
    NOT_EVALUATED when it is None. A tasks.md that is absent, ambiguous or not
    UTF-8 fails conditions 3 and 4, and 2 when a runner is given, with the
    same detail, and the runner is not called (AD7). Never raises for a read
    problem (AD4); an exception from `gate_runner` propagates (I8). Pure
    apart from file reads and the runner."""
    inputs = _read_done_inputs(spec_dir)
    c1, verdict = _condition_1(spec_dir, inputs)
    c2 = _condition_2(spec_dir, project_root, inputs, gate_runner)
    if inputs.tasks_problem is not None or inputs.tasks_content is None:
        problem = (inputs.tasks_problem
                   or f"tasks.md is absent from {display_safe(str(spec_dir))}",)
        c3 = ConditionResult(3, "FAIL", problem, REMEDIES[3])
        c4 = ConditionResult(4, "FAIL", problem, REMEDIES[4])
    else:
        readings = {DEVIATIONS: read_ledger(inputs.tasks_content, DEVIATIONS),
                    TDD_EXCEPTIONS: read_ledger(inputs.tasks_content, TDD_EXCEPTIONS)}
        c3 = _condition_3(readings)
        c4 = _condition_4(inputs.tasks_content, readings[DEVIATIONS])
    return DoneReport(spec_dir=spec_dir, conditions=(c1, c2, c3, c4),
                      shipped_verdict=verdict, inputs=inputs)


# ---------------------------------------------------------------------------
# I9 — line formatters (Output contract, AD15)
# ---------------------------------------------------------------------------

DETAIL_INDENT = " " * 9


def gate_line(status: str, name: str, detail: str) -> str:
    """DM4's `[<status>] <name> — <detail>`: the gate check's name and detail
    each pass through `display_safe` separately; the bracketed status and the
    ` — ` separator are added afterwards and never escaped (AD15)."""
    line = f"[{status}] {display_safe(name)}"
    return f"{line} — {display_safe(detail)}" if detail else line


def _failing(report: DoneReport) -> List[ConditionResult]:
    return [c for c in report.conditions if c.status != "PASS"]


def is_done(report: DoneReport) -> bool:
    """Done iff all four conditions are PASS (a NOT_EVALUATED one is not)."""
    return not _failing(report)


def _conditions_phrase(report: DoneReport) -> str:
    parts = [f"{c.number} ({CONDITION_LABELS[c.number]})" for c in _failing(report)]
    if len(parts) == 1:
        return f"condition {parts[0]}"
    return f"conditions {', '.join(parts[:-1])} and {parts[-1]}"


def format_report(feature: int, report: DoneReport) -> List[str]:
    """I9. The header, the four condition lines each followed by its indented
    details and remedy, then a blank line; `format_verdict` gives the final
    line. Details are printed as built: their file-derived parts were escaped
    where they were read (AD15), and condition 2's lines by `gate_line`."""
    shown = display_safe(f"{report.spec_dir.parent.name}/{report.spec_dir.name}/")
    lines = [f"Definition of Done for F{feature}: {shown}"]
    for c in report.conditions:
        status = "NOT EVALUATED" if c.status == "NOT_EVALUATED" else c.status
        lines.append(f"[{status}] {c.number}. {CONDITION_LABELS[c.number]}")
        lines.extend(f"{DETAIL_INDENT}{d}" for d in c.details)
        if c.remedy:
            lines.append(f"{DETAIL_INDENT}{c.remedy}")
    lines.append("")
    return lines


def format_verdict(feature: int, report: DoneReport, *, tick: Optional[str] = None) -> str:
    """I9. The final line for the report and the tick outcome: `tick` is
    None (`--check-done`), "ticked", "already" or "not-ticked". "ticked" is
    only possible when Done and "not-ticked" only when not; either the other
    way, or any other value, raises ValueError."""
    done = is_done(report)
    f = f"F{feature}"
    if tick is None:
        return f"{f} is Done." if done else f"{f} is not Done: {_conditions_phrase(report)} fail."
    if tick == "ticked" and done:
        return f"{f} is Done; its milestone row was ticked."
    if tick == "already":
        if done:
            return f"{f} is Done; its milestone row is already ticked."
        return (f"{f} is ticked but not Done: {_conditions_phrase(report)} fail; the row was left "
                "ticked (un-ticking is a by-hand edit, only for a feature marked Done in error).")
    if tick == "not-ticked" and not done:
        return f"{f} was not ticked: {_conditions_phrase(report)} fail."
    raise ValueError(f"format_verdict: tick={tick!r} with done={done} is not a reachable outcome")



# ---------------------------------------------------------------------------
# C2 — the milestone row (I5, AD11), its neutrality and the hash state (I6, AD12)
# ---------------------------------------------------------------------------

_MILESTONES = "Milestones"
_EXACT_MILESTONES = re.compile(r"^##[ \t]+Milestones[ \t]*$", re.MULTILINE)
_ANY_MILESTONES = re.compile(r"^##[ \t]+Milestones\b.*$", re.MULTILINE)
_BLOCK_HEADING = re.compile(r"^###[ \t]+Milestone[ \t]+(\d+)[ \t]*:")
# MILESTONE_FEATURE_ROW (`^- \[[ xX]\] F\d+\b`) with the box and digits captured.
_ROW = re.compile(r"^- \[([ xX])\] F(\d+)\b")


def decode_plan_bytes(raw: bytes) -> str:
    """The one decoder of a PLAN's raw bytes, as `read_file` reads: UTF-8
    with a BOM removed, then universal newlines (`\r\n` and a lone `\r`
    become `\n`; nothing else does)."""
    text = raw.decode("utf-8-sig")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _section_rows(lines: List[str], start: int) -> List[MilestoneRow]:
    """The feature rows of the H2 section whose heading is `lines[start]`,
    each with its block, up to the next `## ` heading. A row-shaped line in a
    fence or comment counts, as it does for the neutraliser (AD11)."""
    rows: List[MilestoneRow] = []
    block = 0
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.startswith("## "):
            break
        b = _BLOCK_HEADING.match(line)
        if b:
            block = int(b.group(1))
            continue
        m = _ROW.match(line)
        if m and m.group(2) == str(int(m.group(2))):
            rows.append(MilestoneRow(feature=int(m.group(2)), ticked=m.group(1) in "xX",
                                     block=block, line_index=i))
    return rows


def _select(rows: List[MilestoneRow]) -> Dict[int, MilestoneRow]:
    """Per feature: the highest block wins; ties go to the last row."""
    out: Dict[int, MilestoneRow] = {}
    for row in rows:
        cur = out.get(row.feature)
        if cur is None or row.block >= cur.block:
            out[row.feature] = row
    return out


def _exact_section_start(plan_text: str, lines: List[str]) -> Optional[int]:
    m = _EXACT_MILESTONES.search(plan_text)
    return None if m is None else plan_text.count("\n", 0, m.start())


def milestone_rows(plan_text: str) -> Dict[int, MilestoneRow]:
    """I5. The selected row per feature in the first exact `## Milestones`
    section; empty when there is none. `line_index` indexes the text split on
    `\n` only (never `splitlines`), the rule the byte tick relies on."""
    lines = plan_text.split("\n")
    start = _exact_section_start(plan_text, lines)
    return {} if start is None else _select(_section_rows(lines, start))


def find_milestone_row(plan_text: str, feature: int) -> MilestoneLookup:
    """I5, AD11. `F<feature>`'s row in the first exact `## Milestones`
    section (digits equal, so `F03` is not `F3`'s row). Otherwise: a row only
    under another `## Milestones…` heading is `outside-neutral` naming that
    heading; no exact section is `no-section`; else `no-row`."""
    lines = plan_text.split("\n")
    start = _exact_section_start(plan_text, lines)
    if start is not None:
        row = _select(_section_rows(lines, start)).get(feature)
        if row is not None:
            return MilestoneLookup(row=row)
    for m in _ANY_MILESTONES.finditer(plan_text):
        i = plan_text.count("\n", 0, m.start())
        if i == start:
            continue
        if any(r.feature == feature for r in _section_rows(lines, i)):
            return MilestoneLookup(row=None, problem="outside-neutral", heading=lines[i].rstrip())
    return MilestoneLookup(row=None, problem="no-section" if start is None else "no-row")


def ticked_plan_text(plan_text: str, row: MilestoneRow) -> str:
    """The in-memory ticked PLAN: the row's box set to `x`, nothing else
    changed. The one producer of that text: `tick_is_hash_neutral` and the
    byte tick's post-condition both compare against it."""
    lines = plan_text.split("\n")
    line = lines[row.line_index]
    if not _ROW.match(line):
        raise ValueError(f"line {row.line_index + 1} is not a milestone row")
    lines[row.line_index] = line[:3] + "x" + line[4:]
    return "\n".join(lines)


def tick_is_hash_neutral(plan_text: str, row: MilestoneRow) -> bool:
    """I6. The production hasher is the oracle: the content hash is the same
    before and after the in-memory tick."""
    return compute_content_hash(plan_text) == compute_content_hash(ticked_plan_text(plan_text, row))


def plan_hash_state(plan_text: str) -> PlanHashState:
    """I6, AD12. UNAPPROVED (box unticked or hash `pending`), VERIFIES under
    the current basis, else MIGRATION when the mismatch is a pure hash-basis
    migration, else EDITED (a malformed stored hash included: fails closed)."""
    stored = read_stored_hash(plan_text)
    if not has_approval(plan_text) or stored == "pending":
        return PlanHashState.UNAPPROVED
    if verify_content_hash(plan_text, stored):
        return PlanHashState.VERIFIES
    if is_pure_basis_migration(original_content=plan_text, stored_hash=stored,
                               content_trimmed=trim_trajectory_table(plan_text)):
        return PlanHashState.MIGRATION
    return PlanHashState.EDITED


# ---------------------------------------------------------------------------
# I7 — the one-byte tick and the atomic write (AD13)
# ---------------------------------------------------------------------------

_BOM = b"\xef\xbb\xbf"


class PlanWriteError(OSError):
    """I7. Every write failure I7 raises, always before `os.replace`
    completes, so the target is unchanged (exit 2). The message names the
    cause and ends with the remedy."""


class ConcurrentEditError(PlanWriteError):
    """I7. The PLAN's bytes changed since they were evaluated."""


class TickMismatchError(PlanWriteError):
    """I7. The PLAN's line separators defeat the one-byte tick."""


_TICK_MISMATCH_REMEDY = (
    "the file is unchanged. The PLAN's line separators prevent a one-byte tick: normalise "
    "them to LF or CRLF and re-run --mark-done (converting lone CRs is hash-neutral; replacing "
    "a VT, FF, U+2028 or U+0085 changes the content and is re-approved like any PLAN edit)."
)


def ticked_plan_bytes(raw: bytes, row: MilestoneRow, *, expected_text: str) -> bytes:
    """I7. `raw` with the row's checkbox byte changed from `b" "` to `b"x"`:
    the BOM removed, the bytes split on `b"\\n"` only, line `row.line_index`
    taken, and the byte after its first `[` changed; BOM, line endings and
    trailing newline kept. Post-condition: the result, decoded the way the
    PLAN was read, equals `expected_text` exactly, so a numbering drift (a
    lone CR) can never tick another row. Any failure is TickMismatchError;
    nothing is written."""
    bom = _BOM if raw.startswith(_BOM) else b""
    lines = raw[len(bom):].split(b"\n")
    i = row.line_index
    if i >= len(lines):
        raise TickMismatchError(f"line {i + 1} is past the PLAN's last line: {_TICK_MISMATCH_REMEDY}")
    bracket = lines[i].find(b"[")
    if bracket == -1 or lines[i][bracket + 1:bracket + 2] != b" ":
        raise TickMismatchError(f"line {i + 1} holds no unticked box: {_TICK_MISMATCH_REMEDY}")
    offset = len(bom) + sum(len(line) + 1 for line in lines[:i]) + bracket + 1
    out = raw[:offset] + b"x" + raw[offset + 1:]
    try:
        decoded = decode_plan_bytes(out)
    except UnicodeDecodeError:
        decoded = None
    if decoded != expected_text:
        raise TickMismatchError(f"the ticked bytes do not decode to the ticked PLAN: "
                                f"{_TICK_MISMATCH_REMEDY}")
    return out


def write_bytes_atomically(target: Path, data: bytes, *, expected_before: bytes) -> None:
    """I7. Write `data` over the PLAN at `target`, through a symlink to its
    resolved path. Re-reads the target first and raises ConcurrentEditError
    if it differs from `expected_before` (this narrows the window for a
    concurrent edit; it does not close it). A temp file is created
    exclusively in the target's directory, given the target's mode and
    `os.replace`d over it; it is removed on failure. Any other OSError raised
    before `os.replace` completes is re-raised as PlanWriteError chained to
    the cause (DEF-08: `strerror`, else `str(exc)`, else the class name,
    escaped); a PlanWriteError is never re-wrapped (DEF-09). Keeps content,
    mode and the symlink only."""
    resolved = Path(target).resolve()
    shown = display_safe(str(resolved))
    try:
        if resolved.read_bytes() != expected_before:
            raise ConcurrentEditError(
                f"{shown} changed since it was evaluated; the file is unchanged. "
                "Re-run --mark-done.")
        mode = stat.S_IMODE(resolved.stat().st_mode)
        fd, tmp = tempfile.mkstemp(dir=str(resolved.parent), prefix=f".{resolved.name}.",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, resolved)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except PlanWriteError:
        raise
    except OSError as exc:
        cause = exc.strerror or str(exc) or type(exc).__name__
        raise PlanWriteError(
            f"could not write {shown}: {display_safe(cause)}; the file is unchanged. "
            "Fix the named cause and re-run --mark-done.") from exc
