"""Set 1 — panel findings retention.

Unit tests for the two shared leaves (`working_state_checks.py`, C2;
`findings_removal.py`, C1), the doctrine pins for both `panel-review.md`
copies (C6), the validator wiring (C4, C5) and the end-to-end CLI matrices for
R1, R2, R5 and R6 through both validators.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import blueprint_common  # noqa: E402,F401  (load order: before pending_review)
import working_state_checks as wsc  # noqa: E402

_REPO_ROOT = _SCRIPTS.parents[1]


# --------------------------------------------------------------------------
# Shared helpers and fixtures
# --------------------------------------------------------------------------


def seed_findings(path: Path, *, age_secs: float = 1000.0, text: str = "finding\n") -> Path:
    """Write a findings file at `path` with mtime `age_secs` in the past."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    old = time.time() - age_secs
    os.utime(path, (old, old))
    return path


@pytest.fixture
def git_env(tmp_path, monkeypatch):
    """An isolated git environment, applied to os.environ and returned.

    HOME and XDG_CONFIG_HOME point into tmp_path, system and global config are
    disabled, and discovery cannot climb above tmp_path's parent, so a
    developer's global excludes file cannot change coverage. Every repository
    variable `working_state_checks` scrubs is removed from the outer env too.
    """
    if shutil.which("git") is None:
        pytest.skip("git is not on PATH")
    home = tmp_path / "_home"
    xdg = tmp_path / "_xdg"
    home.mkdir()
    xdg.mkdir()
    empty_cfg = tmp_path / "_empty_gitconfig"
    empty_cfg.write_text("", encoding="utf-8")
    for name in wsc.GIT_SCRUB_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_cfg))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    return dict(os.environ)


