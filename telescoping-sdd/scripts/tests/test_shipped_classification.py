"""Set 4 R17 — shipped classification by task heading and Status (C2).

Covers the task Status vocabulary (DM4, I7), the shipped rule (DM6, I9) through
`validate_blueprint.classify_spec` and `reconcile`'s `is_shipped`, and the
synthetic-fixture verdict table (T8). Approved three-artifact trees are built
with `_regex_test_helpers` (`cfc_fixture`, `tasks_md`); no test module imports
another.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

_TESTS = Path(__file__).resolve().parent
_SHARED = _TESTS.parent
for _p in (_TESTS, _SHARED):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import blueprint_common as bc  # noqa: E402
import _regex_test_helpers as h  # noqa: E402


# ===========================================================================
# T5 — read_task_status (I7, AD15)
# ===========================================================================

@pytest.mark.parametrize("cell,canonical", [
    ("done", "Done"), ("DONE", "Done"), ("**Done**", "Done"), ("`Done`", "Done"),
    ("_Withdrawn_", "Withdrawn"), ("skipped", "Skipped"),
    (" Blocked  (environment) ", "Blocked (environment)"),
    ("not started", "Not Started"), ("In  Progress", "In Progress"),
])
def test_read_task_status_normalises_case_and_emphasis(cell, canonical):
    r = bc.read_task_status(cell)
    assert r.canonical == canonical and r.empty is False and r.raw == cell


@pytest.mark.parametrize("cell", ["Complete", "Done (2026-12-01)", "Blocked"])
def test_read_task_status_unrecognised_and_empty(cell):
    r = bc.read_task_status(cell)
    assert r.canonical is None and r.empty is False
    for empty in ("", "   ", "**  **", "``"):
        e = bc.read_task_status(empty)
        assert e.canonical is None and e.empty is True


def test_read_task_status_none_for_missing_cell():
    assert bc.read_task_status(None) is None
    assert set(bc.TASK_STATUSES) == {
        "Done", "Withdrawn", "Skipped", "Blocked (environment)", "Not Started", "In Progress"}
    assert set(bc.CLOSED_TASK_STATUSES) == {"Done", "Withdrawn", "Skipped"}
    assert set(bc.WITHDRAWN_TASK_STATUSES) == {"Withdrawn", "Skipped"}
    assert bc.BLOCKED_TASK_STATUS == "Blocked (environment)"


# ===========================================================================
# T7 — the shipped rule (DM6, I9) through classify_spec and reconcile
# ===========================================================================

_VB_DIR = _SHARED.parent / "skills" / "project-blueprint" / "scripts"


def _vb():
    if str(_VB_DIR) not in sys.path:
        sys.path.insert(0, str(_VB_DIR))
    return sys.modules.get("validate_blueprint") or importlib.import_module("validate_blueprint")


def _reconcile():
    return sys.modules.get("reconcile") or importlib.import_module("reconcile")


def _t(n, box=" ", status="Not Started", **kw):
    t = h.default_task(n, box=box)
    t["status"] = status
    t.update(kw)
    return t


def _approve(text: str) -> str:
    """Tick an unapproved `tasks_md` document's box and stamp its real hash."""
    assert "- [ ] Approved to proceed" in text
    return h.stamp(text.replace("- [ ] Approved to proceed", "- [x] Approved to proceed"))


def _doc(tasks=None, *, summary=None, mutate=None) -> str:
    text = h.tasks_md(tasks, summary=summary)
    if mutate is not None:
        text = mutate(text)
    return text


def _insert_before(marker: str, extra: str):
    def f(text: str) -> str:
        i = text.index(marker)
        return text[:i] + extra + text[i:]
    return f


_BLOCKED_LINE = ["- **Blocked (environment):** owner: ops; re-evaluate when: GPU lands; capability tested: CUDA"]

