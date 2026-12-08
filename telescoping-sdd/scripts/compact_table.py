"""Interchange-shape validators and the condenser-table check for the panel loop.

Pure functions validate the *shape* of the two interchange payloads that the
panel loop passes between the orchestrator and its thin subagents:

  * ``validate_compact_table(text, *, phase)`` — the eight-column compact table
    that ``panel-condenser`` writes to a file in the findings scope.
  * ``validate_discrepancy_list(items)`` — the discrepancy list that
    ``consistency-reader`` returns.

Both return a list of violation strings (empty = valid) and never raise.

The check (``read_findings_file``, ``check_table``, ``compare_repair``,
``run_check`` and the ``main`` CLI) reads a pass's findings files, accounts for
every finding and declined ID in the condenser's table, and maps the outcome to
an exit code. It is read-only: it writes nothing but stdout and stderr. It makes
no fidelity judgment; whether a merge is one concern, and whether a row's
CONCERN matches its findings, stay the orchestrator's.

The disposition vocabulary and the ``→ <target>`` base-extraction split rule are
single-sourced from ``archive_pass`` via a one-way read-only import of
``is_known_disposition`` and ``disposition_base``. ``archive_pass`` never
imports this module.
"""

from __future__ import annotations

import sys

# Bytecode guard: run as a script, the check writes nothing — no __pycache__/
# entry for this module's import graph either. Imported in-process, the
# interpreter's setting is left alone. Kept above the sibling imports.
if __name__ == "__main__":
    sys.dont_write_bytecode = True

import argparse
import errno
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Literal, Optional, Sequence, Tuple

from approval_records import display_text
from archive_pass import disposition_base, is_known_disposition  # one-way single-source (C7/HIGH-1)

# DM2 headers — exactly and in this order (AD5).
COMPACT_TABLE_HEADERS = [
    "ROW",
    "ANCHOR-REFS",
    "SEVERITY",
    "SOURCE",
    "SCOPE",
    "CONCERN",
    "DISPOSITION-PROPOSAL",
    "FIX-INSTRUCTION",
]
_N_COLS = len(COMPACT_TABLE_HEADERS)

# Column indices (0-based).
_I_ANCHORS = 1
_I_SEVERITY = 2
_I_SOURCE = 3
_I_SCOPE = 4
_I_CONCERN = 5
_I_DISPOSITION = 6
_I_FIX = 7

# Phase-conditional SCOPE vocabulary ([detail] is Phase 3 only — DM2/MED-2).
_SCOPE_BY_PHASE = {
    1: set(),  # Phase 1: SCOPE must be ABSENT on every row.
    2: {"[contract]", "[upstream]"},
    3: {"[contract]", "[detail]", "[upstream]"},
}

# Newline-like characters forbidden inside the free-text cells (LOW-7).
_EMBEDDED_NEWLINES = ("\n", "\r", " ", " ")

# DM4 required fields.
_DISCREPANCY_FIELDS = ("checklist_item", "file", "quoted_span_or_line", "description")

# Split a markdown row on unescaped pipes (a literal `\|` is an escaped cell char).
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
_SEVERITY_TAG = re.compile(r"\[(HIGH|MED|LOW|REGRESSION)\]")
_SEPARATOR_ROW = re.compile(r"^\s*\|[\s:|-]+\|\s*$")


def _split_cells(line: str) -> List[str]:
    """Split a `| a | b |`-style row into its inner cells (raw, un-stripped)."""
    parts = _UNESCAPED_PIPE.split(line)
    # A well-formed row is bounded by pipes → leading/trailing empty fragments.
    if parts and parts[0].strip() == "":
        parts = parts[1:]
    if parts and parts[-1].strip() == "":
        parts = parts[:-1]
    return parts


ViolationClass = Literal["id", "table", "repair"]


@dataclass(frozen=True)
class Violation:
    cls: ViolationClass
    message: str  # display-safe, one physical line
    row: Optional[int] = None  # the data row it names, when it names one (sorting and floor classing)


@dataclass(frozen=True)
class TableRow:
    n: int  # 1-based data-row position (the ROW cell must equal it, C2)
    ids: Tuple[str, ...]  # ANCHOR-REFS tokens, stripped, in cell order
    severity: str  # raw SEVERITY cell, stripped
    core: Optional[str]  # "HIGH" | "MED" | "LOW" | "DECLINED" | None if malformed
    sources: Tuple[str, ...]  # SOURCE names, stripped, in cell order
    proposal: str  # DISPOSITION-PROPOSAL, stripped


@dataclass(frozen=True)
class _ParsedRow:
    """A data row that has eight cells and a trailing pipe: its TableRow plus
    every stripped cell, for the repair comparison."""

    row: TableRow
    cells: Tuple[str, ...]


@dataclass(frozen=True)
class _Grammar:
    violations: Tuple[Violation, ...]
    rows: Tuple[_ParsedRow, ...]  # well-formed rows only
    data_rows: int  # every data line, malformed ones included
    header_ok: bool


