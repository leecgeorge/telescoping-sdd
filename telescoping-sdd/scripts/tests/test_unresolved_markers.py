"""Set 4 R7–R9 — the shared resolution check (C3, AD5–AD8).

Unresolved markers (case-sensitive, code-masked), unchecked open questions
(any label inside `## Open Questions`, plus today's `- [ ] Q<n>:` rule), and the
handed-on `[>]` form. `validate_spec.validate_resolved` and
`validate_blueprint.validate_resolved` both delegate to
`blueprint_common.add_resolution_checks` (T10), so parity holds by construction;
the parity tests here catch a later re-fork.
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


def _general(content: str) -> list:
    return [m.text for m in bc.scan_unresolved_markers(content) if m.kind == "unresolved_general"]


def _tbds(content: str) -> list:
    return [m.text for m in bc.scan_unresolved_markers(content) if m.kind == "tbd"]


def _qlines(content: str) -> list:
    return [n for n, _ in bc.find_unchecked_questions(content)]


# ===========================================================================
# T9 — markers (R7, AD6)
# ===========================================================================

def test_markers_only_upper_case_keywords_and_triple_question_mark():
    text = "TODO one\nFIXME two\nXXX three\nHACK four\nwhat ??? now\n"
    assert _general(text) == ["TODO", "FIXME", "XXX", "HACK", "???"]


def test_markers_ignored_inside_inline_code_and_fences():
    text = ('run `grep -n "TODO"` here\narn `arn:aws:iam::???:role/x`\n'
            "```\nFIXME in a fence\n???\n```\n")
    assert _general(text) == []


def test_lower_and_mixed_case_words_are_not_markers():
    assert _general("a todo list, a hack, xxx\nTodo Fixme Hack Xxx\n") == []


def test_unclosed_backtick_does_not_hide_later_markers():
    assert _general("an unclosed ` tick here\nTODO later\n") == ["TODO"]


def test_unclosed_fence_hides_later_markers():
    # AD6 keeps CommonMark's mask-to-end reading for the marker scan.
    assert _general("prose\n```\nTODO after a stray fence\n") == []


def test_bracketed_tbd_inside_code_is_not_found():
    assert _tbds("a `[TBD]` span\n```\n[TBD: fenced]\n```\n") == []


def test_bracketed_tbd_in_prose_is_found():
    assert _tbds("decide [TBD: pick one] soon\n") == ["[TBD: pick one]"]


def test_found_detail_lists_whole_match():
    result = bc.ValidationResult()
    bc.add_resolution_checks("what ??? and TODO\n", "spec.md", result)
    check = [c for c in result.checks if c[0] == "spec.md has no unresolved markers (TODO/FIXME/???)"]
    assert check and check[0][2] == "Found: ???, TODO"


# ===========================================================================
# T9 — open questions (R8, AD7)
# ===========================================================================

_OQ = "# Doc\n\n## Open Questions\n\n{body}\n## Approval\n\n- [ ] Approved\n"


def test_relabelled_dq_item_counted():
    assert _qlines(_OQ.format(body="- [ ] DQ1: relabelled?\n")) == [5]


def test_unlabelled_unchecked_item_in_open_questions_counted():
    assert _qlines(_OQ.format(body="- [ ] Which cache?\n  - [ ] nested too\n")) == [5, 6]


def test_q_labelled_item_in_open_questions_counted_once():
    assert _qlines(_OQ.format(body="- [ ] Q1: both rules\n")) == [5]


def test_q_line_outside_open_questions_still_counted():
    assert _qlines("# Doc\n\n- [ ] Q2: stray\n\n## Open Questions\n\nNone.\n") == [3]


def test_unlabelled_boxes_outside_open_questions_not_counted():
    text = ("# Doc\n\n## Success Criteria\n\n- [ ] it works\n\n"
            "## Open Questions\n\n- [x] Q1: answered\n\n## Approval\n\n- [ ] Approved\n")
    assert _qlines(text) == []


def test_commented_unlabelled_item_not_counted_but_commented_q_line_is():
    body = "<!--\n- [ ] Which cache?\n- [ ] Q3: in a comment\n-->\n"
    assert _qlines(_OQ.format(body=body)) == [7]


@pytest.mark.parametrize("opener", ["```", "<!--"])
def test_unclosed_fence_or_comment_above_open_question_still_counted(opener):
    text = f"# Doc\n\n{opener}\n\n## Open Questions\n\n- [ ] Which cache?\n"
    assert _qlines(text) == [7]


# ===========================================================================
# T9 — handed-on questions (R9, AD8)
# ===========================================================================

def _handed(body: str) -> list:
    return bc.find_handed_on_questions(_OQ.format(body=body))


@pytest.mark.parametrize("body,label,dest", [
    ("- [>] Q1: Which flag? — handed on to F7\n", "Q1", "F7"),
    ("- [>] Q2: Which cache backend? — handed on to design.md\n", "Q2", "design.md"),
    ("- [>] Q3: Ordering? — handed on to 03_tasks.md\n", "Q3", "03_tasks.md"),
    ("- [>] Q4: Ends a sentence — handed on to design.md.\n", "Q4", "design.md"),
    ("- [>] Q5: Wrapped item\n  — handed on to F12, see notes\n", "Q5", "F12"),
    ("- [>] Q6: Backticked — handed on to `02_design.md`\n", "Q6", "02_design.md"),
    ("- [>] Q7: İİ Handed On To design.md\n", "Q7", "design.md"),
    ("- [>] Which port? — handed on to F2\n", None, "F2"),
])
def test_handed_on_item_parsed(body, label, dest):
    items = _handed(body)
    assert len(items) == 1
    assert (items[0].label, items[0].destination, items[0].lineno) == (label, dest, 5)


@pytest.mark.parametrize("body", [
    "- [>] Q1: Which flag?\n",
    "- [>] Q1: Which flag? — handed on to later\n",
    "- [>] Q1: Which flag? — handed on to\n",
])
def test_handed_on_item_without_valid_destination_fails(body):
    items = _handed(body)
    assert len(items) == 1 and items[0].destination is None
    result = bc.ValidationResult()
    bc.add_resolution_checks(_OQ.format(body=body), "spec.md", result)
    fails = [c for c in result.checks if c[0] == "spec.md handed-on question names a destination"]
    assert len(fails) == 1 and str(getattr(fails[0][1], "value", fails[0][1])) == "FAIL"
    assert fails[0][2] == (
        "Q1: a handed-on question needs a destination (F<n> or an artifact filename), "
        "for example: - [>] Q2: Which cache backend? — handed on to design.md")


def test_handed_on_destination_existence_not_checked():
    items = _handed("- [>] Q1: x — handed on to F99\n")
    assert items[0].destination == "F99"


def test_handed_on_box_outside_open_questions_ignored():
    text = "# Doc\n\n- [>] Q1: elsewhere — handed on to F2\n\n## Open Questions\n\nNone.\n"
    assert bc.find_handed_on_questions(text) == []
    assert bc.find_unchecked_questions(text) == []


def test_commented_handed_on_example_ignored_unless_comment_unclosed():
    closed = "<!--\n- [>] Q2: Which cache backend? — handed on to design.md\n-->\n"
    assert _handed(closed) == []
    unclosed = "<!--\n- [>] Q2: Which cache backend? — handed on to design.md\n"
    assert [q.destination for q in _handed(unclosed)] == ["design.md"]


def test_handed_on_patterns_have_no_nested_unbounded_repeat():
    h.assert_no_nested_unbounded_repeat(bc.HANDED_ON_DESTINATION, bc.HANDED_ON_PHRASE)


def test_add_resolution_checks_names_and_order():
    text = _OQ.format(body=(
        "- [>] Q1: Which flag? — handed on to F7\n"
        "- [>] Q2: Where? — handed on to later\n"
    )) + "\n[TBD]\nTODO\n"
    result = bc.ValidationResult()
    bc.add_resolution_checks(text, "PLAN.md", result)
    got = [(c[0], str(getattr(c[1], "value", c[1])), c[2]) for c in result.checks]
    assert got == [
        ("PLAN.md has no unresolved open questions", "PASS", ""),
        ("PLAN.md open question handed on", "PASS", "Q1: handed on to F7"),
        ("PLAN.md handed-on question names a destination", "FAIL",
         "Q2: a handed-on question needs a destination (F<n> or an artifact filename), "
         "for example: - [>] Q2: Which cache backend? — handed on to design.md"),
        ("PLAN.md has no [TBD] decisions", "FAIL", "1 [TBD] marker(s) found"),
        ("PLAN.md has no unresolved markers (TODO/FIXME/???)", "WARN", "Found: TODO"),
    ]


# ===========================================================================
# T10 — both validators delegate (AD5): parity and per-tier criteria
# ===========================================================================

_PLUGIN = _SHARED.parent
_VS_DIR = _PLUGIN / "skills" / "spec-driven-dev" / "scripts"
_VB_DIR = _PLUGIN / "skills" / "project-blueprint" / "scripts"


def _mod(name: str, where: Path):
    if str(where) not in sys.path:
        sys.path.insert(0, str(where))
    return sys.modules.get(name) or importlib.import_module(name)


def _sev(result, name: str):
    hits = [c for c in result.checks if c[0] == name]
    assert hits, (name, [c[0] for c in result.checks])
    return str(getattr(hits[0][1], "value", hits[0][1]))


_PARITY_TEXTS = [
    "TODO and ??? and a `FIXME` span\n[TBD: x]\n",
    "## Open Questions\n\n- [ ] DQ1: relabelled\n- [x] Q2: done\n",
    "## Open Questions\n\n- [>] Q1: a — handed on to F7\n- [>] Q2: b — handed on to later\n",
]


@pytest.mark.parametrize("text", _PARITY_TEXTS)
def test_validate_resolved_parity_in_process(text):
    vs, vb = _mod("validate_spec", _VS_DIR), _mod("validate_blueprint", _VB_DIR)
    a, b = vs.ValidationResult(), vb.ValidationResult()
    vs.validate_resolved(text, "x.md", a)
    vb.validate_resolved(text, "x.md", b)
    assert a.checks == b.checks
    if "???" in text:
        found = [c[2] for c in a.checks if c[0].startswith("x.md has no unresolved markers")]
        assert found == ["Found: TODO, ???"]


_R7 = [
    ("`TODO` and `FIXME`\n```\n??? and HACK\n```\n", "markers", "PASS"),
    ("a todo list, a hack, xxx\n", "markers", "PASS"),
    ("Todo Fixme Hack\n", "markers", "PASS"),
    ("TODO in prose\n", "markers", "WARN"),
    ("what ??? now\n", "markers", "WARN"),
    ("a `[TBD]` span\n```\n[TBD]\n```\n", "tbd", "PASS"),
    ("an ` unclosed tick\nTODO later\n", "markers", "WARN"),
    ("decide [TBD] now\n", "tbd", "FAIL"),
]
_CHECK = {"markers": "has no unresolved markers (TODO/FIXME/???)", "tbd": "has no [TBD] decisions",
          "questions": "has no unresolved open questions"}


def _spec_result(tmp_path, insert: str):
    vs = _mod("validate_spec", _VS_DIR)
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    p = d / "spec.md"
    text = p.read_text(encoding="utf-8")
    p.write_text(text.replace("## Objective\n\n", "## Objective\n\n" + insert + "\n", 1), encoding="utf-8")
    return vs.validate_spec(d)


def _scope_result(tmp_path, insert: str):
    vb = _mod("validate_blueprint", _VB_DIR)
    bp = tmp_path / "blueprint"
    bp.mkdir(parents=True, exist_ok=True)
    (bp / "SCOPE.md").write_text("# Scope\n\n## Problem\n\n" + insert + "\n", encoding="utf-8")
    return vb.validate_scope(bp)


@pytest.mark.parametrize("insert,kind,severity", _R7)
def test_markers_criteria_spec_tier(tmp_path, insert, kind, severity):
    assert _sev(_spec_result(tmp_path, insert), f"spec.md {_CHECK[kind]}") == severity


@pytest.mark.parametrize("insert,kind,severity", _R7)
def test_markers_criteria_blueprint_tier(tmp_path, insert, kind, severity):
    assert _sev(_scope_result(tmp_path, insert), f"SCOPE.md {_CHECK[kind]}") == severity


_R8 = [
    ("## Open Questions\n\n- [ ] DQ1: relabelled\n\n## Boundaries\n\nx\n", "FAIL"),
    ("## Open Questions\n\n- [ ] Which cache?\n\n## Boundaries\n\nx\n", "FAIL"),
    ("- [ ] Q2: stray outside\n", "FAIL"),
    ("## Open Questions\n\n- [x] Q1: done\n\n## Boundaries\n\n- [ ] unlabelled elsewhere\n", "PASS"),
]


@pytest.mark.parametrize("tier", ["spec", "blueprint"])
@pytest.mark.parametrize("insert,severity", _R8)
def test_open_question_criteria_both_tiers(tmp_path, tier, insert, severity):
    if tier == "spec":
        res, name = _spec_result(tmp_path, insert), "spec.md has no unresolved open questions"
    else:
        res, name = _scope_result(tmp_path, insert), "SCOPE.md has no unresolved open questions"
    assert _sev(res, name) == severity


def test_spec_handed_on_question_prints_own_pass_line(tmp_path):
    """CLI: the handed-on question is its own PASS line, not in the open-questions detail."""
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    p = d / "spec.md"
    p.write_text(p.read_text(encoding="utf-8").replace(
        "## Open Questions\n\nNone.\n",
        "## Open Questions\n\n- [>] Q1: Which cache backend? — handed on to design.md\n"), encoding="utf-8")
    rc, out = h.run_validate(d, "--phase", "spec")
    lines = out.splitlines()
    assert "  [PASS] spec.md has no unresolved open questions" in lines
    assert "  [PASS] spec.md open question handed on — Q1: handed on to design.md" in lines


def test_plan_handed_on_question_prints_own_pass_line(tmp_path):
    """CLI: through validate_blueprint.py, `F7` as the destination."""
    bp = tmp_path / "blueprint"
    bp.mkdir()
    (bp / "PLAN.md").write_text(
        "# Plan\n\n## Feature Breakdown\n\n### F1: One\n\n## Open Questions\n\n"
        "- [>] Q1: Which flag? — handed on to F7\n- [>] Q2: Which port? — handed on to F99\n",
        encoding="utf-8")
    rc, out = h.run_blueprint(bp, "--phase", "plan")
    lines = out.splitlines()
    assert "  [PASS] PLAN.md has no unresolved open questions" in lines
    assert "  [PASS] PLAN.md open question handed on — Q1: handed on to F7" in lines
    assert "  [PASS] PLAN.md open question handed on — Q2: handed on to F99" in lines
    assert not any("handed-on question names a destination" in line for line in lines)


@pytest.mark.parametrize("tier", ["spec", "blueprint"])
def test_handed_on_question_without_destination_fails_both_tiers(tmp_path, tier):
    insert = "## Open Questions\n\n- [>] Q1: Which flag? — handed on to later\n\n## Boundaries\n\nx\n"
    if tier == "spec":
        res, fname = _spec_result(tmp_path, insert), "spec.md"
    else:
        res, fname = _scope_result(tmp_path, insert), "SCOPE.md"
    assert _sev(res, f"{fname} handed-on question names a destination") == "FAIL"


# ===========================================================================
# T27, T29, T30 — templates document the handed-on form first, inside a comment
# ===========================================================================

_SKILLS = _PLUGIN / "skills"
_HANDED_TEMPLATES = {
    "tasks-template-python.md": ("spec-driven-dev", "design.md"),
    "tasks-template-java.md": ("spec-driven-dev", "design.md"),
}


def _oq_comment(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    oq = text[text.index("## Open Questions"):]
    start = oq.index("<!--")
    return oq[start:oq.index("-->", start)]


def _assert_handed_on_doc(path: Path, dest: str):
    comment = _oq_comment(path)
    first = comment[len("<!--"):].strip().splitlines()[0]
    assert first == f"- [>] Q2: Which cache backend? — handed on to {dest}", first
    assert "handed on to <destination>" in comment
    assert "- [x]" in comment  # the resolved (ticked) form beside it
    assert "dispositioned" not in comment.lower()
    assert bc.find_handed_on_questions(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("name", ["tasks-template-python.md", "tasks-template-java.md"])
def test_tasks_templates_document_handed_on_form_first(name):
    _assert_handed_on_doc(_SKILLS / "spec-driven-dev" / "references" / name, "design.md")


@pytest.mark.parametrize("name", ["plan-template.md", "scope-template.md", "architecture-template.md"])
def test_blueprint_templates_document_handed_on_form_first(name):
    _assert_handed_on_doc(_SKILLS / "project-blueprint" / "references" / name, "F7")


def test_plan_template_done_note_states_status_decided_shipped_rule():
    # Set 15 (R1): the rule moved from the template comment into
    # project-blueprint/SKILL.md's `## Marking a feature Done` section.
    text = (_SKILLS / "project-blueprint" / "SKILL.md").read_text(encoding="utf-8")
    note = text[text.index("## Marking a feature Done\n"):]
    note = note[:note.index("\n## ", 1)]
    flat = " ".join(note.split())
    assert "every task box in tasks.md is ticked" not in flat
    assert "reads `- [x]`" not in flat
    assert "each task's Summary Status decides" in flat
    assert "`Done` or `Withdrawn` closed" in flat and "`Blocked (environment)` open" in flat


@pytest.mark.parametrize("name,dest", [
    ("spec-template-python.md", "design.md"), ("spec-template-java.md", "design.md"),
    ("design-template-python.md", "03_tasks.md"), ("design-template-java.md", "03_tasks.md"),
])
def test_spec_and_design_templates_document_handed_on_form_first(name, dest):
    _assert_handed_on_doc(_SKILLS / "spec-driven-dev" / "references" / name, dest)
