"""Contract test for the shared `cfc_parser.py` module.

Verifies that producer (`validate_blueprint.py`) and consumer (`validate_spec.py`)
parse the same `## Cross-Feature Contracts` section identically — both extract
the same CFC numbers, the same Participating-features lists, and the same
Enforcement owners. This test exists to catch drift between the two callers
if either ever reaches into the shared module's internals or builds parallel
parsers despite the shared layer.

Per architect A1 / code-quality P1 finding from the post-implementation code
review (decision C).
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path


_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_producer():
    scripts = _REPO_ROOT / "telescoping-sdd" / "skills" / "project-blueprint" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    if "validate_blueprint" in sys.modules:
        return importlib.reload(sys.modules["validate_blueprint"])
    return importlib.import_module("validate_blueprint")


def _load_consumer():
    scripts = _REPO_ROOT / "telescoping-sdd" / "skills" / "spec-driven-dev" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    if "validate_spec" in sys.modules:
        return importlib.reload(sys.modules["validate_spec"])
    return importlib.import_module("validate_spec")


CANONICAL_FIXTURE = """# Plan

## Feature Breakdown

### F1: First
### F2: Second
### F11: Eleven
### F36: Owner

## Cross-Feature Contracts

### CFC-1: Lock order across features

- **Participating features:** F1, F2, F11
- **Contract:** Locks must be acquired in canonical order A->B->C->D. F1 ships in M5 while F11 ships in M8, so this can't be a single-feature concern.
- **Per-feature AC:** WHEN this feature acquires database locks, THEN they acquire in canonical order A->B->C->D.
- **Enforcement:** F36 owns the ArchUnit rule LockOrderCheck.

### CFC-2: Single-writer for audit log

- **Participating features:** F1, F2
- **Contract:** All writes to the audit log must route through OperatorAuditLogWriter.
- **Per-feature AC:** WHEN this feature writes audit entries, THEN it goes through OperatorAuditLogWriter.
- **Enforcement:** F36 owns the ArchUnit rule NoDirectAuditLogWrite.