_REROUTE_RE = re.compile(r"^Sealed → \[DEF-[0-9]{2}\]$")
_ALTITUDE_PROPOSALS = ("Deferred → design.md", "Deferred → ARCHITECTURE.md")
MALFORMED_TOKEN = "<malformed token>"


def _cell(value: str) -> str:
    """A table cell, display-safe for a violation message."""
    return repr(display_text(value, max_len=80))


def _split_list(cell: str) -> Tuple[str, ...]:
    return tuple(t.strip() for t in cell.split(",")) if cell.strip() else ()


def _id_kind(token: str) -> Optional[str]:
    """"finding", "declined", or None for a malformed token (either form with a
    prefix that is one of the ten counts as well-formed)."""
    prefixes = FINDING_ID_PREFIXES.values()
    m = FINDING_ID_RE.match(token)
    if m and m.group(1) in prefixes:
        return "finding"
    m = DECLINED_ID_RE.match(token)
    if m and m.group(1) in prefixes:
        return "declined"
    return None


def _parse_severity(severity: str) -> Optional[str]:
    if severity == "[DECLINED]":
        return "DECLINED"
    found = _SEVERITY_TAG.findall(severity)
    core = [t for t in found if t in ("HIGH", "MED", "LOW")]
    leftover = _SEVERITY_TAG.sub("", severity).strip()
    if len(core) != 1 or leftover or found.count("REGRESSION") > 1:
        return None
    return core[0]


def _grammar_violations(text: str, *, phase: int) -> _Grammar:
    """C2's rules over one table, as classed DM6 records, plus the parsed rows.

    Pure, no I/O, never raises for a str input."""
    out: List[Violation] = []
    allowed_scope = _SCOPE_BY_PHASE.get(phase)
    if allowed_scope is None:
        return _Grammar((Violation("table", f"phase must be 1, 2, or 3 (got {phase!r})"),), (), 0, False)

    # Split on '\n' only (NOT splitlines(), which would also split on the very
    # U+2028/U+2029 we need to detect INSIDE a cell); strip a trailing '\r'
    # line-ending so only a mid-cell '\r' is flagged as embedded.
    table_lines = []
    for ln in text.split("\n"):
        body = ln[:-1] if ln.endswith("\r") else ln
        if body.strip().startswith("|"):
            table_lines.append(body)

    if len(table_lines) < 2:
        return _Grammar(
            (Violation("table", "no markdown table found (need a header row and a separator row)"),), (), 0, False
        )

    header_cells = [c.strip() for c in _split_cells(table_lines[0])]
    if header_cells != COMPACT_TABLE_HEADERS:
        shown = [display_text(c, max_len=40) for c in header_cells]
        return _Grammar(
            (Violation("table", f"headers must be exactly, in order: {COMPACT_TABLE_HEADERS} (got {shown})"),),
            (),
            0,
            False,
        )

    if not _SEPARATOR_ROW.match(table_lines[1]):
        out.append(Violation("table", "row 2 must be a markdown separator row (|---|---|...)"))
        data_lines = table_lines[1:]
    else:
        data_lines = table_lines[2:]

    rows: List[_ParsedRow] = []
    for n, line in enumerate(data_lines, start=1):
        first = len(out)
        _grammar_row(out, rows, n, line, phase=phase, allowed_scope=allowed_scope)
        out[first:] = [Violation(v.cls, v.message, n) for v in out[first:]]

    return _Grammar(tuple(out), tuple(rows), len(data_lines), True)


