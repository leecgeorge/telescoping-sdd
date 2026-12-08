"""Tests for the shared Done-definition module (Set 15: R2 conditions, R4 tick)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import done_definition as dd  # noqa: E402
from blueprint_common import section_body  # noqa: E402

DEV = "Implementation Deviations"
TDD = "TDD Exceptions"

DEV_HEADER = (
    "| Date | Task | What spec/design said | What was actually done | Why | "
    "Classification | Backport status |\n"
    "|------|------|------|------|-----|------|------|\n"
)
TDD_HEADER = "| Date | Task | Skip Reason | Resolution |\n|------|------|------|------|\n"


def _dev_row(task: str, value: str) -> str:
    return f"| 2026-12-07 | {task} | a | b | c | minor | {value} |\n"


def _tdd_row(task: str, value: str) -> str:
    return f"| 2026-12-07 | {task} | reason | {value} |\n"


def _tasks(dev_rows: str = "", tdd_rows: str = "", *, before: str = "",
           dev_header: str = DEV_HEADER, tdd_header: str = TDD_HEADER,
           after: str = "## Open Questions\n\nnone\n") -> str:
    return (
        "# Tasks: Demo\n\n"
        f"{before}"
        "## Implementation Deviations\n\n"
        "> ledger note\n\n"
        f"{dev_header}{dev_rows}\n"
        "## TDD Exceptions\n\n"
        f"{tdd_header}{tdd_rows}\n"
        f"{after}"
    )


def _line_of(text: str, needle: str) -> int:
    for i, line in enumerate(text.split("\n"), start=1):
        if needle in line:
            return i
    raise AssertionError(needle)


# ---------------------------------------------------------------------------
# T3 — labels, models and read_ledger
# ---------------------------------------------------------------------------

def test_r2_condition_labels_are_four_and_never_shipped():
    assert dict(dd.CONDITION_LABELS) == {
        1: "Artifacts approved and tasks closed",
        2: "Completion gate passes",
        3: "Ledger rows resolved",
        4: "Declined deviations paired",
    }
    assert all("shipped" not in label.casefold() for label in dd.CONDITION_LABELS.values())


def test_r2_read_ledger_normalises_emphasis_backticks_case_and_space():
    text = _tasks(_dev_row("`T1`", "**declined**") + _dev_row("T2", "`Backported`"),
                  _tdd_row("T3", " accepted "))
    dev = dd.read_ledger(text, DEV)
    tdd = dd.read_ledger(text, TDD)
    assert dev.problem is None and tdd.problem is None
    assert [(r.task_id, r.value) for r in dev.rows] == [("T1", "declined"), ("T2", "backported")]
    assert [(r.task_id, r.value) for r in tdd.rows] == [("T3", "accepted")]
    assert all(r.ledger == DEV for r in dev.rows) and tdd.rows[0].ledger == TDD


@pytest.mark.parametrize("ledger,raw,expected", [
    (DEV, "", ""),
    (DEV, "pending", "pending"),
    (TDD, "remediate", "remediate"),
    (DEV, "maybe later", "maybe later"),
    (DEV, "accepted", "accepted"),
    (TDD, "declined", "declined"),
])
def test_r2_read_ledger_returns_raw_values_ids_and_lines(ledger, raw, expected):
    if ledger == DEV:
        text = _tasks(_dev_row("T4", raw) + _dev_row("none", raw))
    else:
        text = _tasks(tdd_rows=_tdd_row("T4", raw) + _tdd_row("none", raw))
    reading = dd.read_ledger(text, ledger)
    assert reading.problem is None
    first, second = reading.rows
    assert (first.task_id, first.value) == ("T4", expected)
    assert (second.task_id, second.value) == (None, expected)
    assert first.lineno == _line_of(text, "| T4 |")
    assert second.lineno == first.lineno + 1


def test_r2_read_ledger_short_row_reads_empty_value():
    text = _tasks("| 2026-12-07 | T5 | a |\n")
    (row,) = dd.read_ledger(text, DEV).rows
    assert row.task_id == "T5" and row.value == ""


@pytest.mark.parametrize("dev_header", ["", "no table here, just prose\n", DEV_HEADER])
def test_r2_read_ledger_no_table_or_no_rows_has_no_rows(dev_header):
    reading = dd.read_ledger(_tasks(dev_header=dev_header), DEV)
    assert reading.rows == () and reading.problem is None


@pytest.mark.parametrize("shape", ["tab", "trailing_tabs", "last_line"])
def test_r2_read_ledger_heading_match_agrees_with_section_body(shape):
    row = _tdd_row("T1", "pending")
    if shape == "tab":
        text = f"# T\n\n##\tTDD Exceptions\n\n{TDD_HEADER}{row}"
    elif shape == "trailing_tabs":
        text = f"# T\n\n## TDD Exceptions\t\t\n\n{TDD_HEADER}{row}"
    else:
        text = f"# T\n\n{TDD_HEADER}{row}\n## TDD Exceptions"
    found = section_body(text, TDD) is not None
    reading = dd.read_ledger(text, TDD)
    assert reading.problem is None
    assert found == (shape != "last_line")
    assert (len(reading.rows) == 1) == found


def test_r2_read_ledger_header_only_without_status_column_is_problem():
    text = _tasks(tdd_header="| Date | Task | Skip Reason |\n|---|---|---|\n")
    reading = dd.read_ledger(text, TDD)
    assert reading.rows == ()
    assert "`Resolution`" in reading.problem


def test_r2_read_ledger_missing_status_column_is_problem():
    header = "| Date | Task | What | Done | Why | Classification | Status |\n|---|---|---|---|---|---|---|\n"
    text = _tasks("| d | T1 | a | b | c | minor | pending |\n", dev_header=header)
    reading = dd.read_ledger(text, DEV)
    assert "`Backport status`" in reading.problem
    assert str(_line_of(text, "| Classification | Status |")) in reading.problem


def test_r2_read_ledger_missing_task_column_is_not_problem():
    header = "| Date | Backport status |\n|---|---|\n"
    text = _tasks("| d | declined |\n| e | backported |\n", dev_header=header)
    reading = dd.read_ledger(text, DEV)
    assert reading.problem is None
    assert [r.value for r in reading.rows] == ["declined", "backported"]
    assert all(r.task_id is None for r in reading.rows)


@pytest.mark.parametrize("shape", ["duplicate", "decoy", "second_table", "split_table"])
def test_r2_read_ledger_duplicate_decoy_second_and_split_tables_are_problems(shape):
    pending = _tdd_row("T9", "pending")
    if shape == "duplicate":
        text = _tasks(tdd_rows=_tdd_row("T1", "accepted"),
                      after=f"## TDD Exceptions\n\n{TDD_HEADER}{pending}")
        lines = [i for i, ln in enumerate(text.split("\n"), 1) if ln == "## TDD Exceptions"]
    elif shape == "decoy":
        text = _tasks(tdd_rows=pending, before=f"## TDD Exceptions\n\nnothing to see\n\n")
        lines = [i for i, ln in enumerate(text.split("\n"), 1) if ln == "## TDD Exceptions"]
    elif shape == "second_table":
        text = _tasks(tdd_rows=_tdd_row("T1", "accepted") + "\n" + TDD_HEADER + pending)
        lines = [i for i, ln in enumerate(text.split("\n"), 1) if ln.startswith("| Date | Task | Skip")]
    else:
        text = _tasks(tdd_rows=_tdd_row("T1", "accepted") + "a note splits the table\n" + pending)
        lines = [_line_of(text, "| Date | Task | Skip"), _line_of(text, "| T9 |")]
    reading = dd.read_ledger(text, TDD)
    assert reading.problem is not None
    for n in lines:
        assert str(n) in reading.problem, (n, reading.problem)


@pytest.mark.parametrize("construct", ["<!-- an unclosed comment\n", "```\nan unclosed fence\n"])
def test_r2_read_ledger_unclosed_comment_or_fence_leaves_rows_visible(construct):
    text = _tasks(tdd_rows=_tdd_row("T2", "pending"), before=construct + "\n")
    reading = dd.read_ledger(text, TDD)
    assert [(r.task_id, r.value) for r in reading.rows] == [("T2", "pending")]


def test_r2_read_ledger_closed_comment_row_is_not_read():
    rows = _tdd_row("T1", "accepted") + "<!--\n" + _tdd_row("T2", "pending") + "-->\n"
    reading = dd.read_ledger(_tasks(tdd_rows=rows), TDD)
    assert [r.task_id for r in reading.rows] == ["T1"]


@pytest.mark.parametrize("placement", ["above", "inside"])
def test_r2_read_ledger_fenced_heading_lines_do_not_move_sections(placement):
    fence = "```markdown\n## TDD Exceptions\n| Date | Task | Skip Reason | Resolution |\n```\n"
    if placement == "above":
        text = _tasks(tdd_rows=_tdd_row("T2", "pending"), before=fence + "\n")
    else:
        text = _tasks(tdd_rows=_tdd_row("T2", "pending"),
                      after="```\n## Open Questions\n```\n" + _tdd_row("T3", "pending"))
    reading = dd.read_ledger(text, TDD)
    if placement == "above":
        assert reading.problem is None
        assert [r.task_id for r in reading.rows] == ["T2"]
        assert reading.rows[0].lineno == _line_of(text, "| T2 |")
    else:
        # The fenced `## Open Questions` ends nothing: the T3 row after it is
        # still in the section, as a second table (a split ledger).
        assert reading.problem is not None
        assert str(_line_of(text, "| T3 |")) in reading.problem


def test_r2_read_ledger_line_numbers_are_tasks_md_lines():
    before = "```\nfenced\nlines\n```\n\n<!-- a\nclosed\ncomment -->\n\n"
    text = _tasks(_dev_row("T1", "declined"), _tdd_row("T2", "accepted"), before=before)
    assert dd.read_ledger(text, DEV).rows[0].lineno == _line_of(text, "| T1 |")
    assert dd.read_ledger(text, TDD).rows[0].lineno == _line_of(text, "| T2 |")


# ---------------------------------------------------------------------------
# T4 — unpaired_declines (AD6)
# ---------------------------------------------------------------------------

def _with_divergences(dev_rows: str, divergences: str) -> str:
    return _tasks(dev_rows, after=f"## Accepted Divergences\n\n{divergences}\n")


def _unpaired(text: str) -> list:
    return dd.unpaired_declines(text, dd.read_ledger(text, DEV))


def test_r2_unpaired_declines_names_only_the_uncited_task():
    text = _with_divergences(_dev_row("T1", "declined") + _dev_row("T2", "declined")
                             + _dev_row("T3", "backported"),
                             "### AD-1\n\nCites T1 only.\n")
    assert _unpaired(text) == ["T2"]


def test_r2_unpaired_declines_prefix_id_does_not_pair():
    text = _with_divergences(_dev_row("T1", "declined"), "Covers T10 only.\n")
    assert _unpaired(text) == ["T1"]


@pytest.mark.parametrize("citation,declined,expected", [
    ("see T1.2", ["T1"], []),
    ("see T1-", ["T1"], []),
    ("range T1-T3", ["T1", "T2", "T3"], ["T2"]),
])
def test_r2_unpaired_declines_loose_right_boundary_and_ranges(citation, declined, expected):
    rows = "".join(_dev_row(t, "declined") for t in declined)
    assert _unpaired(_with_divergences(rows, citation + "\n")) == expected


def test_r2_unpaired_declines_one_entry_pairs_two_and_backticks_pair():
    rows = _dev_row("T1", "declined") + _dev_row("T2", "declined") + _dev_row("T3", "declined")
    text = _with_divergences(rows, "One entry for T1 and T2.\n\nAnother for `T3`.\n")
    assert _unpaired(text) == []


@pytest.mark.parametrize("wrapper", ["<!-- T1 -->\n", "```\nT1\n```\n"])
def test_r2_unpaired_declines_closed_comment_or_fence_does_not_pair(wrapper):
    assert _unpaired(_with_divergences(_dev_row("T1", "declined"), wrapper)) == ["T1"]


@pytest.mark.parametrize("construct,where", [
    ("<!-- unclosed\n", "before"), ("```\nunclosed\n", "before"),
    ("<!-- unclosed\n", "inside"), ("```\nunclosed\n", "inside"),
])
def test_r2_unpaired_declines_unclosed_comment_or_fence_still_pairs(construct, where):
    if where == "before":
        text = _tasks(_dev_row("T1", "declined"), before=construct + "\n",
                      after="## Accepted Divergences\n\nCites T1.\n")
    else:
        text = _with_divergences(_dev_row("T1", "declined"), construct + "Cites T1.\n")
    assert _unpaired(text) == []


def test_r2_unpaired_declines_negative_mention_pairs():
    text = _with_divergences(_dev_row("T7", "declined"), "`T7` is not accepted.\n")
    assert _unpaired(text) == []


@pytest.mark.parametrize("shape", ["no_task_column", "token_less_cell"])
def test_r2_unpaired_declines_row_without_task_id_is_named_by_line(shape):
    if shape == "no_task_column":
        header = "| Date | Backport status |\n|---|---|\n"
        text = _tasks("| d | declined |\n", dev_header=header,
                      after="## Accepted Divergences\n\nCites T1.\n")
        line = _line_of(text, "| d | declined |")
        expected = (f"row at line {line} names no task id "
                    "(the Implementation Deviations table has no `Task` column)")
    else:
        text = _with_divergences(_dev_row("see notes", "declined"), "Cites T1.\n")
        line = _line_of(text, "| see notes |")
        expected = f"row at line {line} names no task id"
    assert _unpaired(text) == [expected]


# ---------------------------------------------------------------------------
# T5 — the fixture builder, snapshot_tree, MATRIX and condition 1 (AD4)
# ---------------------------------------------------------------------------

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _done_fixtures as fx  # noqa: E402
from blueprint_common import is_shipped  # noqa: E402
from content_hash import approval_hash_matches  # noqa: E402


def _cond1(spec_dir):
    return dd._condition_1(spec_dir, dd._read_done_inputs(spec_dir))


def test_r2_builder_writes_stamped_spec_directory(tmp_path):
    p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]},
                         second_root_stack="java", plan_symlink=True, plan_mode=0o600,
                         planted_validate_spec=True)
    for bare in ("spec.md", "design.md", "tasks.md"):
        text = (p.spec_dir / bare).read_text(encoding="utf-8")
        assert approval_hash_matches(text), bare
    assert is_shipped(p.spec_dir)
    assert p.plan.is_symlink() and p.plan.resolve().stat().st_mode & 0o777 == 0o600
    assert "- [ ] F3 Feature 3" in p.plan.read_text(encoding="utf-8")
    assert (p.root / "tests" / "test_demo.py").is_file()
    assert (p.other_root / ".sdd" / "architecture.json").is_file()
    assert (p.root / "validate_spec.py").is_file()
    raw = fx.build_project(tmp_path / "crlf", plan_newline="\r\n", plan_bom=True,
                           plan_trailing_newline=False).plan.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw and not raw.endswith(b"\n")


def test_r2_snapshot_tree_sees_sweep_targets_and_empty_dirs(tmp_path):
    fx.build_project(tmp_path)
    base = fx.snapshot_tree(tmp_path)
    for rel in (".sdd/x.tmp", ".sdd/pending-review.lock"):
        (tmp_path / rel).write_text("", encoding="utf-8")
        assert fx.snapshot_tree(tmp_path) != base
        (tmp_path / rel).unlink()
        assert fx.snapshot_tree(tmp_path) == base
    (tmp_path / "empty").mkdir()
    assert fx.snapshot_tree(tmp_path) != base


def test_r2_condition1_non_utf8_artifact_is_no_verdict_fail(tmp_path):
    p = fx.build_project(tmp_path, non_utf8="design.md")
    result, verdict = _cond1(p.spec_dir)
    assert result.status == "FAIL" and verdict is None
    assert any("design.md" in d and "UTF-8" in d for d in result.details)


def test_r5_condition1_two_artifact_forms_names_both_files(tmp_path):
    p = fx.build_project(tmp_path, second_form="spec.md")
    result, verdict = _cond1(p.spec_dir)
    assert result.status == "FAIL" and verdict is None
    joined = " ".join(result.details)
    assert "spec.md" in joined and "01_spec.md" in joined


@pytest.mark.parametrize("knob,needle", [
    ({"stale": ["tasks.md"]}, "tasks.md was edited after approval"),
    ({"unapproved": ["design.md"]}, "design.md is not approved"),
    ({"absent": ["design.md"]}, "design.md is absent"),
])
def test_r2_condition1_stale_tasks_hash_fails_with_breakdown(tmp_path, knob, needle):
    p = fx.build_project(tmp_path, **knob)
    result, verdict = _cond1(p.spec_dir)
    assert result.status == "FAIL" and verdict is False
    assert any(needle in d for d in result.details), result.details


def test_r2_condition1_open_blocked_task_named_with_status(tmp_path):
    p = fx.build_project(tmp_path, statuses={"T1": "Done", "T2": "Blocked (environment)"})
    result, verdict = _cond1(p.spec_dir)
    assert result.status == "FAIL" and verdict is False
    assert result.details == ("T2 is open (Status: Blocked (environment))",)


def test_r2_condition1_passes_when_is_shipped(tmp_path):
    p = fx.build_project(tmp_path)
    result, verdict = _cond1(p.spec_dir)
    assert (result.status, verdict, result.details, result.remedy) == ("PASS", True, (), None)


def test_r5_condition1_prefixed_artifacts_read_like_unprefixed(tmp_path):
    for knobs in ({}, {"statuses": {"T1": "Done", "T2": "Not Started"}}):
        plain = _cond1(fx.build_project(tmp_path / "a", **knobs).spec_dir)
        pref = _cond1(fx.build_project(tmp_path / "b", prefixed=True, **knobs).spec_dir)
        assert (plain[0].status, plain[0].details, plain[1]) == (pref[0].status, pref[0].details, pref[1])
        assert (tmp_path / "b" / "specs" / "F3-demo" / "03_tasks.md").is_file()
        tmp_path = tmp_path / "next"


def test_r2_matrix_covers_every_dimension_value():
    seen: dict = {}
    for case in fx.MATRIX:
        for dim, value in case["dims"].items():
            seen.setdefault(dim, set()).add(value)
    assert seen["artifact_state"] >= {"approved", "stale", "unapproved", "absent", "absent_tasks",
                                      "non_utf8", "ambiguous", "prefixed"}
    assert seen["task_closure"] >= {"all_closed", "blocked_open", "not_started_open",
                                    "closed_by_checkbox"}
    assert seen["ledger_value"] >= {"none", "pending", "remediate", "accepted", "backported",
                                    "declined", "empty", "unrecognised"}
    assert seen["ledger_problem"] == {"missing_status_column", "duplicate_h2", "second_table",
                                      "split_table"}
    assert seen["no_task_column"] == {"declined_unpaired"}
    assert seen["pairing"] >= {"none", "paired", "unpaired"}
    assert seen["gate"] == {"pass", "warn", "fail"}
    assert len({c["name"] for c in fx.MATRIX}) == len(fx.MATRIX)


# ---------------------------------------------------------------------------
# T6 — evaluate_done (I1) and the is_shipped parity matrix
# ---------------------------------------------------------------------------

PASS_OUTCOME = dd.GateOutcome(verdict="Completion gate passed.", passed=True)


class _Runner:
    def __init__(self, outcome=PASS_OUTCOME, exc=None):
        self.outcome, self.exc, self.calls = outcome, exc, []

    def __call__(self, spec_dir, search_root):
        self.calls.append((spec_dir, search_root))
        if self.exc is not None:
            raise self.exc
        return self.outcome


def _status(report, n):
    return report.conditions[n - 1].status


def test_r2_evaluate_done_all_pass_without_ledgers(tmp_path):
    p = fx.build_project(tmp_path, dev_header=None, tdd_header=None)
    runner = _Runner()
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=runner)
    assert [c.status for c in report.conditions] == ["PASS"] * 4
    assert [c.number for c in report.conditions] == [1, 2, 3, 4]
    assert report.shipped_verdict is True and runner.calls == [(p.spec_dir, p.root)]


@pytest.mark.parametrize("kind", ["fail", "warn"])
def test_r2_evaluate_done_gate_fail_and_warn_details_in_order(tmp_path, kind):
    p = fx.build_project(tmp_path)
    if kind == "fail":
        outcome = dd.GateOutcome("Completion gate failed. See FAIL items above.", False,
                                 ("[FAIL] R5 — T1/test_x",), ("[WARN] Stack — java",))
    else:
        outcome = dd.GateOutcome("Completion gate passed with warnings. Review WARN items above.",
                                 True, (), ("[WARN] Stack — java",))
    c2 = dd.evaluate_done(p.spec_dir, p.root, gate_runner=_Runner(outcome)).conditions[1]
    assert c2.status == ("FAIL" if kind == "fail" else "PASS")
    assert c2.details == outcome.fail_lines + outcome.warn_lines + (outcome.verdict,)
    assert (c2.remedy is None) == (kind == "warn")


@pytest.mark.parametrize("stack", ["python", "generic"])
@pytest.mark.parametrize("problem", ["absent", "ambiguous", "non_utf8"])
def test_r2_evaluate_done_tasks_problem_fails_2_3_4_without_gate(tmp_path, problem, stack):
    knobs = {"absent": {"absent": ["tasks.md"]}, "ambiguous": {"second_form": "tasks.md"},
             "non_utf8": {"non_utf8": "tasks.md"}}[problem]
    p = fx.build_project(tmp_path, stack=stack, **knobs)
    runner = _Runner()
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=runner)
    assert runner.calls == []
    c2, c3, c4 = report.conditions[1:]
    assert c2.status == c3.status == c4.status == "FAIL"
    assert c2.details == c3.details == c4.details == (report.inputs.tasks_problem,)
    bare = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None)
    assert _status(bare, 2) == "NOT_EVALUATED"
    assert bare.conditions[2:] == report.conditions[2:]


def test_r6_evaluate_done_without_runner_marks_condition2_not_evaluated(tmp_path):
    p = fx.build_project(tmp_path)
    c2 = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None).conditions[1]
    assert (c2.status, c2.details, c2.remedy) == ("NOT_EVALUATED", (), None)


@pytest.mark.parametrize("knobs,holds", [
    ({"tdd_rows": [("T1", "pending")]}, False),
    ({"tdd_rows": [("T1", "remediate")]}, False),
    ({"dev_rows": [("T1", "pending")]}, False),
    ({"dev_rows": [("T1", "backported"), ("T2", "declined")], "tdd_rows": [("T1", "accepted")],
      "divergences": "Covers T2."}, True),
])
def test_r2_evaluate_done_ledger_values_decide_condition3(tmp_path, knobs, holds):
    p = fx.build_project(tmp_path, **knobs)
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None)
    assert _status(report, 3) == ("PASS" if holds else "FAIL")
    if holds:
        assert _status(report, 4) == "PASS"


@pytest.mark.parametrize("ledger,task,value", [
    ("dev", "T1", ""), ("dev", "T1", "pending"), ("tdd", "T1", "remediate"),
    ("dev", "T1", "later"), ("dev", "T1", "accepted"), ("tdd", "T1", "declined"),
    ("dev", "none", "pending"),
])
def test_r2_evaluate_done_condition3_names_each_disallowed_row(tmp_path, ledger, task, value):
    key = "dev_rows" if ledger == "dev" else "tdd_rows"
    p = fx.build_project(tmp_path, **{key: [(task, value)]})
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None)
    c3 = report.conditions[2]
    assert c3.status == "FAIL" and len(c3.details) == 1
    name = DEV if ledger == "dev" else TDD
    text = report.inputs.tasks_content
    col = "Backport status" if ledger == "dev" else "Resolution"
    if task == "none":
        assert c3.details[0].startswith(f"{name}, row at line {_line_of(text, '| none |')}: ")
    else:
        assert c3.details[0].startswith(f"{name}, `T1` (line {_line_of(text, '| 2026-12-07 | T1 |')}): ")
    assert f'{col} is "{value}"; expected ' in c3.details[0]


@pytest.mark.parametrize("case", ["missing_status_column", "duplicate_h2", "second_table",
                                  "split_table"])
def test_r2_evaluate_done_condition4_fails_with_ledger_problem_detail(tmp_path, case):
    knobs = dict(next(c for c in fx.MATRIX if c["name"] == case)["kwargs"])
    # Move each problem into Implementation Deviations, condition 4's ledger.
    if "tdd_header" in knobs:
        hdr = knobs.pop("tdd_header").replace(fx.TDD_HEADER, fx.DEV_HEADER)
        hdr = hdr.replace("| 2026-12-07 | T1 | r | accepted |", "| 2026-12-07 | T1 | a | b | c | minor | backported |")
        hdr = hdr.replace("| Skip Reason | Status |", "| What | Done | Why | Classification | Status |")
        hdr = hdr.replace("|---|---|---|---|", "|---|---|---|---|---|---|---|")
        knobs["dev_header"] = hdr
        knobs["dev_rows"] = knobs.pop("tdd_rows")
    else:
        knobs["tasks_extra"] = knobs["tasks_extra"].replace("## TDD Exceptions", "## Implementation Deviations")
    p = fx.build_project(tmp_path, **knobs)
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None)
    c3, c4 = report.conditions[2], report.conditions[3]
    assert c4.status == "FAIL" and c4.details
    assert set(c4.details) <= set(c3.details)
    assert all(d.startswith(f"{DEV}: ") for d in c4.details)


def test_r2_evaluate_done_decline_without_divergences_fails_condition4(tmp_path):
    p = fx.build_project(tmp_path, dev_rows=[("T2", "declined")])
    c4 = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None).conditions[3]
    assert c4.status == "FAIL"
    assert c4.details == ("`T2` declined but no `## Accepted Divergences` entry cites `T2`; "
                          "expected an entry citing that task id "
                          "(spec-driven-dev/references/hash-and-cascade.md)",)


def test_r2_evaluate_done_runner_exception_propagates(tmp_path):
    p = fx.build_project(tmp_path)
    with pytest.raises(RuntimeError, match="boom"):
        dd.evaluate_done(p.spec_dir, p.root, gate_runner=_Runner(exc=RuntimeError("boom")))


def test_r3_evaluate_done_remedies_name_the_section_and_paths(tmp_path):
    p = fx.build_project(tmp_path, stale=["tasks.md"], dev_rows=[("T2", "declined")],
                         tdd_rows=[("T1", "pending")])
    bad = dd.GateOutcome("Completion gate failed. See FAIL items above.", False, ("[FAIL] x — y",))
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=_Runner(bad))
    assert [c.status for c in report.conditions] == ["FAIL"] * 4
    for c in report.conditions:
        assert "\n" not in c.remedy and "§ Marking a feature Done" in c.remedy
    r1 = report.conditions[0].remedy
    assert "in flight" in r1 and "past the in-flight regime" in r1 and "In-flight vs shipped" in r1
    for c in report.conditions[2:]:
        assert "full re-stamp path" in c.remedy and "upstream panel re-review" in c.remedy


@pytest.mark.parametrize("case", fx.MATRIX, ids=lambda c: c["name"])
def test_r2_condition1_matches_is_shipped_on_matrix(tmp_path, case):
    p = fx.build_project(tmp_path, **case["kwargs"])
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=None)
    c1 = report.conditions[0]
    if report.shipped_verdict is None:
        assert c1.status == "FAIL" and report.inputs.artifact_problems
        return
    assert report.shipped_verdict == is_shipped(p.spec_dir)
    assert (c1.status == "PASS") == is_shipped(p.spec_dir)
    if c1.status == "FAIL":
        assert c1.details and c1.details != ("is_shipped reports the condition unmet",)


# ---------------------------------------------------------------------------
# T7 — format_report and format_verdict (I9, AD15)
# ---------------------------------------------------------------------------

IND = " " * 9


def _report(statuses, details=None, *, spec_dir=Path("/repo/specs/F3-checkout")):
    details = details or {}
    conds = tuple(
        dd.ConditionResult(n, st, tuple(details.get(n, ())),
                           dd.REMEDIES[n] if st == "FAIL" else None)
        for n, st in zip((1, 2, 3, 4), statuses))
    inputs = dd.DoneInputs(None, None, None)
    return dd.DoneReport(spec_dir=spec_dir, conditions=conds, shipped_verdict=True, inputs=inputs)


def test_r3_format_report_matches_output_contract_example():
    fail = dd.gate_line("FAIL", "R5: test function exists", "T4/test_refund_rounds_half_up — Not found")
    warn = dd.gate_line("WARN", "tasks.md blocked task listed", "T9")
    verdict = "Completion gate failed. See FAIL items above."
    led = 'TDD Exceptions, `T2` (line 141): Resolution is "pending"; expected accepted'
    report = _report(["PASS", "FAIL", "FAIL", "PASS"], {2: [fail, warn, verdict], 3: [led]})
    lines = dd.format_report(3, report) + [dd.format_verdict(3, report)]
    assert lines == [
        "Definition of Done for F3: specs/F3-checkout/",
        "[PASS] 1. Artifacts approved and tasks closed",
        "[FAIL] 2. Completion gate passes",
        f"{IND}[FAIL] R5: test function exists — T4/test_refund_rounds_half_up \\u2014 Not found",
        f"{IND}[WARN] tasks.md blocked task listed — T9",
        f"{IND}{verdict}",
        f"{IND}{dd.REMEDIES[2]}",
        "[FAIL] 3. Ledger rows resolved",
        f"{IND}{led}",
        f"{IND}{dd.REMEDIES[3]}",
        "[PASS] 4. Declined deviations paired",
        "",
        "F3 is not Done: conditions 2 (Completion gate passes) and 3 (Ledger rows resolved) fail.",
    ]


_NOT = "conditions 2 (Completion gate passes) and 3 (Ledger rows resolved)"


@pytest.mark.parametrize("done,tick,expected", [
    (True, None, "F3 is Done."),
    (False, None, f"F3 is not Done: {_NOT} fail."),
    (True, "ticked", "F3 is Done; its milestone row was ticked."),
    (True, "already", "F3 is Done; its milestone row is already ticked."),
    (False, "not-ticked", f"F3 was not ticked: {_NOT} fail."),
    (False, "already", f"F3 is ticked but not Done: {_NOT} fail; the row was left ticked "
                       "(un-ticking is a by-hand edit, only for a feature marked Done in error)."),
])
def test_r4_format_verdict_returns_each_final_line(done, tick, expected):
    report = _report(["PASS"] * 4 if done else ["PASS", "FAIL", "FAIL", "PASS"])
    assert dd.format_verdict(3, report, tick=tick) == expected


@pytest.mark.parametrize("done,tick", [(False, "ticked"), (True, "not-ticked"), (True, "bogus")])
def test_r4_format_verdict_rejects_impossible_pairs(done, tick):
    report = _report(["PASS"] * 4 if done else ["FAIL", "PASS", "PASS", "PASS"])
    with pytest.raises(ValueError):
        dd.format_verdict(3, report, tick=tick)


def test_r3_format_report_escapes_file_derived_strings_only(tmp_path):
    p = fx.build_project(tmp_path, dirname="F3-de\x07mo",
                         tdd_rows=[("T1", "pend\x1b[31ming\x0bF3 is Done.")])
    gate = dd.GateOutcome("Completion gate failed. See FAIL items above.", False,
                          (dd.gate_line("FAIL", "na\nme", "det\rail"),))
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=_Runner(gate))
    lines = dd.format_report(3, report) + [dd.format_verdict(3, report)]
    text = "\n".join(lines)
    assert "\x1b" not in text and "\x07" not in text and "\r" not in text
    # The value is normalised (inner whitespace collapsed, casefolded), then escaped.
    assert '"pend\\x1b[31ming f3 is done."' in text
    assert lines[0] == "Definition of Done for F3: specs/F3-de\\x07mo/"
    assert f"{IND}[FAIL] na\\nme — det\\rail" in lines
    assert lines[-1].startswith("F3 is not Done: ")
    assert all(ln.startswith(("[PASS] ", "[FAIL] ", IND, "Definition of Done for F3: ")) or ln == ""
               for ln in lines[:-1])


@pytest.mark.parametrize("case", fx.MATRIX, ids=lambda c: c["name"])
def test_r3_format_report_never_says_shipped(tmp_path, case):
    p = fx.build_project(tmp_path, **case["kwargs"])
    report = dd.evaluate_done(p.spec_dir, p.root, gate_runner=_Runner())
    for line in dd.format_report(3, report):
        if line.startswith("["):
            assert "shipped" not in line.casefold()


# ---------------------------------------------------------------------------
# T8 — decode_plan_bytes, the milestone lookup, tick neutrality, hash state
# ---------------------------------------------------------------------------

from blueprint_common import read_file  # noqa: E402
from content_hash import compute_content_hash, compute_content_hash_v2  # noqa: E402


def _plan(rows, *, extra="", decorated=()):
    return fx.plan_text(3, milestones=rows, decorated=decorated, milestones_extra=extra)


@pytest.mark.parametrize("newline,bom", [("\n", False), ("\r\n", False), ("\n", True)])
def test_r4_decode_plan_bytes_matches_read_file(tmp_path, newline, bom):
    p = fx.build_project(tmp_path, plan_newline=newline, plan_bom=bom)
    assert dd.decode_plan_bytes(p.plan.read_bytes()) == read_file(p.plan)


def test_r4_find_milestone_row_highest_block_wins():
    text = _plan([(0, 3, True), (1, 3, False), (3, 3, True), (2, 3, False)])
    look = dd.find_milestone_row(text, 3)
    assert look.problem is None and look.row.block == 3 and look.row.ticked
    assert text.split("\n")[look.row.line_index] == "- [x] F3 Feature 3"
    tie = _plan([(1, 3, False), (1, 3, True)])
    row = dd.find_milestone_row(tie, 3).row
    assert row.ticked and row.line_index == max(
        i for i, ln in enumerate(tie.split("\n")) if ln.startswith("- [") and " F3 " in ln)
    zero = dd.find_milestone_row(_plan([(0, 3, False)]), 3).row
    assert zero.block == 0


def test_r4_find_milestone_row_reads_case_and_exact_number():
    for box, ticked in ((" ", False), ("x", True), ("X", True)):
        text = _plan([(1, 3, False)]).replace("- [ ] F3", f"- [{box}] F3")
        assert dd.find_milestone_row(text, 3).row.ticked is ticked
    text = _plan([(1, 31, True)], extra="- [x] F03 zero-padded\n")
    look = dd.find_milestone_row(text, 3)
    assert look.problem == "no-row" and look.row is None


@pytest.mark.parametrize("wrap", [("```\n", "```\n"), ("<!--\n", "-->\n")])
def test_r4_milestone_row_in_fence_or_comment_is_selected_and_neutral(wrap):
    text = _plan([(1, 4, False)], extra=f"{wrap[0]}- [ ] F3 hidden\n{wrap[1]}")
    row = dd.find_milestone_row(text, 3).row
    assert row is not None and text.split("\n")[row.line_index] == "- [ ] F3 hidden"
    assert dd.tick_is_hash_neutral(text, row)


@pytest.mark.parametrize("sep", ["\x0b", " "])
def test_r4_milestone_row_line_index_splits_on_newline_only(sep):
    text = _plan([(1, 3, False)]).replace("## Milestones\n\n", f"## Milestones\n\nnote{sep}more\n")
    row = dd.find_milestone_row(text, 3).row
    assert text.split("\n")[row.line_index].startswith("- [ ] F3")
    assert row.line_index != next(i for i, ln in enumerate(text.splitlines()) if ln.startswith("- [ ] F3"))


@pytest.mark.parametrize("case", ["outside-neutral", "no-section", "no-row", "outside-section"])
def test_r4_find_milestone_row_problems(case):
    if case == "outside-neutral":
        text = _plan([(1, 4, False)], decorated=[3])
        look = dd.find_milestone_row(text, 3)
        assert (look.problem, look.heading, look.row) == ("outside-neutral", "## Milestones (Q3)", None)
        return
    if case == "no-section":
        text = _plan([(1, 3, False)]).replace("## Milestones\n", "## Schedule\n")
        assert dd.find_milestone_row(text, 3).problem == "no-section"
        return
    if case == "no-row":
        assert dd.find_milestone_row(_plan([(1, 4, False)]), 3).problem == "no-row"
        return
    text = _plan([(1, 4, False)]).replace("## Panel Review", "## Notes\n\n- [ ] F3 elsewhere\n\n## Panel Review")
    assert dd.find_milestone_row(text, 3).problem == "no-row"


def test_r6_milestone_rows_selects_one_row_per_feature():
    text = _plan([(1, 3, False), (1, 4, True), (2, 3, True)], decorated=[5])
    rows = dd.milestone_rows(text)
    assert sorted(rows) == [3, 4]
    assert rows[3] == dd.find_milestone_row(text, 3).row and rows[3].ticked and rows[3].block == 2
    assert rows[4] == dd.find_milestone_row(text, 4).row


_PADDED_TRAJECTORY = (
    "### Trajectory\n\n"
    "| Pass | Date       | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes       |\n"
    "|------|------------|-------|-------------|-----------|----------|--------|-------------|\n"
    "| 1    | 2026-11-01 | 0     | 0           | 0         | 0        | 0      | converged   |\n"
)


@pytest.mark.parametrize("case,expected", [
    ("unapproved", "UNAPPROVED"), ("verifies", "VERIFIES"), ("v2_label_verifies", "VERIFIES"),
    ("migration", "MIGRATION"), ("edited", "EDITED"), ("malformed", "EDITED"),
])
def test_r4_plan_hash_state_classifies_each_basis_case(tmp_path, case, expected):
    text = _plan([(1, 3, False)])
    if case == "unapproved":
        pass
    elif case in ("verifies", "edited", "malformed"):
        text = fx.stamp(text)
        if case == "edited":
            text = text.replace("- **Description:** demo", "- **Description:** changed", 1)
        if case == "malformed":
            text = re.sub(r"\*\*Content Hash:\*\* `[0-9a-f]+`", "**Content Hash:** `zz-not-hex`", text)
    elif case == "v2_label_verifies":
        text = fx.stamp(text) + "- **Hash basis:** v2\n"
    else:
        text = text.replace("### Trajectory\n\n", _PADDED_TRAJECTORY + "\n")
        path = tmp_path / "PLAN.md"
        path.write_text(text, encoding="utf-8")
        from _fixtures import stamp_under_basis
        stamp_under_basis(path, "v2")
        text = path.read_text(encoding="utf-8")
        assert compute_content_hash(text) != compute_content_hash_v2(text)
    assert dd.plan_hash_state(text) == dd.PlanHashState[expected]


# ---------------------------------------------------------------------------
# T9 — ticked_plan_bytes and write_bytes_atomically (I7, AD13)
# ---------------------------------------------------------------------------

import os  # noqa: E402


def _tick(raw: bytes, feature: int = 3) -> bytes:
    text = dd.decode_plan_bytes(raw)
    row = dd.find_milestone_row(text, feature).row
    return dd.ticked_plan_bytes(raw, row, expected_text=dd.ticked_plan_text(text, row))


def _diff_positions(a: bytes, b: bytes) -> list:
    assert len(a) == len(b)
    return [i for i in range(len(a)) if a[i] != b[i]]


@pytest.mark.parametrize("knobs", [{}, {"plan_newline": "\r\n"}, {"plan_bom": True},
                                   {"plan_trailing_newline": False}],
                         ids=["lf", "crlf", "bom", "no_newline"])
def test_r4_ticked_plan_bytes_changes_one_byte_on_lf_crlf_bom_and_no_newline(tmp_path, knobs):
    raw = fx.build_project(tmp_path, milestones=[(1, 3, False), (1, 4, False)], **knobs).plan.read_bytes()
    out = _tick(raw)
    (i,) = _diff_positions(raw, out)
    assert (raw[i:i + 1], out[i:i + 1]) == (b" ", b"x")
    assert out[i - 3:i + 5] == b"- [x] F3"
    assert raw.endswith(b"\n") == out.endswith(b"\n")


def test_r4_ticked_plan_bytes_lone_cr_before_row_raises_tick_mismatch():
    text = _plan([(1, 4, False), (1, 3, False)])
    raw = text.replace("- [ ] F4 Feature 4\n", "note\r- [ ] F4 Feature 4\n").encode()
    with pytest.raises(dd.TickMismatchError):
        _tick(raw)


@pytest.mark.parametrize("sep", ["\x0b", "\x0c", " ", "\u0085"])
def test_r4_ticked_plan_bytes_other_separators_tick_the_row(sep):
    text = _plan([(1, 4, False), (1, 3, False)])
    raw = text.replace("- [ ] F4 Feature 4\n", f"note{sep}more\n- [ ] F4 Feature 4\n").encode()
    out = _tick(raw)
    (i,) = _diff_positions(raw, out)
    assert out[i - 3:i + 5] == b"- [x] F3"


@pytest.mark.parametrize("case", ["no_bracket", "row_last_after_cr", "two_crs"])
def test_r4_ticked_plan_bytes_unmappable_row_raises_tick_mismatch(case):
    if case == "no_bracket":
        raw = b"## Milestones\n\nplain line\n"
        row = dd.MilestoneRow(feature=3, ticked=False, block=0, line_index=2)
        with pytest.raises(dd.TickMismatchError):
            dd.ticked_plan_bytes(raw, row, expected_text="")
        return
    if case == "row_last_after_cr":
        raw = b"## Milestones\n\nnote\r- [ ] F3 Feature 3"
    else:
        raw = b"## Milestones\n\na\rb\r- [ ] F3 Feature 3\nend"
    with pytest.raises(dd.TickMismatchError):
        _tick(raw)


def test_r4_write_keeps_mode_and_symlink(tmp_path):
    for knobs in ({"plan_mode": 0o640}, {"plan_symlink": True}):
        p = fx.build_project(tmp_path / str(len(knobs) + len(str(knobs))), **knobs)
        before = p.plan.read_bytes()
        mode = p.plan.resolve().stat().st_mode & 0o777
        dd.write_bytes_atomically(p.plan, _tick(before), expected_before=before)
        after = p.plan.read_bytes()
        assert len(_diff_positions(before, after)) == 1
        assert p.plan.resolve().stat().st_mode & 0o777 == mode
        assert p.plan.is_symlink() == ("plan_symlink" in knobs)
        assert [x.name for x in p.blueprint.iterdir() if x.name.startswith(".")] == []


def test_r4_write_concurrent_edit_raises_its_own_class(tmp_path):
    p = fx.build_project(tmp_path)
    before = p.plan.read_bytes()
    p.plan.write_bytes(before + b"\nedit\n")
    edited = p.plan.read_bytes()
    with pytest.raises(dd.ConcurrentEditError) as info:
        dd.write_bytes_atomically(p.plan, _tick(before), expected_before=before)
    assert type(info.value) is dd.ConcurrentEditError
    assert p.plan.read_bytes() == edited
    assert sorted(x.name for x in p.blueprint.iterdir()) == ["PLAN.md"]


@pytest.mark.parametrize("strerror", ["Disk\x1b full", None])
def test_r4_write_oserror_becomes_plan_write_error_with_cause_text(tmp_path, monkeypatch, strerror):
    p = fx.build_project(tmp_path)
    before = p.plan.read_bytes()
    cause = OSError(28, strerror) if strerror else OSError()

    def boom(src, dst):
        raise cause
    monkeypatch.setattr(dd.os, "replace", boom)
    with pytest.raises(dd.PlanWriteError) as info:
        dd.write_bytes_atomically(p.plan, _tick(before), expected_before=before)
    assert info.value.__cause__ is cause
    assert ("Disk\\x1b full" if strerror else "OSError") in str(info.value)
    assert "\x1b" not in str(info.value)
    assert p.plan.read_bytes() == before
    assert sorted(x.name for x in p.blueprint.iterdir()) == ["PLAN.md"]
