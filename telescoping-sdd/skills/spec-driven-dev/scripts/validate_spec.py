#!/usr/bin/env python3
"""Validate and approve spec-driven development artifacts.

Checks that spec.md, design.md, and tasks.md have required sections
and follow the expected structure. Can also approve documents for
phase transitions using content hashes to detect post-approval edits.

Supports Python and Java projects via --language flag, plus an
architecture-neutral "generic" profile for everything else (infra,
static sites, Claude-skill authoring, etc.). If --language is omitted,
auto-detects by looking for pom.xml/build.gradle (Java) or
pyproject.toml/setup.py (Python) in the project root; when no recognized
language marker is found it resolves to "generic" rather than assuming
Python. The "generic" profile disables the two language-specific advisory
checks (type annotations, test-function names) so they do not misfire on
non-code or non-Python/Java deliverables.

Usage:
    python validate_spec.py <spec-directory>
    python validate_spec.py specs/F1-checkout-flow/ --phase spec
    python validate_spec.py specs/F1-checkout-flow/ --approve spec
    python validate_spec.py specs/F1-checkout-flow/ --language java
"""

from __future__ import annotations

import argparse
import atexit
import fnmatch
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Callable, Optional

# sys.path bootstrap — skill entry point (audit R3.5: one idiom across entry
# points). Put telescoping-sdd/scripts/ (the shared helpers, sibling of
# telescoping-sdd/skills/) on sys.path via an idempotent guarded APPEND. Append,
# never insert(0): a skill validator runs under the plugin/marketplace runtime,
# where displacing the caller's sys.path[0] would break its module resolution
# (regression-guarded). The `not in` guard stops repeated imports from stacking
# duplicate entries. Shared-script entry points (reconcile.py, artifact_prefix.py)
# use a guarded insert(0) instead — nothing else bootstraps them, so they must
# take precedence.
_SHARED_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.append(str(_SHARED_SCRIPTS))

from blueprint_common import (  # noqa: E402
    add_lint_checks,
    add_resolution_checks,
    approval_hash,
    BLOCKED_TASK_STATUS,
    has_approval,
    parse_summary_table,
    read_dependency_ids,
    read_requirement_ids,
    StatusReading,
    WITHDRAWN_TASK_STATUSES,
    APPROVAL_HASH_LINE_STRICT,
    fail_key_counts,
    fail_key_lines,
    HASH_BASIS_MIGRATION_MSG,
    REAPPROVAL_REMINDER,
    MarkerCorruptError,
    Severity,
    ValidationResult,
    approval_section_bounds,
    ApprovalWrites,
    apply_approval_writes,
    approve_document as _approve_document_core,
    check_upstream_bindings,
    ApprovalRaceError,
    ArtifactAmbiguityError,
    audit_directory,
    strip_artifact_prefix,
    format_audit_report,
    plan_approval,
    sanitize_override_reason,
    compose_content_transforms,
    verify_judged_transform,
    changed_since_stamp,
    check_approval,
    check_previous_phase_approved,
    clear_pending_entries_for_prefix,
    compute_content_hash,
    content_for_hashing,
    EXIT_DECLINE_REFUSED,
    CLOSE_SOURCES,
    close_reason_error,
    run_close_not_significant_cli,
    run_reopen_not_significant_cli,
    decline_pending_scoped,
    format_decline_output,
    format_decline_refusal,
    scope_of_key,
    has_section,
    is_basis_migration_only,
    mixed_state_warning,
    now_iso_utc,
    partition_decline_clear,
    read_file,
    read_hash_basis,
    read_stored_hash,
    reconcile_to_result,
    resolve_artifact,
    restamp_or_suppress,
    restore_anchor_for_prefix,
    run_cli_failclosed,
    stamped_at_pass_from_content,
    sweep_sdd_cruft,
    trim_trajectory_table,
    upsert_pending_entry,
    validate_panel_review,
    verify_content_hash,
    _resolve_marker_root_and_key,
    _upsert_basis_line,
)
from cfc_parser import (  # noqa: E402
    iter_task_headings,
    mask_code,
    CFC_HEADER_PATTERN as CFC_HEADER_RE,
    CFC_TAG_PATTERN as CFC_TAG_RE,
    CODE_SPAN_PATTERN,
    FENCE_OPEN_PATTERN,
    FEATURE_ID_WORD_PATTERN as FEATURE_ID_WORD_RE,
    PLAN_FEATURE_ID_PATTERN as PLAN_FEATURE_ID_LINE_RE,
    find_cfc_tag_occurrences,
    extract_cfc_section,
    extract_cfc_tags,
    feature_breakdown_numbers,
    find_misplaced_cfc_tags,
    parse_cfc_entries,
)
from arch_config import (  # noqa: E402
    POSTURES,
    config_path as arch_config_path,
    find_config_upwards,
    find_project_root as arch_find_project_root,
    inspect_config,
    resolve_language,
    write_arch_config,
    write_posture,
)
from downstream_ref_guard import PolicyConfig, scan_for_downstream_refs  # noqa: E402
from spec_dirname import (  # noqa: E402
    SLUGIFY_CLI_HINT,
    classify_dirname,
    display_safe,
    is_derived_spec,
    parse_bound,
    parse_feature_number,
)
from project_link import (  # noqa: E402
    DERIVED_FROM_LINE_RE,
    MASTER_CONTRACT_HASH_LINE_RE,
    MASTER_HASH_UNBOUND,
    MASTER_HASH_VALUE_RE,
    parse_derived_dirname,
    parse_qualified_id,
)
from ucr import parse_ucr_stanza  # noqa: E402
from run_state import derive_run_state, format_run_state, safe_print  # noqa: E402
from reset_checkpoint import emit_reset_checkpoint  # noqa: E402
from findings_removal import (  # noqa: E402
    findings_scope,
    format_findings_removal,
    remove_artifact_findings,
)
from artifact_lint import lint_artifact  # noqa: E402
from pending_review import pending_review_readout  # noqa: E402
from pre_panel import classify_pre_panel, render_pre_panel  # noqa: E402
from approval_records import (  # noqa: E402
    DISPLAY_ARG_MAX,
    display_arg,
    display_refusal_text,
    display_text,
)
from working_state_checks import (  # noqa: E402
    GIT_SCRUB_ENV,
    GIT_TIMEOUT_SECS,
    advisory_records,
    find_gitignore_gaps,
    find_stray_sdd_dirs,
    format_gitignore_warning,
    format_stray_sdd_warning,
)


# ---------------------------------------------------------------------------
# Language profiles — add new languages here
# ---------------------------------------------------------------------------

LANGUAGE_PROFILES: dict[str, dict] = {
    "python": {
        "label": "Python",
        "project_markers": ["pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"],
        "dir_markers": [],  # no directory-based detection needed
        "type_pattern": re.compile(r":\s*(str|int|float|bool|list|dict|Optional)"),
        # AD8 (force-tdd-in-phase-4): the trailing `()` is OPTIONAL — the real
        # authoring convention writes `` `test_foo` `` (no parens), which the
        # parens-required form false-missed. R3 (now a FAIL) and R5 both reuse
        # this pattern, so it is broadened once here in the profile.
        # Set 4 AD13: a backticked pytest node-id token,
        # `[<path>.py::](<Class>::)*test_<word>[<[…]>][()]`. Every repeat is
        # bounded and each attempt starts at a backtick, so a line is linear
        # (design [DEF-02]); a parameter id holding `]` does not match.
        "test_name_pattern": re.compile(
            r"`(?:[\w./-]{1,255}?\.py::)?(?:[A-Za-z_]\w{0,254}::){0,8}"
            r"test_\w{1,255}(?:\[[^\]`\n]{0,255}\])?(?:\(\))?`"
        ),
        "test_framework": "pytest",
        "test_command": "pytest tests/ -v",
        "source_layout": "src/",
        "test_layout": "tests/",
        # AD7: test-layout globs for the R5 completion-gate existence check.
        "test_file_globs": ["**/test_*.py", "**/*_test.py"],
    },
    "java": {
        "label": "Java",
        "project_markers": ["pom.xml", "build.gradle", "build.gradle.kts"],
        "dir_markers": ["src/main/java"],
        "type_pattern": re.compile(
            r"\b(String|int|Integer|long|Long|boolean|Boolean|double|Double|float|Float"
            r"|List|Map|Set|Optional|void|byte|short|char)\b"
        ),
        # AD8: parens optional, mirroring the python profile above.
        "test_name_pattern": re.compile(
            r"`test[a-zA-Z0-9]+(?:\(\))?`|`[a-zA-Z0-9]+Test(?:\(\))?`"
        ),
        "test_framework": "JUnit 5",
        "test_command": "mvn test / gradle test",
        "source_layout": "src/main/java/",
        "test_layout": "src/test/java/",
        # AD7: test-layout globs for the R5 completion-gate existence check.
        "test_file_globs": ["**/*Test.java", "**/*Tests.java"],
    },
    # Architecture-neutral fallback for stacks that are neither Python nor Java
    # (infrastructure, static sites, Claude-skill authoring, TypeScript before a
    # dedicated profile exists, etc.). It carries NO marker lists, so it is never
    # auto-detected — it is only ever selected as the explicit fallback when no
    # recognized language marker is found, or via `--language generic`. Its
    # `type_pattern`/`test_name_pattern` are None, which the two advisory checks
    # treat as "skip this check" rather than misfiring a Python/Java regex against
    # a stack that has neither type annotations nor xUnit-style test names.
    "generic": {
        "label": "generic (architecture-neutral)",
        "project_markers": [],
        "dir_markers": [],
        "type_pattern": None,
        "test_name_pattern": None,
        "test_framework": None,
        "test_command": None,
        "source_layout": None,
        "test_layout": None,
        "test_file_globs": [],
    },
}

# The language key used when auto-detection finds no recognized marker. A
# neutral profile, NOT "python" — defaulting an unknown stack to Python stamps a
# wrong "Language: python" banner and fires two spurious advisory warnings.
NEUTRAL_LANGUAGE = "generic"


# ---------------------------------------------------------------------------
# Required sections per phase
# ---------------------------------------------------------------------------

SPEC_REQUIRED_SECTIONS = [
    "Objective",
    "Requirements",
    "Acceptance Criteria",
    "Project Structure",
    "Boundaries",
    "Success Criteria",
    "Panel Review",
]

DESIGN_REQUIRED_SECTIONS = [
    "Goals and Non-Goals",
    "Architecture Decisions",
    "Component Design",
    "Data Models",
    "Interfaces",
    "Error Handling",
    "Testing Strategy",
    "File Structure",
    "Dependencies",
    "Integration Points",
    "Risks",
    "Implementation Sequence",
    "Panel Review",
]

# Task headings come from the shared, fence- and comment-aware reader
# `cfc_parser.iter_task_headings` (Set 4 AD3); the fence-blind
# `TASK_ENTRY_PATTERN` that lived here was removed, not aliased.

# SDD-tier policy for the shared downstream-identifier guard (T<n>; minted in
# 03_tasks.md). v1: heading form blocks --approve, bare token is a non-blocking WARN.
SDD_DOWNSTREAM_POLICY = PolicyConfig(
    letter="T",
    heading_warn_only=False,
    bare_warn_only=True,
    troubleshooting_ref=(
        "See spec-driven-dev/references/troubleshooting.md "
        "'Downstream identifier in upstream artifact'."
    ),
    noun="task",
    downstream_artifact="03_tasks.md",
)

# Regex to match GIVEN/WHEN/THEN patterns
GWT_PATTERN = re.compile(
    r"GIVEN\s+.+\n\s*(?:[-*]\s+)?WHEN\s+.+\n\s*(?:[-*]\s+)?THEN\s+.+", re.MULTILINE
)

# Regex to extract requirement IDs (R1, R2, etc.)
REQUIREMENT_ID_PATTERN = re.compile(r"^###\s+R(\d+):", re.MULTILINE)

# A task's `**Requirement:**` field value: the rest of its line. Read with
# `blueprint_common.read_requirement_ids` (Set 4 AD10), which replaced the
# R-only `TASK_REQUIREMENT_REF_PATTERN` that stopped at the first `(`.
TASK_REQUIREMENT_FIELD_PATTERN = re.compile(r"\*\*Requirement:\*\*[ \t]*([^\n]*)")
_OWNER_DIRECTED_OPEN = re.compile(r"owner-directed\b")
_REQUIREMENT_FORMS = (
    "**Requirement:** must open with an R-list (R1, R3) or be owner-directed "
    "(<reference>), for example **Requirement:** owner-directed (owner decision 2026-11-20)"
)

# Panel-review parsing (regexes + validate_panel_review) lives in
# blueprint_common so both validators behave identically — including the R10
# orphaned-Trajectory-row diagnostic (C7), which the prior local copy omitted.


# ---------------------------------------------------------------------------
# Force-TDD-in-Phase-4 (R3/R4/R5) — code-touching classifier + Tests-field grammar
# ---------------------------------------------------------------------------
#
# These power the Phase-3 R3/R4 gate in validate_tasks() and the Phase-4 R5
# completion gate. The whole cluster is FIELD-SCOPED (it reads a task's
# `**Tests:**` field value, never the whole task body) and the classifier is
# VERB-SCOPED (only Create:/Modify: paths make a task code-touching — a Read:
# reference for context does not — AD2). Both scopings are load-bearing:
# verb-scope keeps prose tasks that merely read a `.py` from mis-classifying as
# code (migration safety, RISK-5); field-scope stops an incidental `test_foo`
# token in Description prose from satisfying the gate.

# Extensions that make a task "code-touching" — the only stacks with an xUnit
# test_name_pattern. A `.sh`/`.sql`/`Dockerfile`/`.yaml` helper a python task
# creates is non-code (no test pattern to satisfy).
_CODE_EXTENSIONS: frozenset = frozenset({".py", ".java"})

# Extract the `**Files:**` field value: from the field BULLET to the next
# `- **Field:**` bullet (any indentation) or end-of-body. DOTALL so it spans
# sub-bullets. The field marker is anchored to a line-leading list bullet
# (`^[ \t]*-[ \t]*`) so an incidental `**Files:**` mention in another field's
# prose is NOT mistaken for the field itself (field-scoped, Contracts).
_FILES_SECTION_PATTERN = re.compile(
    r"^[ \t]*-[ \t]*\*\*Files:\*\*[ \t]*\n?(.*?)(?=\n\s*-\s*\*\*[A-Z]|\Z)",
    re.DOTALL | re.IGNORECASE | re.MULTILINE,
)
# Same shape for the `**Tests:**` field value (multi-line capture — the real
# convention puts test tokens on indented sub-bullets UNDER the Tests line).
# Bullet-anchored for the same reason: a task whose Description/Acceptance-
# Criteria prose literally mentions `**Tests:**` (this feature's own tasks.md
# does) must still extract from the REAL field bullet, not the prose mention.
_TESTS_SECTION_PATTERN = re.compile(
    r"^[ \t]*-[ \t]*\*\*Tests:\*\*[ \t]*\n?(.*?)(?=\n\s*-\s*\*\*[A-Z]|\Z)",
    re.DOTALL | re.MULTILINE,
)
# Leading verb of a Files sub-bullet. AD2: only Create/Modify count toward
# code-touching; Read/Delete do not.
_FILES_VERB_PATTERN = re.compile(
    r"^\s*-\s*(Create|Modify|Read|Delete)\s*:", re.IGNORECASE
)
# Set 4 AD12: a Create:/Modify: bullet's path list, read left to right by two
# anchored matches from the position after `<Verb>:`. An item is one backticked
# path, optionally followed by one parenthetical (whose paths are never
# returned); items are separated by `,` (optionally followed by `and`) or by
# `and`, each directly followed by a backtick. The list ends at the first
# position where the expected match fails: a dash, `:`, `;`, `and` + prose, or
# any other text. Each call starts where the last ended, so a line is linear.
_FILES_ITEM_PATTERN = re.compile(r"[ \t]*`([^`\n]{1,1024})`(?:[ \t]*\([^()\n]{0,1024}\))?")
_FILES_SEPARATOR_PATTERN = re.compile(r"[ \t]*(?:,[ \t]*(?:and[ \t]+)?|and[ \t]+)(?=`)")
# R4 override sentinel: `**Tests:** none — <reason>`. The `[ \t]*` (NOT `\s*`)
# before/around `none`, and the `(?:\n|$)` terminator, keep the match on the
# Tests field's FIRST line so it cannot span into an adjacent sub-bullet (AD1) —
# deliberately the OPPOSITE line-scope from the whole-block by-name extraction.
_R4_OVERRIDE_PATTERN = re.compile(
    r"^[ \t]*-[ \t]*\*\*Tests:\*\*[ \t]*none[ \t]*[-–—][ \t]*(.*?)(?:\n|$)",
    re.IGNORECASE | re.MULTILINE,
)
# R18 / AD14: WARN when an override line is followed by test names.
OVERRIDE_MIXED_CHECK = "tasks.md **Tests:** override is not mixed with test names"

# A sibling task identifier (AD10 cross-reference), e.g. `T6`.
_TASK_ID_TOKEN_PATTERN = re.compile(r"\bT\d+\b")


def _extract_tests_field(task_body: str) -> str:
    """Return the `**Tests:**` field value (multi-line block), or '' if absent."""
    m = _TESTS_SECTION_PATTERN.search(task_body)
    return m.group(1) if m else ""


def _test_name_from_token(token: str) -> str:
    """I12. AD13's reduction, in order: trailing `()` removed, trailing `[…]`
    suffix stripped, then the last `::` segment. Backticks are removed first.
    Pure."""
    tok = token.strip("`")
    if tok.endswith("()"):
        tok = tok[:-2]
    tok = tok.split("[", 1)[0]  # a path, class or name never holds `[`
    return tok.rsplit("::", 1)[-1]


def _token_spelling(token: str) -> str:
    """The spelling AD13 compares: backticks and a trailing `()` removed."""
    tok = token.strip("`")
    return tok[:-2] if tok.endswith("()") else tok


def _extract_test_names(task_body: str, pattern) -> list:
    """I11. Reduced test names (`_test_name_from_token`) from the task's
    `**Tests:**` FIELD (not the whole body — Contracts: field-scoped), in field
    order. A token is dropped when an earlier kept token reduced to the same
    name under a different spelling, so two spellings of one test give one
    lookup; a literally repeated spelling is kept each time (design
    [SEAL-17]: Set 5's one O6 line per occurrence is unchanged).

    A field whose bullet line is the `**Tests:** none — <reason>` override
    declares no tests, whatever its reason or later lines quote (R18, AD14)."""
    if _r4_override_reason(task_body) is not None:
        return []
    field = _extract_tests_field(task_body)
    names: list = []
    first_spelling: dict = {}
    for m in pattern.finditer(field):
        name = _test_name_from_token(m.group(0))
        spelling = _token_spelling(m.group(0))
        if first_spelling.setdefault(name, spelling) != spelling:
            continue
        names.append(name)
    return names


def _override_mixed_names(task_body: str, pattern) -> list:
    """I11. Distinct reduced names on the `**Tests:**` field's lines after an
    override line (AD14), in field order; [] when the field is not an override.
    Names quoted only in the override's reason are not read."""
    if _r4_override_reason(task_body) is None:
        return []
    rest = _extract_tests_field(task_body).partition("\n")[2]
    out: list = []
    for m in pattern.finditer(rest):
        name = _test_name_from_token(m.group(0))
        if name not in out:
            out.append(name)
    return out


def _files_bullet_paths(line: str) -> list:
    """I11. AD12's path list of one `Create:`/`Modify:` Files bullet line;
    [] for any other line (a `Read:` or `Delete:` bullet included). Pure."""
    vm = _FILES_VERB_PATTERN.match(line)
    if not vm or vm.group(1).lower() not in ("create", "modify"):
        return []
    paths: list = []
    pos = vm.end()
    while True:
        item = _FILES_ITEM_PATTERN.match(line, pos)
        if not item:
            break
        paths.append(item.group(1))
        sep = _FILES_SEPARATOR_PATTERN.match(line, item.end())
        if not sep:
            break
        pos = sep.end()
    return paths


def _is_code_touching(task_body: str) -> bool:
    """True iff a Create:/Modify: sub-bullet of `**Files:**` lists a
    `.py`/`.java` path in its own path list (AD12): a backticked path in the
    bullet's trailing prose or inside a parenthetical does not count, and
    Read: (read-for-context) paths are ignored (AD2)."""
    m = _FILES_SECTION_PATTERN.search(task_body)
    if not m:
        return False
    for line in m.group(1).splitlines():
        for path in _files_bullet_paths(line):
            if os.path.splitext(path)[1].lower() in _CODE_EXTENSIONS:
                return True
    return False