def _grammar_row(out: List[Violation], rows: List["_ParsedRow"], n: int, line: str, *, phase: int, allowed_scope: set) -> None:
    """C2's per-row rules: append violations to ``out`` and, for a row with
    eight cells and a trailing pipe, its parsed form to ``rows``."""
    # A well-formed data row is bounded by pipes. A missing trailing pipe
    # signals a row broken by an embedded newline in the final cell.
    if not line.strip().endswith("|"):
        out.append(
            Violation(
                "table",
                f"data row {n}: missing trailing '|' "
                "(malformed row — possible embedded newline in the final cell)",
            )
        )
        return
    raw_cells = _split_cells(line)
    if len(raw_cells) != _N_COLS:
        out.append(Violation("table", f"data row {n}: expected {_N_COLS} cells, got {len(raw_cells)}"))
        return
    cells = tuple(c.strip() for c in raw_cells)
    row_cell = cells[0]
    anchors = cells[_I_ANCHORS]
    severity = cells[_I_SEVERITY]
    source = cells[_I_SOURCE]
    scope = cells[_I_SCOPE]
    proposal = cells[_I_DISPOSITION]

    # ROW runs 1..n in order.
    if row_cell != str(n):
        out.append(Violation("table", f"data row {n}: ROW cell {_cell(row_cell)} must be {n}"))

    # SEVERITY: one core tag with an optional [REGRESSION], or exactly [DECLINED].
    core = _parse_severity(severity)
    if core is None:
        out.append(
            Violation(
                "table",
                f"data row {n}: SEVERITY {_cell(severity)} must be exactly one of "
                "[HIGH]/[MED]/[LOW] with an optional trailing [REGRESSION], or exactly [DECLINED]",
            )
        )
    declined_row = core == "DECLINED"

    # ANCHOR-REFS: non-empty on every row; each token an ID with a known prefix,
    # of the form the row's kind requires.
    ids = _split_list(anchors)
    if not ids:
        out.append(Violation("id", f"data row {n}: ANCHOR-REFS empty (required on every row)"))
    for token in ids:
        kind = _id_kind(token)
        if kind is None:
            out.append(Violation("id", f"data row {n}: ANCHOR-REFS cites {MALFORMED_TOKEN}"))
        elif core is not None and (kind == "declined") != declined_row:
            if declined_row:
                out.append(Violation("id", f"data row {n}: ANCHOR-REFS: declined row cites finding ID {token}"))
            else:
                out.append(Violation("id", f"data row {n}: ANCHOR-REFS: finding row cites declined ID {token}"))

    # SOURCE non-empty on every row (R10), whatever the row's severity.
    if not source:
        out.append(Violation("id", f"data row {n}: SOURCE empty (required on every row)"))

    # DISPOSITION-PROPOSAL: empty, a reroute, or on phase 1 the altitude route.
    if proposal:
        if declined_row:
            out.append(Violation("table", f"data row {n}: DISPOSITION-PROPOSAL must be empty on a [DECLINED] row"))
        elif not is_known_disposition(proposal):
            out.append(
                Violation("table", f"data row {n}: DISPOSITION-PROPOSAL {_cell(proposal)} base is out-of-vocabulary")
            )
        elif not (_REROUTE_RE.match(proposal) or (phase == 1 and proposal in _ALTITUDE_PROPOSALS)):
            out.append(
                Violation("table", f"data row {n}: DISPOSITION-PROPOSAL {_cell(proposal)} is not an allowed proposal")
            )

    # SCOPE phase rule (unchanged), and empty on a declined row.
    if declined_row:
        if scope:
            out.append(Violation("table", f"data row {n}: SCOPE must be empty on a [DECLINED] row"))
    elif phase == 1:
        if scope:
            out.append(Violation("table", f"data row {n}: SCOPE {_cell(scope)} must be ABSENT in Phase 1"))
    elif core == "HIGH" and not scope:
        out.append(Violation("table", f"data row {n}: SCOPE required on a Phase {phase} HIGH row"))
    elif scope and scope not in allowed_scope:
        out.append(
            Violation("table", f"data row {n}: SCOPE {_cell(scope)} not in {sorted(allowed_scope)} for Phase {phase}")
        )

    # No embedded newline in the free-text cells. A row-terminating '\r' is
    # already stripped, so any '\r' surviving in a cell is embedded.
    for label, value in (("CONCERN", raw_cells[_I_CONCERN]), ("FIX-INSTRUCTION", raw_cells[_I_FIX])):
        if any(ch in value for ch in _EMBEDDED_NEWLINES):
            out.append(
                Violation("table", f"data row {n}: {label} contains an embedded newline (\\n/\\r/U+2028/U+2029)")
            )

    rows.append(
        _ParsedRow(
            TableRow(n, ids, severity, core, _split_list(source), proposal),
            cells,
        )
    )


def validate_compact_table(text: str, *, phase: int) -> List[str]:
    """Grammar violations for one compact table (empty = valid).

    ``phase`` (1/2/3) is REQUIRED — the SCOPE and proposal rules are
    phase-conditional. Pure, no I/O, never raises.
    """
    return [v.message for v in _grammar_violations(text, phase=phase).violations]


def _is_nonempty_single_line_str(value: object) -> bool:
    return (
        isinstance(value, str)
        and value.strip() != ""
        and not any(ch in value for ch in _EMBEDDED_NEWLINES)
    )


def validate_discrepancy_list(items: List[dict]) -> List[str]:
    """Return DM4 schema violations for a discrepancy list (empty = valid).

    Pure, stdlib-only, no I/O. Each item must carry all four fields, each a
    non-empty single-line string. An empty list ``[]`` is valid (a
    no-discrepancies return, distinct from the dispatch-layer ``"clean"``
    sentinel, which this validator never sees). Never raises.
    """
    violations: List[str] = []
    if not isinstance(items, list):
        return [f"discrepancy list must be a list (got {type(items).__name__})"]
    for n, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            violations.append(f"item {n}: must be an object")
            continue
        for field in _DISCREPANCY_FIELDS:
            if field not in item:
                violations.append(f"item {n}: missing required field {field!r}")
            elif not _is_nonempty_single_line_str(item[field]):
                violations.append(
                    f"item {n}: field {field!r} must be a non-empty single-line string"
                )
    return violations


# ---------------------------------------------------------------------------
# C1: findings-file reader and ID grammar
# ---------------------------------------------------------------------------

