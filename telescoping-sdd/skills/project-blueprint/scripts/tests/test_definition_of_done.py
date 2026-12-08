"""Tests for the Done CLI modes and R6 WARNs (Set 15: `done_cli.py`, C4 and C5)."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent
_REPO_ROOT = Path(__file__).resolve().parents[5]
_SHARED_SCRIPTS = _REPO_ROOT / "telescoping-sdd" / "scripts"
_SHARED_TESTS = _SHARED_SCRIPTS / "tests"
_SDD_SCRIPTS = _REPO_ROOT / "telescoping-sdd" / "skills" / "spec-driven-dev" / "scripts"
for _p in (_SHARED_TESTS, _SHARED_SCRIPTS, _SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _done_fixtures as fx  # noqa: E402
import done_cli  # noqa: E402
import done_definition as dd  # noqa: E402

VERDICT_FAIL = "Completion gate failed. See FAIL items above."
VERDICT_WARN = "Completion gate passed with warnings. Review WARN items above."


# ---------------------------------------------------------------------------
# T10 — the plugin-tree gate loader and completion_gate_runner (I8)
# ---------------------------------------------------------------------------

def test_r2_gate_runner_maps_strict_r5_fail(tmp_path):
    p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]},
                         missing_tests=["test_t1_works"])
    out = done_cli.completion_gate_runner(p.spec_dir, p.root)
    assert out.passed is False and out.verdict == VERDICT_FAIL
    (line,) = [ln for ln in out.fail_lines if "test_t1_works" in ln]
    assert line.startswith("[FAIL] R5: test function exists \\u2014 T1/test_t1_works — Not found")


def test_r2_gate_runner_keeps_stack_mismatch_warn(tmp_path):
    p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]},
                         second_root_stack="java")
    out = done_cli.completion_gate_runner(p.spec_dir, p.other_root)
    assert out.passed is True and out.verdict == VERDICT_WARN
    assert any(ln.startswith("[WARN] Stack: --project-root disagrees") for ln in out.warn_lines)
    assert out.fail_lines == ()


def test_r2_gate_runner_leaves_imported_validate_spec_alone(tmp_path):
    if str(_SDD_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SDD_SCRIPTS))
    vs = importlib.import_module("validate_spec")
    vs._set15_sentinel = object()
    sentinel = vs._set15_sentinel
    p = fx.build_project(tmp_path)
    done_cli.completion_gate_runner(p.spec_dir, p.root)
    assert sys.modules["validate_spec"] is vs and vs._set15_sentinel is sentinel
    assert done_cli._load_gate_module() is not vs
    assert done_cli._load_gate_module().__name__ == "_done_cli_validate_spec"
    del vs._set15_sentinel


def test_r2_gate_runner_never_imports_planted_validate_spec(tmp_path, monkeypatch):
    p = fx.build_project(tmp_path, planted_validate_spec=True)
    monkeypatch.chdir(p.root)
    monkeypatch.syspath_prepend(str(p.root))
    saved = sys.modules.pop("_done_cli_validate_spec", None)
    try:
        done_cli.completion_gate_runner(p.spec_dir, p.root)
        loaded = sys.modules["_done_cli_validate_spec"]
        assert Path(loaded.__file__).resolve() == (_SDD_SCRIPTS / "validate_spec.py").resolve()
    finally:
        if saved is not None:
            sys.modules["_done_cli_validate_spec"] = saved
    assert not list(p.root.rglob("PLANTED-RAN"))


def test_r2_gate_runner_lets_exceptions_propagate(tmp_path, monkeypatch):
    p = fx.build_project(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("gate blew up")
    monkeypatch.setattr(done_cli._load_gate_module(), "run_completion_gate", boom)
    with pytest.raises(RuntimeError, match="gate blew up"):
        done_cli.completion_gate_runner(p.spec_dir, p.root)


# ---------------------------------------------------------------------------
# T11 — done_candidates and done_near_misses (I12, R5, DEF-12)
# ---------------------------------------------------------------------------

import validate_blueprint as vb  # noqa: E402


def _specs(tmp_path, *names):
    specs = tmp_path / "specs"
    specs.mkdir(parents=True, exist_ok=True)
    for n in names:
        (specs / n).mkdir()
    return vb._classified_spec_entries(tmp_path)


def _names(paths):
    return [p.name for p in paths]


def test_r5_candidates_exact_feature_number_only(tmp_path):
    assert _names(done_cli.done_candidates(_specs(tmp_path / "a", "F3-checkout"), 3)) == ["F3-checkout"]
    entries = _specs(tmp_path / "b", "F3-checkout", "F31-search")
    assert _names(done_cli.done_candidates(entries, 3)) == ["F3-checkout"]


@pytest.mark.parametrize("names,expected", [
    (["F3"], ["F3"]),
    (["F03"], ["F03"]),
    (["F3", "F3-checkout"], ["F3", "F3-checkout"]),
    (["F3-beta", "F3-alpha"], ["F3-alpha", "F3-beta"]),
])
def test_r5_candidates_bare_zero_padded_and_multiple(tmp_path, names, expected):
    assert _names(done_cli.done_candidates(_specs(tmp_path, *names), 3)) == expected


def test_r5_candidates_exclude_derived_and_standalone(tmp_path):
    entries = _specs(tmp_path, "proj--F3-x", "checkout", "f3-checkout")
    assert done_cli.done_candidates(entries, 3) == []


@pytest.mark.parametrize("kind,name,listed", [
    ("dir", "F03-checkout", True),
    ("dir", "F3-Checkout", True),
    ("symlink", "F3-checkout", True),
    ("file", "F3-notes.md", False),
    ("dir", "F31-x", False),
    ("dir", "f3-checkout", False),
])
def test_r5_near_misses_lists_invalid_names_and_symlinks_only(tmp_path, kind, name, listed):
    specs = tmp_path / "specs"
    specs.mkdir()
    if kind == "dir":
        (specs / name).mkdir()
    elif kind == "file":
        (specs / name).write_text("", encoding="utf-8")
    else:
        (tmp_path / "elsewhere").mkdir()
        (specs / name).symlink_to(tmp_path / "elsewhere")
    assert done_cli.done_near_misses(specs, 3) == ([name] if listed else [])


def test_r5_near_misses_escape_names(tmp_path):
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "F3-\x1bbad").mkdir()
    assert done_cli.done_near_misses(specs, 3) == ["F3-\\x1bbad"]


# ---------------------------------------------------------------------------
# T12 — done_argument_error (I11, AD14)
# ---------------------------------------------------------------------------

import argparse  # noqa: E402

_FIX = "fix the command and re-run."


def _args(tmp_path, **over):
    base = dict(blueprint_dir=str(tmp_path), check_done="F3", mark_done=None, phase=None,
                force=False, output="text", override_convergence=None, decline_key=None,
                source=None, reason=None, project_root=None)
    base.update(over)
    return argparse.Namespace(**base)


@pytest.mark.parametrize("value", ["f3", "F03", "F0", "3", "F3x"])
def test_r3_argument_error_non_canonical_feature(tmp_path, value):
    for mode in ("check_done", "mark_done"):
        other = "mark_done" if mode == "check_done" else "check_done"
        msg = done_cli.done_argument_error(_args(tmp_path, **{mode: value, other: None}))
        assert msg.startswith("argument error:") and "F<n>" in msg and msg.endswith(_FIX)


@pytest.mark.parametrize("over,flag", [
    ({"phase": "all"}, "--phase"), ({"phase": "plan"}, "--phase"), ({"force": True}, "--force"),
    ({"output": "json"}, "--output json"), ({"override_convergence": "x"}, "--override-convergence"),
    ({"decline_key": "k"}, "--decline-key"), ({"source": "user"}, "--source"),
    ({"reason": "r"}, "--reason"),
])
def test_r3_argument_error_disallowed_companion_flags(tmp_path, over, flag):
    msg = done_cli.done_argument_error(_args(tmp_path, **over))
    assert msg.startswith("argument error:") and flag in msg and msg.endswith(_FIX)


def test_r3_argument_error_allows_project_root_and_text_output(tmp_path):
    assert done_cli.done_argument_error(_args(tmp_path, project_root=str(tmp_path))) is None
    assert done_cli.done_argument_error(_args(tmp_path, output="text", mark_done="F12",
                                              check_done=None)) is None


@pytest.mark.parametrize("which", ["blueprint_dir", "project_root"])
def test_r3_argument_error_names_non_directory_paths(tmp_path, which):
    missing = tmp_path / "nope\x07"
    msg = done_cli.done_argument_error(_args(tmp_path, **{which: str(missing)}))
    assert msg.startswith("argument error:") and msg.endswith(_FIX)
    assert done_cli.display_safe(str(missing)) in msg and "\x07" not in msg


# ---------------------------------------------------------------------------
# T13 — done_setup_refusals and _read_plan_bytes (I11, DEF-05)
# ---------------------------------------------------------------------------

_PADDED_TRAJECTORY = (
    "### Trajectory\n\n"
    "| Pass | Date       | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes       |\n"
    "|------|------------|-------|-------------|-----------|----------|--------|-------------|\n"
    "| 1    | 2026-11-01 | 0     | 0           | 0         | 0        | 0      | converged   |\n"
)


def _refusals(p, *, mark, feature="F3"):
    args = argparse.Namespace(blueprint_dir=str(p.blueprint), check_done=None if mark else feature,
                              mark_done=feature if mark else None, project_root=None)
    return done_cli.done_setup_refusals(args, p.blueprint, p.root, mark=mark,
                                        classify_entries=vb._classified_spec_entries,
                                        parse_implemented_by=vb._parse_implemented_by)


def _migration_plan(p):
    text = fx.plan_text(3, milestones=[(1, 3, False)]).replace("### Trajectory\n\n",
                                                               _PADDED_TRAJECTORY + "\n")
    p.plan.write_text(text, encoding="utf-8")
    from _fixtures import stamp_under_basis
    stamp_under_basis(p.plan, "v2")
    assert dd.plan_hash_state(p.plan.read_text(encoding="utf-8")) is dd.PlanHashState.MIGRATION


@pytest.mark.parametrize("case", ["two_forms", "non_utf8"])
def test_r3_refusal_two_plan_forms_or_non_utf8_plan(tmp_path, case):
    p = fx.build_project(tmp_path)
    if case == "two_forms":
        (p.blueprint / "03_PLAN.md").write_bytes(p.plan.read_bytes())
    else:
        p.plan.write_bytes(p.plan.read_bytes() + b"\n\xff\xfe\n")
    for mark in (False, True):
        refusals, _ = _refusals(p, mark=mark)
        hits = [r for r in refusals if "PLAN" in r and ("03_PLAN.md" in r or "UTF-8" in r)]
        assert len(hits) == 1 and hits[0].startswith("setup refusal: ")
        if case == "two_forms":
            assert str(p.plan) in hits[0] and str(p.blueprint / "03_PLAN.md") in hits[0]
        else:
            assert str(p.plan) in hits[0]


@pytest.mark.parametrize("mark", [False, True])
def test_r3_refusal_reads_plan_only_through_read_plan_bytes(tmp_path, monkeypatch, mark):
    p = fx.build_project(tmp_path)
    calls = []
    real = done_cli._read_plan_bytes

    def spy(path):
        calls.append(path)
        return real(path)
    monkeypatch.setattr(done_cli, "_read_plan_bytes", spy)
    for name in ("read_text", "read_bytes"):
        orig = getattr(Path, name)

        def guard(self, *a, _orig=orig, **k):
            assert Path(self).name != "PLAN.md", f"PLAN read outside _read_plan_bytes via {name}"
            return _orig(self, *a, **k)
        monkeypatch.setattr(Path, name, guard)
    refusals, spec_dir = _refusals(p, mark=mark)
    assert refusals == [] and spec_dir == p.spec_dir
    assert calls == [p.plan]


@pytest.mark.parametrize("local,row", [(True, True), (True, False), (False, True), (False, False)])
def test_r5_refusal_delegated_replaces_other_feature_refusals(tmp_path, local, row):
    p = fx.build_project(tmp_path, implemented_by={3: "edge-repo"}, with_spec_dir=local,
                         milestones=[(1, 3, False)] if row else [(1, 4, False)])
    for mark in (False, True):
        refusals, _ = _refusals(p, mark=mark)
        assert len(refusals) == 1
        assert "edge-repo" in refusals[0] and "by hand" in refusals[0]


@pytest.mark.parametrize("near", [False, True])
def test_r5_refusal_no_match_names_specs_and_near_misses(tmp_path, near):
    p = fx.build_project(tmp_path, with_spec_dir=False)
    if near:
        (p.specs / "F03-checkout").mkdir()
    (refusal,), spec_dir = _refusals(p, mark=False)
    assert spec_dir is None and str(p.specs) in refusal
    if near:
        assert "'F03-checkout'" in refusal and "rejected" in refusal
    else:
        assert "not started" in refusal


def test_r5_refusal_ambiguous_names_both_directories(tmp_path):
    p = fx.build_project(tmp_path)
    (p.specs / "F3").mkdir()
    (refusal,), spec_dir = _refusals(p, mark=False)
    assert spec_dir is None and "'F3'" in refusal and "'F3-demo'" in refusal


@pytest.mark.parametrize("case,needle", [
    ("no_plan", "no PLAN"),
    ("no_section", "no `## Milestones` section"),
    ("no_row", "no `F3` row"),
    ("q3_only", "`## Milestones (Q3)`"),
    ("migration", "v2"),
    ("edited", "upstream panel re-review"),
])
def test_r4_refusal_mark_only_plan_cases(tmp_path, case, needle):
    knobs = {"no_plan": {"plan_state": None}, "no_row": {"milestones": [(1, 4, False)]},
             "q3_only": {"milestones": [(1, 4, False)], "decorated": [3]},
             "edited": {"plan_state": "edited"}}.get(case, {})
    p = fx.build_project(tmp_path, **knobs)
    if case == "no_section":
        p.plan.write_text(p.plan.read_text(encoding="utf-8").replace("## Milestones\n", "## Schedule\n"),
                          encoding="utf-8")
    if case == "migration":
        _migration_plan(p)
    refusals, _ = _refusals(p, mark=True)
    assert any(needle in r for r in refusals), refusals
    if case == "migration":
        assert any("re-approve" in r for r in refusals)
    if case == "edited":
        assert any("Re-Approval After Edits" in r for r in refusals)
    assert _refusals(p, mark=False)[0] == []


def test_r4_refusal_tick_not_hash_neutral_is_outside_neutral(tmp_path, monkeypatch):
    p = fx.build_project(tmp_path)
    monkeypatch.setattr(done_cli, "tick_is_hash_neutral", lambda text, row: False)
    refusals, _ = _refusals(p, mark=True)
    assert len(refusals) == 1 and "hash-neutral" in refusals[0]
    assert _refusals(p, mark=False)[0] == []


def test_r4_refusal_lists_missing_row_and_no_match_together(tmp_path):
    p = fx.build_project(tmp_path, with_spec_dir=False, milestones=[(1, 4, False)])
    refusals, _ = _refusals(p, mark=True)
    assert len(refusals) == 2
    assert any("no `F3` row" in r for r in refusals) and any("not started" in r for r in refusals)


def test_r4_refusal_applies_to_already_ticked_row(tmp_path):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True)], plan_state="edited")
    refusals, _ = _refusals(p, mark=True)
    assert any("upstream panel re-review" in r for r in refusals)


@pytest.mark.parametrize("case", ["unapproved", "older_basis_verifies"])
def test_r4_refusal_none_for_unapproved_or_verifying_older_basis(tmp_path, case):
    p = fx.build_project(tmp_path, plan_state="unapproved" if case == "unapproved" else "approved")
    if case == "older_basis_verifies":
        p.plan.write_text(p.plan.read_text(encoding="utf-8") + "- **Hash basis:** v2\n", encoding="utf-8")
        assert dd.plan_hash_state(p.plan.read_text(encoding="utf-8")) is dd.PlanHashState.VERIFIES
    assert _refusals(p, mark=True)[0] == []


# ---------------------------------------------------------------------------
# T14 — --check-done wired into validate_blueprint.py, and the exit-3 guard
# ---------------------------------------------------------------------------

import subprocess  # noqa: E402

_VB = _SCRIPTS / "validate_blueprint.py"
_INTERNAL_CHECK = ("internal error: {cls} while checking F3; this is not a verdict; re-run, "
                   "and report it if it repeats.")


def _cli(p, *argv, cwd=None):
    proc = subprocess.run([sys.executable, str(_VB), str(p.blueprint), *argv], cwd=cwd,
                          capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    return proc.returncode, proc.stdout, proc.stderr


def _main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["validate_blueprint.py", *map(str, argv)])
    with pytest.raises(SystemExit) as exc:
        vb.main()
    return exc.value.code, capsys.readouterr().out


def _lines(out):
    return out.rstrip("\n").split("\n")


def test_r3_check_done_all_pass_exit0(tmp_path):
    p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]})
    rc, out, err = _cli(p, "--check-done", "F3")
    lines = _lines(out)
    assert rc == 0, out + err
    assert lines[0] == "Definition of Done for F3: specs/F3-demo/"
    assert [ln[:6] for ln in lines if ln[:1] == "["] == ["[PASS]"] * 4
    assert lines[-1] == "F3 is Done."


def test_r3_check_done_fails_1_and_3_exit1(tmp_path):
    p = fx.build_project(tmp_path, stale=["tasks.md"], tdd_rows=[("T1", "pending")])
    rc, out, _ = _cli(p, "--check-done", "F3")
    lines = _lines(out)
    assert rc == 1
    heads = [ln for ln in lines if ln[:1] == "["]
    assert [h[:6] for h in heads] == ["[FAIL]", "[PASS]", "[FAIL]", "[PASS]"]
    assert any("tasks.md was edited after approval" in ln for ln in lines)
    assert any('Resolution is "pending"' in ln for ln in lines)
    assert sum("Remedy:" in ln for ln in lines) == 2
    assert lines[-1] == ("F3 is not Done: conditions 1 (Artifacts approved and tasks closed) "
                         "and 3 (Ledger rows resolved) fail.")


def test_r3_check_done_leaves_seeded_sdd_byte_identical(tmp_path):
    p = fx.build_project(tmp_path)
    (p.root / ".sdd" / "x.tmp").write_text("stale", encoding="utf-8")
    (p.root / ".sdd" / "pending-review.lock").write_text("", encoding="utf-8")
    before = fx.snapshot_tree(p.root)
    rc, _out, _ = _cli(p, "--check-done", "F3")
    assert rc == 0
    assert fx.snapshot_tree(p.root) == before


def test_r3_setup_refusals_end_with_count_line(tmp_path):
    p = fx.build_project(tmp_path, with_spec_dir=False)
    (p.blueprint / "03_PLAN.md").write_bytes(p.plan.read_bytes())
    rc, out, _ = _cli(p, "--check-done", "F3")
    lines = _lines(out)
    assert rc == 2 and len(lines) == 3
    assert all(ln.startswith("setup refusal: ") for ln in lines)
    assert lines[-1] == ("setup refusal: F3 not evaluated — 2 refusal(s) above; fix the named "
                         "project state and re-run.")


@pytest.mark.parametrize("mode,other", [
    (["--check-done", "F3"], ["--approve", "plan"]), (["--check-done", "F3"], ["--run-state"]),
    (["--check-done", "F3"], ["--fail-keys"]),
    (["--mark-done", "F3"], ["--approve", "plan"]), (["--mark-done", "F3"], ["--check-done", "F3"]),
    (["--mark-done", "F3"], ["--run-state"]), (["--mark-done", "F3"], ["--fail-keys"]),
])
def test_r3_done_mode_flag_conflicts_exit2(tmp_path, mode, other):
    p = fx.build_project(tmp_path)
    rc, _out, err = _cli(p, *mode, *other)
    assert rc == 2 and "not allowed with argument" in err


@pytest.mark.parametrize("mode", [["--check-done", "F3"], ["--mark-done", "F3"]])
def test_r3_done_mode_source_reason_is_argument_error(tmp_path, mode):
    p = fx.build_project(tmp_path)
    rc, out, err = _cli(p, *mode, "--source", "user-edit", "--reason", "y")
    assert rc == 2 and out.startswith("argument error:") and "--close-not-significant" not in err


@pytest.mark.parametrize("extra", [[], ["--phase", "plan"], ["--fail-keys"], ["--pre-panel", "plan"],
                                   ["--audit-convergence"]])
def test_r3_phase_omitted_still_validates_all(tmp_path, monkeypatch, capsys, extra):
    p = fx.build_project(tmp_path)
    seen = {}
    real = vb._validate_plan_cfc_coverage if hasattr(vb, "_validate_plan_cfc_coverage") else None
    orig_parse = vb.argparse.ArgumentParser.parse_args

    def spy(self, *a, **k):
        ns = orig_parse(self, *a, **k)
        seen["ns"] = ns
        return ns
    monkeypatch.setattr(vb.argparse.ArgumentParser, "parse_args", spy)
    monkeypatch.setattr(sys, "argv", ["validate_blueprint.py", str(p.blueprint), *extra])
    try:
        vb.main()
    except SystemExit:
        pass
    assert seen["ns"].phase == ("plan" if extra[:2] == ["--phase", "plan"] else "all")
    assert real is not None


def test_r3_validator_loaded_by_path_imports_done_cli(tmp_path):
    code = (
        "import importlib.util, sys\n"
        f"sys.path[:] = [p for p in sys.path if p not in ({str(_SCRIPTS)!r}, '')]\n"
        f"spec = importlib.util.spec_from_file_location('vb_by_path', {str(_VB)!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        "import done_cli; print('ok', done_cli.__file__)\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), capture_output=True,
                          text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("ok ")


@pytest.mark.parametrize("point", ["evaluate_done", "gate", "done_argument_error", "_read_plan_bytes"])
def test_r3_internal_error_exit3_under_check_done(tmp_path, monkeypatch, capsys, point):
    p = fx.build_project(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("injected")
    target = "completion_gate_runner" if point == "gate" else point
    monkeypatch.setattr(done_cli, target, boom)
    rc, out = _main(monkeypatch, capsys, p.blueprint, "--check-done", "F3")
    assert rc == 3
    assert _lines(out)[-1] == _INTERNAL_CHECK.format(cls="RuntimeError")
    assert sum(ln.startswith("internal error:") for ln in _lines(out)) == 1


def test_r3_internal_error_line_survives_broken_stdout(tmp_path, monkeypatch):
    p = fx.build_project(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("injected")
    monkeypatch.setattr(done_cli, "evaluate_done", boom)

    class Broken:
        def write(self, s):
            raise OSError("stdout gone")

        def flush(self):
            raise OSError("stdout gone")
    args = argparse.Namespace(blueprint_dir=p.blueprint, check_done="F3", mark_done=None, phase=None,
                              force=False, output="text", override_convergence=None, decline_key=None,
                              source=None, reason=None, project_root=None)
    monkeypatch.setattr(sys, "stdout", Broken())
    rc = done_cli.handle_done(args, p.blueprint, None, mark=False,
                              classify_entries=vb._classified_spec_entries,
                              parse_implemented_by=vb._parse_implemented_by)
    monkeypatch.undo()
    assert rc == 3


# ---------------------------------------------------------------------------
# T15 — --mark-done, its write path and write failures
# ---------------------------------------------------------------------------

from content_hash import approval_hash_matches  # noqa: E402

_INTERNAL_MARK = ("internal error: {cls} while checking or ticking F3; this is not a verdict; the "
                  "PLAN may already have been written, so check F3's milestone row before "
                  "re-running, and report it if it repeats.")


def _one_byte(before: bytes, after: bytes) -> bytes:
    assert len(before) == len(after)
    diffs = [i for i in range(len(before)) if before[i] != after[i]]
    assert len(diffs) == 1, diffs
    return after[diffs[0] - 3:diffs[0] + 5]


def test_r4_mark_done_ticks_one_byte_exit0(tmp_path):
    p = fx.build_project(tmp_path)
    before = p.plan.read_bytes()
    rc, out, err = _cli(p, "--mark-done", "F3")
    assert rc == 0, out + err
    lines = _lines(out)
    assert [ln[:6] for ln in lines if ln[:1] == "["] == ["[PASS]"] * 4
    assert lines[-1] == "F3 is Done; its milestone row was ticked."
    assert _one_byte(before, p.plan.read_bytes()) == b"- [x] F3"


def test_r4_mark_done_tick_keeps_plan_hash_and_opens_no_obligation(tmp_path):
    p = fx.build_project(tmp_path)
    assert approval_hash_matches(p.plan.read_text(encoding="utf-8"))
    assert _cli(p, "--mark-done", "F3")[0] == 0
    assert approval_hash_matches(p.plan.read_text(encoding="utf-8"))
    _cli(p, "--phase", "plan")
    marker = p.root / ".sdd" / "pending-review.json"
    if marker.exists():
        import json
        assert json.loads(marker.read_text(encoding="utf-8")).get("pending", {}) == {}


def test_r4_mark_done_ticks_older_basis_plan_that_still_verifies(tmp_path):
    p = fx.build_project(tmp_path)
    p.plan.write_text(p.plan.read_text(encoding="utf-8") + "- **Hash basis:** v2\n", encoding="utf-8")
    before = p.plan.read_bytes()
    rc, out, _ = _cli(p, "--mark-done", "F3")
    assert rc == 0 and _lines(out)[-1] == "F3 is Done; its milestone row was ticked."
    assert _one_byte(before, p.plan.read_bytes()) == b"- [x] F3"


@pytest.mark.parametrize("ticked", [False, True])
def test_r4_mark_done_refuses_failing_feature_exit1(tmp_path, ticked):
    p = fx.build_project(tmp_path, tdd_rows=[("T1", "pending")], milestones=[(1, 3, ticked)])
    before = p.plan.read_bytes()
    rc, out, _ = _cli(p, "--mark-done", "F3")
    assert rc == 1 and p.plan.read_bytes() == before
    last = _lines(out)[-1]
    if ticked:
        assert last.startswith("F3 is ticked but not Done: condition 3 (Ledger rows resolved) fail;")
    else:
        assert last == "F3 was not ticked: condition 3 (Ledger rows resolved) fail."


@pytest.mark.parametrize("box", ["x", "X"])
def test_r4_mark_done_already_ticked_exit0_writes_nothing(tmp_path, box):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True)])
    if box == "X":
        p.plan.write_bytes(p.plan.read_bytes().replace(b"- [x] F3", b"- [X] F3"))
    before = p.plan.read_bytes()
    rc, out, _ = _cli(p, "--mark-done", "F3")
    assert rc == 0 and _lines(out)[-1] == "F3 is Done; its milestone row is already ticked."
    assert p.plan.read_bytes() == before


def _mark_args(p):
    return argparse.Namespace(blueprint_dir=p.blueprint, check_done=None, mark_done="F3", phase=None,
                              force=False, output="text", override_convergence=None,
                              decline_key=None, source=None, reason=None, project_root=None)


def _handle(p):
    return done_cli.handle_done(_mark_args(p), p.blueprint, None, mark=True,
                                classify_entries=vb._classified_spec_entries,
                                parse_implemented_by=vb._parse_implemented_by)


@pytest.mark.parametrize("cause", ["replace_oserror", "lone_cr", "edit_after_read"])
def test_r4_mark_done_write_failures_exit2_without_tick(tmp_path, monkeypatch, capsys, cause):
    # A lone CR changes the decoded PLAN, so it goes into an unapproved PLAN
    # (no hash refusal) to reach the tick.
    p = fx.build_project(tmp_path, milestones=[(1, 4, False), (1, 3, False)],
                         plan_state="unapproved" if cause == "lone_cr" else "approved")
    if cause == "lone_cr":
        p.plan.write_bytes(p.plan.read_bytes().replace(b"- [ ] F4 Feature 4\n", b"note\r- [ ] F4 Feature 4\n"))
    before = p.plan.read_bytes()
    expected = before
    if cause == "replace_oserror":
        def boom(src, dst):
            raise OSError(28, "No space left on device")
        monkeypatch.setattr(dd.os, "replace", boom)
    if cause == "edit_after_read":
        real = done_cli.evaluate_done

        def edit_then_eval(*a, **k):
            p.plan.write_bytes(before + b"\nlate edit\n")
            return real(*a, **k)
        monkeypatch.setattr(done_cli, "evaluate_done", edit_then_eval)
        expected = before + b"\nlate edit\n"
    rc = _handle(p)
    out = capsys.readouterr().out
    last = _lines(out)[-1]
    assert rc == 2 and last.startswith("write failure: ") and "the file is unchanged" in last
    remedy = {"replace_oserror": "No space left on device", "lone_cr": "normalise them to LF or CRLF",
              "edit_after_read": "Re-run --mark-done"}[cause]
    assert remedy in last
    assert p.plan.read_bytes() == expected
    assert sorted(x.name for x in p.blueprint.iterdir()) == ["PLAN.md"]


def test_r4_mark_done_plan_edit_during_gate_is_concurrent_edit(tmp_path, monkeypatch, capsys):
    p = fx.build_project(tmp_path)
    before = p.plan.read_bytes()

    def runner(spec_dir, root):
        p.plan.write_bytes(before + b"\nedited while the gate ran\n")
        return dd.GateOutcome("Completion gate passed.", True)
    monkeypatch.setattr(done_cli, "completion_gate_runner", runner)
    rc = _handle(p)
    last = _lines(capsys.readouterr().out)[-1]
    assert rc == 2 and last.startswith("write failure: ") and "changed since it was evaluated" in last
    assert p.plan.read_bytes() == before + b"\nedited while the gate ran\n"


@pytest.mark.parametrize("point", ["evaluate_done", "gate", "done_argument_error"])
def test_r4_internal_error_exit3_under_mark_done(tmp_path, monkeypatch, capsys, point):
    p = fx.build_project(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("injected")
    monkeypatch.setattr(done_cli, "completion_gate_runner" if point == "gate" else point, boom)
    rc, out = _main(monkeypatch, capsys, p.blueprint, "--mark-done", "F3")
    assert rc == 3 and _lines(out)[-1] == _INTERNAL_MARK.format(cls="RuntimeError")


def test_r4_mark_done_second_plan_read_failure_exits3_plan_unchanged(tmp_path, monkeypatch, capsys):
    p = fx.build_project(tmp_path)
    before = p.plan.read_bytes()
    real = done_cli._read_plan_bytes
    calls = []

    def spy(path):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("second read failed")
        return real(path)
    monkeypatch.setattr(done_cli, "_read_plan_bytes", spy)
    rc = _handle(p)
    assert rc == 3 and len(calls) == 2
    assert _lines(capsys.readouterr().out)[-1] == _INTERNAL_MARK.format(cls="OSError")
    assert p.plan.read_bytes() == before


def test_r4_exception_after_replace_exits3_with_row_ticked(tmp_path, monkeypatch, capsys):
    p = fx.build_project(tmp_path)
    real = done_cli.format_verdict

    def fv(feature, report, *, tick=None):
        if tick == "ticked":
            raise OSError("stdout trouble after the write")
        return real(feature, report, tick=tick)
    monkeypatch.setattr(done_cli, "format_verdict", fv)
    rc = _handle(p)
    assert rc == 3
    assert _lines(capsys.readouterr().out)[-1] == _INTERNAL_MARK.format(cls="OSError")
    assert b"- [x] F3" in p.plan.read_bytes()


# ---------------------------------------------------------------------------
# T16 — R3 to R5 end to end, read-only proofs included
# ---------------------------------------------------------------------------

_LAUNCH = r'''
import importlib.util, sys
vb_path, patch = sys.argv[1], sys.argv[2]
argv = sys.argv[3:]
spec = importlib.util.spec_from_file_location("validate_blueprint", vb_path)
m = importlib.util.module_from_spec(spec)
sys.modules["validate_blueprint"] = m
spec.loader.exec_module(m)
import done_cli, done_definition
from blueprint_common import run_cli_failclosed
if patch:
    where, attr, kind = patch.split(":")
    if kind == "oserror":
        exc = OSError(28, "No\x1b space", "/x\x07y")
    else:
        exc = RuntimeError("injected")
    def boom(*a, **k):
        raise exc
    target = done_definition.os if where == "os" else done_cli
    setattr(target, attr, boom)
sys.argv = ["validate_blueprint.py", *argv]
code = 0
try:
    run_cli_failclosed(m.main)
except SystemExit as e:
    code = e.code
finally:
    sys.stderr.write("GATE-LOADED=%s\n" % ("_done_cli_validate_spec" in sys.modules))
sys.exit(code)
'''


def _launch(p, *argv, patch=""):
    proc = subprocess.run([sys.executable, "-c", _LAUNCH, str(_VB), patch, str(p.blueprint), *argv],
                          capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    return proc.returncode, proc.stdout, proc.stderr


def _seed(p):
    (p.root / ".sdd" / "old.tmp").write_text("stale", encoding="utf-8")
    (p.root / ".sdd" / "pending-review.lock").write_text("", encoding="utf-8")


_CHECK_OUTCOMES = {
    "done": ({}, ["--check-done", "F3"], "", 0),
    "not_done": ({"tdd_rows": [("T1", "pending")]}, ["--check-done", "F3"], "", 1),
    "refusal": ({"with_spec_dir": False}, ["--check-done", "F3"], "", 2),
    "argument_error": ({}, ["--check-done", "f3"], "", 2),
    "internal_error": ({}, ["--check-done", "F3"], "done_cli:evaluate_done:runtime", 3),
}


@pytest.mark.parametrize("outcome", list(_CHECK_OUTCOMES))
def test_r3_check_done_leaves_tree_byte_identical(tmp_path, outcome):
    knobs, argv, patch, code = _CHECK_OUTCOMES[outcome]
    p = fx.build_project(tmp_path, **knobs)
    _seed(p)
    before = fx.snapshot_tree(p.root)
    rc, out, err = _launch(p, *argv, patch=patch)
    assert rc == code, out + err
    assert fx.snapshot_tree(p.root) == before


_MARK_NON_TICKING = {
    "not_done": ({"tdd_rows": [("T1", "pending")]}, "", 1),
    "already_ticked": ({"milestones": [(1, 3, True)]}, "", 0),
    "refusal": ({"milestones": [(1, 4, False)]}, "", 2),
    "write_failure": ({}, "os:replace:oserror", 2),
    "internal_error": ({}, "done_cli:evaluate_done:runtime", 3),
}


@pytest.mark.parametrize("outcome", list(_MARK_NON_TICKING))
def test_r4_mark_done_non_ticking_outcomes_leave_tree_byte_identical(tmp_path, outcome):
    knobs, patch, code = _MARK_NON_TICKING[outcome]
    p = fx.build_project(tmp_path, **knobs)
    _seed(p)
    before = fx.snapshot_tree(p.root)
    rc, out, err = _launch(p, "--mark-done", "F3", patch=patch)
    assert rc == code, out + err
    assert fx.snapshot_tree(p.root) == before


@pytest.mark.parametrize("knobs", [{}, {"plan_newline": "\r\n"}, {"plan_bom": True}],
                         ids=["lf", "crlf", "bom"])
def test_r4_mark_done_ticking_run_differs_by_one_plan_byte(tmp_path, knobs):
    p = fx.build_project(tmp_path, **knobs)
    _seed(p)
    before = fx.snapshot_tree(p.root)
    raw = p.plan.read_bytes()
    rc, out, _ = _cli(p, "--mark-done", "F3")
    assert rc == 0, out
    after = fx.snapshot_tree(p.root)
    assert {k for k in before if before[k] != after.get(k)} == {"blueprint/PLAN.md"}
    assert set(after) == set(before)
    assert _one_byte(raw, p.plan.read_bytes()) == b"- [x] F3"


@pytest.mark.parametrize("mode,knobs", [
    ("--check-done", {}), ("--check-done", {"stale": ["design.md"]}),
    ("--check-done", {"with_spec_dir": False}), ("--mark-done", {}),
    ("--mark-done", {"tdd_rows": [("T1", "pending")]}),
])
def test_r3_final_line_is_last_and_labels_never_say_shipped(tmp_path, mode, knobs):
    p = fx.build_project(tmp_path, **knobs)
    _rc, out, _ = _cli(p, mode, "F3")
    lines = _lines(out)
    assert lines[-1].startswith(("F3 is", "F3 was", "setup refusal: F3 not evaluated"))
    assert not any(ln.startswith("F3 is") or ln.startswith("F3 was") for ln in lines[:-1])
    for ln in lines:
        if ln[:1] == "[":
            assert "shipped" not in ln.casefold()


@pytest.mark.parametrize("kind", ["fail", "warn"])
def test_r3_condition2_fail_and_warn_details(tmp_path, kind):
    if kind == "fail":
        p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]},
                             missing_tests=["test_t1_works"])
        rc, out, _ = _cli(p, "--check-done", "F3")
        assert rc == 1
        assert any(ln.strip().startswith("[FAIL] R5: test function exists") and "test_t1_works" in ln
                   for ln in _lines(out))
        assert "[FAIL] 2. Completion gate passes" in _lines(out)
    else:
        p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]},
                             second_root_stack="java")
        # The WARN needs a search root whose persisted stack differs; that root
        # holds no specs/, so the real runner is driven against it directly.
        out2 = done_cli.completion_gate_runner(p.spec_dir, p.other_root)
        report = dd.evaluate_done(p.spec_dir, p.other_root, gate_runner=lambda s, r: out2)
        c2 = report.conditions[1]
        assert c2.status == "PASS" and any(d.startswith("[WARN] Stack") for d in c2.details)


def test_r2_strict_r5_missing_test_fails_done(tmp_path):
    p = fx.build_project(tmp_path, declared_tests={"T1": ["test_t1_works"]},
                         missing_tests=["test_t1_works"])
    sdd = _SDD_SCRIPTS / "validate_spec.py"
    gate = subprocess.run([sys.executable, str(sdd), str(p.spec_dir), "--completion-gate",
                           "--project-root", str(p.root)], capture_output=True, text=True, timeout=120)
    assert gate.returncode == 0 and "passed with warnings" in gate.stdout
    rc, out, _ = _cli(p, "--check-done", "F3")
    assert rc == 1 and "[FAIL] 2. Completion gate passes" in _lines(out)


def test_r2_explicit_generic_skip_pass_satisfies_condition2(tmp_path):
    p = fx.build_project(tmp_path, stack="generic", declared_tests={"T1": ["test_t1_works"]},
                         missing_tests=["test_t1_works"])
    rc, out, _ = _cli(p, "--check-done", "F3")
    assert rc == 0 and _lines(out)[-1] == "F3 is Done."


def test_r2_merge_post_ship_and_pending_review_are_not_read(tmp_path):
    import json
    p = fx.build_project(tmp_path)
    (p.root / ".sdd" / "pending-review.json").write_text(json.dumps({
        "schemaVersion": 1,
        "pending": {"specs/F3-demo/03_tasks.md": {"hash": "0" * 16, "old_hash": "1" * 16,
                                                   "source": "user-edit"}},
        "closed": {}}), encoding="utf-8")
    (p.root / "ROADMAP.md").write_text("## Post-ship obligations\n\n- [ ] F3 follow-up\n",
                                       encoding="utf-8")
    rc, out, _ = _cli(p, "--check-done", "F3")
    assert rc == 0 and _lines(out)[-1] == "F3 is Done."


@pytest.mark.parametrize("override", [False, True])
def test_r2_root_rule_default_and_project_root_override(tmp_path, override):
    p = fx.build_project(tmp_path / "main", declared_tests={"T1": ["test_t1_works"]})
    if not override:
        rc, out, _ = _cli(p, "--check-done", "F3")
        assert rc == 0 and _lines(out)[0] == "Definition of Done for F3: specs/F3-demo/"
        return
    other = fx.build_project(tmp_path / "other", dirname="F3-other",
                             declared_tests={"T1": ["test_t1_works"]}, plan_state=None)
    (p.root / "tests" / "test_demo.py").unlink()
    rc, out, _ = _cli(p, "--check-done", "F3", "--project-root", str(other.root))
    assert rc == 0, out
    assert _lines(out)[0] == "Definition of Done for F3: specs/F3-other/"


@pytest.mark.parametrize("knobs", [{"milestones": [(1, 4, False)]}, {"plan_state": None}],
                         ids=["no_row", "no_plan"])
def test_r3_missing_row_or_plan_does_not_change_verdict(tmp_path, knobs):
    p = fx.build_project(tmp_path, **knobs)
    rc, out, _ = _cli(p, "--check-done", "F3")
    assert rc == 0 and sum(ln[:1] == "[" for ln in _lines(out)) == 4


def test_r4_mark_done_lowercase_feature_reports_argument_error_only(tmp_path):
    p = fx.build_project(tmp_path, with_spec_dir=False, milestones=[(1, 4, False)])
    rc, out, _ = _cli(p, "--mark-done", "f3")
    assert rc == 2 and len(_lines(out)) == 1 and out.startswith("argument error:")


@pytest.mark.parametrize("case", ["blocks", "outside_line"])
def test_r4_mark_done_ticks_only_the_selected_row(tmp_path, case):
    if case == "blocks":
        p = fx.build_project(tmp_path, milestones=[(1, 3, False), (3, 3, False)])
    else:
        p = fx.build_project(tmp_path, plan_state="unapproved")
        text = p.plan.read_text(encoding="utf-8")
        p.plan.write_text("## Notes\n\n- [ ] F3 elsewhere\n\n" + text, encoding="utf-8")
    raw = p.plan.read_bytes()
    assert _cli(p, "--mark-done", "F3")[0] == 0
    new = p.plan.read_bytes()
    _one_byte(raw, new)
    lines = new.decode().split("\n")
    if case == "blocks":
        m3 = lines.index("### Milestone 3: Block 3")
        assert lines[m3 + 2].startswith("- [x] F3") and "- [ ] F3 Feature 3" in lines[:m3]
    else:
        assert "- [ ] F3 elsewhere" in lines and "- [x] F3 Feature 3" in lines


@pytest.mark.parametrize("case", ["refused", "tasks_absent"])
def test_r2_gate_loader_not_loaded_when_no_gate_runs(tmp_path, case):
    knobs = {"with_spec_dir": False} if case == "refused" else {"absent": ["tasks.md"]}
    p = fx.build_project(tmp_path, **knobs)
    rc, _out, err = _launch(p, "--check-done", "F3")
    assert rc == (2 if case == "refused" else 1)
    assert "GATE-LOADED=False" in err


def test_r3_display_safety_end_to_end(tmp_path):
    root = tmp_path / "r\x07oot"
    p = fx.build_project(root, tdd_rows=[("T1", "pend\x1bing")],
                         declared_tests={"T1": ["test_t1_works"]}, missing_tests=["test_t1_works"])
    _rc, out, _ = _cli(p, "--check-done", "F3")
    lines = _lines(out)
    assert "\x1b" not in out and "\x07" not in out
    assert any('Resolution is "pend\\x1bing"' in ln for ln in lines)
    gate = next(ln for ln in lines if "[FAIL] R5" in ln)
    # The gate's own path display already neutralises the BEL; no raw control
    # byte reaches the line either way.
    assert gate.startswith(" " * 9 + "[FAIL] ") and " — " in gate and "\x07" not in gate
    assert lines[-1].startswith("F3 is not Done: ")

    q = fx.build_project(tmp_path / "q", milestones=[(1, 4, False)], plan_state="unapproved")
    q.plan.write_text(q.plan.read_text(encoding="utf-8").replace(
        "## Panel Review", "## Milestones (Q\x073)\n\n- [ ] F3 Feature 3\n\n## Panel Review"),
        encoding="utf-8")
    _rc, out, _ = _cli(q, "--mark-done", "F3")
    assert "\x07" not in out and "`## Milestones (Q\\x073)`" in out

    w = fx.build_project(tmp_path / "w\x07dir")
    rc, out, _ = _launch(w, "--mark-done", "F3", patch="os:replace:oserror")
    last = _lines(out)[-1]
    assert rc == 2 and last.startswith("write failure: could not write ")
    assert "w\\x07dir" in last and "No\\x1b space" in last and "\x1b" not in out and "\x07" not in out


@pytest.mark.parametrize("case", ["argument", "refusal", "write_failure", "tick_mismatch"])
def test_r3_exit2_messages_name_class_and_next_step(tmp_path, case):
    if case == "argument":
        p = fx.build_project(tmp_path)
        rc, out, _ = _cli(p, "--check-done", "F03")
        prefix = "argument error: "
    elif case == "refusal":
        p = fx.build_project(tmp_path, with_spec_dir=False, milestones=[(1, 4, False)])
        rc, out, _ = _cli(p, "--mark-done", "F3")
        lines = _lines(out)
        assert lines[-1] == (f"setup refusal: F3 not evaluated — {len(lines) - 1} refusal(s) above; "
                             "fix the named project state and re-run.")
        prefix = "setup refusal: "
    elif case == "write_failure":
        p = fx.build_project(tmp_path)
        rc, out, _ = _launch(p, "--mark-done", "F3", patch="os:replace:oserror")
        prefix = "write failure: "
    else:
        p = fx.build_project(tmp_path, milestones=[(1, 4, False), (1, 3, False)], plan_state="unapproved")
        p.plan.write_bytes(p.plan.read_bytes().replace(b"- [ ] F4 Feature 4\n", b"n\r- [ ] F4 Feature 4\n"))
        rc, out, _ = _cli(p, "--mark-done", "F3")
        prefix = "write failure: "
    last = _lines(out)[-1]
    assert rc == 2 and last.startswith(prefix)
    assert "re-run" in last.casefold()
    assert last.rstrip(").").endswith(("re-run", "re-run --mark-done", "re-approved like any PLAN edit"))


# ---------------------------------------------------------------------------
# T17 — R6: PLAN validation's Done WARNs (I13)
# ---------------------------------------------------------------------------

_DONE_WARNS = ("done-ticked-not-done", "done-unticked-done", "done-ticked-undetermined",
               "done-specs-absent", "done-check-error")


def _done_warns(p, project_root=None):
    result = vb.validate_plan(p.blueprint.resolve(), project_root)
    out = [(name, str(sev), detail) for name, sev, detail in result.checks if name in _DONE_WARNS]
    assert all(sev == "WARN" for _n, sev, _d in out)
    return [(n, d) for n, _s, d in out]


@pytest.mark.parametrize("knobs", [
    {"stale": ["tasks.md"]}, {"tdd_rows": [("T1", "pending")]},
    {"dev_rows": [("T2", "declined")]}, {"box": "X"},
], ids=["cond1", "cond3", "cond4", "upper_x"])
def test_r6_ticked_not_done_warns(tmp_path, knobs):
    knobs = dict(knobs)
    box = knobs.pop("box", None)
    if box:
        knobs["tdd_rows"] = [("T1", "pending")]
    p = fx.build_project(tmp_path, milestones=[(1, 3, True)], **knobs)
    if box:
        p.plan.write_bytes(p.plan.read_bytes().replace(b"- [x] F3", b"- [X] F3"))
    (warn,) = _done_warns(p)
    assert warn[0] == "done-ticked-not-done"
    assert warn[1].startswith("F3 is ticked in ## Milestones but not Done: ")
    assert warn[1].endswith(f"Details: validate_blueprint.py {p.blueprint.resolve()} --check-done F3")


def test_r6_ticked_failing_only_condition2_is_silent(tmp_path, monkeypatch):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True)], declared_tests={"T1": ["test_t1_works"]},
                         missing_tests=["test_t1_works"])
    calls = []
    monkeypatch.setattr(done_cli, "completion_gate_runner", lambda s, r: calls.append(s))
    assert _done_warns(p) == [] and calls == []


def test_r6_unticked_done_warns_with_mark_done_command(tmp_path):
    p = fx.build_project(tmp_path)
    (warn,) = _done_warns(p)
    assert warn == ("done-unticked-done",
                    "F3 meets the definition of Done; its milestone row is not ticked yet. To record "
                    f"it: validate_blueprint.py {p.blueprint.resolve()} --mark-done F3 (hash-neutral, "
                    "no re-approval)")


@pytest.mark.parametrize("dirs", [0, 2])
def test_r6_ticked_undetermined_warns(tmp_path, dirs):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True)], with_spec_dir=dirs == 2)
    if dirs == 2:
        (p.specs / "F3").mkdir()
    result = vb.validate_plan(p.blueprint.resolve(), None)
    names = [n for n, _s, _d in result.checks]
    (detail,) = [d for n, _s, d in result.checks if n == "done-ticked-undetermined"]
    assert detail.startswith("F3 is ticked but its Done state cannot be determined: ")
    if dirs == 0:
        assert detail.endswith(f"no spec directory for F3 under {p.specs}")
    else:
        assert detail.endswith("more than one spec directory: 'F3', 'F3-demo' (see duplicate-feature-dir)")
        assert any("duplicate" in n for n in names)


@pytest.mark.parametrize("delegated", [False, True])
def test_r6_specs_absent_warns_once_unless_all_delegated(tmp_path, delegated):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True), (1, 4, True)], with_spec_dir=False,
                         implemented_by={3: "a-repo", 4: "b-repo"} if delegated else None)
    import shutil
    shutil.rmtree(p.specs)
    warns = _done_warns(p)
    if delegated:
        assert warns == []
    else:
        assert warns == [("done-specs-absent",
                          f"{p.specs}/ not found, so the Done state of ticked F3, F4 is not checked. "
                          "Expected in a fresh clone, a CI checkout or a project that git-ignores "
                          "specs/; otherwise pass --project-root <dir holding specs/>")]


@pytest.mark.parametrize("case", ["unticked_none", "unticked_two", "delegated_ticked",
                                  "delegated_unticked", "ticked_done", "unticked_not_done"])
def test_r6_silent_cases(tmp_path, case):
    knobs = {
        "unticked_none": {"with_spec_dir": False},
        "unticked_two": {},
        "delegated_ticked": {"implemented_by": {3: "edge"}, "milestones": [(1, 3, True)],
                             "tdd_rows": [("T1", "pending")]},
        "delegated_unticked": {"implemented_by": {3: "edge"}},
        "ticked_done": {"milestones": [(1, 3, True)]},
        "unticked_not_done": {"tdd_rows": [("T1", "pending")]},
    }[case]
    p = fx.build_project(tmp_path, **knobs)
    if case == "unticked_two":
        (p.specs / "F3").mkdir()
    assert _done_warns(p) == []


def test_r6_reads_the_highest_block_row(tmp_path):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True), (3, 3, False)])
    assert [n for n, _d in _done_warns(p)] == ["done-unticked-done"]


@pytest.mark.parametrize("where", ["per_feature", "run_level"])
def test_r6_check_errors_are_warns(tmp_path, monkeypatch, where):
    p = fx.build_project(tmp_path, milestones=[(1, 3, False), (1, 4, True)])
    fx.build_project(tmp_path, feature=4, dirname="F4-demo", plan_state=None,
                     tdd_rows=[("T1", "pending")])
    if where == "per_feature":
        def boom(spec_dir, root):
            raise RuntimeError("gate down")
        monkeypatch.setattr(done_cli, "completion_gate_runner", boom)
        warns = _done_warns(p)
        assert ("done-check-error",
                "F3's Done state could not be checked: RuntimeError. PLAN validation is otherwise "
                f"unaffected. Details: validate_blueprint.py {p.blueprint.resolve()} --check-done F3") in warns
        assert any(n == "done-ticked-not-done" and d.startswith("F4 ") for n, d in warns)
    else:
        def boom(text):
            raise RuntimeError("rows")
        monkeypatch.setattr(done_cli, "milestone_rows", boom)
        assert _done_warns(p) == [("done-check-error",
                                   "The Done state of the features in ## Milestones could not be "
                                   "checked (feature unknown): RuntimeError. PLAN validation is "
                                   "otherwise unaffected.")]


@pytest.mark.parametrize("ticked", [True, False])
@pytest.mark.parametrize("knobs", [{"non_utf8": "design.md"}, {"second_form": "spec.md"}],
                         ids=["non_utf8", "ambiguous"])
def test_r6_no_verdict_directory_is_silent(tmp_path, knobs, ticked):
    # PLAN validation's own walk (classify_spec) already stops on these before
    # R6 runs, so emit_done_warns is driven directly on the walk's entries.
    p = fx.build_project(tmp_path, milestones=[(1, 3, ticked)], **knobs)
    result = vb.ValidationResult()
    done_cli.emit_done_warns(p.plan.read_text(encoding="utf-8"), vb._classified_spec_entries(p.root),
                             {}, p.root, p.blueprint, result)
    assert result.checks == []


@pytest.mark.parametrize("warn", ["done-ticked-undetermined", "done-specs-absent", "done-ticked-not-done"])
def test_r6_warn_details_escape_paths_and_directory_names(tmp_path, warn):
    root = tmp_path / "w\x07alk"
    if warn == "done-ticked-undetermined":
        p = fx.build_project(root, milestones=[(1, 3, True)])
        (p.specs / "F3").mkdir()
    elif warn == "done-specs-absent":
        p = fx.build_project(root, milestones=[(1, 3, True)], with_spec_dir=False)
        import shutil
        shutil.rmtree(p.specs)
    else:
        p = fx.build_project(root, milestones=[(1, 3, True)], tdd_rows=[("T1", "pending")])
    (detail,) = [d for n, d in _done_warns(p) if n == warn]
    assert "\x07" not in detail
    if warn == "done-ticked-undetermined":
        # Two directories: only their (valid, control-free) names are echoed.
        assert "'F3', 'F3-demo'" in detail
    else:
        assert "w\\x07alk" in detail


# ---------------------------------------------------------------------------
# T18 — R6 non-interference, placement, gate-run bound and agreement
# ---------------------------------------------------------------------------

from content_hash import compute_content_hash  # noqa: E402

_WARN_TRIGGERS = {
    "done-ticked-not-done": {"milestones": [(1, 3, True)], "tdd_rows": [("T1", "pending")]},
    "done-unticked-done": {},
    "done-ticked-undetermined": {"milestones": [(1, 3, True)], "with_spec_dir": False},
    "done-specs-absent": {"milestones": [(1, 3, True)], "with_spec_dir": False, "drop_specs": True},
    "done-check-error": {"inject": True},
}


def _build_for(tmp_path, warn, *, trigger: bool):
    knobs = dict(_WARN_TRIGGERS[warn]) if trigger else {"tdd_rows": [("T1", "pending")]}
    drop = knobs.pop("drop_specs", False)
    knobs.pop("inject", None)
    p = fx.build_project(tmp_path, plan_state="unapproved", **knobs)
    if drop:
        import shutil
        shutil.rmtree(p.specs)
    return p


@pytest.mark.parametrize("warn", list(_WARN_TRIGGERS))
def test_r6_warns_change_no_exit_status_fail_keys_approve_or_hash(tmp_path, monkeypatch, capsys, warn):
    outcomes = {}
    for label, trigger in (("with", True), ("control", False)):
        p = _build_for(tmp_path / label, warn, trigger=trigger)
        if trigger and warn == "done-check-error":
            def boom(*a, **k):
                raise RuntimeError("injected")
            monkeypatch.setattr(done_cli, "evaluate_done", boom)
        res = vb.validate_plan(p.blueprint.resolve(), None)
        assert (warn in [n for n, _s, _d in res.checks]) == trigger
        hash_before = compute_content_hash(p.plan.read_text(encoding="utf-8"))
        plain = _main(monkeypatch, capsys, p.blueprint)[0]
        fail_keys = _main(monkeypatch, capsys, p.blueprint, "--fail-keys")
        assert compute_content_hash(p.plan.read_text(encoding="utf-8")) == hash_before
        # The minimal PLAN is refused by --approve's own gates; what R6 must not
        # change is that outcome, which the control shares.
        approve = _main(monkeypatch, capsys, p.blueprint, "--approve", "plan", "--force")[0]
        outcomes[label] = (plain, fail_keys, approve, res.passed)
        monkeypatch.undo()
    assert outcomes["with"] == outcomes["control"]


import re  # noqa: E402


@pytest.mark.parametrize("entry", [[], ["--phase", "plan"], ["--approve", "plan", "--force"], ["--fail-keys"]],
                         ids=["default", "phase_plan", "approve_plan", "fail_keys"])
def test_r6_runs_under_every_plan_validation_entry_point(tmp_path, monkeypatch, capsys, entry):
    p = fx.build_project(tmp_path, plan_state="unapproved")
    seen = []
    real = done_cli.evaluate_done

    def spy(*a, **k):
        seen.append(a[0])
        return real(*a, **k)
    monkeypatch.setattr(done_cli, "evaluate_done", spy)
    _main(monkeypatch, capsys, p.blueprint, *entry)
    assert seen == [p.spec_dir.resolve()] or seen == [p.spec_dir]


_KINDS = {
    "ticked": ({"milestones": [(1, 3, True)]}, 0),
    "delegated": ({"implemented_by": {3: "edge"}}, 0),
    "no_directory": ({"with_spec_dir": False}, 0),
    "two_directories": ({"extra_dir": "F3"}, 0),
    "tasks_problem": ({"absent": ["tasks.md"]}, 0),
    "unticked": ({}, 1),
}


@pytest.mark.parametrize("entry", [[], ["--phase", "plan"], ["--approve", "plan", "--force"], ["--fail-keys"]],
                         ids=["default", "phase_plan", "approve_plan", "fail_keys"])
@pytest.mark.parametrize("kind", list(_KINDS))
def test_r6_gate_run_bound(tmp_path, monkeypatch, capsys, kind, entry):
    knobs, expected = _KINDS[kind]
    knobs = dict(knobs)
    extra = knobs.pop("extra_dir", None)
    p = fx.build_project(tmp_path, plan_state="unapproved", **knobs)
    if extra:
        (p.specs / extra).mkdir()
    calls = []

    def runner(spec_dir, root):
        calls.append(spec_dir)
        return dd.GateOutcome("Completion gate passed.", True)
    monkeypatch.setattr(done_cli, "completion_gate_runner", runner)
    _main(monkeypatch, capsys, p.blueprint, *entry)
    assert len(calls) == expected


def test_r6_gate_loader_not_loaded_when_every_row_is_ticked(tmp_path):
    p = fx.build_project(tmp_path, milestones=[(1, 3, True)], plan_state="unapproved")
    _rc, _out, err = _launch(p)
    assert "GATE-LOADED=False" in err


@pytest.mark.parametrize("ticked", [False, True], ids=["unticked", "ticked"])
@pytest.mark.parametrize("case", fx.MATRIX, ids=lambda c: c["name"])
def test_r6_agrees_with_check_done_on_matrix(tmp_path, monkeypatch, case, ticked):
    p = fx.build_project(tmp_path, milestones=[(1, 3, ticked)], plan_state="unapproved",
                         **case["kwargs"])
    root = p.other_root if case.get("search_root") == "other" else p.root
    captured = []
    real = done_cli.evaluate_done

    def spy(spec_dir, project_root, *, gate_runner):
        report = real(spec_dir, project_root, gate_runner=gate_runner)
        captured.append(report)
        return report
    monkeypatch.setattr(done_cli, "evaluate_done", spy)
    result = vb.ValidationResult()
    try:
        done_cli.emit_done_warns(p.plan.read_text(encoding="utf-8"),
                                 vb._classified_spec_entries(p.root), {}, root, p.blueprint, result)
    finally:
        monkeypatch.undo()
    if not captured:
        # No R6 evaluation (no candidate); --check-done refuses for the same reason.
        return
    (r6,) = captured
    cli = dd.evaluate_done(p.spec_dir, root, gate_runner=done_cli.completion_gate_runner)
    if ticked:
        for n in (1, 3, 4):
            assert r6.conditions[n - 1].status == cli.conditions[n - 1].status, n
        assert r6.conditions[1].status == "NOT_EVALUATED"
    else:
        assert [c.status for c in r6.conditions] == [c.status for c in cli.conditions]
        assert dd.is_done(r6) == dd.is_done(cli)


# ---------------------------------------------------------------------------
# T21 — R1 doctrine pins (DEF-09: one case per obligation)
# ---------------------------------------------------------------------------

_SKILLS = _REPO_ROOT / "telescoping-sdd" / "skills"


def _section() -> str:
    text = (_SKILLS / "project-blueprint" / "SKILL.md").read_text(encoding="utf-8")
    start = text.index("## Marking a feature Done\n")
    return text[start:text.index("\n## ", start + 1)]


def _flat(text: str) -> str:
    return " ".join(text.split())


_OBLIGATIONS = {
    "1_three_steps": ["--check-done F<n>", "Fix what fails.", "--mark-done F<n>",
                      "python <script-path>/validate_blueprint.py blueprint/ --check-done F<n>"],
    "2_terms": ["*Done* is", "*Closed* is a task's state as `is_shipped` decides it",
                "*Ticked* is", "not the merged-branch regime marker"],
    "3a_status_decides": ["each task's Summary Status decides"],
    "3b_done_withdrawn_closed": ["`Done` or `Withdrawn` closed", "`Skipped` closed too"],
    "3c_blocked_open": ["`Blocked (environment)` open", "as is any other value",
                        "closed only when its heading is ticked"],
    "4_gate_not_done": ["does not decide Done", "missing declared test",
                        "explicit `generic` stack", "`Blocked (environment)` task",
                        "conditions 1, 3 and 4, which the `--completion-gate` command does not read"],
    "5_fixing_3_and_4": ["edits `tasks.md`", "full re-stamp path", "upstream panel re-review step",
                         "§ Re-Approval After Edits", "spec-driven-dev/references/hash-and-cascade.md"],
    "6a_tick_by_mark_done": ["Made only by `--mark-done`, never by a hand edit or a drafter",
                             "`**Implemented by:** <project>`, ticked by hand once that repo's feature is Done"],
    "6b_hash_neutral_and_refusal": ["Hash-neutral: it needs no PLAN re-approval",
                                    "does not verify under the current hash basis",
                                    "re-approve the PLAN", "full re-approval path"],
    "6c_tick_mismatch": ["`TickMismatchError`", "normalise them to LF or CRLF"],
    "6d_immutability_and_untick": ["Closed-Feature-Row Immutability",
                                   "While the milestone box is ticked",
                                   "Un-ticking is a by-hand edit, only for a feature marked Done in error"],
    "7_not_part_of_done": ["intentionally not read", "merging, which stays a separate owner step",
                           "`ROADMAP.md` 10.3", "an open pending-review obligation"],
}


@pytest.mark.parametrize("obligation", list(_OBLIGATIONS))
def test_r1_section_states_each_obligation(obligation):
    flat = _flat(_section())
    missing = [phrase for phrase in _OBLIGATIONS[obligation] if phrase not in flat]
    assert missing == []
    assert "every task box in tasks.md is ticked" not in flat and "reads `- [x]`" not in flat


def test_r1_section_opens_with_three_steps():
    sec = _section()
    steps = [sec.index("1. Run `python"), sec.index("2. Fix what fails."), sec.index("3. Run `python")]
    assert steps == sorted(steps)
    assert steps[-1] < sec.index("**Terms.**") < sec.index("**The four conditions**")


def test_r1_section_labels_equal_condition_labels():
    labels = dict((int(n), label) for n, label in re.findall(r"^(\d)\. \*\*([^*]+?)\.\*\*", _section(), re.M))
    assert labels == dict(dd.CONDITION_LABELS)


def test_r1_handoff_names_plan_driven_command():
    text = (_SKILLS / "spec-driven-dev" / "SKILL.md").read_text(encoding="utf-8")
    (line,) = [ln for ln in text.split("\n") if "PLAN-driven" in ln and "--mark-done F<n>" in ln]
    assert "validate_blueprint.py blueprint/ --mark-done F<n>" in line
    assert "--check-done F<n>" in line and "§ Marking a feature Done" in line
    assert text.index("No **downstream** cascade follows") < text.index(line)


def test_r1_hash_and_cascade_states_pairing_and_deviations_bullet_unchanged():
    sdd = (_SKILLS / "spec-driven-dev" / "references" / "hash-and-cascade.md").read_text(encoding="utf-8")
    bp = (_SKILLS / "project-blueprint" / "references" / "hash-and-cascade.md").read_text(encoding="utf-8")
    pairing = "an entry that pairs a `declined` `## Implementation Deviations` row cites that row's task id"
    assert pairing in sdd and pairing not in bp
    skill = (_SKILLS / "spec-driven-dev" / "SKILL.md").read_text(encoding="utf-8")
    (bullet,) = [ln for ln in skill.split("\n")
                 if ln.startswith("- **Resolve the `## Implementation Deviations` ledger")]
    assert "paired" in bullet and "task id" not in bullet and "cites" not in bullet
