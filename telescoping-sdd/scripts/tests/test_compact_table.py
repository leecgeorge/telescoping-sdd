"""Unit tests for `compact_table.py` — the interchange-shape validators.

Covers `validate_compact_table(text, *, phase)` (AD8 bucket-A syntactic grammar
over the DM2 8-column table) and `validate_discrepancy_list(items)` (DM4 schema).
Deterministic shape checks only — no synthesis/fidelity judgment (design AD15).

See specs/context-window-inflow-reduction/{01_spec.md,02_design.md,03_tasks.md}
(design C7, AD5, AD8, AD15, I4, I5, DM2, DM4; HIGH-1, LOW-8, MED-2, MED-4, LOW-4,
LOW-7).
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS = _REPO_ROOT / "telescoping-sdd" / "scripts"


def _load():
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    if "compact_table" in sys.modules:
        return importlib.reload(sys.modules["compact_table"])
    return importlib.import_module("compact_table")


# --- Table builders --------------------------------------------------------

_HEADER = (
    "| ROW | ANCHOR-REFS | SEVERITY | SOURCE | SCOPE | CONCERN "
    "| DISPOSITION-PROPOSAL | FIX-INSTRUCTION |"
)
_SEP = "|-----|-------------|----------|--------|-------|---------|----------------------|-----------------|"


def _table(*rows: str) -> str:
    return "\n".join([_HEADER, _SEP, *rows]) + "\n"


def _row(
    row="1",
    anchors="arch-01",
    severity="[HIGH]",
    source="architect",
    scope="[contract]",
    concern="a concern",
    disposition="",
    fix="edit the thing",
):
    return (
        f"| {row} | {anchors} | {severity} | {source} | {scope} "
        f"| {concern} | {disposition} | {fix} |"
    )


# --- validate_compact_table ------------------------------------------------


def test_validate_compact_table_accepts_clean_phase2_table():
    ct = _load()
    # Phase 2: SCOPE required on HIGH rows, [detail] NOT allowed.
    assert ct.validate_compact_table(_table(_row(scope="[contract]")), phase=2) == []


def test_validate_compact_table_rejects_reordered_headers():
    ct = _load()
    bad_header = (
        "| ANCHOR-REFS | ROW | SEVERITY | SOURCE | SCOPE | CONCERN "
        "| DISPOSITION-PROPOSAL | FIX-INSTRUCTION |"
    )
    text = "\n".join([bad_header, _SEP, _row()]) + "\n"
    assert ct.validate_compact_table(text, phase=2) != []


def test_validate_compact_table_rejects_wrong_cell_count():
    ct = _load()
    # Only 7 cells (dropped FIX-INSTRUCTION).
    short = "| 1 | arch-H01 | [HIGH] | architect | [contract] | a concern | Addressed |"
    assert ct.validate_compact_table(_table(short), phase=2) != []


def test_validate_compact_table_rejects_bad_severity():
    ct = _load()
    assert ct.validate_compact_table(
        _table(_row(severity="[CRITICAL]")), phase=2
    ) != []
    # Two core severities is also invalid.
    assert ct.validate_compact_table(
        _table(_row(severity="[HIGH][MED]")), phase=2
    ) != []


def test_validate_compact_table_accepts_allowed_proposal_kinds():
    """AD16: a reroute is accepted on every phase, the altitude route on phase 1
    only, and every other non-empty proposal is rejected."""
    ct = _load()
    for phase in (1, 2, 3):
        scope = "" if phase == 1 else "[contract]"
        assert ct.validate_compact_table(
            _table(_row(scope=scope, disposition="Sealed → [DEF-07]", fix="")), phase=phase
        ) == [], phase
    for target in ("design.md", "ARCHITECTURE.md"):
        assert ct.validate_compact_table(
            _table(_row(scope="", disposition=f"Deferred → {target}", fix="")), phase=1
        ) == [], target
    assert ct.validate_compact_table(
        _table(_row(disposition="Deferred → design.md", fix="")), phase=2
    ) != []
    assert ct.validate_compact_table(
        _table(_row(disposition="Addressed")), phase=2
    ) != []


def test_validate_compact_table_rejects_out_of_vocab_base():
    ct = _load()
    assert ct.validate_compact_table(
        _table(_row(disposition="Postponed → design.md", fix="")), phase=2
    ) != []


def test_validate_compact_table_rejects_empty_source_on_high_row():
    """MED-4: empty SOURCE on a HIGH row is a syntactic violation."""
    ct = _load()
    assert ct.validate_compact_table(_table(_row(source="  ")), phase=2) != []


def test_validate_compact_table_rejects_missing_anchor_refs_on_any_row():
    ct = _load()
    assert ct.validate_compact_table(_table(_row(anchors="  ")), phase=2) != []
    assert ct.validate_compact_table(
        _table(_row(anchors="  ", severity="[LOW]", scope="")), phase=2
    ) != []


def test_validate_compact_table_fix_instruction_optional_on_every_row():
    """AD12: FIX-INSTRUCTION is optional on every row."""
    ct = _load()
    for severity, scope in (("[HIGH]", "[contract]"), ("[MED]", ""), ("[LOW]", "")):
        for fix in ("   ", "edit"):
            assert ct.validate_compact_table(
                _table(_row(severity=severity, scope=scope, fix=fix)), phase=2
            ) == [], (severity, fix)


def test_validate_compact_table_rejects_embedded_newline_in_free_text():
    """LOW-7: an embedded newline (\\n / \\r / U+2028 / U+2029) in CONCERN or
    FIX-INSTRUCTION is rejected."""
    ct = _load()
    for ch in ("\r", "\u2028", "\u2029", "\n"):
        text = _table(_row(concern=f"line one{ch}line two"))
        assert ct.validate_compact_table(text, phase=2) != [], repr(ch)
        text_fix = _table(_row(fix=f"do a{ch}then b"))
        assert ct.validate_compact_table(text_fix, phase=2) != [], repr(ch)


def test_validate_compact_table_phase2_requires_scope():
    """MED-2: Phase 2 HIGH row missing SCOPE is rejected; a valid one accepted."""
    ct = _load()
    assert ct.validate_compact_table(_table(_row(scope="  ")), phase=2) != []
    assert ct.validate_compact_table(_table(_row(scope="[upstream]")), phase=2) == []


def test_validate_compact_table_phase1_forbids_scope():
    """MED-2: Phase 1 row carrying a SCOPE tag is rejected; no-SCOPE accepted."""
    ct = _load()
    assert ct.validate_compact_table(_table(_row(scope="[contract]")), phase=1) != []
    assert ct.validate_compact_table(_table(_row(scope="")), phase=1) == []


def test_validate_compact_table_phase2_forbids_detail_scope():
    """[detail] is Phase 3 only — a Phase 2 HIGH row with [detail] is rejected."""
    ct = _load()
    assert ct.validate_compact_table(_table(_row(scope="[detail]")), phase=2) != []
    assert ct.validate_compact_table(_table(_row(scope="[detail]")), phase=3) == []


def test_validate_compact_table_accepts_merged_row():
    """A merged row (multi ANCHOR-REFS/SOURCE) is a valid shape. The same-ID
    downgrade row is no longer one: the check rejects an ID cited twice."""
    ct = _load()
    merged = _row(
        row="1",
        anchors="arch-01, sec-02",
        source="architect, security-reviewer",
        scope="[contract]",
    )
    assert ct.validate_compact_table(_table(merged), phase=3) == []


def test_compact_table_vocab_matches_archive_pass_labels():
    """The two allowed proposal kinds' bases are in archive_pass.DISPOSITION_LABELS,
    and a base outside the vocabulary keeps the out-of-vocabulary message —
    through the SHARED split rule archive_pass.is_known_disposition."""
    ct = _load()
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    import archive_pass

    for kind in ("Sealed → [DEF-07]", "Deferred → design.md"):
        assert archive_pass.disposition_base(kind) in archive_pass.DISPOSITION_LABELS, kind
    assert ct.validate_compact_table(
        _table(_row(scope="", disposition="Deferred → design.md", fix="")), phase=1
    ) == []
    assert not archive_pass.is_known_disposition("Bogus → [DEF-07]")
    v = ct.validate_compact_table(
        _table(_row(disposition="Bogus → [DEF-07]", fix="")), phase=2
    )
    assert any("out-of-vocabulary" in m for m in v), v


# --- validate_discrepancy_list ---------------------------------------------


def _disc(**over):
    item = {
        "checklist_item": "criterion 1",
        "file": "spec.md",
        "quoted_span_or_line": "line 12: foo",
        "description": "mismatch between X and Y",
    }
    item.update(over)
    return item


def test_validate_discrepancy_list_rejects_missing_field():
    ct = _load()
    bad = _disc()
    del bad["description"]
    assert ct.validate_discrepancy_list([bad]) != []


def test_validate_discrepancy_list_rejects_empty_span():
    ct = _load()
    assert ct.validate_discrepancy_list([_disc(quoted_span_or_line="")]) != []


def test_validate_discrepancy_list_accepts_wellformed():
    ct = _load()
    assert ct.validate_discrepancy_list([_disc(), _disc(file="design.md")]) == []


def test_validate_discrepancy_list_empty_list_distinct_from_clean_sentinel():
    """Tasks-phase note: an empty list [] is a valid no-discrepancies return,
    distinct from the dispatch-layer `"clean"` sentinel (which this validator
    never sees)."""
    ct = _load()
    assert ct.validate_discrepancy_list([]) == []


# --- R10: SOURCE required on every row (Unit C, AD3) ----------------------


def test_validate_compact_table_rejects_empty_source_on_med_row():
    ct = _load()
    v = ct.validate_compact_table(
        _table(_row(severity="[MED]", source="  ")), phase=2
    )
    assert any("SOURCE empty" in m and "data row 1" in m for m in v), v
    assert any("data row 1: SOURCE empty (required on every row)" == m for m in v), v


def test_validate_compact_table_rejects_empty_source_on_low_row():
    ct = _load()
    v = ct.validate_compact_table(
        _table(_row(severity="[LOW]", source="")), phase=2
    )
    assert "data row 1: SOURCE empty (required on every row)" in v, v


def test_validate_compact_table_reports_empty_source_alongside_malformed_severity():
    ct = _load()
    v = ct.validate_compact_table(
        _table(_row(severity="[CRIT]", source="")), phase=2
    )
    assert any("SEVERITY" in m for m in v), v
    assert "data row 1: SOURCE empty (required on every row)" in v, v


def test_validate_compact_table_accepts_med_row_with_populated_source():
    ct = _load()
    assert ct.validate_compact_table(
        _table(_row(severity="[MED]", source="architect")), phase=2
    ) == []


def test_validate_compact_table_anchor_refs_required_on_every_row():
    ct = _load()
    v = ct.validate_compact_table(
        _table(_row(severity="[MED]", anchors="")), phase=2
    )
    assert any("ANCHOR-REFS empty" in m for m in v), v


def test_validate_compact_table_accepts_empty_proposal_on_any_row():
    ct = _load()
    for severity, scope in (("[HIGH]", "[contract]"), ("[MED]", ""), ("[LOW]", "")):
        v = ct.validate_compact_table(
            _table(_row(severity=severity, scope=scope, disposition="", fix="")), phase=2
        )
        assert v == [], (severity, v)