# name -> (tasks.md body builder, expected shipped verdict)
FIXTURES = {
    "all_headings_ticked": (lambda: _doc([_t(1, "x", "Done"), _t(2, "x", "Done")]), True),
    "one_unticked_heading": (lambda: _doc([_t(1, "x", "Done"), _t(2, " ", "Not Started")]), False),
    "non_task_boxes": (lambda: _doc(
        [_t(1, "x", "Done")],
        mutate=lambda s: _insert_before("## Phase 1", "- [ ] stray box before tasks\n\n")(
            s.replace("## Open Questions\n\nNone.\n",
                      "## Success Criteria\n\n- [ ] criterion\n\n## Open Questions\n\n- [ ] Q1: open?\n"))),
        True),
    "fenced_or_commented_heading": (lambda: _doc(
        [_t(1, "x", "Done")],
        mutate=_insert_before("## Implementation Order",
                              "```\n### - [ ] T8: fenced\n```\n\n<!--\n### - [ ] T9: commented\n-->\n\n")),
        True),
    "unticked_withdrawn": (lambda: _doc([_t(1, "x", "Done"), _t(2, " ", "Withdrawn",
                                                                extra=["- **Withdrawn:** superseded"])]), True),
    "unticked_done": (lambda: _doc([_t(1, " ", "Done")]), True),
    "blocked": (lambda: _doc([_t(1, " ", "Blocked (environment)", extra=_BLOCKED_LINE)]), False),
    "ticked_blocked": (lambda: _doc([_t(1, "x", "Blocked (environment)", extra=_BLOCKED_LINE)]), False),
    "blocked_closed_as_done": (lambda: _doc([_t(1, " ", "Done", extra=_BLOCKED_LINE)]), True),
    "blocked_closed_as_withdrawn": (lambda: _doc([_t(1, " ", "Withdrawn", extra=_BLOCKED_LINE)]), True),
    "skipped_unticked": (lambda: _doc([_t(1, " ", "Skipped")]), True),
    "skipped_ticked": (lambda: _doc([_t(1, "x", "Skipped")]), True),
    "ticked_not_started": (lambda: _doc([_t(1, "x", "Not Started")]), False),
    "ticked_in_progress": (lambda: _doc([_t(1, "x", "In Progress")]), False),
    "no_checkbox_done": (lambda: _doc([_t(1, None, "Done")]), True),
    "no_checkbox_not_started": (lambda: _doc([_t(1, None, "Not Started")]), False),
    "status_case_and_emphasis": (lambda: _doc([_t(1, " ", "**done**"), _t(2, " ", "`WITHDRAWN`")]), True),
    "no_row_ticked": (lambda: _doc([_t(1, "x", "Done"), _t(2, "x")],
                                   summary="| T1 | a | R1 | None | No | Done |"), True),
    "no_row_unticked": (lambda: _doc([_t(1, "x", "Done"), _t(2, " ")],
                                     summary="| T1 | a | R1 | None | No | Done |"), False),
    "empty_status_ticked": (lambda: _doc([_t(1, "x", "")]), True),
    "empty_status_unticked": (lambda: _doc([_t(1, " ", "")]), False),
    "unrecognised_status": (lambda: _doc([_t(1, "x", "Complete")]), False),
    "no_task_lines": (lambda: _doc(
        [_t(1, "x", "Done")],
        mutate=lambda s: s[:s.index("## Phase 1")] + s[s.index("## Implementation Order"):]), False),
    "open_questions_only_ticks": (lambda: _doc(
        [_t(1, "x", "Done")],
        mutate=lambda s: (s[:s.index("## Phase 1")] + s[s.index("## Implementation Order"):]).replace(
            "## Open Questions\n\nNone.\n", "## Open Questions\n\n- [x] Q1: answered\n")), False),
    "unclosed_fence_above_later_heading": (lambda: _doc(
        [_t(1, "x", "Done"), _t(2, " ", "Not Started")],
        mutate=lambda s: s.replace("### - [ ] T2:", "```\n\n### - [ ] T2:", 1)), False),
    "unclosed_comment_above_later_heading": (lambda: _doc(
        [_t(1, "x", "Done"), _t(2, " ", "Not Started")],
        mutate=lambda s: s.replace("### - [ ] T2:", "<!--\n\n### - [ ] T2:", 1)), False),
    "duplicate_heading_first_decides": (lambda: _doc(
        [_t(1, "x", "")],
        mutate=_insert_before("## Implementation Order", "### - [ ] T1: again\n\n")), True),
    "duplicate_heading_done_first": (lambda: _doc(
        [_t(1, "x", "Done")],
        mutate=_insert_before("## Implementation Order", "### - [ ] T1: again\n\n")), True),
}