def _r4_override_reason(task_body: str):
    """Return the R4 override reason, or None.

    None — no `**Tests:** none — …` override present.
    ''   — override present but the reason is absent/whitespace-only (FAIL).
    str  — a non-empty reason (valid override).
    """
    m = _R4_OVERRIDE_PATTERN.search(task_body)
    if not m:
        return None
    return m.group(1).strip()


def _audit_test_requirements(task_bodies: list, pattern, *, skip: frozenset = frozenset()) -> tuple:
    """Classify code-touching tasks by `**Tests:**`-field compliance (AD10).

    Returns (failing_no_test, failing_bad_override, overrides, crossrefs) — each
    a list of task IDs. A code-touching task PASSES when its Tests field carries
    a by-name token (AD8), OR a VALID sibling cross-reference (a `T<n>` that is
    not its own ID and resolves to a task that is itself code-touching AND names
    a real test — so R5 genuinely existence-checks the referent), OR a valid R4
    override. Non-code tasks are never required to name a test.

    Tasks in `skip` (withdrawn, AD16) are not classified but stay
    cross-reference referents: pass 1 still reads every task.
    """
    # Pass 1: by-name + code-touching set (the only valid cross-ref referents).
    by_name_code: set = set()
    info: dict = {}
    for tid, body in task_bodies:
        code = _is_code_touching(body)
        names = _extract_test_names(body, pattern)
        info[tid] = (code, bool(names), body)
        if code and names:
            by_name_code.add(tid)

    failing_no_test: list = []
    failing_bad_override: list = []
    overrides: list = []
    crossrefs: list = []

    # Pass 2: classify each code-touching task.
    for tid, body in task_bodies:
        code, has_name, _ = info[tid]
        if not code or tid in skip:
            continue
        if has_name:
            continue  # a real test name satisfies the gate (R4 AC#3: name wins)
        reason = _r4_override_reason(body)
        if reason is not None:
            if reason == "":
                failing_bad_override.append(tid)
            else:
                overrides.append(tid)
            continue
        # No name, no override — try a valid sibling cross-reference (AD10).
        field = _extract_tests_field(body)
        refs = [t for t in _TASK_ID_TOKEN_PATTERN.findall(field) if t != tid]
        if any(t in by_name_code for t in refs):
            crossrefs.append(tid)
            continue
        failing_no_test.append(tid)

    return failing_no_test, failing_bad_override, overrides, crossrefs


def _collect_task_bodies(content: str) -> list:
    """Split tasks.md into (task_id, body) pairs, one per task heading.

    Task headings are `cfc_parser.iter_task_headings` (Set 4 AD3): a
    `### T<n>:`-shaped line inside a fenced block or an HTML comment is not a
    task. Each body spans its heading to the next task heading or the next
    `## ` section, whichever comes first; that `## ` boundary is read on the
    same mask, so a `## ` line inside a fence ends nothing. Shared by
    validate_tasks() (R3/R4) and validate_completion_gate() (R5) so the two
    gates parse identically.
    """
    headings = iter_task_headings(content)
    if not headings:
        return []
    lines = content.split("\n")
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    masked = mask_code(content, html_comments=True, mask_unclosed=False).split("\n")
    heading_lines = [hd.lineno - 1 for hd in headings]
    bodies: list = []
    for k, (hd, first) in enumerate(zip(headings, heading_lines)):
        stop = heading_lines[k + 1] if k + 1 < len(heading_lines) else len(lines)
        for j in range(first + 1, stop):
            if masked[j].startswith("## "):
                stop = j
                break
        end = starts[stop] if stop < len(lines) else len(content)
        bodies.append((hd.task_id, content[starts[first]:end]))
    return bodies


@dataclass(frozen=True)
class BlockedRecord:
    """DM10. A blocked task's `**Blocked (environment):**` record (AD15)."""

    owner: Optional[str]
    trigger: Optional[str]
    capability: Optional[str]
    problems: tuple = ()


@dataclass(frozen=True)
class TaskRecord:
    """DM10. One task heading's detail block joined to its Summary row."""

    task_id: str
    body: str
    checked: Optional[bool]
    status: Optional[StatusReading]
    withdrawn_reason: Optional[str] = None
    blocked: Optional[BlockedRecord] = None
    state: str = "other"  # "withdrawn" | "blocked" | "other", from status.canonical only


def _task_state(status: Optional[StatusReading]) -> str:
    canonical = status.canonical if status is not None else None
    if canonical in WITHDRAWN_TASK_STATUSES:
        return "withdrawn"
    if canonical == BLOCKED_TASK_STATUS:
        return "blocked"
    return "other"


def _task_records(content: str) -> list:
    """I13. One record per task heading (C1), in heading order, the first
    heading of a repeated id winning, joined to its Summary row (C2). A
    heading with no row gets `status=None` and state `other`; a row with no
    heading makes no record. Pure."""
    table = parse_summary_table(content)
    rows = table.rows if table is not None else {}
    checked = {}
    for hd in iter_task_headings(content):
        checked.setdefault(hd.task_id, hd.checked)
    records: list = []
    seen: set = set()
    for tid, body in _collect_task_bodies(content):
        if tid in seen:
            continue
        seen.add(tid)
        row = rows.get(tid)
        status = row.status if row is not None else None
        records.append(_build_task_record(tid, body, checked.get(tid), status))
    return records


def _build_task_record(tid: str, body: str, checked: Optional[bool],
                       status: Optional[StatusReading]) -> "TaskRecord":
    m = _WITHDRAWN_LINE.search(body)
    reason = m.group(1).strip() if m else ""
    return TaskRecord(task_id=tid, body=body, checked=checked, status=status,
                      withdrawn_reason=reason or None,
                      blocked=_parse_blocked_record(body),
                      state=_task_state(status))


_WITHDRAWN_LINE = re.compile(r"^[ \t]*-[ \t]*\*\*Withdrawn:\*\*[ \t]*([^\n]*)$", re.MULTILINE)
_BLOCKED_RECORD_LINE = re.compile(
    r"^([ \t]*)-[ \t]*\*\*Blocked \(environment\):\*\*[ \t]*([^\n]*)$", re.MULTILINE)
_BLOCKED_LABELS = {"owner": "owner", "re-evaluate when": "trigger", "capability tested": "capability"}
_BLOCKED_ITEMS = ("owner", "re-evaluate when", "capability tested")
WITHDRAWN_EXAMPLE = "- **Withdrawn:** superseded by T7 after the design change"
BLOCKED_EXAMPLE = (
    "- **Blocked (environment):** owner: platform team; re-evaluate when: the GPU "
    "runner is provisioned; capability tested: CUDA kernel build"
)
_ACCEPTED_STATUSES = "Done, Withdrawn, Blocked (environment), Not Started or In Progress"


def _parse_blocked_record(body: str) -> Optional[BlockedRecord]:
    """AD15. The `**Blocked (environment):**` record: the rest of its bullet
    line plus each following line indented more than the bullet, joined with
    one space; split into parts on `;` (empty parts ignored), each part split
    on its first `:` into a case-insensitive label and a non-empty value.
    None when the task has no such line."""
    m = _BLOCKED_RECORD_LINE.search(body)
    if m is None:
        return None
    indent = len(m.group(1).expandtabs())
    pieces = [m.group(2).strip()]
    for line in body[m.end():].split("\n")[1:]:
        if not line.strip() or len(line[: len(line) - len(line.lstrip(" \t"))].expandtabs()) <= indent:
            break
        pieces.append(line.strip())
    values: dict = {}
    problems: list = []
    for part in " ".join(pieces).split(";"):
        part = part.strip()
        if not part:
            continue
        label, sep, value = part.partition(":")
        key = _BLOCKED_LABELS.get(label.strip().casefold())
        if not sep or key is None or key in values:
            problems.append(part)
            continue
        values[key] = value.strip() or None
    return BlockedRecord(owner=values.get("owner"), trigger=values.get("trigger"),
                         capability=values.get("capability"), problems=tuple(problems))


def _status_state_word(canonical: str) -> str:
    if canonical == "Done":
        return "closed"
    if canonical in WITHDRAWN_TASK_STATUSES:
        return "withdrawn"
    if canonical == BLOCKED_TASK_STATUS:
        return "blocked"
    return "open"


def _check_task_states(records: list, result: ValidationResult) -> None:
    """I14 (AD15, AD16). At most one status WARN per task, by priority:
    unrecognised Status, then Skipped, then a heading-checkbox disagreement
    (none for a heading with no checkbox, no row or an empty Status). Then
    the withdrawn PASS, the withdrawn-reason FAIL and the blocked-record
    check, one per blocked task. Adds results only."""
    for r in records:
        st = r.status
        if st is None or st.empty:
            continue
        if st.canonical is None:
            result.add(
                "tasks.md task Status is recognised", False,
                f"{r.task_id}: Status {_shown(st.raw.strip())} is not recognised, so the task "
                f"counts as open; use {_ACCEPTED_STATUSES}",
                warn_only=True)
            continue
        if st.canonical == "Skipped":
            result.add(
                "tasks.md Skipped status is replaced by Withdrawn", False,
                f"{r.task_id}: Status Skipped is read as withdrawn; Withdrawn replaces Skipped "
                "(write Withdrawn and a - **Withdrawn:** <reason> line)",
                warn_only=True)
            continue
        if r.checked is None:
            continue
        state = _status_state_word(st.canonical)
        want_ticked = state in ("closed", "withdrawn")
        if r.checked != want_ticked:
            result.add(
                "tasks.md task heading checkbox agrees with its Status", False,
                f"{r.task_id}: its heading checkbox disagrees with its Status; Status "
                f"{st.canonical} treats this task as {state}, but its heading is "
                f"{'ticked' if r.checked else 'unticked'}; the Status decides. "
                f"{'Tick' if want_ticked else 'Untick'} the heading, or change the Status "
                "if it is wrong",
                warn_only=True)

    listed: list = []
    for r in records:
        if r.state != "withdrawn":
            continue
        if r.status.canonical == "Withdrawn" and r.withdrawn_reason is None:
            result.add(
                "tasks.md withdrawn task records a reason", False,
                f"{r.task_id}: a withdrawn task needs a reason, written as one line in its "
                f"detail block, for example: {WITHDRAWN_EXAMPLE}")
            continue
        listed.append(f"{r.task_id} ({_shown(r.withdrawn_reason)})" if r.withdrawn_reason
                      else r.task_id)
    if listed:
        result.add("tasks.md withdrawn tasks", True, ", ".join(listed))

    for r in records:
        if r.state != "blocked":
            continue
        rec = r.blocked or BlockedRecord(None, None, None, ())
        missing = [item for item, val in zip(_BLOCKED_ITEMS, (rec.owner, rec.trigger, rec.capability))
                   if not val]
        if not missing and not rec.problems:
            result.add("tasks.md blocked task records owner, trigger and capability", True, "")
            continue
        detail = (f"{r.task_id}: a blocked task records its owner, re-evaluation trigger "
                  "and capability tested")
        if missing:
            detail += f"; missing: {', '.join(missing)}"
        if rec.problems:
            detail += f"; not recognised: {', '.join(_shown(p) for p in rec.problems)}"
        detail += f"; write it as one line, for example: {BLOCKED_EXAMPLE}"
        result.add("tasks.md blocked task records owner, trigger and capability", False, detail)


AC_MARKER_CHECK = "tasks.md every task has **Acceptance Criteria**"
APPROVED_FIX_LATER_NOTE = (
    "This tasks.md is approved: fixing this re-opens approval, so the fix is due "
    "at the file's next amendment and needs no action now."
)


def _near_miss_marker(field: str, body: str) -> Optional[str]:
    """AD9. The first `**<Field>…**` on one line of `body` whose text between
    the field name and the closing `**` is not exactly `:` (for example
    `**Files (new):**` or `**Acceptance Criteria**`), else None."""
    for m in re.finditer(r"\*\*" + re.escape(field) + r"([^\n]*?)\*\*", body):
        if m.group(1) != ":":
            return m.group(0)
    return None


def _literal_marker_detail(field: str, missing: list, task_bodies: list) -> str:
    """AD9's FAIL detail: the tasks (each with its near-miss marker quoted)
    and the literal-marker rule."""
    bodies = dict(task_bodies)
    shown = []
    for tid in missing:
        near = _near_miss_marker(field, bodies.get(tid, ""))
        shown.append(f"{tid} (writes {near})" if near else tid)
    marker = f"**{field}:**"
    return (f"Missing in: {', '.join(shown)} — {marker} must appear exactly as written, "
            f"with any qualifier after the closing ** (for example {marker} (new))")


def _requirement_value_problem(value: str) -> Optional[str]:
    """AD10's validity rule for a `**Requirement:**` value: None when valid
    (it opens with `R<n>`, or is `owner-directed (<non-empty reference>)`
    followed by nothing holding an `R<n>` identifier); else the FAIL detail's
    tail: "" for a bad value, or the needs-a-reference clause."""
    v = value.strip()
    if re.match(r"R\d", v):
        return None
    if not _OWNER_DIRECTED_OPEN.match(v):
        return ""
    reading = read_requirement_ids(v)
    if not reading.owner_directed:
        return "; the owner-directed form needs a reference"
    k = v.index("(")
    depth = 0
    end = len(v)
    for i in range(k, len(v)):
        if v[i] == "(":
            depth += 1
        elif v[i] == ")":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    return "" if re.search(r"\bR\d", v[end:]) else None


def _requirement_ids_in(texts) -> set:
    """Union of the R-numbers `read_requirement_ids` reads from every
    `**Requirement:**` field value in `texts` (AD11)."""
    ids: set = set()
    for text in texts:
        for m in TASK_REQUIREMENT_FIELD_PATTERN.finditer(text):
            ids.update(r[1:] for r in read_requirement_ids(m.group(1)).ids)
    return ids


def _check_requirement_field(task_bodies: list, result: ValidationResult) -> None:
    """`tasks.md every task has **Requirement:**`: a task missing the literal
    marker gets AD9's literal-marker detail; a task whose value breaks AD10's
    rule gets the two-forms detail (R4, R5)."""
    missing: list = []
    bad: list = []
    for tid, body in task_bodies:
        m = TASK_REQUIREMENT_FIELD_PATTERN.search(body)
        if m is None:
            missing.append(tid)
            continue
        problem = _requirement_value_problem(m.group(1))
        if problem is not None:
            bad.append(f"{tid}: {_REQUIREMENT_FORMS}{problem}")
    parts = []
    if missing:
        parts.append(_literal_marker_detail("Requirement", missing, task_bodies))
    parts.extend(bad)
    result.add("tasks.md every task has **Requirement:**", not parts, "; ".join(parts))


_DEPENDENCIES_FIELD = re.compile(r"^[ \t]*-[ \t]*\*\*Dependencies:\*\*[ \t]*([^\n]*)$", re.MULTILINE)
_BARE_DEPENDENCIES = re.compile(r"(?:none|T\d{1,9}(?:[ \t]*,[ \t]*T\d{1,9})*)", re.IGNORECASE)
_DEFERRED_HEADING = re.compile(r"^[ \t]{0,3}###[ \t]+Deferred dispositions[ \t]*$", re.MULTILINE)
DEFERRED_DISPOSITIONS_DETAIL = (
    "tasks.md must not contain a '### Deferred dispositions' sub-section — tasks.md is the "
    "terminal artifact, so a concern is Addressed, Sealed, Accepted as risk or sent to the user, "
    "never deferred. Remove the section to proceed."
)


def _field_value(pattern, body: str) -> Optional[str]:
    """The rest of a field's bullet line, backticks removed; None if absent."""
    m = pattern.search(body)
    return m.group(1).replace("`", "").strip() if m else None


def _add_fix_later(result: ValidationResult, name: str, detail: str, approved: bool) -> None:
    """FAIL on an unapproved tasks.md; WARN plus APPROVED_FIX_LATER_NOTE on an
    approved one (AD9)."""
    if approved:
        result.add(name, False, f"{detail} {APPROVED_FIX_LATER_NOTE}", warn_only=True)
    else:
        result.add(name, False, detail)


def _check_dependencies_format(records: list, approved: bool, result: ValidationResult) -> None:
    """I14, R13. A `**Dependencies:**` value is `None` or task identifiers
    separated by commas, and nothing else. A field a task omits is not read."""
    name = "tasks.md every task's **Dependencies:** is a bare list"
    found = False
    for r in records:
        value = _field_value(_DEPENDENCIES_FIELD, r.body)
        if value is None or _BARE_DEPENDENCIES.fullmatch(value):
            continue
        found = True
        _add_fix_later(result, name,
                       f"{r.task_id}: **Dependencies:** {_shown(value)} — use None or task "
                       "identifiers separated by commas (for example T1, T2); put qualifiers "
                       "in **Description:**", approved)
    if records and not found:
        result.add(name, True, "")


def _check_summary_agreement(content: str, records: list, approved: bool,
                             result: ValidationResult) -> None:
    """I14, R14. Each Summary row has a task heading and each heading a row;
    a row's Requirement and Dependencies cells read the same identifiers as
    the task's fields (`read_requirement_ids` / `read_dependency_ids`; a
    Requirement compares `(ids, owner_directed)`, a Dependencies range is not
    compared). Runs only when `parse_summary_table` reads a table."""
    table = parse_summary_table(content)
    if table is None:
        return
    name = "tasks.md summary table agrees with task detail blocks"
    findings: list = []
    by_id = {r.task_id: r for r in records}
    for tid in table.rows:
        if tid not in by_id:
            findings.append(f"{tid}: present in the summary table only")
    for r in records:
        row = table.rows.get(r.task_id)
        if row is None:
            findings.append(f"{r.task_id}: present in the detail blocks only")
            continue
        field = _field_value(TASK_REQUIREMENT_FIELD_PATTERN, r.body)
        if row.requirement is not None and field is not None:
            a, b = read_requirement_ids(row.requirement), read_requirement_ids(field)
            if (a.ids, a.owner_directed) != (b.ids, b.owner_directed):
                findings.append(f"{r.task_id}: Requirement differs — summary table "
                                f"{_shown(row.requirement.strip())}, detail block {_shown(field)}")
        field = _field_value(_DEPENDENCIES_FIELD, r.body)
        if row.dependencies is not None and field is not None:
            a, b = read_dependency_ids(row.dependencies), read_dependency_ids(field)
            if not (a.has_range or b.has_range) and a.ids != b.ids:
                findings.append(f"{r.task_id}: Dependencies differs — summary table "
                                f"{_shown(row.dependencies.strip())}, detail block {_shown(field)}")
    for detail in findings:
        _add_fix_later(result, name, detail, approved)
    if not findings:
        result.add(name, True, "")


def _check_no_deferred_dispositions(content: str, result: ValidationResult) -> None:
    """I14, R15. A terminal tasks.md has no `### Deferred dispositions`
    heading, found outside fences and HTML comments, fail-safe (C1)."""
    masked = mask_code(content, spans=False, html_comments=True, mask_unclosed=False)
    if _DEFERRED_HEADING.search(masked):
        result.add("tasks.md does not contain '### Deferred dispositions'", False,
                   DEFERRED_DISPOSITIONS_DETAIL)


def _tasks_md_approved(content: str) -> bool:
    """I16. The `## Approval` box is ticked and a hash is stamped (not
    `pending`), whether or not the hash still matches: a heading ticked after
    the stamp leaves the file approved. Pure."""
    return has_approval(content) and approval_hash(content) is not None


# ---------------------------------------------------------------------------
# Set 5 C2: the R5 existence search
# ---------------------------------------------------------------------------
#
# One breadth-first walk per gate run (AD4). Directories strictly below the
# search root are pruned before they are listed when they are a static skip
# (AD1) or, inside a git work tree, git-ignored (AD2); a directory whose own
# listing holds `pyvenv.cfg` is listed once and then dropped. Directory symlinks
# are never followed. Only regular files are ever read (AD5).

# AD1: directory names pruned strictly below the search root.
_SKIP_DIR_NAMES: frozenset = frozenset({".venv", "venv", "node_modules", ".git"})
# AD1: a directory whose listing holds this entry is a virtual environment.
_VENV_MARKER = "pyvenv.cfg"
# AD13: the one git timeout for the search (Set 1's 3.0 s, within the 5 s bound).
# Read at call time, so tests may monkeypatch it.
_GIT_TIMEOUT_SECS = GIT_TIMEOUT_SECS
# AD13 / SEAL-07: pathspec-mode variables scrubbed with GIT_SCRUB_ENV, so an
# inherited GIT_LITERAL_PATHSPECS (or similar) cannot change how a path is read.
_GIT_PATHSPEC_ENV = (
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
)
# AD2: the most directories sent to one per-depth `check-ignore` call.
_CHECK_IGNORE_CHUNK = 256
# O5's fixed text, shared by every git state.
_NOT_SEARCHED_BASE = (
    "Not searched:    virtual environments (.venv/, venv/, any directory holding "
    "pyvenv.cfg), node_modules/, .git/"
)
_NOT_SEARCHED_END = '. A test defined only in a directory not searched is reported "Not found".'