# The ten panelist-to-prefix pairs (AD3). Keys equal the union of
# archive_pass.CANONICAL_ROSTERS; the doctrine and each persona state the same pairs.
FINDING_ID_PREFIXES: Dict[str, str] = {
    "architect": "arch", "critic": "crit", "delivery-manager": "dm",
    "devils-advocate": "da", "ops-reviewer": "ops", "pragmatist": "prag",
    "security-reviewer": "sec", "simplifier": "simp",
    "testability-reviewer": "tr", "user-advocate": "ua",
}

FINDINGS_SECTION = "## Machine findings"
DECLINED_SECTION = "## Declined (strict-bar)"
FINDING_LINE_RE = re.compile(r"^- \[(HIGH|MED|LOW)\](?: \[REGRESSION\])? \{([^{}]*)\} (\S.*)$")
DECLINED_LINE_RE = re.compile(r"^- \{([^{}]*)\} (\S.*)$")
FINDING_ID_RE = re.compile(r"^([a-z]{2,4})-(0[1-9]|[1-9][0-9])$")
DECLINED_ID_RE = re.compile(r"^([a-z]{2,4})-D(0[1-9]|[1-9][0-9])$")
FINDINGS_NAME_RE = re.compile(  # used with fullmatch on the basename
    r"(?P<stem>.+)-p[0-9]+-(?P<panelist>" + "|".join(map(re.escape, FINDING_ID_PREFIXES)) + r")\.md"
)

MAX_INPUT_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str  # "HIGH" | "MED" | "LOW"
    line_no: int


@dataclass(frozen=True)
class DeclinedCandidate:
    id: str
    line_no: int


@dataclass(frozen=True)
class FindingsFile:
    path: Path  # as given on the command line
    panelist: str  # one of FINDING_ID_PREFIXES' keys
    findings: Tuple[Finding, ...]
    declined: Tuple[DeclinedCandidate, ...]
    has_declined_section: bool


@dataclass(frozen=True)
class InputDefect:
    kind: Literal["findings", "table", "internal"]
    path: str  # display-safe
    line_no: Optional[int]  # None for a whole-file defect
    reason: str  # one line


def panelist_for_path(path: Path) -> Optional[str]:
    """The panelist a findings file's basename names when it fullmatches
    FINDINGS_NAME_RE (<stem>-p<N>-<panelist>.md), else None. Pure."""
    m = FINDINGS_NAME_RE.fullmatch(Path(path).name)
    return m.group("panelist") if m else None


def _read_bounded(path: Path) -> Tuple[Optional[str], Optional[str]]:
    """(text, None) or (None, reason). Refuses a symlink and anything that is
    not a regular file without reading it; reads at most MAX_INPUT_BYTES plus
    one byte; decodes UTF-8 with a leading BOM dropped. Never raises."""
    try:
        try:
            if stat.S_ISLNK(os.lstat(path).st_mode):
                return None, "a symlink"
        except FileNotFoundError:
            return None, "not found"
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            return None, "not found"
        except IsADirectoryError:
            return None, "not a regular file"
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None, "a symlink"
            return None, f"unreadable ({type(exc).__name__})"
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None, "not a regular file"
            chunks = []
            total = 0
            while total <= MAX_INPUT_BYTES:
                chunk = os.read(fd, MAX_INPUT_BYTES + 1 - total)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            if total > MAX_INPUT_BYTES:
                return None, "over the 5 MiB cap"
        finally:
            os.close(fd)
        try:
            text = b"".join(chunks).decode("utf-8")
        except UnicodeDecodeError:
            return None, "not UTF-8"
        if text.startswith("﻿"):
            text = text[1:]
        return text, None
    except OSError as exc:
        return None, f"unreadable ({type(exc).__name__})"


def _lines(text: str) -> List[str]:
    return [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]