def _verdicts(tmp_path: Path, name: str):
    build, expected = FIXTURES[name]
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    h.write_tasks(d, _approve(build()))
    vb = _vb()
    by_vb = vb.classify_spec(d).state == vb.STATE_SHIPPED
    by_reconcile = _reconcile().blueprint_common.is_shipped(d)
    return by_vb, by_reconcile, expected


def _assert_verdict(tmp_path, name):
    by_vb, by_reconcile, expected = _verdicts(tmp_path, name)
    assert by_vb == by_reconcile == expected, (name, by_vb, by_reconcile, expected)


def test_all_headings_ticked_ships(tmp_path):
    _assert_verdict(tmp_path, "all_headings_ticked")


def test_one_unticked_heading_does_not_ship(tmp_path):
    _assert_verdict(tmp_path, "one_unticked_heading")


def test_non_task_boxes_are_not_counted(tmp_path):
    _assert_verdict(tmp_path, "non_task_boxes")


def test_fenced_or_commented_task_heading_is_not_counted(tmp_path):
    _assert_verdict(tmp_path, "fenced_or_commented_heading")


def test_unticked_withdrawn_task_ships(tmp_path):
    _assert_verdict(tmp_path, "unticked_withdrawn")


def test_unticked_done_task_ships(tmp_path):
    _assert_verdict(tmp_path, "unticked_done")


def test_blocked_task_does_not_ship(tmp_path):
    _assert_verdict(tmp_path, "blocked")


def test_ticked_blocked_task_does_not_ship(tmp_path):
    _assert_verdict(tmp_path, "ticked_blocked")


@pytest.mark.parametrize("name", ["blocked_closed_as_done", "blocked_closed_as_withdrawn"])
def test_blocked_task_closed_as_done_or_withdrawn_ships(tmp_path, name):
    _assert_verdict(tmp_path, name)


@pytest.mark.parametrize("name", ["skipped_unticked", "skipped_ticked"])
def test_skipped_task_ships_ticked_or_unticked(tmp_path, name):
    _assert_verdict(tmp_path, name)


@pytest.mark.parametrize("name", ["ticked_not_started", "ticked_in_progress"])
def test_ticked_not_started_or_in_progress_does_not_ship(tmp_path, name):
    _assert_verdict(tmp_path, name)


@pytest.mark.parametrize("name", ["no_checkbox_done", "no_checkbox_not_started"])
def test_no_checkbox_heading_decided_by_status(tmp_path, name):
    _assert_verdict(tmp_path, name)


def test_status_case_and_emphasis_ignored(tmp_path):
    _assert_verdict(tmp_path, "status_case_and_emphasis")


@pytest.mark.parametrize("name", ["no_row_ticked", "no_row_unticked",
                                  "empty_status_ticked", "empty_status_unticked"])
def test_no_row_or_empty_status_decided_by_checkbox(tmp_path, name):
    _assert_verdict(tmp_path, name)


def test_unrecognised_status_does_not_ship(tmp_path):
    _assert_verdict(tmp_path, "unrecognised_status")


def test_no_task_lines_does_not_ship(tmp_path):
    _assert_verdict(tmp_path, "no_task_lines")


def test_open_questions_only_ticks_do_not_ship(tmp_path):
    _assert_verdict(tmp_path, "open_questions_only_ticks")


@pytest.mark.parametrize("name", ["unclosed_fence_above_later_heading",
                                  "unclosed_comment_above_later_heading"])
def test_unclosed_fence_or_comment_keeps_later_headings_as_tasks(tmp_path, name):
    _assert_verdict(tmp_path, name)