def _shown(value) -> str:
    """A path, config value or git reason as one bounded printable line."""
    return display_text(str(value), max_len=DISPLAY_ARG_MAX)


def _git_timeout_reason() -> str:
    return f"git timed out after {_GIT_TIMEOUT_SECS}s"


def _search_git_env() -> dict:
    scrub = set(GIT_SCRUB_ENV) | set(_GIT_PATHSPEC_ENV)
    env = {k: v for k, v in os.environ.items() if k not in scrub}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_search_git(cwd: Path, args: list, stdin: Optional[bytes] = None):
    """AD13's runner: (CompletedProcess, None) or (None, reason).

    Scrubbed environment, no optional locks, no fsmonitor, bytes I/O, both
    streams captured (nothing from git reaches the gate's output), and a
    timeout of `_GIT_TIMEOUT_SECS`.
    """
    cmd = ["git", "-C", str(cwd), "-c", "core.fsmonitor=false", *args]
    try:
        proc = subprocess.run(
            cmd,
            env=_search_git_env(),
            input=stdin if stdin is not None else None,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=_GIT_TIMEOUT_SECS,
        )
    except FileNotFoundError:
        return None, "git not found on PATH"
    except subprocess.TimeoutExpired:
        return None, _git_timeout_reason()
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        return None, f"git could not be run ({exc.__class__.__name__})"
    return proc, None


@dataclass(frozen=True)
class GitIgnoreStatus:
    """DM2. Whether git-ignore pruning applies to this run's search.

    `state`: `applied`, `not-a-work-tree`, `undeterminable` or `root-ignored`.
    `reason` is set for `undeterminable` and `root-ignored`; `toplevel` for
    `applied` and `root-ignored`.
    """

    state: str
    reason: Optional[str] = None
    toplevel: Optional[Path] = None


def _read_regular_file(path: Path) -> Optional[str]:
    """The file's text, or None when it cannot be read or is not a regular file.

    The open is non-blocking where the platform has `O_NONBLOCK`, and the
    descriptor is checked with `fstat` before any read, so a FIFO, socket or
    device (including one swapped in after the directory was listed, or the
    target of a file symlink) is closed unread and never blocks (AD5).
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
        with os.fdopen(fd, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    return data.decode("utf-8", errors="ignore")


class ExistenceSearch:
    """C2 / DM4. Answers "is test `<name>` defined under the search root?".

    `prepare()` walks the tree once and lists the candidate test files;
    `exists()` reads each candidate at most once per run and matches today's
    needle (`def <name>` for python, `<name>(` for java).
    """

    def __init__(self, search_root: Path, language: str) -> None:
        """No I/O. `search_root` is used as given: the gate passes main()'s
        already-resolved --project-root."""
        self.root = Path(search_root)
        self.language = language
        self.status: Optional[GitIgnoreStatus] = None
        self.candidates: Optional[list] = None
        self._texts: dict = {}
        self._git_on = False
        self._no_git: set = set()  # nested repositories and their descendants
        globs = get_profile(language).get("test_file_globs") or []
        self._name_globs = [g[3:] if g.startswith("**/") else g for g in globs]
        if language == "java":
            self._needle = lambda name: re.compile(rf"\b{re.escape(name)}\s*\(")
        else:
            self._needle = lambda name: re.compile(rf"def\s+{re.escape(name)}\b")

    # -- DM2 probe -------------------------------------------------------

    def _has_git_entry(self) -> bool:
        """A `.git` entry (directory or file) at or above the root, any height."""
        d = self.root
        while True:
            if os.path.lexists(d / ".git"):
                return True
            if d.parent == d:
                return False
            d = d.parent

    def probe(self) -> GitIgnoreStatus:
        """Determine DM2 once and cache it. Never raises."""
        if self.status is None:
            self.status = self._probe()
        return self.status

    def _probe(self) -> GitIgnoreStatus:
        """AD2's root rules: at most two git calls (rev-parse, then a root
        check-ignore with --no-index when the root is below the toplevel)."""
        if not self._has_git_entry():
            return GitIgnoreStatus("not-a-work-tree")

        def undeterminable(reason: str) -> GitIgnoreStatus:
            return GitIgnoreStatus("undeterminable", reason=reason)

        try:
            proc, err = _run_search_git(
                self.root, ["rev-parse", "--show-toplevel", "--show-prefix"]
            )
            if err:
                return undeterminable(err)
            if proc.returncode != 0:
                return undeterminable(f"git rev-parse exited {proc.returncode}")
            out = proc.stdout
            # Exactly two newline-terminated lines: the toplevel, then the prefix
            # (empty at the toplevel). Split the raw bytes on b"\n" (SEAL-23).
            lines = out[:-1].split(b"\n") if out.endswith(b"\n") else []
            if len(lines) != 2 or not lines[0]:
                return undeterminable("git rev-parse returned unexpected output")
            toplevel = Path(os.fsdecode(lines[0]))
            prefix = os.fsdecode(lines[1])
            if not toplevel.is_dir():
                return undeterminable("git rev-parse returned unexpected output")
            if not prefix:
                return GitIgnoreStatus("applied", toplevel=toplevel)
            proc, err = _run_search_git(
                toplevel, ["check-ignore", "-q", "--no-index", "--", f"./{prefix}"]
            )
            if err:
                return undeterminable(err)
            if proc.returncode == 0:
                return GitIgnoreStatus(
                    "root-ignored", reason="the search root is git-ignored",
                    toplevel=toplevel,
                )
            if proc.returncode == 1:
                return GitIgnoreStatus("applied", toplevel=toplevel)
            return undeterminable(f"git check-ignore exited {proc.returncode}")
        except (OSError, UnicodeError, ValueError) as exc:
            return undeterminable(f"git output could not be read ({exc.__class__.__name__})")

    def header_lines(self) -> list:
        """O4 and O5 for the probed status (calls probe() if needed)."""
        status = self.probe()
        root = _shown(self.root)
        o5 = _NOT_SEARCHED_BASE
        if status.state == "applied":
            o5 += ", git-ignored directories"
        elif status.state == "undeterminable":
            o5 += (
                ". Git-ignored directories were not skipped because their ignore "
                f"rules could not be determined ({_shown(status.reason)}); make git "
                f"runnable for {root} and re-run to skip them"
            )
        elif status.state == "root-ignored":
            o5 += (
                ". Git-ignored directories were not skipped because the search "
                "root is itself git-ignored"
            )
        o5 += _NOT_SEARCHED_END
        return [f"Search root:     {root}", o5]

    # -- the walk --------------------------------------------------------

    def _is_candidate_name(self, name: str) -> bool:
        return any(fnmatch.fnmatchcase(name, g) for g in self._name_globs)

    def _list(self, directory: Path) -> Optional[list]:
        try:
            with os.scandir(directory) as it:
                return list(it)
        except OSError:
            return None

    def _check_ignore_chunk(self, chunk: list) -> tuple:
        """(set of ignored directories, None) or (None, failure reason)."""
        sent: dict = {}
        for d in chunk:
            sent["./" + d.relative_to(self.root).as_posix()] = d
        payload = b"".join(os.fsencode(k) + b"\0" for k in sent)
        proc, err = _run_search_git(
            self.root, ["check-ignore", "--stdin", "-z"], stdin=payload
        )
        if err:
            return None, err
        if proc.returncode not in (0, 1):
            return None, f"git check-ignore exited {proc.returncode}"
        out = proc.stdout
        malformed = "git check-ignore returned unexpected output"
        if not out:
            return (set(), None) if proc.returncode == 1 else (None, malformed)
        if proc.returncode != 0 or not out.endswith(b"\0"):
            return None, malformed
        ignored: set = set()
        for item in out[:-1].split(b"\0"):
            d = sent.get(os.fsdecode(item))
            if d is None:
                return None, malformed
            ignored.add(d)
        return ignored, None

    def _prune_ignored(self, directories: list) -> tuple:
        """AD2's per-depth pruning: (kept directories, O5b notes).

        Sends this depth's admitted directories to `git check-ignore --stdin -z`
        (without --no-index, so a directory holding a tracked file is kept), in
        chunks of `_CHECK_IGNORE_CHUNK`. A directory holding its own `.git` entry
        is a boundary: it is judged by the outer repository, its descendants are
        never sent. The first failure or malformed answer ends git use for the
        run; prunes already decided stay in force (SEAL-15).
        """
        if not self._git_on:
            return directories, []
        to_send: list = []
        for d in directories:
            if d.parent in self._no_git:
                self._no_git.add(d)
                continue
            to_send.append(d)
            if os.path.lexists(d / ".git"):
                self._no_git.add(d)
        ignored: set = set()
        notes: list = []
        try:
            for i in range(0, len(to_send), _CHECK_IGNORE_CHUNK):
                found, err = self._check_ignore_chunk(to_send[i : i + _CHECK_IGNORE_CHUNK])
                if err:
                    self._git_on = False
                    notes.append(
                        "Note: git-ignore rules could not be determined part-way "
                        f"through the search ({_shown(err)}); directories not yet "
                        "checked were searched without git-ignore skipping."
                    )
                    break
                ignored |= found
        except (OSError, UnicodeError, ValueError) as exc:
            self._git_on = False
            notes.append(
                "Note: git-ignore rules could not be determined part-way through "
                f"the search (git output could not be read ({exc.__class__.__name__})); "
                "directories not yet checked were searched without git-ignore skipping."
            )
        return [d for d in directories if d not in ignored], notes

    def prepare(self) -> list:
        """Walk the tree once (AD1, AD2, AD5) and build the candidates.

        Returns the O5b notes to print (empty or one line). A second call does
        nothing and returns []. KeyboardInterrupt propagates.
        """
        if self.candidates is not None:
            return []
        self._git_on = self.probe().state == "applied"
        candidates: list = []
        notes: list = []
        level = [self.root]
        while level:
            below: list = []
            for directory in level:
                entries = self._list(directory)
                if entries is None:
                    continue
                if directory != self.root and any(e.name == _VENV_MARKER for e in entries):
                    continue  # a virtual environment: listed once, then dropped
                for entry in entries:
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        if entry.name not in _SKIP_DIR_NAMES:
                            below.append(Path(entry.path))
                    elif self._is_candidate_name(entry.name):
                        candidates.append(Path(entry.path))
            level, more = self._prune_ignored(below)
            notes.extend(more)
        self.candidates = candidates
        return notes

    # -- lookups ---------------------------------------------------------

    def exists(self, name: str) -> bool:
        """True iff today's needle for `name` matches a candidate file's text.

        Precondition: prepare() has run (RuntimeError otherwise). Each
        candidate is read at most once per run; unreadable files are skipped.
        """
        if self.candidates is None:
            raise RuntimeError("ExistenceSearch.exists() called before prepare()")
        needle = self._needle(name)
        for path in self.candidates:
            if path not in self._texts:
                self._texts[path] = _read_regular_file(path)
            text = self._texts[path]
            if text is not None and needle.search(text):
                return True
        return False

    def possible_renames(self, name: str, limit: Optional[int] = None) -> tuple:
        """I18 (AD18). Up to `limit` (definition name, relative POSIX path)
        pairs whose definition name begins with `name` and is longer — a python
        `def <name>…` or a java `void <name>…(` (a JUnit method's return type,
        so a call site is never named) — sorted by relative path then line;
        plus the count not listed. Reads only the texts exists() cached.
        Precondition as exists()."""
        if self.candidates is None:
            raise RuntimeError("ExistenceSearch.possible_renames() called before prepare()")
        limit = _RENAME_HINT_LIMIT if limit is None else limit
        if self.language == "java":
            pat = re.compile(rf"\bvoid\s+({re.escape(name)}\w+)\s*\(")
        else:
            pat = re.compile(rf"def\s+({re.escape(name)}\w+)")
        found: list = []
        for path in self.candidates:
            text = self._texts.get(path)
            if text is None:
                continue
            try:
                rel = Path(path).relative_to(self.root).as_posix()
            except ValueError:
                rel = Path(path).as_posix()
            for m in pat.finditer(text):
                found.append((rel, text.count("\n", 0, m.start()), m.group(1)))
        found.sort()
        return [(d, rel) for rel, _line, d in found[:limit]], max(0, len(found) - limit)


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

def _matching_languages(base: Path) -> list[str]:
    """Languages whose markers are present in `base`, in profile-declaration order.

    The neutral profile has no markers, so this only ever returns marker-bearing
    stacks (python/java) — never 'generic'.
    """
    matched = []
    for lang, profile in LANGUAGE_PROFILES.items():
        has_file = any((base / f).exists() for f in profile["project_markers"])
        has_dir = any((base / d).is_dir() for d in profile["dir_markers"])
        if has_file or has_dir:
            matched.append(lang)
    return matched


def _pick_language(matched: list[str], where: Path) -> str:
    """Pick the winning language from `matched` (first by declaration order).

    On a tie (markers for more than one stack in the same directory — e.g. a Java
    service with a Python tooling layer) print a one-line notice so the silent
    declaration-order tie-break is visible and the user can override with
    --set-language (audit I3.3).
    """
    if len(matched) > 1:
        print(
            f"Note: markers for multiple stacks were found in {where}: "
            f"{', '.join(matched)}. Auto-detect chose '{matched[0]}' by "
            f"declaration order. Run `--set-language` to choose explicitly.",
            file=sys.stderr,
        )
    return matched[0]


def detect_language(spec_dir: Path, project_root: Optional[Path] = None) -> str:
    """Auto-detect project language from project root markers.

    If project_root is given, checks only that directory.
    Otherwise walks up from spec_dir looking for markers.
    """
    if project_root is not None:
        matched = _matching_languages(project_root)
        return _pick_language(matched, project_root) if matched else NEUTRAL_LANGUAGE

    search_dir = spec_dir.resolve()
    for _ in range(10):  # max 10 levels up
        matched = _matching_languages(search_dir)
        if matched:
            return _pick_language(matched, search_dir)
        parent = search_dir.parent
        if parent == search_dir:
            break
        search_dir = parent
    return NEUTRAL_LANGUAGE  # neutral fallback — not "python"


def get_profile(language: str) -> dict:
    """Get the language profile, falling back to the neutral 'generic' profile.

    An unknown key resolves to 'generic' (advisory checks disabled), NOT to
    'python' — falling back to Python is what silently mislabels a non-Python
    project and fires spurious advisory warnings against it.
    """
    return LANGUAGE_PROFILES.get(language, LANGUAGE_PROFILES[NEUTRAL_LANGUAGE])


# Severity and ValidationResult are imported from blueprint_common (above)
# to avoid the prior duplicate definitions. Same interface, same behaviour;
# both validators now share one canonical implementation.

# ---------------------------------------------------------------------------
# File helpers
# ---------------------------------------------------------------------------
#
# read_file and has_section are imported from blueprint_common (audit R2.1) —
# they were byte-identical local copies. validate_resolved delegates to the
# shared blueprint_common.add_resolution_checks (Set 4 AD5), as the blueprint
# validator's does, so both tiers report the same markers and questions.


def validate_resolved(content: str, filename: str, result: ValidationResult) -> None:
    """Check that all questions, decisions, and markers are resolved (C3, I10)."""
    add_resolution_checks(content, filename, result)


# validate_panel_review is imported from blueprint_common (see import block).
# The prior local copy was a pre-R10 fork that silently omitted the
# orphaned-Trajectory-row check; sharing the canonical implementation is what
# makes spec/design/tasks behave identically to SCOPE/ARCHITECTURE/PLAN (C7/R5).


# ---------------------------------------------------------------------------
# Approval helpers
# ---------------------------------------------------------------------------
#
# The approval-detection constants and check_approval now live in
# blueprint_common (audit R2.1); approve_document below scopes its rewrites via
# the shared approval_section_bounds. Hash comparison routes through the shared
# blueprint_common.verify_content_hash; content_for_hashing / compute_content_hash
# are likewise imported, so the approval-hash grammar cannot drift between the
# two validators.


# check_approval and _resolve_marker_root_and_key are imported from
# blueprint_common (audit R2.1) — both validators shared byte-identical copies.


def approve_document(
    file_path: Path,
    *,
    task_tick: bool = False,
    project_root: Optional[Path] = None,
    approval_writes: Optional[ApprovalWrites] = None,
) -> bool:
    """Mark a document as approved (thin wrapper over the shared core, audit 3.5a).

    Delegates to ``blueprint_common.approve_document``. The SDD side has no
    producer hook (the PLAN.md per-CFC hash refresh is blueprint-only), so this
    passes ``content_transform=None`` and forwards the Phase-4 ``task_tick``
    carve-out. Signature is preserved byte-for-byte so all in-process callers and
    tests keep working; see the core for the full contract (R1.5 / R2.6).

    Unit C0 (AD12): with ``approval_writes`` the core's ``content_transform`` is
    the composed race check (``verify_judged_transform``) then the approval
    writes (binding lines, override record). Without it — every direct caller
    and test — behaviour is exactly as before. Under ``--task-tick`` the CLI
    passes no writes (AC-3.9).
    """
    transform = None
    if approval_writes is not None:
        transform = compose_content_transforms(
            partial(verify_judged_transform, writes=approval_writes),
            partial(apply_approval_writes, writes=approval_writes),
        )
    return _approve_document_core(
        file_path,
        task_tick=task_tick,
        project_root=project_root,
        content_transform=transform,
    )


# check_previous_phase_approved is imported from blueprint_common (audit R2.1);
# the SDD phase ordering is passed in via SDD_PHASE_ORDER.
SDD_PHASE_ORDER = {"design": "spec.md", "tasks": "design.md"}

# --run-state phase map (C2): ordered (phase_label, bare_artifact_name) pairs +
# the terminal phase label (SDD has a Phase-4/Implement altitude) + the artifact
# eligible for the AD6 Phase-4 task-tick hint. A static map alongside
# SDD_PHASE_ORDER, passed into the shared derive_run_state (run_state.py).
SDD_RUN_STATE_PHASES = [("Specify", "spec.md"), ("Design", "design.md"), ("Tasks", "tasks.md")]
SDD_RUN_STATE_TERMINAL = "Implement"
SDD_RUN_STATE_TICK_HINT_ARTIFACT = "tasks.md"


def _read_plan_identifier(
    spec_dir: Path, spec_content: Optional[str] = None
) -> Optional[str]:
    """Return the in-file PLAN feature identifier ('F<n>' or 'n/a') from
    spec.md, or None if spec.md is absent/unreadable or has no identifier line.

    If ``spec_content`` (already-read spec.md text) is supplied, it is parsed
    directly — avoiding a redundant disk read on the ``validate_spec()`` path,
    which already holds the content. When reading from disk it uses
    encoding='utf-8' with an `except (OSError, UnicodeDecodeError)` guard — a
    non-UTF-8 spec.md is treated as unreadable (None), NOT decoded with
    errors='replace' (which could let the identifier line parse as garbage and
    produce a wrong result instead of cannot-cross-check). Never raises.
    """
    if spec_content is None:
        try:
            with open(resolve_artifact(spec_dir, "spec.md"), encoding="utf-8-sig") as fh:
                spec_content = fh.read()
        except (OSError, UnicodeDecodeError):
            return None
    m = PLAN_FEATURE_ID_LINE_RE.search(spec_content)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Cross-Project Derivation (CPD) field grammar
# ---------------------------------------------------------------------------
#
# A derived spec.md carries two CPD provenance fields plus an optional UCR
# stanza. The two fields are validated by `_check_cpd_fields` (I5); the
# `**Derived from:**` value also feeds `check_dir_identifier`'s derived branch
# (I4). The four field constants below (`DERIVED_FROM_LINE_RE`,
# `MASTER_CONTRACT_HASH_LINE_RE`, `MASTER_HASH_VALUE_RE`, `MASTER_HASH_UNBOUND`)
# are imported from `project_link` — the single CPD-grammar owner — so this
# authoring gate and `reconcile` (the integrator) can never drift on the field
# shapes (the value captures are loose `[^`]*`; well-formedness is decided
# downstream, so a malformed-but-present field is still detected as present).


def _extract_cpd_field_values(
    content: str,
) -> "tuple[bool, bool, Optional[str], Optional[str]]":
    """Return (has_derived_from, has_master_hash, derived_from_value,
    master_hash_value) for the CPD provenance fields in spec.md.

    A value of None means the field's line is absent; an empty string means the
    line is present with an empty backtick value (still "present"). Never raises.
    """
    df = DERIVED_FROM_LINE_RE.search(content)
    mh = MASTER_CONTRACT_HASH_LINE_RE.search(content)
    derived_from_value = df.group(1) if df else None
    master_hash_value = mh.group(1) if mh else None
    return (df is not None, mh is not None, derived_from_value, master_hash_value)


def _check_cpd_fields(
    spec_dir: Path, content: str, result: ValidationResult
) -> None:
    """Validate the `**Derived from:**` + `**Master contract hash:**` fields (I5).

    SOLE owner of the malformed-value, co-occurrence, and non-derived-dir FAILs.
    Runs BEFORE `check_dir_identifier` so well-formedness is established first.
    Implements the precedence ladder — first match wins, at most one FAIL — so a
    value that is both malformed AND mismatched yields exactly one FAIL (the
    malformed one; `check_dir_identifier`'s derived branch then short-circuits on
    the same `parse_qualified_id is None`). Never raises.

    Ladder:
      1. A CPD field present on a non-`derived` dir -> `derived-fields-on-non-derived-dir`
         (stop — the other checks are moot off a non-derived dir).
      2. Exactly one of the two fields present -> `derived-fields-incomplete`.
      3. `**Derived from:**` malformed (not a backtick-wrapped qualified id)
         -> `derived-from-malformed`.
      4. `**Master contract hash:**` neither 64-hex nor `unbound`
         -> `master-hash-malformed`.
      Both fields absent -> PASS (non-derived spec, no CPD fields expected).
    """
    (
        has_derived_from,
        has_master_hash,
        derived_from_value,
        master_hash_value,
    ) = _extract_cpd_field_values(content)

    # Both absent: nothing to validate (non-derived spec).
    if not has_derived_from and not has_master_hash:
        return

    escaped = display_safe(spec_dir.name)

    # Step 1: a CPD field on a non-derived directory. Off a non-derived dir the
    # remaining CPD checks are moot, so this is the sole FAIL.
    if not is_derived_spec(spec_dir):
        result.add(
            "derived-fields-on-non-derived-dir", False,
            f"spec directory '{escaped}' carries a CPD provenance field "
            f"(`**Derived from:**` and/or `**Master contract hash:**`) but its "
            f"name is not a derived-form directory (`<project>--F<n>-<slug>`). "
            f"Either rename the directory to the derived form, or remove the "
            f"CPD fields if this is not a cross-project derived spec.",
        )
        return

    # Step 2: co-occurrence — both fields must appear together.
    if has_derived_from != has_master_hash:
        result.add(
            "derived-fields-incomplete", False,
            "`**Derived from:**` and `**Master contract hash:**` must appear "
            "together. Add the missing field; use `unbound` for the hash if not "
            "yet reconciled against the master project.",
        )
        return

    # Step 3: `Derived from` well-formedness (backtick-wrapped qualified id).
    if parse_qualified_id(derived_from_value or "") is None:
        result.add(
            "derived-from-malformed", False,
            "`**Derived from:**` value is malformed — must be a backtick-wrapped "
            "qualified id like `project:F7` (lowercase project alias, `F`, a "
            "positive feature number with no leading zero).",
        )
        return

    # Step 4: `Master contract hash` well-formedness (64-hex or `unbound`).
    value = master_hash_value or ""
    if value != MASTER_HASH_UNBOUND and not MASTER_HASH_VALUE_RE.match(value):
        result.add(
            "master-hash-malformed", False,
            "`**Master contract hash:**` value is malformed — must be 64 "
            "lowercase hex characters (a SHA-256 digest) or the literal "
            "`unbound` if not yet reconciled against the master project.",
        )
        return


def _validate_ucr_stanza(content: str, result: ValidationResult) -> None:
    """Validate the `## Upstream Change Requests` stanza if present (I6).

    Delegates parsing to the shared `ucr.parse_ucr_stanza` (so `validate_spec.py`
    and `reconcile.py` can never drift on the grammar) and emits a FAIL for each
    structural problem: malformed UCR id, duplicate id, invalid status, missing
    required field, or a malformed `Target` qualified id. A no-op when the stanza
    is absent. The stanza's presence never causes a FAIL and never hard-halts
    validation; an `## Accepted Divergences` section may coexist. Never raises.
    """
    parsed = parse_ucr_stanza(content)
    if not parsed.present:
        return

    # Malformed ids (leading zero / `0`) — rejected at parse time, never entries.
    for raw_id in parsed.malformed_ids:
        result.add(
            "ucr-id-malformed", False,
            f"`### UCR-{display_safe(raw_id)}` has a malformed id — UCR ids use "
            f"the same canonical-decimal grammar as `### CFC-N` (a positive "
            f"integer with no leading zero).",
        )

    # Duplicate ids within this spec.
    for num in parsed.duplicate_ids:
        result.add(
            "duplicate-ucr-id", False,
            f"`### UCR-{num}` appears more than once. Each UCR id must be unique "
            f"within a single spec.",
        )

    # Missing required fields.
    for num, field_name in parsed.missing_field_ids:
        result.add(
            "ucr-missing-field", False,
            f"`### UCR-{num}` is missing the required `**{field_name}:**` field. "
            f"Each UCR entry needs Target, Status, Proposed change, and Rationale.",
        )

    # Invalid status values.
    for num in parsed.invalid_status_ids:
        result.add(
            "ucr-invalid-status", False,
            f"`### UCR-{num}` has an invalid status. Status must be one of "
            f"`open`, `applied`, or `withdrawn`.",
        )

    # Malformed `Target` qualified ids — only for entries whose Target is present
    # (a missing Target is already covered by ucr-missing-field above). The raw
    # value is backtick-wrapped on disk; strip the wrapping before the parse.
    for entry in parsed.entries:
        target = entry.target()
        if target is None:
            continue
        unwrapped = target.strip()
        if unwrapped.startswith("`") and unwrapped.endswith("`") and len(unwrapped) >= 2:
            unwrapped = unwrapped[1:-1]
        if parse_qualified_id(unwrapped) is None:
            result.add(
                "ucr-target-malformed", False,
                f"`### UCR-{entry.number}` has a malformed `**Target:**` value — "
                f"must be a backtick-wrapped qualified id like `project:F7`.",
            )


def check_dir_identifier(
    spec_dir: Path, spec_content: Optional[str] = None
) -> ValidationResult:
    """Cross-check the spec directory name against the in-file PLAN feature
    identifier (R2). Returns a ValidationResult with zero checks (PASS) or one
    FAIL check. Never raises.

    Dispatches through `classify_dirname`; the bound (number, slug) pair comes
    from `spec_dirname.parse_bound` — the single grammar-owned decomposition, so
    no second interpretation of the bound form lives here. Names embedded in
    messages are escaped via `spec_dirname.display_safe` so a control char in a
    directory name cannot spoof the validator's stdout. Feature-number
    comparison is numeric (so a non-canonical `F03` identifier vs an `F3`
    directory is not a false mismatch). If `spec_content` (already-read spec.md
    text) is supplied, the identifier is parsed from it instead of re-reading
    the file. FAIL codes: dir-identifier-mismatch / missing-slug / invalid-slug
    / cannot-cross-check / derived-provenance-mismatch.
    """
    result = ValidationResult()
    name = spec_dir.name
    escaped = display_safe(name)
    category = classify_dirname(name)
    hash_safe = (
        "Renaming a spec directory does not invalidate any existing approval or "
        "content hash."
    )

    if category == "derived":
        # Derived form `<project>--F<n>-<slug>` (I4). Coherence between the
        # directory's encoded provenance and the in-file `**Derived from:**`
        # line. The directory decomposition is grammar-owned by
        # `project_link.parse_derived_dirname`; the malformed-value, co-occurrence
        # and non-derived-dir FAILs are owned by `_check_cpd_fields` (I5), so this
        # branch never re-emits them.
        content = spec_content
        if content is None:
            content = read_file(resolve_artifact(spec_dir, "spec.md")) or ""
        dir_parsed = parse_derived_dirname(name)
        # Classification (`classify_dirname` -> "derived") and decomposition
        # (`parse_derived_dirname`) now share ONE compiled grammar
        # (`spec_dirname.DERIVED_DIRNAME_PATTERN`), so a "derived" category
        # implies a non-None parse. Guard the unpack anyway: defence-in-depth so
        # any future grammar skew surfaces as a clean FAIL instead of a
        # `TypeError` raised mid-validation.
        if dir_parsed is None:
            result.add(
                "derived-provenance-mismatch", False,
                f"spec directory '{escaped}' classifies as derived but cannot be "
                f"decomposed into `<project>--F<n>-<slug>`. {hash_safe}",
            )
            return result
        dir_project, dir_number, _dir_slug = dir_parsed

        (
            has_derived_from,
            _has_master_hash,
            derived_from_value,
            _master_hash_value,
        ) = _extract_cpd_field_values(content)

        # Step 1 — well-formedness short-circuit. A malformed (or absent-value)
        # `**Derived from:**` is already FAILed by `_check_cpd_fields`
        # (`derived-from-malformed` / `derived-fields-incomplete`); this branch
        # returns WITHOUT a second FAIL so a both-malformed-and-mismatched value
        # yields exactly one FAIL through the full `validate_spec()` path (I5).
        parsed_from = (
            parse_qualified_id(derived_from_value)
            if has_derived_from and derived_from_value is not None
            else None
        )

        # Step 2 — presence: the `**Derived from:**` line is absent entirely.
        if not has_derived_from:
            result.add(
                "derived-provenance-mismatch", False,
                f"spec directory '{escaped}' uses the derived form but the "
                f"`**Derived from:**` line is missing. A derived spec records its "
                f"master-project provenance on a `**Derived from:** "
                f"`<project>:F<n>`` line. {hash_safe}",
            )
            return result

        # Malformed value -> owned by `_check_cpd_fields`; do not double-FAIL.
        if parsed_from is None:
            return result

        from_project, from_number = parsed_from

        # Step 3 — identifier must be `n/a` (provenance is on the Derived from line).
        identifier = _read_plan_identifier(spec_dir, content)
        if identifier is not None and identifier != "n/a":
            result.add(
                "derived-provenance-mismatch", False,
                f"spec directory '{escaped}' uses the derived form, so its "
                f"`**PLAN feature identifier:**` must be `n/a` (provenance lives on "
                f"the `**Derived from:**` line), but it is '{display_safe(identifier)}'. "
                f"Set the identifier to `n/a`. {hash_safe}",
            )
            return result

        # Step 4 — project mismatch.
        if from_project != dir_project:
            result.add(
                "derived-provenance-mismatch", False,
                f"spec directory '{escaped}' encodes master project "
                f"'{display_safe(dir_project)}' but `**Derived from:**` names "
                f"'{display_safe(from_project)}'. Make the directory project prefix "
                f"and the Derived from project match. {hash_safe}",
            )
            return result

        # Step 5 — number mismatch.
        if from_number != dir_number:
            result.add(
                "derived-provenance-mismatch", False,
                f"spec directory '{escaped}' encodes feature F{dir_number} but "
                f"`**Derived from:**` names F{from_number}. Make the directory "
                f"feature number and the Derived from feature number match. "
                f"{hash_safe}",
            )
            return result

        # Step 6 — all checks clear -> PASS (no check added).
        return result

    if category == "bare":
        # Bare token F<n>. Suggest the CANONICAL bound rename: parse_feature_number
        # strips a leading zero (F03 -> 3). Feature 0 (F0/F00) has no valid bound
        # form (the bound grammar is F[1-9]\d*), so steer those to n>=1 or a bare
        # standalone slug rather than the impossible 'F0-<slug>'.
        num = parse_feature_number(name)
        if num and num >= 1:
            result.add(
                "missing-slug", False,
                f"spec directory '{escaped}' is missing a slug. Rename it to "
                f"'F{num}-<slug>' (e.g. 'F{num}-checkout-flow'). To generate a "
                f"slug from the feature title, run:\n  {SLUGIFY_CLI_HINT}\n{hash_safe}",
            )
        else:
            result.add(
                "missing-slug", False,
                f"spec directory '{escaped}' is missing a slug and implies feature "
                f"number 0, which is not a valid feature number (bound names start "
                f"at F1). Rename it to 'F<n>-<slug>' with n >= 1 for a PLAN-bound "
                f"feature, or to a bare '<slug>' for a standalone feature. To "
                f"generate a slug, run:\n  {SLUGIFY_CLI_HINT}\n{hash_safe}",
            )
        return result
    if category == "invalid":
        result.add(
            "invalid-slug", False,
            f"spec directory '{escaped}' is not a valid name. Valid forms are "
            f"'F<n>-<slug>' (bound, e.g. 'F3-checkout-flow') or '<slug>' "
            f"(standalone, e.g. 'cli-notes-app') where <slug> is lowercase "
            f"kebab-case, max 50 characters. To generate a slug, run:\n  {SLUGIFY_CLI_HINT}\n"
            f"{hash_safe}",
        )
        return result

    # "bound" or "standalone": the decision depends on the in-file identifier.
    identifier = _read_plan_identifier(spec_dir, spec_content)
    if identifier is None:
        result.add(
            "cannot-cross-check", False,
            "cannot read the PLAN feature identifier from spec.md. Ensure spec.md "
            "has a '**PLAN feature identifier:**' line with its value filled in — "
            "`F<n>` for a PLAN-bound feature or `n/a` for a standalone feature. "
            "The spec template ships with the literal placeholder `F<n>`; replace "
            "it with your feature number or `n/a`. (If spec.md is missing "
            "entirely, approve the spec phase first.)",
        )
        return result

    if category == "bound":
        dir_num, slug = parse_bound(name)  # name is classified bound -> never None
        if identifier == "n/a":
            result.add(
                "dir-identifier-mismatch", False,
                f"spec directory '{escaped}' uses the bound form (implying PLAN "
                f"feature F{dir_num}) but the in-file identifier is 'n/a'. "
                f"Decision: if this feature is part of a blueprint/PLAN.md, set "
                f"the in-file identifier to `F{dir_num}`; if it is standalone, "
                f"rename the directory to the bare slug '{slug}'. {hash_safe}",
            )
        else:
            id_num = int(identifier[1:])  # identifier is 'F<digits>' (n/a handled above)
            if id_num != dir_num:
                result.add(
                    "dir-identifier-mismatch", False,
                    f"spec directory '{escaped}' implies feature F{dir_num} but the "
                    f"in-file identifier is '{identifier}'. Rename the directory to "
                    f"'F{id_num}-{slug}' or correct the in-file identifier. {hash_safe}",
                )
            # else same feature number -> PASS (no check added)
        return result

    # category == "standalone"
    if identifier != "n/a":
        id_num = int(identifier[1:])
        result.add(
            "dir-identifier-mismatch", False,
            f"spec directory '{escaped}' uses the standalone form but the in-file "
            f"identifier is '{identifier}'. Decision: if this feature is part of a "
            f"blueprint/PLAN.md, rename the directory to 'F{id_num}-{escaped}'; "
            f"if it is standalone, change the in-file identifier to `n/a`. {hash_safe}",
        )
    return result


# ---------------------------------------------------------------------------
# Phase validators
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Unit C0 R7: every cited AC label resolves to a definition in spec.md (AD18)
# ---------------------------------------------------------------------------

AC_DEFINITION_RE = re.compile(r"^[-*+] \*\*AC-(\d+)\.(\d+)\*\*(?=\s|$)", re.MULTILINE)
AC_CITATION_RE = re.compile(r"(?<![\w.-])AC-(\d+)\.(\d+)(?![\w]|\.\d)")
# Aliases of the shared grammar in cfc_parser.py (Set 4 AD1): moved there verbatim.
_FENCE_OPEN_RE = FENCE_OPEN_PATTERN
_CODE_SPAN_RE = CODE_SPAN_PATTERN
_AC_DEF_TOKEN_RE = re.compile(r"^[-*+] \*\*AC-\d+\.\d+\*\*")
_AC_ROUTE = (
    "Route out: define the label in spec.md, fix the citation, or quote it in a "
    "code span; that fix is a mechanical edit eligible for "
    "`panel-review-modes.md` § When to Skip the Panel."
)


def collect_ac_definitions(spec_content: str) -> "dict[str, int]":
    """Label -> 1-based line of each unindented, line-start bold-label list item."""
    out: "dict[str, int]" = {}
    for m in AC_DEFINITION_RE.finditer(spec_content):
        label = f"AC-{m.group(1)}.{m.group(2)}"
        out.setdefault(label, spec_content.count("\n", 0, m.start()) + 1)
    return out


def collect_ac_citations(content: str, *, is_spec: bool) -> "list[tuple[str, int]]":
    """(label, 1-based line) of every citation outside fenced blocks (backtick
    or tilde), inline code spans, the `## Panel Review` section and — in
    spec.md — each definition line's leading bold token (AD18)."""
    out: "list[tuple[str, int]]" = []
    fence: "Optional[str]" = None
    in_panel = False
    for lineno, line in enumerate(content.split("\n"), start=1):
        m = _FENCE_OPEN_RE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            continue
        if m:
            fence = m.group(1)
            continue
        if re.match(r"^##\s+", line):
            in_panel = bool(re.match(r"^##\s+Panel Review\s*$", line))
        if in_panel:
            continue
        text = line
        if is_spec:
            text = _AC_DEF_TOKEN_RE.sub("", text, count=1)
        text = _CODE_SPAN_RE.sub("", text)
        for c in AC_CITATION_RE.finditer(text):
            out.append((f"AC-{c.group(1)}.{c.group(2)}", lineno))
    return out