def read_findings_file(path: Path, *, strict_bar: bool) -> Tuple[Optional[FindingsFile], List[InputDefect]]:
    """Parse one findings file (I1).

    Returns (file, []) when the file is usable and carries no defect, else
    (None, defects) naming every defect found in it. Never raises.
    """
    shown = display_text(str(path))
    defects: List[InputDefect] = []

    def defect(reason: str, line_no: Optional[int] = None) -> None:
        defects.append(InputDefect("findings", shown, line_no, reason))

    panelist = panelist_for_path(path)
    if panelist is None:
        defect("file name names no panelist (expected <stem>-p<N>-<panelist>.md, <panelist> one of the ten)")
    text, reason = _read_bounded(Path(path))
    if text is None:
        defect(reason or "unreadable")
        return None, defects

    prefix = FINDING_ID_PREFIXES.get(panelist) if panelist else None
    findings: List[Finding] = []
    declined: List[DeclinedCandidate] = []
    seen_ids: Dict[str, int] = {}
    heading_count = {FINDINGS_SECTION: 0, DECLINED_SECTION: 0}
    section: Optional[str] = None

    def check_id(ident: str, line_no: int, *, declined_form: bool) -> bool:
        own_re, other_re = (DECLINED_ID_RE, FINDING_ID_RE) if declined_form else (FINDING_ID_RE, DECLINED_ID_RE)
        m = own_re.match(ident)
        if m is None:
            if other_re.match(ident):
                where = "## Declined (strict-bar)" if declined_form else "## Machine findings"
                defect(f"ID in the wrong form for {where}", line_no)
            else:
                defect("malformed ID", line_no)
            return False
        if prefix is not None and m.group(1) != prefix:
            defect(f"ID outside the file's prefix '{prefix}'", line_no)
            return False
        if ident in seen_ids:
            defect(f"ID repeated (first on line {seen_ids[ident]})", line_no)
            return False
        seen_ids[ident] = line_no
        return True

    for line_no, line in enumerate(_lines(text), start=1):
        if line in heading_count:
            heading_count[line] += 1
            if heading_count[line] > 1:
                defect(f"heading '{line}' appears twice", line_no)
            section = line
            continue
        if line.startswith("## "):
            section = None
            continue
        if section is None or not line.startswith("- "):
            continue
        if section == FINDINGS_SECTION:
            m = FINDING_LINE_RE.match(line)
            if m is None:
                defect(
                    "finding line does not parse (severity tag, then {<prefix>-<NN>}, then text): "
                    + display_text(line, max_len=80),
                    line_no,
                )
                continue
            if check_id(m.group(2), line_no, declined_form=False):
                findings.append(Finding(m.group(2), m.group(1), line_no))
        else:
            m = DECLINED_LINE_RE.match(line)
            if m is None:
                defect(
                    "declined line does not parse ({<prefix>-D<NN>}, then text): " + display_text(line, max_len=80),
                    line_no,
                )
                continue
            if check_id(m.group(1), line_no, declined_form=True):
                declined.append(DeclinedCandidate(m.group(1), line_no))

    if heading_count[FINDINGS_SECTION] == 0:
        defect("no '## Machine findings' section")
    has_declined = heading_count[DECLINED_SECTION] > 0
    if strict_bar and not has_declined:
        defect("no '## Declined (strict-bar)' section on a strict-bar pass")

    if defects:
        return None, defects
    assert panelist is not None
    return FindingsFile(Path(path), panelist, tuple(findings), tuple(declined), has_declined), []


# ---------------------------------------------------------------------------
# C3: the table check
# ---------------------------------------------------------------------------

_RANK = {"LOW": 1, "MED": 2, "HIGH": 3}
_PANELIST_BY_PREFIX = {v: k for k, v in FINDING_ID_PREFIXES.items()}


def _echo_id(token: str) -> str:
    """DM6's echo rule for an ID token."""
    return token if _id_kind(token) is not None else MALFORMED_TOKEN


def _echo_panelist(name: str) -> str:
    """DM6's echo rule for a SOURCE token."""
    return name if name in FINDING_ID_PREFIXES else MALFORMED_TOKEN


def _owner(token: str) -> Optional[str]:
    """The panelist a well-formed ID's prefix names."""
    m = FINDING_ID_RE.match(token) or DECLINED_ID_RE.match(token)
    return _PANELIST_BY_PREFIX.get(m.group(1)) if m else None


def _rows_text(rows: Sequence[int]) -> str:
    return ", ".join(str(r) for r in rows)


