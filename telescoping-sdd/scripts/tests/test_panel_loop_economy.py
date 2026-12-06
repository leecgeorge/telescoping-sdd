"""Set 8 (panel loop economy and convergence): the not-significant close record
(R9 code), the churn advisory (R4), the pre-dispatch question check (R6) and the
doctrine pins.

Every marker test passes `project_root=tmp_path` explicitly so the real repo's
`.sdd/` is never touched. Sections are grouped under a `# --- T<n> ---` banner.
"""

from __future__ import annotations

import importlib
import re
import json
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
_TESTS = Path(__file__).resolve().parent
for _p in (_SCRIPTS, _TESTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import blueprint_common as bc  # noqa: E402
import pending_review as pr  # noqa: E402

_VS_DIR = _SCRIPTS.parent / "skills" / "spec-driven-dev" / "scripts"


def _load_validate_spec():
    if str(_VS_DIR) not in sys.path:
        sys.path.insert(0, str(_VS_DIR))
    if "validate_spec" in sys.modules:
        return importlib.reload(sys.modules["validate_spec"])
    return importlib.import_module("validate_spec")


# --------------------------------------------------------------------------
# Shared builders
# --------------------------------------------------------------------------

_KEY = "specs/F1-x/spec.md"
_OTHER = "specs/F2-y/spec.md"
_H1 = "0123456789abcdef"
_H2 = "fedcba9876543210"
_H3 = "00112233445566aa"


def _doc(body="x", hash_val="pending", checked=False, traj_rows=()):
    box = "[x]" if checked else "[ ]"
    traj = ""
    if traj_rows:
        traj = (
            "## Panel Review\n\n### Trajectory\n\n"
            "| Pass | Date       | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n"
            "|------|------------|-------|-------------|-----------|----------|--------|-------|\n"
            + "".join(r + "\n" for r in traj_rows) + "\n"
        )
    return (
        f"# Doc\n\n## Objective\n\n{body}\n\n{traj}## Approval\n\n"
        f"- {box} Approved to proceed to next phase\n"
        f"- **Content Hash:** `{hash_val}`\n"
    )


def _seed_approved(root, key=_KEY, body="x"):
    vs = _load_validate_spec()
    p = Path(root) / key
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_doc(body=body, traj_rows=[_traj_row(1, "x")]), encoding="utf-8")
    assert vs.approve_document(p, project_root=Path(root))
    return p


def _stored(p):
    return bc.read_stored_hash(p.read_text(encoding="utf-8"))


def _edit_and_restamp(root, p, new_body):
    vs = _load_validate_spec()
    text = p.read_text(encoding="utf-8")
    p.write_text(text.replace("## Objective\n\n", f"## Objective\n\n{new_body}\n", 1),
                 encoding="utf-8")
    assert vs.approve_document(p, project_root=Path(root))


def _marker(root):
    return json.loads((Path(root) / ".sdd" / "pending-review.json").read_text(encoding="utf-8"))