def check_ac_labels(spec_dir: Path, filename: str, content: str, result: ValidationResult) -> None:
    """`<file> AC labels resolve` (R7): no row when nothing is defined or cited
    (AC-7.4); a WARN when spec.md defines no labels but the file cites some
    (AC-7.5); otherwise a FAIL listing each dangling `label:line` (AC-7.3) or
    a PASS. Only a label's existence is checked (AC-7.6 known limit)."""
    is_spec = strip_artifact_prefix(filename) == "spec.md"
    if is_spec:
        spec_content = content
    else:
        spec_content = read_file(resolve_artifact(spec_dir, "spec.md")) or ""
    defs = collect_ac_definitions(spec_content)
    cites = collect_ac_citations(content, is_spec=is_spec)
    check = f"{filename} AC labels resolve"
    if not defs:
        if cites:
            labels = ", ".join(sorted({label for label, _ in cites}))
            result.add(
                check, False,
                f"cites {labels}, but spec.md defines no AC labels — read as "
                f"illustrative; quote another feature's label in a code span.",
                warn_only=True,
            )
        return
    dangling = [f"{label}:{line}" for label, line in cites if label not in defs]
    if dangling:
        result.add(
            check, False,
            f"dangling AC label(s) not defined in spec.md: {', '.join(dangling)}. {_AC_ROUTE}",
        )
    else:
        result.add(check, True)


def validate_spec(spec_dir: Path) -> ValidationResult:
    """Validate spec.md for required sections.

    Note: the R2 pending-review gate is NOT checked here — it is reconciled ONCE
    at dispatch level in main() (so it fires under every --phase, and an absent
    spec.md does not make the obligation vanish). See main().
    """
    result = ValidationResult()
    spec_path = resolve_artifact(spec_dir, "spec.md")
    content = read_file(spec_path)

    result.add("spec.md exists", content is not None, str(spec_path))
    if content is None:
        return result

    check_ac_labels(spec_dir, "spec.md", content, result)

    for section in SPEC_REQUIRED_SECTIONS:
        result.add(
            f"spec.md has '{section}' section",
            has_section(content, section),
        )

    # Check for at least one GIVEN/WHEN/THEN block
    has_gwt = bool(GWT_PATTERN.search(content))
    result.add(
        "spec.md has GIVEN/WHEN/THEN acceptance criteria",
        has_gwt,
        "At least one GIVEN/WHEN/THEN block expected" if not has_gwt else "",
    )

    # Check for success criteria checkboxes ([ xX] — accept uppercase, audit R2.4)
    has_checkboxes = bool(re.search(r"- \[[ xX]\]", content))
    result.add(
        "spec.md has success criteria checkboxes",
        has_checkboxes,
    )

    validate_resolved(content, "spec.md", result)
    validate_panel_review(content, "spec.md", result)

    # CFC consumer-side checks. Run after standard validation so a structurally
    # broken spec.md fails for the right reason first. See
    # documentation/CFC.md § Validator for the full ruleset.
    validate_cfc_consumer(spec_dir, content, "spec", result)

    # Cross-Project Derivation field well-formedness (I5). Runs BEFORE
    # check_dir_identifier so the malformed-value / co-occurrence / non-derived-dir
    # FAILs are established first and the derived branch never double-FAILs a
    # value it already rejected (exactly-one-FAIL precedence ladder).
    _check_cpd_fields(spec_dir, content, result)

    # UCR stanza structural validation (I6). A no-op when the
    # `## Upstream Change Requests` stanza is absent; never hard-halts.
    _validate_ucr_stanza(content, result)

    # Directory<->identifier cross-check (R2). Runs AFTER the spec.md-exists
    # early-return above, so a missing spec.md does not reach cannot-cross-check
    # via this path — only the --approve path (which has no such guard) can.
    result.checks.extend(check_dir_identifier(spec_dir, spec_content=content).checks)

    for finding in scan_for_downstream_refs(content, "spec.md", SDD_DOWNSTREAM_POLICY):
        result.add(finding.check_name, False, finding.detail, warn_only=finding.warn_only)

    add_lint_checks(result, lint_artifact(content, "spec", "spec.md"))  # Set 14 R5/R8
    return result


