"""Set 4 — validator regexes and messages agree with the templates.

Covers `specs/set-4-validator-regexes/` in `validate_spec.py` and its shared
readers. Builders, CLI runners and the timing/pattern assertions live in
`telescoping-sdd/scripts/tests/_regex_test_helpers.py`; the completion-gate
fixtures `gate_tree`, `run_gate` and `no_ambient_git` come from this
directory's `conftest.py`.

Test-construction rule (design [DEF-01]): a criterion is tested in process
(`validate_spec.validate_tasks(spec_dir, language=...)`, `validate_cfc_consumer`,
`validate_completion_gate`, `validate_blueprint.classify_spec`,
`blueprint_common.is_shipped`, or the pure reader) whenever it asserts a
check's name, severity or detail. It runs as a real CLI subprocess
(`run_validate`, `run_blueprint`, `run_archive`, or `run_gate`) only when it
asserts an exit code, stdout line order, the verdict line or stderr; such tests
carry "CLI" in their docstring. Neither path leaves the stack to marker
auto-detect: in-process calls pass `language=`, and the fixtures and CLI runner
fix `python` unless a test names another stack.

Decision Point 2 (decided): `gate_tree`, `run_gate` and `no_ambient_git` moved
verbatim from `test_completion_gate.py` to `conftest.py`; the plain helpers
they reach moved to `_gate_support.py`. No test module imports another.
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_SDD_SCRIPTS = _HERE.parent
_SHARED_TESTS = _HERE.parents[3] / "scripts" / "tests"


def _load(name: str, where: Path):
    if str(where) not in sys.path:
        sys.path.insert(0, str(where))
    if name in sys.modules:
        return sys.modules[name]
    return importlib.import_module(name)


vs = _load("validate_spec", _SDD_SCRIPTS)
h = _load("_regex_test_helpers", _SHARED_TESTS)


def _fails(output: str) -> list:
    return [line for line in output.splitlines() if line.strip().startswith("[FAIL]")]


# ===========================================================================
# T1 — fixtures and runners
# ===========================================================================

def test_tasks_md_builder_writes_template_shaped_file():
    text = h.tasks_md()
    assert re.search(r"^### - \[ \] T1: ", text, re.MULTILINE)
    assert re.search(r"^\| T1 \| .* \| Not Started \|$", text, re.MULTILINE)
    for field in ("Requirement", "Description", "Files", "Dependencies",
                  "Parallel", "Acceptance Criteria", "Tests", "Verification"):
        assert f"- **{field}:**" in text, field
    assert "GIVEN a precondition\n    WHEN an action occurs\n    THEN a result holds" in text
    assert "## Panel Review" in text and "## Approval" in text


def test_tasks_md_approved_stamp_matches_content_hash(tmp_path):
    p = tmp_path / "tasks.md"
    p.write_text(h.tasks_md(approved=True), encoding="utf-8")
    text = p.read_text(encoding="utf-8")
    assert "- [x] Approved" in text
    stored = re.search(r"\*\*Content Hash:\*\*\s*`([0-9a-f]+)`", text).group(1)
    assert stored == h.compute_content_hash(text)
    # Editing after the stamp ("approved, then a heading ticked") drifts it.
    ticked = text.replace("### - [ ] T1:", "### - [x] T1:")
    assert h.compute_content_hash(ticked) != stored


@pytest.mark.parametrize("approved", [False, True])
def test_tasks_md_default_output_passes_plain_validation(tmp_path, approved):
    """CLI: the builder's default output, unapproved and approved, exits 0."""
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    bindings = h.fixture_bindings(d) if approved else None
    h.write_tasks(d, h.tasks_md(approved=approved, bindings=bindings))
    rc, out = h.run_validate(d)
    assert _fails(out) == [], out
    assert rc == 0, out
    assert "Tasks (tasks.md): PASSED" in out


def test_cfc_fixture_writes_plan_with_cfc_1(tmp_path):
    d = h.cfc_fixture(tmp_path)
    plan = (tmp_path / "blueprint" / "PLAN.md").read_text(encoding="utf-8")
    for n in (1, 2, 3):
        assert f"### F{n}:" in plan
    assert "### CFC-1:" in plan
    assert "- **Participating features:** F1, F2" in plan
    assert re.search(r"- \*\*Enforcement:\*\* F1\b", plan)
    spec = (d / "spec.md").read_text(encoding="utf-8")
    assert "**PLAN feature identifier:** `F1`" in spec
    assert re.search(r"^\s*THEN .*\[CFC-1\]", spec, re.MULTILINE)
    for name in ("spec.md", "design.md"):
        text = (d / name).read_text(encoding="utf-8")
        assert "- [x] Approved" in text
        stored = re.search(r"\*\*Content Hash:\*\*\s*`([0-9a-f]+)`", text).group(1)
        assert stored == h.compute_content_hash(text), name
    # A tasks-phase run under the fixture meets no previous-phase FAIL.
    h.write_tasks(d, h.tasks_md())
    result = vs.validate_tasks(d, language="python")
    prev = [c for c in result.checks if c[0].startswith("previous phase")]
    assert prev and all(str(getattr(c[1], "value", c[1])) == "PASS" for c in prev)
    # Switches.
    d2 = h.cfc_fixture(tmp_path / "na", identifier="n/a", plan=False)
    assert "`n/a`" in (d2 / "spec.md").read_text(encoding="utf-8")
    assert not (tmp_path / "na" / "blueprint").exists()
    h.cfc_fixture(tmp_path / "nocfc", cfc_section=False)
    assert "CFC-1" not in (tmp_path / "nocfc" / "blueprint" / "PLAN.md").read_text(encoding="utf-8")


def test_cfc_fixture_whole_run_has_no_fail(tmp_path):
    """CLI: spec and design only, exit 0, no FAIL line."""
    d = h.cfc_fixture(tmp_path)
    rc, out = h.run_validate(d)
    assert _fails(out) == [], out
    assert rc == 0, out
    assert "spec.md carries [CFC-1] binding tag" in out


def test_run_validate_returns_rc_and_stdout(tmp_path):
    d = h.cfc_fixture(tmp_path)
    rc, out = h.run_validate(d)
    assert isinstance(rc, int) and isinstance(out, str)
    assert out.startswith("Validating:")
    assert h.CLI_TIMEOUT_SECS == 60  # the runner never hangs past this


@pytest.mark.parametrize("language", ["default", None])
def test_fixture_and_runner_fix_python_stack(tmp_path, language):
    """CLI: the `Language:` line reads python once, from the flag and from config."""
    d = h.cfc_fixture(tmp_path)
    rc, out = h.run_validate(d) if language == "default" else h.run_validate(d, language=None)
    lang_lines = [line for line in out.splitlines() if line.startswith("Language:")]
    assert len(lang_lines) == 1, out
    assert "python" in lang_lines[0]
    assert ("from flag" if language == "default" else "from config") in lang_lines[0]


def test_gate_fixtures_resolve_from_conftest(gate_tree, run_gate, no_ambient_git):
    assert callable(gate_tree) and callable(run_gate) and callable(no_ambient_git)
    import ast
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(m.startswith("test_") for m in imported), imported


# ===========================================================================
# T5 — parse_summary_table (I6, DM3)
# ===========================================================================

bc = _load("blueprint_common", _SHARED_TESTS.parent)

_TABLE_HEAD = "| Task | Description | Requirement | Dependencies | Parallel | Status |\n|---|---|---|---|---|---|\n"


def test_parse_summary_table_escaped_pipe_in_cell():
    text = "## Summary\n\n" + _TABLE_HEAD + "| T1 | a \\| b | R1 | None | No | Done |\n"
    t = bc.parse_summary_table(text)
    row = t.rows["T1"]
    assert row.status.canonical == "Done" and row.requirement == "R1"
    assert row.dependencies == "None"


def test_parse_summary_table_reordered_columns():
    text = "| Status | Task | Requirement |\n|---|---|---|\n| Withdrawn | T2 | R3 |\n"
    t = bc.parse_summary_table(text)
    assert t.rows["T2"].status.canonical == "Withdrawn"
    assert t.rows["T2"].requirement == "R3"
    assert t.rows["T2"].dependencies is None


def test_parse_summary_table_reads_first_qualifying_table_only():
    text = ("| Other | Thing |\n|---|---|\n| a | b |\n\n"
            "| Task | Status |\n|---|---|\n| T1 | Done |\n\n"
            "| Task | Status |\n|---|---|\n| T2 | Done |\n")
    t = bc.parse_summary_table(text)
    assert set(t.rows) == {"T1"}


def test_parse_summary_table_link_task_cell():
    text = "| Task | Status |\n|---|---|\n| [T3](#t3) | Done |\n| **`T4`** | Not Started |\n"
    assert set(bc.parse_summary_table(text).rows) == {"T3", "T4"}


def test_parse_summary_table_emphasised_header_cells_match():
    text = "| `Task` | **Status** |\n|---|---|\n| T1 | Done |\n"
    assert bc.parse_summary_table(text).rows["T1"].status.canonical == "Done"


def test_parse_summary_table_qualified_status_header_is_none():
    text = "| Task | Status (latest) |\n|---|---|\n| T1 | Done |\n"
    assert bc.parse_summary_table(text) is None


def test_parse_summary_table_fenced_table_is_none(tmp_path):
    text = "```\n| Task | Status |\n|---|---|\n| T1 | Done |\n```\n"
    assert bc.parse_summary_table(text) is None
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    doc = h.tasks_md()
    start = doc.index("| Task |")
    end = doc.index("\n\n", start)
    h.write_tasks(d, doc[:start] + "```\n" + doc[start:end] + "\n```" + doc[end:])
    res = vs.validate_tasks(d, language="python")
    check = [c for c in res.checks if c[0] == "tasks.md has summary table with status"]
    assert check and str(getattr(check[0][1], "value", check[0][1])) == "PASS"


def test_parse_summary_table_duplicate_row_first_wins():
    text = "| Task | Status |\n|---|---|\n| T1 | Done |\n| T1 | Not Started |\n"
    t = bc.parse_summary_table(text)
    assert t.rows["T1"].status.canonical == "Done" and t.rows["T1"].lineno == 3


def test_parse_summary_table_line_range_spans_header_to_last_row():
    text = "intro\n\n| Task | Status |\n|---|---|\n| T1 | Done |\n| T2 | Done |\n\nafter | x |\n"
    assert bc.parse_summary_table(text).line_range == (3, 6)


# ===========================================================================
# T6 — read_requirement_ids / read_dependency_ids (I8, DM5, AD10)
# ===========================================================================

def _R(*nums):
    return frozenset(f"R{n}" for n in nums)


@pytest.mark.parametrize("value,ids,owner,ref", [
    ("R1", _R(1), False, None),
    ("R1, R2", _R(1, 2), False, None),
    ("R1 (partial), R3", _R(1, 3), False, None),
    ("R1; R3 (with R4)", _R(1, 3), False, None),
    ("R1–R4", _R(1, 2, 3, 4), False, None),
    ("R1-R4", _R(1, 2, 3, 4), False, None),
    ("R1 – R3", _R(1, 2, 3), False, None),
    ("R1–R4 / Success Criteria", _R(1, 2, 3, 4), False, None),
    ("R1—R4", _R(1), False, None),  # an em dash is not a range
    ("R1 — see R3", _R(1), False, None),
    ("owner-directed (follow-up to R3)", frozenset(), True, "follow-up to R3"),
    ("owner-directed (follow-up to R3) — see the design", frozenset(), True, "follow-up to R3"),
    ("R1, owner-directed (follow-up to R3)", _R(1), True, "follow-up to R3"),
    ("R1, owner-directed ()", _R(1), False, None),
    ("R1, owner-directed", _R(1), False, None),
    ("owner-directed", frozenset(), False, None),
    ("R3 — owner-directed follow-up", _R(3), False, None),
    ("owner-directed (x), R1", frozenset(), True, "x"),
    ("R1 (see owner-directed (x))", _R(1), False, None),
    ("R1; owner-directed (nested (inner) ref)", _R(1), True, "nested (inner) ref"),
])
def test_read_requirement_ids_table(value, ids, owner, ref):
    r = bc.read_requirement_ids(value)
    assert (r.ids, r.owner_directed, r.owner_reference) == (ids, owner, ref)


def test_read_requirement_ids_captures_owner_reference_before_groups_drop():
    r = bc.read_requirement_ids("owner-directed (follow-up to R3 (and R4))")
    assert r.owner_reference == "follow-up to R3 (and R4)"
    assert r.ids == frozenset()


def test_read_requirement_ids_unclosed_group_runs_to_end():
    r = bc.read_requirement_ids("owner-directed (ref")
    assert r.owner_directed and r.owner_reference == "ref"
    assert bc.read_requirement_ids("R1 (partial, R3").ids == _R(1)


def test_read_requirement_ids_unmatched_close_paren_is_prose():
    assert bc.read_requirement_ids("R1), R2").ids == _R(1, 2)
    assert bc.read_requirement_ids(") R1, R2").ids == _R(2)


@pytest.mark.parametrize("value,ids", [
    ("R3–R3", _R(3)),
    ("R4–R1", _R(1, 4)),
    ("R1–R100", _R(*range(1, 101))),
    ("R1–R101", _R(1, 101)),
])
def test_read_requirement_ids_range_bounds(value, ids):
    assert bc.read_requirement_ids(value).ids == ids


@pytest.mark.parametrize("value", [
    "R1–R" + "1" * 10,
    "R1–R" + "9" * 5000,
    "R" + "1" * 10,
    "R" + "1" * 10 + ", R2",
])
def test_read_requirement_ids_long_digit_endpoint_is_prose(value):
    r = bc.read_requirement_ids(value)
    assert all(len(i) <= 10 for i in r.ids)
    assert "R111111111" not in r.ids and "R1" not in r.ids
    if value.endswith(", R2"):
        assert r.ids == _R(2)