def _git(env, cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=str(cwd), env=env, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _git_init(env, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(env, root, "init", "-q")
    return root


ALL_ENTRIES = (
    "/.sdd/panel-findings/",
    "/.sdd/scratch/",
    "/.sdd/posture-notice",
    "/.sdd/panel-log.jsonl",
    "/.sdd/pending-review.json",
    "/.sdd/pending-review.lock",
    "/.sdd/*.tmp",
)


def _write_gitignore(root: Path, entries) -> bytes:
    data = ("\n".join(entries) + "\n").encode("utf-8")
    (root / ".gitignore").write_bytes(data)
    return data


# --------------------------------------------------------------------------
# T1 — C2 ignore-coverage half
# --------------------------------------------------------------------------


def test_working_state_entries_match_r6_set_in_order():
    assert tuple(e for e, _p in wsc.WORKING_STATE_ENTRIES) == ALL_ENTRIES
    assert tuple(p for _e, p in wsc.WORKING_STATE_ENTRIES) == (
        ".sdd/panel-findings/probe",
        ".sdd/scratch/probe",
        ".sdd/posture-notice",
        ".sdd/panel-log.jsonl",
        ".sdd/pending-review.json",
        ".sdd/pending-review.lock",
        ".sdd/probe.tmp",
    )


def test_working_state_entries_match_owner_constants():
    import archive_pass
    import arch_config

    probes = dict(wsc.WORKING_STATE_ENTRIES)
    assert probes["/.sdd/pending-review.json"] == blueprint_common.MARKER_RELPATH.as_posix()
    pr_src = (_SCRIPTS / "pending_review.py").read_text(encoding="utf-8")
    assert 'with_name("pending-review.lock")' in pr_src
    assert probes["/.sdd/pending-review.lock"].endswith("pending-review.lock")
    assert probes["/.sdd/posture-notice"].endswith(arch_config.NOTICE_FILENAME)
    assert probes["/.sdd/panel-log.jsonl"] == archive_pass.PANEL_LOG_RELPATH.as_posix()
    line = archive_pass.scratch_line(Path("/r"), Path("/r/specs/feat-x/01_spec.md"))
    dir_value = line.split("dir=", 1)[1]
    assert "/.sdd/scratch/" in dir_value


def test_gitignore_gaps_lists_exactly_uncovered_entries(tmp_path, git_env):
    root = _git_init(git_env, tmp_path / "R")
    keep = [e for e in ALL_ENTRIES if e not in (
        "/.sdd/panel-findings/", "/.sdd/scratch/", "/.sdd/pending-review.json")]
    before = _write_gitignore(root, keep)
    gaps = wsc.find_gitignore_gaps(root)
    assert gaps is not None
    assert gaps.missing == (
        "/.sdd/panel-findings/", "/.sdd/scratch/", "/.sdd/pending-review.json")
    assert gaps.toplevel == root.resolve()
    assert (root / ".gitignore").read_bytes() == before


def test_gitignore_gaps_none_when_all_covered_by_broad_pattern(tmp_path, git_env):
    root = _git_init(git_env, tmp_path / "R")
    _write_gitignore(root, ["/.sdd/*", "!/.sdd/architecture.json"])
    assert wsc.find_gitignore_gaps(root) is None


def test_gitignore_gaps_monorepo_prefix_rewrites_entries(tmp_path, git_env):
    g = _git_init(git_env, tmp_path / "G")
    sub = g / "tools" / "x"
    sub.mkdir(parents=True)
    _write_gitignore(g, ["/tools/x" + e for e in ALL_ENTRIES if e != "/.sdd/scratch/"])
    gaps = wsc.find_gitignore_gaps(sub)
    assert gaps is not None
    assert gaps.missing == ("/tools/x/.sdd/scratch/",)
    assert gaps.toplevel == g.resolve()


def test_gitignore_gaps_none_outside_work_tree(tmp_path, git_env):
    root = tmp_path / "plain"
    root.mkdir()
    assert wsc.find_gitignore_gaps(root) is None


def test_gitignore_gaps_none_for_empty_dot_git_dir(tmp_path, git_env):
    root = tmp_path / "R"
    (root / ".git").mkdir(parents=True)
    assert wsc.find_gitignore_gaps(root) is None


class _Done:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _recording_run(responses):
    """A `subprocess.run` stand-in returning (or raising) each response in turn."""
    calls = []

    def fake(argv, **kwargs):
        calls.append((list(argv), kwargs))
        resp = responses[len(calls) - 1]
        if isinstance(resp, BaseException):
            raise resp
        return resp

    return fake, calls


@pytest.mark.parametrize("exc", [FileNotFoundError("git"), PermissionError("git")])
def test_gitignore_gaps_none_when_git_missing(tmp_path, monkeypatch, exc):
    fake, _calls = _recording_run([exc, exc])
    monkeypatch.setattr(wsc.subprocess, "run", fake)
    assert wsc.find_gitignore_gaps(tmp_path) is None


def test_gitignore_gaps_none_on_timeout(tmp_path, monkeypatch):
    fake, _calls = _recording_run([
        _Done(0, f"{tmp_path}\n\n"),
        subprocess.TimeoutExpired(["git"], wsc.GIT_TIMEOUT_SECS),
    ])
    monkeypatch.setattr(wsc.subprocess, "run", fake)
    assert wsc.find_gitignore_gaps(tmp_path) is None


def test_gitignore_gaps_none_on_odd_check_ignore_exit(tmp_path, monkeypatch):
    fake, _calls = _recording_run([_Done(0, f"{tmp_path}\n\n"), _Done(128, "")])
    monkeypatch.setattr(wsc.subprocess, "run", fake)
    assert wsc.find_gitignore_gaps(tmp_path) is None


def test_gitignore_gaps_all_missing_on_exit1_empty_stdout(tmp_path, monkeypatch):
    fake, _calls = _recording_run([_Done(0, f"{tmp_path}\n\n"), _Done(1, "")])
    monkeypatch.setattr(wsc.subprocess, "run", fake)
    gaps = wsc.find_gitignore_gaps(tmp_path)
    assert gaps is not None
    assert gaps.missing == ALL_ENTRIES


@pytest.mark.parametrize("first", [
    _Done(128, "", "fatal: not a git repository"),
    subprocess.TimeoutExpired(["git"], 3.0),
])
def test_failed_rev_parse_skips_check_ignore(tmp_path, monkeypatch, first):
    fake, calls = _recording_run([first, _Done(0, "")])
    monkeypatch.setattr(wsc.subprocess, "run", fake)
    assert wsc.find_gitignore_gaps(tmp_path) is None
    assert len(calls) == 1


def test_git_calls_scrub_repository_env_and_close_stdin(tmp_path, monkeypatch):
    for name in wsc.GIT_SCRUB_ENV:
        monkeypatch.setenv(name, "/elsewhere")
    fake, calls = _recording_run([_Done(0, f"{tmp_path}\n\n"), _Done(1, "")])
    monkeypatch.setattr(wsc.subprocess, "run", fake)
    wsc.find_gitignore_gaps(tmp_path)
    assert len(calls) == 2
    assert 0 < wsc.GIT_TIMEOUT_SECS <= 5
    for argv, kwargs in calls:
        env = kwargs["env"]
        assert not (set(env) & set(wsc.GIT_SCRUB_ENV))
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["timeout"] == wsc.GIT_TIMEOUT_SECS
    ci_argv = calls[1][0]
    assert "check-ignore" in ci_argv
    assert "--no-index" in ci_argv
    dd = ci_argv.index("--")
    assert ci_argv[dd + 1:] == [p for _e, p in wsc.WORKING_STATE_ENTRIES]
    # The scrub set mirrors `git rev-parse --local-env-vars` (SEAL-14).
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX"):
        assert name in wsc.GIT_SCRUB_ENV


def test_gitignore_gaps_tracked_covered_entry_counts_as_covered(tmp_path, git_env):
    root = _git_init(git_env, tmp_path / "R")
    (root / ".sdd").mkdir()
    (root / ".sdd" / "posture-notice").write_text("x\n", encoding="utf-8")
    _git(git_env, root, "add", ".sdd/posture-notice")
    _git(git_env, root, "-c", "user.email=t@e", "-c", "user.name=t",
         "commit", "-q", "-m", "seed")
    _write_gitignore(root, ALL_ENTRIES)
    assert wsc.find_gitignore_gaps(root) is None


def test_inherited_git_dir_does_not_redirect_check(tmp_path, git_env, monkeypatch):
    root = _git_init(git_env, tmp_path / "R")
    _write_gitignore(root, [e for e in ALL_ENTRIES if e != "/.sdd/scratch/"])
    other = _git_init(git_env, tmp_path / "Other")
    _write_gitignore(other, ["/.sdd/*"])
    baseline = wsc.find_gitignore_gaps(root)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_COMMON_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_PREFIX", "nested/")
    # GIT_DIR alone leaves cwd as the work tree; GIT_WORK_TREE makes an
    # unscrubbed call read the other repository's .gitignore.
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    assert wsc.find_gitignore_gaps(root) == baseline
    assert baseline is not None and baseline.missing == ("/.sdd/scratch/",)


def test_format_gitignore_warning_is_one_line_with_toplevel_gitignore(tmp_path):
    gaps = wsc.GitignoreGaps(toplevel=tmp_path, missing=("/.sdd/scratch/", "/.sdd/*.tmp"))
    line = wsc.format_gitignore_warning(gaps)
    assert "\n" not in line
    assert "/.sdd/scratch/" in line and "/.sdd/*.tmp" in line
    assert "a broad git add may commit them" in line
    assert f"{tmp_path}/.gitignore" in line
    hostile = wsc.GitignoreGaps(toplevel=Path("/x/evil\nname\x1b[31m"), missing=("/.sdd/scratch/",))
    out = wsc.format_gitignore_warning(hostile)
    assert "\n" not in out and "\x1b" not in out


def _imported_modules(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_working_state_checks_imports_only_stdlib_and_approval_records():
    names = _imported_modules(_SCRIPTS / "working_state_checks.py")
    local = {p.stem for p in _SCRIPTS.glob("*.py")}
    assert names & local <= {"approval_records"}, names & local
    for n in names - {"approval_records"}:
        assert n in sys.stdlib_module_names, n


# --------------------------------------------------------------------------
# T2 — C2 stray-.sdd/ half and JSON advisory records
# --------------------------------------------------------------------------


def _spec_tree(tmp_path: Path) -> Path:
    r = tmp_path / "R"
    d = r / "specs" / "feat-x"
    d.mkdir(parents=True)
    return r


def test_stray_found_in_artifact_dir(tmp_path):
    r = _spec_tree(tmp_path)
    d = r / "specs" / "feat-x"
    (d / ".sdd").mkdir()
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == [(d / ".sdd").resolve()]
    (r / "specs" / ".sdd").mkdir()
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == [
        (d / ".sdd").resolve(), (r / "specs" / ".sdd").resolve()]


def test_stray_found_in_specs_parent_sdd_only(tmp_path):
    r = _spec_tree(tmp_path)
    (r / "specs" / ".sdd").mkdir()
    d = r / "specs" / "feat-x"
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == [
        (r / "specs" / ".sdd").resolve()]


def test_blueprint_tier_ignores_parent_candidate(tmp_path):
    r = tmp_path / "R"
    bp = r / "blueprint"
    (bp / ".sdd").mkdir(parents=True)
    (r / ".sdd").mkdir()
    assert wsc.find_stray_sdd_dirs(bp, tier="blueprint", explicit_root=None) == [
        (bp / ".sdd").resolve()]


@pytest.mark.parametrize("form", ["git-dir", "git-file"])
def test_candidate_beside_git_entry_not_stray(tmp_path, form):
    r = _spec_tree(tmp_path)
    d = r / "specs" / "feat-x"
    (d / ".sdd").mkdir()
    if form == "git-dir":
        (d / ".git").mkdir()
    else:
        (d / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == []


def test_stray_sdd_regular_file_not_reported(tmp_path):
    r = _spec_tree(tmp_path)
    d = r / "specs" / "feat-x"
    (d / ".sdd").write_text("not a dir\n", encoding="utf-8")
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == []


def test_parent_not_named_specs_not_checked(tmp_path):
    d = tmp_path / "R" / "features" / "feat-x"
    d.mkdir(parents=True)
    (d.parent / ".sdd").mkdir()
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == []


def test_no_stray_when_explicit_root_given(tmp_path):
    r = _spec_tree(tmp_path)
    d = r / "specs" / "feat-x"
    (d / ".sdd").mkdir()
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=r) == []


def test_relative_artifact_dir_resolved_before_check(tmp_path, monkeypatch):
    r = _spec_tree(tmp_path)
    d = r / "specs" / "feat-x"
    (d / ".sdd").mkdir()
    (r / "specs" / ".sdd").mkdir()
    absolute = wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None)
    monkeypatch.chdir(r)
    assert wsc.find_stray_sdd_dirs(Path("specs/feat-x"), tier="sdd", explicit_root=None) == absolute
    monkeypatch.chdir(d)
    assert wsc.find_stray_sdd_dirs(Path("."), tier="sdd", explicit_root=None) == absolute


def test_stray_check_oserror_treated_as_absent(tmp_path, monkeypatch):
    r = _spec_tree(tmp_path)
    d = r / "specs" / "feat-x"
    (d / ".sdd").mkdir()
    (r / "specs" / ".sdd").mkdir()
    real_is_dir = Path.is_dir

    def flaky(self):
        if self == (d / ".sdd").resolve() or self == d / ".sdd":
            raise PermissionError("denied")
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", flaky)
    assert wsc.find_stray_sdd_dirs(d, tier="sdd", explicit_root=None) == [
        (r / "specs" / ".sdd").resolve()]


def test_find_stray_never_raises(tmp_path, monkeypatch):
    def boom(self, *a, **k):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(Path, "resolve", boom)
    assert wsc.find_stray_sdd_dirs(tmp_path, tier="sdd", explicit_root=None) == []


def test_advisory_records_shapes_and_order(tmp_path):
    a = tmp_path / "a" / ".sdd"
    b = tmp_path / "b" / ".sdd"
    gaps = wsc.GitignoreGaps(toplevel=tmp_path, missing=("/.sdd/scratch/",))
    recs = wsc.advisory_records([a, b], gaps)
    assert recs == [
        {"kind": "stray-sdd", "message": wsc.format_stray_sdd_warning(a), "path": str(a)},
        {"kind": "stray-sdd", "message": wsc.format_stray_sdd_warning(b), "path": str(b)},
        {"kind": "gitignore", "message": wsc.format_gitignore_warning(gaps),
         "missing": ["/.sdd/scratch/"]},
    ]


def test_advisory_records_empty_when_nothing_found():
    assert wsc.advisory_records([], None) == []


def test_format_stray_warning_one_line_hostile_path():
    line = wsc.format_stray_sdd_warning(Path("/x/evil\nname\x1b[31m/.sdd"))
    assert "\n" not in line and "\x1b" not in line
    assert "changes which project root the validators use" in line
    assert line.startswith("WARNING: stray .sdd/ directory at ")


# --------------------------------------------------------------------------
# T3 — C1 findings_removal.py
# --------------------------------------------------------------------------

import findings_removal as fr  # noqa: E402


def _pf(root: Path) -> Path:
    return root / ".sdd" / "panel-findings"


def _tree_bytes(d: Path) -> dict:
    if not d.exists():
        return {}
    return {
        p.relative_to(d).as_posix(): (p.read_bytes() if p.is_file() and not p.is_symlink() else None)
        for p in sorted(d.rglob("*"))
    }


def test_findings_scope_values_and_bad_tier(tmp_path):
    d = tmp_path / "specs" / "feat-x"
    assert fr.findings_scope("sdd", d) == "sdd/feat-x"
    assert fr.findings_scope("blueprint", tmp_path / "blueprint") == "blueprint"
    with pytest.raises(ValueError):
        fr.findings_scope("other", d)  # type: ignore[arg-type]


@pytest.mark.parametrize("tier,dirname,name", [
    ("sdd", "specs/feat-x", "spec.md"),
    ("sdd", "specs/feat-x", "01_spec.md"),
    ("blueprint", "blueprint", "ARCHITECTURE.md"),
    ("blueprint", "blueprint", "02_ARCHITECTURE.md"),
])
def test_findings_scope_matches_scratch_scope(tmp_path, tier, dirname, name):
    import archive_pass

    d = tmp_path / dirname
    d.mkdir(parents=True)
    art = d / name
    art.write_text("x\n", encoding="utf-8")
    assert fr.findings_scope(tier, d.resolve()) == archive_pass.scratch_scope(art)


def _seed_scope(root: Path, scope: str, names) -> Path:
    d = _pf(root) / scope
    for n in names:
        seed_findings(d / n)
    return d


def test_remove_only_full_match_for_stem(tmp_path):
    names = ["01_spec-p1-critic.md", "01_spec-p10-pragmatist.md",
             "02_design-p1-architect.md", "spec-p1-critic.md"]
    d = _seed_scope(tmp_path, "sdd/feat-x", names)
    sib = _seed_scope(tmp_path, "sdd/feat-x-bar", ["01_spec-p1-critic.md"])
    sib_before = _tree_bytes(sib)
    keep_before = {n: (d / n).read_bytes() for n in names[2:]}
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "specs/feat-x/01_spec.md")
    assert res.removed == ("01_spec-p1-critic.md", "01_spec-p10-pragmatist.md")
    assert res.not_removed == ()
    assert res.artifact_name == "01_spec.md"
    assert {n: (d / n).read_bytes() for n in names[2:]} == keep_before
    assert _tree_bytes(sib) == sib_before


def test_prefix_sharing_sibling_scope_untouched(tmp_path):
    sib = _seed_scope(tmp_path, "sdd/feat-x-bar", ["01_spec-p1-critic.md"])
    before = _tree_bytes(sib)
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == () and _tree_bytes(sib) == before


def test_names_outside_grammar_left_in_place(tmp_path):
    names = ["01_spec-p1-Critic.md", "01_spec-px-critic.md", "01_spec-p1-critic.txt"]
    d = _seed_scope(tmp_path, "sdd/feat-x", names)
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == () and res.not_removed == ()
    assert all((d / n).exists() for n in names)


@pytest.mark.parametrize("scope", ["/abs/sdd/feat-x", "sdd//feat-x", "sdd/./feat-x", "sdd/../feat-x"],
                         ids=["absolute", "empty-segment", "dot", "dotdot"])
def test_unsafe_scope_returns_empty(tmp_path, scope):
    _seed_scope(tmp_path, "feat-x", ["01_spec-p1-critic.md"])
    _seed_scope(tmp_path, "sdd/feat-x", ["01_spec-p1-critic.md"])
    before = _tree_bytes(tmp_path)
    res = fr.remove_artifact_findings(tmp_path, scope, tmp_path / "01_spec.md")
    assert res.removed == () and res.not_removed == ()
    assert _tree_bytes(tmp_path) == before


def test_scope_symlink_outside_panel_findings_returns_empty(tmp_path):
    outside = tmp_path / "outside"
    seed_findings(outside / "01_spec-p1-critic.md")
    (_pf(tmp_path) / "sdd").mkdir(parents=True)
    (_pf(tmp_path) / "sdd" / "feat-x").symlink_to(outside, target_is_directory=True)
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == () and res.not_removed == ()
    assert (outside / "01_spec-p1-critic.md").exists()


def test_scope_path_is_regular_file_returns_empty(tmp_path):
    (_pf(tmp_path) / "sdd").mkdir(parents=True)
    (_pf(tmp_path) / "sdd" / "feat-x").write_text("x", encoding="utf-8")
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == () and res.not_removed == ()


def test_absent_scope_dir_creates_nothing(tmp_path):
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == () and res.not_removed == ()
    assert not (tmp_path / ".sdd").exists()


def test_matching_directory_reported_not_removed(tmp_path):
    d = _pf(tmp_path) / "sdd" / "feat-x" / "01_spec-p2-pragmatist.md"
    (d / "inner").mkdir(parents=True)
    seed_findings(d / "inner" / "01_spec-p1-critic.md")
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == ()
    assert res.not_removed == (("01_spec-p2-pragmatist.md", "is a directory"),)
    assert (d / "inner" / "01_spec-p1-critic.md").exists()


def test_matching_symlink_entry_unlinks_link_not_target(tmp_path):
    scope = _pf(tmp_path) / "sdd" / "feat-x"
    scope.mkdir(parents=True)
    target_file = seed_findings(tmp_path / "elsewhere" / "keep.md")
    target_dir = tmp_path / "elsewhere" / "dir"
    target_dir.mkdir()
    (scope / "01_spec-p1-critic.md").symlink_to(target_file)
    (scope / "01_spec-p2-critic.md").symlink_to(target_dir, target_is_directory=True)
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == ("01_spec-p1-critic.md", "01_spec-p2-critic.md")
    assert not os.path.lexists(scope / "01_spec-p1-critic.md")
    assert not os.path.lexists(scope / "01_spec-p2-critic.md")
    assert target_file.exists() and target_dir.is_dir()


def test_unlink_oserror_becomes_not_removed(tmp_path, monkeypatch):
    _seed_scope(tmp_path, "sdd/feat-x", ["01_spec-p1-critic.md", "01_spec-p2-devils-advocate.md"])
    real = Path.unlink

    def fake(self, *a, **k):
        if self.name == "01_spec-p1-critic.md":
            raise PermissionError("denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", fake)
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == ("01_spec-p2-devils-advocate.md",)
    assert res.not_removed == (("01_spec-p1-critic.md", "PermissionError"),)


def test_unexpected_exception_returns_partial_result(tmp_path, monkeypatch):
    _seed_scope(tmp_path, "sdd/feat-x", ["01_spec-p1-a.md", "01_spec-p1-b.md"])
    real = Path.unlink
    calls = []

    def fake(self, *a, **k):
        calls.append(self.name)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", fake)
    res = fr.remove_artifact_findings(tmp_path, "sdd/feat-x", tmp_path / "01_spec.md")
    assert res.removed == ("01_spec-p1-a.md",)
    assert fr.format_findings_removal(res)[0].startswith("Removed 1 panel findings file(s)")


def test_relative_marker_root_gives_absolute_scope_dir(tmp_path, monkeypatch):
    _seed_scope(tmp_path, "sdd/feat-x", ["01_spec-p1-critic.md"])
    monkeypatch.chdir(tmp_path)
    res = fr.remove_artifact_findings(Path("."), "sdd/feat-x", Path("01_spec.md"))
    assert res.scope_dir.is_absolute()
    assert res.scope_dir == (_pf(tmp_path) / "sdd" / "feat-x").resolve()
    assert res.removed == ("01_spec-p1-critic.md",)


def test_removal_never_removes_or_creates_directories(tmp_path):
    d = _seed_scope(tmp_path, "blueprint", ["02_ARCHITECTURE-p1-architect.md"])
    res = fr.remove_artifact_findings(tmp_path, "blueprint", tmp_path / "blueprint/02_ARCHITECTURE.md")
    assert res.removed == ("02_ARCHITECTURE-p1-architect.md",)
    assert d.is_dir() and list(d.iterdir()) == []
    dirs_before = sorted(p for p in tmp_path.rglob("*") if p.is_dir())
    fr.remove_artifact_findings(tmp_path, "sdd/none", tmp_path / "01_spec.md")
    assert sorted(p for p in tmp_path.rglob("*") if p.is_dir()) == dirs_before


def test_format_findings_removal_lines(tmp_path):
    scope = tmp_path / ".sdd" / "panel-findings" / "sdd" / "feat-x"
    res = fr.FindingsRemoval("01_spec.md", scope, ("a.md", "b.md"), (("c.md", "is a directory"),))
    assert fr.format_findings_removal(res) == [
        f"Removed 2 panel findings file(s) for 01_spec.md from {scope}/",
        f"Not removed: c.md (is a directory) in {scope}/; delete it by hand if it is no longer needed.",
    ]
    none = fr.FindingsRemoval("01_spec.md", scope, (), (("c.md", "PermissionError"),))
    lines = fr.format_findings_removal(none)
    assert len(lines) == 1 and lines[0].startswith("Not removed: c.md (PermissionError)")
    assert fr.format_findings_removal(fr.FindingsRemoval("01_spec.md", scope, (), ())) == []


def test_format_findings_removal_hostile_names_one_line():
    scope = Path("/x/evil\nname\x1b[31m/.sdd/panel-findings/sdd/f")
    res = fr.FindingsRemoval("01_\nspec.md", scope, ("a\nb.md",), (("c\x1b[2Jd.md", "is a\ndirectory"),))
    for line in fr.format_findings_removal(res):
        assert "\n" not in line and "\x1b" not in line


def test_findings_dir_relpath_matches_working_state_entry():
    entries = [e for e, _p in wsc.WORKING_STATE_ENTRIES]
    assert "/" + fr.FINDINGS_DIR_RELPATH + "/" in entries


def test_findings_removal_imports_only_stdlib_and_approval_records():
    names = _imported_modules(_SCRIPTS / "findings_removal.py")
    local = {p.stem for p in _SCRIPTS.glob("*.py")}
    assert names & local <= {"approval_records"}, names & local
    for n in names - {"approval_records"}:
        assert n in sys.stdlib_module_names, n


# --------------------------------------------------------------------------
# T7 — C6 doctrine pins (both panel-review.md copies)
# --------------------------------------------------------------------------

_SKILLS = _SCRIPTS.parent / "skills"
_PANEL_COPIES = {
    "sdd": _SKILLS / "spec-driven-dev" / "references" / "panel-review.md",
    "blueprint": _SKILLS / "project-blueprint" / "references" / "panel-review.md",
}
_BOTH = list(_PANEL_COPIES)


def _doc(tier: str) -> str:
    return _PANEL_COPIES[tier].read_text(encoding="utf-8")


def _loop_step1(text: str) -> str:
    m = re.search(
        r"(1\. \*\*Dispatch all three panelists in a single message\.\*\*.*?)"
        r"(?=\n2\. \*\*Synthesize in-thread\*\*)", text, re.S)
    assert m, "step 1 of ## The Loop not found"
    return m.group(1)


def _minimum_item1(text: str) -> str:
    return next(ln for ln in text.split("\n") if ln.startswith("1. Pick the three panelists"))


def _panel_log_para(text: str) -> str:
    return next(p for p in text.split("\n\n")
                if p.startswith("**Panel log (`.sdd/panel-log.jsonl`).**"))


def _paths_bullet(text: str) -> str:
    return next(ln for ln in text.split("\n") if ln.startswith("- The **findings-file paths**"))


def _section(text: str, heading: str) -> str:
    lines = text.split("\n")
    i = lines.index(f"## {heading}")
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    return "\n".join(lines[i:j])


@pytest.mark.parametrize("tier", _BOTH)
def test_loop_step1_absolute_mkdir_and_root_source(tier):
    s = _loop_step1(_doc(tier))
    assert s.startswith(
        "1. **Dispatch all three panelists in a single message.** On a pass after a "
        "loop's first, the roster is the one `## Tapered roster` names; 'all three' "
        "then means every seat on that roster. **Create the findings directory before dispatch:**")
    assert "mkdir -p '<root>/.sdd/panel-findings/<findings_scope>/'" in s
    assert "after any loop re-entry clear" in s
    assert "archive_pass.py <artifact> --phase <N> --posture-report" in s
    assert "--no-notice" in s
    assert "`root=`" in s and "`PANEL-SCRATCH:`" in s


@pytest.mark.parametrize("tier", _BOTH)
def test_loop_step1_asks_for_root_before_panelist_dispatch(tier):
    s = _loop_step1(_doc(tier))
    assert "ask the user for the absolute project root before any panelist dispatch" in s
    assert "single quote" in s
    assert "`dir=unresolved`" in s


@pytest.mark.parametrize("tier", _BOTH)
def test_loop_step1_write_path_is_absolute(tier):
    s = _loop_step1(_doc(tier))
    assert "<root>/.sdd/panel-findings/<findings_scope>/<artifact-stem>-p<PASS>-<panelist>.md" in s


@pytest.mark.parametrize("tier", _BOTH)
def test_loop_step1_reentry_clear_states_approval_removal_no_backstop(tier):
    s = _loop_step1(_doc(tier))
    assert "clear the prior pass's findings within *this run's*" in s
    assert "a successful `--approve` of an artifact removes that artifact's findings files" in s
    assert "exit sweep is the backstop" not in _doc(tier)


@pytest.mark.parametrize("tier", _BOTH)
def test_minimum_loop_item1_findings_path_absolute(tier):
    assert "`<root>/.sdd/panel-findings/<findings_scope>/…`" in _minimum_item1(_doc(tier))


@pytest.mark.parametrize("tier", _BOTH)
def test_pass_summary_paths_bullet_states_lifetime(tier):
    b = _paths_bullet(_doc(tier))
    assert ("stay on disk until the next pass's re-entry clear or the artifact's approval, "
            "whichever comes first") in b
    assert "`## Panel Review`" in b and "`.sdd/panel-log.jsonl`" in b


@pytest.mark.parametrize("tier", _BOTH)
def test_no_relative_findings_path_in_either_copy(tier):
    text = _doc(tier)
    needle = ".sdd/panel-findings/"
    hits = [m.start() for m in re.finditer(re.escape(needle), text)]
    assert hits
    for i in hits:
        ok = text[max(0, i - 7):i] == "<root>/" or text[i - 2:i + len(needle) + 1] == "`/.sdd/panel-findings/`"
        assert ok, text[max(0, i - 60):i + 60]


@pytest.mark.parametrize("tier", _BOTH)
def test_panel_log_names_exact_working_state_set(tier):
    para = _panel_log_para(_doc(tier))
    tokens = set(re.findall(r"`(/\.sdd/[^`]*)`", para))
    assert tokens == {e for e, _p in wsc.WORKING_STATE_ENTRIES}
    assert "plain validation warns" in para
    assert "add `/.sdd/panel-log.jsonl` to the project's `.gitignore`" in para


@pytest.mark.parametrize("tier", _BOTH)
def test_doctrine_never_recommends_ignoring_sdd_whole_or_architecture_json(tier):
    text = _doc(tier)
    para = _panel_log_para(text)
    assert "Do not ignore `.sdd/` as a whole" in para
    assert "`.sdd/architecture.json`" in para
    for block in (para, _section(text, "Working files")):
        tokens = set(re.findall(r"`(/\.sdd/[^`]*)`", block))
        assert "/.sdd/" not in tokens and "/.sdd/architecture.json" not in tokens


def test_changed_doctrine_sites_identical_across_copies():
    a, b = _doc("sdd"), _doc("blueprint")
    for f in (_loop_step1, _minimum_item1, _paths_bullet, _panel_log_para):
        assert f(a) == f(b), f.__name__


# --------------------------------------------------------------------------
# T5 / T6 — validator wiring, in-process
# --------------------------------------------------------------------------

import argparse  # noqa: E402
import json  # noqa: E402

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))
import _fixtures as fx  # noqa: E402