def validate_design(
    spec_dir: Path,
    language: str = NEUTRAL_LANGUAGE,
    *,
    exempt_own_binding: bool = False,
) -> ValidationResult:
    """Validate design.md for required sections."""
    result = ValidationResult()
    profile = get_profile(language)

    check_previous_phase_approved(spec_dir, "design", result, SDD_PHASE_ORDER)

    design_path = resolve_artifact(spec_dir, "design.md")
    content = read_file(design_path)

    result.add("design.md exists", content is not None, str(design_path))
    if content is None:
        return result

    check_upstream_bindings(
        spec_dir, "design.md", content, result, exempt_own_binding=exempt_own_binding
    )
    check_ac_labels(spec_dir, "design.md", content, result)

    for section in DESIGN_REQUIRED_SECTIONS:
        result.add(
            f"design.md has '{section}' section",
            has_section(content, section),
        )

    # Check for type annotations (language-aware, advisory). Skipped entirely
    # for profiles with no type_pattern (e.g. "generic") — an architecture-neutral
    # deliverable need not contain language type annotations, so the check would
    # only emit noise.
    if profile["type_pattern"] is not None:
        has_types = bool(profile["type_pattern"].search(content))
        result.add(
            f"design.md includes {profile['label']} type annotations in models/interfaces",
            has_types,
            "Expected type annotations in code blocks" if not has_types else "",
            warn_only=True,
        )

    validate_resolved(content, "design.md", result)
    validate_panel_review(content, "design.md", result)

    for finding in scan_for_downstream_refs(content, "design.md", SDD_DOWNSTREAM_POLICY):
        result.add(finding.check_name, False, finding.detail, warn_only=finding.warn_only)

    add_lint_checks(result, lint_artifact(content, "design", "design.md"))  # Set 14 R8
    return result


def validate_tasks(
    spec_dir: Path,
    language: str = NEUTRAL_LANGUAGE,
    *,
    exempt_own_binding: bool = False,
) -> ValidationResult:
    """Validate tasks.md for proper task entries."""
    result = ValidationResult()
    profile = get_profile(language)

    check_previous_phase_approved(spec_dir, "tasks", result, SDD_PHASE_ORDER)

    tasks_path = resolve_artifact(spec_dir, "tasks.md")
    content = read_file(tasks_path)

    result.add("tasks.md exists", content is not None, str(tasks_path))
    if content is None:
        return result

    check_upstream_bindings(
        spec_dir, "tasks.md", content, result, exempt_own_binding=exempt_own_binding
    )
    check_ac_labels(spec_dir, "tasks.md", content, result)

    # Count task entries (fence- and comment-aware, Set 4 AD3)
    task_matches = iter_task_headings(content)
    result.add(
        "tasks.md has task entries (### T1:, T2:, ...)",
        len(task_matches) > 0,
        f"Found {len(task_matches)} task(s)" if task_matches else "No tasks found",
    )

    # Check for summary table
    has_summary = bool(re.search(r"\|\s*Task\s*\|.*Status\s*\|", content, re.IGNORECASE))
    result.add(
        "tasks.md has summary table with status",
        has_summary,
    )

    # Per-task field checks. These run PER TASK rather than document-wide: a
    # document-wide `re.search` passes when ANY single task carries the field,
    # silently masking other tasks that omit it. Each task body spans its
    # `### T<n>:` heading to the next task heading or the next `## ` section,
    # whichever comes first; a failing check names the offending task IDs.
    task_bodies: list[tuple[str, str]] = _collect_task_bodies(content)

    # Task records (I13) and the withdrawn skip set (AD16): a withdrawn task
    # (Status Withdrawn or Skipped) is skipped by the per-task field checks, the
    # test-naming check, the Phase 3 audit and coverage.
    records = _task_records(content)
    withdrawn_ids = frozenset(r.task_id for r in records if r.state == "withdrawn")
    live_bodies = [(tid, body) for tid, body in task_bodies if tid not in withdrawn_ids]

    def _tasks_missing(pattern):
        return [tid for tid, body in live_bodies if not pattern.search(body)]

    # Required per-task fields (FAIL). Mirrors the tasks template and the
    # "Required per-task fields" list in SKILL.md / phase-tasks.md. (Test
    # function names are checked separately, below, as an advisory warning.)
    # Each marker is matched literally (Set 4 AD9); a FAIL detail quotes a
    # task's near-miss marker and states the literal-marker rule.
    approved = _tasks_md_approved(content)
    required_task_fields = [
        ("Requirement", TASK_REQUIREMENT_FIELD_PATTERN),  # value rule: AD10
        ("Description", re.compile(r"\*\*Description:\*\*")),
        ("Files", re.compile(r"\*\*Files:\*\*")),
        ("Dependencies", re.compile(r"\*\*Dependencies:\*\*")),
        ("Parallel", re.compile(r"\*\*Parallel:\*\*")),
        ("Verification", re.compile(r"\*\*Verification:\*\*")),
    ]
    for field_name, field_pattern in required_task_fields:
        if field_name == "Requirement":
            _check_requirement_field(live_bodies, result)
            continue
        missing = _tasks_missing(field_pattern) if task_bodies else []
        result.add(
            f"tasks.md every task has **{field_name}:**",
            not missing,
            _literal_marker_detail(field_name, missing, task_bodies) if missing else "",
        )

    # Acceptance Criteria + GIVEN/WHEN/THEN, per task. The marker tightens to
    # the literal `**Acceptance Criteria:**` (AD9). On an approved tasks.md an
    # *embellished* marker (a near-miss and no literal one) is WARN with
    # APPROVED_FIX_LATER_NOTE; a *wholly missing* one stays FAIL. Both are added
    # under the one name, so --fail-keys counts it once.
    ac_missing = (
        _tasks_missing(re.compile(r"\*\*Acceptance Criteria:\*\*")) if task_bodies else []
    )
    bodies_by_id = dict(task_bodies)
    embellished = [t for t in ac_missing
                   if _near_miss_marker("Acceptance Criteria", bodies_by_id[t]) is not None]
    wholly_missing = [t for t in ac_missing if t not in embellished]
    if not ac_missing:
        result.add(AC_MARKER_CHECK, True, "")
    elif approved:
        if wholly_missing:
            result.add(AC_MARKER_CHECK, False,
                       _literal_marker_detail("Acceptance Criteria", wholly_missing, task_bodies))
        if embellished:
            result.add(AC_MARKER_CHECK, False,
                       _literal_marker_detail("Acceptance Criteria", embellished, task_bodies)
                       + " " + APPROVED_FIX_LATER_NOTE, warn_only=True)
    else:
        result.add(AC_MARKER_CHECK, False,
                   _literal_marker_detail("Acceptance Criteria", ac_missing, task_bodies))
    gwt_missing = _tasks_missing(GWT_PATTERN) if task_bodies else []
    result.add(
        "tasks.md every task's acceptance criteria use GIVEN/WHEN/THEN format",
        not gwt_missing,
        f"Missing GIVEN/WHEN/THEN in: {', '.join(gwt_missing)}" if gwt_missing else "",
    )

    # Test function/method names (language-aware) — R3/R4 FAIL for code-touching
    # tasks (force-tdd-in-phase-4). Skipped entirely for profiles with no
    # test_name_pattern (e.g. "generic"): a static site, infra, or skill-authoring
    # task is verified by a command/manual check, not an xUnit-style test function.
    # A code-touching task (Create/Modify a .py/.java — AD2) must name a test, OR
    # carry a valid sibling cross-reference (AD10), OR a reason-bearing R4 override;
    # a task touching only non-code files auto-passes. The override count and any
    # cross-reference delegations are surfaced as audit PASS checks (R4 AC#4).
    if profile["test_name_pattern"] is not None:
        failing_no_test, failing_bad_override, overrides, crossrefs = (
            _audit_test_requirements(task_bodies, profile["test_name_pattern"],
                                     skip=withdrawn_ids)
            if task_bodies else ([], [], [], [])
        )
        result.add(
            "tasks.md every task names test functions/methods",
            not failing_no_test,
            f"Missing in: {', '.join(failing_no_test)}" if failing_no_test else "",
            warn_only=False,
        )
        if failing_bad_override:
            result.add(
                "tasks.md R4 override requires non-empty reason",
                False,
                f"Empty reason in: {', '.join(failing_bad_override)}",
                warn_only=False,
            )
        if overrides:
            result.add(
                "tasks.md R4 test-exempt overrides",
                True,
                f"Count: {len(overrides)}, tasks: {', '.join(overrides)}",
            )
        if crossrefs:
            result.add(
                "tasks.md cross-reference test delegations",
                True,
                f"Count: {len(crossrefs)}, tasks: {', '.join(crossrefs)}",
            )
        for tid, body in live_bodies:
            mixed = _override_mixed_names(body, profile["test_name_pattern"])
            if mixed:
                result.add(
                    OVERRIDE_MIXED_CHECK,
                    False,
                    f"{tid}: its **Tests:** field opens with **Tests:** none — <reason> "
                    f"and also names {', '.join(mixed)}; an override declares no tests, "
                    "so remove the names or the override line",
                    warn_only=True,
                )

    # Task states (AD15, AD16): one status WARN per task at most, the withdrawn
    # PASS and reason FAIL, and the blocked-record FAIL.
    _check_task_states(records, result)
    _check_dependencies_format(records, approved, result)
    _check_summary_agreement(content, records, approved, result)
    _check_no_deferred_dispositions(content, result)

    # Requirement coverage (AD11): the union of read_requirement_ids over every
    # `**Requirement:**` field in each task body, withdrawn tasks skipped. It runs
    # when at least one body holds the field; a tasks.md with no task heading
    # keeps the check, read over the whole file.
    if task_bodies:
        req_texts = [body for tid, body in task_bodies if tid not in withdrawn_ids]
        has_req = any(TASK_REQUIREMENT_FIELD_PATTERN.search(body) for _tid, body in task_bodies)
    else:
        req_texts = [content]
        has_req = bool(TASK_REQUIREMENT_FIELD_PATTERN.search(content))
    spec_content = read_file(resolve_artifact(spec_dir, "spec.md"))
    if spec_content is not None and has_req:
        spec_reqs = set(REQUIREMENT_ID_PATTERN.findall(spec_content))
        task_reqs = _requirement_ids_in(req_texts)
        uncovered = spec_reqs - task_reqs
        if uncovered:
            missing_labels = ", ".join(f"R{r}" for r in sorted(uncovered, key=int))
            result.add(
                "tasks.md covers all requirements from spec.md",
                False,
                f"Missing tasks for: {missing_labels}",
                warn_only=True,
            )
        else:
            result.add(
                "tasks.md covers all requirements from spec.md",
                True,
                f"All {len(spec_reqs)} requirement(s) covered",
            )

    validate_resolved(content, "tasks.md", result)
    validate_panel_review(content, "tasks.md", result)

    # CFC consumer-side checks for tasks.md (Phase 3): if this feature is named
    # as the owning feature in any CFC's Enforcement prose, tasks.md must
    # contain a `[CFC-N]`-tagged task. See documentation/CFC.md.
    validate_cfc_consumer(spec_dir, content, "tasks", result)

    add_lint_checks(result, lint_artifact(content, "tasks", "tasks.md"))  # Set 14 R8
    return result


# R3 / AD8: the two stacks' test-name forms, as bare names (no backticks).
_PY_TEST_NAME = re.compile(r"test_\w+")
_JAVA_TEST_NAME = re.compile(r"test[a-zA-Z0-9]+|[a-zA-Z0-9]+Test")


def _declared_test_names(task_bodies: list, *, skip: frozenset = frozenset()) -> list:
    """I4. AD8's declared tests: the distinct backticked names matched by the
    python or java `test_name_pattern` in the `**Tests:**` field of a
    code-touching task with no R4 override. First-seen order is task order,
    then position in the field text, both patterns merged (SEAL-24). Pure."""
    patterns = [
        LANGUAGE_PROFILES[lang]["test_name_pattern"] for lang in ("python", "java")
    ]
    seen: list = []
    for tid, body in task_bodies:
        if tid in skip or not _is_code_touching(body) or _r4_override_reason(body) is not None:
            continue
        field = _extract_tests_field(body)
        hits = sorted(
            (m.start(), m.group(0)) for pat in patterns for m in pat.finditer(field)
        )
        for _pos, tok in hits:
            name = _test_name_from_token(tok)  # AD13: node-ids reduce first
            if name not in seen:
                seen.append(name)
    return seen


def _suggested_language(declared: list) -> str:
    """I5. "java" when every name matches only the java form, else "python"."""
    if declared and all(
        _JAVA_TEST_NAME.fullmatch(n) and not _PY_TEST_NAME.fullmatch(n)
        for n in declared
    ):
        return "java"
    return "python"


def _set_language_parts(spec_dir: Path) -> list:
    return [sys.executable, str(Path(__file__).resolve()), str(spec_dir)]


def _set_language_command(spec_dir: Path, language: str) -> Optional[str]:
    """I6. `<python> <abs validate_spec.py> <spec_dir> --set-language <lang>`,
    each path quoted by `display_arg`; no --project-root. None when
    `display_arg` refuses any path. Pure."""
    quoted = [display_arg(part).quoted for part in _set_language_parts(spec_dir)]
    if any(q is None for q in quoted):
        return None
    return " ".join([*quoted, "--set-language", language])


def _set_language_clause(spec_dir: Path, language: str, lead: str) -> str:
    """`<lead><command>`, or the refusal text when no command can be printed."""
    cmd = _set_language_command(spec_dir, language)
    if cmd is not None:
        return f"{lead}{cmd}"
    for part in _set_language_parts(spec_dir):
        refused = display_arg(part)
        if refused.quoted is None:
            return (
                f"No command is printed: {_shown(part)} "
                f"{display_refusal_text(part, refused.reason)}."
            )
    return f"{lead}{cmd}"  # unreachable: some part was refused


def _fallback_detail(spec_dir: Path, project_root: Path, declared: list) -> str:
    """O7's six elements, in order (DEF-05)."""
    parts = [
        "The R5 existence check was not run: the stack fell back to generic, but "
        f"tasks declare {len(declared)} test name(s) (first: `{declared[0]}`).",
        "No usable .sdd/architecture.json and no python or java marker was found "
        f"from the spec's project (searched upward from {_shown(spec_dir)}).",
    ]
    ins = inspect_config(find_config_upwards(spec_dir), LANGUAGE_PROFILES.keys())
    if ins.state == "unusable":
        parts.append(
            f"{_shown(ins.path)} was found but is unusable ({_shown(ins.reason)})."
        )
        if not ins.rewritable:
            parts.append("Fix or delete it before running the command below.")
    parts += [
        f"--project-root {_shown(project_root)} only sets where tests are searched; "
        "it does not set the stack.",
        "Fix: pass --language for one run, or persist the stack with --set-language "
        "(use generic if the project is neither python nor java).",
        "Earlier releases passed this run as skipped; it now fails so an unchecked "
        "gate cannot pass.",
        _set_language_clause(spec_dir, _suggested_language(declared), "Run: "),
    ]
    return " ".join(parts)


def _generic_source_text(spec_dir: Path, source: str) -> str:
    if source == "config":
        path = find_config_upwards(spec_dir)
        return f"persisted config {_shown(path)}" if path else "persisted config"
    if source == "auto-detect":
        return "auto-detect"
    return "--language"


@dataclass(frozen=True)
class StackMismatch:
    """DM3. What in --project-root disagrees with the spec's project.

    `sources`: ((path, language), ...), at least one entry: the --project-root
    config when it is usable, otherwise each disagreeing marker path.
    `resolved_source` is `config` or `auto-detect`, never `flag`.
    `resolved_config` is the spec-side config path iff the source is `config`.
    """

    sources: tuple
    resolved_language: str
    resolved_source: str
    resolved_config: Optional[Path]


def _stack_mismatch(
    spec_dir: Path,
    project_root: Path,
    language: str,
    source: str,
) -> Optional[StackMismatch]:
    """I7 / AD7. None when the stack came from --language, nothing in
    `project_root` disagrees, or a marker or config check raises. A usable
    --project-root config wins over its markers (R2 #7). Marker paths come from
    LANGUAGE_PROFILES, checked directly in `project_root` with the tests
    `_matching_languages` applies. Never prints (never calls _pick_language);
    never raises."""
    if source == "flag":
        return None
    try:
        cfg = arch_config_path(project_root)
        ins = inspect_config(cfg if cfg.is_file() else None, LANGUAGE_PROFILES.keys())
        sources: list = []
        if ins.state == "usable":
            if ins.language != language:
                sources.append((cfg, ins.language))
        else:
            for lang, profile in LANGUAGE_PROFILES.items():
                if lang == language:
                    continue
                for marker in profile["project_markers"]:
                    if (project_root / marker).exists():
                        sources.append((project_root / marker, lang))
                for marker in profile["dir_markers"]:
                    if (project_root / marker).is_dir():
                        sources.append((project_root / marker, lang))
        if not sources:
            return None
        resolved_config = find_config_upwards(spec_dir) if source == "config" else None
        return StackMismatch(tuple(sources), language, source, resolved_config)
    except (OSError, RuntimeError, ValueError):
        return None


def _format_stack_mismatch(mismatch: StackMismatch, spec_dir: Path) -> str:
    """O3's detail: every disagreeing source, the spec-side resolution, and
    the `run: <I6 command>` clause or its refusal form (DEF-15, SEAL-08/26)."""
    indicated = "; ".join(
        f"{_shown(path)} indicates {lang}" for path, lang in mismatch.sources
    )
    where = mismatch.resolved_source
    if mismatch.resolved_source == "config" and mismatch.resolved_config is not None:
        where += f", {_shown(mismatch.resolved_config)}"
    first_lang = mismatch.sources[0][1]
    parts = [
        f"{indicated}.",
        f"The spec's project resolves {mismatch.resolved_language} (from {where}), "
        "and the gate uses that: --project-root only sets where tests are searched.",
    ]
    spec_cfg = find_config_upwards(spec_dir)
    if spec_cfg is not None:
        ins = inspect_config(spec_cfg, LANGUAGE_PROFILES.keys())
        if not ins.rewritable:
            parts.append(f"Fix or delete {_shown(spec_cfg)} before running the command.")
    remove = ", ".join(_shown(path) for path, _lang in mismatch.sources)
    clause = _set_language_clause(spec_dir, first_lang, "run: ")
    if clause.startswith("run: "):
        parts.append(
            f"If {first_lang} is right for this spec, {clause}; otherwise ignore "
            f"this warning or remove {remove}."
        )
    else:
        parts.append(
            f"If {first_lang} is right for this spec, persist it with --set-language. "
            f"{clause} Otherwise ignore this warning or remove {remove}."
        )
    return " ".join(parts)


_RENAME_HINT_LIMIT = 3


def _not_found_detail(root: Path, renames: Optional[tuple] = None, name: str = "") -> str:
    """O6's detail for a declared test the search did not find. With `renames`
    (I18's result, passed only when it lists a candidate) it ends with AD18's
    sentence; with the root alone it is Set 5's text unchanged."""
    detail = (
        f'Not found under {_shown(root)} (see the "Not searched:" line). Next: '
        "write the test; if it was renamed, update the task's **Tests:** field; "
        "if it lives in a directory not searched, re-run with --project-root "
        "naming that directory."
    )
    if renames and renames[0]:
        items, more = renames
        listed = ", ".join(f"{d} in {_shown(f)}" for d, f in items)
        tail = f" and {more} more" if more else ""
        detail += (f" Possible rename (a definition whose name begins with {name}; it may be "
                   f"a sibling test): {listed}{tail}.")
    return detail