@pytest.mark.parametrize("name", ["duplicate_heading_first_decides", "duplicate_heading_done_first"])
def test_duplicate_heading_first_decides_closure(tmp_path, name):
    _assert_verdict(tmp_path, name)


def test_all_tasks_ticked_is_all_tasks_closed():
    assert bc.all_tasks_ticked is bc.all_tasks_closed
    closures = bc.task_closures(FIXTURES["no_row_ticked"][0]())
    assert [(c.task_id, c.closed, c.decided_by) for c in closures] == [
        ("T1", True, "status"), ("T2", True, "checkbox")]


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_reconcile_and_validate_blueprint_agree(tmp_path, name):
    by_vb, by_reconcile, _ = _verdicts(tmp_path, name)
    assert by_vb == by_reconcile


# ===========================================================================
# T8 — R17 expected-verdict table over synthetic fixtures (design [SEAL-09])
# ===========================================================================

import re as _re  # noqa: E402
import shutil  # noqa: E402

import _fixture_contract  # noqa: E402

_R17_SHAPES = _TESTS / "fixtures" / "r17_shapes"

# 876e3a0's `all_tasks_ticked`, frozen with its two regexes inlined
# (`_TASK_CHECKBOX_LINE` from blueprint_common.py, `_APPROVAL_HEADER` from
# content_hash.py), so Set 4's edits cannot reach this copy.
_PRE_R17_TASK_CHECKBOX_LINE = _re.compile(r"^-\s+\[([ xX])\]\s+", _re.MULTILINE)
_PRE_R17_APPROVAL_HEADER = _re.compile(r"^##\s+Approval\s*$", _re.MULTILINE)


def _pre_r17_all_tasks_ticked(tasks_content: str) -> bool:
    approval_match = _PRE_R17_APPROVAL_HEADER.search(tasks_content)
    scan_region = (
        tasks_content[: approval_match.start()] if approval_match else tasks_content
    )
    boxes = list(_PRE_R17_TASK_CHECKBOX_LINE.finditer(scan_region))
    if not boxes:
        return False
    return all(b.group(1).lower() == "x" for b in boxes)


# fixture file -> (today, r17)
SYNTHETIC_SHAPES = {
    "stale_and_decorated_status.md": (True, False),   # flips to in flight
    "bullet_form.md": (True, True),
    "open_questions_only_ticks.md": (True, False),    # flips to in flight
    "all_headings_ticked_flip.md": (False, True),     # flips to shipped
}


@pytest.mark.parametrize("name", sorted(SYNTHETIC_SHAPES))
def test_synthetic_shape_task_count_verdicts_before_and_after_r17(tmp_path, name):
    _fixture_contract.assert_fixture_unchanged(_R17_SHAPES)
    copy = tmp_path / name
    shutil.copyfile(_R17_SHAPES / name, copy)
    text = copy.read_text(encoding="utf-8")
    today, r17 = SYNTHETIC_SHAPES[name]
    assert _pre_r17_all_tasks_ticked(text) is today
    assert bc.all_tasks_closed(text) is r17


def test_synthetic_shape_table_lists_every_fixture_file():
    on_disk = {p.name for p in _R17_SHAPES.iterdir()
               if p.is_file() and p.name != _fixture_contract.MANIFEST_FILENAME}
    assert on_disk == set(SYNTHETIC_SHAPES)


# ===========================================================================
# T32 — shipped-rule wording in the blueprint docs
# ===========================================================================

_PLUGIN = _SHARED.parent


@pytest.mark.parametrize("rel", ["skills/project-blueprint/references/workflow-overview.md",
                                 "documentation/cross-project-derivation.md"])
def test_blueprint_docs_state_status_decided_shipped_rule(rel):
    text = (_PLUGIN / rel).read_text(encoding="utf-8")
    for old in ("all task boxes ticked", "All tasks ticked", "every task checkbox ticked"):
        assert old not in text, old
    assert "Summary-table Status decides" in text
    assert "`Blocked (environment)` task keeps the feature in flight" in text