@pytest.mark.parametrize("value,ids,has_range", [
    ("None", frozenset(), False),
    ("none", frozenset(), False),
    ("T1", frozenset({"T1"}), False),
    ("T1, T3", frozenset({"T1", "T3"}), False),
    ("T1 (for the API), T2", frozenset({"T1", "T2"}), False),
    ("T2; T5 — partially", frozenset({"T2", "T5"}), False),
    ("R1, T2", frozenset({"T2"}), False),
])
def test_read_dependency_ids_table(value, ids, has_range):
    r = bc.read_dependency_ids(value)
    assert (r.ids, r.has_range) == (ids, has_range)
    assert r.owner_directed is False and r.owner_reference is None


def test_read_dependency_ids_flags_range_without_expanding():
    r = bc.read_dependency_ids("T1–T3")
    assert r.has_range is True and "T2" not in r.ids
    assert bc.read_dependency_ids("T4, T1-T3").has_range is True


# ===========================================================================
# T11 — pytest node-id test-name tokens (R2, AD13, I12)
# ===========================================================================

def _sev(result, name: str):
    hits = [c for c in result.checks if c[0] == name]
    assert hits, (name, [c[0] for c in result.checks])
    return str(getattr(hits[0][1], "value", hits[0][1]))


def _has_check(result, name: str) -> bool:
    return any(c[0] == name for c in result.checks)


def _run_tasks(tmp_path, tasks, *, language="python", **kw):
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    h.write_tasks(d, h.tasks_md(tasks, **kw))
    return vs.validate_tasks(d, language=language)


_PY = vs.LANGUAGE_PROFILES["python"]["test_name_pattern"]
_NAMES_CHECK = "tasks.md every task names test functions/methods"


@pytest.mark.parametrize("token", [
    "test_hit", "test_hit()", "TestCache::test_hit", "TestCache::test_hit()",
    "tests/test_cache.py::test_hit", "tests/test_cache.py::TestCache::test_hit()",
    "test_hit[case-1]", "tests/test_cache.py::TestCache::test_hit[case-1]",
])
def test_node_id_forms_name_a_declared_test(tmp_path, token):
    t = h.default_task(1)
    t["tests"] = [f"`{token}` — checks the cache"]
    res = _run_tasks(tmp_path, [t])
    assert _sev(res, _NAMES_CHECK) == "PASS"
    assert vs._extract_test_names(h._render_task(t), _PY) == ["test_hit"]


@pytest.mark.parametrize("token", [
    "test_hit[a::b]", "test_hit[a b]", "tests/test_cache.py::TestCache::test_hit[case-1]",
    "`test_hit()`", "Outer::Inner::test_hit",
])
def test_test_name_from_token_reduction_order(token):
    assert vs._test_name_from_token(token) == "test_hit"


def test_parameter_id_holding_close_bracket_reads_no_name():
    body = "- **Tests:**\n  - `test_hit[a]b]` — odd id\n"
    assert vs._extract_test_names(body, _PY) == []


def test_two_spellings_of_one_test_give_one_name():
    body = ("- **Tests:**\n  - `test_hit()` — first\n"
            "  - `tests/test_cache.py::TestCache::test_hit` — same test\n")
    assert vs._extract_test_names(body, _PY) == ["test_hit"]


def test_literal_repeat_spelling_kept():
    # A literally repeated spelling is kept each time, so Set 5's
    # `_extract_test_names` behaviour (one O6 line per occurrence) is unchanged;
    # only two *different* spellings of one test collapse to one lookup.
    body = "- **Tests:**\n  - `test_hit()` — once\n  - `test_hit` — twice\n  - `test_other()`\n"
    assert vs._extract_test_names(body, _PY) == ["test_hit", "test_hit", "test_other"]


def test_python_test_token_pattern_repeats_are_bounded():
    h.assert_no_nested_unbounded_repeat(_PY)
    assert h.all_repeats_bounded(_PY)


def test_java_test_name_forms_unchanged():
    java = vs.LANGUAGE_PROFILES["java"]["test_name_pattern"]
    body = "- **Tests:**\n  - `testCacheHit()` — a\n  - `CacheTest` — b\n"
    assert vs._extract_test_names(body, java) == ["testCacheHit", "CacheTest"]
    assert java.pattern == r"`test[a-zA-Z0-9]+(?:\(\))?`|`[a-zA-Z0-9]+Test(?:\(\))?`"


def test_declared_test_names_reduces_node_id_tokens():
    body = h._render_task(dict(h.default_task(1), tests=[
        "`tests/test_cache.py::TestCache::test_hit[case-1]` — a", "`test_hit()` — b"]))
    assert vs._declared_test_names([("T1", body)]) == ["test_hit"]


# ===========================================================================
# T12 — a `**Tests:** none — <reason>` field declares no tests (R18, AD14)
# ===========================================================================

_MIXED = "tasks.md **Tests:** override is not mixed with test names"


def _override_task(n, tests):
    t = h.default_task(n)
    t["tests"] = tests
    return t


def test_override_reason_names_not_extracted():
    body = h._render_task(_override_task(1, "none — covered by `test_x`"))
    assert vs._extract_test_names(body, _PY) == []


def test_override_task_counted_as_r4_override(tmp_path):
    res = _run_tasks(tmp_path, [_override_task(1, "none — covered by `test_x`")])
    sev = _sev(res, "tasks.md R4 test-exempt overrides")
    assert sev == "PASS"
    detail = [c[2] for c in res.checks if c[0] == "tasks.md R4 test-exempt overrides"][0]
    assert "T1" in detail
    assert not _has_check(res, _MIXED)  # names quoted only in the reason raise no WARN


def test_cross_reference_to_override_only_task_fails(tmp_path):
    t2 = _override_task(2, ["see T1 — covered there"])
    res = _run_tasks(tmp_path, [_override_task(1, "none — covered by `test_x`"), t2])
    assert _sev(res, _NAMES_CHECK) == "FAIL"
    detail = [c[2] for c in res.checks if c[0] == _NAMES_CHECK][0]
    assert "T2" in detail and "T1" not in detail


def test_name_first_field_with_none_prose_still_names_test(tmp_path):
    res = _run_tasks(tmp_path, [_override_task(1, "`test_x` — and none — extra prose")])
    assert _sev(res, _NAMES_CHECK) == "PASS"
    assert not _has_check(res, "tasks.md R4 override requires non-empty reason")


def test_override_line_with_sub_bullet_names_warns_mixed(tmp_path):
    t = _override_task(1, "none — no logic\n  - `test_a()` — a\n  - `test_b` — b")
    assert vs._extract_test_names(h._render_task(t), _PY) == []
    assert vs._override_mixed_names(h._render_task(t), _PY) == ["test_a", "test_b"]
    res = _run_tasks(tmp_path, [t])
    assert _sev(res, _MIXED) == "WARN"
    detail = [c[2] for c in res.checks if c[0] == _MIXED][0]
    assert detail == ("T1: its **Tests:** field opens with **Tests:** none — <reason> and also "
                      "names test_a, test_b; an override declares no tests, so remove the names "
                      "or the override line")


def test_empty_reason_override_with_names_fails_and_warns(tmp_path):
    t = _override_task(1, "none —\n  - `test_a()` — a")
    res = _run_tasks(tmp_path, [t])
    assert _sev(res, "tasks.md R4 override requires non-empty reason") == "FAIL"
    assert _sev(res, _MIXED) == "WARN"


def test_mixed_override_warn_not_on_generic(tmp_path):
    t = _override_task(1, "none — no logic\n  - `test_a()` — a")
    res = _run_tasks(tmp_path, [t], language="generic")
    assert not _has_check(res, _MIXED)


def test_audit_skip_keeps_skipped_task_as_referent():
    t1 = h._render_task(h.default_task(1))
    t2 = h._render_task(_override_task(2, ["see T1"]))
    t3 = h._render_task(_override_task(3, ["nothing named"]))
    bodies = [("T1", t1), ("T2", t2), ("T3", t3)]
    no_test, bad, overrides, crossrefs = vs._audit_test_requirements(
        bodies, _PY, skip=frozenset({"T1", "T3"}))
    assert crossrefs == ["T2"] and no_test == [] and bad == [] and overrides == []


# ===========================================================================
# T13 — the Files path list decides code-touching (R6, AD12)
# ===========================================================================

def _files_task(bullet: str, n: int = 1):
    t = h.default_task(n)
    t["files"] = [bullet]
    t["tests"] = ["no test is named here"]
    return t


def _named_in_names_check(tmp_path, bullet: str) -> bool:
    res = _run_tasks(tmp_path, [_files_task(bullet)])
    rows = [c for c in res.checks if c[0] == _NAMES_CHECK]
    return bool(rows) and "T1" in rows[0][2]


def test_path_in_trailing_prose_after_dash_is_not_code_touching(tmp_path):
    assert not _named_in_names_check(tmp_path, "Modify: `README.md` — documents `src/app.py`")


def test_code_path_in_list_with_trailing_prose_is_code_touching(tmp_path):
    assert _named_in_names_check(tmp_path, "Modify: `src/app.py` — see `README.md`")


def test_comma_separated_paths_count(tmp_path):
    assert _named_in_names_check(tmp_path, "Create: `docs/a.md`, `src/b.py`")


def test_and_joined_paths_count(tmp_path):
    assert _named_in_names_check(tmp_path, "Modify: `docs/a.md` and `src/b.py`")


def test_path_followed_by_parenthetical_counts(tmp_path):
    assert _named_in_names_check(tmp_path, "Create: `src/b.py` (new)")
    assert not _named_in_names_check(tmp_path / "x", "Create: `docs/b.md` (new) — `src/c.py`")


@pytest.mark.parametrize("sep", [":", ";"])
def test_colon_or_semicolon_ends_path_list(tmp_path, sep):
    assert not _named_in_names_check(tmp_path, f"Modify: `README.md`{sep} documents `src/app.py`")


def test_path_inside_trailing_parenthetical_not_counted(tmp_path):
    assert not _named_in_names_check(tmp_path, "Modify: `README.md` (documents `src/app.py`)")


def test_and_followed_by_prose_ends_path_list(tmp_path):
    assert not _named_in_names_check(tmp_path, "Modify: `README.md` and see `src/app.py`")


@pytest.mark.parametrize("line,paths", [
    ("  - Create: `a.py`", ["a.py"]),
    ("  - Modify: `a.md`, `b.py`, and `c.java`", ["a.md", "b.py", "c.java"]),
    ("  - Modify: `a.md` and `b.py` (x) — `c.py`", ["a.md", "b.py"]),
    ("  - Create: `a.md` (holds `b.py`), `c.md`", ["a.md", "c.md"]),
    ("  - Modify: `a.md`: `b.py`", ["a.md"]),
    ("  - Modify: `a.md`; `b.py`", ["a.md"]),
    ("  - Modify: `a.md` and see `b.py`", ["a.md"]),
    ("  - Modify: see `a.py`", []),
    ("  - Read: `a.py`", []),
    ("  - Delete: `a.py`", []),
    ("plain prose `a.py`", []),
])
def test_files_bullet_paths_table(line, paths):
    assert vs._files_bullet_paths(line) == paths


def test_files_bullet_patterns_have_no_nested_unbounded_repeat():
    h.assert_no_nested_unbounded_repeat(vs._FILES_ITEM_PATTERN, vs._FILES_SEPARATOR_PATTERN)


# ===========================================================================
# T14 — task records, fence-aware task headings, approval reader (AD3, I13, I16)
# ===========================================================================

_ENTRIES = "tasks.md has task entries (### T1:, T2:, ...)"
_FIELD_CHECKS = ["tasks.md every task has **Files:**", "tasks.md every task has **Acceptance Criteria**",
                 "tasks.md every task's acceptance criteria use GIVEN/WHEN/THEN format"]


def _with_hidden_t9(tmp_path, opener, closer):
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    doc = h.tasks_md()
    doc = doc.replace("## Implementation Order", f"{opener}### T9: hidden, no fields\n{closer}\n## Implementation Order", 1)
    h.write_tasks(d, doc)
    return vs.validate_tasks(d, language="python")


def _assert_t9_not_a_task(res):
    detail = [c[2] for c in res.checks if c[0] == _ENTRIES][0]
    assert detail == "Found 1 task(s)"
    for name in _FIELD_CHECKS:
        rows = [c for c in res.checks if c[0] == name]
        assert rows and "T9" not in rows[0][2], name


def test_fenced_task_heading_is_not_a_task(tmp_path):
    _assert_t9_not_a_task(_with_hidden_t9(tmp_path, "```\n", "```\n"))


def test_commented_task_heading_is_not_a_task(tmp_path):
    _assert_t9_not_a_task(_with_hidden_t9(tmp_path, "<!--\n", "-->\n"))


def test_validate_spec_no_longer_defines_task_entry_pattern():
    assert not hasattr(vs, "TASK_ENTRY_PATTERN")


def test_task_records_join_heading_and_summary_row():
    t1 = dict(h.default_task(1, box="x"), status="Done")
    t2 = dict(h.default_task(2), status="Withdrawn")
    t3 = dict(h.default_task(3), status="Blocked (environment)")
    t4 = h.default_task(4)
    doc = h.tasks_md([t1, t2, t3, t4], summary="\n".join(
        h._summary_row(t) for t in (t1, t2, t3)))
    recs = vs._task_records(doc)
    got = [(r.task_id, r.checked, r.status.canonical if r.status else None, r.state) for r in recs]
    assert got == [("T1", True, "Done", "other"), ("T2", False, "Withdrawn", "withdrawn"),
                   ("T3", False, "Blocked (environment)", "blocked"), ("T4", False, None, "other")]
    assert recs[0].body.startswith("### - [x] T1:") and "## Implementation Order" not in recs[3].body


def test_task_records_first_duplicate_heading_wins():
    doc = h.tasks_md([dict(h.default_task(1, box="x"), status="Done")])
    doc = doc.replace("## Implementation Order", "### - [ ] T1: again\n\n## Implementation Order", 1)
    recs = vs._task_records(doc)
    assert [(r.task_id, r.checked) for r in recs] == [("T1", True)]