def validate_completion_gate(
    spec_dir: Path,
    project_root: Path,
    language: Optional[str] = None,
    strict_r5: bool = False,
    *,
    language_source: str = "flag",
    search: Optional[ExistenceSearch] = None,
    result: Optional[ValidationResult] = None,
    emit: Optional[Callable[[str], None]] = None,
) -> ValidationResult:
    """I3. R5: at the Phase-4 completion gate, verify that the test names
    declared in each code-touching task's `**Tests:**` field actually exist.

    Adds the gate's checks to `result` (a new ValidationResult when None) and
    returns it. Also re-emits the R4 override + AD10 cross-reference audits so
    both counts surface at the gate (R4 AC#4).

    A search runs when the existence loop will make at least one lookup: the
    stack has a test_name_pattern, tasks.md resolves to one readable file, and
    `_extract_test_names` returns at least one name for some code-touching task.
    Before adding its first check it sends to `emit` the header lines the
    Output contract assigns to it (O4, O5 and any O5b when a search runs, then
    the blank line, always), calling prepare() after O5. It builds an
    ExistenceSearch only when a search runs and `search` is None. `emit=None`
    discards those lines. Prints nothing itself. Missing tests WARN by default
    and FAIL under `strict_r5` (AD4). Read-only: no content hash is touched.

    `language_source` is how the stack was chosen (`flag`, `config` or
    `auto-detect`); in-process callers that pass a language are explicit (AD9).
    """
    result = ValidationResult() if result is None else result
    emit = emit if emit is not None else (lambda _line: None)
    profile = get_profile(language)
    pattern = profile["test_name_pattern"]

    # AD11 / DM5: resolve and read tasks.md on every stack, generic included.
    # Ambiguity (O9) and an unreadable or undecodable file (O9b) are in-band
    # FAILs that return before any R3 decision.
    try:
        tasks_path = resolve_artifact(spec_dir, "tasks.md")
    except ArtifactAmbiguityError as exc:
        emit("")
        paths = ", ".join(_shown(p) for p in exc.conflicting_paths)
        result.add(
            "tasks.md resolves to one file",
            False,
            f"ambiguous: {paths}; remove all but one and re-run.",
        )
        return result
    try:
        content = read_file(tasks_path)
    except (OSError, UnicodeDecodeError) as exc:
        reason = (
            "not valid UTF-8"
            if isinstance(exc, UnicodeDecodeError)
            else exc.__class__.__name__
        )
        emit("")
        result.add(
            "tasks.md is readable",
            False,
            f"{_shown(tasks_path)}: {reason}; make it readable UTF-8 text and re-run.",
        )
        return result

    if pattern is None:
        # AD8 / DM5: on generic, count the declared tests. A fallback with at
        # least one is O7's FAIL; otherwise O8's skip-PASS says what was skipped.
        emit("")
        stack = f"generic stack (from {_generic_source_text(spec_dir, language_source)})"
        if content is None:
            result.add(
                "R5: completion-gate skipped",
                True,
                f"{stack} — declared tests: unknown (no tasks.md)",
            )
            return result
        records = _task_records(content)
        withdrawn = frozenset(r.task_id for r in records if r.state == "withdrawn")
        declared = _declared_test_names(_collect_task_bodies(content), skip=withdrawn)
        if language_source == "auto-detect" and declared:
            result.add(
                "R5: completion-gate not run — stack fell back to generic",
                False,
                _fallback_detail(spec_dir, project_root, declared),
            )
        else:
            result.add(
                "R5: completion-gate skipped",
                True,
                f"{stack} — {len(declared)} declared test name(s) not checked",
            )
        _add_blocked_listing(records, None, result)
        return result

    if content is None:
        emit("")
        result.add("tasks.md exists", False, str(tasks_path))
        return result

    task_bodies = _collect_task_bodies(content)
    records = _task_records(content)
    withdrawn = frozenset(r.task_id for r in records if r.state == "withdrawn")
    # Each (task, name, blocked) the existence loop checks (I17, AD17). The
    # search trigger and the loop read this one list.
    lookups = _existence_lookups(records, pattern)
    if lookups:
        if search is None:
            search = ExistenceSearch(project_root, language)
        for line in search.header_lines():
            emit(line)
        for note in search.prepare():
            emit(note)
    emit("")

    result.add("tasks.md exists", True, str(tasks_path))

    # Re-emit the R4 override + AD10 cross-reference audits (both-gates, R4 AC#4).
    _no_test, _bad_override, overrides, crossrefs = _audit_test_requirements(
        task_bodies, pattern, skip=withdrawn
    )
    if overrides:
        result.add(
            "tasks.md R4 test-exempt overrides",
            True,
            f"Count: {len(overrides)}, tasks: {', '.join(overrides)}",
        )
    if crossrefs:
        result.add(
            "tasks.md cross-reference test delegations",
            True,
            f"Count: {len(crossrefs)}, tasks: {', '.join(crossrefs)}",
        )

    for r in records:
        if r.state == "withdrawn":
            continue
        mixed = _override_mixed_names(r.body, pattern)
        if mixed:
            result.add(
                OVERRIDE_MIXED_CHECK,
                False,
                f"{r.task_id}: its **Tests:** field opens with **Tests:** none — <reason> "
                f"and also names {', '.join(mixed)}; an override declares no tests, "
                "so remove the names or the override line",
                warn_only=True,
            )

    # R5 existence check: one exists() call per (task, name), just before its
    # line is added (AD14's choke point), so a name repeated across tasks
    # yields one line per task. A blocked task's line is WARN whatever
    # --strict-r5 says (AD17).
    unwritten: dict = {}
    for tid, name, blocked in lookups:
        found = search.exists(name)
        detail = ""
        if not found:
            items, more = search.possible_renames(name)
            detail = _not_found_detail(search.root, (items, more) if items else None, name)
        result.add(
            f"R5: test function exists — {tid}/{name}",
            found,
            detail,
            warn_only=not strict_r5 or blocked,
        )
        if blocked and not found and name not in unwritten.setdefault(tid, []):
            unwritten[tid].append(name)
    if not lookups:
        result.add(
            "R5: completion-gate — no code-touching tasks with declared tests",
            True,
            "nothing to existence-check",
        )

    _add_blocked_listing(records, unwritten, result)
    return result


def _existence_lookups(records: list, pattern) -> list:
    """I17. (task_id, name, blocked) for every name `_extract_test_names`
    returns for a code-touching task that is not withdrawn, in task then
    field order (AD17)."""
    return [
        (r.task_id, name, r.state == "blocked")
        for r in records
        if r.state != "withdrawn" and _is_code_touching(r.body)
        for name in _extract_test_names(r.body, pattern)
    ]


def _add_blocked_listing(records: list, unwritten: Optional[dict], result: ValidationResult) -> None:
    """O6c (AD17, R12). One `tasks.md blocked task listed` WARN per blocked
    task, in task order, naming its owner, trigger and capability; with
    `unwritten` (a code stack), also its declared tests that were not found.
    A missing record part prints `(not recorded)`."""
    for r in records:
        if r.state != "blocked":
            continue
        rec = r.blocked or BlockedRecord(None, None, None, ())

        def part(value):
            return _shown(value) if value else "(not recorded)"

        detail = (f"{r.task_id}: owner {part(rec.owner)}; re-evaluate when {part(rec.trigger)}; "
                  f"capability tested {part(rec.capability)}")
        names = (unwritten or {}).get(r.task_id)
        if unwritten is not None and names:
            detail += f"; declared tests not yet written: {', '.join(names)}"
        result.add("tasks.md blocked task listed", False, detail, warn_only=True)


# ---------------------------------------------------------------------------
# CFC consumer-side validation
# ---------------------------------------------------------------------------
#
# Reads `blueprint/PLAN.md`'s `## Cross-Feature Contracts` section (if present)
# and applies:
#   - Identifier-line skip rule (5 cases per CFC.md M5/P7)
#   - Spec.md THEN-line CFC tag presence (if feature is in CFC's Participating)
#   - Tasks.md checkbox CFC tag presence (if feature is in CFC's Enforcement owners)
#   - Mid-stream drift WARN (tag references CFC that no longer exists or
#     no longer lists this feature)
#
# Parser primitives — extract_cfc_section, parse_cfc_entries, CFC tag regex,
# feature-ID matcher — are imported from telescoping-sdd/scripts/cfc_parser.py
# (shared with validate_blueprint.py). The producer/consumer split for the
# cascade machinery is preserved (no `cfc_consistency.py` in v1); only the
# file-format parser is shared.

# PLAN_FEATURE_ID_LINE_RE, the task-line tag reader find_cfc_tag_occurrences
# (Set 4 AD2) and the Feature-Breakdown feature resolution all come from
# cfc_parser (the shared format owner), so the producer and consumer can't drift
# on these cross-skill seam grammars (audit R2.3). They are imported above
# (feature resolution via feature_breakdown_numbers).


def find_plan_root(spec_dir: Path) -> Optional[Path]:
    """Walk upward from spec_dir for the dir holding `blueprint/PLAN.md`.

    This locates the PLAN (the consumer's upstream), NOT the project root — do not
    confuse it with arch_config.find_project_root (imported as
    arch_find_project_root), which resolves the `.sdd/` marker root by walking up
    for .git/.sdd/specs/blueprint markers (AD3). Renamed from find_project_root to
    remove that name collision (audit R3.3).
    """
    for candidate in (spec_dir.parent, spec_dir.parent.parent):
        if candidate is None:
            continue
        if resolve_artifact(candidate / "blueprint", "PLAN.md").is_file():
            return candidate
    return None


def _parse_cfc_section(plan_content: str) -> list[dict]:
    """Return a list of CFC dicts with keys: number, participating, enforcement.

    Wraps the shared `parse_cfc_entries` from `cfc_parser` to produce the
    dict shape the consumer-side validator works with. Returns an empty list
    if no `## Cross-Feature Contracts` section is present.
    """
    section = extract_cfc_section(plan_content)
    if section is None:
        return []
    _start, _end, body = section
    entries: list[dict] = []
    for entry in parse_cfc_entries(body):
        entries.append(
            {
                "number": entry.number,
                "participating": entry.participating_features(),
                "enforcement_text": entry.fields.get("Enforcement") or "",
                "enforcement_owners": entry.enforcement_owners(),
            }
        )
    return entries


def _spec_then_line_cfc_tags(spec_content: str) -> list[int]:
    """Extract CFC numbers from `[CFC-N]` tags on THEN lines in spec.md."""
    return extract_cfc_tags(spec_content)


_UNREAD_REASONS = {
    "standalone": "unread: the spec is standalone",
    "no-plan": "unread: no blueprint/PLAN.md was found",
    "no-cfc-section": "unread: PLAN has no Cross-Feature Contracts section",
}


def _check_task_tag_binding(tasks_content: str, context: str, cfc_entries,
                            feature_number: Optional[int], result: ValidationResult) -> None:
    """I15, AD4 (R3). One WARN `tasks.md [CFC-<n>] tag binds` per CFC with an
    unbound occurrence, listing every unbound location. Occurrences on the
    Summary table's lines are exempt. `context` is one of "bound",
    "standalone", "no-plan", "no-cfc-section"; outside "bound" every
    occurrence is unread. A withdrawn task's task-line tag is read like any
    other (it binds here; only the enforcement check drops it)."""
    table = parse_summary_table(tasks_content)
    lo, hi = table.line_range if table is not None else (0, -1)
    by_number: dict = {}
    for occ in find_cfc_tag_occurrences(tasks_content):
        if lo <= occ.lineno <= hi:
            continue
        by_number.setdefault(occ.number, []).append(occ)
    entries = {e["number"]: e for e in cfc_entries}
    for n, occs in by_number.items():
        reason = _UNREAD_REASONS.get(context)
        if context == "bound":
            entry = entries.get(n)
            if entry is None:
                reason = f"unread: CFC-{n} is absent from the current PLAN"
            elif (feature_number not in entry["participating"]
                  and feature_number not in entry["enforcement_owners"]):
                reason = (f"unread: F{feature_number} is neither Participating nor an "
                          f"Enforcement owner of CFC-{n}")
        off_task = reason is None
        if reason is not None:
            unbound, has_bound = occs, False
        else:
            unbound = [o for o in occs if not o.on_task_line]
            has_bound = len(unbound) < len(occs)
            reason = "off a task line, so it binds nothing"
        if not unbound:
            continue
        seen: set = set()
        locations = []
        for o in unbound:
            if o.lineno in seen:
                continue
            seen.add(o.lineno)
            locations.append(f"line {o.lineno}: {_shown(o.line.strip())}")
        detail = f"CFC-{n}: {reason}: {'; '.join(locations)}"
        if off_task:
            detail += (" — remove the duplicate tag" if has_bound
                       else " — put the tag on the task heading line")
        result.add(f"tasks.md [CFC-{n}] tag binds", False, detail, warn_only=True)


def _enforcement_cfc_tags(tasks_content: str) -> tuple:
    """C4. (bound, withdrawn_only): `bound` maps each CFC number to True when a
    task line of a task that is not withdrawn carries it (I4); `withdrawn_only`
    maps a number carried only by withdrawn tasks' lines to the first such task."""
    withdrawn = {r.task_id for r in _task_records(tasks_content) if r.state == "withdrawn"}
    bound: set = set()
    withdrawn_only: dict = {}
    for occ in find_cfc_tag_occurrences(tasks_content):
        if not occ.on_task_line:
            continue
        if occ.task_id is not None and occ.task_id in withdrawn:
            withdrawn_only.setdefault(occ.number, occ.task_id)
        else:
            bound.add(occ.number)
    return bound, {n: t for n, t in withdrawn_only.items() if n not in bound}


def validate_cfc_consumer(
    spec_dir: Path,
    artifact_content: str,
    phase: str,
    result: ValidationResult,
) -> None:
    """Apply consumer-side CFC checks based on the artifact phase.

    phase ∈ {"spec", "tasks"}. The "design" phase has no validator-level CFC
    checks (design fidelity is panel-side judgement per CFC.md).
    """
    # Parse the identifier line from spec.md, which is the binding signal.
    spec_path = resolve_artifact(spec_dir, "spec.md")
    spec_content = read_file(spec_path)
    if spec_content is None:
        return

    # Derived-spec exemption (I7). A derived-form directory is exempt from ALL
    # `n/a`-standalone CFC-coherence behaviors (the `n/a`+active-CFC WARN AND the
    # `n/a`+stale-`[CFC-N]`-tag WARN) and from local-PLAN feature-id resolution:
    # its provenance lives in the master project's PLAN, not the local one. Gate
    # on the SHARED `is_derived_spec` predicate (NOT the identifier value) so this
    # exemption and the I4 derived branch can never drift on what "derived" means.
    # A derived spec legitimately carries `identifier == "n/a"`.
    if is_derived_spec(spec_dir):
        return

    id_match = PLAN_FEATURE_ID_LINE_RE.search(spec_content)
    identifier = id_match.group(1) if id_match else None

    plan_root = find_plan_root(spec_dir)
    plan_content = (
        read_file(resolve_artifact(plan_root / "blueprint", "PLAN.md")) if plan_root else None
    )
    has_cfc_section = bool(plan_content and CFC_HEADER_RE.search(plan_content))

    # M5 / P7 / Q11 skip rule.
    if identifier is None:
        # Line absent entirely → FAIL.
        result.add(
            "spec.md PLAN feature identifier line",
            False,
            "spec.md missing required `**PLAN feature identifier:**` line; "
            "use `n/a` for standalone",
        )
        return
    if identifier == "n/a":
        if phase == "tasks":
            _check_task_tag_binding(artifact_content, "standalone", [], None, result)
        if has_cfc_section:
            # Q11 — silent opt-out vector guard. passed=False+warn_only emits WARN.
            result.add(
                "spec.md PLAN feature identifier coherence",
                False,
                "spec declares `n/a` but blueprint/PLAN.md has an active "
                "Cross-Feature Contracts section. If this feature should "
                "bind to one or more CFCs, set the identifier to `F<n>`; "
                "if standalone is correct, no action needed.",
                warn_only=True,
            )
        # Decision B — n/a + stale [CFC-N] tags in spec.md guard.
        # A user downgrading from F<n> to n/a (intentional or accidental) may
        # leave stale tags in spec.md. Without this WARN the binding silently
        # dies until the producer-side orphan-tag scan picks it up at the next
        # PLAN re-approval. Emit a per-CFC WARN naming the orphaned tags.
        stale_tags = sorted(set(_spec_then_line_cfc_tags(spec_content)))
        if stale_tags:
            tag_list = ", ".join(f"[CFC-{n}]" for n in stale_tags)
            result.add(
                "spec.md `n/a` identifier with stale CFC tags",
                False,
                f"spec declares `n/a` but carries {tag_list} on THEN lines. "
                "Either restore the `F<n>` identifier so binding-checks run, "
                "or remove the stale tags. Tags on an `n/a` spec are silently "
                "ignored by the binding validator otherwise.",
                warn_only=True,
            )
        return  # n/a → skip CFC binding checks regardless of PLAN presence

    # identifier is F<n> here.
    feature_number = int(identifier[1:])

    if not plan_content:
        result.add(
            "spec.md PLAN feature identifier resolves",
            False,
            f"spec claims {identifier} binding but no blueprint/PLAN.md exists",
        )
        if phase == "tasks":
            _check_task_tag_binding(artifact_content, "no-plan", [], feature_number, result)
        return

    # Check identifier resolves to a feature in PLAN's Feature Breakdown.
    # Per P1-2: scope to the `## Feature Breakdown` section body so a `### F<n>:`
    # heading anywhere else in PLAN.md (inside `## Open Questions`, an
    # illustrative quote, a code block, etc.) does not silently satisfy the
    # resolver. Resolution goes through the shared cfc_parser helper so the
    # producer's feature operations and this consumer agree byte-for-byte (R2.3).
    plan_feature_ids = set(feature_breakdown_numbers(plan_content))
    if feature_number not in plan_feature_ids:
        result.add(
            "spec.md PLAN feature identifier resolves",
            False,
            f"PLAN feature identifier {identifier} not found in "
            f"blueprint/PLAN.md Feature Breakdown",
        )
        return

    if not has_cfc_section:
        # PLAN exists but has no CFC section → no binding checks to run; a
        # task-line tag is reported as unread (R3).
        if phase == "tasks":
            _check_task_tag_binding(artifact_content, "no-cfc-section", [], feature_number, result)
        return

    # CFC binding checks.
    cfc_entries = _parse_cfc_section(plan_content)
    binding_cfcs = [
        e for e in cfc_entries if feature_number in e["participating"]
    ]
    spec_tags = _spec_then_line_cfc_tags(spec_content)

    # Phase-1 checks: every binding CFC must have a corresponding [CFC-N] tag
    # on a THEN line in spec.md.
    if phase == "spec":
        # Per P2-3 from the post-implementation review: surface "tag in
        # wrong location" distinctly from "missing tag". A `[CFC-N]` on a
        # GIVEN/WHEN line, in a requirement header, or in body prose outside
        # an AC block is a different bug from "the author never wrote the
        # tag" and deserves its own diagnostic.
        misplaced = find_misplaced_cfc_tags(spec_content)
        # A misplaced tag still counts as "present" for the purposes of the
        # binding check below — but ALSO emit a FAIL pointing the author at
        # the correct location.
        for n, line in misplaced:
            result.add(
                f"spec.md [CFC-{n}] tag location",
                False,
                f"[CFC-{n}] appears outside an acceptance criterion THEN line "
                f"(offending line: {line!r}). Move the tag to the THEN line "
                f"of the AC that materially implements the contract, e.g. "
                f"`THEN <assertion> [CFC-{n}]`. Tags on GIVEN/WHEN lines, "
                f"requirement headers, body prose, or single-line GWT "
                f"compressions are not recognised as bindings.",
            )

        for entry in binding_cfcs:
            n = entry["number"]
            if n in spec_tags:
                result.add(
                    f"spec.md carries [CFC-{n}] binding tag",
                    True,
                )
            else:
                result.add(
                    f"spec.md carries [CFC-{n}] binding tag",
                    False,
                    f"feature {identifier} appears in CFC-{n}'s Participating "
                    f"features; required: `[CFC-{n}]` on a THEN line within "
                    f"**Acceptance Criteria:**",
                )

        # Mid-stream drift WARN: tags present in spec.md that no longer
        # resolve cleanly in current PLAN.
        for n in set(spec_tags):
            entry = next((e for e in cfc_entries if e["number"] == n), None)
            if entry is None:
                result.add(
                    f"spec.md [CFC-{n}] tag still resolves",
                    False,
                    f"spec.md carries `[CFC-{n}]` but CFC-{n} no longer "
                    f"exists in current PLAN.md (mid-stream drift). "
                    f"Remove the tag, or restore CFC-{n} to PLAN.md.",
                    warn_only=True,
                )
            elif feature_number not in entry["participating"]:
                result.add(
                    f"spec.md [CFC-{n}] tag still resolves",
                    False,
                    f"spec.md carries `[CFC-{n}]` but {identifier} is no "
                    f"longer in CFC-{n}'s Participating features. "
                    f"Remove the tag, or restore {identifier} to "
                    f"CFC-{n}'s Participating list.",
                    warn_only=True,
                )

    # Phase-3 checks: if this feature is an Enforcement owner of any CFC,
    # tasks.md must contain a [CFC-N]-tagged task.
    if phase == "tasks":
        # artifact_content is tasks.md here.
        tasks_tags, withdrawn_only = _enforcement_cfc_tags(artifact_content)
        _check_task_tag_binding(artifact_content, "bound", cfc_entries, feature_number, result)
        owning_cfcs = [
            e for e in cfc_entries
            if feature_number in e["enforcement_owners"]
        ]
        for entry in owning_cfcs:
            n = entry["number"]
            if n in tasks_tags:
                result.add(
                    f"tasks.md carries [CFC-{n}] enforcement task",
                    True,
                )
            elif n in withdrawn_only:
                result.add(
                    f"tasks.md carries [CFC-{n}] enforcement task",
                    False,
                    f"feature {identifier} is named in CFC-{n}'s Enforcement prose as "
                    f"artifact owner; its enforcing task {withdrawn_only[n]} is withdrawn, "
                    f"so its [CFC-{n}] tag does not count; tag a task that is not "
                    f"withdrawn with [CFC-{n}] on its task heading line or on a checkbox "
                    f"bullet in its detail block.",
                )
            else:
                result.add(
                    f"tasks.md carries [CFC-{n}] enforcement task",
                    False,
                    f"feature {identifier} is named in CFC-{n}'s Enforcement prose as "
                    f"artifact owner; tasks.md must tag the verifying task with [CFC-{n}] "
                    f"on its task heading line (### - [ ] T<k>: … [CFC-{n}]) or on a "
                    f"checkbox bullet in its detail block; a tag elsewhere in a task body, "
                    f"in the summary table, inside code or inside an HTML comment does "
                    f"not count.",
                )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _handle_decline_pending(
    spec_dir: Path, project_root: Optional[Path], decline_key: Optional[str] = None
) -> int:
    """`--decline-pending` mode (audit R3.2 — extracted from main).

    Clear this spec dir's pending-review obligations — an auditable user decision
    (logged to stdout), the validator-owned marker lifecycle (no hand-edited
    JSON). DEF-01/RI-11 v1-posture: the bypass trace is stdout-audited +
    fail-closed (the gate fires by default). Returns a process exit code.

    Unit C0 (R1): routed through the shared ``decline_pending_scoped`` with the
    SDD tier — a decline spanning more than one scope, or aimed at the other
    tier's scope, is refused (exit 4, nothing written); ``decline_key`` is the
    per-key opt-in for a vanished directory (AC-1.9).
    """
    root, spec_rel = _resolve_marker_root_and_key(spec_dir, project_root)
    restore_cmd = f"validate_spec.py {spec_dir} --restore-anchor"
    try:
        res = decline_pending_scoped(
            root, spec_rel, running_tier="sdd", decline_key=decline_key
        )
    except MarkerCorruptError as exc:
        print(
            f"Cannot decline: {exc}. The marker is corrupt; inspect or delete "
            f".sdd/pending-review.json manually."
        )
        return 1
    if res.refusal is not None:
        print(format_decline_refusal(
            res.refusal, project_root=root, target_rel=spec_rel, running_tier="sdd"
        ))
        return EXIT_DECLINE_REFUSED
    cleared, held_back, flagged = list(res.cleared), list(res.held_back), list(res.flagged)
    if not cleared and not held_back and not flagged:
        print(f"No pending-review entries found for {spec_dir}.")
        return 0
    msg, code = format_decline_output(
        cleared, held_back, flagged, restore_cmd=restore_cmd, project_root=root,
        scope=scope_of_key(decline_key) if decline_key is not None else None,
    )
    print(msg)
    return code