def _write_marker(root, data):
    d = Path(root) / ".sdd"
    d.mkdir(parents=True, exist_ok=True)
    (d / "pending-review.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _record(hash_val=_H2, old=_H1):
    return {"hash": hash_val, "old_hash": old, "source": "claude-edit",
            "stamped_at": "2026-12-01T00:00:00Z", "stamped_at_pass": 2,
            "closed_at": "2026-12-02T00:00:00Z", "kind": "not-significant",
            "reason": "typo fix in a Notes cell"}


def _traj_row(n, notes):
    return f"| {n} | 2026-12-01 | 0 | 0 | 0 | 0 | 0 | {notes} |"


# --- T2 ---------------------------------------------------------------------


def test_restamp_create_arm_records_prior_hash(tmp_path):
    p = _seed_approved(tmp_path)
    before = _stored(p)
    _edit_and_restamp(tmp_path, p, "a real change")
    entry = _marker(tmp_path)["pending"][_KEY]
    assert entry["prior_hash"] == before.lower()
    assert bc._is_valid_16_hex(entry["prior_hash"]) and entry["prior_hash"] == entry["prior_hash"].lower()
    assert entry["hash"] == _stored(p) and entry["hash"] != before


def test_restamp_preserve_arm_carries_prior_hash(tmp_path):
    p = _seed_approved(tmp_path)
    first = _stored(p)
    _edit_and_restamp(tmp_path, p, "change one")
    opened = _marker(tmp_path)["pending"][_KEY]
    _edit_and_restamp(tmp_path, p, "change two")  # obligation still open: preserve arm
    entry = _marker(tmp_path)["pending"][_KEY]
    assert entry["hash"] == opened["hash"]
    assert entry["prior_hash"] == first


@pytest.mark.parametrize("stored,expected", [
    ("not-a-hash", None),
    ("0123456789abcde", None),            # 15 characters
    ("", None),
    ("0123456789ABCDEF", "0123456789abcdef"),  # uppercase is lowercased, not dropped
])
def test_malformed_prior_hash_is_not_written(tmp_path, stored, expected):
    original = _doc(body="old", hash_val=stored, checked=True)
    edited = _doc(body="new", hash_val=stored, checked=True)
    bc.restamp_or_suppress(
        _H3, stored_hash=stored, original_content=original, content_trimmed=edited,
        marker_root=tmp_path, doc_rel=_KEY,
    )
    entry = _marker(tmp_path)["pending"][_KEY]
    if expected is None:
        assert "prior_hash" not in entry
    else:
        assert entry["prior_hash"] == expected


def test_marker_kept_while_closed_map_non_empty(tmp_path):
    closed = {_OTHER: _record()}
    _write_marker(tmp_path, {"schemaVersion": 1,
                             "pending": {_KEY: {"hash": _H1, "stamped_at": "t", "stamped_at_pass": 0}},
                             "closed": closed})
    pr._persist_or_unlink_marker(tmp_path, {"schemaVersion": 1, "pending": {}, "closed": dict(closed)})
    assert _marker(tmp_path)["closed"] == closed
    _write_marker(tmp_path, {"schemaVersion": 1,
                             "pending": {_KEY: {"hash": _H1, "stamped_at": "t", "stamped_at_pass": 0}},
                             "closed": closed})
    assert pr.clear_pending_entries_for_prefix(tmp_path, "specs/F1-x") == [_KEY]
    m = _marker(tmp_path)
    assert m["pending"] == {} and m["closed"] == closed


def test_marker_unlinked_when_pending_and_closed_empty(tmp_path):
    marker = tmp_path / ".sdd" / "pending-review.json"
    _write_marker(tmp_path, {"schemaVersion": 1, "pending": {}, "closed": {}})
    pr._persist_or_unlink_marker(tmp_path, {"schemaVersion": 1, "pending": {}, "closed": {}})
    assert not marker.exists()
    _write_marker(tmp_path, {"schemaVersion": 1,
                             "pending": {_KEY: {"hash": _H1, "stamped_at": "t", "stamped_at_pass": 0}}})
    pr.clear_pending_entries_for_prefix(tmp_path, "specs/F1-x")
    assert not marker.exists()


def _writer_upsert(root):
    pr.upsert_pending_entry(root, "specs/F3-z/spec.md", _H3, "t", 0)


def _writer_clear(root):
    assert pr.clear_pending_entries_for_prefix(root, "specs/F1-x") == [_KEY]


def _writer_decline(root):
    res = pr.decline_pending_scoped(root, "specs/F1-x", running_tier="sdd")
    assert res.cleared == (_KEY,), res


def _writer_reconcile(root):
    assert pr.reconcile_pending_review(root, "specs/F1-x") == []


def _writer_restore(root):
    # Tag only on the anchor row: unsatisfiable, so restore clears it.
    p = Path(root) / _KEY
    p.write_text(_doc(checked=True, hash_val=_H1,
                      traj_rows=[_traj_row(1, f"upstream-panel {_H1[:8]}")]), encoding="utf-8")
    assert pr.restore_anchor_for_prefix(root, "specs/F1-x") == [_KEY]


@pytest.mark.parametrize("writer", [_writer_upsert, _writer_clear, _writer_decline,
                                    _writer_reconcile, _writer_restore],
                         ids=["upsert", "clear", "decline", "reconcile", "restore"])
def test_closed_map_survives_existing_marker_writers(tmp_path, writer):
    p = tmp_path / _KEY
    p.parent.mkdir(parents=True)
    anchor = 1 if writer is _writer_restore else 0
    # A qualifying tag on pass 2 > anchor 0 lets reconcile clear the entry.
    p.write_text(_doc(checked=True, hash_val=_H1,
                      traj_rows=[_traj_row(1, "x"), _traj_row(2, f"upstream-panel {_H1[:8]}")]),
                 encoding="utf-8")
    closed = {_OTHER: _record(), "blueprint/SCOPE.md": _record(_H3, None)}
    _write_marker(tmp_path, {"schemaVersion": 1,
                             "pending": {_KEY: {"hash": _H1, "stamped_at": "t",
                                                "stamped_at_pass": anchor}},
                             "closed": closed})
    writer(tmp_path)
    m = _marker(tmp_path)
    assert m["closed"] == closed
    assert m["schemaVersion"] == 1


# --- T3 ---------------------------------------------------------------------


def _open_obligation(root, key=_KEY):
    """An approved, current artifact whose open obligation's hash equals its
    stored Content-Hash (the create arm just ran). Returns (path, prior, stored)."""
    p = _seed_approved(root, key)
    prior = _stored(p)
    _edit_and_restamp(root, p, "an edit")
    stored = _stored(p)
    assert _marker(root)["pending"][key]["hash"] == stored
    return p, prior, stored


def _close(root, p, key=_KEY, source="claude-edit", reason="reworded a sentence"):
    return pr.close_not_significant(root, key, artifact_path=p, source=source, reason=reason)


def _add_traj_rows(p, rows):
    """Append data rows to the seeded Trajectory table (hash-neutral)."""
    text = p.read_text(encoding="utf-8")
    last = _traj_row(1, "x") + "\n"
    assert text.count(last) == 1
    p.write_text(text.replace(last, last + "".join(r + "\n" for r in rows), 1), encoding="utf-8")


def test_close_writes_record_and_removes_pending_in_one_write(tmp_path, monkeypatch):
    p, prior, stored = _open_obligation(tmp_path)
    data = _marker(tmp_path)
    other_pending = {"hash": _H3, "stamped_at": "t", "stamped_at_pass": 1}
    other_closed = _record(_H1, None)
    data["pending"][_OTHER] = other_pending
    data["closed"] = {_KEY: _record(_H1, _H2), _OTHER: other_closed}  # earlier record for _KEY
    _write_marker(tmp_path, data)
    opened = data["pending"][_KEY]
    calls = []
    real = pr.write_pending_review
    monkeypatch.setattr(pr, "write_pending_review",
                        lambda root, d: (calls.append(1), real(root, d))[1])
    res = _close(tmp_path, p)
    assert res.refusal is None and res.nothing_open is False
    assert len(calls) == 1
    m = _marker(tmp_path)
    assert _KEY not in m["pending"]
    rec = m["closed"][_KEY]
    assert rec == res.closed
    assert rec["hash"] == stored and rec["old_hash"] == prior
    assert rec["source"] == "claude-edit" and rec["reason"] == "reworded a sentence"
    assert rec["kind"] == "not-significant"
    assert rec["stamped_at"] == opened["stamped_at"]
    assert rec["stamped_at_pass"] == opened["stamped_at_pass"]
    assert isinstance(rec["closed_at"], str) and rec["closed_at"]
    assert set(rec) == {"hash", "old_hash", "source", "stamped_at", "stamped_at_pass",
                        "closed_at", "kind", "reason"}
    assert m["pending"][_OTHER] == other_pending and m["closed"][_OTHER] == other_closed


def _make_not_approved(root, p):
    p.write_text(p.read_text(encoding="utf-8").replace("- [x] Approved", "- [ ] Approved"),
                 encoding="utf-8")


def _make_stale(root, p):
    p.write_text(p.read_text(encoding="utf-8").replace("an edit", "an edit, edited again"),
                 encoding="utf-8")


def _make_predates(root, p):
    _edit_and_restamp(root, p, "a second edit")   # preserve arm keeps the older hash


def _make_unsatisfiable(root, p):
    h8 = _stored(p)[:8]
    data = _marker(root)
    data["pending"][_KEY]["stamped_at_pass"] = 2
    _write_marker(root, data)
    _add_traj_rows(p, [_traj_row(2, f"upstream-panel {h8}")])


def _make_orphaned(root, p):
    monkey = pytest.MonkeyPatch()
    monkey.setattr(pr, "_doc_has_matching_orphaned_tag", lambda content, h: True)
    return monkey


@pytest.mark.parametrize("make,reason", [
    (_make_not_approved, "not-approved"),
    (_make_stale, "stale-hash"),
    (_make_predates, "obligation-predates-restamp"),
    (_make_unsatisfiable, "held-back"),
    (_make_orphaned, "held-back"),
], ids=["not-approved", "stale-hash", "predates", "unsatisfiable", "orphaned-tag"])
def test_close_refusal_writes_nothing(tmp_path, make, reason):
    p, _prior, _stored_h = _open_obligation(tmp_path)
    undo = make(tmp_path, p)
    marker = tmp_path / ".sdd" / "pending-review.json"
    before = marker.read_bytes()
    try:
        res = _close(tmp_path, p)
    finally:
        if undo is not None:
            undo.undo()
    assert res.refusal == reason and res.closed is None and res.nothing_open is False
    assert reason in pr.CLOSE_REFUSAL_REASONS
    assert marker.read_bytes() == before


def test_close_with_no_open_obligation_is_nothing_open(tmp_path):
    p = _seed_approved(tmp_path)
    _write_marker(tmp_path, {"schemaVersion": 1, "pending": {_OTHER: {"hash": _H1, "stamped_at": "t",
                                                                      "stamped_at_pass": 0}}})
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    res = _close(tmp_path, p)
    assert res.nothing_open is True and res.refusal is None and res.closed is None
    assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


def test_close_on_tag_satisfied_obligation_is_nothing_open(tmp_path):
    p, _prior, stored = _open_obligation(tmp_path)
    anchor = _marker(tmp_path)["pending"][_KEY]["stamped_at_pass"]
    _add_traj_rows(p, [_traj_row(anchor + 1, f"upstream-panel {stored[:8]}")])
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    res = _close(tmp_path, p)
    assert res.nothing_open is True and res.refusal is None
    assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


def test_close_tag_on_anchor_pass_is_held_back(tmp_path):
    p, _prior, stored = _open_obligation(tmp_path)
    data = _marker(tmp_path)
    data["pending"][_KEY]["stamped_at_pass"] = 2
    _write_marker(tmp_path, data)
    _add_traj_rows(p, [_traj_row(2, f"upstream-panel {stored[:8]}")])
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    res = _close(tmp_path, p)
    assert res.refusal == "held-back" and res.nothing_open is False
    assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


def test_close_hash_comparison_ignores_case(tmp_path):
    p, _prior, stored = _open_obligation(tmp_path)
    data = _marker(tmp_path)
    data["pending"][_KEY]["hash"] = stored.upper()
    _write_marker(tmp_path, data)
    res = _close(tmp_path, p)
    assert res.refusal is None and res.closed is not None
    assert res.closed["hash"] == stored


@pytest.mark.parametrize("prior", [None, "not-hex", "0123"])
def test_close_old_hash_null_without_valid_prior_hash(tmp_path, prior):
    p, _p, _s = _open_obligation(tmp_path)
    data = _marker(tmp_path)
    if prior is None:
        data["pending"][_KEY].pop("prior_hash", None)
    else:
        data["pending"][_KEY]["prior_hash"] = prior
    _write_marker(tmp_path, data)
    res = _close(tmp_path, p)
    assert res.closed is not None and res.closed["old_hash"] is None
    assert _marker(tmp_path)["closed"][_KEY]["old_hash"] is None


@pytest.mark.parametrize("closed", [[], "x", 3])
def test_close_non_object_closed_raises_marker_corrupt(tmp_path, closed):
    p, _p, _s = _open_obligation(tmp_path)
    data = _marker(tmp_path)
    data["closed"] = closed
    _write_marker(tmp_path, data)
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    with pytest.raises(bc.MarkerCorruptError):
        _close(tmp_path, p)
    assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


def test_close_names_re_exported_through_blueprint_common():
    assert bc.close_not_significant is pr.close_not_significant
    assert bc.CloseResult is pr.CloseResult
    assert bc.CLOSE_REFUSAL_REASONS == ("not-approved", "stale-hash",
                                        "obligation-predates-restamp", "held-back")


# --- T4 ---------------------------------------------------------------------


def _closed_state(root):
    """An approved artifact whose obligation has just been closed."""
    p, prior, stored = _open_obligation(root)
    opened = dict(_marker(root)["pending"][_KEY])
    res = _close(root, p)
    assert res.closed is not None
    return p, prior, stored, opened


def _reopen(root, p, key=_KEY):
    return pr.reopen_not_significant(root, key, artifact_path=p)


def test_reopen_restores_obligation_and_drops_record(tmp_path, monkeypatch):
    p, prior, stored, opened = _closed_state(tmp_path)
    data = _marker(tmp_path)
    data["closed"][_OTHER] = _record()
    _write_marker(tmp_path, data)
    calls = []
    real = pr.write_pending_review
    monkeypatch.setattr(pr, "write_pending_review",
                        lambda root, d: (calls.append(1), real(root, d))[1])
    res = _reopen(tmp_path, p)
    assert res.refusal is None and res.nothing_to_reopen is False
    assert len(calls) == 1
    m = _marker(tmp_path)
    assert m["pending"][_KEY] == {"hash": stored, "stamped_at": opened["stamped_at"],
                                  "stamped_at_pass": opened["stamped_at_pass"],
                                  "prior_hash": prior}
    assert res.reopened == m["pending"][_KEY]
    assert _KEY not in m["closed"] and _OTHER in m["closed"]


def test_reopen_without_old_hash_writes_no_prior_hash(tmp_path):
    p, _prior, _stored_h, _opened = _closed_state(tmp_path)
    data = _marker(tmp_path)
    data["closed"][_KEY]["old_hash"] = None
    _write_marker(tmp_path, data)
    _reopen(tmp_path, p)
    assert "prior_hash" not in _marker(tmp_path)["pending"][_KEY]


def _supersede(root, p):
    data = _marker(root)
    data["closed"][_KEY]["hash"] = _H3
    _write_marker(root, data)


@pytest.mark.parametrize("make,reason", [
    (_make_not_approved, "not-approved"),
    (_make_stale, "stale-hash"),
    (_supersede, "superseded"),
], ids=["not-approved", "stale-hash", "superseded"])
def test_reopen_refusal_writes_nothing(tmp_path, make, reason):
    p, _prior, _stored_h, _opened = _closed_state(tmp_path)
    make(tmp_path, p)
    marker = tmp_path / ".sdd" / "pending-review.json"
    before = marker.read_bytes()
    res = _reopen(tmp_path, p)
    assert res.refusal == reason and res.reopened is None and res.nothing_to_reopen is False
    assert reason in pr.REOPEN_REFUSAL_REASONS
    assert marker.read_bytes() == before


def _drop_record(root, p):
    data = _marker(root)
    del data["closed"][_KEY]
    data["closed"][_OTHER] = _record()
    _write_marker(root, data)


def _other_kind(root, p):
    data = _marker(root)
    data["closed"][_KEY]["kind"] = "something-else"
    _write_marker(root, data)


def _already_open(root, p):
    data = _marker(root)
    data["pending"][_KEY] = {"hash": _stored(p), "stamped_at": "t", "stamped_at_pass": 1}
    _write_marker(root, data)


@pytest.mark.parametrize("make", [_drop_record, _other_kind, _already_open],
                         ids=["no-record", "other-kind", "already-open"])
def test_reopen_nothing_to_reopen(tmp_path, make):
    p, _prior, _stored_h, _opened = _closed_state(tmp_path)
    make(tmp_path, p)
    marker = tmp_path / ".sdd" / "pending-review.json"
    before = marker.read_bytes()
    res = _reopen(tmp_path, p)
    assert res.nothing_to_reopen is True and res.refusal is None and res.reopened is None
    assert marker.read_bytes() == before


def test_read_closes_returns_in_scope_records_sorted(tmp_path):
    b = "specs/F1-x/design.md"
    data = {"schemaVersion": 1, "pending": {},
            "closed": {_KEY: _record(), b: _record(_H3), _OTHER: _record()}}
    got = pr.read_not_significant_closes(data, "specs/F1-x", project_root=tmp_path)
    assert got == [(b, _record(_H3)), (_KEY, _record())]
    every = pr.read_not_significant_closes(data, ".", project_root=tmp_path)
    assert [k for k, _ in every] == sorted([_KEY, b, _OTHER])


def _mistype(field, value):
    rec = _record()
    rec[field] = value
    return {"schemaVersion": 1, "pending": {}, "closed": {_KEY: rec}}


@pytest.mark.parametrize("data,prefix", [
    ({"schemaVersion": 1, "pending": {}, "closed": ["x"]}, "."),
    ({"schemaVersion": 1, "pending": {}, "closed": {"/etc/passwd": _record()}}, "."),
    ({"schemaVersion": 1, "pending": {}, "closed": {"../outside/spec.md": _record()}}, "."),
    ({"schemaVersion": 1, "pending": {}, "closed": {"specs/F9-z/spec.md": _record()}},
     "specs/F1-x"),
    (_mistype("hash", "not-hex"), "."),
    (_mistype("kind", "other"), "."),
], ids=["closed-not-dict", "absolute-key", "escaping-key", "out-of-scope", "bad-hash",
        "other-kind"])
def test_read_closes_skip_rule(tmp_path, data, prefix):
    assert pr.read_not_significant_closes(data, prefix, project_root=tmp_path) == []


@pytest.mark.parametrize("field,value", [
    ("source", 3), ("reason", None), ("closed_at", ["t"]),
    ("old_hash", 7), ("stamped_at_pass", "2"), ("stamped_at_pass", True),
])
def test_read_closes_skip_rule_mistyped_fields(tmp_path, field, value):
    data = _mistype(field, value)
    assert pr.read_not_significant_closes(data, "specs/F1-x", project_root=tmp_path) == []


def test_read_closes_accepts_null_old_hash(tmp_path):
    data = _mistype("old_hash", None)
    assert len(pr.read_not_significant_closes(data, "specs/F1-x", project_root=tmp_path)) == 1


def test_reconcile_emits_close_pass_line_with_nothing_pending(tmp_path):
    rec = _record()
    rec["reason"] = "typo \x1b[31mfix"
    _write_marker(tmp_path, {"schemaVersion": 1, "pending": {},
                             "closed": {_KEY: rec, "specs/F1-x/design.md": _record(_H3, None)}})
    res = pr.reconcile_to_result(tmp_path, "specs/F1-x", decline_cmd="decline")
    checks = [c for c in res.checks if c[0] == "pending-review"]
    assert len(checks) == 2 and all(c[1] == bc.Severity.PASS for c in checks)
    details = [c[2] for c in checks]
    assert details[0] == (
        f"closed as not significant: specs/F1-x/design.md (re-stamp hash {_H3}, "
        f"replaced unknown, source claude-edit, 2026-12-02T00:00:00Z): typo fix in a Notes cell")
    assert details[1].startswith(
        f"closed as not significant: {_KEY} (re-stamp hash {_H2}, replaced {_H1}, "
        f"source claude-edit, 2026-12-02T00:00:00Z): typo ")
    assert "\x1b" not in details[1]


def test_reconcile_corrupt_marker_single_fail_no_pass_lines(tmp_path):
    d = tmp_path / ".sdd"
    d.mkdir()
    (d / "pending-review.json").write_text("{not json", encoding="utf-8")
    res = pr.reconcile_to_result(tmp_path, "specs/F1-x", decline_cmd="decline")
    checks = [c for c in res.checks if c[0] == "pending-review"]
    assert len(checks) == 1 and checks[0][1] == bc.Severity.FAIL


def test_reopen_and_reader_re_exported_through_blueprint_common():
    assert bc.reopen_not_significant is pr.reopen_not_significant
    assert bc.ReopenResult is pr.ReopenResult
    assert bc.read_not_significant_closes is pr.read_not_significant_closes
    assert bc.REOPEN_REFUSAL_REASONS == ("not-approved", "stale-hash", "superseded")


# --- T5 ---------------------------------------------------------------------

import subprocess  # noqa: E402

_VB_DIR = _SCRIPTS.parent / "skills" / "project-blueprint" / "scripts"
_VALIDATORS = {"sdd": _VS_DIR / "validate_spec.py", "blueprint": _VB_DIR / "validate_blueprint.py"}
_TIER = {
    # tier: (artifact dir, file name, close phase)
    "sdd": ("specs/F1-x", "spec.md", "spec"),
    "blueprint": ("blueprint", "SCOPE.md", "scope"),
}


def _load_validator(tier):
    d = _VS_DIR if tier == "sdd" else _VB_DIR
    name = "validate_spec" if tier == "sdd" else "validate_blueprint"
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
    if name in sys.modules:
        return importlib.reload(sys.modules[name])
    return importlib.import_module(name)


def _tier_open_obligation(root, tier, name=None):
    """An approved, re-stamped artifact on `tier` with an open obligation.
    Returns (artifact dir, artifact path, doc_rel)."""
    d_rel, fname, _phase = _TIER[tier]
    fname = name or fname
    mod = _load_validator(tier)
    (Path(root) / ".git").mkdir(exist_ok=True)
    p = Path(root) / d_rel / fname
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_doc(body="x", traj_rows=[_traj_row(1, "x")]), encoding="utf-8")
    assert mod.approve_document(p, project_root=Path(root))
    text = p.read_text(encoding="utf-8")
    p.write_text(text.replace("## Objective\n\n", "## Objective\n\nan edit\n", 1), encoding="utf-8")
    assert mod.approve_document(p, project_root=Path(root))
    doc_rel = f"{d_rel}/{fname}"
    assert doc_rel in _marker(root)["pending"]
    return p.parent, p, doc_rel


