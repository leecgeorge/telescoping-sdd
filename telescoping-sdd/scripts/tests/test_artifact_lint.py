"""Tests for the shared artifact lint module (Set 14: R5 altitude, R8 SHA)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import artifact_lint  # noqa: E402
from artifact_lint import (  # noqa: E402
    ALTITUDE_KINDS,
    SKIP_SECTIONS,
    build_view,
    code_span_ranges,
)
from cfc_parser import mask_code  # noqa: E402


def _ranges(line: str):
    return code_span_ranges(
        mask_code(line, spans=False, mask_unclosed=False),
        mask_code(line, spans=True, mask_unclosed=False),
    )


# ---------------------------------------------------------------------------
# code_span_ranges (I10)
# ---------------------------------------------------------------------------

_SPAN_CASES = {
    "adjacent": "a `x` `y` b",
    "interior": "a ` x y ` b",
    "shorter-inner": "a ``p ` q`` r",
    "multi-backtick": "z ``a``` b`` c",
}


def test_code_span_ranges_adjacent_spans():
    # A double run inside a single-backtick span is content (CommonMark).
    assert _ranges("a `x``y` b") == ((2, 7),)
    assert _ranges("`a``b`") == ((0, 5),)
    assert _ranges("`a` `b`") == ((0, 2), (4, 6))


def test_code_span_ranges_interior_spaces():
    assert _ranges(_SPAN_CASES["interior"]) == ((2, 8),)


def test_code_span_ranges_shorter_inner_backtick_run():
    assert _ranges(_SPAN_CASES["shorter-inner"]) == ((2, 10),)


def test_code_span_ranges_multi_backtick_span():
    # The triple run inside is content; the span closes on the next double run.
    line = _SPAN_CASES["multi-backtick"]
    assert _ranges(line) == ((2, 11),)


@pytest.mark.parametrize("name", sorted(_SPAN_CASES))
def test_code_span_ranges_match_mask_difference(name):
    line = _SPAN_CASES[name]
    unfenced = mask_code(line, spans=False, mask_unclosed=False)
    masked = mask_code(line, spans=True, mask_unclosed=False)
    ranges = code_span_ranges(unfenced, masked)
    inside = {c for a, b in ranges for c in range(a, b + 1)}
    for col, (u, m) in enumerate(zip(unfenced, masked)):
        if u != m:
            assert col in inside, (name, col)
    for col in inside:
        if unfenced[col] != " ":
            assert unfenced[col] != masked[col], (name, col)


def test_span_inside_fence_is_not_seen():
    view = build_view("intro\n```\ncode `z`\n```\nafter `k`\n", "spec")
    assert view.spans[2] == ()
    assert view.spans[4] == ((6, 8),)


def test_unclosed_fence_hides_nothing():
    view = build_view("intro\n```\nstill `seen` here\n", "spec")
    assert "`seen`" in view.unfenced_lines[2]
    assert view.spans[2] == ((6, 11),)


def test_unclosed_backtick_opens_no_span():
    assert _ranges("x `open") == ()


# ---------------------------------------------------------------------------
# Section skips (AD6)
# ---------------------------------------------------------------------------

def _skipped(text: str, kind: str = "spec", lint: str = "altitude"):
    return build_view(text, kind).skipped[lint]


# Each case: body lines; index of the probe line; whether the probe is skipped.
_HEADING_CASES = {
    "trailing-whitespace-and-closing-hashes": (["## Approval  ##  ", "probe"], 1, True),
    "trailing-whitespace": (["## Approval   ", "probe"], 1, True),
    "extra-text": (["## Approvals", "probe"], 1, False),
    "three-leading-spaces": (["   ## Approval", "probe"], 1, True),
    "four-leading-spaces": (["    ## Approval", "probe"], 1, False),
    "leading-tab": (["\t## Approval", "probe"], 1, False),
    "tab-after-hashes": (["##\tApproval", "probe"], 1, True),
    "no-space": (["##Approval", "probe"], 1, False),
    "h3-does-not-end": (["## Approval", "### Sub", "probe"], 2, True),
    "occurs-twice": (["## Approval", "a", "## Goals", "b", "## Approval", "probe"], 5, True),
    "inside-comment": (["## Goals", "<!--", "## Approval", "-->", "probe"], 4, False),
    "comment-does-not-end": (["## Approval", "<!--", "## Goals", "-->", "probe"], 4, True),
    "unclosed-comment": (["## Goals", "<!--", "## Approval", "probe"], 3, True),
}


@pytest.mark.parametrize("case", sorted(_HEADING_CASES))
def test_skip_heading_cases(case):
    lines, probe, expected = _HEADING_CASES[case]
    flags = _skipped("\n".join(lines) + "\n")
    assert flags[probe] is expected, case


def test_skip_ends_at_next_h2():
    flags = _skipped("## Approval\nx\n## Goals\ny\n")
    assert flags == (True, True, False, False, False)


def test_heading_inside_fence_neither_starts_nor_ends_skip():
    flags = _skipped("## Goals\n```\n## Approval\n```\nprobe\n")
    assert flags[4] is False


def test_crlf_heading_starts_skip():
    flags = _skipped("## Approval\r\nprobe\r\n")
    assert flags[1] is True


def test_skip_sections_spec_minus_project_structure_equals_scope():
    spec = SKIP_SECTIONS[("altitude", "spec")]
    scope = SKIP_SECTIONS[("altitude", "scope")]
    assert spec - scope == {"Project Structure"}
    assert scope - spec == set()
    for kind in ("spec", "design", "tasks", "scope", "architecture", "plan"):
        assert SKIP_SECTIONS[("sha", kind)] == {"Panel Review", "Approval"}


def test_altitude_kinds_are_spec_and_scope():
    assert ALTITUDE_KINDS == frozenset({"spec", "scope"})


def test_view_lines_same_length_as_raw():
    text = "a\n```\nb\n```\nc"
    view = build_view(text, "spec")
    assert len(view.raw_lines) == len(view.unfenced_lines) == len(view.spans)
    for lint in view.skipped:
        assert len(view.skipped[lint]) == len(view.raw_lines)


def test_candidate_and_signal_tuples_start_empty_or_subset():
    assert set(artifact_lint.ALTITUDE_SIGNALS) <= set(artifact_lint.ALTITUDE_CANDIDATES)


# ---------------------------------------------------------------------------
# T2: candidate altitude finders and scan_altitude (I1, AD11, AD22)
# ---------------------------------------------------------------------------

import time  # noqa: E402

from artifact_lint import ALTITUDE_CANDIDATES, scan_altitude  # noqa: E402

_SIGNAL_NAMES = ("file-line", "call-syntax", "dotted-module", "library-name", "field-list")

# One body line per candidate, carrying only that signal.
_ONE_LINE = {
    "file-line": "See `src/app/main.py:42` for the entry point.",
    "call-syntax": "The loader calls `load_config(path)` first.",
    "dotted-module": "Logic lives in `app.services.billing` today.",
    "library-name": "Pin requests>=2.31 for the client.",
    "field-list": "Fields: `name: str` and `count: int`.",
}


def _spec(body: str, *, extra: str = "") -> str:
    return (
        "# Spec\n\n## Objective\n\n" + body + "\n\n" + extra
        + "## Panel Review\n\n## Approval\n\n- [ ] Approved\n"
    )


def _signals_on(text: str, kind: str = "spec"):
    return [(f.line_no, f.label) for f in scan_altitude(text, kind, "spec.md", signals=ALTITUDE_CANDIDATES)]


def test_candidate_order_and_names():
    assert tuple(s.name for s in ALTITUDE_CANDIDATES) == _SIGNAL_NAMES


@pytest.mark.parametrize("name", _SIGNAL_NAMES)
def test_each_candidate_signal_reported_once_per_line(name):
    found = _signals_on(_spec(_ONE_LINE[name]))
    assert found == [(5, name)]


def test_repeated_signal_on_one_line_yields_one_finding():
    line = "Calls `a(x)` then `b(y)` and reads `pkg.core`."
    found = _signals_on(_spec(line))
    assert found == [(5, "call-syntax"), (5, "dotted-module")]


def test_project_structure_skipped_for_spec_only():
    extra = "## Project Structure\n\n" + _ONE_LINE["call-syntax"] + "\n\n"
    text = _spec("Plain prose.", extra=extra)
    assert _signals_on(text, "spec") == []
    assert [label for _, label in _signals_on(text, "scope")] == ["call-syntax"]


def test_decision_points_and_panel_review_skipped_for_altitude():
    text = (
        "# Spec\n\n## Decision Points\n\n" + _ONE_LINE["call-syntax"] + "\n\n"
        "## Panel Review\n\n" + _ONE_LINE["dotted-module"] + "\n\n"
        "## Approval\n\n" + _ONE_LINE["file-line"] + "\n"
    )
    assert _signals_on(text) == []


def test_fenced_block_not_linted_for_altitude():
    body = "```\n" + "\n".join(_ONE_LINE.values()) + "\n```"
    assert _signals_on(_spec(body)) == []


def test_inline_span_in_unskipped_section_is_linted():
    assert _signals_on(_spec("Use `cfg.load()` here."))


@pytest.mark.parametrize("token", ["src/app/main.py", "README.md", "a\\b\\c.txt", "notes.MD", "x.y/z"])
def test_file_path_token_not_reported(token):
    assert _signals_on(_spec(f"Edit `{token}` now.")) == []


def test_call_token_holding_path_is_call_syntax_only():
    found = _signals_on(_spec('Run `open("src/app/main.py")` once.'))
    assert found == [(5, "call-syntax")]


def test_bare_dotted_identifier_is_dotted_module():
    assert _signals_on(_spec("Owned by `billing.invoice`.")) == [(5, "dotted-module")]


@pytest.mark.parametrize("ref", ["path.py:12", "path.py:12-20", "path.py:12:5"])
def test_file_line_reported_backticked_and_in_prose(ref):
    assert _signals_on(_spec(f"See `{ref}`.")) == [(5, "file-line")]
    assert _signals_on(_spec(f"See {ref}.")) == [(5, "file-line")]
    assert _signals_on(_spec(f"(see {ref})")) == [(5, "file-line")]


@pytest.mark.parametrize("ref", ["12:30", "3:1", "host:443"])
def test_clock_ratio_and_port_not_file_line(ref):
    assert _signals_on(_spec(f"At `{ref}` daily.")) == []
    assert _signals_on(_spec(f"At {ref} daily.")) == []


@pytest.mark.parametrize("line", [
    "Add it with import yaml at module load.",
    "Use `from attrs import define`.",
    "Install via `pip install httpx`.",
    "Then `npm install left-pad` locally.",
    "Run uv add rich before starting.",
    "Pin `requests>=2.31` and urllib3==2.0.7.",
])
def test_library_name_import_install_and_version_forms(line):
    assert [label for _, label in _signals_on(_spec(line))] == ["library-name"]


def test_bare_library_name_not_reported():
    assert _signals_on(_spec("We rely on requests and attrs for this.")) == []


@pytest.mark.parametrize("line", [
    "Keep latency < 200ms at p95.",
    "Require count >= 3 retries.",
    "Ratio v>=3 holds.",
])
def test_library_name_prose_inequality_not_reported(line):
    assert _signals_on(_spec(line)) == []


def test_field_list_table_header_reported_once():
    table = "| Field | Type | Notes |\n|---|---|---|\n| a | int | x |\n| b | str | y |"
    assert _signals_on(_spec(table)) == [(5, "field-list")]
    emph = "| **Name** | *type* |\n|------|------|\n| a | int |"
    assert _signals_on(_spec(emph)) == [(5, "field-list")]


def test_field_list_table_without_adjacent_type_not_reported():
    table = "| Field | Notes | Type |\n|---|---|---|\n| a | x | int |"
    assert _signals_on(_spec(table)) == []
    assert _signals_on(_spec("| Type | Field |\nno separator here")) == []


def test_field_list_typed_spans_reported():
    line = "Carries `id: int`, `tags: list[str]` and `note: Optional[str] | None`."
    assert _signals_on(_spec(line)) == [(5, "field-list")]
    assert _signals_on(_spec("Only one: `id: int` here.")) == []


@pytest.mark.parametrize("kind", ["design", "tasks", "architecture", "plan"])
def test_no_altitude_findings_for_receiving_kinds(kind):
    text = _spec("\n".join(_ONE_LINE.values()))
    assert scan_altitude(text, kind, "x.md", signals=ALTITUDE_CANDIDATES) == []


def test_altitude_findings_ordered_by_line_then_signal():
    body = "Uses `pkg.core` and `f(x)`.\n" + _ONE_LINE["file-line"]
    found = _signals_on(_spec(body))
    assert found == [(5, "call-syntax"), (5, "dotted-module"), (6, "file-line")]


def test_altitude_remedy_names_downstream_per_kind():
    text = _spec(_ONE_LINE["call-syntax"])
    spec_f = scan_altitude(text, "spec", "spec.md", signals=ALTITUDE_CANDIDATES)
    scope_f = scan_altitude(text, "scope", "SCOPE.md", signals=ALTITUDE_CANDIDATES)
    assert spec_f[0].check_name == "spec.md altitude: call-syntax at line 5"
    assert scope_f[0].check_name == "SCOPE.md altitude: call-syntax at line 5"
    assert "Design must decide" in spec_f[0].detail
    assert "Architecture must decide" in scope_f[0].detail
    assert "\n" not in spec_f[0].detail


def test_signals_none_reads_module_global_at_call_time(monkeypatch):
    text = _spec(_ONE_LINE["call-syntax"])
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", ())
    assert scan_altitude(text, "spec", "spec.md") == []
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", ALTITUDE_CANDIDATES[1:2])
    assert [f.label for f in scan_altitude(text, "spec", "spec.md")] == ["call-syntax"]


def _adversarial(n: int) -> str:
    # Long backtick, colon, parenthesis and hex runs that match no signal, so
    # every finder scans the whole line instead of stopping at a first hit.
    unit = "```` :::: (((( deadbeefcafe0123 `x :1 ((x- | Fieldx | Typex | "
    return (unit * (n // len(unit) + 1))[:n]


_VIEWS: "dict[int, object]" = {}


def _view(n: int):
    if n not in _VIEWS:
        _VIEWS[n] = build_view(_adversarial(n), "spec")
    return _VIEWS[n]


def _best_of_3(fn) -> float:
    best = float("inf")
    for _ in range(3):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def _grow_and_compare(make_run):
    n = 12_500
    base = _best_of_3(make_run(n))
    for _ in range(7):
        if base >= 0.020:
            break
        n *= 2
        base = _best_of_3(make_run(n))
    big = _best_of_3(make_run(8 * n))
    return n, base, big


@pytest.mark.parametrize("name", _SIGNAL_NAMES)
def test_altitude_finders_scale_linearly(name):
    sig = next(s for s in ALTITUDE_CANDIDATES if s.name == name)
    assert list(sig.finder(_view(12_500))) == []  # the line really is hit-free
    n, base, big = _grow_and_compare(lambda n: (lambda v=_view(n): list(sig.finder(v))))
    assert big < 24 * base, (name, n, base, big)
    assert big < 2.0, (name, big)


def test_build_view_scales_linearly():
    # Pins the linear bound of the reader the finders sit on, including
    # mask_code's HTML-comment pass (cfc_parser fix, Set 14 T2).
    n, base, big = _grow_and_compare(
        lambda n: (lambda t=_adversarial(n): build_view(t, "spec"))
    )
    assert big < 24 * base, (n, base, big)


# ---------------------------------------------------------------------------
# T3: scan_sha (I2, AD10) and lint_artifact (I3, AD3)
# ---------------------------------------------------------------------------

from artifact_lint import lint_artifact, scan_sha  # noqa: E402
from content_hash import compute_content_hash  # noqa: E402


def _hex(n: int, unit: str = "a1") -> str:
    """A lower-case hex token of length n built from a repeated unit."""
    return (unit * n)[:n]


def _sha_labels(text: str, kind: str = "spec"):
    return [(f.line_no, f.label) for f in scan_sha(text, kind, "spec.md")]


_SHA_CASES = {
    # case: (line text, expected reported tokens)
    "reportable-lengths": (f"x {_hex(7)} y {_hex(40)} z {_hex(64)}", [_hex(7), _hex(40), _hex(64)]),
    "unreportable-lengths": (f"x {_hex(6)} {_hex(41)} {_hex(63)} {_hex(65)}", []),
    "all-digit-or-all-letter": (f"x {_hex(12, '12')} {_hex(12, 'ab')}", []),
    "upper-or-mixed-case": (f"x {_hex(12, 'A1')} {_hex(12, 'a1').upper()} {_hex(11, 'a1')}B", []),
    "inside-word-or-underscore": (f"x z{_hex(12)} {_hex(12)}_v v_{_hex(12)}", []),
    "hyphen-slash-dot-bounded": (f"x -{_hex(12)}- /{_hex(12, 'b2')}/ .{_hex(12, 'c3')}.", [_hex(12), _hex(12, 'b2'), _hex(12, 'c3')]),
    "non-ascii-letter-neighbour": (f"x é{_hex(12)} {_hex(12, 'b2')}ß", []),
    "non-ascii-punctuation-neighbour": (f"x —{_hex(12)}— «{_hex(12, 'b2')}»", [_hex(12), _hex(12, 'b2')]),
}


@pytest.mark.parametrize("case", sorted(_SHA_CASES))
def test_sha_token_boundary_cases(case):
    line, expected = _SHA_CASES[case]
    found = [label for _, label in _sha_labels(_spec(line))]
    assert found == expected, case


def test_sha_crlf_line_reported_on_its_line():
    text = f"# T\r\n\r\ncommit {_hex(12)}\r\nend\r\n"
    found = scan_sha(text, "design", "design.md")
    assert [(f.line_no, f.label) for f in found] == [(3, _hex(12))]
    assert "\r" not in found[0].check_name + found[0].detail


def test_sha_in_span_url_and_path_reported():
    tok = _hex(12)
    line = f"See `{tok}`, https://example.org/commit/{tok}?x=1 and refs/{tok}/x."
    assert _sha_labels(_spec(line)) == [(5, tok)]


def test_distinct_tokens_on_one_line_each_reported():
    a, b = _hex(12), _hex(12, "b2")
    found = scan_sha(_spec(f"{b} then {a} then {b}"), "spec", "spec.md")
    assert [f.label for f in found] == [b, a]
    assert found[0].check_name == "spec.md SHA-shaped token at line 5"
    assert f"`{b}`" in found[0].detail and "release tag" in found[0].detail


def test_sha_in_fenced_block_reported():
    assert _sha_labels(_spec(f"```\n{_hex(12)}\n```")) == [(6, _hex(12))]


def test_sha_in_approval_panel_review_trajectory_not_reported():
    tok = _hex(16)
    text = (
        "# D\n\n## Goals\n\nok\n\n## Panel Review\n\n### Trajectory\n\n"
        f"| 1 | prov={tok} |\n\n## Approval\n\n- **Content Hash:** `{tok}`\n"
    )
    assert scan_sha(text, "design", "design.md") == []


def test_sha_heading_inside_fence_does_not_start_skip():
    tok = _hex(12)
    text = f"# D\n\n## Goals\n\n```\n## Approval\n```\n{tok}\n"
    assert [f.label for f in scan_sha(text, "design", "design.md")] == [tok]


def test_master_contract_hash_line_not_scanned():
    tok = _hex(64)
    line = f"**Master contract hash:** `{tok}`"
    assert _sha_labels(_spec(line), "spec") == []
    assert [label for _, label in _sha_labels(_spec(line), "design")] == [tok]


def _approved(body: str) -> str:
    doc = body + "\n## Approval\n\n- [x] Approved to proceed to next phase\n- **Content Hash:** `pending`\n"
    return doc.replace("`pending`", f"`{compute_content_hash(doc)}`")


def test_lint_artifact_suppressed_when_approval_hash_matches():
    doc = _approved(f"# S\n\n## Objective\n\nCalls `f(x)` at {_hex(12)}.\n")
    report = lint_artifact(doc, "spec", "spec.md", signals=ALTITUDE_CANDIDATES)
    assert report.findings == ()
    assert report.suppressed == "approved-unchanged"
    assert report.lints_run == ("altitude", "sha")
    assert report.filename == "spec.md"


def test_lint_artifact_runs_when_never_approved_or_stale():
    body = f"# S\n\n## Objective\n\nCalls `f(x)` at {_hex(12)}.\n"
    fresh = lint_artifact(_spec(body), "spec", "spec.md", signals=ALTITUDE_CANDIDATES)
    assert fresh.suppressed is None and fresh.findings
    stale = _approved(body).replace("Calls", "Now calls")
    report = lint_artifact(stale, "spec", "spec.md", signals=ALTITUDE_CANDIDATES)
    assert report.suppressed is None
    assert {f.lint for f in report.findings} == {"altitude", "sha"}


def test_lint_artifact_orders_altitude_before_sha():
    body = f"{_hex(12)} first\nthen `g(y)`"
    report = lint_artifact(_spec(body), "spec", "spec.md", signals=ALTITUDE_CANDIDATES)
    assert [f.lint for f in report.findings] == ["altitude", "sha"]


@pytest.mark.parametrize("kind,lints", [("spec", ("altitude", "sha")), ("scope", ("altitude", "sha")),
                                        ("design", ("sha",)), ("plan", ("sha",))])
def test_lint_artifact_lints_run_per_kind(kind, lints):
    assert lint_artifact("# X\n", kind, "x.md").lints_run == lints


def _hex_adversarial(n: int) -> str:
    unit = _hex(70) + " " + _hex(30, "ab") + "_" + _hex(30, "12") + "-z"
    return (unit * (n // len(unit) + 1))[:n]


def test_scan_sha_scales_linearly():
    n, base, big = _grow_and_compare(
        lambda n: (lambda t=_hex_adversarial(n): scan_sha(t, "design", "design.md"))
    )
    assert big < 24 * base, (n, base, big)
    assert big < 2.0, big


# ---------------------------------------------------------------------------
# T11: add_lint_checks (I4) and the lint wiring in validate_spec.py
# ---------------------------------------------------------------------------

import importlib.util  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402

import blueprint_common as bc  # noqa: E402
from artifact_lint import LintFinding, LintReport  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_altitude_enforcement as tae  # noqa: E402

_VS_PATH = Path(__file__).resolve().parents[2] / "skills" / "spec-driven-dev" / "scripts" / "validate_spec.py"


def _vs():
    from _fixtures import _load_validator
    return _load_validator("sdd")


def _names(result):
    return [(n, s, d) for n, s, d in result.checks]


def test_add_lint_checks_adds_warn_per_finding_and_pass_when_clean():
    f = LintFinding("sha", 3, "x", "spec.md SHA-shaped token at line 3", "`x`: remedy")
    r = bc.ValidationResult()
    bc.add_lint_checks(r, LintReport((f,), ("altitude", "sha"), None, "spec.md"))
    assert _names(r) == [
        ("spec.md SHA-shaped token at line 3", bc.Severity.WARN, "`x`: remedy"),
        ("spec.md altitude lint", bc.Severity.PASS, "no findings"),
    ]
    assert r.passed


def test_add_lint_checks_suppressed_pass_detail():
    r = bc.ValidationResult()
    bc.add_lint_checks(r, LintReport((), ("altitude", "sha"), "approved-unchanged", "spec.md"))
    assert _names(r) == [
        ("spec.md altitude lint", bc.Severity.PASS, "not run: approved and unchanged since approval"),
        ("spec.md SHA lint", bc.Severity.PASS, "not run: approved and unchanged since approval"),
    ]


_TOKEN = _hex(12)


def _with_token(text: str) -> str:
    """Add one SHA-shaped body token on the line after the H1."""
    head, rest = text.split("\n", 1)
    return f"{head}\nFixed in {_TOKEN}.\n{rest}"


def _chain(root, kind, *, token=False, approve_under_review=False, edit_after=False, extra=""):
    """A spec dir whose `kind` artifact is under test; its upstreams approved."""
    order = ["spec", "design", "tasks"]
    fresh = {"spec": tae._SPEC, "design": tae._DESIGN, "tasks": tae._TASKS}
    stems = {"spec": "01_spec", "design": "02_design", "tasks": "03_tasks"}
    docs = {}
    for k in order[: order.index(kind) + 1]:
        if k != kind:
            docs[stems[k]] = tae._stamp(tae._with_row(fresh[k]))
            continue
        text = fresh[k]
        if extra:
            head, rest = text.split("\n", 1)
            text = f"{head}\n{extra}\n{rest}"
        if token:
            text = _with_token(text)
        if approve_under_review:
            text = tae._stamp(tae._with_row(text))
            if edit_after:
                text = text.replace("Fixed in", "Fixed again in")
        docs[stems[k]] = text
    return tae._sdd(root, **docs)


def _plain(d):
    return subprocess.run([sys.executable, str(_VS_PATH), str(d), "--language", "python"],
                          capture_output=True, text=True, cwd=d.parents[1])


_FILES = {"spec": "spec.md", "design": "design.md", "tasks": "tasks.md"}


@pytest.mark.parametrize("kind", ["spec", "design", "tasks"])
def test_sha_warn_through_validate_spec_cli(tmp_path, kind):
    with_tok = _plain(_chain(tae._project(tmp_path / "a"), kind, token=True))
    without = _plain(_chain(tae._project(tmp_path / "b"), kind))
    line = [l for l in with_tok.stdout.splitlines() if "SHA-shaped token" in l]
    assert line and line[0].strip().startswith(f"[WARN] {_FILES[kind]} SHA-shaped token at line 2")
    assert _TOKEN in line[0] and "release tag" in line[0]
    assert with_tok.returncode == without.returncode


_ALT_LINES = {
    "file-line": "See `src/app/main.py:42` for the entry point.",
    "call-syntax": "The loader calls `load_config(path)` first.",
    "dotted-module": "Logic lives in `app.services.billing` today.",
    "library-name": "Pin requests>=2.31 for the client.",
    "field-list": "Fields: `name: str` and `count: int`.",
}


@pytest.mark.parametrize("name", list(_ALT_LINES))
def test_altitude_wiring_spec_with_candidates(tmp_path, monkeypatch, name):
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", artifact_lint.ALTITUDE_CANDIDATES)
    d = _chain(tae._project(tmp_path), "spec", extra=_ALT_LINES[name])
    res = _vs().validate_spec(d)
    warns = [(n, det) for n, s, det in res.checks if s == bc.Severity.WARN and " altitude: " in n]
    assert warns == [(f"spec.md altitude: {name} at line 2", artifact_lint._ALTITUDE_REMEDY["spec"])]


def test_empty_signal_set_gives_no_findings_pass_line(tmp_path, monkeypatch):
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", ())
    d = _chain(tae._project(tmp_path), "spec", extra=_ALT_LINES["call-syntax"])
    res = _vs().validate_spec(d)
    assert not [n for n, s, _ in res.checks if " altitude: " in n]
    assert ("spec.md altitude lint", bc.Severity.PASS, "no findings") in res.checks


def _approve(d):
    return subprocess.run([sys.executable, str(_VS_PATH), str(d), "--language", "python",
                           "--approve", "spec"], capture_output=True, text=True, cwd=d.parents[1])


def test_approve_spec_with_and_without_warns_same_result(tmp_path):
    from content_hash import approval_hash_matches
    da = _chain(tae._project(tmp_path / "a"), "spec", token=True, extra=_ALT_LINES["call-syntax"])
    db = _chain(tae._project(tmp_path / "b"), "spec")
    for d in (da, db):
        p = d / "01_spec.md"
        p.write_text(tae._with_row(p.read_text(encoding="utf-8")), encoding="utf-8")
    ra, rb = _approve(da), _approve(db)
    assert ra.returncode == rb.returncode == 0, ra.stdout + rb.stdout
    for d in (da, db):
        assert approval_hash_matches((d / "01_spec.md").read_text(encoding="utf-8"))


def test_fail_keys_unchanged_by_lint_findings_spec(tmp_path):
    da = _chain(tae._project(tmp_path / "a"), "spec", token=True, extra=_ALT_LINES["call-syntax"])
    db = _chain(tae._project(tmp_path / "b"), "spec")
    runs = [subprocess.run([sys.executable, str(_VS_PATH), str(d), "--language", "python", "--fail-keys"],
                           capture_output=True, text=True, cwd=d.parents[1]) for d in (da, db)]
    assert runs[0].stdout == runs[1].stdout
    assert runs[0].returncode == runs[1].returncode == 0


@pytest.mark.parametrize("kind", ["spec", "design", "tasks"])
def test_approved_unchanged_artifact_silent_with_pass_line_spec_side(tmp_path, kind):
    extra = _ALT_LINES["call-syntax"] if kind == "spec" else ""
    d = _chain(tae._project(tmp_path), kind, token=True, approve_under_review=True, extra=extra)
    out = _plain(d).stdout
    f = _FILES[kind]
    assert f"{f} SHA-shaped token" not in out and f"{f} altitude: " not in out
    assert f"[PASS] {f} SHA lint — not run: approved and unchanged since approval" in out


@pytest.mark.parametrize("kind", ["spec", "design", "tasks"])
@pytest.mark.parametrize("state", ["never-approved", "edited-after-approval"])
def test_draft_or_edited_artifact_linted_spec_side(tmp_path, kind, state):
    d = _chain(tae._project(tmp_path), kind, token=True,
               approve_under_review=(state == "edited-after-approval"),
               edit_after=(state == "edited-after-approval"))
    out = _plain(d).stdout
    assert f"[WARN] {_FILES[kind]} SHA-shaped token at line 2" in out, out


@pytest.mark.parametrize("kind", ["design", "tasks"])
def test_receiving_kinds_get_no_altitude_warn_spec_side(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", artifact_lint.ALTITUDE_CANDIDATES)
    d = _chain(tae._project(tmp_path), kind, extra="\n".join(_ALT_LINES.values()))
    vs = _vs()
    res = vs.validate_design(d, "python") if kind == "design" else vs.validate_tasks(d, "python")
    names = [n for n, _s, _d in res.checks]
    assert not [n for n in names if "altitude" in n], names
    assert f"{_FILES[kind]} SHA lint" in names


def test_master_contract_hash_value_not_reported_cli(tmp_path):
    value = _hex(64)
    d = _chain(tae._project(tmp_path), "spec", extra=f"**Master contract hash:** `{value}`")
    out = _plain(d).stdout
    assert value not in out


# ---------------------------------------------------------------------------
# T12: lint wiring in validate_blueprint.py; symmetry (R5, R8)
# ---------------------------------------------------------------------------

_VB_PATH = Path(__file__).resolve().parents[2] / "skills" / "project-blueprint" / "scripts" / "validate_blueprint.py"
_BP_FILES = {"scope": "SCOPE.md", "architecture": "ARCHITECTURE.md", "plan": "PLAN.md"}


def _vb():
    from _fixtures import _load_validator
    return _load_validator("blueprint")


def _bp_chain(root, kind, *, token=False, approve_under_review=False, edit_after=False, extra=""):
    order = ["scope", "architecture", "plan"]
    fresh = {"scope": tae._SCOPE_T, "architecture": tae._ARCH_T, "plan": tae._PLAN_T}
    stems = {"scope": "01_SCOPE", "architecture": "02_ARCHITECTURE", "plan": "03_PLAN"}
    docs = {}
    for k in order[: order.index(kind) + 1]:
        if k != kind:
            docs[stems[k]] = tae._stamp(tae._with_row(fresh[k]))
            continue
        text = fresh[k]
        if extra:
            head, rest = text.split("\n", 1)
            text = f"{head}\n{extra}\n{rest}"
        if token:
            text = _with_token(text)
        if approve_under_review:
            text = tae._stamp(tae._with_row(text))
            if edit_after:
                text = text.replace("Fixed in", "Fixed again in")
        docs[stems[k]] = text
    return tae._bp(root, **docs)


def _bp_plain(d, *args):
    return subprocess.run([sys.executable, str(_VB_PATH), str(d), *args],
                          capture_output=True, text=True, cwd=d.parent)


@pytest.mark.parametrize("kind", ["scope", "architecture", "plan"])
def test_sha_warn_through_validate_blueprint_cli(tmp_path, kind):
    with_tok = _bp_plain(_bp_chain(tae._project(tmp_path / "a"), kind, token=True))
    without = _bp_plain(_bp_chain(tae._project(tmp_path / "b"), kind))
    line = [l for l in with_tok.stdout.splitlines() if "SHA-shaped token" in l]
    assert line and line[0].strip().startswith(f"[WARN] {_BP_FILES[kind]} SHA-shaped token at line 2"), with_tok.stdout
    assert _TOKEN in line[0] and "release tag" in line[0]
    assert with_tok.returncode == without.returncode


def test_altitude_wiring_scope_with_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", artifact_lint.ALTITUDE_CANDIDATES)
    d = _bp_chain(tae._project(tmp_path), "scope", extra="\n".join(_ALT_LINES.values()))
    res = _vb().validate_scope(d)
    warns = [(n, det) for n, s, det in res.checks if s == bc.Severity.WARN and " altitude: " in n]
    assert [n for n, _ in warns] == [f"SCOPE.md altitude: {name} at line {i + 2}"
                                     for i, name in enumerate(_ALT_LINES)]
    assert all(det == artifact_lint._ALTITUDE_REMEDY["scope"] for _, det in warns)


def test_approve_scope_with_and_without_warns_same_result(tmp_path):
    from content_hash import approval_hash_matches
    da = _bp_chain(tae._project(tmp_path / "a"), "scope", token=True, extra=_ALT_LINES["call-syntax"])
    db = _bp_chain(tae._project(tmp_path / "b"), "scope")
    for d in (da, db):
        p = d / "01_SCOPE.md"
        p.write_text(tae._with_row(p.read_text(encoding="utf-8")), encoding="utf-8")
    ra, rb = _bp_plain(da, "--approve", "scope"), _bp_plain(db, "--approve", "scope")
    assert ra.returncode == rb.returncode == 0, ra.stdout + rb.stdout
    for d in (da, db):
        assert approval_hash_matches((d / "01_SCOPE.md").read_text(encoding="utf-8"))


def test_fail_keys_unchanged_by_lint_findings_blueprint(tmp_path):
    da = _bp_chain(tae._project(tmp_path / "a"), "scope", token=True, extra=_ALT_LINES["call-syntax"])
    db = _bp_chain(tae._project(tmp_path / "b"), "scope")
    ra, rb = _bp_plain(da, "--fail-keys"), _bp_plain(db, "--fail-keys")
    assert ra.stdout == rb.stdout and ra.returncode == rb.returncode == 0


@pytest.mark.parametrize("kind", ["scope", "architecture", "plan"])
def test_approved_unchanged_artifact_silent_with_pass_line_blueprint_side(tmp_path, kind):
    extra = _ALT_LINES["call-syntax"] if kind == "scope" else ""
    d = _bp_chain(tae._project(tmp_path), kind, token=True, approve_under_review=True, extra=extra)
    out = _bp_plain(d).stdout
    f = _BP_FILES[kind]
    assert f"{f} SHA-shaped token" not in out and f"{f} altitude: " not in out
    assert f"[PASS] {f} SHA lint — not run: approved and unchanged since approval" in out, out


@pytest.mark.parametrize("kind", ["scope", "architecture", "plan"])
@pytest.mark.parametrize("state", ["never-approved", "edited-after-approval"])
def test_draft_or_edited_artifact_linted_blueprint_side(tmp_path, kind, state):
    d = _bp_chain(tae._project(tmp_path), kind, token=True,
                  approve_under_review=(state == "edited-after-approval"),
                  edit_after=(state == "edited-after-approval"))
    out = _bp_plain(d).stdout
    assert f"[WARN] {_BP_FILES[kind]} SHA-shaped token at line 2" in out, out


@pytest.mark.parametrize("kind", ["architecture", "plan"])
def test_receiving_kinds_get_no_altitude_warn_blueprint_side(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", artifact_lint.ALTITUDE_CANDIDATES)
    d = _bp_chain(tae._project(tmp_path), kind, extra="\n".join(_ALT_LINES.values()))
    vb = _vb()
    res = vb.validate_architecture(d) if kind == "architecture" else vb.validate_plan(d, None)
    names = [n for n, _s, _d in res.checks]
    assert not [n for n in names if "altitude" in n], names
    assert f"{_BP_FILES[kind]} SHA lint" in names


def test_validators_share_lint_artifact_object():
    assert _vs().lint_artifact is artifact_lint.lint_artifact
    assert _vb().lint_artifact is artifact_lint.lint_artifact


def _lint_pairs(result) -> list:
    out = []
    for name, _sev, detail in result.checks:
        m = re.match(r"^\S+ altitude: (\S+) at line (\d+)$", name)
        if m:
            out.append(("altitude", int(m.group(2)), m.group(1)))
        m = re.match(r"^\S+ SHA-shaped token at line (\d+)$", name)
        if m:
            out.append(("sha", int(m.group(1)), detail.split("`")[1]))
    return out


def test_spec_and_scope_report_identical_findings(tmp_path, monkeypatch):
    monkeypatch.setattr(artifact_lint, "ALTITUDE_SIGNALS", artifact_lint.ALTITUDE_CANDIDATES)
    body = "# Doc\n\n## Goals\n\n" + "\n".join(_ALT_LINES.values()) + f"\nFixed in {_TOKEN}.\n"
    root = tae._project(tmp_path)
    sd = tae._sdd(root, **{"01_spec": body})
    bd = tae._bp(root, **{"01_SCOPE": body})
    spec_pairs = _lint_pairs(_vs().validate_spec(sd))
    scope_pairs = _lint_pairs(_vb().validate_scope(bd))
    assert spec_pairs == scope_pairs
    assert {k for k, _l, _x in spec_pairs} == {"altitude", "sha"}


# ---------------------------------------------------------------------------
# T13: the shipped signal set (R5, AD8; owner review 2026-12-06)
# ---------------------------------------------------------------------------

_APPROVED_SET = ("file-line", "call-syntax", "dotted-module")


def test_shipped_signals_subset_of_candidates_in_order():
    names = tuple(s.name for s in artifact_lint.ALTITUDE_SIGNALS)
    assert names == _APPROVED_SET
    cands = [s.name for s in artifact_lint.ALTITUDE_CANDIDATES]
    assert [n for n in cands if n in names] == list(names)
    assert all(s in artifact_lint.ALTITUDE_CANDIDATES for s in artifact_lint.ALTITUDE_SIGNALS)


def test_shipped_signal_set_cli(tmp_path):
    d = tae._sdd(tae._project(tmp_path), **{"01_spec": tae._with_row(tae._SPEC).replace(
        "Make x work for users.", "Make x work for users.\n" + "\n".join(_ALT_LINES.values()))})
    r = _plain(d)
    warns = [l.strip() for l in r.stdout.splitlines() if " altitude: " in l]
    shipped = [s.name for s in artifact_lint.ALTITUDE_SIGNALS]
    if not shipped:
        assert "[PASS] spec.md altitude lint — no findings" in r.stdout
        assert "Spec (spec.md): PASSED\n" in r.stdout
    else:
        assert [w.split(" altitude: ")[1].split(" at line")[0] for w in warns] == shipped, r.stdout
        assert all(w.startswith("[WARN]") for w in warns)
        assert "Spec (spec.md): PASSED (with warnings)" in r.stdout
    assert r.returncode == 0, r.stdout


# ---------------------------------------------------------------------------
# T27: the doctrine, template and agent files this feature edits hold no
# SHA-shaped token (spec Always Do, design DR8)
# ---------------------------------------------------------------------------

_PLUGIN_ROOT = Path(__file__).resolve().parents[2]
_SDDR = _PLUGIN_ROOT / "skills" / "spec-driven-dev"
_BPRR = _PLUGIN_ROOT / "skills" / "project-blueprint"
_EDITED_DOCTRINE = [
    _SDDR / "references" / "panel-review.md", _BPRR / "references" / "panel-review.md",
    _SDDR / "references" / "phase-specify.md", _SDDR / "references" / "phase-design.md",
    _SDDR / "references" / "phase-tasks.md", _BPRR / "references" / "phase-scope.md",
    _BPRR / "references" / "phase-architecture.md", _BPRR / "references" / "phase-plan.md",
    _SDDR / "SKILL.md", _BPRR / "SKILL.md",
    _SDDR / "references" / "spec-template-python.md", _SDDR / "references" / "spec-template-java.md",
    _SDDR / "references" / "design-template-python.md", _SDDR / "references" / "design-template-java.md",
    _SDDR / "references" / "tasks-template-python.md", _SDDR / "references" / "tasks-template-java.md",
    _BPRR / "references" / "scope-template.md", _BPRR / "references" / "architecture-template.md",
    _BPRR / "references" / "plan-template.md",
    _PLUGIN_ROOT / "agents" / "panel-condenser.md",
    *(_PLUGIN_ROOT / "agents" / f"{stem}.md" for stem in (
        "feature-spec-analyst", "project-spec-analyst", "feature-architecture-analyst",
        "project-architecture-analyst", "feature-task-analyst", "project-plan-analyst")),
]


def test_edited_doctrine_list_has_26_files():
    assert len(_EDITED_DOCTRINE) == 26 and all(p.is_file() for p in _EDITED_DOCTRINE)


@pytest.mark.parametrize("path", _EDITED_DOCTRINE, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_edited_doctrine_files_hold_no_sha_shaped_token(path):
    # Neutralise every `## ` line so the SHA lint's Panel Review / Approval
    # skips cannot hide a token in a template or a section-format example.
    text = "\n".join(" " + l if l.startswith("## ") else l
                     for l in path.read_text(encoding="utf-8").split("\n"))
    assert [f.label for f in scan_sha(text, "design", path.name)] == []