_CLOSE_FILE_MAP = {"spec": "spec.md", "design": "design.md", "tasks": "tasks.md"}


def _close_target(args_phase: str, spec_dir: Path, project_root: Optional[Path]):
    """The artifact for a close/reopen phase and its FILE-level marker key, as
    approve_document computes it, so the key is the one `--approve` wrote."""
    target = resolve_artifact(spec_dir, _CLOSE_FILE_MAP[args_phase])
    root, doc_rel = _resolve_marker_root_and_key(target, project_root)
    return target, root, doc_rel


def _handle_close_not_significant(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--close-not-significant` (Set 8 SI9): record the orchestrator's judgment
    that a re-stamped edit owes no upstream panel re-review, closing its open
    obligation with a record. Exit 0 (closed, or nothing open), 1 (corrupt
    marker) or 4 (refused; nothing written)."""
    target, root, doc_rel = _close_target(args.close_not_significant, spec_dir, project_root)
    return run_close_not_significant_cli(
        marker_root=root, doc_rel=doc_rel, artifact_path=target,
        phase=args.close_not_significant, source=args.source, reason=args.reason.strip(),
        validator_cmd=f"validate_spec.py {spec_dir}",
    )


def _handle_reopen_not_significant(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--reopen-not-significant` (Set 8 SI9): restore the obligation a
    not-significant close removed, so the panel's tag satisfies it. Exit 0, 1
    or 4, as for the close."""
    target, root, doc_rel = _close_target(args.reopen_not_significant, spec_dir, project_root)
    return run_reopen_not_significant_cli(
        marker_root=root, doc_rel=doc_rel, artifact_path=target,
        phase=args.reopen_not_significant, validator_cmd=f"validate_spec.py {spec_dir}",
    )


def _handle_restore_anchor(spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--restore-anchor` mode (audit R3.2 — extracted from main).

    Clear a legacy re-anchored (UNSATISFIABLE) obligation whose genuine
    `upstream-panel` tag is already archived. Content-attested — clears ONLY where
    the real tag is present (never asserts a panel ran), so it is strictly
    stronger than --decline-pending. Returns a process exit code.
    """
    root, spec_rel = _resolve_marker_root_and_key(spec_dir, project_root)
    try:
        restored = restore_anchor_for_prefix(root, spec_rel)
    except MarkerCorruptError as exc:
        print(
            f"Cannot restore: {exc}. The marker is corrupt; inspect or delete "
            f".sdd/pending-review.json manually."
        )
        return 1
    if restored:
        noun = "obligation" if len(restored) == 1 else "obligations"
        print(
            f"Restored anchor; cleared {len(restored)} satisfied {noun} "
            f"(genuine upstream-panel tag present): {', '.join(restored)}"
        )
    else:
        print(
            f"No restorable obligations for {spec_dir} (none carry a genuine "
            f"upstream-panel tag yet)."
        )
    return 0


def _handle_approve(
    args, spec_dir: Path, project_root: Optional[Path], *, marker_root: Optional[Path] = None
) -> int:
    """`--approve {spec,design,tasks}` mode (audit R3.2 — extracted from main).

    Gates on the directory↔identifier cross-check (all three targets) and, unless
    --force/--task-tick, the matching phase validator (Decision E), then stamps
    via approve_document. Returns a process exit code.

    A successful stamp then removes the approved artifact's own panel findings
    files (Set 1, R2) under the approval's marker root: `marker_root` when given
    (main() passes the value it computed once), else
    `_resolve_marker_root_and_key(spec_dir, project_root)[0]`. Without
    `--project-root` that is the root `archive_pass.py --posture-report` prints
    as `PANEL-SCRATCH: root=`; with an explicit `--project-root` that differs
    from it, the findings stay under the other root until the next loop
    re-entry clear (DK5). Removal never changes the exit code.
    """
    for stray in find_stray_sdd_dirs(spec_dir, tier="sdd", explicit_root=project_root):
        print(format_stray_sdd_warning(stray))
    file_map = {"spec": "spec.md", "design": "design.md", "tasks": "tasks.md"}
    target = resolve_artifact(spec_dir, file_map[args.approve])
    if not target.is_file():
        print(f"Error: {target} does not exist")
        return 2
    # Directory<->identifier cross-check gates ALL three approve targets
    # (spec/design/tasks). It reads the identifier from spec.md, so it runs
    # for design/tasks approvals too; a mismatch blocks approval before any
    # file is written.
    dir_check = check_dir_identifier(spec_dir)
    if not dir_check.passed:
        print(dir_check.summary())
        print(
            f"Refusing to approve {target.name}: spec-directory cross-check "
            f"FAILed. Fix the directory name or in-file identifier above."
        )
        return 1

    # Decision E (mirrored from validate_blueprint) — gate approval on the
    # matching phase validator. Approving a structurally-broken document
    # (missing sections, unresolved [TBD]s, a panel that never ran, an
    # unapproved upstream phase) silently corrupts state and recreates the
    # "approved, but next validate FAILs" 3am scenario the blueprint gate
    # exists to prevent. The design/tasks validators also run
    # check_previous_phase_approved, so this gate additionally enforces the
    # Specify -> Design -> Tasks ordering on the approve path. --force
    # overrides after the user has read the FAIL items.
    #
    # Skipped under --task-tick: that is the Phase-4 carve-out for
    # re-stamping tasks.md after ticking already-approved tasks; the content
    # was gated at the initial `--approve tasks`, and re-validating each tick
    # would risk blocking the interactive implement loop.
    pre_result = None
    if not args.force and not args.task_tick:
        if args.approve == "spec":
            pre_result = validate_spec(spec_dir)
        else:
            gate_language, _ = resolve_language(
                spec_dir,
                explicit=args.language,
                detector=detect_language,
                known_languages=list(LANGUAGE_PROFILES.keys()),
                project_root=project_root,
            )
            # The approve is about to rebind the target, so its own superseded
            # binding is exempt here (AD11); the previous phase's still FAILs.
            if args.approve == "design":
                pre_result = validate_design(spec_dir, gate_language, exempt_own_binding=True)
            else:
                pre_result = validate_tasks(spec_dir, gate_language, exempt_own_binding=True)

    # Unit C0 (AD7): the shared approval plan — AC-5.8's unstamped --task-tick
    # refusal, AC-3.8's unbindable-upstream refusal, and at first approval the
    # convergence gate or its override. Plan rows block under ANY flags;
    # --force bypasses only the phase-validator rows (AC-5.9).
    plan = plan_approval(
        target,
        directory=spec_dir,
        bare_name=file_map[args.approve],
        task_tick=args.task_tick,
        override_reason=getattr(args, "override_convergence", None),
    )
    phase_failed = pre_result is not None and not pre_result.passed
    if phase_failed or not plan.result.passed:
        combined = ValidationResult()
        combined.checks = list(pre_result.checks if pre_result is not None else []) + list(
            plan.result.checks
        )
        print(f"Refusing to approve {target.name}: validation FAILed.")
        print(combined.summary())
        if phase_failed and plan.result.passed:
            print(
                "\nFix the FAIL items above, OR re-run with --force to "
                "approve anyway (you take responsibility for the "
                "approved-but-invalid state)."
            )
        else:
            print(
                "\nThe approval-plan FAILs above (upstream stamp, task-tick, "
                "convergence gate) block under any flags; --force does not bypass them."
            )
        return 1
    if plan.result.has_warnings:
        print(plan.result.summary())

    try:
        stamped = approve_document(
            target, task_tick=args.task_tick, project_root=project_root,
            approval_writes=plan.writes,
        )
    except ApprovalRaceError as exc:
        print(f"Refusing to approve {target.name}: {exc} — changed during approval; re-run.")
        return 1
    except MarkerCorruptError as exc:
        # The document was stamped (atomic) before restamp_or_suppress hit the
        # corrupt marker — surface it cleanly instead of a traceback, and exit
        # non-zero so the operator re-records the obligation (audit R2.6).
        print(
            f"WARNING: {target} was stamped, but its re-approval obligation "
            f"was NOT recorded: {exc}. The .sdd/pending-review.json marker is "
            f"corrupt (e.g. unresolved git conflict markers). Fix it and "
            f"re-run --approve so the obligation for this edit is recorded.",
            file=sys.stderr,
        )
        return 1
    if stamped:
        for line in plan.post_lines:
            print(line)
        # Set 1 (R2): remove this artifact's own findings files. Every refusal
        # returned above; the approval is stamped, so nothing here may raise or
        # change the exit code.
        try:
            root = marker_root
            if root is None:
                root = _resolve_marker_root_and_key(spec_dir, project_root)[0]
            scope = findings_scope("sdd", Path(spec_dir).resolve())
            for line in format_findings_removal(remove_artifact_findings(root, scope, target)):
                print(line)
        except Exception:  # noqa: BLE001 - best-effort after the stamp
            pass
    # Reset-at-gate advisory (R1): only on a successful, non-task-tick stamp —
    # after the load-bearing approve_document returns. Best-effort, never raises.
    if stamped and not args.task_tick:
        emit_reset_checkpoint("sdd", args.approve)
    return 0 if stamped else 1


SDD_AUDIT_NAMES = ("spec.md", "design.md", "tasks.md")


def _is_feature_dir(d: Path) -> bool:
    """AD9: a directory is a feature dir iff its spec.md resolves to a file (an
    ambiguous NN_ prefix also marks it one, so it is reported unauditable)."""
    try:
        return resolve_artifact(d, "spec.md").is_file()
    except ArtifactAmbiguityError:
        return True


def _handle_audit(spec_dir: Path) -> int:
    """`--audit-convergence` (AD9): the feature dir itself, or else its immediate
    child feature dirs sorted by name (non-feature children ignored). Pure read."""
    if _is_feature_dir(spec_dir):
        targets = [(spec_dir, spec_dir.name)]
    else:
        targets = [
            (c, f"{c.name}") for c in sorted(spec_dir.iterdir(), key=lambda p: p.name)
            if c.is_dir() and _is_feature_dir(c)
        ]
    entries = []
    for d, label in targets:
        entries.extend(audit_directory(d, SDD_AUDIT_NAMES, label=label))
    text, code = format_audit_report(entries)
    print(text)
    return code


def _guard_override_convergence(args) -> None:
    """AC-6.2 / AD8: `--override-convergence` is a modifier of `--approve`, and a
    blank reason, or one that sanitises to empty, exits 2 before any read."""
    reason = getattr(args, "override_convergence", None)
    if reason is None:
        return
    if not args.approve:
        print("Error: --override-convergence is only valid with --approve")
        sys.exit(2)
    try:
        sanitize_override_reason(reason)
    except ValueError:
        print(
            'Error: --override-convergence needs a non-empty reason: '
            '--override-convergence "<reason>"'
        )
        sys.exit(2)


def _handle_set_language(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--set-language` mode (audit R3.2 — extracted from main).

    The single, explicit write path for the declare-once store. Deliberately
    separate from --approve — it touches NO content hash and does NOT run during
    approval, so it cannot collide with the CFC cascade. Returns a process exit
    code.
    """
    root = arch_find_project_root(spec_dir, project_root)
    try:
        written = write_arch_config(
            root,
            args.set_language,
            list(LANGUAGE_PROFILES.keys()),
            source="user",
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Persisted stack '{args.set_language}' to {written}")
    return 0


def _handle_set_posture(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--set-posture` mode (Unit D, I4). Persist the rigour posture beside the
    stack in `.sdd/architecture.json` and exit. Touches no content hash and no
    pending-review marker. An existing file that cannot be merged safely is
    refused (exit 2) and left unchanged."""
    root = arch_find_project_root(spec_dir, project_root)
    try:
        written = write_posture(root, args.set_posture)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Persisted posture '{args.set_posture}' to {written}")
    return 0


def _handle_run_state(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--run-state` mode. Read-only, out-of-band, always returns 0. [C2/I5; AD11-L2]

    Resolves the marker root, builds the SDD phase list, calls the shared
    `derive_run_state` + `format_run_state`, prints, returns 0. When `--output
    json` was passed, first prints a one-line notice that `--run-state` emits text
    only this cycle (AD9/Q1).

    Layer 2 of the never-crash contract (AD11): a broad `except Exception`
    backstop wraps the ENTIRE body — marker-root resolution (which can raise from
    `arch_find_project_root` / `Path.resolve`), the phase-list build,
    `derive_run_state`, `format_run_state`, AND the print — so NOTHING runs
    outside the guard and no missed exception can break the always-exit-0
    contract. It never delegates the exit to `run_cli_failclosed` (which would
    exit non-zero on `ArtifactAmbiguityError`). The backstop line is a HARDCODED,
    exception-text-free static string: it does NOT interpolate `str(e)` or any
    caught-exception text (at the backstop `RunState`/formatted text may not
    exist and the line is outside `format_run_state`'s per-field `_sanitize`
    guarantee, so interpolating would reopen the control-char/newline spoof
    channel AD14 closes). Both prints are `BrokenPipeError`-guarded via
    the shared `safe_print` (AD11-E).
    """
    try:
        marker_root = _resolve_marker_root_and_key(spec_dir, project_root)[0]
        if getattr(args, "output", "text") == "json":
            safe_print("note: --run-state emits text only this cycle")
        for stray in find_stray_sdd_dirs(spec_dir, tier="sdd", explicit_root=project_root):
            safe_print(format_stray_sdd_warning(stray))
        state = derive_run_state(
            tier="sdd",
            artifact_dir=spec_dir,
            project_root=marker_root,
            phases=SDD_RUN_STATE_PHASES,
            terminal_phase_label=SDD_RUN_STATE_TERMINAL,
            tick_hint_artifact=SDD_RUN_STATE_TICK_HINT_ARTIFACT,
        )
        safe_print(format_run_state(state))
        return 0
    except Exception:
        safe_print(
            "run-state: unable to derive a summary; run the full validator "
            "(validate_spec.py <dir>) for details"
        )
        return 0


def _emit_line(text: str) -> None:
    """Write one gate line to the current stdout and flush it (AD10)."""
    print(text, flush=True)


class _StreamingResult(ValidationResult):
    """C5. A ValidationResult that emits each check's `summary()` line the
    moment it is added, so a killed run keeps every line already decided."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        super().__init__()
        self._emit = emit

    def add(self, name: str, passed: bool, detail: str = "", warn_only: bool = False) -> None:
        super().add(name, passed, detail, warn_only)
        one = ValidationResult()
        one.checks.append(self.checks[-1])
        self._emit(one.summary())


def _handle_completion_gate(args, spec_dir: Path, project_root: Path) -> int:
    """I8. `--completion-gate` mode (R5). Reads `args.language` and
    `args.strict_r5` only. Resolves the stack from the spec's project through
    `_resolve_run_language(args, spec_dir, None)` — the call plain validation
    makes, so R5 cannot drift from R3/R4 on the stack — then runs the
    test-existence cross-check under `project_root`.

    Every line is flushed as soon as it is known, in the Output contract's
    order, and the verdict is the last statement: an interrupted run never
    prints one (no signal handler, no printing `finally`). Returns 1 if
    anything FAILed, else 0 (missing tests WARN by default, FAIL under
    `--strict-r5`)."""
    result = run_completion_gate(
        spec_dir, project_root, language=args.language,
        strict_r5=args.strict_r5, result=_StreamingResult(_emit_line),
        emit=_emit_line,
    )
    _emit_line("")
    # Reset-at-gate advisory (R1): terminal, list-free variant — only on a
    # passing gate (WARN-only counts as passed), just above the verdict.
    if result.passed:
        emit_reset_checkpoint("sdd", "tasks", completion_gate=True)
    _emit_line(gate_verdict(result))
    return 0 if result.passed else 1


def run_completion_gate(
    spec_dir: Path,
    project_root: Path,
    *,
    language: Optional[str] = None,
    strict_r5: bool = False,
    result: Optional[ValidationResult] = None,
    emit: Optional[Callable[[str], None]] = None,
) -> ValidationResult:
    """I10. The completion gate's checks, without its verdict or advisory.

    Resolves the stack from the spec's project via `resolve_language` with
    `language` as the explicit choice; sends the `Completion gate:` and
    `Language:` header lines to `emit` (`None` discards them); adds the
    stack-mismatch WARN; then runs `validate_completion_gate` into `result`
    (a new ValidationResult when None) and returns it. Prints nothing itself;
    read-only. Shared by `--completion-gate` and the Done check (Set 15)."""
    emit = emit if emit is not None else (lambda _line: None)
    result = ValidationResult() if result is None else result
    # R2 / AD6: the stack comes from the spec's project, exactly as plain
    # validation resolves it; --project-root only sets the search root.
    language, language_source = resolve_language(
        spec_dir,
        explicit=language,
        detector=detect_language,
        known_languages=list(LANGUAGE_PROFILES.keys()),
        project_root=None,
    )
    emit(f"Completion gate: {_shown(spec_dir)}")
    emit(f"Language:        {language} (from {language_source})")
    # O3 (AD7): the one check added before the gate function runs, so it
    # streams in the header block, right after O2.
    mismatch = _stack_mismatch(spec_dir, project_root, language, language_source)
    if mismatch is not None:
        result.add(
            "Stack: --project-root disagrees with the spec's project",
            False,
            _format_stack_mismatch(mismatch, spec_dir),
            warn_only=True,
        )
    validate_completion_gate(
        spec_dir, project_root, language, strict_r5=strict_r5,
        language_source=language_source, result=result, emit=emit,
    )
    return result


def gate_verdict(result: ValidationResult) -> str:
    """I10. The completion gate's verdict line for `result`, exactly as
    `--completion-gate` prints it."""
    if result.passed and not result.has_warnings:
        return "Completion gate passed."
    if result.passed:
        return "Completion gate passed with warnings. Review WARN items above."
    return "Completion gate failed. See FAIL items above."


def _resolve_run_language(args, spec_dir: Path, project_root: Optional[Path]):
    """(language, source) for this run: explicit flag > persisted config >
    marker auto-detect (which itself falls back to the neutral profile)."""
    return resolve_language(
        spec_dir,
        explicit=args.language,
        detector=detect_language,
        known_languages=list(LANGUAGE_PROFILES.keys()),
        project_root=project_root,
    )


_PHASE_LABELS = {
    "spec": "Spec (spec.md)",
    "design": "Design (design.md)",
    "tasks": "Tasks (tasks.md)",
}


def _phase_results(
    args, spec_dir: Path, project_root: Optional[Path], *, under_review: Optional[str] = None
):
    """Run the requested phase validators and return `[(phase_key, result)]`.

    Phase-`all` semantics: a phase whose artifact does not exist yet is skipped.
    Shared by the default validation run, `--fail-keys` (Unit D, I4) and
    `--pre-panel` (Set 14, AD12). It does NOT reconcile pending-review, so it
    reads and writes no marker and no lock.

    With `under_review` set, only that phase and the phases before it run; the
    phase under review runs even when its file is missing (its `<file> exists`
    FAIL), and a missing upstream phase is skipped.
    """
    language, _source = _resolve_run_language(args, spec_dir, project_root)
    validators = {
        "spec": lambda d: validate_spec(d),
        "design": lambda d: validate_design(d, language),
        "tasks": lambda d: validate_tasks(d, language),
    }
    order = list(validators)
    out = []
    for phase_key, validator in validators.items():
        _bare = "spec.md" if phase_key == "spec" else f"{phase_key}.md"
        if under_review is not None:
            if order.index(phase_key) > order.index(under_review):
                continue
            if phase_key != under_review and not resolve_artifact(spec_dir, _bare).exists():
                continue
            out.append((phase_key, validator(spec_dir)))
            continue
        if args.phase not in ("all", phase_key):
            continue
        # In "all" mode, skip phases whose files don't exist yet
        expected_file = resolve_artifact(spec_dir, _bare)
        if args.phase == "all" and not expected_file.exists():
            continue
        out.append((phase_key, validator(spec_dir)))
    return out


def _handle_pre_panel(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--pre-panel <phase>` mode (Set 14, R9, AD12, I7). Validate the artifact
    under review and the existing artifacts upstream of it, read the
    pending-review obligations without reconciling them, class each check by
    who resolves it and print the report with a closing `PRE-PANEL:` line.
    Writes nothing: no reconcile, marker, lock or advisory. Exit 0 with no
    DRAFTER item, 1 with any, 3 when a validator or the readout raises."""
    use_json = args.output == "json"
    phase = args.pre_panel
    try:
        language, language_source = _resolve_run_language(args, spec_dir, project_root)
        results = _phase_results(args, spec_dir, project_root, under_review=phase)
        root, spec_rel = _resolve_marker_root_and_key(spec_dir, project_root)
        pending = pending_review_readout(
            root,
            spec_rel,
            decline_cmd=f"validate_spec.py {spec_dir} --decline-pending",
            restore_cmd=f"validate_spec.py {spec_dir} --restore-anchor",
            running_tier="sdd",
        )
        bare = "spec.md" if phase == "spec" else f"{phase}.md"
        file_name = resolve_artifact(spec_dir, bare).name
        labels = {k: _PHASE_LABELS[k] for k, _r in results}
        if pending.checks:
            labels["pending-review"] = "Pending-review"
        report = classify_pre_panel(results, pending, phase, labels, file_name)
        text, code = render_pre_panel(report, use_json=use_json)
    except Exception as exc:  # noqa: BLE001 — fail closed, never a traceback
        print(f"error: --pre-panel could not validate ({exc.__class__.__name__})")
        return 3
    if not use_json:
        print(f"Validating: {spec_dir}")
        print(f"Language:   {language} (from {language_source})\n")
    print(text)
    return code


def _handle_fail_keys(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """`--fail-keys` mode (Unit D, AD6 / I4). Print the multiset of FAIL check
    names, approval-state names excluded, as sorted `FAIL-KEY: <count> <key>`
    lines, and exit 0. Read-only: no reconcile, no marker, no lock, and it is
    dispatched before the cruft sweep is registered. Any validator exception
    exits 3 with a one-line error and no FAIL-KEY line."""
    try:
        results = [r for _k, r in _phase_results(args, spec_dir, project_root)]
        lines = fail_key_lines(fail_key_counts(results))
    except Exception as exc:  # noqa: BLE001 — fail closed, never a traceback
        print(f"error: --fail-keys could not validate ({exc.__class__.__name__})")
        return 3
    for line in lines:
        print(line)
    return 0


def _run_validation(args, spec_dir: Path, project_root: Optional[Path]) -> int:
    """Default mode: validate the requested phase(s), reconcile pending-review,
    print the summary (audit R3.2 — extracted from main). Returns a process exit
    code (1 if anything FAILed, else 0)."""
    # Resolve the stack via the shared resolver: explicit flag > persisted config
    # > marker auto-detect (which itself falls back to the neutral profile). This
    # is the SAME code path any other consumer uses, so the prose layer and the
    # script layer cannot drift to different answers.
    language, language_source = _resolve_run_language(args, spec_dir, project_root)
    use_json = args.output == "json"

    if not use_json:
        print(f"Validating: {spec_dir}")
        print(f"Language:   {language} (from {language_source})\n")

    all_passed = True
    has_any_warnings = False
    json_output: dict = {
        "spec_dir": str(spec_dir),
        "language": language,
        "language_source": language_source,
        "phases": {},
    }

    for phase_key, result in _phase_results(args, spec_dir, project_root):
        label = _PHASE_LABELS[phase_key]

        if not result.passed:
            status = "FAILED"
        elif result.has_warnings:
            status = "PASSED (with warnings)"
        else:
            status = "PASSED"

        if use_json:
            json_output["phases"][phase_key] = {
                "status": status,
                "checks": result.to_dict(),
            }
        else:
            print(f"{label}: {status}")
            print(result.summary())
            print()

        if not result.passed:
            all_passed = False
        if result.has_warnings:
            has_any_warnings = True

    # R2 (dispatch-level): reconcile pending-review ONCE for this spec dir,
    # regardless of --phase (so --phase design/tasks can't bypass the gate, and
    # an absent spec.md doesn't make a design/tasks obligation vanish). Surfaced
    # as a top-level `pending_review` result — uniform with validate_blueprint.
    root, spec_rel = _resolve_marker_root_and_key(spec_dir, project_root)
    pending_result = reconcile_to_result(
        root,
        spec_rel,
        decline_cmd=f"validate_spec.py {spec_dir} --decline-pending",
        restore_cmd=f"validate_spec.py {spec_dir} --restore-anchor",
        running_tier="sdd",
    )
    if pending_result.checks:
        if use_json:
            json_output["pending_review"] = pending_result.to_dict()
        else:
            print(
                f"Pending-review: "
                f"{'FAILED' if not pending_result.passed else 'PASSED'}"
            )
            print(pending_result.summary())
            print()
        if not pending_result.passed:
            all_passed = False

    # Set 1 (R5, R6): advisory warnings. They never enter a ValidationResult,
    # so neither `result` nor the exit code changes.
    stray_dirs = find_stray_sdd_dirs(spec_dir, tier="sdd", explicit_root=project_root)
    gaps = find_gitignore_gaps(root)
    if use_json:
        advisories = advisory_records(stray_dirs, gaps)
        if advisories:
            json_output["advisories"] = advisories
    else:
        for stray in stray_dirs:
            print(format_stray_sdd_warning(stray))
        if gaps is not None:
            print(format_gitignore_warning(gaps))
        if stray_dirs or gaps is not None:
            print()

    if use_json:
        if all_passed and not has_any_warnings:
            json_output["result"] = "passed"
        elif all_passed:
            json_output["result"] = "passed_with_warnings"
        else:
            json_output["result"] = "failed"
        print(json.dumps(json_output, indent=2))
    else:
        if all_passed and not has_any_warnings:
            print("All validations passed.")
        elif all_passed and has_any_warnings:
            print("All validations passed with warnings. Review WARN items above.")
        else:
            print("Some validations failed. See FAIL items above.")

    return 1 if not all_passed else 0


def main():
    parser = argparse.ArgumentParser(
        description="Validate spec-driven development artifacts.",
        epilog="Example: python validate_spec.py specs/F1-checkout-flow/",
    )
    parser.add_argument(
        "spec_dir",
        type=Path,
        help="Path to the spec directory (e.g., specs/F1-checkout-flow/)",
    )
    parser.add_argument(
        "--phase",
        choices=["spec", "design", "tasks", "all"],
        default="all",
        help="Which phase to validate (default: all existing files)",
    )
    # Mode flags are mutually exclusive: each selects a distinct operation, and
    # argparse rejects any combination (exit 2) rather than silently resolving by
    # if-ordering — e.g. `--approve spec --set-language java` previously approved
    # and silently dropped the language write (audit I3.2). --task-tick / --force
    # are modifiers of --approve, and --language modifies validation, so they stay
    # on the main parser.
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--approve",
        choices=["spec", "design", "tasks"],
        help="Approve a phase document (marks it approved with content hash)",
    )
    mode_group.add_argument(
        "--completion-gate",
        action="store_true",
        help="Phase-4 R5 mode: verify each code-touching task's declared test "
        "names actually exist in the codebase. Requires --project-root, which in "
        "this mode sets only where tests are searched; the stack comes from the "
        "spec's project. Missing tests WARN by default; add --strict-r5 to make "
        "them FAIL.",
    )
    parser.add_argument(
        "--strict-r5",
        action="store_true",
        help="With --completion-gate: a declared-but-absent test FAILs (exit 1) "
        "instead of the default WARN (only valid with --completion-gate).",
    )
    parser.add_argument(
        "--task-tick",
        action="store_true",
        help="Phase-4 task-tick re-stamp of tasks.md: suppress the re-approval "
        "reminder + pending-review marker (only valid with --approve tasks).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="With --approve: stamp even when the phase validator FAILs (you "
        "take responsibility for the approved-but-invalid state). Mirrors "
        "validate_blueprint.py's Decision-E override.",
    )
    mode_group.add_argument(
        "--decline-pending",
        action="store_true",
        help="Clear this spec dir's genuinely-owed pending-review obligations — an "
        "explicit, auditable decision to skip the upstream panel re-review. An "
        "UNSATISFIABLE obligation whose genuine panel tag is present (the panel WAS "
        "performed) is refused and routed to --restore-anchor, never mis-recorded "
        "as skipped; exit 3 if any obligation is held back or flagged.",
    )
    parser.add_argument(
        "--override-convergence",
        metavar="REASON",
        default=None,
        help="With --approve: stamp a first approval even though its panel loop did "
        "not converge, recording REASON in ## Approval. This is a user decision; "
        "confirm before running.",
    )
    parser.add_argument(
        "--decline-key",
        metavar="KEY",
        default=None,
        help="With --decline-pending: decline ONLY this one marker key (it must "
        "equal a key in .sdd/pending-review.json exactly) — for an obligation whose "
        "owning directory no longer exists. This is a user decision; confirm "
        "before running. One key per run.",
    )
    mode_group.add_argument(
        "--audit-convergence",
        action="store_true",
        help="Read-only: report every approved artifact's convergence state "
        "(converged / overridden / unconverged / no converged panel pass recorded, "
        "plus a legacy label) and a summary line; writes nothing. Exit 0 iff every "
        "non-legacy artifact is converged or overridden.",
    )
    mode_group.add_argument(
        "--close-not-significant",
        choices=['spec', 'design', 'tasks'],
        default=None,
        metavar="{spec,design,tasks}",
        help="Close this artifact's open upstream panel re-review obligation as not "
        "significant, with a record: the orchestrator's judgment, at step 3 of "
        "hash-and-cascade.md, that none of the four significance conditions holds. "
        "Requires --source and --reason. Refused (exit 4, nothing written) unless "
        "the artifact is approved with a current hash and the open obligation is "
        "the one its latest re-stamp opened.",
    )
    mode_group.add_argument(
        "--reopen-not-significant",
        choices=['spec', 'design', 'tasks'],
        default=None,
        metavar="{spec,design,tasks}",
        help="Restore the obligation a --close-not-significant removed (the user "
        "asked for the re-review after all), so the panel's upstream-panel tag "
        "satisfies it.",
    )
    parser.add_argument(
        "--source",
        choices=list(CLOSE_SOURCES),
        default=None,
        help="With --close-not-significant: the step-2 re-stamp note's source tag.",
    )
    parser.add_argument(
        "--reason",
        default=None,
        help="With --close-not-significant: one factual line (at most 200 "
        "characters) on why none of the four significance conditions holds.",
    )
    mode_group.add_argument(
        "--restore-anchor",
        action="store_true",
        help="Clear an UNSATISFIABLE pending-review obligation — a fresh "
        "reversed-order re-approval, or a legacy re-anchored marker — whose "
        "genuine `upstream-panel` tag is already present on an archived Trajectory "
        "row. Content-attested: clears ONLY when the real tag "
        "exists (never asserts a panel ran); no marker-cache editing.",
    )
    parser.add_argument(
        "--language",
        choices=list(LANGUAGE_PROFILES.keys()),
        default=None,
        help="Project language for THIS run (default: persisted config, else "
        "auto-detect). Does not persist; use --set-language to persist.",
    )
    mode_group.add_argument(
        "--set-language",
        choices=list(LANGUAGE_PROFILES.keys()),
        default=None,
        help="Persist the project's stack to .sdd/architecture.json (the "
        "declare-once store) and exit. The explicit write path for the stack.",
    )
    mode_group.add_argument(
        "--fail-keys",
        action="store_true",
        help="Read-only: print the multiset of FAIL check names (approval-state "
        "names excluded) as sorted 'FAIL-KEY: <count> <json key>' lines and exit "
        "0; exit 3 if a validator raises. No reconcile, marker or lock.",
    )
    mode_group.add_argument(
        "--pre-panel",
        choices=["spec", "design", "tasks"],
        default=None,
        help="Read-only: before an artifact's first panel pass, validate it and "
        "the artifacts upstream of it, class each FAIL as EXPECTED, USER or "
        "DRAFTER, and end with a 'PRE-PANEL:' line. Exit 0 with no DRAFTER item, "
        "1 with any, 3 if a validator raises. No reconcile, marker or lock.",
    )
    mode_group.add_argument(
        "--set-posture",
        choices=list(POSTURES),
        default=None,
        help="Persist the project's rigour posture (critical, standard or vibe) "
        "to .sdd/architecture.json, keeping the stack, and exit. Touches no "
        "content hash.",
    )
    mode_group.add_argument(
        "--run-state",
        action="store_true",
        help="Print a compact, read-only one-screen rehydration summary (current "
        "phase, per-artifact approved/hash status, open obligations, next step) "
        "and exit 0. Side-effect-free; the safe way to re-orient after a context "
        "reset. Emits text only.",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="Project root directory for language detection (default: walk up "
        "from spec_dir). In --completion-gate mode it sets only where tests are "
        "searched; the stack comes from the spec's project.",
    )
    parser.add_argument(
        "--output",
        choices=["text", "json"],
        default="text",
        help="Output format (default: text)",
    )
    args = parser.parse_args()
    # Set 8 SI9: --source and --reason belong to --close-not-significant only,
    # and the reason is checked before anything is read.
    if args.close_not_significant is not None:
        if args.source is None or args.reason is None:
            parser.error("--close-not-significant requires --source and --reason")
        reason_error = close_reason_error(args.reason)
        if reason_error is not None:
            parser.error(reason_error)
    elif args.source is not None or args.reason is not None:
        parser.error("--source and --reason are only valid with --close-not-significant")

    spec_dir = args.spec_dir.resolve()
    if not spec_dir.is_dir():
        print(f"Error: {spec_dir} is not a directory")
        sys.exit(2)

    # R7 mixed-state surfacing: a non-blocking nudge ONLY when a mixed dir is
    # actually renamer-fixable (the helper suppresses the nudge on a same-artifact
    # collision, where the validator is about to FAIL with the ambiguity detail).
    _warn = mixed_state_warning(str(args.spec_dir), spec_dir)
    if _warn:
        print(_warn)

    project_root = args.project_root.resolve() if args.project_root else None
    if project_root is not None and not project_root.is_dir():
        print(f"Error: --project-root {project_root} is not a directory")
        sys.exit(2)

    # --task-tick is the Phase-4 carve-out; it is meaningful ONLY on a tasks
    # re-stamp. Reject it anywhere else (fail-closed; Never-Do).
    if args.task_tick and args.approve != "tasks":
        print("Error: --task-tick is only valid with --approve tasks")
        sys.exit(2)
    if args.decline_key is not None and not args.decline_pending:
        print("Error: --decline-key is only valid with --decline-pending")
        sys.exit(2)
    _guard_override_convergence(args)

    # R5 completion-gate guards (AD3), mirroring the --task-tick guard's exit-2
    # behaviour. --completion-gate needs a repo root to scan; --strict-r5 only
    # modifies --completion-gate.
    if args.completion_gate and project_root is None:
        parser.error("--completion-gate requires --project-root")
    if args.strict_r5 and not args.completion_gate:
        parser.error("--strict-r5 is only valid with --completion-gate")

    # Unit C0 (AC-6.5): the audit is dispatched BEFORE the atexit registration
    # below, so the cruft sweep never runs and the audit writes nothing.
    if args.audit_convergence:
        sys.exit(_handle_audit(spec_dir))
    # Unit D (I4): --fail-keys is likewise dispatched before the atexit
    # registration, so the cruft sweep never runs and the mode writes nothing.
    if args.fail_keys:
        sys.exit(_handle_fail_keys(args, spec_dir, project_root))
    # Set 14 (AD12): --pre-panel is read-only too, dispatched before the
    # atexit registration so the cruft sweep never runs.
    if args.pre_panel is not None:
        if args.phase != "all":
            parser.error("--pre-panel names the phase under review; do not pass --phase")
        sys.exit(_handle_pre_panel(args, spec_dir, project_root))

    # Best-effort .sdd/ cruft cleanup at process exit.
    # Registered AFTER the arg-validation sys.exit(2)/parser.error guards above
    # (a malformed invocation exits before registering) and before the mode
    # dispatch. Uses _resolve_marker_root_and_key(...)[0] — the SAME write-side
    # root the run's marker ops use — NOT raw arch_find_project_root, which would
    # sweep an unrelated .sdd/ under a non-ancestor --project-root (AD1).
    # The exit sweep never touches panel-findings/ (Set 1, R1). `marker_root`
    # is computed once and reused by --approve's findings removal.
    marker_root = _resolve_marker_root_and_key(spec_dir, project_root)[0]
    atexit.register(sweep_sdd_cruft, marker_root)

    # Mode dispatch (audit R3.2). The mode flags are argparse-mutually-exclusive,
    # so at most one of these is set; each handler returns a process exit code.
    # The default (no mode flag) runs validation.
    if args.decline_pending:
        sys.exit(_handle_decline_pending(spec_dir, project_root, args.decline_key))
    if args.restore_anchor:
        sys.exit(_handle_restore_anchor(spec_dir, project_root))
    if args.close_not_significant is not None:
        sys.exit(_handle_close_not_significant(args, spec_dir, project_root))
    if args.reopen_not_significant is not None:
        sys.exit(_handle_reopen_not_significant(args, spec_dir, project_root))
    if args.approve:
        sys.exit(_handle_approve(args, spec_dir, project_root, marker_root=marker_root))
    if args.completion_gate:
        sys.exit(_handle_completion_gate(args, spec_dir, project_root))
    if args.set_language:
        sys.exit(_handle_set_language(args, spec_dir, project_root))
    if args.set_posture:
        sys.exit(_handle_set_posture(args, spec_dir, project_root))
    if args.run_state:
        sys.exit(_handle_run_state(args, spec_dir, project_root))

    sys.exit(_run_validation(args, spec_dir, project_root))


if __name__ == "__main__":
    # Fail-closed (design.md:349): an uncaught ArtifactAmbiguityError from any
    # resolve_artifact site — including the no-`result` soft gates
    # (find_project_root, expected_file) and the --approve target — exits
    # non-zero BEFORE any content hash is stamped. The boundary is shared so a
    # new entrypoint can't forget it.
    run_cli_failclosed(main)