def _cli(tier, root, d, *args):
    return subprocess.run(
        [sys.executable, str(_VALIDATORS[tier]), str(d), *args, "--project-root", str(root)],
        capture_output=True, text=True,
    )


def _close_cli(tier, root, d, *, source="claude-edit", reason="reworded one sentence",
               phase=None):
    phase = phase or _TIER[tier][2]
    return _cli(tier, root, d, "--close-not-significant", phase, "--source", source,
                "--reason", reason)


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_close_cli_success(tmp_path, tier):
    d, p, doc_rel = _tier_open_obligation(tmp_path, tier)
    stored = _stored(p)
    r = _close_cli(tier, tmp_path, d)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (f"Closed upstream panel re-review as not significant: {doc_rel} "
            f"(re-stamp hash {stored}). Reason: reworded one sentence") in r.stdout
    m = _marker(tmp_path)
    assert doc_rel not in m["pending"] and m["closed"][doc_rel]["source"] == "claude-edit"


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_close_key_equals_approve_pending_key(tmp_path, tier):
    d, _p, doc_rel = _tier_open_obligation(tmp_path, tier)
    key_before = [k for k in _marker(tmp_path)["pending"]]
    assert key_before == [doc_rel]
    _close_cli(tier, tmp_path, d)
    assert list(_marker(tmp_path)["closed"]) == key_before


def test_close_cli_resolves_prefixed_artifact(tmp_path):
    d, p, doc_rel = _tier_open_obligation(tmp_path, "sdd", name="01_spec.md")
    r = _close_cli("sdd", tmp_path, d)
    assert r.returncode == 0, r.stdout + r.stderr
    assert doc_rel == "specs/F1-x/01_spec.md" and doc_rel in _marker(tmp_path)["closed"]


def _cli_not_approved(root, p, doc_rel):
    _make_not_approved(root, p)


def _cli_stale(root, p, doc_rel):
    p.write_text(p.read_text(encoding="utf-8").replace("an edit", "an edit, again"),
                 encoding="utf-8")


def _cli_predates(root, p, doc_rel):
    data = _marker(root)
    data["pending"][doc_rel]["hash"] = _H3
    _write_marker(root, data)


def _cli_held_back(root, p, doc_rel):
    data = _marker(root)
    data["pending"][doc_rel]["stamped_at_pass"] = 2
    _write_marker(root, data)
    _add_traj_rows(p, [_traj_row(2, f"upstream-panel {_stored(p)[:8]}")])


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("make,needle", [
    (_cli_not_approved, "--approve"),
    (_cli_stale, "--approve"),
    (_cli_predates, "--decline-pending"),
    (_cli_held_back, "--restore-anchor"),
], ids=["not-approved", "stale-hash", "predates", "held-back"])
def test_close_cli_refusal_exits_4_naming_next_step(tmp_path, tier, make, needle):
    d, p, doc_rel = _tier_open_obligation(tmp_path, tier)
    make(tmp_path, p, doc_rel)
    marker = tmp_path / ".sdd" / "pending-review.json"
    before = marker.read_bytes()
    r = _close_cli(tier, tmp_path, d)
    assert r.returncode == 4, r.stdout + r.stderr
    line = next(l for l in r.stdout.splitlines() if l.startswith("Not closed: "))
    assert line.startswith(f"Not closed: {doc_rel} — ") and needle in line
    assert marker.read_bytes() == before
    if make is _cli_predates:
        assert "run the panel and stamp its tag" in line


def test_close_cli_nothing_open_exits_0(tmp_path):
    d, _p, doc_rel = _tier_open_obligation(tmp_path, "sdd")
    data = _marker(tmp_path)
    data["pending"] = {_OTHER: data["pending"].pop(doc_rel)}
    _write_marker(tmp_path, data)
    r = _close_cli("sdd", tmp_path, d)
    assert r.returncode == 0
    assert f"No open pending-review obligation for {doc_rel}; nothing to close." in r.stdout


def test_close_cli_corrupt_marker_exits_1(tmp_path):
    d, _p, _doc_rel = _tier_open_obligation(tmp_path, "sdd")
    (tmp_path / ".sdd" / "pending-review.json").write_text("{bad", encoding="utf-8")
    r = _close_cli("sdd", tmp_path, d)
    assert r.returncode == 1
    assert r.stdout.startswith("Cannot close: ") or "\nCannot close: " in r.stdout
    assert ("The marker is corrupt; inspect or delete .sdd/pending-review.json manually."
            in r.stdout)


@pytest.mark.parametrize("missing", ["--source", "--reason"])
def test_reason_and_source_required_with_close(tmp_path, missing):
    d, _p, _doc_rel = _tier_open_obligation(tmp_path, "sdd")
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    args = {"--source": "claude-edit", "--reason": "x"}
    del args[missing]
    flat = [t for kv in args.items() for t in kv]
    r = _cli("sdd", tmp_path, d, "--close-not-significant", "spec", *flat)
    assert r.returncode == 2 and "error:" in r.stderr
    assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("extra", [
    ["--source", "claude-edit"],
    ["--reason", "x"],
    ["--reopen-not-significant", "<phase>", "--source", "claude-edit"],
    ["--reopen-not-significant", "<phase>", "--reason", "x"],
], ids=["source-alone", "reason-alone", "reopen-source", "reopen-reason"])
def test_reason_and_source_refused_without_close(tmp_path, tier, extra):
    d, _p, _doc_rel = _tier_open_obligation(tmp_path, tier)
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    extra = [_TIER[tier][2] if t == "<phase>" else t for t in extra]
    r = _cli(tier, tmp_path, d, *extra)
    assert r.returncode == 2 and "error:" in r.stderr
    assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


@pytest.mark.parametrize("reason,ok", [
    ("é" * 200, True),
    ("  " + "a" * 200 + "  ", True),
    ("a" * 201, False),
    ("   ", False),
    ("fixed a typo\n", False),
    ("two\rlines", False),
    ("two lines", False),
], ids=["200-multibyte", "200-after-strip", "201", "blank", "trailing-newline", "cr",
        "u2028"])
