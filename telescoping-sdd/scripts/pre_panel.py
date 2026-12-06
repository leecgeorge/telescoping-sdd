"""Pre-panel validation: classify and render a read-only validator run.

Set 14 (R9, design AD12, C3, DM6, I5, I7). Before a panel's first pass, each
validator's `--pre-panel <phase>` mode validates the artifact under review and
the artifacts upstream of it, reads the pending-review obligations without
reconciling them, and hands the checks here. Each FAIL is classed by who
resolves it: `EXPECTED` (the one FAIL a fresh artifact always has), `USER`
(only the user can resolve it) or `DRAFTER` (the phase's drafting agent fixes
it before the panel runs).

Layering: `blueprint_common` <- `pre_panel` <- both validators. This module
imports neither validator, and no shared module imports it.
"""

from __future__ import annotations

import json
import re
from typing import Mapping, NamedTuple, Optional, Sequence

from approval_records import DISPLAY_ARG_MAX, display_text
from blueprint_common import APPROVAL_STATE_KEY_PATTERNS, Severity, ValidationResult

PENDING_REVIEW_KEY = "pending-review"
KLASSES = ("EXPECTED", "USER", "DRAFTER", "WARN", "PASS")


class PatternEntry(NamedTuple):
    """A check-name pattern, an optional detail pattern, and an optional set of
    artifacts under review the entry is limited to (DM6, Pattern entries)."""

    name: "re.Pattern[str]"
    detail: "Optional[re.Pattern[str]]" = None
    phases: "Optional[frozenset[str]]" = None

    def matches(self, check_name: str, check_detail: str, under_review: str) -> bool:
        if self.phases is not None and under_review not in self.phases:
            return False
        if not self.name.match(check_name):
            return False
        return self.detail is None or bool(self.detail.search(check_detail))


# DM6 rule 1: the one expected FAIL on a fresh artifact.
EXPECTED_KEY_PATTERNS: "tuple[PatternEntry, ...]" = (
    PatternEntry(re.compile(r"^.+ 'Panel Review' shows the panel has run$")),
)

# DM6 rule 2, the closed list (`[SEAL-21]`). The approval-state entries are
# the very pattern objects the `--fail-keys` baseline excludes, borrowed by
# reference, so an edit there reclassifies pre-panel checks too.
USER_KEY_PATTERNS: "tuple[PatternEntry, ...]" = (
    *(PatternEntry(p) for p in APPROVAL_STATE_KEY_PATTERNS),
    PatternEntry(re.compile(r"^Previous phase \(.+\) exists$")),
    PatternEntry(re.compile(r"^.+ has no unresolved open questions$")),
    PatternEntry(re.compile(r"^.+ has no \[TBD\] decisions$")),
    PatternEntry(re.compile(r"^.+ has no unresolved panel concerns$")),
    # With spec.md under review, only the no-PLAN detail is the user's; an
    # identifier missing from the Feature Breakdown is the spec drafter's.
    PatternEntry(
        re.compile(r"^spec\.md PLAN feature identifier resolves$"),
        detail=re.compile(r"binding but no blueprint/PLAN\.md exists"),
        phases=frozenset({"spec"}),
    ),
    # Under tasks, the tasks drafter cannot edit spec.md.
    PatternEntry(
        re.compile(r"^spec\.md PLAN feature identifier "),
        phases=frozenset({"tasks"}),
    ),
)


class PrePanelItem(NamedTuple):
    """DM6. One check with its class."""

    phase_key: str
    check_name: str
    detail: str
    klass: str
    warn: bool


class PrePanelReport(NamedTuple):
    """DM6. Everything the renderer prints."""

    items: "tuple[PrePanelItem, ...]"
    under_review: str
    labels: "Mapping[str, str]"
    file_name: str


def _matches(entries: "Sequence[PatternEntry]", name: str, detail: str, under_review: str) -> bool:
    return any(e.matches(name, detail, under_review) for e in entries)


def _klass(phase_key: str, severity: str, name: str, detail: str, under_review: str) -> str:
    on_artifact = phase_key == under_review
    if severity == Severity.PASS:
        return "PASS"
    if severity == Severity.WARN:
        if on_artifact and _matches(USER_KEY_PATTERNS, name, detail, under_review):
            return "USER"
        return "WARN"
    if not on_artifact:
        return "USER"  # rule 4: upstream phase or pending-review readout
    if _matches(EXPECTED_KEY_PATTERNS, name, detail, under_review):
        return "EXPECTED"  # rule 1
    if _matches(USER_KEY_PATTERNS, name, detail, under_review):
        return "USER"  # rule 2
    return "DRAFTER"  # rule 3