def test_tasks_md_approved_ignores_hash_match():
    doc = h.tasks_md(approved=True)
    assert vs._tasks_md_approved(doc) is True
    ticked = doc.replace("### - [ ] T1:", "### - [x] T1:")
    assert vs._tasks_md_approved(ticked) is True
    pending = h.tasks_md().replace("- [ ] Approved", "- [x] Approved")
    assert "`pending`" in pending and vs._tasks_md_approved(pending) is False
    assert vs._tasks_md_approved(h.tasks_md()) is False


def test_section_heading_inside_fence_does_not_end_task_body():
    t = h.default_task(1)
    t["extra"] = ["- **Notes:**", "  ```", "## Not a section", "  ```", "- **Trailer:** kept"]
    doc = h.tasks_md([t])
    bodies = vs._collect_task_bodies(doc)
    assert len(bodies) == 1 and "- **Trailer:** kept" in bodies[0][1]


# ===========================================================================
# T15 — literal-marker FAIL details and the approved-file WARN (R4, AD9)
# ===========================================================================

_AC_CHECK = "tasks.md every task has **Acceptance Criteria**"


def _literal_rule(marker: str) -> str:
    return (f"{marker} must appear exactly as written, with any qualifier after the "
            f"closing ** (for example {marker} (new))")


def _embellish(t: dict, field: str, written: str) -> dict:
    """Rewrite `field`'s bullet marker in the rendered task to `written`."""
    t = dict(t)
    t.setdefault("extra", [])
    t["_rewrite"] = (f"- **{field}:**", f"- {written}")
    return t


def _doc_with_rewrites(tasks, approved=False, bindings=None):
    doc = h.tasks_md([{k: v for k, v in t.items() if k != "_rewrite"} for t in tasks],
                     approved=False, bindings=bindings)
    for t in tasks:
        if "_rewrite" in t:
            head = f"### - [{t.get('box', ' ')}] {t['id']}:"
            start = doc.index(head)
            end = doc.find("\n### ", start + 1)
            end = doc.index("\n## ", start) if end == -1 else min(end, doc.index("\n## ", start))
            old, new = t["_rewrite"]
            doc = doc[:start] + doc[start:end].replace(old, new, 1) + doc[end:]
    if approved:
        doc = h.stamp(doc.replace("- [ ] Approved to proceed", "- [x] Approved to proceed"))
    return doc


def _validate_doc(tmp_path, doc):
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    h.write_tasks(d, doc)
    return d, vs.validate_tasks(d, language="python")


def _rows(res, name):
    return [(str(getattr(c[1], "value", c[1])), c[2]) for c in res.checks if c[0] == name]


def test_files_near_miss_marker_fail_detail(tmp_path):
    tasks = [h.default_task(1), h.default_task(2), _embellish(h.default_task(3), "Files", "**Files (new):**")]
    _, res = _validate_doc(tmp_path, _doc_with_rewrites(tasks))
    assert _rows(res, "tasks.md every task has **Files:**") == [
        ("FAIL", "Missing in: T3 (writes **Files (new):**) — " + _literal_rule("**Files:**"))]


@pytest.mark.parametrize("field,written", [
    ("Description", "**Description (short):**"),
    ("Dependencies", "**Dependencies**:"),
    ("Parallel", "**Parallel?:**"),
    ("Verification", "**Verification (manual):**"),
    ("Acceptance Criteria", "**Acceptance Criteria (draft):**"),
])
def test_required_field_near_miss_detail_per_marker(tmp_path, field, written):
    _, res = _validate_doc(tmp_path, _doc_with_rewrites([_embellish(h.default_task(1), field, written)]))
    name = _AC_CHECK if field == "Acceptance Criteria" else f"tasks.md every task has **{field}:**"
    near = written.split("**")[0:3]
    quoted = "**" + near[1] + "**"
    assert _rows(res, name) == [
        ("FAIL", f"Missing in: T1 (writes {quoted}) — " + _literal_rule(f"**{field}:**"))]


def test_approved_embellished_ac_marker_warns_exit_0(tmp_path):
    """CLI: approved file, only defect an embellished AC marker; also after a post-stamp tick."""
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    tasks = [_embellish(h.default_task(1), "Acceptance Criteria", "**Acceptance Criteria (draft):**")]
    doc = _doc_with_rewrites(tasks, approved=True, bindings=h.fixture_bindings(d))
    for text in (doc, doc.replace("### - [ ] T1:", "### - [x] T1:")):
        h.write_tasks(d, text)
        rc, out = h.run_validate(d)
        assert rc == 0, out
        line = [ln for ln in out.splitlines() if _AC_CHECK in ln]
        assert len(line) == 1 and line[0].startswith("  [WARN]"), out
        assert line[0].endswith(vs.APPROVED_FIX_LATER_NOTE)
        assert "Missing in: T1 (writes **Acceptance Criteria (draft):**)" in line[0]


def test_approved_missing_files_marker_still_fails(tmp_path):
    tasks = [_embellish(h.default_task(1), "Files", "**Files (new):**")]
    _, res = _validate_doc(tmp_path, _doc_with_rewrites(tasks, approved=True))
    assert [r[0] for r in _rows(res, "tasks.md every task has **Files:**")] == ["FAIL"]


def test_approved_missing_and_embellished_ac_share_one_fail_key(tmp_path):
    """CLI `--fail-keys`: the FAIL and the WARN share one name and count once."""
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    t2 = h.default_task(2)
    t2["acceptance"] = None
    tasks = [_embellish(h.default_task(1), "Acceptance Criteria", "**Acceptance Criteria (draft):**"), t2]
    h.write_tasks(d, _doc_with_rewrites(tasks, approved=True, bindings=h.fixture_bindings(d)))
    res = vs.validate_tasks(d, language="python")
    rows = _rows(res, _AC_CHECK)
    assert [r[0] for r in rows] == ["FAIL", "WARN"]
    assert rows[0][1].startswith("Missing in: T2 — ") and rows[1][1].startswith("Missing in: T1 (writes")
    rc, out = h.run_validate(d, "--fail-keys")
    assert rc == 0
    ac_keys = [ln for ln in out.splitlines() if "Acceptance Criteria**" in ln]
    assert ac_keys == ['FAIL-KEY: 1 "tasks.md every task has **Acceptance Criteria**"'], out


def test_bold_prose_acceptance_criteria_reads_as_embellished(tmp_path):
    t = h.default_task(1)
    t["acceptance"] = None
    t["extra"] = ["The **Acceptance Criteria** are:", "  - GIVEN a", "    WHEN b", "    THEN c"]
    _, res = _validate_doc(tmp_path, h.tasks_md([t]))
    assert _rows(res, _AC_CHECK) == [
        ("FAIL", "Missing in: T1 (writes **Acceptance Criteria**) — "
         + _literal_rule("**Acceptance Criteria:**"))]


def test_complete_tasks_md_passes_with_todays_check_names(tmp_path):
    _, res = _validate_doc(tmp_path, h.tasks_md([h.default_task(1), h.default_task(2)]))
    for field in ("Requirement", "Description", "Files", "Dependencies", "Parallel", "Verification"):
        assert _rows(res, f"tasks.md every task has **{field}:**") == [("PASS", "")]
    assert _rows(res, _AC_CHECK) == [("PASS", "")]


# ===========================================================================
# T16 — Requirement forms and per-task coverage (R5, AD10, AD11)
# ===========================================================================

_REQ_CHECK = "tasks.md every task has **Requirement:**"
_COV_CHECK = "tasks.md covers all requirements from spec.md"
_REQ_DETAIL = ("T1: **Requirement:** must open with an R-list (R1, R3) or be owner-directed "
               "(<reference>), for example **Requirement:** owner-directed (owner decision 2026-11-20)")


def _spec_with(tmp_path, *rnums):
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    p = d / "spec.md"
    text = p.read_text(encoding="utf-8")
    extra = "".join(f"### R{n}: Requirement {n}\n\nx\n\n" for n in rnums if n != 1)
    p.write_text(text.replace("## Project Structure", extra + "## Project Structure", 1), encoding="utf-8")
    return d


def _req_run(tmp_path, value, *rnums, approved=False):
    d = _spec_with(tmp_path, *(rnums or (1,)))
    t = h.default_task(1, req=value)
    h.write_tasks(d, h.tasks_md([t], approved=approved))
    return vs.validate_tasks(d, language="python")


def test_requirement_parenthetical_then_second_id_counts_both(tmp_path):
    res = _req_run(tmp_path, "R1 (partial), R3", 1, 3)
    assert _rows(res, _COV_CHECK)[0][0] == "PASS"


def test_requirement_semicolon_counts_and_parenthetical_does_not(tmp_path):
    res = _req_run(tmp_path, "R1; R3 (with R4)", 1, 3, 4)
    assert _rows(res, _COV_CHECK) == [("WARN", "Missing tasks for: R4")]


def test_requirement_range_covers_every_id(tmp_path):
    res = _req_run(tmp_path, "R1–R4", 1, 2, 3, 4)
    assert _rows(res, _COV_CHECK) == [("PASS", "All 4 requirement(s) covered")]


def test_owner_directed_requirement_passes_and_counts_nothing(tmp_path):
    res = _req_run(tmp_path, "owner-directed (owner decision 2026-11-20)")
    assert _rows(res, _REQ_CHECK) == [("PASS", "")]
    assert _rows(res, _COV_CHECK) == [("WARN", "Missing tasks for: R1")]


def test_owner_directed_reference_r_number_does_not_count(tmp_path):
    res = _req_run(tmp_path, "owner-directed (follow-up to R3)", 1, 3)
    assert _rows(res, _REQ_CHECK) == [("PASS", "")]
    assert _rows(res, _COV_CHECK) == [("WARN", "Missing tasks for: R1, R3")]


def test_r_list_then_owner_directed_counts_list_only(tmp_path):
    res = _req_run(tmp_path, "R1, owner-directed (follow-up to R3)", 1, 3)
    assert _rows(res, _REQ_CHECK) == [("PASS", "")]
    assert _rows(res, _COV_CHECK) == [("WARN", "Missing tasks for: R3")]


@pytest.mark.parametrize("value", ["owner-directed", "owner-directed ()"])
def test_owner_directed_without_reference_fails(tmp_path, value):
    res = _req_run(tmp_path, value)
    assert _rows(res, _REQ_CHECK) == [
        ("FAIL", _REQ_DETAIL + "; the owner-directed form needs a reference")]


@pytest.mark.parametrize("value", ["owner-directed (x), R1", "owner-directed (x) — also R4"])
def test_owner_directed_then_r_list_fails(tmp_path, value):
    res = _req_run(tmp_path, value)
    assert _rows(res, _REQ_CHECK) == [("FAIL", _REQ_DETAIL)]


def test_owner_directed_then_prose_without_r_id_is_valid(tmp_path):
    res = _req_run(tmp_path, "owner-directed (follow-up to R3) — see the design", 1, 3)
    assert _rows(res, _REQ_CHECK) == [("PASS", "")]


@pytest.mark.parametrize("approved", [False, True])
@pytest.mark.parametrize("value,ok", [
    ("R2 (C2)", True), ("R1–R4 / Success Criteria", True), ("R1", True), ("n/a", False),
])
def test_todays_accepted_requirement_values_pass_in_both_approval_states(tmp_path, approved, value, ok):
    res = _req_run(tmp_path, value, 1, 2, 3, 4, approved=approved)
    assert _rows(res, _REQ_CHECK)[0][0] == ("PASS" if ok else "FAIL")


def test_requirement_n_a_fail_names_both_forms(tmp_path):
    res = _req_run(tmp_path, "n/a")
    assert _rows(res, _REQ_CHECK) == [("FAIL", _REQ_DETAIL)]


def test_owner_directed_only_file_gets_coverage_line(tmp_path):
    # AD11: today's R-list regex found nothing here and printed no coverage line.
    res = _req_run(tmp_path, "owner-directed (owner decision 2026-11-20)")
    assert _rows(res, _COV_CHECK) == [("WARN", "Missing tasks for: R1")]


def test_headingless_tasks_md_keeps_coverage_check(tmp_path):
    d = _spec_with(tmp_path, 1, 3)
    doc = ("# Tasks\n\n## Summary\n\n| Task | Status |\n|---|---|\n\n"
           "- [ ] Build it\n  - **Requirement:** R1; R3\n\n## Panel Review\n\n### Trajectory\n\n"
           "| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n"
           "|---|---|---|---|---|---|---|---|\n| 1 | 2026-01-01 | 0 | 0 | 0 | 0 | 0 | x |\n")
    h.write_tasks(d, doc)
    res = vs.validate_tasks(d, language="python")
    assert _rows(res, _COV_CHECK) == [("PASS", "All 2 requirement(s) covered")]


# ===========================================================================
# T17 — withdrawn and blocked task states at plain validation (R11, R12, AD15, AD16)
# ===========================================================================

_WD_LIST = "tasks.md withdrawn tasks"
_WD_REASON = "tasks.md withdrawn task records a reason"
_SKIPPED = "tasks.md Skipped status is replaced by Withdrawn"
_DISAGREE = "tasks.md task heading checkbox agrees with its Status"
_UNRECOG = "tasks.md task Status is recognised"
_BLOCKED = "tasks.md blocked task records owner, trigger and capability"
_STATUS_WARNS = (_SKIPPED, _DISAGREE, _UNRECOG)
_BLOCKED_LINE = ("- **Blocked (environment):** owner: platform team; re-evaluate when: the GPU "
                 "runner is provisioned; capability tested: CUDA kernel build")
_BLOCKED_EXAMPLE = "; write it as one line, for example: " + _BLOCKED_LINE


def _st(n, status, box=" ", extra=None, **kw):
    t = dict(h.default_task(n, box=box), status=status, **kw)
    if extra is not None:
        t["extra"] = extra
    return t