def test_reason_boundaries(tmp_path, reason, ok):
    d, _p, doc_rel = _tier_open_obligation(tmp_path, "sdd")
    before = (tmp_path / ".sdd" / "pending-review.json").read_bytes()
    r = _close_cli("sdd", tmp_path, d, reason=reason)
    if ok:
        assert r.returncode == 0, r.stdout + r.stderr
        assert _marker(tmp_path)["closed"][doc_rel]["reason"] == reason.strip()
    else:
        assert r.returncode == 2 and "--reason" in r.stderr
        assert (tmp_path / ".sdd" / "pending-review.json").read_bytes() == before


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_reopen_cli_success_and_nothing_to_reopen(tmp_path, tier):
    d, p, doc_rel = _tier_open_obligation(tmp_path, tier)
    phase = _TIER[tier][2]
    stored = _stored(p)
    assert _close_cli(tier, tmp_path, d).returncode == 0
    r = _cli(tier, tmp_path, d, "--reopen-not-significant", phase)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (f"Reopened upstream panel re-review obligation for {doc_rel} (hash {stored}); "
            f"run the panel and stamp its tag.") in r.stdout
    r = _cli(tier, tmp_path, d, "--reopen-not-significant", phase)
    assert r.returncode == 0
    assert f"Nothing to reopen for {doc_rel}: an obligation is already open." in r.stdout
    data = _marker(tmp_path)
    del data["pending"][doc_rel]
    data["pending"][_OTHER] = {"hash": _H1, "stamped_at": "t", "stamped_at_pass": 0}
    _write_marker(tmp_path, data)
    r = _cli(tier, tmp_path, d, "--reopen-not-significant", phase)
    assert r.returncode == 0
    assert f"Nothing to reopen for {doc_rel}: no not-significant close recorded." in r.stdout


def test_reopen_cli_superseded_exits_4(tmp_path):
    d, _p, doc_rel = _tier_open_obligation(tmp_path, "sdd")
    _close_cli("sdd", tmp_path, d)
    data = _marker(tmp_path)
    data["closed"][doc_rel]["hash"] = _H3
    _write_marker(tmp_path, data)
    r = _cli("sdd", tmp_path, d, "--reopen-not-significant", "spec")
    assert r.returncode == 4
    assert any(l.startswith(f"Not reopened: {doc_rel} — ") for l in r.stdout.splitlines())


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("mode", ["--close-not-significant", "--reopen-not-significant"])
def test_close_mode_exclusive_with_other_modes(tmp_path, tier, mode):
    d, _p, _doc_rel = _tier_open_obligation(tmp_path, tier)
    phase = _TIER[tier][2]
    extra = ["--source", "claude-edit", "--reason", "x"] if mode == "--close-not-significant" else []
    r = _cli(tier, tmp_path, d, mode, phase, *extra, "--decline-pending")
    assert r.returncode == 2 and "not allowed with argument" in r.stderr
    r = _cli(tier, tmp_path, d, mode, phase, *extra, "--approve", phase)
    assert r.returncode == 2 and "not allowed with argument" in r.stderr


def test_exit_close_refused_equals_decline_refused():
    assert bc.EXIT_CLOSE_REFUSED == bc.EXIT_DECLINE_REFUSED == 4


# --- T8 ---------------------------------------------------------------------


def _seed_tier(root, tier):
    d_rel, fname, _phase = _TIER[tier]
    mod = _load_validator(tier)
    (Path(root) / ".git").mkdir(exist_ok=True)
    p = Path(root) / d_rel / fname
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_doc(body="first line\nsecond line", traj_rows=[_traj_row(1, "x")]),
                 encoding="utf-8")
    assert mod.approve_document(p, project_root=Path(root))
    return mod, p, f"{d_rel}/{fname}"


def _apply_edit(p, kind, n=1):
    text = p.read_text(encoding="utf-8")
    if kind == "body":
        new = text.replace("second line", f"second line, edit {n}", 1)
    else:  # mid-file whitespace edit: content_for_hashing keeps it, so the hash moves
        new = text.replace("first line", "first" + " " * (n + 1) + "line", 1)
    assert new != text
    p.write_text(new, encoding="utf-8")


def _validate(tier, root, d, *extra):
    return _cli(tier, root, d, *extra)


def _pending_checks_json(out):
    data = json.loads(out[out.index("{"):])
    return data.get("pending_review", [])


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("kind", ["body", "whitespace"])
@pytest.mark.parametrize("fmt", ["text", "json"])
def test_not_significant_close_reported_by_validation_and_run_state(tmp_path, tier, kind, fmt):
    mod, p, doc_rel = _seed_tier(tmp_path, tier)
    before_hash = _stored(p)
    _apply_edit(p, kind)
    assert mod.approve_document(p, project_root=tmp_path)
    stored = _stored(p)
    assert stored != before_hash and doc_rel in _marker(tmp_path)["pending"]
    reason = "visibly trivial edit" if kind == "whitespace" else "reworded a sentence"
    d = p.parent
    assert _close_cli(tier, tmp_path, d, reason=reason).returncode == 0
    # Never absent without its record: the obligation left exactly when the record arrived.
    m = _marker(tmp_path)
    assert doc_rel not in m["pending"] and m["closed"][doc_rel]["hash"] == stored

    detail = (f"closed as not significant: {doc_rel} (re-stamp hash {stored}, replaced "
              f"{before_hash}, source claude-edit, ")
    extra = ["--output", "json"] if fmt == "json" else []
    r = _validate(tier, tmp_path, d, *extra)
    if fmt == "json":
        checks = _pending_checks_json(r.stdout)
        assert [c["status"] for c in checks] == [bc.Severity.PASS]
        assert checks[0]["name"] == "pending-review" and checks[0]["detail"].startswith(detail)
        assert checks[0]["detail"].endswith(f"): {reason}")
    else:
        assert "Pending-review: PASSED" in r.stdout and detail in r.stdout
    # Exit code unchanged by the close: equal to the same tree with no marker at all.
    marker = tmp_path / ".sdd" / "pending-review.json"
    saved = marker.read_bytes()
    marker.unlink()
    baseline = _validate(tier, tmp_path, d, *extra).returncode
    marker.write_bytes(saved)
    assert r.returncode == baseline

    rs_out = _cli(tier, tmp_path, d, "--run-state").stdout
    assert f"closed-not-significant: {doc_rel} @ {stored}" in rs_out
    assert "upstream panel re-review pending" not in rs_out


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_second_restamp_opens_new_obligation_beside_close(tmp_path, tier):
    mod, p, doc_rel = _seed_tier(tmp_path, tier)
    _apply_edit(p, "body", 1)
    assert mod.approve_document(p, project_root=tmp_path)
    first = _stored(p)
    d = p.parent
    assert _close_cli(tier, tmp_path, d).returncode == 0
    _apply_edit(p, "body", 2)
    assert mod.approve_document(p, project_root=tmp_path)
    second = _stored(p)
    m = _marker(tmp_path)
    assert m["pending"][doc_rel]["hash"] == second
    assert m["pending"][doc_rel]["prior_hash"] == first
    assert m["closed"][doc_rel]["hash"] == first

    r = _validate(tier, tmp_path, d)
    assert f"upstream panel re-review pending for {doc_rel}" in r.stdout
    assert f"closed as not significant: {doc_rel} (re-stamp hash {first}" in r.stdout
    rs_out = _cli(tier, tmp_path, d, "--run-state").stdout
    assert f"upstream panel re-review pending for {doc_rel}" in rs_out
    assert f"closed-not-significant: {doc_rel} @ {first}" in rs_out


def test_reopen_then_tagged_pass_clears_obligation_and_record(tmp_path):
    mod, p, doc_rel = _seed_tier(tmp_path, "sdd")
    _apply_edit(p, "body")
    assert mod.approve_document(p, project_root=tmp_path)
    stored = _stored(p)
    d = p.parent
    anchor = _marker(tmp_path)["pending"][doc_rel]["stamped_at_pass"]
    assert _close_cli("sdd", tmp_path, d).returncode == 0
    assert _cli("sdd", tmp_path, d, "--reopen-not-significant", "spec").returncode == 0
    m = _marker(tmp_path)
    assert m["pending"][doc_rel]["stamped_at_pass"] == anchor and doc_rel not in m.get("closed", {})
    _add_traj_rows(p, [_traj_row(anchor + 1, f"upstream-panel {stored[:8]}")])
    r = _validate("sdd", tmp_path, d)
    assert f"upstream panel re-review pending for {doc_rel}" not in r.stdout
    assert not (tmp_path / ".sdd" / "pending-review.json").exists()


# --- T9 ---------------------------------------------------------------------

import archive_pass as ap  # noqa: E402
import _fixtures as fx  # noqa: E402

_ARCHIVE = _SCRIPTS / "archive_pass.py"
_CHURN_TAIL = ("(at least half of this pass's HIGHs are regressions; see panel-review.md "
               "§ The Loop, Amendment loops)")


def _hi(n, reg=False, source="devils-advocate"):
    sev = "[HIGH] [REGRESSION]" if reg else "[HIGH]"
    return f"| {sev} | {source} | h{n} | Accepted as risk | Defense: fine |"


def _med_reg(n):
    return f"| [MED] [REGRESSION] | pragmatist | m{n} | Accepted as risk | Defense: fine |"


def _stage_archive(tmp_path, rows, *flags):
    (tmp_path / ".git").mkdir(exist_ok=True)
    p = tmp_path / "01_spec.md"
    fx.stamp_then_stage_pass(p, "sdd", latest_rows=rows, mode="normal")
    r = subprocess.run([sys.executable, str(_ARCHIVE), str(p), "--phase", "1", *flags],
                       capture_output=True, text=True)
    return p, r


def _churn(out):
    return [l for l in out.splitlines() if l.startswith("PANEL-CHURN-ADVISORY:")]


def test_churn_two_highs_one_regression_prints_one_line(tmp_path):
    _p, r = _stage_archive(tmp_path, [_hi(1), _hi(2, reg=True)])
    assert r.returncode == 0, r.stderr
    assert _churn(r.stdout) == [f"PANEL-CHURN-ADVISORY: pass 2 highs=2 high-regressions=1 {_CHURN_TAIL}"]


def test_churn_single_high_regression_prints_without_flag(tmp_path):
    _p, r = _stage_archive(tmp_path, [_hi(1, reg=True)])
    assert _churn(r.stdout) == [f"PANEL-CHURN-ADVISORY: pass 2 highs=1 high-regressions=1 {_CHURN_TAIL}"]


def test_churn_self_check_high_regression_counts(tmp_path):
    _p, r = _stage_archive(tmp_path, [_hi(1, reg=True, source="[SELF-CHECK] (a)")])
    assert _churn(r.stdout) == [f"PANEL-CHURN-ADVISORY: pass 2 highs=1 high-regressions=1 {_CHURN_TAIL}"]


@pytest.mark.parametrize("rows", [
    [_hi(1, reg=True), _hi(2), _hi(3)],
    ["| [MED] | pragmatist | m | Accepted as risk | Defense: fine |"],
], ids=["3-highs-1-regression", "no-high"])
def test_churn_absent_below_threshold(tmp_path, rows):
    _p, r = _stage_archive(tmp_path, rows)
    assert r.returncode == 0, r.stderr
    assert _churn(r.stdout) == []


def test_churn_med_and_low_regressions_count_on_neither_side(tmp_path):
    _p, r = _stage_archive(tmp_path, [_hi(1), _med_reg(1), _med_reg(2)])
    assert _churn(r.stdout) == []
    assert ap.compute_churn_advisory(
        [{"Severity": "[HIGH]"}, {"Severity": "[MED] [REGRESSION]"},
         {"Severity": "[LOW] [REGRESSION]"}], 2) is None


