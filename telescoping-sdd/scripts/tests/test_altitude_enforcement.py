"""Set 14 enforcement tests: no-write plain validation (R10), the read-only
pending-review readout and `--pre-panel` (R9), and the doctrine pins."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
_PLUGIN = _SCRIPTS.parent
_SKILLS = _PLUGIN / "skills"
_VS = _SKILLS / "spec-driven-dev" / "scripts" / "validate_spec.py"
_VB = _SKILLS / "project-blueprint" / "scripts" / "validate_blueprint.py"

if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import blueprint_common as bc  # noqa: E402
import pending_review as pr  # noqa: E402


def _hex(n: int, unit: str = "a1") -> str:
    return (unit * n)[:n]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DIR = object()


def _strict_tree(root: Path) -> dict:
    """Every path under `root` (lock, temp and cache files included) mapped to
    its bytes, or to a directory marker. Unlike run_state_snapshot.snapshot_tree
    it skips nothing, so it can show a created `.sdd/` or lock file."""
    out: dict = {}
    for p in sorted(Path(root).rglob("*")):
        rel = p.relative_to(root).as_posix()
        out[rel] = _DIR if p.is_dir() else p.read_bytes()
    return out


def _fresh_spec() -> str:
    return (
        "# Spec: X\n\n**PLAN feature identifier:** `n/a`\n\n## Objective\n\nDo x.\n\n"
        "## Panel Review\n\n## Approval\n\n- [ ] Approved to proceed to next phase\n"
        "- **Content Hash:** `pending`\n"
    )


def _fresh_scope() -> str:
    return (
        "# Scope: X\n\n## Problem Statement\n\nx\n\n"
        "## Panel Review\n\n## Approval\n\n- [ ] Approved to proceed to next phase\n"
        "- **Content Hash:** `pending`\n"
    )


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / ".git").mkdir(parents=True)
    return root


def _run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(script), *args], capture_output=True, text=True, cwd=cwd
    )


def _put(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


_TRAJ_HEADER = (
    "### Trajectory\n\n| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n"
    "|------|------|-------|-------------|-----------|----------|--------|-------|\n"
)


def _doc_with_tag(tag_pass: int, hash_short: str) -> str:
    row = f"| {tag_pass} | 2026-06-03 | 0 | 0 | 0 | 0 | 0 | upstream-panel {hash_short} |\n"
    return (
        "# Doc\n\n## Panel Review\n\n" + _TRAJ_HEADER + row
        + "\n## Approval\n\n- [ ] Approved to proceed\n- **Content Hash:** `pending`\n"
    )


# ---------------------------------------------------------------------------
# T5: no `.sdd/` from plain validation (R10, AD13, I8)
# ---------------------------------------------------------------------------

def test_plain_validate_spec_without_sdd_leaves_tree_unchanged(tmp_path):
    root = _project(tmp_path)
    _put(root, "specs/x/01_spec.md", _fresh_spec())
    before = _strict_tree(root)
    _run(_VS, str(root / "specs" / "x"), cwd=root)
    assert _strict_tree(root) == before


def test_plain_validate_blueprint_without_sdd_leaves_tree_unchanged(tmp_path):
    root = _project(tmp_path)
    _put(root, "blueprint/01_SCOPE.md", _fresh_scope())
    before = _strict_tree(root)
    _run(_VB, str(root / "blueprint"), cwd=root)
    assert _strict_tree(root) == before


def test_reconcile_without_marker_returns_empty_and_takes_no_lock(tmp_path, monkeypatch):
    def _no_lock(*_a, **_k):  # pragma: no cover - must not be reached
        raise AssertionError("_marker_lock entered with no marker present")

    monkeypatch.setattr(pr, "_marker_lock", _no_lock)
    assert pr.reconcile_pending_review(tmp_path, "specs/x") == []
    assert not (tmp_path / ".sdd").exists()


def test_reconcile_with_marker_present_still_clears_satisfied_obligation(tmp_path):
    key = "specs/f/spec.md"
    h = _hex(16)
    _put(tmp_path, key, _doc_with_tag(2, h[:8]))
    bc.upsert_pending_entry(tmp_path, key, h, "t", 1)
    assert pr.reconcile_pending_review(tmp_path, "specs/f") == []
    assert key not in bc.read_pending_review(tmp_path)["pending"]


# ---------------------------------------------------------------------------
# T6: AD14 helpers and the read-only pending_review_readout (I6)
# ---------------------------------------------------------------------------

import json  # noqa: E402
import shutil  # noqa: E402

_DECLINE = "validate_spec.py <dir> --decline-pending"
_RESTORE = "validate_spec.py <dir> --restore-anchor"


def _write_marker(root: Path, data) -> None:
    sdd = root / ".sdd"
    sdd.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data)
    (sdd / "pending-review.json").write_text(text, encoding="utf-8")


def _entry(h: str, anchor: int) -> dict:
    return {"hash": h, "old_hash": None, "source": "t", "stamped_at": "2026-12-01T00:00:00+00:00",
            "stamped_at_pass": anchor}


def _close_record(h: str) -> dict:
    return {"hash": h, "old_hash": None, "source": "claude-edit",
            "stamped_at": "2026-12-01T00:00:00+00:00", "stamped_at_pass": 2,
            "closed_at": "2026-12-01T00:01:00+00:00", "kind": "not-significant",
            "reason": "typo fix"}


def _fixture(root: Path, name: str) -> str:
    """Build fixture `name` under `root`; return the path prefix to read."""
    h1, h2 = _hex(16), _hex(16, "b2")
    if name == "satisfied":
        _put(root, "specs/f/spec.md", _doc_with_tag(2, h1[:8]))
        _write_marker(root, {"schemaVersion": 1, "pending": {"specs/f/spec.md": _entry(h1, 1)}})
        return "specs/f"
    if name == "still-pending":
        _put(root, "specs/f/spec.md", _doc_with_tag(2, h2[:8]))
        _write_marker(root, {"schemaVersion": 1, "pending": {"specs/f/spec.md": _entry(h1, 1)}})
        return "specs/f"
    if name == "unsatisfiable":
        _put(root, "specs/f/spec.md", _doc_with_tag(1, h1[:8]))
        _write_marker(root, {"schemaVersion": 1, "pending": {"specs/f/spec.md": _entry(h1, 1)}})
        return "specs/f"
    if name == "hostile-key":
        _write_marker(root, {"schemaVersion": 1, "pending": {"../../etc/passwd": _entry(h1, 0)}})
        return "."
    if name == "stranded":
        _put(root, "specs/f/spec.md", _doc_with_tag(2, h1[:8]))
        _write_marker(root, {"schemaVersion": 1, "pending": {"specs/gone/spec.md": _entry(h1, 0)}})
        return "specs/f"
    if name == "corrupt":
        _write_marker(root, "{not valid json")
        return "specs/f"
    if name == "mixed-other-scope":
        _put(root, "specs/f/spec.md", _doc_with_tag(2, h1[:8]))
        _put(root, "specs/g/spec.md", _doc_with_tag(2, h1[:8]))
        _write_marker(root, {"schemaVersion": 1, "pending": {
            "specs/f/spec.md": _entry(h1, 1), "specs/g/spec.md": _entry(h2, 1)}})
        return "specs"
    if name == "unknown-schema":
        _write_marker(root, {"schemaVersion": 99, "pending": {}})
        return "specs/f"
    if name == "close-record":
        _put(root, "specs/f/spec.md", _doc_with_tag(2, h1[:8]))
        _write_marker(root, {"schemaVersion": 1, "pending": {},
                             "closed": {"specs/f/spec.md": _close_record(h1)}})
        return "specs/f"
    raise KeyError(name)


_FIXTURES = ["satisfied", "still-pending", "unsatisfiable", "hostile-key", "stranded",
             "corrupt", "mixed-other-scope", "unknown-schema", "close-record"]


def _checks(result, root: "Path | None" = None) -> list:
    """(name, severity, detail) triples, in order; `root` is replaced by
    `<root>` so two copies of one fixture compare equal."""
    def norm(text: str) -> str:
        return text.replace(str(root), "<root>") if root is not None else text
    return [(name, str(sev), norm(detail)) for name, sev, detail in result.checks]


def _pair(tmp_path: Path, name: str):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    prefix = _fixture(a, name)
    shutil.copytree(a, b)
    return a, b, prefix


def _readout(root: Path, prefix: str):
    return pr.pending_review_readout(root, prefix, decline_cmd=_DECLINE, restore_cmd=_RESTORE,
                                     running_tier="sdd")


def _reconcile(root: Path, prefix: str):
    return pr.reconcile_to_result(root, prefix, decline_cmd=_DECLINE, restore_cmd=_RESTORE,
                                  running_tier="sdd")


@pytest.mark.parametrize("name", _FIXTURES)
def test_readout_matches_reconcile_to_result(tmp_path, name):
    a, b, prefix = _pair(tmp_path, name)
    assert _checks(_readout(a, prefix), a) == _checks(_reconcile(b, prefix), b)


@pytest.mark.parametrize("name", _FIXTURES)
def test_readout_leaves_marker_byte_identical(tmp_path, name):
    root = tmp_path / "p"
    root.mkdir()
    prefix = _fixture(root, name)
    before = _strict_tree(root)
    _readout(root, prefix)
    assert _strict_tree(root) == before


@pytest.mark.parametrize("name", ["corrupt", "unknown-schema"])
def test_readout_corrupt_and_unknown_schema_give_single_fail(tmp_path, name):
    a, b, prefix = _pair(tmp_path, name)
    got = _checks(_readout(a, prefix), a)
    assert got == _checks(_reconcile(b, prefix), b)
    assert len(got) == 1 and got[0][0] == "pending-review" and got[0][1] == str(bc.Severity.FAIL)


def _non_object(root: Path, key: str) -> None:
    _put(root, "specs/f/spec.md", _doc_with_tag(2, _hex(8)))
    _write_marker(root, {"schemaVersion": 1, "pending": {key: "not-an-object"}})


def test_readout_non_object_entry_in_scope_raises_like_reconcile(tmp_path):
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        _non_object(tmp_path / sub, "specs/f/spec.md")
    with pytest.raises(Exception) as ra:
        _readout(tmp_path / "a", "specs/f")
    with pytest.raises(Exception) as rb:
        _reconcile(tmp_path / "b", "specs/f")
    assert type(ra.value) is type(rb.value)


def test_readout_non_object_entry_out_of_scope_matches_reconcile(tmp_path):
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        _non_object(tmp_path / sub, "specs/other/spec.md")
    a, b = tmp_path / "a", tmp_path / "b"
    assert _checks(_readout(a, "specs/f"), a) == _checks(_reconcile(b, "specs/f"), b)


def test_readout_reports_close_record_pass_lines(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    prefix = _fixture(root, "close-record")
    got = _checks(_readout(root, prefix))
    assert len(got) == 1 and got[0][1] == str(bc.Severity.PASS) and "specs/f/spec.md" in got[0][2]


def test_readout_creates_and_removes_nothing(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    prefix = _fixture(root, "satisfied")
    (root / ".sdd" / "pending-review.lock").write_text("", encoding="utf-8")
    (root / ".sdd" / "x123.tmp").write_text("t", encoding="utf-8")
    before = _strict_tree(root)
    _readout(root, prefix)
    assert _strict_tree(root) == before


def test_readout_without_marker_is_empty_and_writes_nothing(tmp_path):
    before = _strict_tree(tmp_path)
    assert _checks(_readout(tmp_path, "specs/f")) == []
    assert _strict_tree(tmp_path) == before


# ---------------------------------------------------------------------------
# T7: pre_panel classification and rendering (I5, I7, DM6)
# ---------------------------------------------------------------------------

import ast  # noqa: E402


def _pp():
    import pre_panel
    return pre_panel


def _vr(*checks):
    """A ValidationResult from (name, 'pass'|'warn'|'fail', detail) triples."""
    r = bc.ValidationResult()
    for name, kind, detail in checks:
        r.add(name, kind == "pass", detail, warn_only=(kind == "warn"))
    return r


_LABELS = {"spec": "Spec (spec.md)", "design": "Design (design.md)", "tasks": "Tasks (tasks.md)",
           "pending-review": "Pending-review"}


def _classify(phase_results, under_review, pending=None, file_name="02_design.md"):
    pp = _pp()
    return pp.classify_pre_panel(phase_results, pending or bc.ValidationResult(), under_review,
                                 _LABELS, file_name)


def _klasses(report, phase=None):
    return [(i.check_name, i.klass) for i in report.items if phase is None or i.phase_key == phase]


def test_classify_rule1_panel_not_run_is_expected():
    rep = _classify([("design", _vr(("design.md 'Panel Review' shows the panel has run", "fail", "")))], "design")
    assert _klasses(rep) == [("design.md 'Panel Review' shows the panel has run", "EXPECTED")]


def test_classify_panel_section_empty_is_drafter():
    rep = _classify([("design", _vr(("design.md 'Panel Review' section has content", "fail", "")))], "design")
    assert _klasses(rep)[0][1] == "DRAFTER"


@pytest.mark.parametrize("name", [
    "previous phase (spec.md) is approved",
    "previous phase (spec.md) has not been modified since approval",
    "previous phase (spec.md) hash basis is current",
    "previous phase (spec.md) approval hash present",
    "previous phase (spec.md) has Approval section",
    "Previous phase (spec.md) approved before this phase",
    "previous phase (spec.md) upstream binding current",
    "design.md upstream binding current",
    "Previous phase (spec.md) exists",
    "design.md has no unresolved open questions",
    "design.md has no [TBD] decisions",
    "design.md has no unresolved panel concerns",
])
def test_classify_rule2_user_patterns(name):
    rep = _classify([("design", _vr((name, "fail", "x")))], "design")
    assert _klasses(rep) == [(name, "USER")]


def test_user_patterns_borrow_approval_state_patterns_by_reference():
    pp = _pp()
    borrowed = {id(e.name) for e in pp.USER_KEY_PATTERNS}
    assert all(id(p) in borrowed for p in bc.APPROVAL_STATE_KEY_PATTERNS)


def test_classify_plan_binding_detail_scoping_for_spec():
    name = "spec.md PLAN feature identifier resolves"
    no_plan = _classify([("spec", _vr((name, "fail", "spec claims F3 binding but no blueprint/PLAN.md exists")))], "spec")
    not_found = _classify([("spec", _vr((name, "fail", "PLAN feature identifier F3 not found in blueprint/PLAN.md Feature Breakdown")))], "spec")
    assert _klasses(no_plan)[0][1] == "USER"
    assert _klasses(not_found)[0][1] == "DRAFTER"


@pytest.mark.parametrize("name", ["spec.md PLAN feature identifier resolves",
                                  "spec.md PLAN feature identifier line",
                                  "spec.md PLAN feature identifier coherence"])
def test_classify_spec_plan_identifier_prefix_user_under_tasks(name):
    rep = _classify([("tasks", _vr((name, "fail", "PLAN feature identifier F3 not found")))], "tasks")
    assert _klasses(rep)[0][1] == "USER"
    rep_d = _classify([("design", _vr((name, "fail", "PLAN feature identifier F3 not found")))], "design")
    assert _klasses(rep_d)[0][1] == "DRAFTER"


def test_classify_rule3_other_fail_is_drafter():
    rep = _classify([("design", _vr(("design.md exists", "fail", ""), ("design.md has 'Risks' section", "fail", "")))], "design")
    assert [k for _, k in _klasses(rep)] == ["DRAFTER", "DRAFTER"]


def test_classify_rule4_upstream_and_readout_fail_is_user():
    pending = _vr(("pending-review", "fail", "upstream panel re-review pending for specs/x/03_tasks.md"))
    rep = _classify([("spec", _vr(("spec.md 'Panel Review' shows the panel has run", "fail", ""),
                                  ("spec.md has 'Objective' section", "fail", ""))),
                     ("design", _vr(("design.md exists", "pass", "")))], "design", pending)
    assert _klasses(rep, "spec") == [("spec.md 'Panel Review' shows the panel has run", "USER"),
                                     ("spec.md has 'Objective' section", "USER")]
    assert _klasses(rep, "pending-review") == [("pending-review", "USER")]


def test_classify_user_warn_counted_in_user_items_not_warns():
    rep = _classify([("design", _vr(("design.md upstream binding current", "warn", "unbound"),
                                    ("design.md SHA-shaped token at line 3", "warn", "x")))], "design")
    items = {i.check_name: i for i in rep.items}
    assert items["design.md upstream binding current"].klass == "USER"
    assert items["design.md upstream binding current"].warn is True
    assert items["design.md SHA-shaped token at line 3"].klass == "WARN"
    text, _ = _pp().render_pre_panel(rep, use_json=False)
    assert text.splitlines()[-1].endswith("drafter-fails=0 user-items=1 warns=1 expected=0")


def test_classify_upstream_warn_printed_not_counted():
    pending = _vr(("pending-review", "warn", "STRANDED-OBLIGATION x"), ("pending-review", "pass", "closed"))
    rep = _classify([("spec", _vr(("spec.md altitude: call-syntax at line 9", "warn", "r"))),
                     ("design", _vr(("design.md exists", "pass", "")))], "design", pending)
    text, code = _pp().render_pre_panel(rep, use_json=False)
    assert "[WARN] spec.md altitude: call-syntax at line 9" in text
    assert "[WARN] pending-review" in text
    assert text.splitlines()[-1] == "PRE-PANEL: 02_design.md drafter-fails=0 user-items=0 warns=0 expected=0"
    assert code == 0


def _mixed_report():
    pending = _vr(("pending-review", "fail", "obligation"))
    return _classify([
        ("spec", _vr(("spec.md exists", "pass", ""))),
        ("design", _vr(("design.md 'Panel Review' shows the panel has run", "fail", ""),
                       ("design.md has 'Risks' section", "fail", ""),
                       ("design.md SHA-shaped token at line 2", "warn", "t"))),
    ], "design", pending)


@pytest.mark.parametrize("checks,status", [
    ([("design.md has 'Risks' section", "fail", "")], "FAILED"),
    ([("design.md has no [TBD] decisions", "fail", "")], "ATTENTION"),
    ([("design.md SHA-shaped token at line 2", "warn", "t")], "PASSED (with warnings)"),
    ([("design.md exists", "pass", ""), ("design.md 'Panel Review' shows the panel has run", "fail", "")], "PASSED"),
])
def test_render_phase_status_values(checks, status):
    rep = _classify([("design", _vr(*checks))], "design")
    text, _ = _pp().render_pre_panel(rep, use_json=False)
    assert f"Design (design.md): {status}" in text
    data = json.loads(_pp().render_pre_panel(rep, use_json=True)[0])
    assert data["phases"]["design"]["status"] == status


def test_render_strips_escape_and_control_characters():
    pp = _pp()
    bad = "x\x1b[31mred\x1b[0m\x07bell\nnext"
    rep = _classify([("design", _vr((f"design.md {bad}", "fail", bad)))], "design")
    text, _ = pp.render_pre_panel(rep, use_json=False)
    assert "\x1b" not in text and "\x07" not in text
    assert sum(1 for l in text.splitlines() if "bell" in l) == 1
    raw = pp.render_pre_panel(rep, use_json=True)[0]

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                yield from walk(x)
        elif isinstance(v, list):
            for x in v:
                yield from walk(x)
        elif isinstance(v, str):
            yield v
    for s in walk(json.loads(raw)):
        assert not any(ord(c) < 32 or c == "\x7f" for c in s), s


def test_render_json_shape_and_derived_status():
    pp = _pp()
    data = json.loads(pp.render_pre_panel(_mixed_report(), use_json=True)[0])
    assert set(data) == {"under_review", "phases", "pending_review", "summary"}
    assert data["under_review"] == "design"
    design = {c["name"]: c for c in data["phases"]["design"]["checks"]}
    assert design["design.md 'Panel Review' shows the panel has run"]["status"] == "FAIL"
    assert design["design.md 'Panel Review' shows the panel has run"]["klass"] == "EXPECTED"
    assert design["design.md has 'Risks' section"]["status"] == "FAIL"
    assert design["design.md SHA-shaped token at line 2"]["status"] == "WARN"
    assert data["pending_review"] == [{"name": "pending-review", "status": "FAIL", "detail": "obligation", "klass": "USER"}]
    assert data["summary"] == {"drafter_fails": 1, "user_items": 1, "warns": 1, "expected": 1}
    empty = json.loads(pp.render_pre_panel(_classify([("design", _vr(("design.md exists", "pass", "")))], "design"),
                                           use_json=True)[0])
    assert empty["pending_review"] == []


def test_render_pre_panel_line_counts():
    text, code = _pp().render_pre_panel(_mixed_report(), use_json=False)
    assert text.splitlines()[-1] == "PRE-PANEL: 02_design.md drafter-fails=1 user-items=1 warns=1 expected=1"
    assert "[EXPECTED] design.md 'Panel Review' shows the panel has run" in text
    assert "[DRAFTER] design.md has 'Risks' section" in text
    assert "[USER] pending-review" in text
    assert code == 1


def test_pre_panel_imports_no_validator():
    tree = ast.parse((_SCRIPTS / "pre_panel.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    assert not names & {"validate_spec", "validate_blueprint"}
    assert names & {"blueprint_common"} and names & {"approval_records"}


# ---------------------------------------------------------------------------
# T8: --pre-panel in validate_spec.py (I7, AD12)
# ---------------------------------------------------------------------------

from content_hash import compute_content_hash  # noqa: E402

_SPEC = '# Spec: X\n\n**PLAN feature identifier:** `n/a`\n\n## Objective\n\nMake x work for users.\n\n## Requirements\n\n### R1: Do x\n\nAs a user, I want x, so that y.\n\n**Acceptance Criteria:**\n\n- GIVEN a thing\n  WHEN x runs\n  THEN y happens\n\n## Project Structure\n\n- `x.md` — the thing\n\n## Boundaries\n\n- **Always do:** x\n- **Ask first:** y\n- **Never do:** z\n\n## Success Criteria\n\n- [ ] x works\n\n## Open Questions\n\nNone.\n\n## Panel Review\n\n### Trajectory\n\n| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n|------|------|-------|-------------|-----------|----------|--------|-------|\n\n### Sealed dispositions\n\n### Deferred dispositions\n\n### Latest pass detail\n\n| Severity | Source | Concern | Disposition | Notes |\n|----------|--------|---------|-------------|-------|\n\n## Approval\n\n- [ ] Approved to proceed to next phase\n- **Content Hash:** `pending`\n'
_DESIGN = '# Design: X\n\n## Goals and Non-Goals\n\nContent for Goals and Non-Goals.\n\n## Architecture Decisions\n\nContent for Architecture Decisions.\n\n## Component Design\n\nContent for Component Design.\n\n## Data Models\n\nContent for Data Models.\n\n## Interfaces\n\n```python\ndef run(x: int) -> str: ...\n```\n\n## Error Handling\n\nContent for Error Handling.\n\n## Testing Strategy\n\nContent for Testing Strategy.\n\n## File Structure\n\nContent for File Structure.\n\n## Dependencies\n\nContent for Dependencies.\n\n## Integration Points\n\nContent for Integration Points.\n\n## Risks\n\nContent for Risks.\n\n## Implementation Sequence\n\nContent for Implementation Sequence.\n\n## Open Questions\n\nNone.\n\n## Panel Review\n\n### Trajectory\n\n| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n|------|------|-------|-------------|-----------|----------|--------|-------|\n\n### Sealed dispositions\n\n### Deferred dispositions\n\n### Latest pass detail\n\n| Severity | Source | Concern | Disposition | Notes |\n|----------|--------|---------|-------------|-------|\n\n## Approval\n\n- [ ] Approved to proceed to next phase\n- **Content Hash:** `pending`\n'
_TASKS = '# Tasks: X\n\n## Summary\n\n| Task | Description | Requirement | Dependencies | Parallel | Status |\n|------|-------------|-------------|--------------|----------|--------|\n| T1 | Do x | R1 | None | No | Not Started |\n\n### - [ ] T1: Do x\n\n- **Requirement:** R1\n- **Description:** Do x.\n- **Files:**\n  - Modify: `x.md`\n- **Dependencies:** None\n- **Parallel:** No\n- **Acceptance Criteria:**\n  - GIVEN a thing\n    WHEN x runs\n    THEN y happens\n- **Tests:** none required (Markdown only)\n- **Verification:** `test -f x.md`\n\n## Open Questions\n\nNone.\n\n## Panel Review\n\n### Trajectory\n\n| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n|------|------|-------|-------------|-----------|----------|--------|-------|\n\n### Sealed dispositions\n\n### Latest pass detail\n\n| Severity | Source | Concern | Disposition | Notes |\n|----------|--------|---------|-------------|-------|\n\n## Approval\n\n- [ ] Approved to proceed to implementation\n- **Content Hash:** `pending`\n'
_ROW = "| 1 | 2026-12-01 | 0 | 0 | 0 | 0 | 0 | converged (0 HIGH) |\n"
_SEP = "|------|------|-------|-------------|-----------|----------|--------|-------|\n"


def _with_row(text: str) -> str:
    """Give an artifact the converged Trajectory row a finished panel leaves."""
    return text.replace(_SEP, _SEP + _ROW, 1)


def _stamp(text: str) -> str:
    """Tick the approval box and stamp the matching content hash."""
    text = re.sub(r"- \[ \] Approved", "- [x] Approved", text, count=1)
    return text.replace("`pending`", f"`{compute_content_hash(text)}`", 1)


def _sdd(root: Path, name: str = "x", **docs: "str | None") -> Path:
    """Write a spec dir under `root`; a None doc is omitted."""
    d = root / "specs" / name
    d.mkdir(parents=True, exist_ok=True)
    for stem, text in docs.items():
        if text is not None:
            (d / f"{stem}.md").write_text(text, encoding="utf-8")
    return d


def _pp_run(d: Path, phase: str, *extra: str, root: "Path | None" = None):
    cwd = root or d.parents[1]
    return _run(_VS, str(d), "--language", "python", "--pre-panel", phase, *extra, cwd=cwd)


def _pre_line(out: str) -> str:
    return [l for l in out.splitlines() if l.startswith("PRE-PANEL:")][-1]


def test_pre_panel_spec_fresh_template_expected_only(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _SPEC})
    r = _pp_run(d, "spec")
    assert "[EXPECTED] spec.md 'Panel Review' shows the panel has run" in r.stdout
    assert _pre_line(r.stdout) == "PRE-PANEL: 01_spec.md drafter-fails=0 user-items=0 warns=0 expected=1"
    assert r.returncode == 0
    assert r.stdout.startswith("Validating: ")
    assert "Language:   python (from flag)" in r.stdout


_APPROVED_SPEC = _stamp(_with_row(_SPEC))


def _design_user_case(case: str):
    spec, design = _APPROVED_SPEC, _DESIGN
    if case == "unapproved-spec":
        spec = _with_row(_SPEC)
    elif case == "edited-spec":
        spec = _APPROVED_SPEC.replace("Make x work", "Make x really work")
    elif case == "missing-spec":
        spec = None
    elif case == "open-question":
        design = _DESIGN.replace("## Open Questions\n\nNone.", "## Open Questions\n\n- [ ] Q1: which store?")
    elif case == "tbd":
        design = _DESIGN.replace("Content for Risks.", "[TBD] pick a store.")
    elif case == "panel-concern":
        design = _DESIGN.replace(
            "|----------|--------|---------|-------------|-------|\n",
            "|----------|--------|---------|-------------|-------|\n"
            "| [HIGH] | architect | [contract] x | User input needed | ask |\n", 1)
    return spec, design


@pytest.mark.parametrize("case", ["unapproved-spec", "edited-spec", "missing-spec",
                                  "open-question", "tbd", "panel-concern"])
def test_pre_panel_design_user_items(tmp_path, case):
    root = _project(tmp_path)
    spec, design = _design_user_case(case)
    d = _sdd(root, **{"01_spec": spec, "02_design": design})
    r = _pp_run(d, "design")
    assert "[USER]" in r.stdout, r.stdout
    assert "Design (design.md): ATTENTION" in r.stdout, r.stdout
    assert "drafter-fails=0" in _pre_line(r.stdout)
    assert int(re.search(r"user-items=(\d+)", _pre_line(r.stdout)).group(1)) >= 1
    assert r.returncode == 0


def test_pre_panel_design_unbound_upstream_warn_is_user(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _APPROVED_SPEC, "02_design": _stamp(_with_row(_DESIGN))})
    r = _pp_run(d, "design")
    assert "[USER] design.md upstream binding current" in r.stdout, r.stdout
    line = _pre_line(r.stdout)
    assert "user-items=1" in line and "warns=0" in line


_PLAN = (
    "# Plan\n\n## Feature Breakdown\n\n### - [ ] F1: Other\n\nx\n\n"
    "## Approval\n\n- [ ] Approved\n- **Content Hash:** `pending`\n"
)


def _bound(text: str) -> str:
    return text.replace("**PLAN feature identifier:** `n/a`", "**PLAN feature identifier:** `F3`")


def test_pre_panel_spec_plan_binding_without_plan_is_user(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, "F3-x", **{"01_spec": _bound(_SPEC)})
    r = _pp_run(d, "spec")
    assert "[USER] spec.md PLAN feature identifier resolves" in r.stdout, r.stdout
    assert r.returncode == 0


@pytest.mark.parametrize("with_plan", [False, True])
def test_pre_panel_tasks_plan_binding_counted_twice(tmp_path, with_plan):
    root = _project(tmp_path)
    if with_plan:
        _put(root, "blueprint/PLAN.md", _PLAN)
    d = _sdd(root, "F3-x", **{"01_spec": _stamp(_with_row(_bound(_SPEC))),
                              "02_design": _stamp(_with_row(_DESIGN)), "03_tasks": _TASKS})
    r = _pp_run(d, "tasks")
    tagged = [l for l in r.stdout.splitlines() if "[USER] spec.md PLAN feature identifier resolves" in l]
    assert len(tagged) == 2, r.stdout


def test_pre_panel_spec_unknown_plan_identifier_is_drafter(tmp_path):
    root = _project(tmp_path)
    _put(root, "blueprint/PLAN.md", _PLAN)
    d = _sdd(root, "F3-x", **{"01_spec": _bound(_SPEC)})
    r = _pp_run(d, "spec")
    assert "[DRAFTER] spec.md PLAN feature identifier resolves" in r.stdout, r.stdout
    assert r.returncode == 1


def test_pre_panel_missing_section_is_drafter_exit_1(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _SPEC.replace("## Boundaries", "## Limits")})
    r = _pp_run(d, "spec")
    assert "[DRAFTER] spec.md has 'Boundaries' section" in r.stdout, r.stdout
    assert "Spec (spec.md): FAILED" in r.stdout
    assert r.returncode == 1


def test_pre_panel_upstream_fail_and_pending_obligation_are_user(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _with_row(_SPEC).replace("## Boundaries", "## Limits"),
                      "02_design": _DESIGN})
    _write_marker(root, {"schemaVersion": 1, "pending": {
        "specs/x/02_design.md": _entry(_hex(16), 1)}})
    r = _pp_run(d, "design")
    assert "[USER] spec.md has 'Boundaries' section" in r.stdout, r.stdout
    assert "[USER] pending-review" in r.stdout
    assert "Pending-review: ATTENTION" in r.stdout
    assert r.returncode == 0


def test_pre_panel_design_does_not_validate_downstream_tasks(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _APPROVED_SPEC, "02_design": _DESIGN,
                      "03_tasks": _TASKS.replace("## Summary", "## Overview")})
    r = _pp_run(d, "design")
    assert "Tasks (tasks.md)" not in r.stdout
    assert "tasks.md" not in r.stdout.replace("03_tasks", "")


def test_pre_panel_missing_artifact_under_review_is_drafter(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root)
    r = _pp_run(d, "design")
    assert "[DRAFTER] design.md exists" in r.stdout, r.stdout
    assert "Spec (spec.md)" not in r.stdout
    assert r.returncode == 1


def test_pre_panel_stranded_obligation_warn_not_counted(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _SPEC})
    _write_marker(root, {"schemaVersion": 1, "pending": {"specs/gone/01_spec.md": _entry(_hex(16), 0)}})
    r = _pp_run(d, "spec")
    assert "[WARN] pending-review" in r.stdout, r.stdout
    assert "warns=0" in _pre_line(r.stdout)


def test_pre_panel_clean_fresh_artifact_has_no_user_or_drafter(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _APPROVED_SPEC, "02_design": _DESIGN})
    r = _pp_run(d, "design")
    assert _pre_line(r.stdout) == "PRE-PANEL: 02_design.md drafter-fails=0 user-items=0 warns=0 expected=1", r.stdout
    assert r.returncode == 0


def test_pre_panel_json_output_on_mixed_prefix_dir(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _APPROVED_SPEC, "design": _DESIGN})
    r = _pp_run(d, "design", "--output", "json")
    start = r.stdout.index("{")
    assert r.stdout[:start].strip(), "the mixed-state WARN line precedes the object"
    data = json.loads(r.stdout[start:])
    assert data["under_review"] == "design"
    assert data["summary"]["expected"] == 1
    assert "Validating:" not in r.stdout


def test_pre_panel_non_default_phase_exits_2(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _SPEC})
    r = _pp_run(d, "spec", "--phase", "design")
    assert r.returncode == 2


def test_pre_panel_undecodable_artifact_exits_3(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root)
    (d / "01_spec.md").write_bytes(b"# Spec\n\xff\xfe\xfa broken\n")
    r = _pp_run(d, "spec")
    assert r.returncode == 3, r.stdout + r.stderr
    assert r.stdout.strip().splitlines()[-1].startswith("error: --pre-panel could not validate (")
    assert "PRE-PANEL:" not in r.stdout


def test_pre_panel_non_object_marker_entry_exits_3(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _SPEC})
    _write_marker(root, {"schemaVersion": 1, "pending": {"specs/x/01_spec.md": "nope"}})
    r = _pp_run(d, "spec")
    assert r.returncode == 3
    assert "PRE-PANEL:" not in r.stdout


def test_pre_panel_non_object_marker_entry_out_of_scope_no_exit_3(tmp_path):
    root = _project(tmp_path)
    d = _sdd(root, **{"01_spec": _SPEC})
    _write_marker(root, {"schemaVersion": 1, "pending": {"specs/other/01_spec.md": "nope"}})
    r = _pp_run(d, "spec")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PRE-PANEL:" in r.stdout


def test_pre_panel_emits_no_stray_or_gitignore_advisory(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    d = _sdd(root, **{"01_spec": _SPEC})
    (d / ".sdd").mkdir()  # a stray .sdd/ inside the spec dir
    plain = _run(_VS, str(d), "--language", "python", cwd=root)
    pre = _pp_run(d, "spec")
    advisory = [l for l in plain.stdout.splitlines() if l.startswith("WARNING")]
    assert advisory, plain.stdout  # the fixture does draw the advisories
    for line in advisory:
        assert line not in pre.stdout


# ---------------------------------------------------------------------------
# T9: --pre-panel in validate_blueprint.py; no-write proofs (R9, R10)
# ---------------------------------------------------------------------------

_BP_REFS = _SKILLS / "project-blueprint" / "references"


def _bp_template(name: str) -> str:
    """A fresh blueprint artifact from its shipped template: the sample open
    questions removed and, for PLAN, the sample Cross-Feature Contracts
    section (it names a feature the sample breakdown lacks) dropped."""
    text = (_BP_REFS / f"{name}-template.md").read_text(encoding="utf-8")
    text = re.sub(r"^- \[ \] Q\d+:.*$", "", text, flags=re.M)
    if name == "plan":
        text = re.sub(r"^## Cross-Feature Contracts\n.*?(?=^## )", "", text, flags=re.M | re.S)
    return text


_SCOPE_T = _bp_template("scope")
_ARCH_T = _bp_template("architecture")
_PLAN_T = _bp_template("plan")


def _bp(root: Path, **docs: "str | None") -> Path:
    d = root / "blueprint"
    d.mkdir(parents=True, exist_ok=True)
    for stem, text in docs.items():
        if text is not None:
            (d / f"{stem}.md").write_text(text, encoding="utf-8")
    return d


def _bp_run(d: Path, phase: str, *extra: str):
    return _run(_VB, str(d), "--pre-panel", phase, *extra, cwd=d.parent)


def test_pre_panel_blueprint_scope_fresh_template_expected_only(tmp_path):
    root = _project(tmp_path)
    d = _bp(root, **{"01_SCOPE": _SCOPE_T})
    r = _bp_run(d, "scope")
    assert _pre_line(r.stdout) == "PRE-PANEL: 01_SCOPE.md drafter-fails=0 user-items=0 warns=0 expected=1", r.stdout
    assert "[EXPECTED] SCOPE.md 'Panel Review' shows the panel has run" in r.stdout
    assert r.stdout.startswith("Validating: ")
    assert r.returncode == 0


def test_pre_panel_architecture_unapproved_scope_is_user(tmp_path):
    root = _project(tmp_path)
    d = _bp(root, **{"01_SCOPE": _with_row(_SCOPE_T), "02_ARCHITECTURE": _ARCH_T})
    r = _bp_run(d, "architecture")
    assert "[USER] previous phase (SCOPE.md) is approved" in r.stdout, r.stdout
    assert "Architecture (ARCHITECTURE.md): ATTENTION" in r.stdout
    assert r.returncode == 0


def test_pre_panel_blueprint_missing_section_is_drafter(tmp_path):
    root = _project(tmp_path)
    d = _bp(root, **{"01_SCOPE": _stamp(_with_row(_SCOPE_T)),
                     "02_ARCHITECTURE": _ARCH_T.replace("## Risks", "## Hazards")})
    r = _bp_run(d, "architecture")
    assert "[DRAFTER] ARCHITECTURE.md has 'Risks' section" in r.stdout, r.stdout
    assert r.returncode == 1


def test_pre_panel_blueprint_language_flag_exits_2(tmp_path):
    root = _project(tmp_path)
    d = _bp(root, **{"01_SCOPE": _SCOPE_T})
    assert _bp_run(d, "scope", "--language", "python").returncode == 2


def test_pre_panel_blueprint_json_shape(tmp_path):
    root = _project(tmp_path)
    d = _bp(root, **{"01_SCOPE": _stamp(_with_row(_SCOPE_T)),
                     "02_ARCHITECTURE": _stamp(_with_row(_ARCH_T)), "03_PLAN": _PLAN_T})
    r = _bp_run(d, "plan", "--output", "json")
    data = json.loads(r.stdout)
    assert data["under_review"] == "plan"
    assert list(data["phases"]) == ["scope", "architecture", "plan"]
    assert data["summary"] == {"drafter_fails": 0, "user_items": 0, "warns": 0, "expected": 1}
    assert r.returncode == 0


def _tier_case(root: Path, tier: str):
    if tier == "sdd":
        return _sdd(root, **{"01_spec": _SPEC}), lambda d: _pp_run(d, "spec")
    return _bp(root, **{"01_SCOPE": _SCOPE_T}), lambda d: _bp_run(d, "scope")


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_pre_panel_leaves_other_obligations_marker_byte_identical(tmp_path, tier):
    root = _project(tmp_path)
    d, run = _tier_case(root, tier)
    _put(root, "specs/other/01_spec.md", _doc_with_tag(2, _hex(8)))
    _write_marker(root, {"schemaVersion": 1, "pending": {"specs/other/01_spec.md": _entry(_hex(16), 1)}})
    before = _strict_tree(root)
    r = run(d)
    assert "PRE-PANEL:" in r.stdout, r.stdout + r.stderr
    assert _strict_tree(root) == before


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_pre_panel_leaves_preexisting_lock_and_tmp_untouched(tmp_path, tier):
    root = _project(tmp_path)
    d, run = _tier_case(root, tier)
    _write_marker(root, {"schemaVersion": 1, "pending": {}})
    (root / ".sdd" / "pending-review.lock").write_text("", encoding="utf-8")
    (root / ".sdd" / "abc.tmp").write_text("t", encoding="utf-8")
    before = _strict_tree(root)
    assert "PRE-PANEL:" in run(d).stdout
    assert _strict_tree(root) == before


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_pre_panel_without_sdd_creates_nothing(tmp_path, tier):
    root = _project(tmp_path)
    d, run = _tier_case(root, tier)
    before = _strict_tree(root)
    assert "PRE-PANEL:" in run(d).stdout
    assert _strict_tree(root) == before


# ---------------------------------------------------------------------------
# T10: DR6 pattern-drift guards and the clean-fresh class table
# ---------------------------------------------------------------------------

from content_hash import compute_content_hash_v2  # noqa: E402


def _json_checks(r) -> list:
    """Every (phase, name, detail, klass) of one `--pre-panel --output json` run."""
    data = json.loads(r.stdout[r.stdout.index("{"):])
    out = [(k, c["name"], c["detail"], c["klass"]) for k, ph in data["phases"].items() for c in ph["checks"]]
    out += [("pending-review", c["name"], c["detail"], c["klass"]) for c in data["pending_review"]]
    return out


def _stamp_v2(text: str) -> str:
    """An approval stamped under the older v2 basis: a pure-basis-migration state."""
    text = re.sub(r"- \[ \] Approved", "- [x] Approved", text, count=1)
    text = text.replace("- **Content Hash:** `pending`", "- **Content Hash:** `pending`\n- **Hash basis:** v2", 1)
    return text.replace("`pending`", f"`{compute_content_hash_v2(text)}`", 1)


def _superseded_design(spec_approved: str) -> str:
    """An approved design bound to an older spec hash than the spec now holds."""
    design = _with_row(_DESIGN).replace(
        "- **Content Hash:**",
        f"- **Upstream binding:** `spec.md` @ `{_hex(16, 'c3')}`\n- **Content Hash:**", 1)
    return _stamp(design)


def _emitting_runs(tmp_path: Path) -> list:
    """Fixture runs that, between them, emit every name the pattern tables name."""
    cases = [
        # unbound-upstream WARN; predecessor approval names; EXPECTED
        ({"01_spec": _APPROVED_SPEC, "02_design": _stamp(_with_row(_DESIGN)), "03_tasks": _TASKS}, "tasks", "x"),
        # approval hash present
        ({"01_spec": _with_row(_SPEC).replace("- [ ] Approved", "- [x] Approved").replace(
            "- **Content Hash:** `pending`\n", ""), "02_design": _DESIGN}, "design", "x"),
        # hash basis is current
        ({"01_spec": _stamp_v2(_with_row(_SPEC)), "02_design": _DESIGN}, "design", "x"),
        # previous phase (design.md) upstream binding current (superseded)
        ({"01_spec": _APPROVED_SPEC, "02_design": _superseded_design(_APPROVED_SPEC), "03_tasks": _TASKS},
         "tasks", "x"),
        # Previous phase exists; open questions; TBD; panel concerns
        ({"02_design": _design_user_case("open-question")[1]}, "design", "x"),
        ({"01_spec": _APPROVED_SPEC, "02_design": _design_user_case("tbd")[1]}, "design", "x"),
        ({"01_spec": _APPROVED_SPEC, "02_design": _design_user_case("panel-concern")[1]}, "design", "x"),
        # PLAN binding with no PLAN (detail entry), and the prefix entry under tasks
        ({"01_spec": _stamp(_with_row(_bound(_SPEC))), "02_design": _stamp(_with_row(_DESIGN)),
          "03_tasks": _TASKS}, "tasks", "F3-x"),
    ]
    checks = []
    for i, (docs, phase, name) in enumerate(cases):
        root = tmp_path / f"p{i}"
        (root / ".git").mkdir(parents=True)
        d = _sdd(root, name, **docs)
        checks += _json_checks(_pp_run(d, phase, "--output", "json"))
    return checks


def test_every_pattern_entry_matches_an_emitted_check(tmp_path):
    pp = _pp()
    emitted = _emitting_runs(tmp_path)
    for entry in (*pp.EXPECTED_KEY_PATTERNS, *pp.USER_KEY_PATTERNS):
        hits = [(n, d) for _k, n, d, _c in emitted
                if entry.name.match(n) and (entry.detail is None or entry.detail.search(d))]
        assert hits, f"no emitted check matches {entry.name.pattern!r} / {entry.detail and entry.detail.pattern!r}"


def test_approval_state_patterns_cover_rule2_names(tmp_path):
    rule2 = {
        "previous phase (spec.md) is approved", "previous phase (spec.md) has Approval section",
        "previous phase (spec.md) approval hash present", "previous phase (spec.md) hash basis is current",
        "previous phase (spec.md) has not been modified since approval",
        "Previous phase (spec.md) approved before this phase",
        "previous phase (design.md) upstream binding current", "design.md upstream binding current",
    }
    emitted = {n for _k, n, _d, _c in _emitting_runs(tmp_path)}
    assert rule2 <= emitted, rule2 - emitted
    for name in rule2:
        assert any(p.match(name) for p in bc.APPROVAL_STATE_KEY_PATTERNS), name


# The class of every FAIL a clean fresh artifact draws, as the artifact under
# review and as an upstream phase of the next artifact (also fresh). Keys are
# (phase_key, check name); a missing key means the run emits no such FAIL.
_SDD_CHAIN = {"spec": ("01_spec", "spec.md"), "design": ("02_design", "design.md"),
              "tasks": ("03_tasks", "tasks.md")}
_BP_CHAIN = {"scope": ("01_SCOPE", "SCOPE.md"), "architecture": ("02_ARCHITECTURE", "ARCHITECTURE.md"),
             "plan": ("03_PLAN", "PLAN.md")}
_FRESH = {"spec": _SPEC, "design": _DESIGN, "tasks": _TASKS,
          "scope": _SCOPE_T, "architecture": _ARCH_T, "plan": _PLAN_T}
_ORDER = ["spec", "design", "tasks", "scope", "architecture", "plan"]


def _panel_fail(f):
    return f"{f} 'Panel Review' shows the panel has run"


_CLASS_TABLE = {
    # artifact under review: only the expected FAIL; every upstream approved
    ("spec", "under-review"): {("spec", _panel_fail("spec.md")): "EXPECTED"},
    ("design", "under-review"): {("design", _panel_fail("design.md")): "EXPECTED"},
    ("tasks", "under-review"): {("tasks", _panel_fail("tasks.md")): "EXPECTED"},
    ("scope", "under-review"): {("scope", _panel_fail("SCOPE.md")): "EXPECTED"},
    ("architecture", "under-review"): {("architecture", _panel_fail("ARCHITECTURE.md")): "EXPECTED"},
    ("plan", "under-review"): {("plan", _panel_fail("PLAN.md")): "EXPECTED"},
    # upstream: the clean fresh phase, unapproved, before a fresh next artifact
    ("spec", "upstream"): {
        ("spec", _panel_fail("spec.md")): "USER",
        ("design", "previous phase (spec.md) is approved"): "USER",
        ("design", "Previous phase (spec.md) approved before this phase"): "USER",
        ("design", _panel_fail("design.md")): "EXPECTED",
    },
    ("design", "upstream"): {
        ("design", _panel_fail("design.md")): "USER",
        ("tasks", "previous phase (design.md) is approved"): "USER",
        ("tasks", "Previous phase (design.md) approved before this phase"): "USER",
        ("tasks", _panel_fail("tasks.md")): "EXPECTED",
    },
    ("scope", "upstream"): {
        ("scope", _panel_fail("SCOPE.md")): "USER",
        ("architecture", "previous phase (SCOPE.md) is approved"): "USER",
        ("architecture", "Previous phase (SCOPE.md) approved before this phase"): "USER",
        ("architecture", _panel_fail("ARCHITECTURE.md")): "EXPECTED",
    },
    ("architecture", "upstream"): {
        ("architecture", _panel_fail("ARCHITECTURE.md")): "USER",
        ("plan", "previous phase (ARCHITECTURE.md) is approved"): "USER",
        ("plan", "Previous phase (ARCHITECTURE.md) approved before this phase"): "USER",
        ("plan", _panel_fail("PLAN.md")): "EXPECTED",
    },
}


def _class_run(tmp_path: Path, phase: str, role: str):
    root = _project(tmp_path)
    chain = _SDD_CHAIN if phase in _SDD_CHAIN else _BP_CHAIN
    keys = list(chain)
    idx = keys.index(phase)
    under = phase if role == "under-review" else keys[idx + 1]
    docs = {}
    for k in keys[: keys.index(under) + 1]:
        stem = chain[k][0]
        if k == under or (role == "upstream" and k == phase):
            docs[stem] = _FRESH[k]
        else:
            docs[stem] = _stamp(_with_row(_FRESH[k]))
    if chain is _SDD_CHAIN:
        d = _sdd(root, **docs)
        return _pp_run(d, under, "--output", "json")
    d = _bp(root, **docs)
    return _bp_run(d, under, "--output", "json")


@pytest.mark.parametrize("phase,role", sorted(_CLASS_TABLE, key=lambda k: (_ORDER.index(k[0]), k[1])))
def test_clean_fresh_artifact_fail_classes_match_table(tmp_path, phase, role):
    r = _class_run(tmp_path, phase, role)
    data = json.loads(r.stdout[r.stdout.index("{"):])
    got = {(k, c["name"]): c["klass"] for k, ph in data["phases"].items()
           for c in ph["checks"] if c["status"] == "FAIL"}
    assert got == _CLASS_TABLE[(phase, role)]


# ---------------------------------------------------------------------------
# T15: step 3 guards, step 4 fix-brief check, Self-Check altitude item (R3, R6, R7)
# ---------------------------------------------------------------------------

_PANEL = {"sdd": _SKILLS / "spec-driven-dev" / "references" / "panel-review.md",
          "blueprint": _SKILLS / "project-blueprint" / "references" / "panel-review.md"}

STEP3_ALTITUDE_GUARD = (
    "On a Phase 1 artifact an `Addressed` row's fix must pass the altitude litmus; a fix "
    "that fails it is disposed `Deferred → <downstream artifact>` (priced per step 8) or "
    "turned into a `## Decision Points` entry, \"Design must decide X\" for a spec or "
    "\"Architecture must decide X\" for a SCOPE."
)
STEP3_FIGURE_RULE = (
    "On a Phase 1 artifact, a finding against a figure the downstream artifact owns, such "
    "as a size, timeout or count, is fixed by removing the figure and pointing at the "
    "downstream artifact, never by correcting it; a figure that is itself the artifact's "
    "observable commitment, such as a measurable success criterion, is not removed by this rule."
)
STEP3_CITATION_RULE = (
    "A fix for a stale commit SHA, line number or blueprint hash deletes it and cites the "
    "stable name instead; it never updates it."
)
STEP4_FIX_BRIEF_CHECK = (
    "On a Phase 1 artifact, before § Applying a pass's fixes runs, check each `Addressed` "
    "row's Notes instruction against the altitude litmus, and re-dispose under step 3 any "
    "instruction that fails it."
)
SELF_CHECK_ALTITUDE_ITEM = (
    "**Altitude (Phase 1 only).** Mandatory on every Phase 1 pass that applied a fix: over "
    "the pass's first-snapshot diff and over each narrative-field edit as written, ask of "
    "every added or changed body sentence outside `Project Structure` and `## Decision "
    "Points` whether it passes the litmus."
)
CLEAN_RECORD = "`Altitude self-check: clean (<n> sentences checked)`"
ALTITUDE_TAG = "[SELF-CHECK] (altitude)"


def _between(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i:text.index(end, i)]


def _step3(text: str) -> str:
    return _between(text, "3. For each remaining concern", "\n4. Write every concern")


def _step4(text: str) -> str:
    return _between(text, "4. Write every concern", "\n5. Run the **Synthesizer Self-Check**")


def _self_check(text: str) -> str:
    return _between(text, "## Synthesizer Self-Check", "\n**What self-check does not replace:**")


@pytest.mark.parametrize("tier", list(_PANEL))
def test_step3_addressed_altitude_guard(tier):
    assert STEP3_ALTITUDE_GUARD in _step3(_PANEL[tier].read_text(encoding="utf-8"))


@pytest.mark.parametrize("tier", list(_PANEL))
def test_step3_figure_rule_with_observable_exception(tier):
    assert STEP3_FIGURE_RULE in _step3(_PANEL[tier].read_text(encoding="utf-8"))


@pytest.mark.parametrize("tier", list(_PANEL))
def test_step3_stale_citation_rule(tier):
    assert STEP3_CITATION_RULE in _step3(_PANEL[tier].read_text(encoding="utf-8"))


@pytest.mark.parametrize("tier", list(_PANEL))
def test_step4_fix_brief_check(tier):
    assert STEP4_FIX_BRIEF_CHECK in _step4(_PANEL[tier].read_text(encoding="utf-8"))


@pytest.mark.parametrize("tier", list(_PANEL))
def test_self_check_altitude_item_and_checklist_line(tier):
    sc = _self_check(_PANEL[tier].read_text(encoding="utf-8"))
    assert SELF_CHECK_ALTITUDE_ITEM in sc
    block = sc[sc.index("```"):sc.rindex("```")]
    assert "(altitude)" in block and "Phase 1 only" in block
    for letter in ("(a)", "(b-i)", "(b-ii)", "(c)", "(d)"):
        assert f"**{letter}" in sc, letter
    if tier == "blueprint":
        assert "**(e)" in sc and "**(f)" in sc


@pytest.mark.parametrize("tier", list(_PANEL))
def test_self_check_altitude_tag_at_every_enumerating_site(tier):
    text = _PANEL[tier].read_text(encoding="utf-8")
    header = text[: text.index("-->")]
    fmt = _between(text, "- `Source` — panelist name", "\n- `Concern`")
    recording = _between(text, "**Recording:**", "\n")
    for site, body in (("step 4", _step4(text)), ("header", header), ("format", fmt),
                       ("recording", recording)):
        assert ALTITUDE_TAG in body, site


@pytest.mark.parametrize("tier", list(_PANEL))
def test_self_check_altitude_clean_record_line(tier):
    assert CLEAN_RECORD in _self_check(_PANEL[tier].read_text(encoding="utf-8"))


@pytest.mark.parametrize("tier", list(_PANEL))
def test_self_check_altitude_not_required_phase2_3(tier):
    sc = _self_check(_PANEL[tier].read_text(encoding="utf-8"))
    assert "Not required on a Phase 2 or Phase 3 pass." in sc


# ---------------------------------------------------------------------------
# T17: `## Pre-panel validation` and the loop-position statements (R9, AD19)
# ---------------------------------------------------------------------------

_VALIDATOR = {"sdd": "validate_spec.py", "blueprint": "validate_blueprint.py"}


def _h2_section(text: str, heading: str) -> str:
    i = text.index(f"\n{heading}\n")
    j = text.find("\n## ", i + 1)
    return text[i + 1: j if j != -1 else len(text)]


def _pre(tier: str) -> str:
    return _h2_section(_PANEL[tier].read_text(encoding="utf-8"), "## Pre-panel validation")


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_section_precedes_the_loop(tier):
    heads = [l for l in _PANEL[tier].read_text(encoding="utf-8").split("\n") if l.startswith("## ")]
    assert heads[heads.index("## The Loop") - 1] == "## Pre-panel validation"


def test_pre_panel_section_identical_modulo_validator():
    norm = {t: _pre(t).replace(_VALIDATOR[t], "<validator>") for t in _PANEL}
    assert norm["sdd"] == norm["blueprint"]
    assert f"python <script-path>/validate_spec.py '<dir>' --pre-panel <phase>" in _pre("sdd")


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_section_names_signal_line(tier):
    assert ("Read the closing `PRE-PANEL:` line, or the JSON `summary`, for its counts: exit 0 "
            "can still carry `USER` items.") in _pre(tier)


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_drafter_route_and_one_retry(tier):
    s = _pre(tier)
    for frag in ("in one revision dispatch, then re-run the step",
                 "Dispatch no panelist while a `DRAFTER` item remains.",
                 "A second drafter dispatch is the one retry.",
                 "never make a third drafter dispatch"):
        assert frag in s, frag
    assert "Expected before a loop's first pass; not sent to the drafter." in s
    assert "Present the error to the user and dispatch nothing." in s


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_user_route_options_and_non_blocking(tier):
    s = _pre(tier)
    for frag in ("quote the artifact's own text", "approval at the gate fails until it is resolved",
                 "answer it now and have the drafter apply it", "restructure it",
                 "a named prerequisite, a Risk or a Decision Point",
                 "only on the user's confirmation", "no proceed-to-the-panel option",
                 "re-approve the upstream artifact", "restore it", "run or decline the owed review",
                 "proceed to the panel and resolve it before approval",
                 "A `USER` item does not by itself block the dispatch."):
        assert frag in s, frag


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_warn_route(tier):
    s = _pre(tier)
    assert "`left WARN: <check name> — <reason>`" in s
    assert "WARNs never block the dispatch" in s


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_section_names_lightweight_mode(tier):
    s = _pre(tier)
    assert "Lightweight Mode included" in s and "§ Rigour posture" in s


@pytest.mark.parametrize("tier", list(_PANEL))
def test_pre_panel_runs_before_question_check(tier):
    assert ("On a loop's first pass this step runs before step 1's pre-dispatch open-question "
            "check, which alone decides whether an open question blocks dispatch.") in _pre(tier)


@pytest.mark.parametrize("tier", list(_PANEL))
def test_opening_paragraph_loop_position(tier):
    text = _PANEL[tier].read_text(encoding="utf-8")
    para = _between(text, "The agent's self-review catches internal issues.", "\n")
    assert ("Run this loop after the self-review, any cross-doc check and the pre-panel "
            "validation, and before the post-panel validation and the human review gate.") in para


@pytest.mark.parametrize("tier", list(_PANEL))
def test_minimum_loop_names_pre_panel_step(tier):
    sec = _h2_section(_PANEL[tier].read_text(encoding="utf-8"), "## Minimum to run the NORMAL loop")
    line = ("Before a loop's first pass, run the pre-panel validation (`## Pre-panel validation`) "
            "and route its result there.")
    assert line in sec
    assert sec.index("\n5. ") < sec.index(line) < sec.index("Load on demand")
    assert sec.index("To run one normal panel pass:") < sec.index("\n1. ")


# ---------------------------------------------------------------------------
# T20-T23: the citation rule in drafters and template preambles (R7, AD21)
# ---------------------------------------------------------------------------

_AGENTS = _PLUGIN / "agents"
_DRAFTERS = ["feature-spec-analyst", "project-spec-analyst", "feature-architecture-analyst",
             "project-architecture-analyst", "feature-task-analyst", "project-plan-analyst"]


def _citation_bullet() -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_altitude_rule import CITATION_BULLET
    return CITATION_BULLET


def test_citation_bullet_identical_in_six_drafters():
    bullet = _citation_bullet()
    for frag in ("never references a commit SHA", "a label, symbol, file path, PR number or release tag",
                 "names a release tag or a PR", "by its path only", "`**Master contract hash:**`"):
        assert frag in bullet
    for stem in _DRAFTERS:
        text = (_AGENTS / f"{stem}.md").read_text(encoding="utf-8")
        i = text.index("### Writing & Documentation")
        sub = text[i:text.index("\n## ", i)]
        assert sub.count(bullet) == 1, stem
        assert text.count("**Cite by stable name.**") == 1, stem


TEMPLATE_CITATION_RULE = (
    "**Citations.** Cite by stable name (a label, symbol, file path, PR number or release tag), "
    "never by a line number, commit SHA or blueprint hash, and never reference a commit SHA; a "
    "baseline that has to be pinned names a release tag or a PR. Cite a hand-off artifact by "
    "its path only. A derived spec's `**Master contract hash:**` field is the one exception."
)
_SDD_REFS = _SKILLS / "spec-driven-dev" / "references"
_BPR = _SKILLS / "project-blueprint" / "references"
_TEMPLATE_PATHS = [
    # T21: spec and design templates
    _SDD_REFS / "spec-template-python.md", _SDD_REFS / "spec-template-java.md",
    _SDD_REFS / "design-template-python.md", _SDD_REFS / "design-template-java.md",
    # T22: tasks templates
    _SDD_REFS / "tasks-template-python.md", _SDD_REFS / "tasks-template-java.md",
    # T23: blueprint templates
    _BPR / "scope-template.md", _BPR / "architecture-template.md", _BPR / "plan-template.md",
]


def test_template_citation_rule_pin_covers_nine_paths():
    assert len(_TEMPLATE_PATHS) == 9


def _preamble(text: str) -> str:
    return text[: text.index("\n---\n")]


@pytest.mark.parametrize("path", _TEMPLATE_PATHS, ids=lambda p: p.name)
def test_template_preamble_carries_citation_rule(path):
    text = path.read_text(encoding="utf-8")
    assert TEMPLATE_CITATION_RULE in _preamble(text)
    assert text.count(TEMPLATE_CITATION_RULE) == 1


# ---------------------------------------------------------------------------
# T24-T25: the pre-panel step in the six phase references (R9, R1)
# ---------------------------------------------------------------------------

_PHASE_REFS = [
    # (path, validator command prefix, phase value, panel-review heading)
    (_SDD_REFS / "phase-specify.md", "validate_spec.py specs/F<n>-<slug>/", "spec", "## Spec Panel Review"),
    (_SDD_REFS / "phase-design.md", "validate_spec.py specs/F<n>-<slug>/", "design", "## Design Panel Review"),
    (_SDD_REFS / "phase-tasks.md", "validate_spec.py specs/F<n>-<slug>/", "tasks", "## Tasks Panel Review"),
    (_BPR / "phase-scope.md", "validate_blueprint.py blueprint/", "scope", "## Scope Panel Review"),
    (_BPR / "phase-architecture.md", "validate_blueprint.py blueprint/", "architecture",
     "## Architecture Panel Review"),
    (_BPR / "phase-plan.md", "validate_blueprint.py blueprint/", "plan", "## Plan Panel Review"),
]
_PHASE1_PANEL = [(_SDD_REFS / "phase-specify.md", "## Spec Panel Review"),
                 (_BPR / "phase-scope.md", "## Scope Panel Review")]
PHASE1_POINTER = (
    "On this Phase 1 artifact every panelist dispatch carries the altitude block of "
    "`references/panel-review.md` § The Loop step 1, and the condenser dispatch carries its "
    "`**Altitude rule.**` paragraph (step 2)."
)


@pytest.mark.parametrize("path,cmd,phase,panel", _PHASE_REFS, ids=lambda v: getattr(v, "name", None))
def test_phase_reference_has_pre_panel_step(path, cmd, phase, panel):
    text = path.read_text(encoding="utf-8")
    heads = [l for l in text.split("\n") if l.startswith("## ")]
    i = heads.index("## Pre-panel validation")
    assert heads[i + 1] == panel
    assert "Self-Review" in heads[i - 1] or "Consistency Check" in heads[i - 1]
    sec = _h2_section(text, "## Pre-panel validation")
    assert f"`python <script-path>/{cmd} --pre-panel {phase}`" in sec
    assert "`references/panel-review.md` § Pre-panel validation" in sec


@pytest.mark.parametrize("path,panel", _PHASE1_PANEL, ids=lambda v: getattr(v, "name", None))
def test_phase1_panel_sections_point_to_dispatch_block(path, panel):
    sec = _h2_section(path.read_text(encoding="utf-8"), panel)
    assert PHASE1_POINTER in sec
    assert "condenser dispatch carries the altitude block" not in sec


# ---------------------------------------------------------------------------
# T26: both SKILL.md validation statements (R9)
# ---------------------------------------------------------------------------

_SKILL_MDS = [_SKILLS / "spec-driven-dev" / "SKILL.md", _SKILLS / "project-blueprint" / "SKILL.md"]


@pytest.mark.parametrize("path", _SKILL_MDS, ids=lambda p: p.parent.name)
def test_skill_md_requires_pre_panel_validation(path):
    text = path.read_text(encoding="utf-8")
    assert "optional for fresh artifacts" not in text
    i = text.index("required before a fresh artifact's first panel pass")
    sentence = text[i:text.index(". ", text.index("plain validation detects", i))]
    resume = sentence.index("and when entering or resuming")
    assert "--pre-panel" in sentence[:resume] and "--pre-panel" not in sentence[resume:]
    after_dash = sentence[sentence.index("— ", resume) + 2:]
    assert after_dash.startswith("plain validation detects")
    if path.parent.name == "spec-driven-dev":
        assert len(text.split()) <= 5000