_STEM = {"sdd": {"spec": "01_spec", "design": "02_design", "tasks": "03_tasks"},
         "blueprint": {"scope": "01_SCOPE", "architecture": "02_ARCHITECTURE", "plan": "03_PLAN"}}


def _validator(tier: str):
    return fx._load_validator(tier)


def _approve_args(phase: str, *, force: bool = True, task_tick: bool = False):
    return argparse.Namespace(approve=phase, force=force, task_tick=task_tick, language=None,
                              override_convergence=None, output="text")


def _plain_args(output: str = "text"):
    return argparse.Namespace(language=None, output=output, phase="all", force=False,
                              task_tick=False, approve=None)


def _scope_dir(root: Path, tier: str) -> Path:
    return _pf(root) / ("sdd/feat-x" if tier == "sdd" else "blueprint")


def _chain(root: Path, tier: str, approve):
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):  # the fixture's own stamp lines
        c = fx.write_chain(root, tier, approve=approve, bind=True, prefixed=True)
    return next(iter(c.values())).parent


def _stamped(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return "**Content Hash:** `pending`" not in text and "**Content Hash:** `" in text


_APPROVE_CASE = {
    # tier: (already approved, phase approved in the test, its artifact file)
    "sdd": ([], "spec", "01_spec.md"),
    "blueprint": (["scope"], "architecture", "02_ARCHITECTURE.md"),
}


def _check_removal_line_precedes_reset_checkpoint(tmp_path, capsys, tier):
    pre, phase, fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    own = seed_findings(_scope_dir(tmp_path, tier) / f"{_STEM[tier][phase]}-p1-critic.md")
    other_phase = "spec" if tier == "sdd" else "scope"
    other = seed_findings(_scope_dir(tmp_path, tier) / f"{_STEM[tier][other_phase]}-p1-critic.md")
    if tier == "sdd":
        other = seed_findings(_scope_dir(tmp_path, tier) / "02_design-p1-critic.md")
    rc = _validator(tier)._handle_approve(_approve_args(phase), d, None)
    out = capsys.readouterr().out.splitlines()
    assert rc == 0, out
    assert not own.exists() and other.exists()
    removal = [i for i, ln in enumerate(out) if ln.startswith("Removed 1 panel findings file(s) for ")]
    reset = [i for i, ln in enumerate(out) if ln.startswith("RESET-CHECKPOINT:")]
    assert len(removal) == 1 and reset
    assert removal[0] < reset[0]
    assert out[-1].startswith("RESET-CHECKPOINT:")


def test_sdd_task_tick_prints_removal_without_checkpoint(tmp_path, capsys):
    d = _chain(tmp_path, "sdd", ["spec", "design", "tasks"])
    own = seed_findings(_scope_dir(tmp_path, "sdd") / "03_tasks-p1-critic.md")
    rc = _validator("sdd")._handle_approve(_approve_args("tasks", force=False, task_tick=True), d, None)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert not own.exists()
    assert "Removed 1 panel findings file(s) for 03_tasks.md" in out
    assert "RESET-CHECKPOINT:" not in out


def _check_post_stamp_removal_error_keeps_exit_zero(tmp_path, monkeypatch, capsys, tier, which):
    pre, phase, fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    vmod = _validator(tier)

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(vmod, which, boom)
    rc = vmod._handle_approve(_approve_args(phase), d, None)
    capsys.readouterr()
    assert rc == 0
    assert _stamped(d / fname)


def _check_approve_removal_uses_supplied_marker_root(tmp_path, capsys, tier):
    pre, phase, _fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    name = f"{_STEM[tier][phase]}-p1-critic.md"
    walked = seed_findings(_scope_dir(tmp_path, tier) / name)
    x = tmp_path / "X"
    supplied = seed_findings(_scope_dir(x, tier) / name)
    rc = _validator(tier)._handle_approve(_approve_args(phase), d, None, marker_root=x)
    capsys.readouterr()
    assert rc == 0
    assert not supplied.exists() and walked.exists()


def _check_approve_prints_stray_warning_before_refusal(tmp_path, capsys, tier):
    pre, phase, _fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    (d / ".sdd").mkdir()
    rc = _validator(tier)._handle_approve(_approve_args(phase, force=False), d, None)
    out = capsys.readouterr().out.splitlines()
    assert rc == 1
    stray = [i for i, ln in enumerate(out) if "stray .sdd/ directory at" in ln]
    refuse = [i for i, ln in enumerate(out) if ln.startswith("Refusing to approve")]
    assert stray and refuse and stray[0] < refuse[0]
    assert stray[0] == 0
    assert str((d / ".sdd").resolve()) in out[stray[0]]


_CLOSING = ("All validations", "Some validations")


def _check_plain_run_prints_advisories_before_closing_line(tmp_path, capsys, tier):
    pre, _phase, _fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    (d / ".sdd").mkdir()
    _validator(tier)._run_validation(_plain_args(), d, None)
    out = capsys.readouterr().out.splitlines()
    stray = [i for i, ln in enumerate(out) if "stray .sdd/ directory at" in ln]
    closing = [i for i, ln in enumerate(out) if ln.startswith(_CLOSING)]
    pending = [i for i, ln in enumerate(out) if ln.startswith("Pending-review:")]
    assert len(stray) == 1 and closing
    assert stray[0] < closing[-1]
    if pending:
        assert stray[0] > pending[-1]


def _check_plain_json_carries_advisories_and_keeps_result(tmp_path, monkeypatch, capsys, tier):
    pre, _phase, _fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    (d / ".sdd").mkdir()
    vmod = _validator(tier)
    rc = vmod._run_validation(_plain_args("json"), d, None)
    doc = json.loads(capsys.readouterr().out)
    assert doc["advisories"][0]["kind"] == "stray-sdd"
    assert doc["advisories"][0]["path"] == str((d / ".sdd").resolve())
    monkeypatch.setattr(vmod, "find_stray_sdd_dirs", lambda *a, **k: [])
    rc_control = vmod._run_validation(_plain_args("json"), d, None)
    control = json.loads(capsys.readouterr().out)
    assert "advisories" not in control
    assert doc["result"] == control["result"] and rc == rc_control


def _check_plain_json_omits_advisories_when_none(tmp_path, capsys, tier):
    pre, _phase, _fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    _validator(tier)._run_validation(_plain_args("json"), d, None)
    doc = json.loads(capsys.readouterr().out)
    assert "advisories" not in doc


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_run_state_prints_stray_line(tmp_path, capsys, tier):
    pre, _phase, _fname = _APPROVE_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    (d / ".sdd").mkdir()
    rc = _validator(tier)._handle_run_state(_plain_args(), d, None)
    out = capsys.readouterr().out
    assert rc == 0
    assert "stray .sdd/ directory at" in out


# Named per tier as tasks.md T5 (sdd) and T6 (blueprint) list them.


def test_sdd_removal_line_precedes_reset_checkpoint(tmp_path, capsys):
    _check_removal_line_precedes_reset_checkpoint(tmp_path, capsys, 'sdd')


def test_blueprint_removal_line_precedes_reset_checkpoint(tmp_path, capsys):
    _check_removal_line_precedes_reset_checkpoint(tmp_path, capsys, 'blueprint')


def test_sdd_approve_removal_uses_supplied_marker_root(tmp_path, capsys):
    _check_approve_removal_uses_supplied_marker_root(tmp_path, capsys, 'sdd')


def test_blueprint_approve_removal_uses_supplied_marker_root(tmp_path, capsys):
    _check_approve_removal_uses_supplied_marker_root(tmp_path, capsys, 'blueprint')


def test_sdd_approve_prints_stray_warning_before_refusal(tmp_path, capsys):
    _check_approve_prints_stray_warning_before_refusal(tmp_path, capsys, 'sdd')


def test_blueprint_approve_prints_stray_warning_before_refusal(tmp_path, capsys):
    _check_approve_prints_stray_warning_before_refusal(tmp_path, capsys, 'blueprint')


def test_sdd_plain_run_prints_advisories_before_closing_line(tmp_path, capsys):
    _check_plain_run_prints_advisories_before_closing_line(tmp_path, capsys, 'sdd')


def test_blueprint_plain_run_prints_advisories_before_closing_line(tmp_path, capsys):
    _check_plain_run_prints_advisories_before_closing_line(tmp_path, capsys, 'blueprint')


def test_sdd_plain_json_carries_advisories_and_keeps_result(tmp_path, monkeypatch, capsys):
    _check_plain_json_carries_advisories_and_keeps_result(tmp_path, monkeypatch, capsys, 'sdd')


def test_blueprint_plain_json_carries_advisories_and_keeps_result(tmp_path, monkeypatch, capsys):
    _check_plain_json_carries_advisories_and_keeps_result(tmp_path, monkeypatch, capsys, 'blueprint')


def test_sdd_plain_json_omits_advisories_when_none(tmp_path, capsys):
    _check_plain_json_omits_advisories_when_none(tmp_path, capsys, 'sdd')


def test_blueprint_plain_json_omits_advisories_when_none(tmp_path, capsys):
    _check_plain_json_omits_advisories_when_none(tmp_path, capsys, 'blueprint')


@pytest.mark.parametrize("which", ["findings_scope", "remove_artifact_findings"])
def test_sdd_post_stamp_removal_error_keeps_exit_zero(tmp_path, monkeypatch, capsys, which):
    _check_post_stamp_removal_error_keeps_exit_zero(tmp_path, monkeypatch, capsys, 'sdd', which)


@pytest.mark.parametrize("which", ["findings_scope", "remove_artifact_findings"])
def test_blueprint_post_stamp_removal_error_keeps_exit_zero(tmp_path, monkeypatch, capsys, which):
    _check_post_stamp_removal_error_keeps_exit_zero(tmp_path, monkeypatch, capsys, 'blueprint', which)


# --------------------------------------------------------------------------
# T8 — end-to-end CLI tests for R1 and R2, both tiers
# --------------------------------------------------------------------------

_VALIDATOR_PATH = {
    "sdd": _SKILLS / "spec-driven-dev" / "scripts" / "validate_spec.py",
    "blueprint": _SKILLS / "project-blueprint" / "scripts" / "validate_blueprint.py",
}
_ARCHIVE_PASS = _SCRIPTS / "archive_pass.py"

# Local copy of test_sdd_cruft_cleanup._VALID_SPEC: a spec that passes plain
# validation (exit 0) in `specs/cleanup-ok/spec.md`.
_VALID_SPEC = (
    "# Feature: T\n\n"
    "**PLAN feature identifier:** `n/a`\n\n"
    "## Objective\n\nx\n\n"
    "## Requirements\n\nR1\n\n"
    "**Acceptance Criteria:**\n\n"
    "- GIVEN x\n  WHEN y\n  THEN z\n\n"
    "## Project Structure\n\nx\n\n"
    "## Boundaries\n\nx\n\n"
    "## Success Criteria\n\n- [ ] done\n\n"
    "## Panel Review\n\n"
    "### Trajectory\n\n"
    "| Pass | Date | Notes |\n|---|---|---|\n| 1 | 2026-06-26 | clean |\n"
)


def _valid_spec_dir(root: Path) -> Path:
    d = Path(root) / "specs" / "cleanup-ok"
    d.mkdir(parents=True, exist_ok=True)
    (d / "spec.md").write_text(_VALID_SPEC, encoding="utf-8")
    return d


def _cli(tier: str, *args: str, cwd=None, env=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(_VALIDATOR_PATH[tier]), *map(str, args)],
        capture_output=True, text=True, cwd=None if cwd is None else str(cwd), env=env,
    )