_MODE_GRID = [
    pytest.param(mode + dry + ["--posture", posture], True,
                 id=f"R4c6-{(mode or ['normal'])[0].lstrip('-')}{'-dry' if dry else ''}-{posture}")
    for mode in ([], ["--strict-bar"], ["--cross-check"])
    for dry in ([], ["--dry-run"])
    for posture in ("critical", "standard", "vibe")
] + [
    pytest.param(["--check"], False, id="R4c6-check"),
    pytest.param(["--skip", "mechanical reason"], False, id="R4c6-skip"),
]


@pytest.mark.parametrize("flags,expect", _MODE_GRID)
def test_churn_line_by_mode_dry_run_and_posture(tmp_path, flags, expect):
    _p, r = _stage_archive(tmp_path, [_hi(1), _hi(2, reg=True)], *flags)
    assert len(_churn(r.stdout)) == (1 if expect else 0), r.stdout + r.stderr


def _traj_last_row(text):
    rows = [l for l in text.splitlines() if re.match(r"^\| \d+ ", l)]
    return [c.strip() for c in rows[-1].strip("|").split("|")]


def _panel_log_keys(root):
    log = root / ".sdd" / "panel-log.jsonl"
    if not log.exists():
        return None
    return [sorted(json.loads(l)) for l in log.read_text(encoding="utf-8").splitlines() if l]


def test_churn_leaves_exit_trajectory_and_panel_log_unchanged(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    pa, ra = _stage_archive(a, [_hi(1), _hi(2, reg=True)])
    pb, rb = _stage_archive(b, [_hi(1), _hi(2)])
    assert ra.returncode == rb.returncode == 0
    assert _churn(ra.stdout) and not _churn(rb.stdout)
    row_a, row_b = _traj_last_row(pa.read_text()), _traj_last_row(pb.read_text())
    assert "churn" not in row_a[-1].lower() and "churn" not in row_b[-1].lower()
    assert _panel_log_keys(a) == _panel_log_keys(b)


def test_churn_highs_equals_new_trajectory_row_highs(tmp_path):
    p, r = _stage_archive(tmp_path, [_hi(1), _hi(2, reg=True), _hi(3, reg=True)])
    line = _churn(r.stdout)[0]
    highs = re.search(r"highs=(\d+)", line).group(1)
    assert highs == _traj_last_row(p.read_text())[2] == "3"


def test_churn_line_between_strict_bar_signal_and_roster_advisory(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    p = tmp_path / "01_spec.md"
    fx.stamp_then_stage_pass(p, "sdd", latest_rows=[_hi(1, reg=True)], mode="normal")
    monkeypatch.setattr(ap, "detect_strict_bar_signal", lambda *a, **k: "STRICT-BAR-SIGNAL: x")
    monkeypatch.setattr(sys, "argv", ["archive_pass.py", str(p), "--phase", "1",
                                      "--posture", "standard"])
    with pytest.raises(SystemExit) as exc:
        ap.main()
    assert exc.value.code == 0
    out = capsys.readouterr().out.splitlines()
    idx = {k: next(i for i, l in enumerate(out) if l.startswith(k))
           for k in ("STRICT-BAR-SIGNAL:", "PANEL-CHURN-ADVISORY:", "PANEL-ROSTER-ADVISORY:")}
    assert idx["STRICT-BAR-SIGNAL:"] < idx["PANEL-CHURN-ADVISORY:"] < idx["PANEL-ROSTER-ADVISORY:"]


def test_churn_exception_warns_on_stderr_and_exits_0(tmp_path, monkeypatch, capsys):
    (tmp_path / ".git").mkdir()
    p = tmp_path / "01_spec.md"
    fx.stamp_then_stage_pass(p, "sdd", latest_rows=[_hi(1, reg=True)], mode="normal")

    def boom(*_a, **_k):
        raise RuntimeError("simulated")

    monkeypatch.setattr(ap, "compute_churn_advisory", boom)
    monkeypatch.setattr(sys, "argv", ["archive_pass.py", str(p), "--phase", "1"])
    with pytest.raises(SystemExit) as exc:
        ap.main()
    assert exc.value.code == 0
    cap = capsys.readouterr()
    assert "warning: churn advisory not computed (RuntimeError)" in cap.err
    assert _churn(cap.out) == []


def test_format_churn_advisory_literal():
    adv = ap.ChurnAdvisory(pass_n=4, highs=2, high_regressions=1)
    assert ap.format_churn_advisory(adv) == (
        "PANEL-CHURN-ADVISORY: pass 4 highs=2 high-regressions=1 (at least half of this "
        "pass's HIGHs are regressions; see panel-review.md § The Loop, Amendment loops)")


# --- T10 --------------------------------------------------------------------

import run_state_snapshot as _snap  # noqa: E402

_ARTIFACTS = ["specs/F1-x/01_spec.md", "specs/F1-x/02_design.md", "specs/F1-x/03_tasks.md",
              "blueprint/SCOPE.md", "blueprint/ARCHITECTURE.md", "blueprint/PLAN.md"]


def _qc(art, *flags):
    return subprocess.run([sys.executable, str(_ARCHIVE), str(art), "--phase", "1",
                           "--question-check", *flags], capture_output=True, text=True)


def _q_art(root, rel, text):
    (Path(root) / ".git").mkdir(exist_ok=True)
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


_TWO_Q = "# Doc\n\n## Open Questions\n\n- [ ] Q1: which store?\n- [x] Q2: settled\n"


@pytest.mark.parametrize("rel", _ARTIFACTS)
def test_question_check_names_unchecked_only(tmp_path, rel):
    p = _q_art(tmp_path, rel, _TWO_Q)
    r = _qc(p)
    assert r.returncode == 2, r.stderr
    lines = r.stdout.splitlines()
    assert lines[0].startswith("OPEN-QUESTIONS: 1 unchecked in ")
    assert lines[0].endswith("; no panel pass may be dispatched until each is resolved")
    assert lines[1:] == ["  line 5: - [ ] Q1: which store?"]
    assert "Q2" not in r.stdout


def test_question_check_none_exits_0(tmp_path):
    p = _q_art(tmp_path, "specs/F1-x/01_spec.md", "# Doc\n\n## Open Questions\n\n- [x] Q1: done\n")
    r = _qc(p)
    assert r.returncode == 0
    assert r.stdout.splitlines() == [f"OPEN-QUESTIONS: none unchecked in {p}"]


_PARITY = (
    "# Doc\n\n"                                     # 1-2
    "## Objective\n\n"                              # 3-4
    "- [ ] Q3: out of section?\n"                   # 5
    "  - [ ] Q4: indented, out of section\n\n"      # 6-7
    "```\n- [ ] Q5: fenced\n```\n\n"                # 8-11
    "-\n[ ] Q6: split across a line\n\n"            # 12-14
    "## Open Questions\n\n"
    "- [x] Q1: checked\n"
)


@pytest.mark.parametrize("tier,rel,args", [
    ("sdd", "specs/F1-x/spec.md", ["--phase", "spec"]),
    ("blueprint", "blueprint/SCOPE.md", ["--phase", "scope"]),
])
def test_question_check_parity_fixture_matches_validator(tmp_path, tier, rel, args):
    p = _q_art(tmp_path, rel, _PARITY)
    r = _qc(p)
    assert r.returncode == 2
    named = [l for l in r.stdout.splitlines() if l.startswith("  line ")]
    assert [l.split(":", 1)[0] for l in named] == ["  line 5", "  line 9", "  line 12"]
    assert "Q4" not in r.stdout and "Q1" not in r.stdout
    v = subprocess.run([sys.executable, str(_VALIDATORS[tier]), str(p.parent), *args,
                        "--project-root", str(tmp_path)], capture_output=True, text=True)
    line = next(l for l in v.stdout.splitlines() if "has no unresolved open questions" in l)
    assert f"{len(named)} unchecked question(s) found" in line


def test_question_check_writes_nothing(tmp_path):
    p = _q_art(tmp_path, "specs/F1-x/01_spec.md", _TWO_Q)
    before = _snap.snapshot_tree(tmp_path)
    _qc(p)
    _qc(p, "--terminal")
    assert _snap.snapshot_tree(tmp_path) == before


def test_question_check_directory_path_exits_3(tmp_path):
    d = tmp_path / "specs" / "F1-x"
    d.mkdir(parents=True)
    r = _qc(d)
    assert r.returncode == 3 and "error: artifact not found:" in r.stderr


def test_question_check_undecodable_file_exits_3(tmp_path):
    p = tmp_path / "01_spec.md"
    p.write_bytes(b"# Doc\n\xff\xfe\xfa\n")
    r = _qc(p)
    assert r.returncode == 3
    assert r.stderr.startswith(f"error: cannot read ") and r.stdout == ""


@pytest.mark.parametrize("rel", ["specs/F1-x/03_tasks.md", "blueprint/PLAN.md"])
def test_question_check_terminal_artifact_needs_no_terminal_flag(tmp_path, rel):
    p = _q_art(tmp_path, rel, _TWO_Q)
    r = _qc(p)
    assert r.returncode == 2 and "TERMINAL_FILENAMES" not in r.stderr


@pytest.mark.parametrize("flag", [["--terminal"], ["--posture", "vibe"],
                                  ["--panel-roster", "user-advocate,devils-advocate,pragmatist"]])
def test_question_check_ignored_flag_with_unchecked_question_exits_2(tmp_path, flag):
    p = _q_art(tmp_path, "specs/F1-x/01_spec.md", _TWO_Q)
    alone, both = _qc(p), _qc(p, *flag)
    assert both.returncode == 2
    assert (both.stdout, both.stderr) == (alone.stdout, alone.stderr)


def test_question_check_in_flag_matrix():
    import _flag_matrix as fm
    assert "--question-check" in fm.MODES
    refused = {frozenset(p) for p in fm.REFUSED_PAIRS}
    for other in ("--zone-diff", "--heading-diff", "--posture-report", "--no-notice", "--skip",
                  "--strict-bar", "--cross-check", "--check", "--dry-run"):
        assert frozenset({"--question-check", other}) in refused
    for other in ("--terminal", "--posture", "--panel-roster"):
        assert ("--question-check", other) in fm.IGNORED_PAIRS


def test_archive_pass_docstring_names_question_check():
    doc = ap.__doc__
    usage = doc[doc.index("Usage:"):doc.index("`--phase` is required")]
    assert "--question-check" in usage
    codes = doc[doc.index("Exit codes:"):].splitlines()
    i = next(n for n, l in enumerate(codes) if l.strip().startswith("2 "))
    entry = [codes[i]] + [l for l in codes[i + 1:i + 3] if l.startswith("       ")]
    assert "unchecked open questions" in " ".join(entry)


# --- T11 --------------------------------------------------------------------

_SKILLS = _SCRIPTS.parent / "skills"
_TIERS = ("spec-driven-dev", "project-blueprint")


def _ref(tier, name):
    return (_SKILLS / tier / "references" / name).read_text(encoding="utf-8")


def _section(text, heading, *, level=2):
    """The body of the `heading` section up to the next heading of the same or
    a higher level."""
    i = text.index(heading)
    marks = "#" * level
    rest = text[i + len(heading):]
    import re as _re
    m = _re.search(rf"^#{1,{level}} ", rest, _re.M)
    return heading + (rest if m is None else rest[:m.start()])


def _scoped(tier):
    return _section(_ref(tier, "panel-review-modes.md"), "## Scoped late pass (manually scoped)")


# Captured from main before T11's edit (byte-identity pins).
_KEPT_EVIDENCE = '**Evidence condition.** The orchestrator may pre-load evidence it **already holds** from having applied the fixes — supplying evidence is structural (it is context), not behavioural (it is not depth). Only what is already held. Gathering evidence *specially* in order to pre-load it moves verification onto the main thread and forfeits the saving entirely.'
_KEPT_FRESH_CONTEXT = '**Fresh-context corollary.** An orchestrator resuming a mid-loop artifact after a **context reset** holds no such evidence, so it supplies none — and must not go and gather some in order to have something to pre-load. A fresh context makes that the default temptation rather than an unusual one.'
_KEPT_SCOPE_NOT_BAR = '**Scope, not bar.** This sanctions the **scope** a panelist is pointed at, never the **severity bar** it applies. Raising the bar is a different and already-shipped mode, user-requestable at any pass — see `panel-review-convergence.md` § Strict-Bar Convergence Mode, which carries an exit cross-check that a hand-rolled bar-raise does not.'
_KEPT_NEVER_ADDED = '### What must never be added (the obligation test)\n\nThe discriminator for any future edit to this section: **a clause that removes work is admissible; a clause that creates an obligation is not.** A clause that creates an obligation rebuilds precisely the cost this mode exists to remove. Apply that test before adding anything here.\n\nFour shapes are therefore prohibited:\n\n- **No depth prescription.** Never direct a panelist to read at full depth, or to any other prescribed depth. It converts a permission into a mandate, which is the whole cost back.\n- **No read-through floor** for the unchanged remainder, at any non-zero value. A floor is a mandate wearing a smaller number.\n- **No tool-call budget.** It measures the wrong thing, and is satisfied by a panelist that reads less carefully in fewer calls.\n- **No escalation hatch** — no needs-verification route handing work back to the orchestrator. It relocates verification onto the main thread, the most expensive context available, and is unenforceable on a stateless agent besides.\n\n**The withdrawn-attempt record.** A mechanized form of this idea was built here and then withdrawn, after an A/B dogfood measured it *increasing* panelist tool-use — attributed to exactly the full-depth mandate and non-zero read-through floor prohibited above. A reviewer proposing a safety clause here is proposing to re-run that experiment.'

_SCOPED_DEFAULT = [
    "On every pass after a loop's first, the dispatch is scoped by default, for an artifact of any size",
    "the previous pass's work-list rows and the drafting agent's return",
    "names what changed since the previous pass and what is settled",
]
_UNSCOPED_KINDS = [
    "the previous pass raised two or more HIGHs",
    "a loop's second pass dispatched with less than the full roster, for any reason",
    "a STRICT-BAR pass",
    "a cross-check pass",
    "a pass the user asked to have reviewed in full",
    "after a context reset, when you hold neither the previous pass's work-list rows nor the drafting agent's return",
]


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", _SCOPED_DEFAULT)
def test_doctrine_scoped_default_statement(tier, clause):
    assert clause in _scoped(tier)


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("kind", _UNSCOPED_KINDS)
def test_doctrine_scoped_names_each_unscoped_kind(tier, kind):
    sec = _scoped(tier)
    lead = sec.index("**Dispatched unscoped instead:**")
    bullets = [l for l in sec[lead:].split("\n\n", 2)[1].splitlines() if l.startswith("- ")]
    assert len(bullets) == 6
    assert sum(kind in b for b in bullets) == 1


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_scoped_pass_three_tapered_combination(tier):
    assert "From pass 3, a tapered pass is also scoped unless another exception applies." in _scoped(tier)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_scoped_brief_names_fix_claims(tier):
    assert ("For each fix the previous pass applied, the brief names the new claim or rationale "
            "that fix introduced, as the likeliest place for the next findings.") in _scoped(tier)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_scoped_brief_names_suppression_lists(tier):
    assert ("The brief names the `### Sealed dispositions` and `### Deferred dispositions` lists "
            "as suppression inputs to read") in _scoped(tier)


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "A clean result is an acceptable answer for a scoped pass.",
    'This pass was scoped; say "full read next pass" to have the next pass reviewed in full.',
    "honoured on the next pass",
    "A pass dispatched unscoped under one of these exceptions says which one in its summary.",
])
def test_doctrine_scoped_clean_result_and_summary_lines(tier, clause):
    assert clause in _scoped(tier)


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "a finding outside the changed regions is disposed under step 8's priced-edit rule like any other",
    "accepted with a `Defense:` that names its downstream owner, not disposed `Deferred`",
])
def test_doctrine_scoped_out_of_region_disposal(tier, clause):
    assert clause in _scoped(tier)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_scoped_unchanged_paragraphs(tier):
    sec = _scoped(tier)
    for kept in (_KEPT_EVIDENCE, _KEPT_FRESH_CONTEXT, _KEPT_SCOPE_NOT_BAR, _KEPT_NEVER_ADDED):
        assert kept in sec
    assert _scoped("spec-driven-dev") == _scoped("project-blueprint")


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_modes_preamble_names_later_pass_trigger(tier):
    text = _ref(tier, "panel-review-modes.md")
    line = next(l for l in text.splitlines() if l.startswith("> **Loaded on demand.**"))
    assert ("a pass after a loop's first is about to be dispatched, which is scoped by default "
            "(scoped late pass)") in line
    assert ("Every pass after a loop's first needs this file's scoped late pass section; the rest "
            "of the normal loop, panelists, format contract, and Synthesizer Self-Check all live "
            "in `panel-review.md`.") in line
    assert "A NORMAL panel pass never needs it" not in line
    assert "persisted posture is `vibe`" in line