def _bare_withdrawn(n, reason="superseded by T1"):
    """A withdrawn task carrying only its heading and reason line."""
    t = {"id": f"T{n}", "title": f"Gone {n}", "box": " ", "status": "Withdrawn",
         "requirement": None, "description": None, "files": None, "dependencies": None,
         "parallel": None, "acceptance": None, "tests": None, "verification": None}
    t["extra"] = [f"- **Withdrawn:** {reason}"] if reason is not None else []
    return t


def _status_warns(res):
    return [(c[0], c[2]) for c in res.checks if c[0] in _STATUS_WARNS]


def test_withdrawn_task_skipped_by_per_task_checks_and_listed(tmp_path):
    res = _run_tasks(tmp_path, [_st(1, "Done", "x"), _bare_withdrawn(2)])
    for name in ("tasks.md every task has **Files:**", _AC_CHECK, _REQ_CHECK, _NAMES_CHECK,
                 "tasks.md every task's acceptance criteria use GIVEN/WHEN/THEN format"):
        assert _rows(res, name)[0][0] == "PASS", name
    assert _rows(res, _WD_LIST) == [("PASS", "T2 (superseded by T1)")]


def test_withdrawn_task_without_reason_fails_with_example(tmp_path):
    res = _run_tasks(tmp_path, [_st(1, "Done", "x"), _bare_withdrawn(2, reason=None)])
    assert _rows(res, _WD_REASON) == [("FAIL", (
        "T2: a withdrawn task needs a reason, written as one line in its detail block, "
        "for example: - **Withdrawn:** superseded by T7 after the design change"))]


def test_withdrawn_task_does_not_cover_its_requirement(tmp_path):
    d = _spec_with(tmp_path, 1, 3)
    w = _bare_withdrawn(2)
    w["requirement"] = "R3"
    h.write_tasks(d, h.tasks_md([_st(1, "Done", "x"), w]))
    res = vs.validate_tasks(d, language="python")
    assert _rows(res, _COV_CHECK) == [("WARN", "Missing tasks for: R3")]


def test_withdrawn_code_task_needs_no_test(tmp_path):
    w = _st(2, "Withdrawn", extra=["- **Withdrawn:** dropped"], tests=["nothing"])
    res = _run_tasks(tmp_path, [_st(1, "Done", "x"), w])
    assert _rows(res, _NAMES_CHECK) == [("PASS", "")]


def _cli_tasks(tmp_path, tasks):
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    h.write_tasks(d, h.tasks_md(tasks))
    return h.run_validate(d)


def _warn_lines(out, name):
    return [ln for ln in out.splitlines() if ln.startswith(f"  [WARN] {name} — ")]


def test_unticked_withdrawn_heading_warns_tick(tmp_path):
    """CLI, exit 0."""
    rc, out = _cli_tasks(tmp_path, [_st(1, "Done", "x"), _st(2, "Withdrawn", extra=["- **Withdrawn:** x"])])
    assert rc == 0, out
    assert _warn_lines(out, _DISAGREE) == [
        f"  [WARN] {_DISAGREE} — T2: its heading checkbox disagrees with its Status; Status Withdrawn "
        "treats this task as withdrawn, but its heading is unticked; the Status decides. Tick the "
        "heading, or change the Status if it is wrong"]


@pytest.mark.parametrize("status,box,state,heading,verb", [
    ("Done", " ", "closed", "unticked", "Tick"),
    ("Not Started", "x", "open", "ticked", "Untick"),
    ("In Progress", "x", "open", "ticked", "Untick"),
])
def test_status_checkbox_disagreement_warns(tmp_path, status, box, state, heading, verb):
    """CLI, exit 0."""
    rc, out = _cli_tasks(tmp_path, [_st(1, status, box)])
    assert rc == 0, out
    lines = _warn_lines(out, _DISAGREE)
    assert len(lines) == 1 and "its heading checkbox disagrees with its Status" in lines[0]
    assert f"Status {status} treats this task as {state}, but its heading is {heading}" in lines[0]
    assert lines[0].endswith(f"{verb} the heading, or change the Status if it is wrong")


def test_no_disagreement_warn_without_checkbox_row_or_status(tmp_path):
    t_nobox = _st(1, "Not Started", None)
    t_norow = _st(2, "Done", "x")
    t_empty = _st(3, "", "x")
    doc_rows = "\n".join(h._summary_row(t) for t in (t_nobox, t_empty))
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    h.write_tasks(d, h.tasks_md([t_nobox, t_norow, t_empty], summary=doc_rows))
    res = vs.validate_tasks(d, language="python")
    assert _status_warns(res) == []


@pytest.mark.parametrize("box", [" ", "x"])
@pytest.mark.parametrize("reason", [True, False])
def test_skipped_status_warns_and_reads_as_withdrawn(tmp_path, box, reason):
    """CLI, exit 0."""
    extra = ["- **Withdrawn:** not needed"] if reason else []
    t = _st(2, "Skipped", box, extra=extra, tests=["nothing"])
    rc, out = _cli_tasks(tmp_path, [_st(1, "Done", "x"), t])
    assert rc == 0, out
    assert _warn_lines(out, _SKIPPED) == [
        f"  [WARN] {_SKIPPED} — T2: Status Skipped is read as withdrawn; Withdrawn replaces Skipped "
        "(write Withdrawn and a - **Withdrawn:** <reason> line)"]
    assert not _warn_lines(out, _DISAGREE)
    assert f"[FAIL] {_WD_REASON}" not in out
    assert f"[PASS] {_WD_LIST} — T2" in out


def _blocked_res(tmp_path, record_lines):
    return _run_tasks(tmp_path, [_st(1, "Blocked (environment)", extra=record_lines)])


def test_valid_blocked_task_passes(tmp_path):
    res = _blocked_res(tmp_path, [_BLOCKED_LINE])
    assert _rows(res, _BLOCKED) == [("PASS", "")]
    assert _status_warns(res) == []


@pytest.mark.parametrize("drop,item", [
    ("owner: platform team; ", "owner"),
    ("re-evaluate when: the GPU runner is provisioned; ", "re-evaluate when"),
    ("; capability tested: CUDA kernel build", "capability tested"),
])
def test_blocked_record_missing_part_fails_with_example(tmp_path, drop, item):
    res = _blocked_res(tmp_path, [_BLOCKED_LINE.replace(drop, "")])
    assert _rows(res, _BLOCKED) == [("FAIL", (
        "T1: a blocked task records its owner, re-evaluation trigger and capability tested"
        f"; missing: {item}" + _BLOCKED_EXAMPLE))]


def test_blocked_record_parts_in_any_order_pass(tmp_path):
    line = ("- **Blocked (environment):** Capability Tested: CUDA; OWNER: ops; "
            "re-evaluate when: GPU lands")
    assert _rows(_blocked_res(tmp_path, [line]), _BLOCKED) == [("PASS", "")]


def test_blocked_record_value_may_hold_colon(tmp_path):
    line = ("- **Blocked (environment):** owner: ops: infra; re-evaluate when: 10:00 UTC; "
            "capability tested: x")
    assert _rows(_blocked_res(tmp_path, [line]), _BLOCKED) == [("PASS", "")]
    rec = vs._parse_blocked_record(line)
    assert (rec.owner, rec.trigger) == ("ops: infra", "10:00 UTC")


@pytest.mark.parametrize("line,problem", [
    ("- **Blocked (environment):** owner: a; owner: b; re-evaluate when: c; capability tested: d",
     "owner: b"),
    ("- **Blocked (environment):** owner: a; somebody; re-evaluate when: c; capability tested: d",
     "somebody"),
    ("- **Blocked (environment):** owner: a; b; re-evaluate when: c; capability tested: d",
     "b"),
])
def test_blocked_record_duplicate_or_unlabelled_part_fails(tmp_path, line, problem):
    res = _blocked_res(tmp_path, [line])
    rows = _rows(res, _BLOCKED)
    assert rows[0][0] == "FAIL" and f"; not recognised: {problem}" in rows[0][1]
    assert "; missing:" not in rows[0][1]


def test_blocked_record_trailing_semicolon_and_full_stop(tmp_path):
    line = _BLOCKED_LINE + ".;"
    assert _rows(_blocked_res(tmp_path, [line]), _BLOCKED) == [("PASS", "")]
    assert vs._parse_blocked_record(line).capability == "CUDA kernel build."


def test_blocked_record_continuation_line_joined(tmp_path):
    lines = ["- **Blocked (environment):** owner: platform team; re-evaluate when: the GPU",
             "  runner is provisioned; capability tested: CUDA kernel build"]
    assert _rows(_blocked_res(tmp_path, lines), _BLOCKED) == [("PASS", "")]
    rec = vs._parse_blocked_record("\n".join(lines))
    assert rec.trigger == "the GPU runner is provisioned"


def test_ticked_blocked_heading_warns_untick(tmp_path):
    """CLI, exit 0."""
    rc, out = _cli_tasks(tmp_path, [_st(1, "Blocked (environment)", "x", extra=[_BLOCKED_LINE])])
    assert rc == 0, out
    lines = _warn_lines(out, _DISAGREE)
    assert len(lines) == 1
    assert "Status Blocked (environment) treats this task as blocked, but its heading is ticked" in lines[0]
    assert "Untick the heading" in lines[0]


def test_unrecognised_status_warns_and_exit_0(tmp_path):
    """CLI."""
    rc, out = _cli_tasks(tmp_path, [_st(1, "Complete", "x")])
    assert rc == 0, out
    assert _warn_lines(out, _UNRECOG) == [
        f"  [WARN] {_UNRECOG} — T1: Status Complete is not recognised, so the task counts as open; "
        "use Done, Withdrawn, Blocked (environment), Not Started or In Progress"]
    assert not _warn_lines(out, _DISAGREE)


def test_unticked_done_heading_warns_and_exit_0(tmp_path):
    """CLI."""
    rc, out = _cli_tasks(tmp_path, [_st(1, "Done", " ")])
    assert rc == 0, out
    assert len(_warn_lines(out, _DISAGREE)) == 1


def test_one_status_warn_per_task_by_priority(tmp_path):
    tasks = [_st(1, "Complete", " "), _st(2, "Skipped", " "), _st(3, "Done", " ")]
    res = _run_tasks(tmp_path, tasks)
    got = _status_warns(res)
    assert [(n, d.split(":")[0]) for n, d in got] == [(_UNRECOG, "T1"), (_SKIPPED, "T2"), (_DISAGREE, "T3")]


def test_cross_reference_to_withdrawn_task_keeps_todays_verdict(tmp_path):
    w = _st(1, "Withdrawn", "x", extra=["- **Withdrawn:** superseded"])
    t2 = dict(h.default_task(2), tests=["see T1"])
    res = _run_tasks(tmp_path, [w, t2])
    assert _rows(res, _NAMES_CHECK) == [("PASS", "")]
    assert [r for r in _rows(res, "tasks.md cross-reference test delegations")] == [
        ("PASS", "Count: 1, tasks: T2")]


def test_first_duplicate_withdrawn_heading_decides(tmp_path):
    w = _st(1, "Withdrawn", "x", extra=["- **Withdrawn:** superseded"])
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    doc = h.tasks_md([w]).replace("## Implementation Order", "### - [x] T1: again\n\n## Implementation Order", 1)
    h.write_tasks(d, doc)
    res = vs.validate_tasks(d, language="python")
    assert _rows(res, _WD_LIST) == [("PASS", "T1 (superseded)")]
    assert not _rows(res, _WD_REASON)
    assert _rows(res, "tasks.md every task has **Files:**") == [("PASS", "")]


# ===========================================================================
# T18 — Dependencies bare list (R13) and summary-table agreement (R14)
# ===========================================================================

_DEPS = "tasks.md every task's **Dependencies:** is a bare list"
_AGREE = "tasks.md summary table agrees with task detail blocks"


def _deps_detail(tid, value):
    return (f"{tid}: **Dependencies:** {value} — use None or task identifiers separated by "
            "commas (for example T1, T2); put qualifiers in **Description:**")


@pytest.mark.parametrize("value", ["None", "T1", "T1, T2"])
def test_dependencies_accepted_values_pass(tmp_path, value):
    t = h.default_task(3, deps=value)
    res = _run_tasks(tmp_path, [h.default_task(1), h.default_task(2), t])
    assert [r[0] for r in _rows(res, _DEPS)] == ["PASS"]


@pytest.mark.parametrize("value", ["T1 (for the fixture)", "T1 — after review", "T1 and T2"])
def test_dependencies_malformed_value_fails_quoting_it(tmp_path, value):
    tasks = [h.default_task(1), dict(h.default_task(2, deps=value), dependencies=value)]
    doc = h.tasks_md(tasks, summary="\n".join(h._summary_row(dict(t, dependencies="T1"))
                                              if t["id"] == "T2" else h._summary_row(t) for t in tasks))
    _, res = _validate_doc(tmp_path, doc)
    assert _rows(res, _DEPS) == [("FAIL", _deps_detail("T2", value))]


def _approved_cli(tmp_path, tasks, summary=None):
    d = h.cfc_fixture(tmp_path, cfc_section=False)
    doc = h.tasks_md(tasks, summary=summary, approved=True, bindings=h.fixture_bindings(d))
    outs = []
    for text in (doc, doc.replace("### - [ ] T1:", "### - [x] T1:", 1)):
        h.write_tasks(d, text)
        outs.append(h.run_validate(d))
    return outs


def test_dependencies_malformed_value_warns_when_approved(tmp_path):
    """CLI, exit 0, including the ticked-after-stamp file."""
    tasks = [h.default_task(1), h.default_task(2, deps="T1 — after review")]
    for rc, out in _approved_cli(tmp_path, tasks):
        assert rc == 0, out
        assert _warn_lines(out, _DEPS) == [
            f"  [WARN] {_DEPS} — " + _deps_detail("T2", "T1 — after review") + " "
            + vs.APPROVED_FIX_LATER_NOTE]