def check_table(
    text: str,
    files: Sequence[FindingsFile],
    *,
    phase: int,
    expect_rows: Optional[int] = None,
) -> Tuple[List[Violation], List[str], int]:
    """Grammar plus accounting for a table against defect-free files (I4).

    Returns (violations, notes, data_row_count). Applies every C2 rule, the
    DM6 id rules, the SOURCE rule, the severity floor and, when given,
    expect_rows. Carries no table token except under DM6's echo rule. Pure,
    never raises for well-typed input.
    """
    g = _grammar_violations(text, phase=phase)
    if not g.header_ok:
        return list(g.violations), [], 0

    out: List[Violation] = list(g.violations)
    notes: List[str] = []

    # Every ID the findings set holds: id -> (severity or None for declined, path).
    known: Dict[str, Tuple[Optional[str], Path]] = {}
    for f in files:
        for fd in f.findings:
            known[fd.id] = (fd.severity, f.path)
        for dc in f.declined:
            known[dc.id] = (None, f.path)

    citing: Dict[str, List[int]] = {}
    for pr in g.rows:
        r = pr.row
        for token in r.ids:
            if _id_kind(token) is None:
                continue  # the grammar already reported it as a malformed token
            citing.setdefault(token, []).append(r.n)
            if token not in known:
                out.append(Violation("id", f"row {r.n} cites {token}, which no findings file holds", r.n))

        # SOURCE: every panelist owning a cited ID, each named once, and no other.
        if r.sources:
            owners = {o for o in (_owner(t) for t in r.ids if _id_kind(t) is not None) if o}
            seen: set = set()
            for name in r.sources:
                shown = _echo_panelist(name)
                if name in seen:
                    out.append(Violation("id", f"row {r.n}: SOURCE names {shown} twice", r.n))
                    continue
                seen.add(name)
                if name not in owners:
                    out.append(Violation("id", f"row {r.n}: SOURCE names {shown}, whose IDs the row does not cite", r.n))
            for owner in sorted(owners - seen):
                out.append(Violation("id", f"row {r.n}: SOURCE omits {owner}, whose IDs the row cites", r.n))

    # Each ID in exactly one row, once. A duplicated ID is attached to every row citing it.
    for ident in sorted(known):
        if not citing.get(ident):
            path = display_text(str(known[ident][1]))
            out.append(Violation("id", f"id {ident} ({path}) is cited by no row"))
    for ident, rows_citing in sorted(citing.items()):
        if len(rows_citing) < 2:
            continue
        unique = sorted(set(rows_citing))
        if len(unique) == 1:
            message = f"id {ident} is cited twice in row {unique[0]}"
        else:
            message = f"id {ident} is cited by rows {_rows_text(unique)}"
        for n in unique:
            out.append(Violation("id", message, n))

    # The severity floor, on every non-declined row; classed by the row's id errors.
    id_error_rows = {v.row for v in out if v.cls == "id" and v.row is not None}
    for pr in g.rows:
        r = pr.row
        if r.core not in _RANK:
            continue
        cited = [(t, known[t][0]) for t in r.ids if t in known and known[t][0] is not None]
        if not cited:
            continue
        top = max(_RANK[sev] for _, sev in cited)
        top_ids = [t for t, sev in cited if _RANK[sev] == top]
        top_sev = next(sev for _, sev in cited if _RANK[sev] == top)
        if _RANK[r.core] < top:
            if r.n in id_error_rows:
                out.append(
                    Violation(
                        "id",
                        f"row {r.n}: SEVERITY [{r.core}] is below a cited [{top_sev}] finding "
                        f"({', '.join(top_ids)}), on a row with an ID error",
                        r.n,
                    )
                )
            else:
                out.append(
                    Violation(
                        "table",
                        f"row {r.n}: SEVERITY [{r.core}] is below a cited [{top_sev}] finding ({', '.join(top_ids)})",
                        r.n,
                    )
                )
        elif _RANK[r.core] > top:
            notes.append(f"row {r.n}: SEVERITY [{r.core}] is above every finding it cites (highest [{top_sev}])")

    if expect_rows is not None and expect_rows != g.data_rows:
        out.append(
            Violation("table", f"the condenser reported {expect_rows} data rows but the table has {g.data_rows}")
        )

    return out, notes, g.data_rows


@dataclass(frozen=True)
class RepairTouch:
    rows: Tuple[int, ...]  # repaired rows whose ANCHOR-REFS or SOURCE differ from their failed row, and every merge survivor
    merged: Tuple[Tuple[int, int], ...]  # (dropped failed row, survivor's repaired row), one per MERGED: line


def _non_id_key(cells: Tuple[str, ...]) -> Tuple[str, ...]:
    """The cells a repair may not change: SEVERITY, SCOPE, CONCERN, proposal, FIX."""
    return (cells[_I_SEVERITY], cells[_I_SCOPE], cells[_I_CONCERN], cells[_I_DISPOSITION], cells[_I_FIX])


def _merge_key(cells: Tuple[str, ...]) -> Tuple[str, str]:
    return (cells[_I_SEVERITY], cells[_I_SCOPE])


def compare_repair(failed_text: str, repaired_text: str) -> Tuple[List[Violation], Optional[RepairTouch]]:
    """Repair-class violations of a repaired table against the failed one,
    under AD8's merge rule (I4). Pure, never raises for str input.

    Returns ([], None) without comparing when either table's headers do not
    parse. Cells are compared stripped. A repaired row with a wrong cell count
    or no trailing pipe is check_table's grammar violation and is not aligned.
    """
    failed = _grammar_violations(failed_text, phase=3)
    repaired = _grammar_violations(repaired_text, phase=3)
    if not failed.header_ok or not repaired.header_ok:
        return [], None

    out: List[Violation] = []
    f_rows = [pr.cells for pr in failed.rows]
    f_nums = [pr.row.n for pr in failed.rows]
    match: Dict[int, int] = {}  # failed index -> repaired row number
    touched: set = set()

    # 1. Alignment: each repaired row, in order, to the earliest unmatched later failed row.
    nxt = 0
    for pr in repaired.rows:
        key = _non_id_key(pr.cells)
        k = next((i for i in range(nxt, len(f_rows)) if _non_id_key(f_rows[i]) == key), None)
        if k is None:
            out.append(Violation("repair", f"row {pr.row.n} matches no failed-table row on its non-ID cells", pr.row.n))
            continue
        match[k] = pr.row.n
        nxt = k + 1
        if (pr.cells[_I_ANCHORS], pr.cells[_I_SOURCE]) != (f_rows[k][_I_ANCHORS], f_rows[k][_I_SOURCE]):
            touched.add(pr.row.n)

    # 2. Merges: each unmatched failed row joins the nearest earlier surviving row
    # with equal SEVERITY and SCOPE, so a chain resolves to its first row.
    merged: List[Tuple[int, int]] = []
    for i, cells in enumerate(f_rows):
        if i in match:
            continue
        survivor = next(
            (match[j] for j in range(i - 1, -1, -1) if j in match and _merge_key(f_rows[j]) == _merge_key(cells)),
            None,
        )
        if survivor is None:
            out.append(
                Violation(
                    "repair",
                    f"failed row {f_nums[i]} is dropped but no earlier surviving row has its SEVERITY and SCOPE",
                )
            )
            continue
        merged.append((f_nums[i], survivor))
        touched.add(survivor)

    return out, RepairTouch(tuple(sorted(touched)), tuple(merged))