# --- T12 --------------------------------------------------------------------


def _digest_item1(tier):
    text = _ref(tier, "panel-review.md")
    return next(l for l in text.splitlines() if l.startswith("1. Pick the three panelists"))


def _step1(tier):
    text = _ref(tier, "panel-review.md")
    loop = text[text.index("## The Loop"):]
    return loop[loop.index("1. **Dispatch"):loop.index("\n2. **Synthesize")]


def _step8(tier):
    text = _ref(tier, "panel-review.md")
    loop = text[text.index("## The Loop"):text.index("## Applying a pass's fixes")]
    return loop[loop.index("\n8. "):]


_POINTER = "A pass after a loop's first is scoped by default"
_MODES_REF = "`panel-review-modes.md` § Scoped late pass (manually scoped)"


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("site", ["digest", "step1"])
def test_doctrine_digest_and_step1_point_to_scoped_default(tier, site):
    text = _digest_item1(tier) if site == "digest" else _step1(tier)
    assert _POINTER in text and _MODES_REF in text
    assert "read those file(s) from disk in full" in text
    assert (_digest_item1("spec-driven-dev") == _digest_item1("project-blueprint")
            or site == "digest")


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step1_scoped_read_instruction_keeps_suppression(tier):
    s = _step1(tier)
    assert 'on a scoped pass the scope brief replaces "in full" in the read instruction' in s
    assert "Do not re-raise items in the Sealed dispositions list unless you have new substantive evidence" in s
    assert "For items in Deferred dispositions: the concern has already been routed" in s


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step1_review_scope_resolves_to_scope_brief(tier):
    s = _step1(tier)
    anchor = '"exactly as directed above" means the scope brief'
    assert anchor in s
    block = s[s.index("**Review scope — include this text verbatim"):]
    block = block[:block.index("Regressions caught this pass")]
    assert anchor not in block


_PRE_DISPATCH_STEP1 = [
    "`archive_pass.py <artifact> --phase <N> --question-check`",
    "including a loop's first pass, an upstream re-review pass and a Lightweight Mode pass",
    "dispatch nothing while it exits non-zero",
    "resolve each unchecked question with the user before dispatch",
    "restructured, not answered",
    "a named prerequisite, a Risk or a Decision Point",
    "through the phase's drafting agent only on the user's confirmation",
]
_PRE_DISPATCH_DIGEST = [
    "`archive_pass.py <artifact> --phase <N> --question-check`",
    "before every pass's dispatch",
    "including a loop's first pass, an upstream re-review pass and a Lightweight Mode pass",
    "do not dispatch while it reports any unchecked question",
]


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("site,clause",
                         [("step1", c) for c in _PRE_DISPATCH_STEP1]
                         + [("digest", c) for c in _PRE_DISPATCH_DIGEST])
def test_doctrine_pre_dispatch_question_check_rule(tier, site, clause):
    text = _step1(tier) if site == "step1" else _digest_item1(tier)
    assert clause in text
    if site == "digest":
        sentence = next(x for x in text.split(". ") if "before every pass's dispatch" in x)
        for c in _PRE_DISPATCH_DIGEST[1:]:
            assert c in sentence
    assert _step1("spec-driven-dev") == _step1("project-blueprint")


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step8_fresh_read_sentence_replaced(tier):
    s = _step8(tier)
    assert "Each new pass reads the full doc fresh" not in s
    assert "Each new pass is dispatched per `panel-review-modes.md` § Scoped late pass (manually scoped) — scoped by default after a loop's first pass, read in full under that section's exceptions — and still receives the cleared `### Latest pass detail` and the cumulative `### Sealed dispositions` list (panelists are instructed not to re-raise sealed items unless they have new substantive evidence)." in s
    assert "the ideal case for the scoped default" in s
    assert "the ideal case for the manually scoped pass" not in s


def _situational(tier):
    return _section(_ref(tier, "panel-review.md"), "## Situational panel modes (loaded on demand)")


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_situational_bullet_trigger(tier):
    bullet = next(l for l in _situational(tier).splitlines()
                  if l.startswith("- **Scoped late pass (manually scoped)**"))
    assert "before dispatching any pass after a loop's first" in bullet


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_situational_lead_in_names_later_pass_trigger(tier):
    sec = _situational(tier)
    assert ("Six panel behaviours live in two sibling references, loaded only when a specific "
            "trigger fires — for the Scoped late pass, that trigger is any pass after a loop's "
            "first:") in sec
    assert "a NORMAL pass never needs them" not in sec


# --- T13 --------------------------------------------------------------------


_STEP_OPENERS = {1: "\n1. **Dispatch", 2: "\n2. **Synthesize", 3: "\n3. For each remaining concern",
                 4: "\n4. Write every concern", 5: "\n5. Run the **Synthesizer Self-Check**"}


def _loop_step(tier, n):
    """Top-level step `n` of § The Loop, keyed on its opening words (step 2
    holds a nested numbered list, so a bare `\\n3. ` is ambiguous)."""
    text = _ref(tier, "panel-review.md")
    loop = text[text.index("## The Loop"):text.index("## Applying a pass's fixes")]
    start = loop.index(_STEP_OPENERS[n])
    return loop[start:loop.index(_STEP_OPENERS[n + 1], start)]