def _agree(tmp_path, tasks, summary):
    _, res = _validate_doc(tmp_path, h.tasks_md(tasks, summary=summary))
    return _rows(res, _AGREE)


def _row(tid, req="R1", deps="None", status="Not Started"):
    return f"| {tid} | x | {req} | {deps} | No | {status} |"


def test_summary_row_without_detail_block_fails(tmp_path):
    tasks = [h.default_task(n) for n in (1, 2, 3)]
    rows = "\n".join(_row(f"T{n}") for n in (1, 2, 3, 4))
    assert _agree(tmp_path, tasks, rows) == [("FAIL", "T4: present in the summary table only")]


def test_detail_block_without_summary_row_fails(tmp_path):
    tasks = [h.default_task(n) for n in (1, 2)]
    assert _agree(tmp_path, tasks, _row("T1")) == [("FAIL", "T2: present in the detail blocks only")]


def test_requirement_cell_and_field_differ_fails(tmp_path):
    assert _agree(tmp_path, [h.default_task(1, req="R1")], _row("T1", req="R1, R2")) == [
        ("FAIL", "T1: Requirement differs — summary table R1, R2, detail block R1")]


def test_dependencies_cell_and_field_differ_fails(tmp_path):
    tasks = [h.default_task(1), h.default_task(2), h.default_task(3, deps="T1")]
    rows = "\n".join([_row("T1"), _row("T2"), _row("T3", deps="T1, T2")])
    assert _agree(tmp_path, tasks, rows) == [
        ("FAIL", "T3: Dependencies differs — summary table T1, T2, detail block T1")]


def test_same_ids_in_other_order_or_spacing_agree(tmp_path):
    tasks = [h.default_task(1), h.default_task(2), h.default_task(3, deps="T1,T2", req="R1, R2")]
    rows = "\n".join([_row("T1"), _row("T2"), _row("T3", deps="T2, T1", req="R2,R1")])
    assert _agree(tmp_path, tasks, rows) == [("PASS", "")]


def test_both_owner_directed_agree_whatever_reference(tmp_path):
    tasks = [h.default_task(1, req="owner-directed (decision A)")]
    assert _agree(tmp_path, tasks, _row("T1", req="owner-directed (decision B)")) == [("PASS", "")]
    assert _agree(tmp_path / "x", [h.default_task(1, req="R1, owner-directed (x)")],
                  _row("T1", req="R1")) == [
        ("FAIL", "T1: Requirement differs — summary table R1, detail block R1, owner-directed (x)")]


def test_requirement_range_cell_agrees_with_listed_field(tmp_path):
    assert _agree(tmp_path, [h.default_task(1, req="R1, R2, R3, R4")], _row("T1", req="R1–R4")) == [
        ("PASS", "")]


def test_requirement_prose_ignored_in_comparison(tmp_path):
    assert _agree(tmp_path, [h.default_task(1, req="R1, R2 — see Description")],
                  _row("T1", req="R1 (partial), R2")) == [("PASS", "")]
    assert _agree(tmp_path / "x", [h.default_task(1, req="R1 — see R3")], _row("T1", req="R1")) == [
        ("PASS", "")]


def test_semicolon_and_parenthetical_read_as_coverage_reads_them(tmp_path):
    assert _agree(tmp_path, [h.default_task(1, req="R1, R2 (see R3)")], _row("T1", req="R1; R2")) == [
        ("PASS", "")]


def test_dependencies_range_reported_by_r13_not_r14(tmp_path):
    tasks = [h.default_task(1), h.default_task(2), h.default_task(3), h.default_task(4, deps="T1–T3")]
    rows = "\n".join([_row("T1"), _row("T2"), _row("T3"), _row("T4", deps="T1, T2, T3")])
    _, res = _validate_doc(tmp_path, h.tasks_md(tasks, summary=rows))
    assert _rows(res, _AGREE) == [("PASS", "")]
    assert _rows(res, _DEPS) == [("FAIL", _deps_detail("T4", "T1–T3"))]


def test_summary_mismatch_warns_when_approved(tmp_path):
    """CLI, exit 0, including the ticked-after-stamp file."""
    tasks = [h.default_task(1, req="R1")]
    for rc, out in _approved_cli(tmp_path, tasks, summary=_row("T1", req="R1, R2")):
        assert rc == 0, out
        assert _warn_lines(out, _AGREE) == [
            f"  [WARN] {_AGREE} — T1: Requirement differs — summary table R1, R2, detail block R1 "
            + vs.APPROVED_FIX_LATER_NOTE]


def test_withdrawn_task_omitted_fields_not_compared(tmp_path):
    w = _bare_withdrawn(2)
    tasks = [h.default_task(1), w]
    rows = "\n".join([_row("T1"), _row("T2", req="R9", deps="T1", status="Withdrawn")])
    _, res = _validate_doc(tmp_path, h.tasks_md(tasks, summary=rows))
    assert _rows(res, _AGREE) == [("PASS", "")]
    assert [r[0] for r in _rows(res, _DEPS)] == ["PASS"]


# ===========================================================================
# T19 — a terminal tasks.md carries no Deferred dispositions (R15)
# ===========================================================================

_DEFERRED = "tasks.md does not contain '### Deferred dispositions'"
_DEFERRED_DETAIL = (
    "tasks.md must not contain a '### Deferred dispositions' sub-section — tasks.md is the "
    "terminal artifact, so a concern is Addressed, Sealed, Accepted as risk or sent to the user, "
    "never deferred. Remove the section to proceed.")


def _deferred_rows(tmp_path, insert):
    doc = h.tasks_md().replace("### Sealed dispositions\n", insert + "### Sealed dispositions\n", 1)
    _, res = _validate_doc(tmp_path, doc)
    return _rows(res, _DEFERRED)


@pytest.mark.parametrize("insert", [
    "### Deferred dispositions\n\n",
    "### Deferred dispositions\n\n- [DEF-01] **x** — deferred to implementation\n\n",
])
def test_deferred_dispositions_heading_fails_with_or_without_entries(tmp_path, insert):
    assert _deferred_rows(tmp_path, insert) == [("FAIL", _DEFERRED_DETAIL)]


@pytest.mark.parametrize("insert", ["", "```\n### Deferred dispositions\n```\n\n"])
def test_deferred_dispositions_absent_or_fenced_passes(tmp_path, insert):
    assert _deferred_rows(tmp_path, insert) == []


@pytest.mark.parametrize("insert", [
    "<!-- no ### Deferred dispositions sub-section here -->\n\n",
    "<!--\n### Deferred dispositions\n-->\n\n",
])
def test_deferred_dispositions_in_html_comment_passes(tmp_path, insert):
    assert _deferred_rows(tmp_path, insert) == []


@pytest.mark.parametrize("opener", ["```\n\n", "<!--\n\n"])
def test_deferred_dispositions_after_unclosed_fence_or_comment_fails(tmp_path, opener):
    assert _deferred_rows(tmp_path, opener + "### Deferred dispositions\n\n") == [
        ("FAIL", _DEFERRED_DETAIL)]


# ===========================================================================
# T20 — CFC enforcement binding through the task-line reader (R1, AD2, C4)
# ===========================================================================

_ENF = "tasks.md carries [CFC-1] enforcement task"
_ENF_DETAIL = (
    "feature F1 is named in CFC-1's Enforcement prose as artifact owner; tasks.md must tag the "
    "verifying task with [CFC-1] on its task heading line (### - [ ] T<k>: … [CFC-1]) or on a "
    "checkbox bullet in its detail block; a tag elsewhere in a task body, in the summary table, "
    "inside code or inside an HTML comment does not count.")


def _cfc_run(tmp_path, doc, *, add_cfc2=False):
    d = h.cfc_fixture(tmp_path)
    if add_cfc2:
        plan = tmp_path / "blueprint" / "PLAN.md"
        plan.write_text(plan.read_text(encoding="utf-8").replace(
            "## Panel Review",
            "### CFC-2: Second rule\n\n- **Participating features:** F1, F3\n"
            "- **Contract:** another rule\n- **Per-feature AC:** WHEN x THEN y\n"
            "- **Enforcement:** F1 owns this one too\n\n## Panel Review"), encoding="utf-8")
    h.write_tasks(d, doc)
    return vs.validate_tasks(d, language="python")


def _tagged(n=1, *, box=" ", title_tag=" [CFC-1]", **kw):
    t = dict(h.default_task(n, box=box), **kw)
    t["title"] = t["title"] + title_tag
    return t


@pytest.mark.parametrize("box", [" ", "x", "X", None])
def test_heading_tag_satisfies_enforcement(tmp_path, box):
    res = _cfc_run(tmp_path, h.tasks_md([_tagged(box=box, status="Done" if box in "xX" else "Not Started")
                                        if box is not None else _tagged(box=None)]))
    assert _rows(res, _ENF) == [("PASS", "")]


@pytest.mark.parametrize("indent", ["", "  "])
def test_bullet_form_tag_still_satisfies_enforcement(tmp_path, indent):
    doc = (f"# Tasks\n\n- [ ] Build it\n{indent}- [ ] Enforce the rule [CFC-1]\n\n"
           "## Approval\n\n- [ ] Approved to proceed\n")
    assert _rows(_cfc_run(tmp_path, doc), _ENF) == [("PASS", "")]


def test_detail_block_bullet_tag_satisfies_enforcement(tmp_path):
    t = dict(h.default_task(1), extra=["- [ ] add the shared check [CFC-1]"])
    assert _rows(_cfc_run(tmp_path, h.tasks_md([t])), _ENF) == [("PASS", "")]


@pytest.mark.parametrize("tags", [" [CFC-1] [CFC-2]", " [CFC-2] [CFC-1]"])
def test_every_tag_on_heading_binds(tmp_path, tags):
    res = _cfc_run(tmp_path, h.tasks_md([_tagged(title_tag=tags)]), add_cfc2=True)
    assert _rows(res, _ENF) == [("PASS", "")]
    assert _rows(res, "tasks.md carries [CFC-2] enforcement task") == [("PASS", "")]


def test_description_only_tag_fails_naming_both_forms(tmp_path):
    t = dict(h.default_task(1), description="Build the shared check [CFC-1].")
    assert _rows(_cfc_run(tmp_path, h.tasks_md([t])), _ENF) == [("FAIL", _ENF_DETAIL)]


@pytest.mark.parametrize("where", ["fence", "panel"])
def test_fenced_or_panel_review_tag_fails(tmp_path, where):
    if where == "fence":
        doc = h.tasks_md([dict(h.default_task(1), extra=["```", "- [ ] example [CFC-1]", "```"])])
    else:
        doc = h.tasks_md().replace("|----------|--------|---------|-------------|-------|\n",
                                   "|----------|--------|---------|-------------|-------|\n"
                                   "| [LOW] | x | [CFC-1] | Addressed | y |\n", 1)
    assert _rows(_cfc_run(tmp_path, doc), _ENF) == [("FAIL", _ENF_DETAIL)]


@pytest.mark.parametrize("comment", ["single", "multi"])
def test_html_commented_tag_fails(tmp_path, comment):
    if comment == "single":
        t = _tagged(title_tag=" <!-- [CFC-1] -->")
    else:
        t = dict(h.default_task(1), extra=["<!--", "- [ ] old step [CFC-1]", "-->"])
    assert _rows(_cfc_run(tmp_path, h.tasks_md([t])), _ENF) == [("FAIL", _ENF_DETAIL)]


@pytest.mark.parametrize("status", ["Withdrawn", "Skipped"])
def test_withdrawn_task_tag_fails_naming_task(tmp_path, status):
    w = _tagged(2, status=status, extra=["- **Withdrawn:** superseded"])
    res = _cfc_run(tmp_path, h.tasks_md([h.default_task(1), w]))
    assert _rows(res, _ENF) == [("FAIL", (
        "feature F1 is named in CFC-1's Enforcement prose as artifact owner; its enforcing task "
        "T2 is withdrawn, so its [CFC-1] tag does not count; tag a task that is not withdrawn "
        "with [CFC-1] on its task heading line or on a checkbox bullet in its detail block."))]


def test_withdrawn_copy_beside_live_tagged_task_passes(tmp_path):
    w = _tagged(2, status="Withdrawn", extra=["- **Withdrawn:** superseded"])
    assert _rows(_cfc_run(tmp_path, h.tasks_md([_tagged(1), w])), _ENF) == [("PASS", "")]


def test_success_criteria_bullet_tag_fails(tmp_path):
    doc = h.tasks_md().replace("## Open Questions",
                               "## Success Criteria\n\n- [ ] rule enforced [CFC-1]\n\n## Open Questions", 1)
    assert _rows(_cfc_run(tmp_path, doc), _ENF) == [("FAIL", _ENF_DETAIL)]


def test_summary_table_tag_fails(tmp_path):
    t = h.default_task(1)
    doc = h.tasks_md([t], summary=_row("T1").replace("| x |", "| enforce [CFC-1] |"))
    assert _rows(_cfc_run(tmp_path, doc), _ENF) == [("FAIL", _ENF_DETAIL)]


def test_code_span_tag_on_heading_fails(tmp_path):
    t = _tagged(title_tag=" `[CFC-1]`")
    assert _rows(_cfc_run(tmp_path, h.tasks_md([t])), _ENF) == [("FAIL", _ENF_DETAIL)]


_VB_DIR = _SDD_SCRIPTS.parents[1] / "project-blueprint" / "scripts"


def _vb():
    return _load("validate_blueprint", _VB_DIR)


def _orphans(tmp_path, doc):
    vb = _vb()
    d = h.cfc_fixture(tmp_path)
    h.write_tasks(d, doc)
    plan = (tmp_path / "blueprint" / "PLAN.md").read_text(encoding="utf-8")
    entries = vb.parse_cfc_entries(vb.extract_cfc_section(plan)[2])
    return [(o.subtype, o.artifact, o.cfc_number)
            for o in vb.scan_orphan_tags(entries, vb.walk_specs(tmp_path), {})]