# ---------------------------------------------------------------------------
# C3: run_check, the report and its exit code
# ---------------------------------------------------------------------------

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2  # argparse's own code; not raised by this module
EXIT_INPUT_DEFECT = 3
EXIT_FAIL_REPAIRABLE = 4

_UNCITED_SUFFIX = "is cited by no row"


def _is_uncited(v: Violation) -> bool:
    return v.cls == "id" and v.message.endswith(_UNCITED_SUFFIX)


def _unique(violations: Sequence[Violation]) -> List[Violation]:
    """One record per distinct message: a duplicated ID is attached to every
    row citing it, but its report line is printed once."""
    seen: Dict[str, Violation] = {}
    for v in violations:
        if v.message not in seen or (seen[v.message].row or 0) > (v.row or 0):
            seen[v.message] = v
    return list(seen.values())


@dataclass(frozen=True)
class CheckReport:
    mode: Literal["table", "findings"]
    files: Tuple[FindingsFile, ...]
    defects: Tuple[InputDefect, ...]
    violations: Tuple[Violation, ...]
    notes: Tuple[str, ...]
    rows: Optional[int]  # data-row count; None when no table was read
    touched: Optional[RepairTouch]  # set only on a --repair-of run whose comparison ran

    @property
    def exit_code(self) -> int:
        if self.defects:
            return EXIT_INPUT_DEFECT
        if not self.violations:
            return EXIT_PASS
        if any(v.cls in ("table", "repair") for v in self.violations):
            return EXIT_FAIL
        if any(not _is_uncited(v) for v in self.violations):
            return EXIT_FAIL_REPAIRABLE
        return EXIT_FAIL  # uncited IDs only: a repair adds no row


def _read_table_input(path: Path) -> Tuple[Optional[str], Optional[InputDefect]]:
    text, reason = _read_bounded(Path(path))
    if text is None:
        return None, InputDefect("table", display_text(str(path)), None, reason or "unreadable")
    return text, None


def run_check(
    table_path: Optional[Path],
    findings_paths: Sequence[Path],
    *,
    phase: int,
    strict_bar: bool,
    expect_rows: Optional[int],
    repair_of: Optional[Path] = None,
) -> CheckReport:
    """Read every input and check (I5). table_path None is --check-findings;
    repair_of is the failed table on a repair run. Never raises."""
    mode: Literal["table", "findings"] = "findings" if table_path is None else "table"
    files: List[FindingsFile] = []
    try:
        defects: List[InputDefect] = []
        owner_path: Dict[str, Path] = {}
        for path in findings_paths:
            f, file_defects = read_findings_file(Path(path), strict_bar=strict_bar)
            defects.extend(file_defects)
            panelist = panelist_for_path(Path(path))
            if panelist is not None and panelist in owner_path:
                defects.append(
                    InputDefect(
                        "findings",
                        display_text(str(path)),
                        None,
                        f"a second findings file for {panelist} (first: {display_text(str(owner_path[panelist]))})",
                    )
                )
                continue
            if panelist is not None:
                owner_path[panelist] = Path(path)
            if f is not None:
                files.append(f)

        table_text = failed_text = None
        if table_path is not None:
            table_text, d = _read_table_input(table_path)
            if d:
                defects.append(d)
            if repair_of is not None:
                failed_text, d = _read_table_input(repair_of)
                if d:
                    defects.append(d)
                elif not _grammar_violations(failed_text, phase=phase).header_ok:
                    defects.append(
                        InputDefect("table", display_text(str(repair_of)), None, "failed table's headers do not parse")
                    )

        if defects:
            return CheckReport(mode, tuple(files), tuple(defects), (), (), None, None)
        if table_text is None:
            return CheckReport(mode, tuple(files), (), (), (), None, None)

        violations, notes, rows = check_table(table_text, files, phase=phase, expect_rows=expect_rows)
        touched: Optional[RepairTouch] = None
        if failed_text is not None:
            repair_violations, touched = compare_repair(failed_text, table_text)
            violations = violations + repair_violations
        return CheckReport(mode, tuple(files), (), tuple(violations), tuple(notes), rows, touched)
    except Exception as exc:  # noqa: BLE001 — the check never raises
        where = table_path if table_path is not None else (findings_paths[0] if findings_paths else Path("-"))
        defect = InputDefect("internal", display_text(str(where)), None, f"internal error ({type(exc).__name__})")
        return CheckReport(mode, tuple(files), (defect,), (), (), None, None)