def _snap_findings(root: Path) -> dict:
    return _tree_bytes(_pf(root))


def _both_chains(root: Path, sdd_approve=(), bp_approve=()):
    return _chain(root, "sdd", list(sdd_approve)), _chain(root, "blueprint", list(bp_approve))


def _seed_both_scopes(root: Path):
    for n in ("01_spec-p1-critic.md", "02_design-p1-architect.md", "03_tasks-p1-critic.md"):
        seed_findings(_scope_dir(root, "sdd") / n)
    for n in ("01_SCOPE-p1-critic.md", "02_ARCHITECTURE-p1-architect.md", "03_PLAN-p1-critic.md"):
        seed_findings(_scope_dir(root, "blueprint") / n)


@pytest.mark.parametrize("case", ["sdd-pass", "sdd-fail", "blueprint"])
def test_plain_run_keeps_old_findings(tmp_path, case):
    if case == "sdd-pass":
        d = _valid_spec_dir(tmp_path)
        seed_findings(_pf(tmp_path) / "sdd" / "cleanup-ok" / "spec-p1-critic.md")
        tier = "sdd"
    elif case == "sdd-fail":
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            c = fx.write_chain(tmp_path, "sdd", approve=[], bind=False, prefixed=True)
        d = next(iter(c.values())).parent
        _seed_both_scopes(tmp_path)
        tier = "sdd"
    else:
        d = _chain(tmp_path, "blueprint", [])
        _seed_both_scopes(tmp_path)
        tier = "blueprint"
    before = _snap_findings(tmp_path)
    r = _cli(tier, d)
    if case == "sdd-pass":
        assert r.returncode == 0, r.stdout + r.stderr
    elif case == "sdd-fail":
        assert r.returncode == 1, r.stdout + r.stderr
    assert _snap_findings(tmp_path) == before