def test_producer_reports_heading_tag_orphan_like_bullet_orphan(tmp_path):
    heading = _orphans(tmp_path / "a", h.tasks_md([_tagged(title_tag=" [CFC-2]")]))
    bullet = _orphans(tmp_path / "b", "# Tasks\n\n- [ ] enforce [CFC-2]\n\n## Approval\n\n- [ ] Approved\n")
    assert heading == bullet == [("orphaned-missing", "tasks.md", 2)]


def test_producer_ignores_fenced_commented_and_panel_review_tags(tmp_path):
    t = dict(h.default_task(1), extra=["```", "- [ ] x [CFC-7]", "```", "<!--", "- [ ] y [CFC-8]", "-->"])
    doc = h.tasks_md([t]).replace("|----------|--------|---------|-------------|-------|\n",
                                  "|----------|--------|---------|-------------|-------|\n"
                                  "| [LOW] | x | [CFC-9] | Addressed | y |\n", 1)
    assert _orphans(tmp_path, doc) == []


def test_producer_reads_withdrawn_task_tag(tmp_path):
    w = _tagged(1, status="Withdrawn", title_tag=" [CFC-5]", extra=["- **Withdrawn:** gone"])
    assert _orphans(tmp_path, h.tasks_md([w])) == [("orphaned-missing", "tasks.md", 5)]


# ===========================================================================
# T21 — unbound [CFC-N] tag WARN (R3, AD4, I15)
# ===========================================================================

def _binds(n):
    return f"tasks.md [CFC-{n}] tag binds"


def _tag_doc(*, desc_tags=(), title_tag=" [CFC-1]", n_tasks=1, extra_text=""):
    tasks = []
    for k in range(1, n_tasks + 1):
        t = h.default_task(k)
        if k == 1:
            t["title"] += title_tag
        if k in desc_tags:
            t["description"] = "Build the shared check [CFC-1]."
        tasks.append(t)
    doc = h.tasks_md(tasks)
    if extra_text:
        doc = doc.replace("## Open Questions", extra_text + "## Open Questions", 1)
    return doc


def _bind_run(tmp_path, doc, **fixture):
    d = h.cfc_fixture(tmp_path, **fixture)
    h.write_tasks(d, doc)
    return d, vs.validate_tasks(d, language="python")


def _bind_warns(res):
    return [(c[0], c[2]) for c in res.checks if c[0].endswith("tag binds")]


def _line_of(doc, needle):
    return next(i for i, ln in enumerate(doc.split("\n"), 1) if needle in ln)


def test_duplicate_description_tag_warns_remove_duplicate(tmp_path):
    doc = _tag_doc(desc_tags=(1,))
    _, res = _bind_run(tmp_path, doc)
    k = _line_of(doc, "- **Description:** Build the shared check [CFC-1].")
    assert _bind_warns(res) == [(_binds(1), (
        f"CFC-1: off a task line, so it binds nothing: line {k}: "
        "- **Description:** Build the shared check [CFC-1]. — remove the duplicate tag"))]
    assert _rows(res, _ENF) == [("PASS", "")]


def test_two_description_copies_one_warn_listing_both(tmp_path):
    doc = _tag_doc(desc_tags=(1, 2), n_tasks=2)
    _, res = _bind_run(tmp_path, doc)
    warns = _bind_warns(res)
    assert len(warns) == 1 and warns[0][1].count("- **Description:**") == 2


def test_summary_row_copy_not_reported(tmp_path):
    t = h.default_task(1)
    t["title"] += " [CFC-1]"
    doc = h.tasks_md([t], summary=_row("T1").replace("| x |", "| enforce [CFC-1] |"))
    _, res = _bind_run(tmp_path, doc)
    assert _bind_warns(res) == []


def test_commented_copy_not_reported(tmp_path):
    _, res = _bind_run(tmp_path, _tag_doc(extra_text="<!-- [CFC-1] -->\n\n"))
    assert _bind_warns(res) == []


def test_absent_cfc_warns(tmp_path):
    doc = _tag_doc(title_tag=" [CFC-1] [CFC-7]")
    _, res = _bind_run(tmp_path, doc)
    k = _line_of(doc, "### - [ ] T1:")
    assert _bind_warns(res) == [(_binds(7), (
        f"CFC-7: unread: CFC-7 is absent from the current PLAN: line {k}: "
        f"{doc.split(chr(10))[k - 1]}"))]


def test_non_participant_feature_warns(tmp_path):
    d = h.cfc_fixture(tmp_path, identifier="F3", cfc_tag=False)
    (d.parent / "F3-demo").mkdir()
    for f in d.iterdir():
        f.rename(d.parent / "F3-demo" / f.name)
    d = d.parent / "F3-demo"
    h.write_tasks(d, _tag_doc())
    res = vs.validate_tasks(d, language="python")
    warns = _bind_warns(res)
    assert len(warns) == 1 and warns[0][0] == _binds(1)
    assert "unread: F3 is neither Participating nor an Enforcement owner of CFC-1" in warns[0][1]


def test_standalone_spec_warns_unread(tmp_path):
    _, res = _bind_run(tmp_path, _tag_doc(), identifier="n/a", plan=False)
    warns = _bind_warns(res)
    assert len(warns) == 1 and "CFC-1: unread: the spec is standalone: line " in warns[0][1]


def test_no_plan_warns_beside_identifier_fail(tmp_path):
    d = h.cfc_fixture(tmp_path, plan=False, cfc_tag=False)
    h.write_tasks(d, _tag_doc())
    result = vs.ValidationResult()
    vs.validate_cfc_consumer(d, _tag_doc(), "tasks", result)
    assert any(c[0] == "spec.md PLAN feature identifier resolves" and
               str(getattr(c[1], "value", c[1])) == "FAIL" for c in result.checks)
    warns = _bind_warns(result)
    assert len(warns) == 1 and "unread: no blueprint/PLAN.md was found" in warns[0][1]


def test_missing_identifier_line_prints_no_unbound_warn(tmp_path):
    d = h.cfc_fixture(tmp_path)
    p = d / "spec.md"
    p.write_text(p.read_text(encoding="utf-8").replace("**PLAN feature identifier:** `F1`\n\n", ""),
                 encoding="utf-8")
    result = vs.ValidationResult()
    vs.validate_cfc_consumer(d, _tag_doc(), "tasks", result)
    assert any(c[0] == "spec.md PLAN feature identifier line" for c in result.checks)
    assert _bind_warns(result) == []


def test_unlisted_identifier_prints_no_unbound_warn(tmp_path):
    d = h.cfc_fixture(tmp_path, identifier="F9", cfc_tag=False)
    result = vs.ValidationResult()
    vs.validate_cfc_consumer(d, _tag_doc(), "tasks", result)
    assert any(c[0] == "spec.md PLAN feature identifier resolves" for c in result.checks)
    assert _bind_warns(result) == []


def test_plan_without_cfc_section_warns_unread(tmp_path):
    _, res = _bind_run(tmp_path, _tag_doc(), cfc_section=False)
    warns = _bind_warns(res)
    assert len(warns) == 1 and "unread: PLAN has no Cross-Feature Contracts section" in warns[0][1]


def test_derived_spec_prints_no_unbound_warn(tmp_path):
    d = h.cfc_fixture(tmp_path, identifier="n/a", plan=False)
    derived = d.parent / "master--F1-demo"
    d.rename(derived)
    result = vs.ValidationResult()
    vs.validate_cfc_consumer(derived, _tag_doc(), "tasks", result)
    assert _bind_warns(result) == []


def test_success_criteria_copy_warns(tmp_path):
    doc = _tag_doc(extra_text="## Success Criteria\n\n- [ ] rule enforced [CFC-1]\n\n")
    _, res = _bind_run(tmp_path, doc)
    warns = _bind_warns(res)
    k = _line_of(doc, "- [ ] rule enforced [CFC-1]")
    assert len(warns) == 1 and f"line {k}: - [ ] rule enforced [CFC-1]" in warns[0][1]
    assert warns[0][1].endswith("remove the duplicate tag")


def test_panel_review_code_and_fence_copies_not_reported(tmp_path):
    doc = _tag_doc(extra_text="a `[CFC-1]` span\n\n```\n[CFC-1]\n```\n\n").replace(
        "|----------|--------|---------|-------------|-------|\n",
        "|----------|--------|---------|-------------|-------|\n| [LOW] | x | [CFC-1] | Addressed | y |\n", 1)
    _, res = _bind_run(tmp_path, doc)
    assert _bind_warns(res) == []


def test_unbound_warn_only_exits_0(tmp_path):
    """CLI."""
    d = h.cfc_fixture(tmp_path)
    h.write_tasks(d, _tag_doc(desc_tags=(1,)))
    rc, out = h.run_validate(d)
    assert rc == 0, out
    assert [ln for ln in out.splitlines() if ln.startswith("  [WARN]")] == [
        ln for ln in out.splitlines() if ln.startswith(f"  [WARN] {_binds(1)} — ")]
    assert _fails(out) == []


def test_copy_in_unread_table_reported_unbound(tmp_path):
    doc = _tag_doc().replace("| Task | Description | Requirement | Dependencies | Parallel | Status |",
                             "| Task | Description | Requirement | Dependencies | Parallel | Status (latest) |", 1)
    doc = doc.replace("| T1 | Build part 1 [CFC-1] |", "| T1 | Build part 1 [CFC-1] |", 1)
    _, res = _bind_run(tmp_path, doc)
    warns = _bind_warns(res)
    assert len(warns) == 1 and "| T1 | Build part 1 [CFC-1] |" in warns[0][1]


# ===========================================================================
# T22 — gate lookups: node-ids, overrides, withdrawn and blocked (AD13, AD14, AD16, AD17)
# ===========================================================================

def _exists(tid, name):
    return f"R5: test function exists — {tid}/{name}"


def _gate_rows(res, prefix):
    return [(c[0], str(getattr(c[1], "value", c[1])), c[2]) for c in res.checks if c[0].startswith(prefix)]


def _gate_tasks(gate_tree, tasks, files=None, **kw):
    return gate_tree(h.tasks_md(tasks, **kw), files or {})


def _gate_in(spec_dir, root, language="python", **kw):
    return vs.validate_completion_gate(spec_dir, root, language, **kw)


_TESTCACHE = {"tests/test_cache.py": "class TestCache:\n    def test_hit(self):\n        pass\n"}


def _node_task(n, token, **kw):
    return dict(h.default_task(n), tests=[f"`{token}` — node-id"], **kw)


def test_gate_node_id_found_in_class_passes(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_node_task(1, "tests/test_cache.py::TestCache::test_hit")], _TESTCACHE)
    assert [r[1] for r in _gate_rows(_gate_in(sd, root), _exists("T1", "test_hit"))] == ["PASS"]


@pytest.mark.parametrize("strict,sev", [(False, "WARN"), (True, "FAIL")])
def test_gate_node_id_absent_warns_or_strict_fails(gate_tree, strict, sev):
    root, sd = _gate_tasks(gate_tree, [_node_task(1, "TestCache::test_hit()")])
    rows = _gate_rows(_gate_in(sd, root, strict_r5=strict), _exists("T1", "test_hit"))
    assert [r[1] for r in rows] == [sev] and rows[0][2].startswith("Not found under")


def test_gate_parametrised_node_id_prints_reduced_name(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_node_task(1, "tests/test_cache.py::TestCache::test_hit[case-1]")],
                           _TESTCACHE)
    res = _gate_in(sd, root)
    assert [r[0] for r in _gate_rows(res, "R5: test function exists")] == [_exists("T1", "test_hit")]


def test_gate_fallback_generic_node_ids_count_as_declared(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_node_task(1, "tests/test_cache.py::TestCache::test_hit")])
    res = _gate_in(sd, root, "generic", language_source="auto-detect")
    assert [r[1] for r in _gate_rows(res, "R5: completion-gate not run")] == ["FAIL"]


def test_gate_two_spellings_one_task_count_once(gate_tree):
    t = dict(h.default_task(1), tests=["`test_hit()` — a", "`TestCache::test_hit` — b"])
    root, sd = _gate_tasks(gate_tree, [t], _TESTCACHE)
    assert len(_gate_rows(_gate_in(sd, root), "R5: test function exists")) == 1
    res = _gate_in(sd, root, "generic", language_source="flag")
    assert "1 declared test name(s) not checked" in _gate_rows(res, "R5: completion-gate skipped")[0][2]


def test_gate_literal_repeat_prints_two_lines(gate_tree):
    t = dict(h.default_task(1), tests=["`test_hit()` — a", "`test_hit` — again"])
    root, sd = _gate_tasks(gate_tree, [t], _TESTCACHE)
    assert len(_gate_rows(_gate_in(sd, root), _exists("T1", "test_hit"))) == 2


def _withdrawn_with_test(n=2, name="test_gone"):
    return dict(h.default_task(n), status="Withdrawn", tests=[f"`{name}()` — never written"],
                extra=["- **Withdrawn:** superseded"])


def test_gate_withdrawn_task_has_no_existence_line(gate_tree):
    root, sd = _gate_tasks(gate_tree, [h.default_task(1), _withdrawn_with_test()])
    res = _gate_in(sd, root, strict_r5=True)
    assert _gate_rows(res, _exists("T2", "test_gone")) == []


def test_gate_withdrawn_only_task_no_fallback_fail_and_excluded_from_count(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_withdrawn_with_test(1)])
    res = _gate_in(sd, root, "generic", language_source="auto-detect")
    assert _gate_rows(res, "R5: completion-gate not run") == []
    res = _gate_in(sd, root, "generic", language_source="flag")
    assert "0 declared test name(s) not checked" in _gate_rows(res, "R5: completion-gate skipped")[0][2]


def test_gate_delegation_to_withdrawn_task_not_existence_checked(gate_tree):
    w = _withdrawn_with_test(1)
    t2 = dict(h.default_task(2), tests=["see T1"])
    root, sd = _gate_tasks(gate_tree, [w, t2])
    res = _gate_in(sd, root, strict_r5=True)
    assert _gate_rows(res, "R5: test function exists") == []