## Panel Review
"""


def test_producer_and_consumer_parse_identical_cfc_numbers():
    """Both sides see the same set of CFC numbers."""
    vb = _load_producer()
    vs = _load_consumer()

    producer_section = vb.extract_cfc_section(CANONICAL_FIXTURE)
    assert producer_section is not None
    producer_entries = vb.parse_cfc_entries(producer_section[2])
    producer_numbers = sorted(e.number for e in producer_entries)

    consumer_entries = vs._parse_cfc_section(CANONICAL_FIXTURE)
    consumer_numbers = sorted(e["number"] for e in consumer_entries)

    assert producer_numbers == consumer_numbers == [1, 2]


def test_producer_and_consumer_parse_identical_participating_features():
    """Both sides extract the same Participating-features list per CFC."""
    vb = _load_producer()
    vs = _load_consumer()

    producer_section = vb.extract_cfc_section(CANONICAL_FIXTURE)
    producer_by_n = {
        e.number: sorted(e.participating_features())
        for e in vb.parse_cfc_entries(producer_section[2])
    }
    consumer_by_n = {
        e["number"]: sorted(e["participating"])
        for e in vs._parse_cfc_section(CANONICAL_FIXTURE)
    }
    assert producer_by_n == consumer_by_n
    assert producer_by_n[1] == [1, 2, 11]
    assert producer_by_n[2] == [1, 2]


def test_producer_and_consumer_parse_identical_enforcement_owners():
    """Both sides extract the same Enforcement-owner feature IDs per CFC."""
    vb = _load_producer()
    vs = _load_consumer()

    producer_section = vb.extract_cfc_section(CANONICAL_FIXTURE)
    producer_by_n = {
        e.number: sorted(e.enforcement_owners())
        for e in vb.parse_cfc_entries(producer_section[2])
    }
    consumer_by_n = {
        e["number"]: sorted(e["enforcement_owners"])
        for e in vs._parse_cfc_section(CANONICAL_FIXTURE)
    }
    assert producer_by_n == consumer_by_n
    assert producer_by_n[1] == [36]
    assert producer_by_n[2] == [36]


def test_producer_and_consumer_agree_on_absent_section():
    """A PLAN with no Cross-Feature Contracts section yields empty results from both sides."""
    vb = _load_producer()
    vs = _load_consumer()

    plan_no_cfc = "# Plan\n\n## Feature Breakdown\n\n### F1: T\n\n## Panel Review\n"
    assert vb.extract_cfc_section(plan_no_cfc) is None
    assert vs._parse_cfc_section(plan_no_cfc) == []


def test_producer_and_consumer_share_cfc_tag_extraction():
    """Both sides agree on which [CFC-N] tags appear on a THEN line, including multi-tag."""
    vb = _load_producer()
    vs = _load_consumer()

    spec_block = (
        "**Acceptance Criteria:**\n\n"
        "- GIVEN setup\n"
        "  WHEN action\n"
        "  THEN result [CFC-1] [CFC-3]\n"
    )
    producer_tags = sorted(vb.spec_then_line_cfc_tags(spec_block))
    consumer_tags = sorted(vs._spec_then_line_cfc_tags(spec_block))
    assert producer_tags == consumer_tags == [1, 3]


# ---------------------------------------------------------------------------
# Edge-case parity — added per the light-touch verification pass.
# Each fixture asserts producer and consumer agree on parse output for a
# specific edge case the canonical happy-path fixtures don't exercise. If
# either side drifts, one of these fails before silent divergence ships.
# ---------------------------------------------------------------------------


def _producer_numbers(vb, plan: str) -> list[int]:
    section = vb.extract_cfc_section(plan)
    if section is None:
        return []
    return sorted(e.number for e in vb.parse_cfc_entries(section[2]))


def _consumer_numbers(vs, plan: str) -> list[int]:
    return sorted(e["number"] for e in vs._parse_cfc_section(plan))


def test_edge_case_leading_zero_cfc_number_rejected_by_both_sides():
    """`### CFC-007` is not a valid CFC header (per CFC_ENTRY_NUMBER_FORMAT, P3-12)."""
    vb = _load_producer()
    vs = _load_consumer()

    plan = (
        "# Plan\n\n## Cross-Feature Contracts\n\n"
        "### CFC-007: Bad number\n\n"
        "- **Participating features:** F1, F2\n"
        "- **Contract:** x\n"
        "- **Per-feature AC:** y\n"
        "- **Enforcement:** F3 owns z\n"
    )
    assert _producer_numbers(vb, plan) == _consumer_numbers(vs, plan) == []


def test_edge_case_near_miss_header_skipped_by_both_sides():
    """A lowercase / mistyped `## cross-feature contracts` is not the CFC section."""
    vb = _load_producer()
    vs = _load_consumer()

    plan = (
        "# Plan\n\n## cross-feature contracts\n\n"
        "### CFC-1: Should be invisible\n\n"
        "- **Participating features:** F1\n"
        "- **Contract:** x\n"
        "- **Per-feature AC:** y\n"
        "- **Enforcement:** F2 owns z\n"
    )
    assert _producer_numbers(vb, plan) == _consumer_numbers(vs, plan) == []


def test_edge_case_fenced_code_block_then_line_does_not_bind():
    """A `THEN ... [CFC-N]` line inside a triple-backtick fence is illustrative, not a binding."""
    vb = _load_producer()
    vs = _load_consumer()

    spec_block = (
        "**Example (do not enforce):**\n\n"
        "```\n"
        "GIVEN x\n"
        "WHEN y\n"
        "THEN result [CFC-99]\n"
        "```\n"
    )
    producer_tags = sorted(vb.spec_then_line_cfc_tags(spec_block))
    consumer_tags = sorted(vs._spec_then_line_cfc_tags(spec_block))
    assert producer_tags == consumer_tags == []


def test_edge_case_nbsp_in_participating_features_parses_identically_on_both_sides():
    """NBSP in the Participating-features value parses to the same feature list on both sides.

    Python's `\\s` matches NBSP, so the strict value pattern accepts
    `F1,<NBSP>F2` and both sides parse it identically. The hash normalization
    layer separately preserves NBSP as distinct so cosmetic-edit drift still
    surfaces in content hashing. The *contract* this test pins is that both
    sides agree on whatever parsing outcome the implementation chooses.
    """
    vb = _load_producer()
    vs = _load_consumer()

    nbsp = " "
    plan = (
        "# Plan\n\n## Cross-Feature Contracts\n\n"
        "### CFC-1: NBSP edge\n\n"
        f"- **Participating features:** F1,{nbsp}F2\n"
        "- **Contract:** x\n"
        "- **Per-feature AC:** y\n"
        "- **Enforcement:** F3 owns z\n"
    )
    section = vb.extract_cfc_section(plan)
    assert section is not None
    producer_entry = vb.parse_cfc_entries(section[2])[0]
    consumer_entry = vs._parse_cfc_section(plan)[0]
    assert (
        producer_entry.participating_features() == consumer_entry["participating"]
    )


def test_edge_case_multi_digit_cfc_no_substring_collision():
    """`[CFC-100]` on a THEN line does not match against CFC-1 or CFC-10 (M2 prefix collision)."""
    vb = _load_producer()
    vs = _load_consumer()

    spec_block = (
        "**Acceptance Criteria:**\n\n"
        "- GIVEN setup\n"
        "  WHEN action\n"
        "  THEN result [CFC-100]\n"
    )
    producer_tags = sorted(vb.spec_then_line_cfc_tags(spec_block))
    consumer_tags = sorted(vs._spec_then_line_cfc_tags(spec_block))
    assert producer_tags == consumer_tags == [100]
    assert 1 not in producer_tags and 10 not in producer_tags


def test_edge_case_missing_per_feature_ac_field_still_parses_cfc():
    """A CFC entry missing the `**Per-feature AC:**` field is still parsed as CFC-N — field absence is a separate diagnostic, not a parse failure."""
    vb = _load_producer()
    vs = _load_consumer()

    plan = (
        "# Plan\n\n## Cross-Feature Contracts\n\n"
        "### CFC-5: Missing AC field\n\n"
        "- **Participating features:** F1, F2\n"
        "- **Contract:** x\n"
        "- **Enforcement:** F3 owns z\n"
    )
    assert _producer_numbers(vb, plan) == _consumer_numbers(vs, plan) == [5]


# ---------------------------------------------------------------------------
# Seam-grammar single-ownership (audit R2.3). The PLAN-feature-identifier line
# and the tasks-checkbox [CFC-N] grammar used to be compiled separately in each
# validator with no symmetry test. They now live in cfc_parser; these assert
# both validators reference the SAME object, so they cannot drift.
# ---------------------------------------------------------------------------


def _cfc_parser():
    scripts = _REPO_ROOT / "telescoping-sdd" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    return importlib.import_module("cfc_parser")


def test_seam_grammars_are_the_shared_objects():
    vb = _load_producer()
    vs = _load_consumer()
    cp = _cfc_parser()
    # Identity (is), not just equality — both validators alias the one source.
    assert vb.PLAN_FEATURE_ID_LINE is cp.PLAN_FEATURE_ID_PATTERN
    assert vs.PLAN_FEATURE_ID_LINE_RE is cp.PLAN_FEATURE_ID_PATTERN
    # Set 4 AD2: the tasks-side seam is the task-line reader, pinned by identity.
    assert vs.find_cfc_tag_occurrences is cp.find_cfc_tag_occurrences
    assert vb.task_line_cfc_tags is cp.task_line_cfc_tags
    assert not hasattr(cp, "TASKS_CHECKBOX_CFC_PATTERN")


def test_feature_breakdown_resolution_is_scoped_and_shared():
    cp = _cfc_parser()
    plan = (
        "# Plan\n\n## Feature Breakdown\n\n"
        "### F1: alpha\n\nx\n\n### F2: beta\n\nx\n\n"
        "## Open Questions\n\n### F9: NOT a feature (outside Feature Breakdown)\n"
    )
    # Only the two headings inside ## Feature Breakdown count; F9 is excluded.
    assert cp.feature_breakdown_numbers(plan) == [1, 2]


def test_producer_and_consumer_resolve_features_through_same_helper(monkeypatch):
    # Both validators import feature_breakdown_numbers from cfc_parser; patching
    # the source is observed by both, proving neither kept a private copy.
    vb = _load_producer()
    vs = _load_consumer()
    cp = _cfc_parser()
    assert vb.feature_breakdown_numbers is cp.feature_breakdown_numbers
    assert vs.feature_breakdown_numbers is cp.feature_breakdown_numbers


def test_validator_helpers_are_hoisted_to_blueprint_common():
    """check_approval, _resolve_marker_root_and_key, and
    check_previous_phase_approved were byte-identical copies in both validators;
    post-R2.1 both reference the single blueprint_common implementation."""
    vb = _load_producer()
    vs = _load_consumer()
    scripts = _REPO_ROOT / "telescoping-sdd" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    bc = importlib.import_module("blueprint_common")
    for name in (
        "check_approval",
        "_resolve_marker_root_and_key",
        "check_previous_phase_approved",
    ):
        assert getattr(vb, name) is getattr(bc, name), name
        assert getattr(vs, name) is getattr(bc, name), name


# ===========================================================================
# Set 4 T2 — mask_code (I1) and the shared fence and span patterns (AD1)
# ===========================================================================

import itertools  # noqa: E402

import pytest  # noqa: E402

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))
import _regex_test_helpers as rth  # noqa: E402


def _cp():
    scripts = _REPO_ROOT / "telescoping-sdd" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    return importlib.import_module("cfc_parser")


_SPECS_ABSENT_REASON = "author-side specs/ artifacts are gitignored, absent in a clean checkout (CI)"

_FLAG_COMBOS = [
    dict(spans=s, html_comments=c, mask_unclosed=u)
    for s, c, u in itertools.product((True, False), repeat=3)
]


def _visible(text: str, masked: str) -> str:
    """The characters `mask_code` left in place, as a string with blanks
    collapsed (for readable assertions)."""
    return "".join(ch for ch, m in zip(text, masked) if ch == m)


def _blanked_positions(text: str, masked: str) -> set:
    return {i for i, (a, b) in enumerate(zip(text, masked)) if a != b}


_MIXED = (
    "intro `span` text\n"
    "```python\ncode <!-- x -->\n```\n"
    "<!-- a\ncomment `x` -->\n"
    "~~~\ntilde\n~~~\n"
    "tail ``two`` end\n"
)


@pytest.mark.parametrize("flags", _FLAG_COMBOS, ids=lambda f: "-".join(f"{k}={v}" for k, v in f.items()))
def test_mask_code_preserves_length_and_line_count(flags):
    cp = _cp()
    for text in (_MIXED, _MIXED + "```\nunclosed\n", _MIXED + "<!-- open\n", ""):
        out = cp.mask_code(text, **flags)
        assert len(out) == len(text)
        assert out.count("\n") == text.count("\n")
        for i in _blanked_positions(text, out):
            assert text[i] != "\n" and out[i] == " "


@pytest.mark.parametrize("fence", ["```", "~~~", "`````", "~~~~~"])
def test_mask_code_masks_closed_backtick_and_tilde_fences(fence):
    cp = _cp()
    text = f"before\n{fence}\nsecret\n{fence}\nafter\n"
    out = cp.mask_code(text)
    assert "secret" not in out and fence not in out
    assert "before" in out and "after" in out


def test_mask_code_longer_closing_fence_closes():
    cp = _cp()
    out = cp.mask_code("```\nsecret\n`````\nafter\n")
    assert "secret" not in out and "after" in out
    # A shorter closer does not close; a different character does not close.
    out = cp.mask_code("`````\nsecret\n```\n~~~~~\nafter\n")
    assert "after" not in out


def test_mask_code_unclosed_fence_masks_to_end_by_default():
    cp = _cp()
    out = cp.mask_code("head\n```\nsecret\nmore\n")
    assert "head" in out and "secret" not in out and "more" not in out


def test_mask_code_unclosed_fence_masks_nothing_when_fail_safe():
    cp = _cp()
    text = "head\n```\nsecret `s` more\n"
    out = cp.mask_code(text, mask_unclosed=False)
    assert "secret" in out and "more" in out
    assert "`s`" not in out  # the scan resumed: the later span is still masked


def test_mask_code_unclosed_comment_masks_nothing_when_fail_safe():
    cp = _cp()
    text = "head <!-- never closed\nlater `s` text\n"
    assert "later" not in cp.mask_code(text, html_comments=True)
    out = cp.mask_code(text, html_comments=True, mask_unclosed=False)
    assert "never closed" in out and "later" in out and "`s`" not in out


def test_mask_code_html_comments_masked_only_when_enabled():
    cp = _cp()
    text = "a <!-- hidden --> b\n"
    assert "hidden" in cp.mask_code(text)
    out = cp.mask_code(text, html_comments=True)
    assert "hidden" not in out and "a " in out and " b" in out


def test_mask_code_inline_span_masked_per_line():
    cp = _cp()
    text = "x `one` y ``two ` three`` z\nopen ` here\nthen ` closes\n"
    out = cp.mask_code(text)
    assert "one" not in out and "three" not in out
    assert "x " in out and " z" in out
    # A span never crosses a line: both lone backticks stay.
    assert "open ` here" in out and "then ` closes" in out
    assert "one" in cp.mask_code(text, spans=False)


def test_mask_code_unclosed_backtick_masks_nothing():
    cp = _cp()
    text = "a ` b `` c\n"
    assert cp.mask_code(text) == text


def test_mask_code_spans_false_still_blocks_backticked_comment_opener():
    cp = _cp()
    text = "x `<!--` y\nz -->\n"
    out = cp.mask_code(text, spans=False, html_comments=True)
    assert out == text  # the span is recognised, so nothing opens a comment


@pytest.mark.parametrize("text,flags,must_stay", [
    # A `<!--` and a backtick inside a fence are fence text.
    ("```\n<!-- x `y\n```\nafter --> `z`\n", dict(html_comments=True), "after -->"),
    # A backtick and a fence marker inside a comment are comment text.
    ("<!-- `a\n```\n-->\nafter\n", dict(html_comments=True), "after"),
    # A backticked `<!--` opens nothing, spans masked or not.
    ("x `<!--` y\nafter -->\n", dict(html_comments=True, spans=True), "after -->"),
    ("x `<!--` y\nafter -->\n", dict(html_comments=True, spans=False), "after -->"),
])
def test_mask_code_first_construct_to_open_wins(text, flags, must_stay):
    cp = _cp()
    out = cp.mask_code(text, **flags)
    assert must_stay in out, repr(out)


@pytest.mark.parametrize("indent,is_fence", [("", True), ("   ", True), ("    ", False), ("\t", False)])
def test_mask_code_fence_opener_indent_rule(indent, is_fence):
    cp = _cp()
    text = f"{indent}```\nsecret\n{indent}```\n"
    out = cp.mask_code(text)
    assert ("secret" not in out) is is_fence


def test_mask_code_list_nested_fence_is_not_masked():
    cp = _cp()
    text = "- item\n\n    ```\n    nested\n    ```\n"
    assert "nested" in cp.mask_code(text)


def test_mask_code_closer_with_trailing_text_is_not_a_closer():
    cp = _cp()
    out = cp.mask_code("```\nsecret\n``` trailing\nafter\n")
    assert "after" not in out  # still open: masked to end
    out = cp.mask_code("```\nsecret\n```   \nafter\n")
    assert "after" in out  # trailing whitespace is allowed


def test_mask_code_backtick_info_string_with_backtick_is_not_an_opener():
    cp = _cp()
    text = "```foo`bar\nlater text\n"
    out = cp.mask_code(text)
    assert "later text" in out and "```foo`bar" in out


def test_mask_code_tilde_info_string_with_backtick_is_an_opener():
    cp = _cp()
    out = cp.mask_code("~~~foo`bar\nsecret\n~~~\nafter\n")
    assert "secret" not in out and "after" in out


def test_mask_code_crlf_fence_opener_and_closer():
    cp = _cp()
    text = "a\r\n```\r\nsecret\r\n```\r\nafter\r\n"
    out = cp.mask_code(text)
    assert "secret" not in out and "after" in out
    assert len(out) == len(text) and out.count("\n") == text.count("\n")
    assert out.splitlines() and len(out.splitlines()) == len(text.splitlines())


_SPAN_ROWS = [
    "plain text",
    "a `b` c",
    "a ``b`` c `d`",
    "a ``b ` c`` d",
    "a ``` b ``` c",
    "x `a`` b` y",
    "`` ` ``",
    "lone ` tick",
    "a `b` ``c` d",
    "``` `` ` `` ```",
    "````a``` b````",
]


@pytest.mark.parametrize("line", _SPAN_ROWS)
def test_mask_code_span_scan_parity_with_code_span_pattern(line):
    cp = _cp()
    out = cp.mask_code(line, html_comments=False)
    by_pattern = set()
    for m in cp.CODE_SPAN_PATTERN.finditer(line):
        by_pattern.update(range(m.start(), m.end()))
    blanked = _blanked_positions(line, out) | {
        i for i, ch in enumerate(line) if ch == " " and i in by_pattern
    }
    assert {i for i in blanked if line[i] != " "} == {i for i in by_pattern if line[i] != " "}


def test_mask_code_span_scan_linear_on_pathological_line():
    cp = _cp()

    def make(n: int) -> str:
        out, k, size = [], 1, 0
        while size < n:
            out.append("`" * k + "x")
            size += k + 1
            k += 1
        return "".join(out)
    rth.assert_scales_linearly(lambda s: cp.mask_code(s), make)


def test_mask_code_many_unclosed_comment_openers_linear():
    cp = _cp()

    def make(n: int) -> str:
        return ("a <!-- b\n" * (n // 9 + 1))[:n]
    text = make(1000)
    out = cp.mask_code(text, html_comments=True, mask_unclosed=False)
    assert out == text
    rth.assert_scales_linearly(
        lambda s: cp.mask_code(s, html_comments=True, mask_unclosed=False), make)


@pytest.mark.parametrize("char", ["`", "~"])
@pytest.mark.parametrize("shape", ["equal", "decreasing"])
def test_mask_code_many_unclosed_fence_openers_linear(char, shape):
    cp = _cp()

    def make(n: int) -> str:
        if shape == "equal":
            return (char * 3 + "py\ntext\n") * (n // 11 + 1)
        lines, total, k = [], 0, 3
        while total < n:
            k += 1
            total += k + 6
        # strictly decreasing opener lengths from k down to 3
        for length in range(k, 2, -1):
            lines.append(char * length + "\ntext\n")
        return "".join(lines)
    text = make(2000)
    assert cp.mask_code(text, mask_unclosed=False) == text
    rth.assert_scales_linearly(lambda s: cp.mask_code(s, mask_unclosed=False), make)


def _repo_markdown(kind: str) -> list:
    root = _REPO_ROOT
    if kind == "templates":
        return sorted((root / "telescoping-sdd" / "skills").glob("*/references/*.md"))
    return sorted((root / "specs").glob("**/*.md"))


@pytest.mark.parametrize("kind", ["templates", "specs"])
def test_mask_code_invariants_over_repo_markdown(kind):
    cp = _cp()
    if kind == "specs" and not (_REPO_ROOT / "specs").is_dir():
        pytest.skip(_SPECS_ABSENT_REASON)
    files = _repo_markdown(kind)
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        for flags in _FLAG_COMBOS:
            out = cp.mask_code(text, **flags)
            assert len(out) == len(text), (path, flags)
            assert out.count("\n") == text.count("\n"), (path, flags)


def test_validate_spec_fence_and_span_regexes_are_shared_objects():
    vs = _load_consumer()
    cp = _cp()
    assert vs._FENCE_OPEN_RE is cp.FENCE_OPEN_PATTERN
    assert vs._CODE_SPAN_RE is cp.CODE_SPAN_PATTERN


# ===========================================================================
# Set 4 T4 — task-line grammar and [CFC-N] occurrence readers (I2–I5, AD2)
# ===========================================================================

_HEADED = (
    "# Tasks\n\n"
    "## Summary\n\n| Task | Status |\n|---|---|\n| T1 | Done |\n\n"
    "- [ ] stray bullet before any task [CFC-9]\n\n"
    "## Phase 1\n\n"
    "### - [x] T1: First [CFC-2] [CFC-1]\n\n"
    "- **Files:** x\n"
    "- [ ] sub-step one [CFC-3]\n"
    "    - [X] nested sub-step\n"
    "* [ ] star item\n"
    "+ [ ] plus item\n\n"
    "### T2: Second, no box\n\n"
    "- [ ] T2 bullet\n\n"
    "## Open Questions\n\n"
    "- [ ] Q1: after a section heading [CFC-4]\n"
)


def test_iter_task_headings_with_and_without_checkbox():
    cp = _cp()
    text = "### - [ ] T1: a\n### - [x] T2: b\n### - [X] T3: c\n### T4: d\n### Notes\n"
    hs = cp.iter_task_headings(text)
    assert [(h.task_id, h.checked, h.kind, h.lineno) for h in hs] == [
        ("T1", False, "heading", 1), ("T2", True, "heading", 2),
        ("T3", True, "heading", 3), ("T4", None, "heading", 4),
    ]


def test_iter_task_headings_skips_fenced_and_commented_headings():
    cp = _cp()
    text = ("### - [ ] T1: real\n```\n### - [ ] T2: fenced\n```\n"
            "<!--\n### - [ ] T3: commented\n-->\n### - [ ] T4: real too\n")
    assert [h.task_id for h in cp.iter_task_headings(text)] == ["T1", "T4"]


@pytest.mark.parametrize("opener", ["```\n", "<!--\n"])
def test_iter_task_headings_fail_safe_after_unclosed_fence_or_comment(opener):
    cp = _cp()
    text = "### - [x] T1: a\n" + opener + "### - [ ] T2: after the stray opener\n"
    assert [h.task_id for h in cp.iter_task_headings(text)] == ["T1", "T2"]


def test_task_heading_pattern_does_not_span_lines():
    cp = _cp()
    assert cp.iter_task_headings("###\nT3: not a heading\n") == []
    assert cp.TASK_HEADING_PATTERN.search("###\nT3: x") is None
    # Any run of spaces or tabs after the box is accepted.
    assert [h.task_id for h in cp.iter_task_headings("###\t- [ ]\t\tT5: tabbed\n")] == ["T5"]


def test_iter_task_lines_heading_mode_reads_detail_block_bullets():
    cp = _cp()
    lines = cp.iter_task_lines(_HEADED)
    got = [(t.kind, t.task_id, t.checked) for t in lines]
    assert got == [
        ("heading", "T1", True),
        ("bullet", "T1", False),
        ("bullet", "T1", True),
        ("heading", "T2", None),
        ("bullet", "T2", False),
    ]
    # The stray bullet before any task heading is not a task line.
    assert all("stray" not in t.text for t in lines)


def test_iter_task_lines_heading_mode_stops_at_section_heading():
    cp = _cp()
    assert all("Q1" not in t.text for t in cp.iter_task_lines(_HEADED))


def test_section_heading_inside_fence_or_comment_ends_nothing():
    cp = _cp()
    text = ("### - [ ] T1: a\n```\n## Not a section\n```\n- [ ] still T1\n"
            "<!--\n## Also not\n-->\n- [x] still T1 too\n")
    bullets = [t for t in cp.iter_task_lines(text) if t.kind == "bullet"]
    assert [(b.task_id, b.checked) for b in bullets] == [("T1", False), ("T1", True)]


def test_iter_task_lines_bullet_mode_excludes_named_sections():
    cp = _cp()
    text = (
        "# Tasks\n\n- [ ] first task\n  - [x] nested task\n\n"
        "## Open Questions\n\n- [ ] Q1: open\n\n"
        "## Success Criteria\n\n- [ ] it works\n\n"
        "## Panel Review\n\n- [ ] panel\n\n"
        "## Approval\n\n- [x] Approved\n\n"
        "## Later\n\n- [x] later task\n"
    )
    lines = cp.iter_task_lines(text)
    assert [(t.kind, t.task_id, t.checked) for t in lines] == [
        ("bullet", None, False), ("bullet", None, True), ("bullet", None, True),
    ]
    assert "later task" in lines[-1].text


def test_iter_task_lines_star_and_plus_items_are_not_bullets():
    cp = _cp()
    assert cp.iter_task_lines("* [ ] star\n+ [x] plus\n") == []
    assert cp.CHECKBOX_BULLET_PATTERN.match("* [ ] star") is None


def test_find_cfc_tag_occurrences_reads_every_tag_on_a_line():
    cp = _cp()
    occ = [o for o in cp.find_cfc_tag_occurrences(_HEADED) if o.lineno == 13]
    assert [(o.number, o.on_task_line, o.task_id) for o in occ] == [(2, True, "T1"), (1, True, "T1")]
    assert occ[0].line == "### - [x] T1: First [CFC-2] [CFC-1]"


def test_find_cfc_tag_occurrences_excludes_code_comments_and_panel_review():
    cp = _cp()
    text = (
        "### - [ ] T1: real [CFC-1]\n"
        "```\n- [ ] fenced [CFC-2]\n```\n"
        "- [ ] span `[CFC-3]` here\n"
        "<!-- [CFC-4] -->\n"
        "## Panel Review\n\n| [CFC-5] |\n"
    )
    assert [o.number for o in cp.find_cfc_tag_occurrences(text)] == [1]


def test_find_cfc_tag_occurrences_records_task_id():
    cp = _cp()
    occ = cp.find_cfc_tag_occurrences(_HEADED)
    by_num = {o.number: o for o in occ}
    assert by_num[3].task_id == "T1" and by_num[3].on_task_line
    assert by_num[9].task_id is None and not by_num[9].on_task_line  # stray, before tasks
    assert by_num[4].task_id is None and not by_num[4].on_task_line  # Open Questions
    # Bullet-form tasks carry no task id.
    bullet = cp.find_cfc_tag_occurrences("- [ ] a task [CFC-7]\n")
    assert [(o.number, o.on_task_line, o.task_id) for o in bullet] == [(7, True, None)]


def test_find_cfc_tag_occurrences_fail_safe_after_unclosed_fence():
    cp = _cp()
    text = "### - [ ] T1: a\n```\n### - [ ] T2: enforce [CFC-1]\n"
    occ = cp.find_cfc_tag_occurrences(text)
    assert [(o.number, o.on_task_line, o.task_id) for o in occ] == [(1, True, "T2")]


def test_cfc_tag_with_over_cap_digit_run_is_prose():
    cp = _cp()
    assert cp.MAX_ID_DIGITS == 9
    for digits in ("1" * 10, "7" * 5000):
        text = f"### - [ ] T1: x [CFC-{digits}]\n"
        assert cp.find_cfc_tag_occurrences(text) == []
        assert cp.task_line_cfc_tags(text) == []
    assert [o.number for o in cp.find_cfc_tag_occurrences("### T1: x [CFC-123456789]\n")] == [123456789]


def test_task_line_cfc_tags_returns_on_task_line_numbers():
    cp = _cp()
    assert cp.task_line_cfc_tags(_HEADED) == [2, 1, 3]