def classify_pre_panel(
    phase_results: "Sequence[tuple[str, ValidationResult]]",
    pending: ValidationResult,
    under_review: str,
    labels: "Mapping[str, str]",
    file_name: str,
) -> PrePanelReport:
    """I5. Apply DM6's classification rule to every check. Pure."""
    items: "list[PrePanelItem]" = []
    sources = [*phase_results, (PENDING_REVIEW_KEY, pending)]
    for phase_key, result in sources:
        for name, severity, detail in result.checks:
            items.append(PrePanelItem(
                phase_key, name, detail or "",
                _klass(phase_key, severity, name, detail or "", under_review),
                severity == Severity.WARN,
            ))
    return PrePanelReport(tuple(items), under_review, dict(labels), file_name)


# ---------------------------------------------------------------------------
# Rendering (I7)
# ---------------------------------------------------------------------------

def _dt(text: str) -> str:
    return display_text(text, max_len=DISPLAY_ARG_MAX)


def _phase_status(items: "Sequence[PrePanelItem]") -> str:
    klasses = {i.klass for i in items}
    if "DRAFTER" in klasses:
        return "FAILED"
    if "USER" in klasses:
        return "ATTENTION"
    if any(i.warn for i in items if i.klass != "EXPECTED"):
        return "PASSED (with warnings)"
    return "PASSED"


def _derived_status(item: PrePanelItem) -> str:
    if item.klass in ("PASS", "WARN"):
        return item.klass
    if item.klass == "USER":
        return "WARN" if item.warn else "FAIL"
    return "FAIL"  # EXPECTED, DRAFTER


def _counts(report: PrePanelReport) -> "dict[str, int]":
    items = report.items
    return {
        "drafter_fails": sum(1 for i in items if i.klass == "DRAFTER"),
        "user_items": sum(1 for i in items if i.klass == "USER"),
        "warns": sum(1 for i in items if i.klass == "WARN" and i.phase_key == report.under_review),
        "expected": sum(1 for i in items if i.klass == "EXPECTED"),
    }


def _grouped(report: PrePanelReport) -> "list[tuple[str, list[PrePanelItem]]]":
    order: "list[str]" = []
    groups: "dict[str, list[PrePanelItem]]" = {}
    for item in report.items:
        if item.phase_key not in groups:
            order.append(item.phase_key)
            groups[item.phase_key] = []
        groups[item.phase_key].append(item)
    return [(k, groups[k]) for k in order]


def _check_dict(item: PrePanelItem) -> dict:
    return {"name": _dt(item.check_name), "status": _derived_status(item),
            "detail": _dt(item.detail), "klass": item.klass}


def render_pre_panel(report: PrePanelReport, *, use_json: bool) -> "tuple[str, int]":
    """I7 output: the text (or JSON) to print and the exit code (0 when no
    `DRAFTER` item, 1 when any). Prints only what `report` holds."""
    counts = _counts(report)
    code = 1 if counts["drafter_fails"] else 0
    groups = _grouped(report)
    if use_json:
        phases = {k: {"status": _phase_status(items), "checks": [_check_dict(i) for i in items]}
                  for k, items in groups if k != PENDING_REVIEW_KEY}
        pending = [_check_dict(i) for k, items in groups if k == PENDING_REVIEW_KEY for i in items]
        payload = {"under_review": report.under_review, "phases": phases,
                   "pending_review": pending, "summary": counts}
        return json.dumps(payload, indent=2), code
    lines: "list[str]" = []
    for key, items in groups:
        label = report.labels.get(key, key)
        lines.append(f"{_dt(label)}: {_phase_status(items)}")
        for item in items:
            line = f"  [{item.klass}] {_dt(item.check_name)}"
            if item.detail:
                line += f" — {_dt(item.detail)}"
            lines.append(line)
        lines.append("")
    lines.append(
        f"PRE-PANEL: {_dt(report.file_name)} drafter-fails={counts['drafter_fails']} "
        f"user-items={counts['user_items']} warns={counts['warns']} expected={counts['expected']}"
    )
    return "\n".join(lines), code