_NON_APPROVE_MODES = {
    "run-state": ["--run-state"],
    "audit-convergence": ["--audit-convergence"],
    "fail-keys": ["--fail-keys"],
    "decline-pending": ["--decline-pending"],
    "set-posture": ["--set-posture", "standard"],
    "refused-approve": None,  # per tier below
}


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("mode", list(_NON_APPROVE_MODES))
def test_non_approve_modes_keep_all_findings(tmp_path, tier, mode):
    sdd_d, bp_d = _both_chains(tmp_path)
    _seed_both_scopes(tmp_path)
    before = _snap_findings(tmp_path)
    d = sdd_d if tier == "sdd" else bp_d
    args = _NON_APPROVE_MODES[mode]
    if args is None:
        args = ["--approve", "spec" if tier == "sdd" else "scope"]
    r = _cli(tier, d, *args)
    if mode == "refused-approve":
        assert r.returncode != 0, r.stdout + r.stderr
    assert _snap_findings(tmp_path) == before, r.stdout + r.stderr


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_plain_run_still_removes_tmp_and_lock_keeps_findings(tmp_path, tier):
    d = _chain(tmp_path, tier, [])
    _seed_both_scopes(tmp_path)
    sdd = tmp_path / ".sdd"
    (sdd / "x.tmp").write_text("t", encoding="utf-8")
    (sdd / "pending-review.lock").write_text("", encoding="utf-8")
    before = _snap_findings(tmp_path)
    _cli(tier, d)
    assert not (sdd / "x.tmp").exists()
    assert not (sdd / "pending-review.lock").exists()
    assert _snap_findings(tmp_path) == before