_GUARDS = [
    "a fix that would add a secret, a configuration setting or a refusal path (a startup "
    "refusal or any other) to the artifact is disposed `User input needed`, never `Addressed` "
    "on your own judgment",
    "any claim about the code its fix rests on (that something exists, is exposed, is covered "
    "or is unreachable) is checked against source and the citation recorded in the row's Notes",
    "when the premise is false, the row records the verified position instead of a weakened fix",
    "When panelists disagree on a fact, decide it from source and cite the source in Notes; do "
    "not average their severities.",
    "A disposition never adds goal-level semantics that neither the artifact nor its upstream "
    "states (such as a new boundary rule, total or resume rule)",
    "disposed `User input needed` or routed upstream",
    "Every re-grade is recorded in the row's Notes with the grade the panelist gave and the "
    "reason the row meets the new grade.",
]


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", _GUARDS)
def test_doctrine_disposition_guard(tier, clause):
    step3 = _loop_step(tier, 3)
    block = step3[step3.index("**Disposition guards.**"):]
    assert clause in block
    assert block.rstrip().endswith(step3.rstrip()[-40:])  # the block ends step 3


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_stale_commit_hash_med_guard(tier):
    step1 = _loop_step(tier, 1)
    med = next(l for l in step1.splitlines() if l.lstrip().startswith("- `[MED]`"))
    assert med.rstrip().endswith('never HIGH. A stale commit hash cited as provenance is '
                                 'citation drift, at most `[MED]`.')
    high = next(l for l in step1.splitlines() if l.lstrip().startswith("- `[HIGH]`"))
    assert "stale commit hash" not in high


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "A fix writes the resolved state only",
    "commentary on superseded options, earlier drafts' errors, or what the artifact declines "
    "to decide goes in the row's Notes",
    "a resolved question is recorded as the decision and its reason, with the other options "
    "deleted rather than struck through",
])
def test_doctrine_resolved_state_only_guard(tier, clause):
    assert clause in _loop_step(tier, 4)


# --- T14 --------------------------------------------------------------------

_CAP_FIRST = 'If unresolved HIGH concerns remain after 5 passes, stop and ask the user, naming the cost of each choice: continue reviewing (another pass of up to 3 panelists; the cap counter resets, so this question does not return for 5 more passes), simplify or delete `<passage>` (one drafting dispatch, then the next pass reviews the result; the counter keeps counting, so this question returns after that pass if unresolved HIGHs remain), or move on (no further pass; each remaining HIGH stands as a known risk or, where a downstream artifact exists, is deferred to a later phase, unreviewed by another pass).'


def _loop(tier):
    text = _ref(tier, "panel-review.md")
    return text[text.index("## The Loop"):text.index("## Applying a pass's fixes")]


def _step6(tier):
    loop = _loop(tier)
    return loop[loop.index("\n6. Run `python"):loop.index("\n7. **Halt-trigger check.**")]


def _amendment(tier):
    loop = _loop(tier)
    return loop[loop.index("**Amendment loops.**"):]


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step6_relays_advisories_in_printed_order(tier):
    s = _step6(tier)
    assert ("relay every advisory line in printed order (`STRICT-BAR-SIGNAL:`, "
            "`PANEL-CHURN-ADVISORY:`, `PANEL-ROSTER-ADVISORY:`)") in s
    assert "relay the `PANEL-CHURN-ADVISORY:` line to the user" in s
    assert "see **Amendment loops**" in s


_AMENDMENT_CLAUSES = [
    "when the same section drew a HIGH on this pass and the previous one, or `archive_pass.py` "
    "printed `PANEL-CHURN-ADVISORY:`",
    "a section is the `## <H2> > ### <H3>` heading pair the work-list rows and the drafting "
    "agent's `<site>` lines name",
    "says where this pass's HIGHs landed (in the artifact's own commitments, or in text the "
    "previous pass's fixes wrote), names the section, and offers the user the choice to "
    "simplify or delete that passage",
    "When no single section stands out, the relay says so and makes no offer.",
    "The offer is disclosure, not a stop.",
    "after a context reset, when you hold neither the previous pass's work-list rows nor the "
    "drafting agent's return, the relay and the pass summary say so and make no diagnosis",
    "routed as a substantive change through the phase's drafting agent",
    "Before dispatching a loop's fourth pass or any later pass",
    "the check is omitted",
    "reports the result in the pass summary",
]


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", _AMENDMENT_CLAUSES)
def test_doctrine_amendment_loops_clause(tier, clause):
    assert clause in _amendment(tier)


@pytest.mark.parametrize("tier,files,terminal", [
    ("spec-driven-dev", "`phase-specify.md` and `phase-design.md`", "the Tasks phase carries no altitude rule"),
    ("project-blueprint", "`phase-scope.md` and `phase-architecture.md`", "the Plan phase carries no altitude rule"),
])
def test_doctrine_fourth_pass_altitude_check_names_tier_files(tier, files, terminal):
    block = _amendment(tier)
    assert files in block and terminal in block
    a, b = _amendment("spec-driven-dev"), _amendment("project-blueprint")
    norm = lambda x: (x.replace("`phase-specify.md` and `phase-design.md`", "@F")
                       .replace("`phase-scope.md` and `phase-architecture.md`", "@F")
                       .replace("the Tasks phase", "@T").replace("the Plan phase", "@T"))
    assert norm(a) == norm(b)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_cap_question_three_choices_with_costs(tier):
    s = _step8(tier)
    head, tail = _CAP_FIRST.split("`<passage>`")
    assert head in s and tail in s
    assert ("When no single passage stands out, omit the simplify-or-delete choice and say so "
            "in the question.") in s
    assert "stop and ask the user: continue reviewing, or move on." not in s
    assert "it is the user electing to move on with unresolved HIGHs outstanding" in s


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_simplification_working_file_names(tier):
    block = _amendment(tier)
    assert "named as the first promote route of the pass that will review it" in block
    assert "`<stem>-snapshot-p<K+1>.md`" in block and "`<stem>-draft-p<K+1>.md`" in block
    assert "route suffix `-2`" in block


# --- T15 --------------------------------------------------------------------


def _autonomy(tier):
    return _section(_ref(tier, "panel-review.md"), "## Autonomy Boundary")


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_autonomy_unchecked_question_stop(tier):
    rows = [l for l in _autonomy(tier).splitlines() if l.startswith("|")]
    hit = [r for r in rows if "An unchecked open question that `--question-check` reports before a dispatch" in r]
    assert len(hit) == 1
    assert hit[0].split("|")[1].strip() == ""  # stop-and-ask column only


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_autonomy_cap_row_three_choices(tier):
    s = _autonomy(tier)
    assert ("The 5-pass cap gate (continue reviewing, simplify or delete the passage, or move on, "
            "when HIGH remain after 5 passes; the simplify-or-delete choice is omitted when no "
            "single passage stands out)") in s
    assert '"continue reviewing, or move on?"' not in s


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_autonomy_rule_b_and_d_lists(tier):
    s = _autonomy(tier)
    rule_b = next(l for l in s.splitlines() if l.startswith("- **(b)"))
    rule_d = next(l for l in s.splitlines() if l.startswith("- **(d)"))
    assert "the 5-pass cap continue / simplify-or-delete / move-on" in rule_b
    assert ("(the phase gate, a genuine judgment call, Halt, the 5-pass cap, the STRICT-BAR "
            "entry, an unchecked open question before dispatch, the upstream panel re-review "
            "question for a significant edit)") in rule_d  # post-T21 list
    assert "the upstream panel re-review question" in rule_b


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "every question on the stop-and-ask side carries, inside the question text itself (for "
    "example an AskUserQuestion prompt), the decision being asked, each option's cost, the "
    "recommended option and that option's own downside",
    "Before a question about timing or rollout, say concretely what callers or users will see change",
])
def test_doctrine_autonomy_self_contained_questions(tier, clause):
    assert clause in _autonomy(tier)


# --- T16 --------------------------------------------------------------------

_CAP_ROW_MID = "→ stop at the cap gate (ask the user, with each option's cost, per `panel-review.md` § The Loop step 8: continue reviewing, simplify or delete the passage the HIGHs keep landing in, or move on; when no single passage stands out, the simplify-or-delete choice is omitted and the question says so). "
_ENTRY_COSTS = 'Yes: the next pass uses the strict-bar prompts, and exiting strict bar costs one extra cross-check pass, which does not count toward the cap. No: the next pass stays NORMAL, and the trigger may fire again after it. '


def _conv(tier):
    return _ref(tier, "panel-review-convergence.md")


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("mode,tail", [("NORMAL", "Under cap → stay NORMAL"),
                                       ("STRICT-BAR", "Under cap → dispose the strict HIGHs")])
def test_doctrine_convergence_cap_rows_three_choices(tier, mode, tail):
    row = next(l for l in _conv(tier).splitlines()
               if l.startswith(f"| {mode} | unresolved HIGHs remain |"))
    assert _CAP_ROW_MID + tail in row
    assert "ask user: continue or move on" not in row


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_cap_accounting_simplify_row(tier):
    s = _conv(tier)
    acct = s[s.index("### Cap accounting"):s.index("### Interaction with other exits")]
    assert ('| User chooses "simplify or delete" at the 5-pass cap gate | No — the simplification '
            "is routed as a substantive change through the phase's drafting agent; the counter "
            "keeps counting") in acct
    assert '| User chooses "move on" / accepts remaining HIGHs at the 5-pass cap gate | N/A — the loop exits |' in acct


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("which", ["phase-1-2", "phase-3"])
def test_doctrine_strict_bar_entry_questions_name_costs(tier, which):
    qs = [l for l in _conv(tier).splitlines()
          if l.startswith('> "Strict-bar trigger fired') and "Switch the next pass" in l]
    assert len(qs) == 2
    q = qs[0] if which == "phase-1-2" else qs[1]
    assert ("Switch the next pass to strict-bar mode? " + _ENTRY_COSTS + "(yes / no)") in q


# --- T17 --------------------------------------------------------------------


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_troubleshooting_cap_entry_three_choices(tier):
    s = _section(_ref(tier, "troubleshooting.md"),
                 "## Panel review hits the 5-pass cap with unresolved HIGH concerns remaining")
    sol = next(l for l in s.splitlines() if l.startswith("- **Solution:**"))
    for clause in ("continue reviewing", "simplify or delete", "move on",
                   "When no single passage stands out, omit the simplify-or-delete choice and say so.",
                   "the full roster", "remaining HIGH"):
        assert clause in sol
    assert "accept remaining HIGH concerns as known risks" not in s
    assert "3 panelists" not in sol


# --- T18 --------------------------------------------------------------------

_HC = {"spec-driven-dev": ("validate_spec.py specs/F<n>-<slug>/", ("spec.md", "design.md", "tasks.md")),
       "project-blueprint": ("validate_blueprint.py blueprint/", ("SCOPE.md", "ARCHITECTURE.md", "PLAN.md"))}


def _reapproval(tier):
    text = _ref(tier, "hash-and-cascade.md")
    sec = text[text.index("## Re-Approval After Edits"):]
    return sec[:sec.index("\n## ", 5)]