def test_gate_and_plain_audit_lines_match_with_withdrawn_task(gate_tree, tmp_path):
    w = dict(_withdrawn_with_test(1), tests="none — never needed")
    t2 = dict(h.default_task(2), tests="none — pure re-export")
    tasks = [w, t2]
    root, sd = _gate_tasks(gate_tree, tasks)
    gate = _gate_rows(_gate_in(sd, root), "tasks.md R4 test-exempt overrides")
    plain = _gate_rows(_run_tasks(tmp_path / "plain", tasks), "tasks.md R4 test-exempt overrides")
    assert gate == plain == [("tasks.md R4 test-exempt overrides", "PASS", "Count: 1, tasks: T2")]


def test_gate_override_reason_name_not_looked_up(gate_tree):
    root, sd = _gate_tasks(gate_tree, [dict(h.default_task(1), tests="none — covered by `test_x`")])
    assert _gate_rows(_gate_in(sd, root), "R5: test function exists") == []


def test_gate_override_with_sub_bullet_names_warns_mixed(gate_tree):
    t = dict(h.default_task(1), tests="none — no logic\n  - `test_a()` — a")
    root, sd = _gate_tasks(gate_tree, [t])
    res = _gate_in(sd, root)
    assert [r[1] for r in _gate_rows(res, _MIXED)] == ["WARN"]
    assert _gate_rows(res, "R5: test function exists") == []


def test_gate_empty_reason_override_names_not_looked_up(gate_tree):
    t = dict(h.default_task(1), tests="none —\n  - `test_a()` — a")
    root, sd = _gate_tasks(gate_tree, [t])
    assert _gate_rows(_gate_in(sd, root), "R5: test function exists") == []


def test_gate_mixed_warn_not_on_generic(gate_tree):
    t = dict(h.default_task(1), tests="none — no logic\n  - `test_a()` — a")
    root, sd = _gate_tasks(gate_tree, [t])
    assert _gate_rows(_gate_in(sd, root, "generic"), _MIXED) == []


def _blocked_task(n=1, name="test_gpu", record=_BLOCKED_LINE):
    return dict(h.default_task(n), status="Blocked (environment)",
                tests=[f"`{name}()` — needs a GPU"], extra=[record] if record else [])


def test_gate_blocked_task_absent_test_warns_under_strict(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_blocked_task()])
    rows = _gate_rows(_gate_in(sd, root, strict_r5=True), _exists("T1", "test_gpu"))
    assert [r[1] for r in rows] == ["WARN"]


def test_gate_blocked_only_task_counts_for_fallback(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_blocked_task()])
    res = _gate_in(sd, root, "generic", language_source="auto-detect")
    assert [r[1] for r in _gate_rows(res, "R5: completion-gate not run")] == ["FAIL"]
    res = _gate_in(sd, root, "generic", language_source="flag")
    assert "1 declared test name(s) not checked" in _gate_rows(res, "R5: completion-gate skipped")[0][2]


# ===========================================================================
# T23 — the gate lists blocked tasks on every stack (R12, O6c)
# ===========================================================================

_LISTED = "tasks.md blocked task listed"
_O6C = ("T1: owner platform team; re-evaluate when the GPU runner is provisioned; "
        "capability tested CUDA kernel build")


@pytest.mark.parametrize("strict", [False, True])
def test_gate_blocked_task_listed_and_passes_with_warnings(gate_tree, run_gate, strict):
    """CLI, with and without --strict-r5."""
    b = _blocked_task(2, name="test_gpu")
    b["status"] = "Blocked (environment)"
    tasks = [dict(h.default_task(1, box="x"), status="Done", tests=["`test_part1_works()` — a"]), b]
    root, sd = _gate_tasks(gate_tree, tasks, {"tests/test_part1.py": "def test_part1_works(): pass\n"})
    args = [sd, "--completion-gate", "--project-root", root] + (["--strict-r5"] if strict else [])
    rc, out, _ = run_gate(args)
    lines = out.splitlines()
    assert rc == 0, out
    assert lines[-1] == "Completion gate passed with warnings. Review WARN items above."
    listed = [ln for ln in lines if ln.startswith(f"  [WARN] {_LISTED} — ")]
    assert listed == [f"  [WARN] {_LISTED} — " + _O6C.replace("T1:", "T2:")
                      + "; declared tests not yet written: test_gpu"]


def test_gate_blocked_listing_names_unwritten_tests(gate_tree):
    b = dict(_blocked_task(), tests=["`test_gpu()` — a", "`test_cpu()` — b"])
    root, sd = _gate_tasks(gate_tree, [b], {"tests/test_x.py": "def test_cpu(): pass\n"})
    assert _gate_rows(_gate_in(sd, root), _LISTED) == [
        (_LISTED, "WARN", _O6C + "; declared tests not yet written: test_gpu")]


def test_gate_blocked_listing_is_last_check_line(gate_tree, run_gate):
    root, sd = _gate_tasks(gate_tree, [_blocked_task(), h.default_task(2)])
    rc, out, _ = run_gate([sd, "--completion-gate", "--project-root", root])
    checks = [ln for ln in out.splitlines() if ln.startswith("  [")]
    assert checks[-1].startswith(f"  [WARN] {_LISTED} — T1:")
    i = out.splitlines().index(checks[-1])
    assert out.splitlines()[i + 1] == ""


@pytest.mark.parametrize("source", ["flag", "auto-detect"])
def test_gate_blocked_listing_on_generic_omits_tests_clause(gate_tree, source):
    root, sd = _gate_tasks(gate_tree, [_blocked_task()])
    res = _gate_in(sd, root, "generic", language_source=source)
    assert _gate_rows(res, _LISTED) == [(_LISTED, "WARN", _O6C)]
    assert res.checks[-1][0] == _LISTED


def test_gate_blocked_listing_missing_part_prints_not_recorded(gate_tree):
    record = "- **Blocked (environment):** owner: platform team; capability tested: CUDA kernel build"
    root, sd = _gate_tasks(gate_tree, [_blocked_task(record=record)], {"tests/test_gpu.py": "def test_gpu(): pass\n"})
    assert _gate_rows(_gate_in(sd, root), _LISTED) == [(_LISTED, "WARN", (
        "T1: owner platform team; re-evaluate when (not recorded); capability tested CUDA kernel build"))]


def test_gate_combined_done_withdrawn_blocked_fixture(gate_tree, tmp_path):
    done = dict(h.default_task(1, box="x"), status="Done", tests=["`test_part1_works()` — a"])
    gone = _withdrawn_with_test(2)
    gone["box"] = "x"
    blocked = _blocked_task(3)
    tasks = [done, gone, blocked]
    root, sd = _gate_tasks(gate_tree, tasks, {"tests/test_part1.py": "def test_part1_works(): pass\n"})
    gate = _gate_in(sd, root, strict_r5=True)
    assert [c for c in gate.checks if str(getattr(c[1], "value", c[1])) == "FAIL"] == []
    assert [r[0] for r in _gate_rows(gate, "R5: test function exists")] == [
        _exists("T1", "test_part1_works"), _exists("T3", "test_gpu")]
    assert [r[2].split(":")[0] for r in _gate_rows(gate, _LISTED)] == ["T3"]
    plain = _run_tasks(tmp_path / "plain", tasks)
    assert _rows(plain, _WD_LIST) == [("PASS", "T2 (superseded)")]
    assert _rows(plain, _BLOCKED) == [("PASS", "")]
    d = h.cfc_fixture(tmp_path / "ship", cfc_section=False)
    h.write_tasks(d, h.tasks_md(tasks, approved=True, bindings=h.fixture_bindings(d)))
    assert bc.is_shipped(d) is False


# ===========================================================================
# T24 — rename hint on a not-found declared test (R10, AD18, I18)
# ===========================================================================

def _hint(root, items, more=0):
    listed = ", ".join(f"{d} in {f}" for d, f in items)
    tail = f" and {more} more" if more else ""
    return (vs._not_found_detail(root) + " Possible rename (a definition whose name begins with "
            f"test_x; it may be a sibling test): {listed}{tail}.")


def _x_task():
    return dict(h.default_task(1), tests=["`test_x()` — the check"])


@pytest.mark.parametrize("strict,sev", [(False, "WARN"), (True, "FAIL")])
def test_rename_hint_names_prefix_definition(gate_tree, strict, sev):
    root, sd = _gate_tasks(gate_tree, [_x_task()], {"tests/test_a.py": "def test_x_no_cache():\n    pass\n"})
    rows = _gate_rows(_gate_in(sd, root, strict_r5=strict), _exists("T1", "test_x"))
    assert rows == [(_exists("T1", "test_x"), sev, _hint(root, [("test_x_no_cache", "tests/test_a.py")]))]


def test_found_test_has_no_rename_hint(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_x_task()],
                           {"tests/test_a.py": "def test_x():\n    pass\n\ndef test_x_more():\n    pass\n"})
    assert _gate_rows(_gate_in(sd, root), _exists("T1", "test_x")) == [(_exists("T1", "test_x"), "PASS", "")]


def test_no_prefix_match_keeps_set5_not_found_text(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_x_task()], {"tests/test_a.py": "def test_y():\n    pass\n"})
    rows = _gate_rows(_gate_in(sd, root), _exists("T1", "test_x"))
    assert rows[0][2] == vs._not_found_detail(root)


_JAVA_FILE = "src/test/java/FooTest.java"


def test_java_rename_hint_names_void_definition(gate_tree):
    t = dict(h.default_task(1), files=["Create: `src/main/java/Foo.java`"], tests=["`testX()` — x"])
    java = "class FooTest {\n  @Test\n  void testXNoCache() {}\n}\n"
    root, sd = gate_tree(h.tasks_md([t]), {_JAVA_FILE: java}, stack="java")
    rows = _gate_rows(_gate_in(sd, root, "java"), _exists("T1", "testX"))
    assert rows[0][1] == "WARN"
    assert rows[0][2].endswith("begins with testX; it may be a sibling test): "
                               f"testXNoCache in {_JAVA_FILE}.")


def test_java_call_site_is_not_a_rename_hint(gate_tree):
    t = dict(h.default_task(1), files=["Create: `src/main/java/Foo.java`"], tests=["`testX()` — x"])
    java = "class FooTest {\n  void other() { testXHelper(); }\n}\n"
    root, sd = gate_tree(h.tasks_md([t]), {_JAVA_FILE: java}, stack="java")
    rows = _gate_rows(_gate_in(sd, root, "java"), _exists("T1", "testX"))
    assert "Possible rename" not in rows[0][2]


def test_rename_hint_lists_three_sorted_and_counts_rest(gate_tree, monkeypatch):
    files = {
        "tests/b/test_b.py": "def test_x_b2():\n    pass\n\ndef test_x_b1():\n    pass\n",
        "tests/a/test_a.py": "def test_x_a():\n    pass\n",
        "tests/c/test_c.py": "def test_x_c1():\n    pass\ndef test_x_c2():\n    pass\n",
    }
    root, sd = _gate_tasks(gate_tree, [_x_task()], files)
    original = vs.ExistenceSearch._list

    def reversed_list(self, directory):
        got = original(self, directory)
        return list(reversed(got)) if got is not None else got
    monkeypatch.setattr(vs.ExistenceSearch, "_list", reversed_list)
    rows = _gate_rows(_gate_in(sd, root), _exists("T1", "test_x"))
    assert rows[0][2] == _hint(root, [("test_x_a", "tests/a/test_a.py"), ("test_x_b2", "tests/b/test_b.py"),
                                      ("test_x_b1", "tests/b/test_b.py")], more=2)


def test_rename_hint_never_changes_severity(gate_tree):
    root, sd = _gate_tasks(gate_tree, [_x_task()], {"tests/test_a.py": "def test_x_no_cache():\n    pass\n"})
    plain = gate_tree(h.tasks_md([_x_task()]), {"tests/test_a.py": "def test_y():\n    pass\n"},
                      root=root.parent / "other")
    a = _gate_rows(_gate_in(sd, root, strict_r5=True), _exists("T1", "test_x"))
    b = _gate_rows(_gate_in(plain[1], plain[0], strict_r5=True), _exists("T1", "test_x"))
    assert a[0][1] == b[0][1] == "FAIL"


# ===========================================================================
# T27 — tasks templates: new written forms (C9)
# ===========================================================================

_REFS = _SDD_SCRIPTS.parent / "references"
_TASKS_TEMPLATES = [_REFS / "tasks-template-python.md", _REFS / "tasks-template-java.md"]


def _written_forms(path: Path) -> str:
    """The shared `## Written forms` guidance block of a tasks template."""
    text = path.read_text(encoding="utf-8")
    start = text.index("## Written forms")
    return text[start:text.index("\n---\n", start)]


def test_tasks_templates_written_forms_are_byte_identical():
    assert _written_forms(_TASKS_TEMPLATES[0]) == _written_forms(_TASKS_TEMPLATES[1])


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_show_heading_form_cfc_task(path):
    g = _written_forms(path)
    assert "`### - [ ] T3: Add the ArchUnit rule [CFC-1]`" in g
    assert "end of the task heading line" in g


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_document_owner_directed_requirement(path):
    g = _written_forms(path)
    assert "`- **Requirement:** owner-directed (owner decision 2026-11-20)`" in g
    assert "the R-list comes first in the field" in g


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_status_guidance_leads_with_expected_warn(path):
    g = _written_forms(path)
    status = g[g.index("**Task status.**"):]
    first = status.split(". ")[0] + status.split(". ")[1]
    assert "expected between ticking a heading and updating its Status" in first
    assert "clears once the two agree" in status
    assert "tick the heading when its Status is `Done` or `Withdrawn`" in status


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_show_withdrawn_and_blocked_examples(path):
    g = _written_forms(path)
    assert f"`{vs.WITHDRAWN_EXAMPLE}`" in g
    assert f"`{vs.BLOCKED_EXAMPLE}`" in g


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_say_status_edit_reopens_review_with_plain_approve(path):
    g = _written_forms(path)
    assert "substantive edit that re-opens upstream review, not a pure tick" in g
    assert "plain `--approve tasks`, not `--approve tasks --task-tick`" in g


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_state_bare_dependencies_rule(path):
    g = _written_forms(path)
    for needle in ("`None (first task)`", "`T1–T3`", "`- **Dependencies:** None`",
                   "`- **Dependencies:** T1, T2, T3`", "put qualifiers in `**Description:**`"):
        assert needle in g, needle