def test_approve_spec_removes_only_own_stem(tmp_path):
    d = _chain(tmp_path, "sdd", [])
    _chain(tmp_path, "blueprint", [])
    own = [_scope_dir(tmp_path, "sdd") / n for n in ("01_spec-p1-critic.md", "01_spec-p2-pragmatist.md")]
    for f in own:
        seed_findings(f)
    keep = [
        _scope_dir(tmp_path, "sdd") / "02_design-p1-architect.md",
        _scope_dir(tmp_path, "sdd") / "spec-p1-critic.md",
        _pf(tmp_path) / "sdd" / "feat-y" / "01_spec-p1-critic.md",
        _pf(tmp_path) / "sdd" / "feat-x-bar" / "01_spec-p1-critic.md",
        _pf(tmp_path) / "blueprint" / "01_SCOPE-p1-critic.md",
    ]
    for f in keep:
        seed_findings(f)
    before = {f: f.read_bytes() for f in keep}
    r = _cli("sdd", d, "--approve", "spec", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any(f.exists() for f in own)
    assert {f: f.read_bytes() for f in keep} == before


def test_approve_tasks_task_tick_removes_tasks_findings(tmp_path):
    d = _chain(tmp_path, "sdd", ["spec", "design", "tasks"])
    own = seed_findings(_scope_dir(tmp_path, "sdd") / "03_tasks-p1-critic.md")
    keep = [seed_findings(_scope_dir(tmp_path, "sdd") / n)
            for n in ("01_spec-p1-critic.md", "02_design-p1-architect.md")]
    r = _cli("sdd", d, "--approve", "tasks", "--task-tick")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not own.exists() and all(f.exists() for f in keep)


def test_approve_architecture_removes_only_architecture_findings(tmp_path):
    d = _chain(tmp_path, "blueprint", ["scope"])
    own = seed_findings(_scope_dir(tmp_path, "blueprint") / "02_ARCHITECTURE-p1-architect.md")
    keep = [seed_findings(_scope_dir(tmp_path, "blueprint") / n)
            for n in ("01_SCOPE-p1-critic.md", "03_PLAN-p1-critic.md")]
    keep.append(seed_findings(_scope_dir(tmp_path, "sdd") / "02_design-p1-architect.md"))
    r = _cli("blueprint", d, "--approve", "architecture", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not own.exists() and all(f.exists() for f in keep)


_REFUSALS = {
    # (tier, case): (approved before, approve args, seeded stem)
    ("sdd", "validation-fail"): ([], ["--approve", "spec"], "01_spec-p1-critic.md"),
    ("blueprint", "validation-fail"): ([], ["--approve", "scope"], "01_SCOPE-p1-critic.md"),
    ("sdd", "plan-refusal"): ([], ["--approve", "design", "--force"], "02_design-p1-architect.md"),
    ("blueprint", "plan-refusal"): ([], ["--approve", "architecture", "--force"],
                                    "02_ARCHITECTURE-p1-architect.md"),
}


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("case", ["validation-fail", "plan-refusal"])
def test_refused_approve_keeps_findings(tmp_path, tier, case):
    pre, args, name = _REFUSALS[(tier, case)]
    d = _chain(tmp_path, tier, pre)
    f = seed_findings(_scope_dir(tmp_path, tier) / name)
    before = f.read_bytes()
    r = _cli(tier, d, *args)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "Refusing to approve" in r.stdout
    assert f.read_bytes() == before


_CORRUPT_CASE = {
    "sdd": (["spec"], "spec", "01_spec.md", "01_spec-p1-critic.md"),
    "blueprint": (["scope"], "scope", "01_SCOPE.md", "01_SCOPE-p1-critic.md"),
}


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_marker_corrupt_approve_keeps_findings(tmp_path, tier):
    pre, phase, fname, name = _CORRUPT_CASE[tier]
    d = _chain(tmp_path, tier, pre)
    art = d / fname
    art.write_text(art.read_text(encoding="utf-8") + "\n\nExtra prose that drifts the hash.\n",
                   encoding="utf-8")
    sdd = tmp_path / ".sdd"
    sdd.mkdir(exist_ok=True)
    (sdd / "pending-review.json").write_text("{not valid json", encoding="utf-8")
    f = seed_findings(_scope_dir(tmp_path, tier) / name)
    before = f.read_bytes()
    r = _cli(tier, d, "--approve", phase, "--force")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "was NOT recorded" in r.stderr
    assert f.read_bytes() == before


def test_approve_prints_one_removal_line_with_count_artifact_scope(tmp_path):
    d = _chain(tmp_path, "sdd", [])
    for n in ("01_spec-p1-critic.md", "01_spec-p2-pragmatist.md"):
        seed_findings(_scope_dir(tmp_path, "sdd") / n)
    r = _cli("sdd", d, "--approve", "spec", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    scope = _scope_dir(tmp_path.resolve(), "sdd")
    expected = f"Removed 2 panel findings file(s) for 01_spec.md from {scope}/"
    assert r.stdout.splitlines().count(expected) == 1, r.stdout
    assert sum(ln.startswith("Removed ") for ln in r.stdout.splitlines()) == 1


@pytest.mark.parametrize("case", ["scope-absent", "scope-empty"])
def test_approve_without_matches_prints_no_removal_line(tmp_path, case):
    d = _chain(tmp_path, "sdd", [])
    if case == "scope-empty":
        _scope_dir(tmp_path, "sdd").mkdir(parents=True)
    r = _cli("sdd", d, "--approve", "spec", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any(ln.startswith("Removed ") for ln in r.stdout.splitlines())
    assert "Not removed:" not in r.stdout


_PLAIN_APPROVE = {"sdd": ([], "spec", "01_spec.md"), "blueprint": (["scope"], "architecture", "02_ARCHITECTURE.md")}


def _content_hash(path: Path):
    m = re.search(r"\*\*Content Hash:\*\*\s*`([0-9a-f]+)`", path.read_text(encoding="utf-8"))
    return m.group(1) if m else None


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_approve_without_panel_findings_dir_matches_control(tmp_path, tier):
    pre, phase, fname = _PLAIN_APPROVE[tier]
    results = []
    for name in ("tree", "copy"):
        root = tmp_path / name
        d = _chain(root, tier, pre)
        r = _cli(tier, d, "--approve", phase, "--force")
        results.append((r.returncode, _content_hash(d / fname)))
        assert not _pf(root).exists()
    assert results[0] == results[1]
    assert results[0][0] == 0 and results[0][1]


def test_approve_with_undeletable_entry_reports_not_removed(tmp_path):
    d = _chain(tmp_path, "sdd", [])
    seed_findings(_scope_dir(tmp_path, "sdd") / "01_spec-p1-critic.md")
    (_scope_dir(tmp_path, "sdd") / "01_spec-p2-pragmatist.md").mkdir()
    r = _cli("sdd", d, "--approve", "spec", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert sum(ln.startswith("Removed 1 panel findings file(s) for 01_spec.md") for ln in lines) == 1
    assert sum(ln.startswith("Not removed: 01_spec-p2-pragmatist.md (is a directory)") for ln in lines) == 1


def test_approve_all_undeletable_prints_only_not_removed_lines(tmp_path):
    d = _chain(tmp_path, "sdd", [])
    (_scope_dir(tmp_path, "sdd") / "01_spec-p2-pragmatist.md").mkdir(parents=True)
    r = _cli("sdd", d, "--approve", "spec", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert not any(ln.startswith("Removed ") for ln in lines)
    assert sum(ln.startswith("Not removed: 01_spec-p2-pragmatist.md (is a directory)") for ln in lines) == 1


def test_approve_without_project_root_uses_posture_report_root(tmp_path):
    proj = tmp_path / "proj"
    d = _chain(proj, "sdd", [])
    decoy = seed_findings(tmp_path / ".sdd" / "panel-findings" / "sdd" / "feat-x" / "01_spec-p1-critic.md")
    decoy_before = _tree_bytes(tmp_path / ".sdd")
    rep = subprocess.run(
        [sys.executable, str(_ARCHIVE_PASS), str(d / "01_spec.md"), "--phase", "1",
         "--posture-report", "--no-notice"],
        capture_output=True, text=True,
    )
    line = next(ln for ln in rep.stdout.splitlines() if ln.startswith("PANEL-SCRATCH:"))
    root = Path(re.search(r"root=(\S+)", line).group(1))
    own = seed_findings(_scope_dir(root, "sdd") / "01_spec-p1-critic.md")
    r = _cli("sdd", d, "--approve", "spec", "--force")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not own.exists()
    assert decoy.exists()
    assert _tree_bytes(tmp_path / ".sdd") == decoy_before


@pytest.mark.parametrize("form", ["dot", "relative", "symlink"])
def test_approve_scope_agrees_with_scratch_scope(tmp_path, form):
    import archive_pass

    d = _chain(tmp_path, "sdd", [])
    own = seed_findings(_scope_dir(tmp_path, "sdd") / "01_spec-p1-critic.md")
    if form == "dot":
        arg, cwd = ".", d
    elif form == "relative":
        arg, cwd = "specs/feat-x", tmp_path
    else:
        links = tmp_path / "links"
        links.mkdir()
        (links / "alias-x").symlink_to(d, target_is_directory=True)
        arg, cwd = str(links / "alias-x"), tmp_path
    assert archive_pass.scratch_scope(Path(cwd, arg, "01_spec.md")) == "sdd/feat-x"
    r = _cli("sdd", arg, "--approve", "spec", "--force", cwd=cwd)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not own.exists()


# --------------------------------------------------------------------------
# T9 — end-to-end CLI tests for R5 and R6, both tiers
# --------------------------------------------------------------------------

import run_state_snapshot as _snap  # noqa: E402

_STRAY_FRAGMENT = "stray .sdd/ directory at"
_CONSEQUENCE = "changes which project root the validators use"
_GITIGNORE_FRAGMENT = "git does not ignore these .sdd/ working-state entries"

# tier: (approved before, approve phase used with --force)
_STRAY_APPROVE = {"sdd": (["spec"], "design"), "blueprint": (["scope"], "architecture")}


def _stray_tree(root: Path, tier: str, *, where: str = "artifact"):
    """A chain under `root` (with `.git/`) plus a stray `.sdd/`; returns (dir, stray)."""
    pre, _phase = _STRAY_APPROVE[tier]
    d = _chain(root, tier, pre)
    stray = d / ".sdd" if where == "artifact" else d.parent / ".sdd"
    stray.mkdir()
    return d, stray


def _dirs(root: Path) -> set:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir()}


def _stray_lines(out: str):
    return [ln for ln in out.splitlines() if _STRAY_FRAGMENT in ln]


def _control_rc(tier: str, d: Path, monkeypatch, capsys, *, output: str = "text"):
    """In-process plain run of the same tree with both checks reporting nothing."""
    vmod = _validator(tier)
    monkeypatch.setattr(vmod, "find_stray_sdd_dirs", lambda *a, **k: [])
    monkeypatch.setattr(vmod, "find_gitignore_gaps", lambda *a, **k: None)
    capsys.readouterr()
    rc = vmod._run_validation(_plain_args(output), d, None)
    out = capsys.readouterr().out
    monkeypatch.undo()
    return rc, out


def test_run_state_warns_on_stray_spec_dir_read_only(tmp_path):
    r = tmp_path / "R"
    d = _chain(r, "sdd", ["spec"])
    blueprint_common.upsert_pending_entry(
        r, "specs/feat-x/02_design.md", "deadbeefdeadbeef", "2026-01-01T00:00:00+00:00", 1)
    stray = d / ".sdd"
    stray.mkdir()
    snap, dirs = _snap.snapshot_tree(r), _dirs(r)
    res = _cli("sdd", d, "--run-state")
    assert res.returncode == 0, res.stdout + res.stderr
    lines = _stray_lines(res.stdout)
    assert len(lines) == 1 and str(stray.resolve()) in lines[0]
    assert _snap.snapshot_tree(r) == snap and _dirs(r) == dirs
    assert stray.is_dir()


def test_plain_run_warns_on_stray_exit_matches_control(tmp_path, monkeypatch, capsys):
    d, stray = _stray_tree(tmp_path / "R", "sdd")
    res = _cli("sdd", d)
    lines = _stray_lines(res.stdout)
    assert len(lines) == 1 and str(stray.resolve()) in lines[0]
    rc, _out = _control_rc("sdd", d, monkeypatch, capsys)
    assert res.returncode == rc
    assert stray.is_dir()


@pytest.mark.parametrize("mode", ["run-state", "plain"])
def test_blueprint_stray_warns_run_state_and_plain(tmp_path, monkeypatch, capsys, mode):
    d, stray = _stray_tree(tmp_path / "R", "blueprint")
    res = _cli("blueprint", d, *(["--run-state"] if mode == "run-state" else []))
    lines = _stray_lines(res.stdout)
    assert len(lines) == 1 and str(stray.resolve()) in lines[0]
    if mode == "plain":
        rc, _out = _control_rc("blueprint", d, monkeypatch, capsys)
        assert res.returncode == rc
    else:
        assert res.returncode == 0


@pytest.mark.parametrize("mode", ["run-state", "plain"])
def test_specs_level_stray_warns(tmp_path, mode):
    d, stray = _stray_tree(tmp_path / "R", "sdd", where="specs")
    assert stray == tmp_path / "R" / "specs" / ".sdd"
    res = _cli("sdd", d, *(["--run-state"] if mode == "run-state" else []))
    lines = _stray_lines(res.stdout)
    assert len(lines) == 1 and str(stray.resolve()) in lines[0]


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_approve_warns_on_stray_never_fails(tmp_path, capsys, tier):
    _pre, phase = _STRAY_APPROVE[tier]
    d, stray = _stray_tree(tmp_path / "R", tier)
    res = _cli(tier, d, "--approve", phase, "--force")
    lines = _stray_lines(res.stdout)
    assert len(lines) == 1 and str(stray.resolve()) in lines[0]
    # Control: an identical tree approved in-process with the check reporting nothing.
    d2, _s2 = _stray_tree(tmp_path / "C", tier)
    vmod = _validator(tier)
    orig = vmod.find_stray_sdd_dirs
    vmod.find_stray_sdd_dirs = lambda *a, **k: []
    try:
        rc = vmod._handle_approve(_approve_args(phase), d2, None)
    finally:
        vmod.find_stray_sdd_dirs = orig
    capsys.readouterr()
    assert res.returncode == rc == 0, res.stdout + res.stderr


def _subproject_tree(tmp_path: Path):
    g = tmp_path / "G"
    x = g / "tools" / "x"
    d = _chain(x, "sdd", ["spec"])
    shutil.rmtree(x / ".git")
    (g / ".git").mkdir()
    (x / ".sdd").mkdir(exist_ok=True)
    return d


@pytest.mark.parametrize("mode", ["run-state", "approve", "plain"])
@pytest.mark.parametrize("case", ["subproject", "explicit-root", "clean"])
def test_no_stray_warning_for_subproject_explicit_root_or_clean_tree(tmp_path, case, mode):
    extra = []
    if case == "subproject":
        d = _subproject_tree(tmp_path)
    elif case == "explicit-root":
        d, _stray = _stray_tree(tmp_path / "R", "sdd")
        extra = ["--project-root", str(tmp_path / "R")]
    else:
        d = _chain(tmp_path / "R", "sdd", ["spec"])
    args = {"run-state": ["--run-state"], "approve": ["--approve", "design", "--force"],
            "plain": []}[mode]
    res = _cli("sdd", d, *args, *extra)
    assert _stray_lines(res.stdout) == [], res.stdout
    if mode == "approve":
        assert res.returncode == 0, res.stdout + res.stderr


def test_stray_warning_is_one_line_with_consequence(tmp_path):
    d, stray = _stray_tree(tmp_path / "R", "sdd")
    for args in ([], ["--run-state"]):
        res = _cli("sdd", d, *args)
        lines = _stray_lines(res.stdout)
        assert len(lines) == 1
        assert str(stray.resolve()) in lines[0] and _CONSEQUENCE in lines[0]


@pytest.mark.parametrize("form", ["git-dir", "git-file", "sdd-file"])
def test_spec_dir_with_git_entry_or_sdd_file_no_warning(tmp_path, form):
    d = _chain(tmp_path / "R", "sdd", ["spec"])
    if form == "sdd-file":
        (d / ".sdd").write_text("not a directory\n", encoding="utf-8")
    else:
        (d / ".sdd").mkdir()
        if form == "git-dir":
            (d / ".git").mkdir()
        else:
            (d / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
    res = _cli("sdd", d)
    assert _stray_lines(res.stdout) == [], res.stdout


def _real_git_root(env, root: Path) -> None:
    shutil.rmtree(root / ".git", ignore_errors=True)
    _git(env, root, "init", "-q")


def _gitignore_lines(out: str):
    return [ln for ln in out.splitlines() if _GITIGNORE_FRAGMENT in ln]


def _named_entries(line: str):
    listed = line.split("working-state entries: ", 1)[1].split("; a broad git add", 1)[0]
    return tuple(e.strip() for e in listed.split(","))


_THREE_MISSING = ("/.sdd/panel-findings/", "/.sdd/scratch/", "/.sdd/pending-review.json")


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
def test_gitignore_warn_names_exactly_missing_entries(tmp_path, git_env, tier):
    r = tmp_path / "R"
    d = _chain(r, tier, [])
    _real_git_root(git_env, r)
    before = _write_gitignore(r, [e for e in ALL_ENTRIES if e not in _THREE_MISSING])
    res = _cli(tier, d, env=git_env)
    lines = _gitignore_lines(res.stdout)
    assert len(lines) == 1, res.stdout
    assert _named_entries(lines[0]) == _THREE_MISSING
    assert (r / ".gitignore").read_bytes() == before
    _write_gitignore(r, ALL_ENTRIES)
    full = _cli(tier, d, env=git_env)
    assert _gitignore_lines(full.stdout) == []
    assert res.returncode == full.returncode


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("case", ["broad-pattern", "no-worktree", "no-git-on-path", "empty-dot-git"])
def test_gitignore_no_warn_when_covered_or_unavailable(tmp_path, git_env, monkeypatch, capsys, tier, case):
    r = tmp_path / "R"
    d = _chain(r, tier, [])
    env = dict(git_env)
    if case == "broad-pattern":
        _real_git_root(git_env, r)
        _write_gitignore(r, ["/.sdd/*", "!/.sdd/architecture.json"])
    elif case == "no-worktree":
        shutil.rmtree(r / ".git")
    elif case == "no-git-on-path":
        _real_git_root(git_env, r)
        empty = tmp_path / "_empty_bin"
        empty.mkdir()
        env["PATH"] = str(empty)
    res = _cli(tier, d, env=env)
    assert _gitignore_lines(res.stdout) == [], res.stdout
    rc, _out = _control_rc(tier, d, monkeypatch, capsys)
    assert res.returncode == rc


def test_gitignore_monorepo_prefix_and_wording(tmp_path, git_env):
    g = tmp_path / "G"
    x = g / "tools" / "x"
    d = _chain(x, "sdd", [])
    shutil.rmtree(x / ".git")
    _git_init(git_env, g)
    _write_gitignore(g, ["/tools/x" + e for e in ALL_ENTRIES if e != "/.sdd/scratch/"])
    res = _cli("sdd", d, env=git_env)
    lines = _gitignore_lines(res.stdout)
    assert len(lines) == 1, res.stdout
    assert _named_entries(lines[0]) == ("/tools/x/.sdd/scratch/",)
    assert f"{g.resolve()}/.gitignore" in lines[0]
    assert "a broad git add may commit them" in lines[0]


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("case", ["stray-only", "gitignore-only", "both"])
def test_plain_json_single_document_per_advisory_kind(tmp_path, git_env, monkeypatch, capsys, tier, case):
    r = tmp_path / "R"
    d = _chain(r, tier, [])
    if case in ("gitignore-only", "both"):
        _real_git_root(git_env, r)
        _write_gitignore(r, [e for e in ALL_ENTRIES if e != "/.sdd/scratch/"])
    if case in ("stray-only", "both"):
        (d / ".sdd").mkdir()
    res = _cli(tier, d, "--output", "json", env=git_env)
    doc = json.loads(res.stdout)
    kinds = [a["kind"] for a in doc["advisories"]]
    assert kinds == {"stray-only": ["stray-sdd"], "gitignore-only": ["gitignore"],
                     "both": ["stray-sdd", "gitignore"]}[case]
    _rc, out = _control_rc(tier, d, monkeypatch, capsys, output="json")
    assert doc["result"] == json.loads(out)["result"]


def _is_json_object(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("mode", ["run-state", "approve"])
def test_run_state_and_approve_stay_text_only_under_output_json(tmp_path, tier, mode):
    _pre, phase = _STRAY_APPROVE[tier]
    d, stray = _stray_tree(tmp_path / "R", tier)
    args = ["--run-state"] if mode == "run-state" else ["--approve", phase, "--force"]
    res = _cli(tier, d, *args, "--output", "json")
    assert len(_stray_lines(res.stdout)) == 1, res.stdout + res.stderr
    assert not any(_is_json_object(ln) for ln in res.stdout.splitlines())
    if mode == "run-state":
        assert "note: --run-state emits text only this cycle" in res.stdout
    else:
        assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize("tier", ["sdd", "blueprint"])
@pytest.mark.parametrize("mode", ["run-state", "approve", "plain-control"])
def test_git_not_invoked_outside_plain_validation(tmp_path, monkeypatch, capsys, tier, mode):
    _pre, phase = _STRAY_APPROVE[tier]
    d, _stray = _stray_tree(tmp_path / "R", tier)
    calls = []

    def recorder(argv, **kwargs):
        calls.append(list(argv))
        raise FileNotFoundError("git")

    monkeypatch.setattr(wsc.subprocess, "run", recorder)
    vmod = _validator(tier)
    if mode == "run-state":
        assert vmod._handle_run_state(_plain_args(), d, None) == 0
    elif mode == "approve":
        assert vmod._handle_approve(_approve_args(phase), d, None) == 0
    else:
        vmod._run_validation(_plain_args(), d, None)
    capsys.readouterr()
    if mode == "plain-control":
        assert calls, "the recorder must see plain validation's git call"
    else:
        assert calls == []