def _hc_step(tier, n):
    sec = _reapproval(tier)
    opener = {2: "\n2. **Re-stamp silently.**", 3: "\n3. **Upstream panel re-review.**",
              4: "\n4. **Cascade"}
    i = sec.index(opener[n])
    return sec[i:sec.index(opener[n + 1], i)] if n + 1 in opener else sec[i:]


def _sub(tier, letter):
    s = _hc_step(tier, 3)
    i = s.index(f"\n   {letter}. **")
    nxt = chr(ord(letter) + 1)
    j = s.find(f"\n   {nxt}. **", i)
    return s[i:j if j != -1 else len(s)]


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "The source tag is a record only; it decides nothing.",
    "git reflog",
    "when no git signal is conclusive the note takes `user-edit`",
    "the tag may then be inaccurate",
    "`user-edit`, `claude-edit`, `git-pull`, `git-merge`, `branch-switch`",
])
def test_doctrine_step2_tag_is_record_only(tier, clause):
    assert clause in _hc_step(tier, 2)


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("letter,clause", [
    ("a", "**Apply the four-criterion triviality test (AD3).**"),
    ("b", "**Significance judgment.**"),
    ("b", "reverses a sealed disposition; changes the meaning of an approved requirement; adds or "
          "removes an acceptance criterion; or interacts across requirements"),
    ("b", "judged against these four conditions, not against the edit's source or how small the "
          "edit feels"),
    ("b", "A doubtful case is significant."),
    ("b", "A visibly trivial edit is never significant."),
])
def test_doctrine_step3_significance_conditions(tier, letter, clause):
    assert clause in _sub(tier, letter)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step3_significance_table_rows_per_tier(tier):
    b = _sub(tier, "b")
    table = b[b.index("**Significance readings for this tier.**"):]
    rows = [l.strip() for l in table.splitlines() if l.strip().startswith("| `")]
    _cmd, names = _HC[tier]
    assert [r.split("|")[1].strip() for r in rows] == [f"`{n}`" for n in names]
    other = _HC["project-blueprint" if tier == "spec-driven-dev" else "spec-driven-dev"][1]
    assert not any(f"`{n}`" in table for n in other)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step3_outcome_notes_and_commands(tier):
    import test_hash_and_cascade_parity as hp
    c = _sub(tier, "c")
    cmd, _names = _HC[tier]
    trivial = (f"{cmd} --close-not-significant <phase> --source <step-2 tag> "
               f'--reason "visibly trivial edit"')
    assert trivial in c and hp.INTERFACE_I3 in c
    assert c.index(trivial) < c.index(hp.INTERFACE_I3)
    assert '--reason "<why>"' in c
    note = ("`Upstream panel re-review: skipped — not significant: <why none of the four conditions "
            'holds>; to run it anyway, ask "run the upstream panel re-review on `<file>` now"`')
    assert note in c and "before any step-4 output" in c
    assert "the lean-yes prompt, whatever the edit's source" in c


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "emit no skip note",
    "`not-approved` or `stale-hash`",
    "`obligation-predates-restamp`",
    "whose no-leg is a user `--decline-pending`",
    "`held-back`",
    "`--restore-anchor`",
])
def test_doctrine_step3_refused_close_next_steps(tier, clause):
    c = _sub(tier, "c")
    refused = c[c.index("exit 4"):]
    assert clause in refused


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step3_source_classification_removed(tier):
    s3 = _hc_step(tier, 3)
    assert "**Recommendation formation.** Determine edit source by deterministic precedence" not in s3
    assert "**Lean classification (for non-trivial diffs):**" not in s3
    assert "treating as non-keystroke per AD1 default" not in _ref(tier, "hash-and-cascade.md")
    for word in ("`keystroke`", "`non-keystroke`", "`ambiguous`"):
        assert word not in s3


# --- T19 --------------------------------------------------------------------


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_upstream_prompts_panelists_and_cost_lines(tier):
    import test_hash_and_cascade_parity as hp
    d = _sub(tier, "d")
    flat = "\n".join(l.strip() for l in d.splitlines())
    assert "\n".join(l.strip() for l in hp.INTERFACE_I1.splitlines()) in flat
    i2 = [hp.INTERFACE_I2_OPENING, hp.INTERFACE_I2_REASON, hp.INTERFACE_I2_PANELISTS,
          hp.INTERFACE_I2_COST, "", hp.INTERFACE_I2_QUESTION]
    assert "\n".join(i2) in flat
    for name in hp.FORBIDDEN_PANELIST_NAMES_INLINE:
        assert name not in d


# --- T20 --------------------------------------------------------------------


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("clause", [
    "--panel-roster <names>`",
    "the loop runs per `panel-review.md`, taper included",
    "the first pass runs the full roster",
    "a later pass dispatches the advisory's survivors without asking",
    "`high-on-tapered-pass`",
    "`--question-check` before each dispatch",
    "`--reopen-not-significant <phase>` before the loop's first pass",
])
def test_doctrine_step3e_roster_and_taper(tier, clause):
    assert clause in _sub(tier, "e")


@pytest.mark.parametrize("tier", _TIERS)
@pytest.mark.parametrize("letter,clause", [
    ("f", "the upstream panel re-review was skipped on a significant edit"),
    ("f", "re-editing re-offers the re-review only when the new edit is significant"),
    ("f", "asking in-session to run the upstream panel re-review on the file is the recovery path"),
    ("g", "re-editing re-offers the re-review only when the new edit is significant"),
    ("g", "asking in-session to run the upstream panel re-review on the file is the recovery path"),
    ("g", "asks the lean-no prompt"),
    ("g", "`--reopen-not-significant <phase>` before the loop starts"),
    ("g", "run the upstream panel re-review on `<file>` now"),
])
def test_doctrine_step3f_3g_significant_edit_recovery(tier, letter, clause):
    assert clause in _sub(tier, letter)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_step4_runs_after_every_step3_exit(tier):
    assert ("Step 4 runs after every step-3 exit: the trivial skip, the not-significant skip, the "
            "yes-path and the no-path.") in _hc_step(tier, 4)


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_opening_and_midstream_state_significance(tier):
    text = _ref(tier, "hash-and-cascade.md")
    opening = text[:text.index("## Entering the Workflow Mid-Stream")]
    assert "significant edits get the upstream panel re-review question" in opening
    assert "consistency-check boundary AND at one earlier point" in opening
    mid = text[text.index("## Entering the Workflow Mid-Stream"):text.index("## Re-Approval After Edits")]
    bullet = next(l for l in mid.splitlines() if "Stale hash or missing hash" in l)
    assert "step 3 runs the significance judgment on a stale-hash entry" in bullet
    assert "the not-significant skip" in bullet
    for gone in ("claude-edit + non-trivial → lean-yes regardless of content category",
                 "fires unless the diff is visibly trivial", "skipped on a lean-yes edit",
                 "no third implicit closer"):
        assert gone not in text


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_net_effect_not_significant_sentence(tier):
    import test_hash_and_cascade_parity as hp
    text = _ref(tier, "hash-and-cascade.md")
    net = next(l for l in text.splitlines() if l.startswith("**Net effect.**"))
    assert hp.C0_NET_LEAD in net and hp.C0_NET_TAIL in net
    assert ("Not-significant edits ripple without a panel too: each closes its obligation with a "
            "recorded `--close-not-significant` and emits its skip note.") in net


@pytest.mark.parametrize("tier", _TIERS)
def test_close_path_guidance_names_owed_and_not_owed_closes(tier):
    import test_hash_and_cascade_parity as hp
    text = _ref(tier, "hash-and-cascade.md")
    sec = _section(text, "### Close-Path Selection Guidance", level=3)
    for clause in ("two sanctioned close paths for a review that is owed, plus one recorded close for a review that is not",
                   "a not-significant skip adds a recorded close",
                   "`--close-not-significant` (the orchestrator's recorded judgment that no review is owed)",
                   "a user waiving an owed review of a significant edit"):
        assert clause in sec
    for anchor in hp.CLOSE_PATH_SHARED_ANCHORS:
        assert anchor in text


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_factual_edit_shortcut_states_significance_rule(tier):
    text = _ref(tier, "hash-and-cascade.md")
    sec = _section(text, "### Common failure: the factual-edit shortcut", level=3)
    assert "\"it's just a factual fix\" is not a test; the four conditions are" in sec
    flags = next(l for l in sec.splitlines() if l.startswith("**The flags are doctrine-classified"))
    for f in ("`--task-tick`", "`--decline-pending`", "`--close-not-significant`",
              "never a way past a significant edit"):
        assert f in flags


# --- T21 --------------------------------------------------------------------

_SKILL = {"spec-driven-dev": _SKILLS / "spec-driven-dev" / "SKILL.md",
          "project-blueprint": _SKILLS / "project-blueprint" / "SKILL.md"}


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_skill_reapproval_passages_state_significance(tier):
    text = _SKILL[tier].read_text(encoding="utf-8")
    para = next(l for l in text.splitlines() if l.startswith("When an approved document is edited"))
    warn = next(l for l in text.splitlines() if l.startswith("> **WARNING:** Re-stamping is silent"))
    mid = next(l for l in text.splitlines() if l.startswith("If users already have artifacts"))
    assert "**fires on every top-level entry**" in para
    assert "asks a re-review question only for a **significant** edit" in para
    assert "any skip emits a one-line note" in para
    assert "without the significance judgment is a flow violation" in para
    assert "four-criterion triviality test, significance judgment, roster-naming re-review prompts," in para
    assert "without the significance judgment is a **flow violation**" in warn
    assert "`--close-not-significant`" in warn and "a recorded not-significant close" in warn
    assert "step 3 runs the significance judgment." in mid
    for passage in (para, warn, mid):
        assert "unless the diff is visibly trivial" not in passage
        assert "source-tag determination" not in passage


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_autonomy_significant_edit_stop(tier):
    rows = [l for l in _autonomy(tier).splitlines() if l.startswith("|")]
    hit = [r for r in rows if "The upstream panel re-review question for a significant edit to an "
           "approved artifact (`hash-and-cascade.md` step 3)" in r]
    assert len(hit) == 1
    assert "significant edit to an approved artifact" in hit[0].split("|")[2]  # stop-and-ask column


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_autonomy_not_significant_close_autonomous(tier):
    rows = [l for l in _autonomy(tier).splitlines() if l.startswith("|")]
    hit = [r for r in rows if "The not-significant close of a re-stamp's obligation "
           "(`--close-not-significant`) and its one-line skip note" in r]
    assert len(hit) == 1
    assert "(`--close-not-significant`)" in hit[0].split("|")[1]  # autonomous column


@pytest.mark.parametrize("tier", _TIERS)
def test_doctrine_autonomy_rule_b_and_d_r9_items(tier):
    s = _autonomy(tier)
    rule_b = next(l for l in s.splitlines() if l.startswith("- **(b)"))
    rule_d = next(l for l in s.splitlines() if l.startswith("- **(d)"))
    assert "the upstream panel re-review question" in rule_b
    assert "the upstream panel re-review question for a significant edit)" in rule_d