@pytest.mark.parametrize("path", _TASKS_TEMPLATES, ids=lambda p: p.name)
def test_tasks_templates_panel_review_comment_names_validate_spec(path):
    text = path.read_text(encoding="utf-8")
    comment = text[text.index("<!-- Terminal Phase:"):]
    comment = comment[:comment.index("-->")]
    assert "validate_spec.py fails it in tasks.md" in comment
    assert "validate_blueprint.py hard-fails for PLAN.md specifically" not in comment


# ===========================================================================
# T28 — phase-tasks.md and CFC.md guidance
# ===========================================================================

_PHASE_TASKS = _REFS / "phase-tasks.md"
_CFC_DOC = _SDD_SCRIPTS.parents[2] / "documentation" / "CFC.md"


def test_phase_tasks_shows_heading_form_cfc_task():
    text = _PHASE_TASKS.read_text(encoding="utf-8")
    para = text[text.index("**CFC enforcement-task obligation.**"):].split("\n\n")[0]
    assert "`### - [ ] T<k>: <task title naming the artifact> [CFC-N]`" in para
    assert "at the end of the task heading line" in para
    assert "- [ ] <task title naming the artifact> [CFC-N]`. The validator" not in para


def test_phase_tasks_states_terminal_no_deferred_rule():
    text = _PHASE_TASKS.read_text(encoding="utf-8")
    assert ("`tasks.md` is terminal: its `## Panel Review` has no "
            "`### Deferred dispositions` sub-section") in text


def test_phase_tasks_states_dependencies_and_status_forms():
    text = _PHASE_TASKS.read_text(encoding="utf-8")
    assert "a bare list, `None` or task identifiers separated by commas" in text
    assert "`Withdrawn`" in text and "`Blocked (environment)`" in text
    assert "the Summary-table Status decides" in text


def test_cfc_doc_no_longer_calls_tasks_pattern_unshared():
    text = _CFC_DOC.read_text(encoding="utf-8")
    assert "One regex is not shared" not in text
    assert r"^[ \t]*-\s+\[[ xX]\]\s+[^\n]*?\[CFC-(\d+)\]" not in text
    assert "find_cfc_tag_occurrences" in text and "task_line_cfc_tags" in text
    assert "### - [ ] T<k>: <title> [CFC-N]" in text


def test_cfc_doc_states_status_decided_shipped_rule():
    text = _CFC_DOC.read_text(encoding="utf-8")
    rows = {ln.split("|")[1].strip(): ln for ln in text.splitlines()
            if ln.startswith("| **`in-flight`**") or ln.startswith("| **`shipped`**")
            or ln.startswith("| **Q4**") or ln.startswith("| **decision A**")}
    assert "approved-and-ticked" not in rows["**`in-flight`**"]
    assert "every task closed" in rows["**`shipped`**"]
    assert "all ticked" not in rows["**Q4**"]
    assert "Summary-table Status" in text[text.index("### Ship signal"):]


# ===========================================================================
# T31 — SKILL.md status line, workflow checklist, troubleshooting (C9, AD20)
# ===========================================================================

_SKILL = _SDD_SCRIPTS.parent / "SKILL.md"
_TROUBLE = _REFS / "troubleshooting.md"
_BP_TROUBLE = _SDD_SCRIPTS.parents[1] / "project-blueprint" / "references" / "troubleshooting.md"
_STATUS_LINE = ("- Every task is `Done` or `Withdrawn` (heading ticked), or `Blocked (environment)` "
                "(unticked: passes the gate, blocks shipping)")
_QUOTE_SENTENCE = (
    "A missing heading whose text holds a backtick, for example `` ### R3: The `x` flag ``, is quoted "
    "in a double-backtick span with one space inside each end, `` HEADING-DIFF: missing ### R3: The "
    "`x` flag ``, as CommonMark requires for a span that holds a backtick (the two padding spaces are "
    "stripped, so the span's content is exactly the stdout line).")
_Q_LINE_SENTENCE = ("A `- [ ] Q<n>:` line gates even inside a fenced block or an HTML comment, because "
                    "that rule reads the unmasked text")


def _section(path: Path, heading: str) -> str:
    text = path.read_text(encoding="utf-8")
    start = text.index(heading)
    nxt = text.find("\n## ", start + len(heading))
    return text[start:] if nxt == -1 else text[start:nxt]


def test_skill_md_phase4_status_line_within_19_words():
    lines = [ln for ln in _SKILL.read_text(encoding="utf-8").splitlines() if ln == _STATUS_LINE]
    assert len(lines) == 1
    assert len(lines[0].split()) - 1 <= 19
    assert "Skipped" not in _SKILL.read_text(encoding="utf-8").split("After completing all tasks")[1][:600]


def test_workflow_overview_checklist_names_withdrawn_and_blocked():
    text = (_REFS / "workflow-overview.md").read_text(encoding="utf-8")
    assert ("every task's Summary-table Status is `Done` or `Withdrawn` (heading ticked) or "
            "`Blocked (environment)` (heading unticked), and the Summary-table Status, not the "
            "checkbox, decides; a feature closed with a blocked task does not classify as shipped "
            "until each blocked task closes as `Done` or `Withdrawn`;") in text
    assert "all task checkboxes ticked" not in text and "all Summary-table statuses" not in text


def test_troubleshooting_cascade_steps_use_withdrawn_with_reason():
    text = _TROUBLE.read_text(encoding="utf-8")
    assert "mark superseded tasks `Withdrawn` with a `- **Withdrawn:** <reason>` line" in text
    assert ("mark invalidated tasks `Withdrawn` in the summary table with a "
            "`- **Withdrawn:** <reason>` line, tick their task headings") in text
    assert "`Skipped`" not in text.split("## Completion gate")[0]


def test_troubleshooting_gate_section_lists_blocked_closing_and_not_shipped():
    sec = _section(_TROUBLE, "## Completion gate is slow")
    for needle in ("`tasks.md blocked task listed`", "is not shipped until each blocked task is `Done` or `Withdrawn`",
                   "`- **Withdrawn:** handed on to F7, which owns the GPU runner`",
                   "plain `--approve tasks`, not `--approve tasks --task-tick`"):
        assert needle in sec, needle
    assert "\n## " not in sec[3:]


def test_troubleshooting_gate_section_states_class_blind_match_and_withdrawn_delegation():
    sec = _section(_TROUBLE, "## Completion gate is slow")
    assert "matches a node-id's test name only" in sec and "never checks the class or the file" in sec
    assert "a test delegated by cross-reference to a withdrawn task is not existence-checked" in sec


def test_troubleshooting_states_atx_only_commented_q_line_and_hash_downgrade():
    sec = _section(_TROUBLE, "## Validator shows warnings but no failures")
    assert "`--heading-diff` counts ATX headings only, so a dropped Setext heading" in sec
    assert _Q_LINE_SENTENCE in sec
    assert "any recorded hash counts as approval, matching or not, so that downgrade is not an integrity signal" in sec


def test_troubleshooting_states_nested_fence_limit_and_double_backtick_quote():
    sec = _section(_TROUBLE, "## Validator shows warnings but no failures")
    assert "A fence nested four or more spaces under a list item is not masked" in sec
    assert _QUOTE_SENTENCE in sec


def test_blueprint_troubleshooting_states_commented_q_line_gates():
    sec = _section(_BP_TROUBLE, "## Validator shows warnings but no failures")
    assert _Q_LINE_SENTENCE in sec
    assert "integrity signal" not in sec and "approved" not in sec.lower().replace("approval", "")


def test_blueprint_troubleshooting_carries_double_backtick_example():
    assert _QUOTE_SENTENCE in _section(_BP_TROUBLE, "## Validator shows warnings but no failures")


# ===========================================================================
# T34 — end-to-end template draft and FAIL-detail sweep (Success Criteria 2–3)
# ===========================================================================

def _draft_from_template() -> str:
    """A tasks.md drafted from tasks-template-python.md's body: T1 the
    heading-form CFC enforcement task, T2 owner-directed, T3 withdrawn and T4
    blocked; placeholders kept, the open question answered and the panel run."""
    body = _TASKS_TEMPLATES[0].read_text(encoding="utf-8").split("\n---\n", 1)[1]
    body = body.replace("### - [ ] T1: [Short description]", "### - [ ] T1: [Short description] [CFC-1]", 1)
    i = body.index("### - [ ] T2:")
    body = body[:i] + body[i:].replace("- **Requirement:** R1",
                                       "- **Requirement:** owner-directed (owner decision 2026-11-20)", 1)
    body = body.replace("| T2 | [Short description] | R1 |", "| T2 | [Short description] | owner-directed (owner decision 2026-11-20) |", 1)
    body = body.replace("| T3 | [Short description] | R2 | T1 | Yes (with T2) | Not Started |",
                        "| T3 | [Short description] | R2 | T1 | Yes (with T2) | Withdrawn |", 1)
    body = body.replace("| T4 | [Short description] | R2 | T2, T3 | No | Not Started |",
                        "| T4 | [Short description] | R2 | T2, T3 | No | Blocked (environment) |", 1)
    body = body.replace("### - [ ] T3:", "### - [x] T3:", 1)
    i = body.index("### - [x] T3:")
    j = body.index("\n- **Requirement:**", i)
    body = body[:j] + "\n- **Withdrawn:** superseded by T7 after the design change" + body[j:]
    i = body.index("### - [ ] T4:")
    j = body.index("\n- **Requirement:**", i)
    body = body[:j] + "\n" + vs.BLOCKED_EXAMPLE + body[j:]
    body = body.replace("- [ ] Q1: [Task breakdown or ordering question]\n  - **Resolution:** [To be filled when answered]\n",
                        "None.\n", 1)
    body = body.replace("|------|------|-------|-------------|-----------|----------|--------|-------|\n",
                        "|------|------|-------|-------------|-----------|----------|--------|-------|\n"
                        "| 1 | 2026-12-05 | 0 | 0 | 0 | 0 | 0 | clean |\n", 1)
    return body.lstrip("\n")


def test_template_drafted_tasks_md_with_new_forms_has_no_fail(tmp_path):
    d = h.cfc_fixture(tmp_path)
    doc = _draft_from_template()
    h.write_tasks(d, doc)
    rc, out = h.run_validate(d)
    assert _fails(out) == [], out
    assert rc == 0, out
    assert f"[PASS] {_ENF}" in out and f"[PASS] {_WD_LIST} — T3" in out and f"[PASS] {_BLOCKED}" in out


_DETAIL_CASES = {
    # check name: (builder of a tasks.md that fails it, substrings the detail must hold)
    "tasks.md every task has **Files:**": (
        lambda: _doc_with_rewrites([_embellish(h.default_task(1), "Files", "**Files (new):**")]),
        ("T1", "**Files:** must appear exactly as written")),
    _AC_CHECK: (
        lambda: _doc_with_rewrites([_embellish(h.default_task(1), "Acceptance Criteria", "**Acceptance Criteria (draft):**")]),
        ("T1", "**Acceptance Criteria:** must appear exactly as written")),
    _REQ_CHECK: (
        lambda: h.tasks_md([h.default_task(1, req="n/a")]),
        ("T1", "R-list (R1, R3)", "owner-directed (<reference>)")),
    _WD_REASON: (
        lambda: h.tasks_md([h.default_task(1), _bare_withdrawn(2, reason=None)]),
        ("T2", "- **Withdrawn:** superseded by T7 after the design change")),
    _BLOCKED: (
        lambda: h.tasks_md([_st(1, "Blocked (environment)", extra=[])]),
        ("T1", "missing: owner, re-evaluate when, capability tested", _BLOCKED_LINE)),
    _DEPS: (
        lambda: h.tasks_md([h.default_task(1, deps="None (first task)")],
                           summary=_row("T1", deps="None")),
        ("T1", "None (first task)", "use None or task identifiers separated by commas")),
    _AGREE: (
        lambda: h.tasks_md([h.default_task(1)], summary=_row("T1") + "\n" + _row("T2")),
        ("T2", "present in the summary table only")),
    _DEFERRED: (
        lambda: h.tasks_md().replace("### Sealed dispositions\n", "### Deferred dispositions\n\n### Sealed dispositions\n", 1),
        ("must not contain a '### Deferred dispositions' sub-section", "Addressed, Sealed, Accepted as risk")),
    _ENF: (
        lambda: h.tasks_md([dict(h.default_task(1), description="Enforce [CFC-1].")]),
        ("CFC-1", "### - [ ] T<k>: … [CFC-1]", "checkbox bullet in its detail block")),
    "tasks.md handed-on question names a destination": (
        lambda: h.tasks_md().replace("## Open Questions\n\nNone.\n",
                                     "## Open Questions\n\n- [>] Q4: Which port? — handed on to later\n", 1),
        ("Q4", "F<n> or an artifact filename", "- [>] Q2: Which cache backend? — handed on to design.md")),
}


@pytest.mark.parametrize("name", sorted(_DETAIL_CASES))
def test_every_new_fail_detail_names_item_and_accepted_form(tmp_path, name):
    build, needles = _DETAIL_CASES[name]
    d = h.cfc_fixture(tmp_path)
    h.write_tasks(d, build())
    res = vs.validate_tasks(d, language="python")
    fails = [c[2] for c in res.checks if c[0] == name and str(getattr(c[1], "value", c[1])) == "FAIL"]
    assert fails, (name, [c[0] for c in res.checks])
    for needle in needles:
        assert needle in fails[0], (name, needle, fails[0])