_PREFIX_BY_CLASS = {"id": "ID-VIOLATION", "table": "TABLE-VIOLATION", "repair": "REPAIR-VIOLATION"}


def format_report(report: CheckReport) -> List[str]:
    """DM7 lines in DM7 order, every path and reason through display_text,
    table tokens only under DM6's echo rule (the messages already obey it)."""
    lines: List[str] = []
    for f in sorted(report.files, key=lambda f: str(f.path)):
        highs = [fd.id for fd in f.findings if fd.severity == "HIGH"]
        med = sum(1 for fd in f.findings if fd.severity == "MED")
        low = sum(1 for fd in f.findings if fd.severity == "LOW")
        lines.append(
            f"FILE: {display_text(str(f.path))} panelist={f.panelist} "
            f"high={','.join(highs) if highs else 'none'} med={med} low={low} declined={len(f.declined)}"
        )

    def defect_line(prefix: str, d: InputDefect) -> str:
        where = d.path if d.line_no is None else f"{d.path}:{d.line_no}"
        return f"{prefix}: {where}: {display_text(d.reason)}"

    key = lambda d: (d.path, d.line_no or 0, d.reason)  # noqa: E731
    for d in sorted((d for d in report.defects if d.kind == "findings"), key=key):
        lines.append(defect_line("FINDINGS-DEFECT", d))
    for d in sorted((d for d in report.defects if d.kind != "findings"), key=key):
        lines.append(defect_line("INPUT-DEFECT", d))

    unique = _unique(report.violations)
    for cls in ("id", "table", "repair"):
        for v in sorted((v for v in unique if v.cls == cls), key=lambda v: (v.row or 0, v.message)):
            lines.append(f"{_PREFIX_BY_CLASS[cls]}: {display_text(v.message)}")
    for note in report.notes:
        lines.append(f"NOTE: {display_text(note)}")
    if report.touched is not None:
        for dropped, survivor in report.touched.merged:
            lines.append(f"MERGED: failed row {dropped} into row {survivor}")
        rows = ",".join(str(r) for r in report.touched.rows) or "none"
        lines.append(f"TOUCHED: rows={rows}")

    code = report.exit_code
    counts = {cls: sum(1 for v in unique if v.cls == cls) for cls in ("id", "table", "repair")}
    if code == EXIT_INPUT_DEFECT:
        lines.append(f"CHECK: INPUT-DEFECT defects={len(report.defects)}; no table verdict")
    elif code == EXIT_PASS:
        findings = sum(len(f.findings) for f in report.files)
        declined = sum(len(f.declined) for f in report.files)
        if report.mode == "findings":
            lines.append(f"CHECK: FINDINGS-OK files={len(report.files)} findings={findings} declined={declined}")
        else:
            lines.append(f"CHECK: PASS rows={report.rows} findings={findings} declined={declined}")
    elif code == EXIT_FAIL_REPAIRABLE:
        lines.append(f"CHECK: FAIL-REPAIRABLE id-violations={counts['id']}")
    else:
        lines.append(
            f"CHECK: FAIL id-violations={counts['id']} table-violations={counts['table']} "
            f"repair-violations={counts['repair']}"
        )
    return lines


# ---------------------------------------------------------------------------
# C3: the CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="compact_table.py",
        description=(
            "Check a pass's findings files (--check-findings) or the condenser's table "
            "against them (--check). Read-only. Exit 0 pass, 1 fail, 2 usage, "
            "3 input defect, 4 fail that only re-attachment can repair."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", metavar="TABLE", type=Path, help="the condenser's table file")
    mode.add_argument("--check-findings", action="store_true", help="check the findings files only")
    parser.add_argument("--phase", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--strict-bar", action="store_true", help="every findings file must have the declined section")
    parser.add_argument("--expect-rows", metavar="R", type=int, help="the data-row count the condenser returned")
    parser.add_argument("--repair-of", metavar="FAILED_TABLE", type=Path, help="the failed table a repair was given")
    parser.add_argument("findings", nargs="+", type=Path, metavar="FINDINGS")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Parse argv, run_check, print format_report to stdout, return the exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.check_findings and args.expect_rows is not None:
        parser.error("--expect-rows needs --check")
    if args.check_findings and args.repair_of is not None:
        parser.error("--repair-of needs --check")
    if args.expect_rows is not None and args.expect_rows < 0:
        parser.error("--expect-rows must be 0 or more")
    report = run_check(
        args.check,
        args.findings,
        phase=args.phase,
        strict_bar=args.strict_bar,
        expect_rows=args.expect_rows,
        repair_of=args.repair_of,
    )
    for line in format_report(report):
        print(line)
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
