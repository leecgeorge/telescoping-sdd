"""Tests for the Set 5 completion gate (`validate_spec.py --completion-gate`).

Covers spec R1-R5 of `specs/set-5-completion-gate/` and the C1 config
inspection helpers in `arch_config.py`. The fixtures at the top are shared by
every task's tests:

* `gate_tree`        - builds `<root>/specs/feat/tasks.md` plus given files.
* `no_ambient_stack` - skips (or fails on CI) when an ancestor holds a stack
                       config, a python/java marker or a `.git` entry.
* `no_ambient_git`   - the `.git`-ancestor half of the same guard.
* `git_env`          - a scrubbed git environment with a fixed identity.
* `fake_git`         - a logging `git` shim first on `PATH` (DEF-13's seam).
* `run_gate`         - runs `validate_spec.py` under a 60-second timeout.
"""

from __future__ import annotations

import importlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

import pytest


def _load_validate_spec():
    scripts_dir = Path(__file__).resolve().parent.parent
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    if "validate_spec" in sys.modules:
        return sys.modules["validate_spec"]
    return importlib.import_module("validate_spec")


vs = _load_validate_spec()
import arch_config  # noqa: E402  (on sys.path once validate_spec is imported)
from working_state_checks import GIT_SCRUB_ENV  # noqa: E402

# The three shared fixtures (`gate_tree`, `run_gate`, `no_ambient_git`) live in
# this directory's conftest.py (Set 4 T1, Decision Point 2); the plain helpers
# they reach live in `_gate_support`, imported with this directory on sys.path.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)
from _gate_support import (  # noqa: E402
    GATE_TIMEOUT_SECS,
    VALIDATE_SPEC,
    _DEFAULT_STACK,
    _ambient_stack_cause,
    _git_entry_cause,
    _skip_or_fail,
)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
# tests/ -> scripts/ -> spec-driven-dev/ -> skills/ -> telescoping-sdd/ -> repo
REPO_ROOT = Path(__file__).resolve().parents[5]

# Found once, before any test changes PATH. Fixture setup runs git by this
# absolute path so a `fake_git` log holds only the gate's own calls.
REAL_GIT = shutil.which("git")

PATHSPEC_ENV = (
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
)
LOGGED_ENV = ("GIT_OPTIONAL_LOCKS", "GIT_DIR", "GIT_INDEX_FILE", "GIT_LITERAL_PATHSPECS")

needs_git = pytest.mark.skipif(REAL_GIT is None, reason="git is not installed")


# ---------------------------------------------------------------------------
# tasks.md builders
# ---------------------------------------------------------------------------

_OMIT = "\x00OMIT\x00"


def _task(tid: str = "T1", *, files: str = "  - Create: `src/x.py`",
          tests: str = _OMIT, req: str = "R1") -> str:
    """One task body. `tests` is the full `- **Tests:** ...` bullet, or _OMIT."""
    lines = [
        f"### - [ ] {tid}: Title {tid}",
        "",
        f"- **Requirement:** {req}",
        f"- **Description:** do {tid}",
        "- **Files:**",
        files,
        "- **Dependencies:** None",
        "- **Parallel:** No",
        "- **Acceptance Criteria:**",
        "  - GIVEN a precondition",
        "    WHEN an action occurs",
        "    THEN a result holds",
    ]
    if tests != _OMIT:
        lines.append(tests)
    lines.append("- **Verification:** `pytest -q`")
    lines.append("")
    return "\n".join(lines)


def _code_task(tid: str, *names: str, files: str = "  - Create: `src/x.py`") -> str:
    """A code-touching task whose **Tests:** field declares `names`."""
    bullets = "\n".join(f"  - `{n}` — checks" for n in names)
    return _task(tid, files=files, tests=f"- **Tests:**\n{bullets}")


def _doc(*task_blocks: str) -> str:
    head = (
        "# Tasks: Completion Gate Demo\n\n## Summary\n\n"
        "| Task | Description | Requirement | Dependencies | Parallel | Status |\n"
        "|------|-------------|-------------|--------------|----------|--------|\n"
        "| T1 | demo | R1 | None | No | Not Started |\n\n"
        "## Phase 1\n\n"
    )
    return head + "\n".join(task_blocks) + "\n"


def _check(result, name_substr: str):
    """(severity, detail) of the first check whose name holds the substring."""
    for name, sev, detail in result.checks:
        if name_substr in name:
            return str(getattr(sev, "value", sev)), detail
    return None


# ---------------------------------------------------------------------------
# Ambient-stack and ambient-git guards (DEF-01, SEAL-21)
# ---------------------------------------------------------------------------

@pytest.fixture
def no_ambient_stack() -> Callable[[Path], None]:
    def guard(spec_dir: Path) -> None:
        cause = _ambient_stack_cause(spec_dir)
        if cause:
            _skip_or_fail(cause)
    return guard


# ---------------------------------------------------------------------------
# git_env and real-git helpers
# ---------------------------------------------------------------------------

_IDENTITY = {
    "GIT_AUTHOR_NAME": "Gate Test",
    "GIT_AUTHOR_EMAIL": "gate@example.invalid",
    "GIT_COMMITTER_NAME": "Gate Test",
    "GIT_COMMITTER_EMAIL": "gate@example.invalid",
}


@pytest.fixture
def git_env(monkeypatch, tmp_path_factory) -> dict:
    """Scrub repository-locating and pathspec variables, isolate config, set an
    identity. Applied to os.environ and returned as a subprocess env dict."""
    if REAL_GIT is None:
        pytest.skip("git is not installed")
    home = tmp_path_factory.mktemp("home")
    for var in (*GIT_SCRUB_ENV, *PATHSPEC_ENV):
        monkeypatch.delenv(var, raising=False)
    settings = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": str(home),
        **_IDENTITY,
    }
    for k, v in settings.items():
        monkeypatch.setenv(k, v)
    return dict(os.environ)


def real_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Fixture setup: run the real git by absolute path, never through PATH."""
    return subprocess.run(
        [REAL_GIT, *args], cwd=str(cwd), env=dict(os.environ),
        stdin=subprocess.DEVNULL, capture_output=True, check=check, timeout=60,
    )


def init_repo(root: Path, *, commit: bool = False) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    real_git(root, "init", "-q")
    if commit:
        real_git(root, "add", "-A")
        real_git(root, "commit", "-q", "--allow-empty", "-m", "fixture")
    return root


# ---------------------------------------------------------------------------
# fake_git (DEF-13)
# ---------------------------------------------------------------------------

_LOGGER_SRC = r'''
import json, os, subprocess, sys, time
CFG = json.load(open(sys.argv[1], encoding="utf-8"))
argv = sys.argv[2:]
log = CFG["log"]
try:
    with open(log, encoding="utf-8") as fh:
        n = sum(1 for _ in fh) + 1
except FileNotFoundError:
    n = 1
data = b"" if os.isatty(0) else sys.stdin.buffer.read()
rec = {"n": n, "argv": argv, "stdin": data.hex(),
       "env": {k: os.environ.get(k) for k in CFG["logged_env"]}}
with open(log, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(rec) + "\n")
if CFG["sleep_on"] == n:
    time.sleep(CFG["sleep_secs"])
if CFG["noise"]:
    sys.stdout.buffer.write(b"FAKE-GIT-NOISE-OUT\n")
    sys.stderr.buffer.write(b"FAKE-GIT-NOISE-ERR\n")
if CFG["fail_on"] == n:
    sys.stdout.buffer.flush()
    sys.exit(CFG["fail_code"])
proc = subprocess.run([CFG["real_git"], *argv], input=data, capture_output=True)
out = proc.stdout
rep = CFG["replace_stdout"].get(str(n))
if rep is not None:
    out = bytes.fromhex(rep)
sys.stdout.buffer.write(out)
sys.stderr.buffer.write(proc.stderr)
sys.stdout.buffer.flush()
sys.exit(proc.returncode)
'''


class FakeGit:
    def __init__(self, bin_dir: Path, log_path: Path):
        self.bin_dir = bin_dir
        self.log_path = log_path

    def calls(self) -> list:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]

    @staticmethod
    def stdin_bytes(call: dict) -> bytes:
        return bytes.fromhex(call["stdin"])


@pytest.fixture
def fake_git(monkeypatch, tmp_path_factory):
    """Factory: put a logging `git` shim first on PATH (os.environ)."""
    if REAL_GIT is None:
        pytest.skip("git is not installed")

    def make(*, fail_on: Optional[int] = None, fail_code: int = 128,
             sleep_on: Optional[int] = None, sleep_secs: float = 0.0,
             noise: bool = False, replace_stdout: Optional[dict] = None) -> FakeGit:
        work = tmp_path_factory.mktemp("fake git")
        bin_dir = work / "bin dir"
        bin_dir.mkdir()
        log_path = work / "calls.jsonl"
        cfg_path = work / "cfg.json"
        logger = work / "logger.py"
        logger.write_text(_LOGGER_SRC, encoding="utf-8")
        cfg = {
            "log": str(log_path), "real_git": REAL_GIT, "logged_env": list(LOGGED_ENV),
            "fail_on": fail_on, "fail_code": fail_code, "sleep_on": sleep_on,
            "sleep_secs": sleep_secs, "noise": noise,
            "replace_stdout": {str(k): v.hex() for k, v in (replace_stdout or {}).items()},
        }
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        shim = bin_dir / "git"
        shim.write_text(
            "#!/bin/sh\nexec {} {} {} \"$@\"\n".format(
                shlex.quote(sys.executable), shlex.quote(str(logger)),
                shlex.quote(str(cfg_path))),
            encoding="utf-8",
        )
        shim.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
        return FakeGit(bin_dir, log_path)

    return make


# ===========================================================================
# T1 — fixture self-tests
# ===========================================================================

def test_gate_tree_writes_tasks_and_files(gate_tree, run_gate, tmp_path_factory):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")),
                               {"tests/test_a.py": "def test_a(): pass\n"})
    assert spec_dir == root / "specs" / "feat"
    assert (spec_dir / "tasks.md").is_file()
    assert (root / "tests" / "test_a.py").is_file()
    cfg = json.loads((root / ".sdd" / "architecture.json").read_text(encoding="utf-8"))
    assert cfg["schemaVersion"] == 1 and cfg["language"] == "python"
    rc, out, _err = run_gate([spec_dir])
    assert "python (from config)" in out

    other = tmp_path_factory.mktemp("other")  # not below the first tree's config
    _root2, spec2 = gate_tree(_doc(), stack=None, root=other)
    assert (spec2 / "tasks.md").is_file()
    assert not (other / ".sdd").exists()


def test_ambient_stack_cause_counts_levels_from_spec_dir(tmp_path):
    T = tmp_path / "w"
    for i in range(1, 10):
        T = T / f"l{i}"
    spec_dir = T / "specs" / "feat"
    spec_dir.mkdir(parents=True)

    far = tmp_path / "w" / ".sdd" / "architecture.json"  # spec_dir's 11th ancestor
    far.parent.mkdir(parents=True)
    far.write_text("{}", encoding="utf-8")
    cause = _ambient_stack_cause(spec_dir)
    assert cause is None or str(far.resolve()) not in cause

    near_dir = T
    for _ in range(7):  # T's 7th ancestor == spec_dir's 9th
        near_dir = near_dir.parent
    near = near_dir / ".sdd" / "architecture.json"
    near.parent.mkdir(parents=True)
    near.write_text("{}", encoding="utf-8")
    cause = _ambient_stack_cause(spec_dir)
    assert cause is not None and str(near.resolve()) in cause


def test_ambient_stack_cause_finds_git_entry_at_any_height(tmp_path):
    deep = tmp_path
    for i in range(15):
        deep = deep / f"d{i}"
    deep.mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    cause = _ambient_stack_cause(deep)
    assert cause is not None and ".git" in cause


@pytest.fixture
def _dirty_git_vars(monkeypatch):
    for var in (*GIT_SCRUB_ENV, *PATHSPEC_ENV):
        monkeypatch.setenv(var, "/bogus")


def test_git_env_removes_scrubbed_and_pathspec_variables(_dirty_git_vars, git_env):
    for env in (git_env, os.environ):
        for var in (*GIT_SCRUB_ENV, *PATHSPEC_ENV):
            assert var not in env, var
        for k, v in _IDENTITY.items():
            assert env[k] == v
        assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
        assert env["GIT_CONFIG_NOSYSTEM"] == "1"


def test_fake_git_logs_argv_stdin_and_env(git_env, fake_git, tmp_path, monkeypatch):
    fg = fake_git()
    assert " " in str(fg.bin_dir)
    init_repo(tmp_path / "repo", commit=True)  # setup by absolute path: not logged
    assert fg.calls() == []
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")
    proc = subprocess.run(["git", "-C", str(tmp_path / "repo"), "check-ignore", "--stdin", "-z"],
                          input=b"./a\0", capture_output=True, timeout=30)
    assert proc.returncode in (0, 1)
    calls = fg.calls()
    assert len(calls) == 1
    assert calls[0]["argv"] == ["-C", str(tmp_path / "repo"), "check-ignore", "--stdin", "-z"]
    assert FakeGit.stdin_bytes(calls[0]) == b"./a\0"
    assert set(calls[0]["env"]) == set(LOGGED_ENV)
    assert calls[0]["env"]["GIT_OPTIONAL_LOCKS"] == "0"
    assert calls[0]["env"]["GIT_DIR"] is None


def test_fake_git_fails_and_sleeps_on_nth_call(git_env, fake_git):
    import time
    fg = fake_git(fail_on=2)
    r1 = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, capture_output=True)
    r2 = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, capture_output=True)
    assert r1.returncode == 0 and r1.stdout.startswith(b"git version")
    assert r2.returncode == 128 and r2.stdout == b""
    assert [c["argv"] for c in fg.calls()] == [["--version"], ["--version"]]
    assert all(c["stdin"] == "" for c in fg.calls())

    fg2 = fake_git(sleep_on=2, sleep_secs=0.6)
    times = []
    for _ in range(3):
        t0 = time.monotonic()
        subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, capture_output=True)
        times.append(time.monotonic() - t0)
    assert times[1] >= 0.6
    assert times[0] < 0.6 + times[1] and len(fg2.calls()) == 3
    assert max(times[0], times[2]) < times[1]


def test_fake_git_writes_noise_and_replaces_stdout(git_env, fake_git):
    fake_git(noise=True, replace_stdout={2: b"/x\n"})
    r1 = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, capture_output=True)
    assert b"FAKE-GIT-NOISE-OUT" in r1.stdout and b"FAKE-GIT-NOISE-ERR" in r1.stderr
    r2 = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, capture_output=True)
    assert r2.stdout.endswith(b"/x\n") and b"git version" not in r2.stdout


def test_run_gate_returns_rc_stdout_stderr(gate_tree, run_gate, tmp_path):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")),
                               {"tests/test_a.py": "def test_a(): pass\n"})
    rc, out, err = run_gate([spec_dir, "--completion-gate", "--project-root", root])
    assert isinstance(rc, int) and isinstance(out, str) and isinstance(err, str)
    assert rc == 0 and "Completion gate" in out

    log = tmp_path / "out.log"
    log.write_text("EARLIER\n", encoding="utf-8")
    rc, out, _ = run_gate([spec_dir, "--completion-gate", "--project-root", root],
                          stdout_path=log, append=True)
    assert out.startswith("EARLIER\n") and "Completion gate" in out
    rc, out, _ = run_gate([spec_dir, "--completion-gate", "--project-root", root],
                          stdout_path=log)
    assert not out.startswith("EARLIER")


# ===========================================================================
# T2 — C1 config inspection (arch_config.py)
# ===========================================================================

KNOWN = list(vs.LANGUAGE_PROFILES)


def _cfg_tree(tmp_path) -> tuple:
    root = tmp_path / "proj"
    spec_dir = root / "specs" / "feat"
    spec_dir.mkdir(parents=True)
    return root, spec_dir, arch_config.config_path(root)


def _write_raw(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")


_CFG_ROWS = {
    "absent": None,
    "malformed": "{not json",
    "not_object": "[1, 2]",
    "no_schema": json.dumps({"language": "python"}),
    "schema_2": json.dumps({"schemaVersion": 2, "language": "python"}),
    "schema_true": json.dumps({"schemaVersion": True, "language": "python"}),
    "no_language": json.dumps({"schemaVersion": 1}),
    "unknown_language": json.dumps({"schemaVersion": 1, "language": "cobol"}),
    "not_utf8": b'{"schemaVersion": 1, "language": "\xff"}',
    "usable": json.dumps({"schemaVersion": 1, "language": "java"}),
    "usable_bad_posture": json.dumps({"schemaVersion": 1, "language": "python", "posture": 3}),
    "deep_nesting": "[" * 200000,
    "directory": "DIR",
    "deleted": "DELETED",
}


def _resolve_source(spec_dir: Path):
    try:
        return arch_config.resolve_language(
            spec_dir, explicit=None, detector=lambda s, p: "generic",
            known_languages=KNOWN)[1]
    except Exception:
        return "raised"


def _write_refused(root: Path, cfg: Path) -> bool:
    before = cfg.read_bytes() if cfg.is_file() else None
    try:
        arch_config.write_arch_config(root, "python", KNOWN)
    except Exception:
        return True
    finally:
        if before is not None and cfg.is_file():
            cfg.write_bytes(before)
    return False


@pytest.mark.parametrize("row", list(_CFG_ROWS))
def test_inspect_config_agrees_with_resolve_and_write(tmp_path, row):
    root, spec_dir, cfg = _cfg_tree(tmp_path)
    data = _CFG_ROWS[row]
    if row == "directory":
        cfg.mkdir(parents=True)
        path = cfg
    elif row == "deleted":
        _write_raw(cfg, json.dumps({"schemaVersion": 1, "language": "python"}))
        path = arch_config.find_config_upwards(spec_dir)
        cfg.unlink()
    elif data is None:
        path = arch_config.find_config_upwards(spec_dir)
    else:
        _write_raw(cfg, data)
        path = arch_config.find_config_upwards(spec_dir)

    ins = arch_config.inspect_config(path, KNOWN)  # never raises
    source = _resolve_source(spec_dir)
    assert (ins.state == "usable") == (source == "config"), (row, ins, source)
    refused = _write_refused(root, cfg) if row not in ("directory",) else True
    if row == "directory":
        with pytest.raises(Exception):
            arch_config.write_arch_config(root, "python", KNOWN)
    assert ins.rewritable == (not refused), (row, ins)
    if ins.state == "unusable":
        assert ins.reason
    else:
        assert ins.reason is None
    assert (ins.language is not None) == (ins.state == "usable")

    expected = {
        "malformed": "malformed JSON", "not_object": "not a JSON object",
        "no_schema": "no schemaVersion", "schema_2": "unknown schemaVersion 2",
        "no_language": "no language", "unknown_language": "unknown language 'cobol'",
        "not_utf8": "unreadable", "deep_nesting": "malformed JSON",
        "directory": "unreadable", "deleted": "unreadable",
    }
    if row in expected:
        assert ins.state == "unusable" and ins.reason == expected[row]
    if row in ("not_utf8", "deep_nesting"):
        assert source == "raised" and ins.rewritable is False
    if row == "deleted":
        assert ins.rewritable is True
    if row == "usable_bad_posture":
        assert ins.state == "usable" and ins.rewritable is False


def test_inspect_config_none_is_absent_and_rewritable():
    ins = arch_config.inspect_config(None, KNOWN)
    assert ins.state == "absent" and ins.path is None and ins.rewritable is True
    assert ins.reason is None and ins.language is None


def _nested_layouts(tmp_path):
    a = tmp_path / "a"
    spec_a = a / "specs" / "feat"
    spec_a.mkdir(parents=True)
    arch_config.write_arch_config(a, "python", KNOWN)
    b = tmp_path / "b"
    spec_b = b / "pkg" / "specs" / "feat"
    spec_b.mkdir(parents=True)
    arch_config.write_arch_config(b, "java", KNOWN)
    return [spec_a, spec_b]


def test_find_config_upwards_returns_the_file_read_arch_config_reads(tmp_path):
    for spec_dir in _nested_layouts(tmp_path):
        path = arch_config.find_config_upwards(spec_dir)
        assert path is not None
        assert json.loads(path.read_text(encoding="utf-8")) == arch_config.read_arch_config(spec_dir)


def test_private_find_config_upwards_unchanged(tmp_path, monkeypatch):
    assert arch_config._find_config_upwards is not arch_config.find_config_upwards
    for spec_dir in _nested_layouts(tmp_path):
        assert arch_config._find_config_upwards(spec_dir) == arch_config.find_config_upwards(spec_dir)

    def boom(self, *a, **k):
        raise RuntimeError("symlink loop")
    monkeypatch.setattr(Path, "resolve", boom)
    with pytest.raises(RuntimeError):
        arch_config._find_config_upwards(tmp_path)


@pytest.mark.parametrize("attr,exc", [("resolve", RuntimeError("loop")),
                                      ("is_file", PermissionError("denied"))])
def test_find_config_upwards_returns_none_on_oserror_or_runtimeerror(tmp_path, monkeypatch, attr, exc):
    spec_dir = tmp_path / "specs" / "feat"
    spec_dir.mkdir(parents=True)

    def boom(self, *a, **k):
        raise exc
    monkeypatch.setattr(Path, attr, boom)
    assert arch_config.find_config_upwards(spec_dir) is None
    with pytest.raises(type(exc)):
        arch_config._find_config_upwards(spec_dir)


def test_find_config_upwards_stops_at_max_walk_up(tmp_path):
    spec_dir = tmp_path
    for i in range(arch_config._MAX_WALK_UP):
        spec_dir = spec_dir / f"l{i}"
    spec_dir.mkdir(parents=True)
    # tmp_path is spec_dir's _MAX_WALK_UP-th ancestor: one past the bound.
    arch_config.write_arch_config(tmp_path, "python", KNOWN)
    assert arch_config.find_config_upwards(spec_dir) is None
    arch_config.write_arch_config(tmp_path / "l0", "python", KNOWN)
    assert arch_config.find_config_upwards(spec_dir) == arch_config.config_path(tmp_path / "l0")


# ===========================================================================
# T3 — C2 static walk: prune, candidates, safe reads
# ===========================================================================

import signal  # noqa: E402
import stat  # noqa: E402

posix_only = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo (POSIX)")
not_root = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                              reason="permission bits do not bind root")


def _plant(root: Path, files: dict) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _prepared(root: Path, language: str = "python"):
    s = vs.ExistenceSearch(root, language)
    s.prepare()
    return s


class _alarm:
    """Fail instead of hanging when a read would block (SIGALRM, POSIX)."""

    def __init__(self, secs: int = 10):
        self.secs = secs

    def __enter__(self):
        def on_alarm(signum, frame):
            raise TimeoutError("blocked: the search tried to read a FIFO")
        self.prev = signal.signal(signal.SIGALRM, on_alarm)
        signal.alarm(self.secs)

    def __exit__(self, *exc):
        signal.alarm(0)
        signal.signal(signal.SIGALRM, self.prev)
        return False


def _count_scandir(monkeypatch, on_exit=None) -> list:
    listed: list = []
    real = os.scandir

    class _Listing:
        def __init__(self, path):
            self.path = os.fspath(path)
            self.inner = real(path)

        def __enter__(self):
            return self.inner.__enter__()

        def __exit__(self, *exc):
            r = self.inner.__exit__(*exc)
            if on_exit:
                on_exit(self.path)
            return r

        def __iter__(self):
            return iter(self.inner)

    def wrapper(path="."):
        listed.append(os.fspath(path))
        return _Listing(path)

    monkeypatch.setattr(os, "scandir", wrapper)
    return listed


def _count_open(monkeypatch) -> list:
    opened: list = []
    real = os.open

    def wrapper(path, flags, *a, **k):
        opened.append(os.fspath(path))
        return real(path, flags, *a, **k)

    monkeypatch.setattr(os, "open", wrapper)
    return opened


@pytest.mark.parametrize("skipped", [".venv", "venv", "backend/.venv", "node_modules", ".git"])
def test_prepare_prunes_static_skip_names_below_root(tmp_path, no_ambient_git, skipped):
    if skipped == ".git":
        no_ambient_git(tmp_path)
    _plant(tmp_path, {
        f"{skipped}/pkg/tests/test_b.py": "def test_only_skipped(): pass\n",
        "tests/test_a.py": "def test_real(): pass\n",
    })
    s = _prepared(tmp_path)
    assert s.exists("test_real")
    assert not s.exists("test_only_skipped")


def test_prepare_prunes_directory_holding_pyvenv_cfg(tmp_path, monkeypatch):
    _plant(tmp_path, {
        "env/pyvenv.cfg": "home = /usr\n",
        "env/lib/tests/test_e.py": "def test_in_env(): pass\n",
        ".tox/py312/pyvenv.cfg": "home = /usr\n",
        ".tox/py312/tests/test_t.py": "def test_in_tox(): pass\n",
        "tests/test_a.py": "def test_real(): pass\n",
    })
    listed = _count_scandir(monkeypatch)
    s = _prepared(tmp_path)
    assert s.exists("test_real")
    assert not s.exists("test_in_env") and not s.exists("test_in_tox")
    for marker_dir in (tmp_path / "env", tmp_path / ".tox" / "py312"):
        assert listed.count(str(marker_dir)) == 1
    assert not any(p.startswith(str(tmp_path / "env") + os.sep) for p in listed)


@pytest.mark.parametrize("kind", ["named_venv", "holds_pyvenv_cfg"])
def test_search_root_is_never_pruned(tmp_path, kind):
    root = tmp_path / ("venv" if kind == "named_venv" else "plain")
    _plant(root, {"test_x.py": "def test_inside(): pass\n", "pyvenv.cfg": "home = /usr\n"})
    assert _prepared(root).exists("test_inside")


def _rglob_files(root: Path, globs) -> set:
    found = set()
    for g in globs:
        kw = {"case_sensitive": True} if sys.version_info >= (3, 12) else {}
        found |= {p for p in root.rglob(g.replace("**/", "", 1), **kw) if p.is_file()}
    return found


@pytest.mark.parametrize("language", ["python", "java"])
def test_candidates_match_rglob_for_each_glob_family(tmp_path, language):
    _plant(tmp_path, {
        "test_root.py": "", "a/test_one.py": "", "a/b/two_test.py": "",
        ".hidden/test_h.py": "", "pkg/test_dir.py/test_inner.py": "",
        "Test_cap.py": "", "x/helper.py": "",
        "FooTest.java": "", "a/BarTests.java": "", ".hidden/BazTest.java": "",
        "a/QuxTEST.java": "", "a/test_x.java": "",
    })
    s = _prepared(tmp_path, language)
    expected = _rglob_files(tmp_path, vs.LANGUAGE_PROFILES[language]["test_file_globs"])
    assert set(s.candidates) == expected
    assert tmp_path / "pkg" / "test_dir.py" not in s.candidates
    assert tmp_path / "Test_cap.py" not in s.candidates
    assert tmp_path / "a" / "QuxTEST.java" not in s.candidates


def test_exists_uses_todays_needle_per_language(tmp_path):
    _plant(tmp_path, {
        "tests/test_p.py": "def test_alpha_beta():\n    pass\n",
        "src/FooTest.java": "class FooTest {\n  void testGamma () {}\n}\n",
    })
    py = _prepared(tmp_path, "python")
    assert py.exists("test_alpha_beta")
    assert not py.exists("test_alpha")  # near-miss prefix
    java = _prepared(tmp_path, "java")
    assert java.exists("testGamma")
    assert not java.exists("testGam")


def test_exists_before_prepare_raises_runtime_error(tmp_path):
    with pytest.raises(RuntimeError):
        vs.ExistenceSearch(tmp_path, "python").exists("test_x")


def test_prepare_twice_returns_empty_and_does_nothing(tmp_path, monkeypatch):
    _plant(tmp_path, {"tests/test_a.py": "def test_real(): pass\n"})
    s = vs.ExistenceSearch(tmp_path, "python")
    s.prepare()
    listed = _count_scandir(monkeypatch)
    assert s.prepare() == []
    assert listed == []


def test_each_directory_listed_and_candidate_opened_at_most_once(tmp_path, monkeypatch):
    _plant(tmp_path, {
        "tests/test_a.py": "def test_a(): pass\n",
        "tests/sub/test_b.py": "def test_b(): pass\n",
        "other/test_c.py": "def test_c(): pass\n",
    })
    listed = _count_scandir(monkeypatch)
    opened = _count_open(monkeypatch)
    s = _prepared(tmp_path)
    for name in ("test_a", "test_b", "test_c", "test_missing", "test_a", "test_missing"):
        s.exists(name)
    assert len(listed) == len(set(listed))
    assert len(opened) == len(set(opened)) == 3


def test_pruned_trees_never_listed_on_wide_fixture(tmp_path, monkeypatch):
    for top in (".venv", "node_modules"):
        for i in range(1000):
            (tmp_path / top / f"d{i}").mkdir(parents=True)
    _plant(tmp_path, {"tests/test_a.py": "def test_real(): pass\n"})
    listed = _count_scandir(monkeypatch)
    s = _prepared(tmp_path)
    assert s.exists("test_real")
    # unpruned directories: the root and tests/
    assert sorted(listed) == sorted([str(tmp_path), str(tmp_path / "tests")])


def test_directory_symlink_not_followed(tmp_path):
    _plant(tmp_path, {"outside/tests/test_o.py": "def test_linked(): pass\n"})
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(tmp_path / "outside", target_is_directory=True)
    assert not _prepared(root).exists("test_linked")


def test_file_symlink_to_regular_file_is_candidate(tmp_path):
    _plant(tmp_path, {"elsewhere/real.py": "def test_via_link(): pass\n"})
    root = tmp_path / "root"
    root.mkdir()
    (root / "test_link.py").symlink_to(tmp_path / "elsewhere" / "real.py")
    assert _prepared(root).exists("test_via_link")


@posix_only
def test_file_symlink_to_fifo_not_opened(tmp_path):
    os.mkfifo(tmp_path / "pipe")
    root = tmp_path / "root"
    _plant(root, {"tests/test_z.py": "def test_after(): pass\n"})
    (root / "test_fifo_link.py").symlink_to(tmp_path / "pipe")
    with _alarm():
        s = _prepared(root)
        assert s.exists("test_after")
        assert not s.exists("test_nothing")


@posix_only
def test_fifo_candidate_never_opened(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    os.mkfifo(tmp_path / "tests" / "test_fifo.py")
    _plant(tmp_path, {"tests/test_z.py": "def test_after(): pass\n"})
    with _alarm():
        s = _prepared(tmp_path)
        assert s.exists("test_after") and not s.exists("test_nothing")


@posix_only
def test_entry_swapped_for_fifo_after_listing_never_blocks(tmp_path, monkeypatch):
    _plant(tmp_path, {"tests/test_swap.py": "def test_swapped(): pass\n"})
    target = tmp_path / "tests" / "test_swap.py"

    def swap(path):
        if path == str(tmp_path / "tests") and target.is_file():
            target.unlink()
            os.mkfifo(target)

    _count_scandir(monkeypatch, on_exit=swap)
    with _alarm():
        s = _prepared(tmp_path)
        assert stat.S_ISFIFO(os.stat(target).st_mode)
        assert not s.exists("test_swapped")


@not_root
def test_unlistable_directory_and_unreadable_file_skipped_silently(tmp_path, capfd):
    _plant(tmp_path, {
        "a_locked/test_l.py": "def test_locked(): pass\n",
        "b/test_0.py": "def test_unreadable(): pass\n",
        "b/test_1.py": "def test_readable(): pass\n",
    })
    (tmp_path / "a_locked").chmod(0)
    (tmp_path / "b" / "test_0.py").chmod(0)
    try:
        s = _prepared(tmp_path)
        assert not s.exists("test_locked")
        assert not s.exists("test_unreadable")
        assert s.exists("test_readable")
    finally:
        (tmp_path / "a_locked").chmod(0o755)
        (tmp_path / "b" / "test_0.py").chmod(0o644)
    out, err = capfd.readouterr()
    assert out == "" and err == ""


def test_probe_is_not_a_work_tree_without_git_entry(tmp_path, no_ambient_git, git_env, fake_git):
    no_ambient_git(tmp_path)
    fg = fake_git()
    s = vs.ExistenceSearch(tmp_path, "python")
    assert s.probe().state == "not-a-work-tree"
    assert fg.calls() == []


# ===========================================================================
# T4 — C2 git probe, git runner and search header lines
# ===========================================================================

O5_BASE = ("Not searched:    virtual environments (.venv/, venv/, any directory "
           "holding pyvenv.cfg), node_modules/, .git/")
O5_END = '. A test defined only in a directory not searched is reported "Not found".'


@needs_git
def test_probe_applied_in_git_work_tree(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    fg = fake_git()
    s = vs.ExistenceSearch(repo, "python")
    st = s.probe()
    assert st.state == "applied"
    assert Path(st.toplevel).resolve() == repo.resolve()
    assert s.probe() is st
    assert len(fg.calls()) <= 2


@needs_git
def test_probe_finds_git_entry_several_levels_above_root(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    root = repo / "a" / "b" / "c"
    root.mkdir(parents=True)
    fake_git()
    st = vs.ExistenceSearch(root, "python").probe()
    assert st.state == "applied"
    assert Path(st.toplevel).resolve() == repo.resolve()


@needs_git
@pytest.mark.parametrize("tracked", [False, True])
def test_probe_root_ignored_judged_without_index(tmp_path, git_env, fake_git, tracked):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "models/\n", "models/test_m.py": "def test_m(): pass\n"})
    if tracked:
        real_git(repo, "add", "-f", "models/test_m.py")
        real_git(repo, "commit", "-q", "-m", "tracked")
    fg = fake_git()
    st = vs.ExistenceSearch(repo / "models", "python").probe()
    assert st.state == "root-ignored" and st.reason
    root_call = [c for c in fg.calls() if "check-ignore" in c["argv"]][0]
    assert "--no-index" in root_call["argv"]


@needs_git
def test_probe_undeterminable_when_git_missing(tmp_path, git_env, monkeypatch):
    repo = init_repo(tmp_path / "repo")
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    st = vs.ExistenceSearch(repo, "python").probe()
    assert st.state == "undeterminable" and "not found" in st.reason


@needs_git
def test_probe_undeterminable_on_exit_128(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    fake_git(fail_on=1)
    st = vs.ExistenceSearch(repo, "python").probe()
    assert st.state == "undeterminable" and "128" in st.reason


@needs_git
def test_probe_undeterminable_on_timeout_reason_from_constant(tmp_path, git_env, fake_git, monkeypatch):
    repo = init_repo(tmp_path / "repo")
    fake_git(sleep_on=1, sleep_secs=1.0)
    monkeypatch.setattr(vs, "_GIT_TIMEOUT_SECS", 0.3)
    st = vs.ExistenceSearch(repo, "python").probe()
    assert st.state == "undeterminable"
    assert st.reason == vs._git_timeout_reason()
    assert str(vs._GIT_TIMEOUT_SECS) in st.reason


@needs_git
@pytest.mark.parametrize("row", ["one_line", "toplevel_not_dir", "root_check_ignore_exit_2"])
def test_probe_undeterminable_on_malformed_git_output(tmp_path, git_env, fake_git, row):
    repo = init_repo(tmp_path / "repo")
    root = repo / "sub"
    root.mkdir()
    if row == "one_line":
        fake_git(replace_stdout={1: os.fsencode(str(repo)) + b"\n"})
    elif row == "toplevel_not_dir":
        fake_git(replace_stdout={1: b"/nonexistent/xyz\nsub/\n"})
    else:
        fake_git(fail_on=2, fail_code=2)
    st = vs.ExistenceSearch(root, "python").probe()
    assert st.state == "undeterminable" and st.reason


@needs_git
def test_probe_git_file_entry_linked_worktree_applied(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo", commit=True)
    real_git(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    assert (tmp_path / "wt" / ".git").is_file()
    fake_git()
    st = vs.ExistenceSearch(tmp_path / "wt", "python").probe()
    assert st.state == "applied"
    assert Path(st.toplevel).resolve() == (tmp_path / "wt").resolve()


@needs_git
def test_probe_git_file_naming_missing_dir_undeterminable(tmp_path, git_env, fake_git, no_ambient_git):
    no_ambient_git(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    (root / ".git").write_text("gitdir: /nonexistent/gitdir\n", encoding="utf-8")
    fake_git()
    st = vs.ExistenceSearch(root, "python").probe()
    assert st.state == "undeterminable" and "128" in st.reason


@needs_git
def test_git_calls_scrub_env_and_disable_locks_and_fsmonitor(tmp_path, git_env, fake_git, monkeypatch):
    repo = init_repo(tmp_path / "repo")
    (repo / "sub").mkdir()
    fg = fake_git()
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "bogus-git-dir"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "bogus-index"))
    st = vs.ExistenceSearch(repo / "sub", "python").probe()
    assert st.state == "applied"
    calls = fg.calls()
    assert len(calls) == 2
    for c in calls:
        assert c["env"]["GIT_DIR"] is None and c["env"]["GIT_INDEX_FILE"] is None
        assert c["env"]["GIT_OPTIONAL_LOCKS"] == "0"
        assert "core.fsmonitor=false" in c["argv"]


@needs_git
def test_inherited_literal_pathspecs_does_not_break_probe(tmp_path, git_env, fake_git, monkeypatch):
    repo = init_repo(tmp_path / "repo")
    (repo / "sub").mkdir()
    fg = fake_git()
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", "1")
    assert vs.ExistenceSearch(repo / "sub", "python").probe().state == "applied"
    assert all(c["env"]["GIT_LITERAL_PATHSPECS"] is None for c in fg.calls())


@needs_git
def test_git_noise_reaches_neither_stdout_nor_stderr(tmp_path, git_env, fake_git, capfd):
    repo = init_repo(tmp_path / "repo")
    fake_git(noise=True)
    s = vs.ExistenceSearch(repo, "python")
    s.probe()
    s.prepare()
    out, err = capfd.readouterr()
    assert "FAKE-GIT-NOISE" not in out and "FAKE-GIT-NOISE" not in err


_HEADER_STATES = {
    "applied": (vs.GitIgnoreStatus("applied", toplevel=Path("/r")), O5_BASE + ", git-ignored directories" + O5_END),
    "not-a-work-tree": (vs.GitIgnoreStatus("not-a-work-tree"), O5_BASE + O5_END),
    "undeterminable": (vs.GitIgnoreStatus("undeterminable", reason="git not found on PATH"), None),
    "root-ignored": (vs.GitIgnoreStatus("root-ignored", reason="x", toplevel=Path("/r")),
                     O5_BASE + ". Git-ignored directories were not skipped because the "
                     "search root is itself git-ignored" + O5_END),
}


@pytest.mark.parametrize("state", list(_HEADER_STATES))
def test_header_lines_for_each_git_status(tmp_path, state):
    status, o5 = _HEADER_STATES[state]
    if o5 is None:
        o5 = (O5_BASE + ". Git-ignored directories were not skipped because their ignore "
              "rules could not be determined (git not found on PATH); make git runnable "
              f"for {tmp_path} and re-run to skip them" + O5_END)
    lines = {}
    for lang in ("python", "java"):
        s = vs.ExistenceSearch(tmp_path, lang)
        s.status = status
        lines[lang] = s.header_lines()
    assert lines["python"] == lines["java"] == [f"Search root:     {tmp_path}", o5]


def test_header_lines_keep_long_search_root_intact(tmp_path):
    root = tmp_path
    while len(str(root)) < 300:
        root = root / ("d" * 40)
    root.mkdir(parents=True)
    s = vs.ExistenceSearch(root, "python")
    s.status = vs.GitIgnoreStatus("not-a-work-tree")
    assert s.header_lines()[0] == f"Search root:     {root}"


def test_header_lines_print_root_with_newline_as_one_line(tmp_path):
    root = tmp_path / "bad\nname\x1b[31m"
    root.mkdir()
    s = vs.ExistenceSearch(root, "python")
    s.status = vs.GitIgnoreStatus("undeterminable", reason="r\nx")
    for line in s.header_lines():
        assert "\n" not in line and "\x1b" not in line


# ===========================================================================
# T5 — C2 per-depth check-ignore pruning
# ===========================================================================

def _check_ignore_calls(fg) -> list:
    return [c for c in fg.calls() if "check-ignore" in c["argv"] and "--stdin" in c["argv"]]


def _stdin_paths(call) -> list:
    data = FakeGit.stdin_bytes(call)
    return [os.fsdecode(p) for p in data.split(b"\0") if p]


@needs_git
def test_git_ignored_directory_pruned_before_listing(tmp_path, git_env, fake_git, monkeypatch):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "build/\n", "build/tests/test_b.py": "def test_built(): pass\n",
                  "tests/test_a.py": "def test_real(): pass\n"})
    fake_git()
    listed = _count_scandir(monkeypatch)
    s = _prepared(repo)
    assert s.exists("test_real") and not s.exists("test_built")
    assert not any(p.startswith(str(repo / "build")) for p in listed)


@needs_git
def test_ignored_directory_with_tracked_file_is_searched(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "models/\n", "models/test_m.py": "def test_tracked(): pass\n",
                  "models/cache/test_c.py": "def test_cached(): pass\n"})
    real_git(repo, "add", "-f", "models/test_m.py")
    real_git(repo, "commit", "-q", "-m", "tracked")
    fake_git()
    s = _prepared(repo)
    assert s.exists("test_tracked")
    assert not s.exists("test_cached")


@needs_git
def test_git_ignored_file_in_searched_directory_still_found(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "tests/test_ign.py\n", "tests/test_ign.py": "def test_ign(): pass\n"})
    fake_git()
    assert _prepared(repo).exists("test_ign")


@needs_git
def test_stdin_paths_are_dot_prefixed_and_mapped_back(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "gen/\n", "a/gen/test_g.py": "def test_gen(): pass\n",
                  "a/b/test_b.py": "def test_b(): pass\n"})
    fg = fake_git()
    s = _prepared(repo)
    assert s.exists("test_b") and not s.exists("test_gen")
    calls = _check_ignore_calls(fg)
    assert calls
    for c in calls:
        assert all(p.startswith("./") for p in _stdin_paths(c))


@needs_git
def test_colon_named_directories_judged_literally(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "/:(exclude)x/\n",
                  ":(exclude)x/test_e.py": "def test_excluded(): pass\n",
                  ":keep/test_k.py": "def test_kept(): pass\n"})
    fg = fake_git()
    s = _prepared(repo)
    assert s.exists("test_kept") and not s.exists("test_excluded")
    assert s.status.state == "applied"
    assert len(_check_ignore_calls(fg)) >= 1


@needs_git
def test_nested_repository_is_a_boundary(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    sub = init_repo(repo / "sub")
    _plant(sub, {"deep/test_s.py": "def test_sub(): pass\n",
                 ".venv/test_v.py": "def test_sub_venv(): pass\n"})
    fg = fake_git()
    s = vs.ExistenceSearch(repo, "python")
    notes = s.prepare()
    assert notes == []
    assert s.exists("test_sub") and not s.exists("test_sub_venv")
    for c in _check_ignore_calls(fg):
        assert not any(p.startswith("./sub/") for p in _stdin_paths(c))


@needs_git
def test_check_ignore_calls_are_chunked_and_bounded(tmp_path, git_env, fake_git, monkeypatch):
    repo = init_repo(tmp_path / "repo")
    files = {".gitignore": "d0/\nd2/\nd4/\n"}
    for i in range(5):
        files[f"d{i}/test_{i}.py"] = f"def test_d{i}(): pass\n"
    _plant(repo, files)
    monkeypatch.setattr(vs, "_CHECK_IGNORE_CHUNK", 2)
    fg = fake_git()
    s = _prepared(repo)
    for i in range(5):
        assert s.exists(f"test_d{i}") == (i % 2 == 1)
    chunks = len(_check_ignore_calls(fg))
    assert chunks == 3  # ceil(5 / 2) at depth 1; nothing deeper
    assert len(fg.calls()) <= 2 + chunks
    assert all(len(_stdin_paths(c)) <= 2 for c in _check_ignore_calls(fg))


@needs_git
def test_no_check_ignore_call_for_empty_depth(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {"tests/test_a.py": "def test_a(): pass\n"})
    fg = fake_git()
    _prepared(repo)
    assert len(_check_ignore_calls(fg)) == 1  # depth 1 only: tests/ holds files only

    repo2 = init_repo(tmp_path / "repo2")
    _plant(repo2, {".venv/x.py": "", "node_modules/y.js": "", "test_r.py": "def test_r(): pass\n"})
    fg2 = fake_git()
    s = _prepared(repo2)
    assert s.exists("test_r")
    assert _check_ignore_calls(fg2) == []


@needs_git
def test_mid_walk_git_failure_keeps_earlier_prunes_and_stops_git(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {
        ".gitignore": "a/\ngen/\n",
        "a/test_a.py": "def test_in_a(): pass\n",
        "b/test_b.py": "def test_in_b(): pass\n",
        "b/c/test_c.py": "def test_in_c(): pass\n",
        "b/c/gen/test_g.py": "def test_in_gen(): pass\n",
        "b/c/.venv/test_v.py": "def test_in_venv(): pass\n",
    })
    fg = fake_git(fail_on=3)
    s = vs.ExistenceSearch(repo, "python")
    notes = s.prepare()
    assert len(notes) == 1 and notes[0].startswith(
        "Note: git-ignore rules could not be determined part-way through the search (")
    assert notes[0].endswith(
        "); directories not yet checked were searched without git-ignore skipping.")
    assert not s.exists("test_in_a")
    assert s.exists("test_in_gen")
    assert not s.exists("test_in_venv")
    assert s.exists("test_in_b") and s.exists("test_in_c")
    assert len(fg.calls()) == 3


@needs_git
@pytest.mark.parametrize("row", ["unknown_path", "no_trailing_nul", "empty_exit_1"])
def test_malformed_check_ignore_output_stops_git_use(tmp_path, git_env, fake_git, row):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {"a/b/test_b.py": "def test_b(): pass\n"})
    if row == "unknown_path":
        fg = fake_git(replace_stdout={2: b"./never-sent\0"})
    elif row == "no_trailing_nul":
        fg = fake_git(replace_stdout={2: b"./a"})
    else:
        fg = fake_git()  # nothing ignored: real git answers exit 1, empty output
    s = vs.ExistenceSearch(repo, "python")
    notes = s.prepare()
    if row == "empty_exit_1":
        assert notes == []
        assert len(_check_ignore_calls(fg)) == 2  # git use continued at depth 2
    else:
        assert len(notes) == 1 and "unexpected output" in notes[0]
        assert len(_check_ignore_calls(fg)) == 1
    assert s.exists("test_b")


@needs_git
def test_non_utf8_directory_name_handled(tmp_path, git_env, fake_git, capfd):
    repo = init_repo(tmp_path / "repo")
    try:
        bad = os.path.join(os.fsencode(str(repo)), b"d\xff")
        os.mkdir(bad)
    except OSError as exc:
        pytest.skip(f"filesystem refuses a non-UTF-8 name: {exc}")
    with open(os.path.join(bad, b"test_n.py"), "wb") as fh:
        fh.write(b"def test_non_utf8(): pass\n")
    fake_git()
    s = vs.ExistenceSearch(repo, "python")
    s.prepare()
    assert s.exists("test_non_utf8")
    _out, err = capfd.readouterr()
    assert "Traceback" not in err


def _snapshot(root: Path) -> dict:
    snap = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            content = None
            if stat.S_ISREG(st.st_mode):
                with open(p, "rb") as fh:
                    content = fh.read()
            snap[p] = (st.st_size, st.st_mode, content)
    return snap


@needs_git
def test_search_leaves_repository_byte_identical(tmp_path, git_env, fake_git):
    repo = init_repo(tmp_path / "repo")
    _plant(repo, {".gitignore": "build/\n", "build/x/test_b.py": "def test_b(): pass\n",
                  "tests/test_a.py": "def test_a(): pass\n"})
    real_git(repo, "add", "-A")
    real_git(repo, "commit", "-q", "-m", "c")
    before = _snapshot(repo)
    fake_git()
    s = _prepared(repo)
    assert s.status.state == "applied"
    s.exists("test_a")
    assert _snapshot(repo) == before


# ===========================================================================
# T6 — route the gate's lookups through ExistenceSearch
# ===========================================================================

R5_EXISTS = "R5: test function exists"


class _Recorder(vs.ValidationResult):
    """A result that logs each add() into a shared event list."""

    def __init__(self, events: list):
        super().__init__()
        self.events = events

    def add(self, name, passed, detail="", warn_only=False):
        self.events.append(("add", name))
        super().add(name, passed, detail, warn_only)


class _CountingSearch(vs.ExistenceSearch):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.prepare_calls = 0
        self.exists_calls: list = []

    def prepare(self):
        self.prepare_calls += 1
        return super().prepare()

    def exists(self, name):
        self.exists_calls.append(name)
        return super().exists(name)


def _gate(spec_dir, root, language="python", **kw):
    return vs.validate_completion_gate(spec_dir, root, language, **kw)


def _not_found_detail(root) -> str:
    return (f'Not found under {root} (see the "Not searched:" line). Next: write the '
            "test; if it was renamed, update the task's **Tests:** field; if it lives "
            "in a directory not searched, re-run with --project-root naming that directory.")


def test_gate_routes_lookups_through_one_existence_search(gate_tree, no_ambient_git, tmp_path):
    no_ambient_git(tmp_path)
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a", "test_b"), _code_task("T2", "test_a")),
                               {"tests/test_a.py": "def test_a(): pass\n"})
    search = _CountingSearch(root, "python")
    res = _gate(spec_dir, root, search=search)
    assert search.prepare_calls == 1
    assert search.exists_calls == ["test_a", "test_b", "test_a"]
    lines = [n for n, _s, _d in res.checks if n.startswith(R5_EXISTS)]
    assert lines == [f"{R5_EXISTS} — T1/test_a", f"{R5_EXISTS} — T1/test_b", f"{R5_EXISTS} — T2/test_a"]


def test_gate_emits_search_header_then_blank_before_first_check(gate_tree, no_ambient_git, tmp_path):
    no_ambient_git(tmp_path)
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")), {"tests/test_a.py": "def test_a(): pass\n"})
    events: list = []
    _gate(spec_dir, root, result=_Recorder(events), emit=lambda line: events.append(("emit", line)))
    emitted = [e for e in events[:3]]
    assert emitted[0] == ("emit", f"Search root:     {root}")
    assert emitted[1][0] == "emit" and emitted[1][1].startswith("Not searched:")
    assert emitted[2] == ("emit", "")
    assert events[3][0] == "add"
    assert [e for e in events if e[0] == "emit"] == emitted


def test_not_found_detail_names_root_and_not_searched_line(gate_tree):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_missing")))
    sev, detail = _check(_gate(spec_dir, root), "T1/test_missing")
    assert sev == "WARN" and detail == _not_found_detail(root)


def test_search_runs_for_names_quoted_in_override_reason(gate_tree, no_ambient_git, tmp_path):
    no_ambient_git(tmp_path)
    task = _task("T1", files="  - Create: `src/x.py`", tests="- **Tests:** none — covered by `test_x`")
    root, spec_dir = gate_tree(_doc(task))
    emitted: list = []
    res = _gate(spec_dir, root, emit=emitted.append)
    # Set 4 R18 / AD14: an override declares no tests, so a name quoted only in
    # its reason is never looked up: no search runs and no O6 line is added.
    assert not any(line.startswith("Search root:") for line in emitted)
    assert _check(res, f"{R5_EXISTS} — T1/test_x") is None


@needs_git
@pytest.mark.parametrize("variant", ["no_tasks_md", "no_names"])
def test_no_search_without_tasks_or_extracted_names(gate_tree, git_env, fake_git, variant):
    tasks = None if variant == "no_tasks_md" else _doc(_task("T1", files="  - Modify: `docs/x.md`"))
    root, spec_dir = gate_tree(tasks)
    init_repo(root)
    fg = fake_git()
    emitted: list = []
    _gate(spec_dir, root, emit=emitted.append)
    assert emitted == [""]
    assert fg.calls() == []


def _cli(run_gate, spec_dir, root, *extra):
    return run_gate([spec_dir, "--completion-gate", "--project-root", root, *extra])


def _line(out: str, needle: str) -> Optional[str]:
    return next((ln for ln in out.splitlines() if needle in ln), None)


R1_FILES = {"tests/test_a.py": "def test_real(): pass\n"}
R1_TASKS = _doc(_code_task("T1", "test_real", "test_only_in_venv"))


def test_cli_venv_only_test_warns_not_found(gate_tree, run_gate):
    root, spec_dir = gate_tree(R1_TASKS, {
        **R1_FILES,
        ".venv/lib/python3.12/site-packages/pkg/tests/test_b.py": "def test_only_in_venv(): pass\n"})
    rc, out, _err = _cli(run_gate, spec_dir, root)
    assert rc == 0
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    miss = _line(out, "T1/test_only_in_venv")
    assert miss.startswith("  [WARN]")
    assert f"Not found under {root}" in miss and '"Not searched:"' in miss


@pytest.mark.parametrize("where", ["venv", "backend/.venv", ".git", "frontend/node_modules"])
@pytest.mark.parametrize("strict", [False, True])
def test_cli_skipped_dir_variants_warn_and_strict_fail(gate_tree, run_gate, where, strict):
    root, spec_dir = gate_tree(R1_TASKS, {**R1_FILES, f"{where}/pkg/test_b.py": "def test_only_in_venv(): pass\n"})
    rc, out, _err = _cli(run_gate, spec_dir, root, *(["--strict-r5"] if strict else []))
    miss = _line(out, "T1/test_only_in_venv")
    if strict:
        assert rc == 1 and miss.startswith("  [FAIL]")
    else:
        assert rc == 0 and miss.startswith("  [WARN]") and "Not found" in miss


@needs_git
def test_cli_gitignored_dir_at_root_not_found(gate_tree, run_gate, git_env):
    root, spec_dir = gate_tree(R1_TASKS, {**R1_FILES, ".gitignore": "models/\n",
                                          "models/test_m.py": "def test_only_in_venv(): pass\n"})
    init_repo(root)
    rc, out, _err = _cli(run_gate, spec_dir, root)
    assert rc == 0
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    assert _line(out, "T1/test_only_in_venv").startswith("  [WARN]")


def test_cli_outside_work_tree_completes(gate_tree, run_gate, no_ambient_git, tmp_path):
    no_ambient_git(tmp_path)
    root, spec_dir = gate_tree(R1_TASKS, R1_FILES)
    rc, out, err = _cli(run_gate, spec_dir, root)
    assert rc == 0 and "Traceback" not in err
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    assert _line(out, "T1/test_only_in_venv").startswith("  [WARN]")


@needs_git
def test_cli_undeterminable_git_completes(gate_tree, run_gate, git_env, tmp_path_factory):
    root, spec_dir = gate_tree(R1_TASKS, R1_FILES)
    init_repo(root)
    empty = tmp_path_factory.mktemp("no-git-bin")
    rc, out, err = run_gate([spec_dir, "--completion-gate", "--project-root", root],
                            env={**git_env, "PATH": str(empty)})
    assert rc == 0 and "Traceback" not in err
    assert _line(out, "T1/test_real").startswith("  [PASS]")


def test_cli_pyvenv_cfg_dirs_not_found(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_real", "test_in_env", "test_in_tox")), {
        **R1_FILES, "env/pyvenv.cfg": "home = /usr\n", "env/lib/test_e.py": "def test_in_env(): pass\n",
        ".tox/py312/pyvenv.cfg": "home = /usr\n", ".tox/py312/t/test_t.py": "def test_in_tox(): pass\n"})
    rc, out, _err = _cli(run_gate, spec_dir, root)
    assert rc == 0
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    assert _line(out, "T1/test_in_env").startswith("  [WARN]")
    assert _line(out, "T1/test_in_tox").startswith("  [WARN]")


@posix_only
def test_cli_fifo_in_tests_dir_does_not_block(gate_tree, run_gate):
    root, spec_dir = gate_tree(R1_TASKS, R1_FILES)
    rc0, out0, _ = _cli(run_gate, spec_dir, root)
    os.mkfifo(root / "tests" / "test_pipe.py")
    rc, out, err = _cli(run_gate, spec_dir, root)
    assert rc == rc0 and err.strip() == "" or "Error" not in err
    assert _line(out, "T1/test_real").startswith("  [PASS]")


@posix_only
@not_root
def test_cli_fifo_and_unlistable_dir_under_venv_ignored(gate_tree, run_gate):
    root, spec_dir = gate_tree(R1_TASKS, R1_FILES)
    rc0, _out0, _ = _cli(run_gate, spec_dir, root)
    (root / ".venv" / "locked").mkdir(parents=True)
    os.mkfifo(root / ".venv" / "test_pipe.py")
    (root / ".venv" / "locked").chmod(0)
    try:
        rc, out, err = _cli(run_gate, spec_dir, root)
    finally:
        (root / ".venv" / "locked").chmod(0o755)
    assert rc == rc0 and "Traceback" not in err
    assert _line(out, "T1/test_real").startswith("  [PASS]")


@not_root
def test_cli_unreadable_test_file_skipped_search_continues(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_twice")), {
        "tests/test_0.py": "def test_twice(): pass\n", "tests/test_1.py": "def test_twice(): pass\n"})
    (root / "tests" / "test_0.py").chmod(0)
    try:
        rc, out, err = _cli(run_gate, spec_dir, root)
    finally:
        (root / "tests" / "test_0.py").chmod(0o644)
    assert rc == 0 and err.strip() == ""
    assert _line(out, "T1/test_twice").startswith("  [PASS]")


_SKIPPED_KIND = set(vs._SKIP_DIR_NAMES)


@needs_git
def test_existence_search_finds_every_tracked_repo_test(git_env):
    import re as _re
    proc = real_git(REPO_ROOT, "ls-files", "-z", "--", "telescoping-sdd", check=False)
    if proc.returncode != 0:
        pytest.skip(f"git ls-files exited {proc.returncode}")
    files = [REPO_ROOT / os.fsdecode(p) for p in proc.stdout.split(b"\0") if p]
    globs = [g[3:] for g in vs.LANGUAGE_PROFILES["python"]["test_file_globs"]]
    import fnmatch as _fn
    files = [f for f in files if any(_fn.fnmatchcase(f.name, g) for g in globs) and f.is_file()]
    assert files

    rel = [f.relative_to(REPO_ROOT) for f in files]
    payload = b"".join(os.fsencode(str(r)) + b"\0" for r in rel)
    ign = subprocess.run([REAL_GIT, "check-ignore", "--no-index", "--stdin", "-z"], cwd=REPO_ROOT,
                         input=payload, capture_output=True, timeout=60)
    reported = [os.fsdecode(p) for p in ign.stdout.split(b"\0") if p]
    for r in rel:
        bad = [p for p in r.parts[:-1] if p in _SKIPPED_KIND]
        d = REPO_ROOT
        for part in r.parts[:-1]:
            d = d / part
            if (d / "pyvenv.cfg").exists():
                bad.append(str(d))
        assert not bad and str(r) not in reported, (
            f"{r} lies under a directory the search skips ({bad or 'git-ignored'}); "
            "narrow the name set or move the fixture")

    names = set()
    for f in files:
        names |= set(_re.findall(r"def\s+(test_\w+)", f.read_text(encoding="utf-8", errors="ignore")))
    with _alarm(120):
        s = vs.ExistenceSearch(REPO_ROOT, "python")
        s.prepare()
        missing = sorted(n for n in names if not s.exists(n))
    assert missing == []


# ===========================================================================
# T7 — resolve the gate's stack from the spec's project
# ===========================================================================

import re as _re  # noqa: E402

_LANG_RE = _re.compile(r"^Language:\s+(\S+) \(from ([^)]+)\)", _re.M)


def _language(out: str):
    m = _LANG_RE.search(out)
    return (m.group(1), m.group(2)) if m else None


NARROW_FILES = {"tests/test_a.py": "def test_real(): pass\n"}
NARROW_TASKS = _doc(_code_task("T1", "test_real", "test_other"))


def test_cli_narrowed_root_reads_spec_project_config(gate_tree, run_gate):
    root, spec_dir = gate_tree(NARROW_TASKS, NARROW_FILES)
    rc, out, _ = _cli(run_gate, spec_dir, root / "tests")
    assert _language(out) == ("python", "config")
    assert _line(out, "T1/test_real") and _line(out, "T1/test_other")


def test_cli_narrowed_root_auto_detects_from_spec_project(gate_tree, run_gate):
    root, spec_dir = gate_tree(NARROW_TASKS, {**NARROW_FILES, "pyproject.toml": ""}, stack=None)
    rc, out, _ = _cli(run_gate, spec_dir, root / "tests")
    assert _language(out) == ("python", "auto-detect")


@pytest.mark.parametrize("layout", ["config", "marker", "neither", "nested"])
def test_cli_language_line_equals_plain_validation(gate_tree, run_gate, tmp_path, layout):
    if layout == "config":
        root, spec_dir = gate_tree(NARROW_TASKS, NARROW_FILES)
    elif layout == "marker":
        root, spec_dir = gate_tree(NARROW_TASKS, {**NARROW_FILES, "pom.xml": ""}, stack=None)
    elif layout == "neither":
        root, spec_dir = gate_tree(NARROW_TASKS, NARROW_FILES, stack=None)
    else:
        root, _ = gate_tree(None, NARROW_FILES, stack="java")
        spec_dir = root / "pkg" / "specs" / "feat"
        spec_dir.mkdir(parents=True)
        (spec_dir / "tasks.md").write_text(NARROW_TASKS, encoding="utf-8")
    _rc, gate_out, _ = _cli(run_gate, spec_dir, root / "tests")
    _rc, plain_out, _ = run_gate([spec_dir])
    assert _language(gate_out) is not None
    assert _language(gate_out) == _language(plain_out)


def test_cli_language_flag_wins(gate_tree, run_gate):
    root, spec_dir = gate_tree(NARROW_TASKS, NARROW_FILES)
    _rc, out, _ = _cli(run_gate, spec_dir, root / "tests", "--language", "java")
    assert _language(out) == ("java", "flag")


def test_cli_narrowed_root_bounds_search(gate_tree, run_gate):
    root, spec_dir = gate_tree(NARROW_TASKS, {**NARROW_FILES, "other/test_o.py": "def test_other(): pass\n"})
    _rc, out, _ = _cli(run_gate, spec_dir, root / "tests")
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    miss = _line(out, "T1/test_other")
    assert miss.startswith("  [WARN]") and f"Not found under {root / 'tests'}" in miss


@needs_git
def test_cli_gitignored_dir_above_narrowed_root_not_found(gate_tree, run_gate, git_env):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_real", "test_in_generated")), {
        **NARROW_FILES, ".gitignore": "generated/\n",
        "tests/generated/test_g.py": "def test_in_generated(): pass\n"})
    init_repo(root)
    _rc, out, _ = _cli(run_gate, spec_dir, root / "tests")
    assert _language(out) == ("python", "config")
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    miss = _line(out, "T1/test_in_generated")
    assert miss.startswith("  [WARN]") and "Not found" in miss


@pytest.mark.parametrize("kind", ["named_venv", "pyvenv_cfg", "git_ignored", "git_ignored_tracked"])
def test_cli_search_root_of_skipped_kind_is_searched(gate_tree, run_gate, request, kind):
    tasks = _doc(_code_task("T1", "test_inside"))
    if kind == "named_venv":
        root, spec_dir = gate_tree(tasks, {"venv/test_x.py": "def test_inside(): pass\n"})
        search_root = root / "venv"
    elif kind == "pyvenv_cfg":
        root, spec_dir = gate_tree(tasks, {"env/pyvenv.cfg": "home = /usr\n",
                                           "env/test_x.py": "def test_inside(): pass\n"})
        search_root = root / "env"
    else:
        if REAL_GIT is None:
            pytest.skip("git is not installed")
        request.getfixturevalue("git_env")
        files = {".gitignore": "gen/\n"}
        if kind == "git_ignored":
            files["gen/test_x.py"] = "def test_inside(): pass\n"
        else:
            files["gen/tracked.txt"] = "x\n"
            files["gen/sub/test_x.py"] = "def test_inside(): pass\n"
        root, spec_dir = gate_tree(tasks, files)
        init_repo(root)
        if kind == "git_ignored_tracked":
            real_git(root, "add", "-f", "gen/tracked.txt")
            real_git(root, "commit", "-q", "-m", "tracked")
        search_root = root / "gen"
    _rc, out, _ = _cli(run_gate, spec_dir, search_root)
    assert _language(out) == ("python", "config")
    assert _line(out, "T1/test_inside").startswith("  [PASS]")


def _help_entry(help_text: str, flag: str) -> str:
    """One option's help paragraph, whitespace-normalised (SEAL-20)."""
    lines = help_text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.lstrip().startswith(flag))
    entry = [lines[start].lstrip()[len(flag):]]
    for ln in lines[start + 1:]:
        if _re.match(r"^  -", ln) or not ln.strip():
            break
        entry.append(ln)
    return " ".join(" ".join(entry).split())


def test_help_says_project_root_sets_only_search_root_in_gate_mode(run_gate, tmp_path):
    rc, out, _ = run_gate(["--help"])
    assert rc == 0
    for flag in ("--project-root PROJECT_ROOT", "--completion-gate"):
        entry = _help_entry(out, flag)
        assert "--completion-gate" in entry or flag == "--completion-gate"
        assert "only where tests are searched" in entry, flag
        assert "the stack comes from the spec's project" in entry, flag


# ===========================================================================
# T8 — in-band FAILs for an ambiguous or unreadable tasks.md
# ===========================================================================

_STACKS = [("python", "flag"), ("generic", "flag"), ("generic", "auto-detect")]


@pytest.mark.parametrize("language,source", _STACKS)
def test_ambiguous_tasks_md_is_in_band_fail_on_every_stack(gate_tree, language, source):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")))
    (spec_dir / "03_tasks.md").write_text(_doc(_code_task("T1", "test_a")), encoding="utf-8")
    res = _gate(spec_dir, root, language, language_source=source)
    sev, detail = _check(res, "tasks.md resolves to one file")
    assert sev == "FAIL" and not res.passed
    assert str(spec_dir / "tasks.md") in detail and str(spec_dir / "03_tasks.md") in detail
    assert detail.startswith("ambiguous: ") and detail.endswith("; remove all but one and re-run.")
    assert _check(res, "fell back to generic") is None


@pytest.mark.parametrize("cause", ["no_permission", "not_utf8"])
@pytest.mark.parametrize("language,source", _STACKS)
def test_unreadable_or_undecodable_tasks_md_fails_on_every_stack(gate_tree, cause, language, source):
    if cause == "no_permission" and hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("permission bits do not bind root")
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")))
    tasks = spec_dir / "tasks.md"
    if cause == "not_utf8":
        tasks.write_bytes(b"# Tasks \xff\xfe broken\n")
    else:
        tasks.chmod(0)
    try:
        res = _gate(spec_dir, root, language, language_source=source)
    finally:
        tasks.chmod(0o644)
    sev, detail = _check(res, "tasks.md is readable")
    assert sev == "FAIL" and not res.passed
    reason = "not valid UTF-8" if cause == "not_utf8" else "PermissionError"
    assert detail == f"{tasks}: {reason}; make it readable UTF-8 text and re-run."
    assert _check(res, "fell back to generic") is None


def test_generic_without_tasks_md_adds_no_exists_fail(gate_tree):
    root, spec_dir = gate_tree(None)
    res = _gate(spec_dir, root, "generic")
    assert _check(res, "R5: completion-gate skipped")[0] == "PASS"
    assert _check(res, "tasks.md exists") is None
    assert res.passed


@pytest.mark.parametrize("path", ["O9", "O9b"])
def test_tasks_md_fail_paths_emit_one_blank_line(gate_tree, path):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")))
    if path == "O9":
        (spec_dir / "03_tasks.md").write_text("x", encoding="utf-8")
    else:
        (spec_dir / "tasks.md").write_bytes(b"\xff")
    emitted: list = []
    _gate(spec_dir, root, "python", emit=emitted.append)
    assert emitted == [""]


# ===========================================================================
# T9 — R3 declared tests, fallback FAIL and skip-PASS details
# ===========================================================================

O7_NAME = "R5: completion-gate not run — stack fell back to generic"
VERDICT_FAIL = "Completion gate failed. See FAIL items above."


def test_declared_test_names_follow_field_position_and_skip_overrides():
    t1 = _task("T1", tests="- **Tests:**\n  - `testJavaFirst` then `test_py_second()`\n  - `FooTest`")
    t2 = _task("T2", files="  - Modify: `src/y.java`",
               tests="- **Tests:**\n  - `test_py_second` again, `test_new`")
    t3 = _task("T3", tests="- **Tests:** none — covered by `test_quoted`")
    t4 = _task("T4", tests="- **Tests:** none —")
    t5 = _task("T5", files="  - Modify: `docs/x.md`", tests="- **Tests:**\n  - `test_doc_only`")
    bodies = vs._collect_task_bodies(_doc(t1, t2, t3, t4, t5))
    assert vs._declared_test_names(bodies) == ["testJavaFirst", "test_py_second", "FooTest", "test_new"]


@pytest.mark.parametrize("names,expected", [
    (["testFoo", "BarTest"], "java"),
    (["testFoo", "test_bar"], "python"),
    (["test_bar"], "python"),
    ([], "python"),
])
def test_suggested_language_is_java_only_when_every_name_is_java_only(names, expected):
    assert vs._suggested_language(names) == expected


def test_set_language_command_is_runnable_and_has_no_project_root(tmp_path):
    spec_dir = tmp_path / "with space" / "specs" / "feat"
    cmd = vs._set_language_command(spec_dir, "python")
    assert cmd == " ".join([shlex.quote(sys.executable), shlex.quote(str(VALIDATE_SPEC.resolve())),
                            shlex.quote(str(spec_dir)), "--set-language", "python"])
    assert "--project-root" not in cmd


def test_set_language_command_none_when_path_refused(tmp_path):
    assert vs._set_language_command(tmp_path / "a`b" / "specs" / "feat", "python") is None


def _o7(out: str) -> Optional[str]:
    return _line(out, O7_NAME)


def _gate_cli(run_gate, spec_dir, root, *extra):
    return run_gate([spec_dir, "--completion-gate", "--project-root", root, *extra])


FALLBACK_TASKS = _doc(_code_task("T1", "test_first", "test_second"))


@pytest.mark.parametrize("strict", [False, True])
def test_cli_fallback_with_declared_tests_fails_with_ordered_message(gate_tree, run_gate, strict):
    root, spec_dir = gate_tree(FALLBACK_TASKS, stack=None)
    rc, out, _ = _gate_cli(run_gate, spec_dir, root, *(["--strict-r5"] if strict else []))
    assert rc == 1
    assert _language(out) == ("generic", "auto-detect")
    o7 = _o7(out)
    assert o7 is not None and o7.startswith(f"  [FAIL] {O7_NAME} — ")
    parts = [
        "The R5 existence check was not run: the stack fell back to generic, but tasks "
        "declare 2 test name(s) (first: `test_first`).",
        "No usable .sdd/architecture.json and no python or java marker was found from the "
        f"spec's project (searched upward from {spec_dir}).",
        f"--project-root {root} only sets where tests are searched; it does not set the stack.",
        "Fix: pass --language for one run, or persist the stack with --set-language (use "
        "generic if the project is neither python nor java).",
        "Earlier releases passed this run as skipped; it now fails so an unchecked gate cannot pass.",
        "Run: ",
    ]
    idx = [o7.find(p) for p in parts]
    assert all(i >= 0 for i in idx), list(zip(parts, idx))
    assert idx == sorted(idx)
    assert [ln for ln in out.splitlines() if ln.strip()][-1] == VERDICT_FAIL
    assert "RESET-CHECKPOINT:" not in out


def test_cli_printed_set_language_command_fixes_rerun(gate_tree, run_gate):
    root, spec_dir = gate_tree(FALLBACK_TASKS, stack=None)
    _rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    cmd = _o7(out).split("Run: ", 1)[1]
    assert cmd.endswith("--set-language python")
    proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    _rc, out2, _ = _gate_cli(run_gate, spec_dir, root)
    assert _language(out2) == ("python", "config")


def test_cli_fallback_with_java_form_names_fails(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "testFooBar", files="  - Create: `src/Foo.java`")),
                               stack=None)
    rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    assert rc == 1
    o7 = _o7(out)
    assert "(first: `testFooBar`)" in o7 and o7.endswith("--set-language java")


def test_cli_fallback_with_non_test_identifiers_skips(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "Helper", "do_thing")), stack=None)
    rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    assert rc == 0 and _o7(out) is None
    assert _line(out, "R5: completion-gate skipped").startswith("  [PASS]")


def test_cli_fallback_with_only_overrides_or_non_code_tasks_skips(gate_tree, run_gate):
    tasks = _doc(_task("T1", tests="- **Tests:** none — covered by `test_quoted`"),
                 _task("T2", files="  - Modify: `docs/x.md`", tests="- **Tests:**\n  - `test_doc`"))
    root, spec_dir = gate_tree(tasks, stack=None)
    rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    assert rc == 0 and _o7(out) is None
    assert _line(out, "R5: completion-gate skipped").startswith("  [PASS]")


@pytest.mark.parametrize("raw,reason,fix_or_delete", [
    ("{broken", "malformed JSON", True),
    (json.dumps({"schemaVersion": 2, "language": "python"}), "unknown schemaVersion 2", True),
    (json.dumps({"schemaVersion": 1}), "no language", False),
    (json.dumps({"schemaVersion": 1, "language": "cobol"}), "unknown language 'cobol'", False),
])
def test_cli_fallback_names_unusable_config_and_fix_or_delete(gate_tree, run_gate, raw, reason, fix_or_delete):
    root, spec_dir = gate_tree(FALLBACK_TASKS, stack=None)
    cfg = root / ".sdd" / "architecture.json"
    _write_raw(cfg, raw)
    rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    assert rc == 1
    o7 = _o7(out)
    assert f"{cfg} was found but is unusable ({reason})." in o7
    assert ("Fix or delete it before running the command below." in o7) == fix_or_delete


@pytest.mark.parametrize("how", ["flag", "config"])
def test_cli_explicit_generic_skip_pass_names_source_and_count(gate_tree, run_gate, how):
    tasks = _doc(_code_task("T1", "test_one"))
    if how == "flag":
        root, spec_dir = gate_tree(tasks)
        rc, out, _ = _gate_cli(run_gate, spec_dir, root, "--language", "generic")
        src = "--language"
    else:
        root, spec_dir = gate_tree(tasks, stack="generic")
        rc, out, _ = _gate_cli(run_gate, spec_dir, root)
        src = f"persisted config {root / '.sdd' / 'architecture.json'}"
    assert rc == 0
    assert _line(out, "R5: completion-gate skipped") == (
        f"  [PASS] R5: completion-gate skipped — generic stack (from {src}) — "
        "1 declared test name(s) not checked")


@pytest.mark.parametrize("how", ["flag", "fallback"])
def test_cli_generic_without_tasks_md_reports_unknown(gate_tree, run_gate, how):
    if how == "flag":
        root, spec_dir = gate_tree(None)
        rc, out, _ = _gate_cli(run_gate, spec_dir, root, "--language", "generic")
    else:
        root, spec_dir = gate_tree(None, stack=None)
        rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    assert rc == 0
    skip = _line(out, "R5: completion-gate skipped")
    assert skip.startswith("  [PASS]") and skip.endswith("— declared tests: unknown (no tasks.md)")
    assert _line(out, "tasks.md exists") is None and _o7(out) is None


@pytest.mark.parametrize("bad", ["ambiguous", "unreadable"])
def test_cli_ambiguous_or_unreadable_tasks_md_prints_no_fallback_fail(gate_tree, run_gate, bad):
    root, spec_dir = gate_tree(FALLBACK_TASKS, stack=None)
    if bad == "ambiguous":
        (spec_dir / "03_tasks.md").write_text(FALLBACK_TASKS, encoding="utf-8")
    else:
        (spec_dir / "tasks.md").write_bytes(b"\xff\xfe")
    rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    assert rc == 1 and _o7(out) is None
    name = "tasks.md resolves to one file" if bad == "ambiguous" else "tasks.md is readable"
    assert _line(out, name).startswith("  [FAIL]")


def test_o7_values_printed_as_one_line_or_command_refused(gate_tree, run_gate, tmp_path_factory):
    root, spec_dir = gate_tree(FALLBACK_TASKS, stack=None)
    _write_raw(root / ".sdd" / "architecture.json",
               json.dumps({"schemaVersion": 1, "language": "py\n\x1b[31mthon"}))
    _rc, out, _ = _gate_cli(run_gate, spec_dir, root)
    o7 = _o7(out)
    assert "unknown language" in o7 and "Run: " in o7
    assert "\x1b" not in out

    root2, spec2 = gate_tree(FALLBACK_TASKS, stack=None, root=tmp_path_factory.mktemp("tick") / "a`b")
    _rc, out2, _ = _gate_cli(run_gate, spec2, root2)
    o7 = _o7(out2)
    assert "Run: " not in o7
    assert o7.endswith(f"No command is printed: {spec2} contains a backtick.")


@pytest.mark.parametrize("path", ["O7", "O8"])
def test_generic_paths_emit_one_blank_line(gate_tree, path):
    if path == "O7":
        root, spec_dir = gate_tree(FALLBACK_TASKS, stack=None)
        source = "auto-detect"
    else:
        root, spec_dir = gate_tree(FALLBACK_TASKS)
        source = "flag"
    emitted: list = []
    res = _gate(spec_dir, root, "generic", language_source=source, emit=emitted.append)
    assert emitted == [""]
    assert (_check(res, O7_NAME) is not None) == (path == "O7")


# ===========================================================================
# T10 — C3 StackMismatch, _stack_mismatch and O3 text
# ===========================================================================

def _mm_tree(tmp_path, pr_files=(), pr_config=None, spec_config="python"):
    """root/specs/feat (spec side) and root/pr (the --project-root)."""
    root = tmp_path / "proj"
    spec_dir = root / "specs" / "feat"
    spec_dir.mkdir(parents=True)
    if spec_config:
        arch_config.write_arch_config(root, spec_config, KNOWN)
    pr = root / "pr"
    pr.mkdir()
    for f in pr_files:
        if f.endswith("/"):
            (pr / f).mkdir(parents=True)
        else:
            (pr / f).write_text("", encoding="utf-8")
    if pr_config:
        arch_config.write_arch_config(pr, pr_config, KNOWN)
    return root, spec_dir, pr


def test_stack_mismatch_none_when_language_flag_given(tmp_path):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pom.xml"])
    assert vs._stack_mismatch(spec_dir, pr, "python", "flag") is None


def test_stack_mismatch_names_project_root_config(tmp_path):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_config="java")
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    assert mm.sources == ((arch_config.config_path(pr), "java"),)
    assert mm.resolved_language == "python" and mm.resolved_source == "config"


def test_stack_mismatch_usable_config_overrides_markers(tmp_path):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pom.xml"], pr_config="python")
    assert vs._stack_mismatch(spec_dir, pr, "python", "config") is None


@pytest.mark.parametrize("files,expected", [
    (["pyproject.toml", "pom.xml"], ["pom.xml"]),
    (["pyproject.toml", "setup.py"], []),
])
def test_stack_mismatch_lists_only_disagreeing_markers(tmp_path, files, expected):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=files, spec_config=None)
    mm = vs._stack_mismatch(spec_dir, pr, "python", "auto-detect")
    if not expected:
        assert mm is None
    else:
        assert [(p.name, lang) for p, lang in mm.sources] == [(e, "java") for e in expected]
        assert mm.resolved_config is None


def test_stack_mismatch_names_dir_marker_as_path(tmp_path):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pyproject.toml", "pom.xml", "src/main/java/"])
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    assert mm.sources == ((pr / "pom.xml", "java"), (pr / "src/main/java", "java"))
    text = vs._format_stack_mismatch(mm, spec_dir)
    assert text.count("indicates java") == 2
    assert "pyproject.toml" not in text


def test_stack_mismatch_none_on_permission_error(tmp_path, monkeypatch, capfd):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pom.xml"])

    def boom(self, *a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(Path, "exists", boom)
    assert vs._stack_mismatch(spec_dir, pr, "python", "config") is None
    out, err = capfd.readouterr()
    assert out == "" and err == ""


def test_stack_mismatch_never_calls_pick_language(tmp_path, monkeypatch, capfd):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pyproject.toml", "pom.xml"])

    def boom(*a, **k):
        raise AssertionError("_pick_language called")
    monkeypatch.setattr(vs, "_pick_language", boom)
    assert vs._stack_mismatch(spec_dir, pr, "python", "config") is not None
    assert capfd.readouterr().err == ""


def test_o3_text_names_resolved_language_source_and_config(tmp_path):
    root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pom.xml"])
    cfg = arch_config.config_path(root)
    by_config = vs.StackMismatch(((pr / "pom.xml", "java"),), "python", "config", cfg)
    by_detect = vs.StackMismatch(((pr / "pom.xml", "java"),), "python", "auto-detect", None)
    assert f"The spec's project resolves python (from config, {cfg})" in vs._format_stack_mismatch(by_config, spec_dir)
    assert "The spec's project resolves python (from auto-detect), and the gate uses that" in \
        vs._format_stack_mismatch(by_detect, spec_dir)


def test_o3_text_carries_runnable_set_language_command(tmp_path):
    root, spec_dir, pr = _mm_tree(tmp_path, pr_config="java")
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    text = vs._format_stack_mismatch(mm, spec_dir)
    cfg = arch_config.config_path(pr)
    assert text.startswith(f"{cfg} indicates java. ")
    assert text.endswith(
        f"If java is right for this spec, run: {vs._set_language_command(spec_dir, 'java')}; "
        f"otherwise ignore this warning or remove {cfg}.")


def test_o3_text_refusal_form_when_command_refused(tmp_path):
    root, spec_dir, pr = _mm_tree(tmp_path / "a`b", pr_files=["pom.xml"])
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    text = vs._format_stack_mismatch(mm, spec_dir)
    assert "run:" not in text
    assert f"No command is printed: {spec_dir} contains a backtick." in text


def test_o3_text_repeats_clause_per_marker(tmp_path):
    _root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pom.xml", "build.gradle"])
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    text = vs._format_stack_mismatch(mm, spec_dir)
    assert text.startswith(f"{pr / 'pom.xml'} indicates java; {pr / 'build.gradle'} indicates java. ")


def test_o3_text_adds_fix_or_delete_for_unrewritable_spec_config(tmp_path):
    root, spec_dir, pr = _mm_tree(tmp_path, pr_files=["pom.xml"])
    cfg = arch_config.config_path(root)
    cfg.write_text(json.dumps({"schemaVersion": 1, "language": "python", "posture": 7}), encoding="utf-8")
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    assert f"Fix or delete {cfg} before running the command." in vs._format_stack_mismatch(mm, spec_dir)
    cfg.write_text(json.dumps({"schemaVersion": 1, "language": "python"}), encoding="utf-8")
    assert "Fix or delete" not in vs._format_stack_mismatch(mm, spec_dir)


def test_o3_values_printed_as_one_line(tmp_path):
    root, spec_dir, pr = _mm_tree(tmp_path / "x\ny\x1b[31m", pr_files=["pom.xml"])
    mm = vs._stack_mismatch(spec_dir, pr, "python", "config")
    text = vs._format_stack_mismatch(mm, spec_dir)
    assert "\n" not in text and "\x1b" not in text


# ===========================================================================
# T11 — C5 streamed output with the verdict last
# ===========================================================================

import time  # noqa: E402

VERDICT_PASS = "Completion gate passed."
VERDICT_WARN = "Completion gate passed with warnings. Review WARN items above."
VERDICTS = (VERDICT_PASS, VERDICT_WARN, VERDICT_FAIL)


def _nonempty(out: str) -> list:
    return [ln for ln in out.splitlines() if ln.strip()]


def test_streaming_result_emits_each_check_as_added():
    seen: list = []
    res = vs._StreamingResult(seen.append)
    res.add("first", True)
    assert seen == ["  [PASS] first"]
    res.add("second", False, "why", warn_only=True)
    res.add("third", False, "bad")
    assert seen == ["  [PASS] first", "  [WARN] second — why", "  [FAIL] third — bad"]
    assert "\n".join(seen) == res.summary()
    assert not res.passed and res.has_warnings


def test_emit_line_writes_to_current_stdout_and_flushes(capsys, monkeypatch):
    vs._emit_line("hello")
    assert capsys.readouterr().out == "hello\n"

    class Counting:
        def __init__(self):
            self.text, self.flushes = "", 0

        def write(self, s):
            self.text += s
            return len(s)

        def flush(self):
            self.flushes += 1

    stream = Counting()
    monkeypatch.setattr(sys, "stdout", stream)
    vs._emit_line("x")
    assert stream.text == "x\n" and stream.flushes >= 1


@pytest.mark.parametrize("outcome", ["pass", "warn", "fail"])
def test_cli_verdict_is_last_line_for_each_outcome(gate_tree, run_gate, tmp_path_factory, outcome):
    files = {"tests/test_a.py": "def test_a(): pass\n"}
    names = {"pass": ("test_a",), "warn": ("test_a", "test_gone"), "fail": ("test_a", "test_gone")}[outcome]
    root, spec_dir = gate_tree(_doc(_code_task("T1", *names)), files)
    log = tmp_path_factory.mktemp("logs") / "out.log"
    extra = ["--strict-r5"] if outcome == "fail" else []
    rc, out, _ = run_gate([spec_dir, "--completion-gate", "--project-root", root, *extra], stdout_path=log)
    lines = _nonempty(out)
    expected = {"pass": VERDICT_PASS, "warn": VERDICT_WARN, "fail": VERDICT_FAIL}[outcome]
    assert lines[-1] == expected and rc == (1 if outcome == "fail" else 0)
    if outcome == "fail":
        assert not any(ln.startswith("RESET-CHECKPOINT:") for ln in lines)
    else:
        assert lines[-2].startswith("RESET-CHECKPOINT:")


@pytest.mark.parametrize("how", ["python", "generic_flag", "fallback"])
def test_cli_ambiguous_tasks_md_ends_with_failed_verdict(gate_tree, run_gate, how):
    tasks = _doc(_code_task("T1", "test_a"))
    root, spec_dir = gate_tree(tasks, stack=None if how == "fallback" else "python")
    (spec_dir / "03_tasks.md").write_text(tasks, encoding="utf-8")
    extra = ["--language", "generic"] if how == "generic_flag" else []
    rc, out, err = _cli(run_gate, spec_dir, root, *extra)
    assert rc == 1 and _nonempty(out)[-1] == VERDICT_FAIL
    assert "RESET-CHECKPOINT:" not in out and "ambiguous artifact" not in err
    assert _line(out, "tasks.md resolves to one file").startswith("  [FAIL]")


def test_cli_unreadable_tasks_md_ends_with_failed_verdict(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")))
    (spec_dir / "tasks.md").write_bytes(b"\xff\xfe")
    rc, out, _ = _cli(run_gate, spec_dir, root)
    assert rc == 1 and _nonempty(out)[-1] == VERDICT_FAIL
    assert _line(out, "tasks.md is readable").startswith("  [FAIL]")


_HELD_BOOTSTRAP = r'''
import os, signal, sys, time
signal.signal(signal.SIGINT, signal.default_int_handler)
sys.path.insert(0, {scripts!r})
import validate_spec
_orig = validate_spec.ExistenceSearch.exists
_count = [0]
def _held(self, name):
    _count[0] += 1
    if _count[0] == {k}:
        open({ready!r}, "w").close()
        if {mode!r} == "raise":
            raise RuntimeError("held run raised")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            time.sleep(0.02)
        os._exit(3)
    return _orig(self, name)
validate_spec.ExistenceSearch.exists = _held
sys.argv = ["validate_spec.py"] + {argv!r}
validate_spec.run_cli_failclosed(validate_spec.main)
'''


@pytest.fixture
def held_gate(tmp_path_factory):
    """Run the gate in a child held inside ExistenceSearch.exists on call k."""
    if os.name != "posix":
        pytest.skip("held-run tests are POSIX-only")

    def run(mode, k, sig=None, *, argv, stdout_path, append=False):
        work = tmp_path_factory.mktemp("held")
        ready = work / "ready"
        boot = work / "boot.py"
        boot.write_text(_HELD_BOOTSTRAP.format(scripts=str(SCRIPTS_DIR), k=k, ready=str(ready),
                                               mode=mode, argv=[str(a) for a in argv]),
                        encoding="utf-8")
        with open(stdout_path, "ab" if append else "wb") as out:
            proc = subprocess.Popen([sys.executable, str(boot)], stdout=out,
                                    stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 30
                while not ready.exists():
                    if proc.poll() is not None or time.monotonic() > deadline:
                        break
                    time.sleep(0.02)
                assert ready.exists(), "held run never reached the hold point"
                if sig is not None:
                    proc.send_signal(sig)
                rc = proc.wait(timeout=30)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        return rc, Path(stdout_path).read_text(encoding="utf-8")

    return run


HELD_TASKS = _doc(_code_task("T1", "test_a", "test_b"))
HELD_FILES = {"tests/test_a.py": "def test_a(): pass\ndef test_b(): pass\n"}


@pytest.mark.parametrize("mode,sig", [("block", signal.SIGKILL), ("block", signal.SIGINT),
                                      ("block", signal.SIGTERM), ("raise", None)])
def test_held_run_interrupted_leaves_header_and_no_verdict(gate_tree, held_gate, tmp_path_factory, mode, sig):
    root, spec_dir = gate_tree(HELD_TASKS, HELD_FILES)
    log = tmp_path_factory.mktemp("logs") / "out.log"
    rc, out = held_gate(mode, 1, sig, argv=[spec_dir, "--completion-gate", "--project-root", root],
                        stdout_path=log)
    assert rc == (1 if mode == "raise" else -sig)
    lines = out.splitlines()
    assert lines[0] == f"Completion gate: {spec_dir}"
    assert lines[1].startswith("Language:")
    assert any(ln.startswith("Search root:") for ln in lines)
    assert any(ln.startswith("Not searched:") for ln in lines)
    assert not any(ln in VERDICTS for ln in lines)


def test_held_run_sigkill_keeps_flushed_result_line(gate_tree, held_gate, tmp_path_factory):
    root, spec_dir = gate_tree(HELD_TASKS, HELD_FILES)
    log = tmp_path_factory.mktemp("logs") / "out.log"
    rc, out = held_gate("block", 2, signal.SIGKILL,
                        argv=[spec_dir, "--completion-gate", "--project-root", root], stdout_path=log)
    assert rc == -signal.SIGKILL
    assert _line(out, "T1/test_a").startswith("  [PASS]")
    assert _line(out, "T1/test_b") is None
    assert not any(ln in VERDICTS for ln in out.splitlines())


def test_held_run_appended_log_has_no_verdict_after_last_header(gate_tree, run_gate, held_gate, tmp_path_factory):
    root, spec_dir = gate_tree(HELD_TASKS, HELD_FILES)
    log = tmp_path_factory.mktemp("logs") / "out.log"
    argv = [spec_dir, "--completion-gate", "--project-root", root]
    run_gate(argv, stdout_path=log)
    _rc, out = held_gate("block", 1, signal.SIGTERM, argv=argv, stdout_path=log, append=True)
    lines = out.splitlines()
    last_header = max(i for i, ln in enumerate(lines) if ln.startswith("Completion gate:"))
    assert last_header > 0
    assert any(ln in VERDICTS for ln in lines[:last_header])
    assert not any(ln in VERDICTS for ln in lines[last_header:])


def _java_task():
    return _code_task("T1", "testFoo", "testMissing", files="  - Create: `src/main/java/Foo.java`")


@pytest.mark.parametrize("stack", ["python", "java"])
@pytest.mark.parametrize("git_state", ["applied", "not-a-work-tree", "undeterminable", "narrowed"])
def test_cli_search_header_precedes_first_result_for_both_stacks(gate_tree, run_gate, request, tmp_path,
                                                                 stack, git_state):
    if stack == "python":
        tasks, files = _doc(_code_task("T1", "test_a", "test_missing")), {"tests/test_a.py": "def test_a(): pass\n"}
    else:
        tasks, files = _doc(_java_task()), {"tests/FooTest.java": "class FooTest { void testFoo() {} }\n"}
    env = None
    if git_state == "not-a-work-tree":
        request.getfixturevalue("no_ambient_git")(tmp_path)
    root, spec_dir = gate_tree(tasks, files, stack=stack)
    if git_state in ("applied", "undeterminable"):
        if REAL_GIT is None:
            pytest.skip("git is not installed")
        genv = request.getfixturevalue("git_env")
        init_repo(root)
        if git_state == "undeterminable":
            empty = tmp_path / "empty-bin"
            empty.mkdir()
            env = {**genv, "PATH": str(empty)}
    search_root = root / "tests" if git_state == "narrowed" else root
    _rc, out, _ = run_gate([spec_dir, "--completion-gate", "--project-root", search_root], env=env)
    lines = out.splitlines()
    first = next(i for i, ln in enumerate(lines) if R5_EXISTS in ln)
    o4 = next(i for i, ln in enumerate(lines) if ln.startswith("Search root:"))
    o5 = next(i for i, ln in enumerate(lines) if ln.startswith("Not searched:"))
    assert o4 < o5 < first
    assert lines[o4] == f"Search root:     {search_root}"
    misses = [ln for ln in lines if R5_EXISTS in ln and "Not found" in ln]
    assert misses
    assert all('"Not searched:"' in ln for ln in misses)


@pytest.mark.parametrize("git_state", ["applied", "not-a-work-tree", "undeterminable"])
def test_cli_skipped_categories_line_by_git_state(gate_tree, run_gate, request, tmp_path, git_state):
    env = None
    if git_state == "not-a-work-tree":
        request.getfixturevalue("no_ambient_git")(tmp_path)
    root, spec_dir = gate_tree(R1_TASKS, {**R1_FILES, ".venv/x/test_b.py": "def test_only_in_venv(): pass\n"})
    if git_state != "not-a-work-tree":
        if REAL_GIT is None:
            pytest.skip("git is not installed")
        genv = request.getfixturevalue("git_env")
        init_repo(root)
        if git_state == "undeterminable":
            empty = tmp_path / "empty-bin"
            empty.mkdir()
            env = {**genv, "PATH": str(empty)}
    rc, out, err = _cli(run_gate, spec_dir, root) if env is None else run_gate(
        [spec_dir, "--completion-gate", "--project-root", root], env=env)
    assert rc == 0 and "Traceback" not in err
    o5 = _line(out, "Not searched:")
    assert o5.startswith(O5_BASE) and o5.endswith(O5_END)
    if git_state == "applied":
        assert o5 == O5_BASE + ", git-ignored directories" + O5_END
    elif git_state == "not-a-work-tree":
        assert o5 == O5_BASE + O5_END
    else:
        assert "Git-ignored directories were not skipped because their ignore rules could not be determined (" in o5
        assert f"make git runnable for {root} and re-run to skip them" in o5
    assert _line(out, "T1/test_real").startswith("  [PASS]")
    assert _line(out, "T1/test_only_in_venv").startswith("  [WARN]")


# ===========================================================================
# T12 — print O3 when --project-root disagrees with the spec's project
# ===========================================================================

O3_PREFIX = "  [WARN] Stack: --project-root disagrees with the spec's project — "
PR_TASKS = _doc(_code_task("T1", "test_a"))
PR_TEST = {"pr/tests/test_a.py": "def test_a(): pass\n"}


def _o3_lines(out: str) -> list:
    return [ln for ln in out.splitlines() if ln.startswith(O3_PREFIX)]


@pytest.mark.parametrize("variant,disagrees", [
    ("config", True), ("marker", True), ("one_of_two", True), ("two_agree", False)])
def test_cli_project_root_mismatch_warns_once(gate_tree, run_gate, variant, disagrees):
    files = dict(PR_TEST)
    if variant == "marker":
        files["pr/pom.xml"] = ""
    elif variant == "one_of_two":
        files.update({"pr/pyproject.toml": "", "pr/pom.xml": ""})
    elif variant == "two_agree":
        files.update({"pr/pyproject.toml": "", "pr/setup.py": ""})
    root, spec_dir = gate_tree(PR_TASKS, files)
    if variant == "config":
        arch_config.write_arch_config(root / "pr", "java", KNOWN)
    rc, out, _err = _cli(run_gate, spec_dir, root / "pr")
    o3 = _o3_lines(out)
    assert rc == 0
    if disagrees:
        assert len(o3) == 1 and _nonempty(out)[-1] == VERDICT_WARN
        assert "indicates java" in o3[0]
        if variant == "one_of_two":
            assert "pyproject.toml" not in o3[0]
    else:
        assert o3 == [] and _nonempty(out)[-1] == VERDICT_PASS


def test_cli_mismatch_warn_names_spec_side_resolution_and_command(gate_tree, run_gate):
    root, spec_dir = gate_tree(PR_TASKS, {**PR_TEST, "pr/pom.xml": ""})
    _rc, out, _ = _cli(run_gate, spec_dir, root / "pr")
    o3 = _o3_lines(out)[0]
    cfg = root / ".sdd" / "architecture.json"
    assert f"The spec's project resolves python (from config, {cfg})" in o3
    cmd = o3.split("run: ", 1)[1].split("; otherwise", 1)[0]
    proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_cli_ancestor_warning_unchanged_and_not_counted(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_real")), NARROW_FILES)
    rc, out, err = _cli(run_gate, spec_dir, root / "tests")
    assert f"WARNING: project root {root / 'tests'} is not an ancestor of {spec_dir}" in err
    assert "is not an ancestor of" not in out
    assert _o3_lines(out) == [] and rc == 0


def test_cli_same_root_config_overrides_marker_no_warn(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_real")), {**NARROW_FILES, "pom.xml": ""})
    rc, out, _ = _cli(run_gate, spec_dir, root)
    assert _o3_lines(out) == [] and rc == 0


def test_cli_mismatch_with_fallback_fails(gate_tree, run_gate):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_foo")), {"tests/test_f.py": "def test_foo(): pass\n"},
                               stack=None)
    arch_config.write_arch_config(root / "tests", "python", KNOWN)
    rc, out, _ = _cli(run_gate, spec_dir, root / "tests")
    assert _language(out) == ("generic", "auto-detect")
    o3 = _o3_lines(out)
    assert len(o3) == 1
    assert f"{root / 'tests' / '.sdd' / 'architecture.json'} indicates python" in o3[0]
    assert _o7(out) is not None and rc == 1


def test_cli_language_flag_suppresses_mismatch(gate_tree, run_gate):
    root, spec_dir = gate_tree(PR_TASKS, {**PR_TEST, "pr/pom.xml": ""})
    rc, out, _ = _cli(run_gate, spec_dir, root / "pr", "--language", "python")
    assert _o3_lines(out) == [] and rc == 0


def test_multi_stack_note_scans_spec_side_only(gate_tree, run_gate, tmp_path_factory):
    note = "Note: markers for multiple stacks were found in "
    root, spec_dir = gate_tree(PR_TASKS, {**PR_TEST, "pyproject.toml": "", "pom.xml": "",
                                          "pr/pyproject.toml": "", "pr/pom.xml": ""}, stack=None)
    _rc, out, err = _cli(run_gate, spec_dir, root / "pr")
    notes = [ln for ln in err.splitlines() if ln.startswith(note)]
    assert notes == [f"{note}{root}: python, java. Auto-detect chose 'python' by declaration order. "
                     "Run `--set-language` to choose explicitly."]
    assert str(root / "pr") not in notes[0]

    root2, spec2 = gate_tree(PR_TASKS, {**PR_TEST, "pr/pyproject.toml": "", "pr/pom.xml": ""},
                             stack=None, root=tmp_path_factory.mktemp("only-pr"))
    _rc, out2, err2 = _cli(run_gate, spec2, root2 / "pr")
    assert note not in err2


@needs_git
def test_cli_output_order_matches_contract(gate_tree, run_gate, git_env, fake_git):
    root, spec_dir = gate_tree(PR_TASKS, {**PR_TEST, "pr/pom.xml": ""})
    init_repo(root / "pr")
    fake_git(fail_on=2)
    rc, out, _ = _cli(run_gate, spec_dir, root / "pr")
    lines = out.splitlines()
    assert rc == 0
    assert lines[0] == f"Completion gate: {spec_dir}"
    assert lines[1] == "Language:        python (from config)"
    assert lines[2].startswith(O3_PREFIX)
    assert lines[3] == f"Search root:     {root / 'pr'}"
    assert lines[4].startswith("Not searched:")
    assert lines[5].startswith("Note: git-ignore rules could not be determined part-way")
    assert lines[6] == ""
    checks = lines[7:-3]
    assert checks and all(ln.startswith("  [") for ln in checks)
    assert lines[-3] == ""
    assert lines[-2].startswith("RESET-CHECKPOINT:")
    assert lines[-1] == VERDICT_WARN


@pytest.mark.parametrize("path", ["search", "no_search", "O9", "O9b", "O7", "O8", "O3_fallback"])
def test_cli_blank_line_once_before_first_check_on_every_path(gate_tree, run_gate, path):
    extra: list = []
    search_root = None
    if path == "search":
        root, spec_dir = gate_tree(PR_TASKS, {"tests/test_a.py": "def test_a(): pass\n"})
    elif path == "no_search":
        root, spec_dir = gate_tree(_doc(_task("T1", files="  - Modify: `docs/x.md`")))
    elif path == "O9":
        root, spec_dir = gate_tree(PR_TASKS)
        (spec_dir / "03_tasks.md").write_text(PR_TASKS, encoding="utf-8")
    elif path == "O9b":
        root, spec_dir = gate_tree(None)
        (spec_dir / "tasks.md").write_bytes(b"\xff")
    elif path == "O7":
        root, spec_dir = gate_tree(PR_TASKS, stack=None)
    elif path == "O8":
        root, spec_dir = gate_tree(PR_TASKS)
        extra = ["--language", "generic"]
    else:
        root, spec_dir = gate_tree(PR_TASKS, {"tests/x.txt": ""}, stack=None)
        arch_config.write_arch_config(root / "tests", "python", KNOWN)
        search_root = root / "tests"
    _rc, out, _ = _cli(run_gate, spec_dir, search_root or root, *extra)
    lines = out.splitlines()
    first = next(i for i, ln in enumerate(lines) if ln.startswith("  [") and not ln.startswith(O3_PREFIX))
    assert lines[first - 1] == "" and lines[first - 2] != ""
    assert lines.count("") == 2  # before the checks, and before the reset line / verdict
    if path == "O3_fallback":
        assert _o3_lines(out)


# ===========================================================================
# T13 — C6 SKILL.md bullet, troubleshooting section and doc pins
# ===========================================================================

SKILL_DIR = SCRIPTS_DIR.parent
SECTION_HEADING = "## Completion gate is slow, skipped the existence check, or left no verdict"
BULLET_START = "- **Surface the R4 override + cross-reference audit, then run the R5 existence check"
BULLET_ANCHORS = [
    "references/troubleshooting.md", SECTION_HEADING[3:], "--project-root <repo-root>",
    "virtual environments", "node_modules/", ".git/", "git-ignored", "spec's project",
    "fallback to `generic`", "explicit `generic`", "verdict is the last line",
]
SECTION_GROUPS = [
    ["pyvenv.cfg", "inside a git work tree", "holds a tracked file", "git-ignored file",
     "search root is itself git-ignored", "ignore rules could not be determined"],
    ["--project-root only sets where tests are searched", "Stack: --project-root disagrees",
     "no longer needs --language"],
    ["fell back to generic", "--set-language", "an explicit `generic` is a skip-PASS"],
    ["the verdict is the last line of stdout", "neither a verdict nor a named guard error is unfinished",
     "stderr as well as stdout"],
    ["tasks.md R4 test-exempt overrides", "tasks.md cross-reference test delegations",
     "WARN by default", "--strict-r5"],
]


def _bullet() -> str:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    start = text.index(BULLET_START)
    nxt = text.find("\n- ", start + 1)
    return text[start: nxt if nxt != -1 else len(text)]


def _section() -> str:
    text = (SKILL_DIR / "references" / "troubleshooting.md").read_text(encoding="utf-8")
    start = text.index(SECTION_HEADING)
    return text[start:]


def test_skill_md_completion_gate_bullet_anchors():
    bullet = _bullet()
    missing = [a for a in BULLET_ANCHORS if a not in bullet]
    assert missing == []


def test_skill_md_completion_gate_command_unchanged():
    bullet = _bullet()
    cmd = _re.search(r"`(python <script-path>/validate_spec\.py [^`]*)`", bullet).group(1)
    assert "--completion-gate" in cmd and "--project-root <repo-root>" in cmd
    assert "--language" not in cmd
    assert "narrow" not in bullet.lower()


def test_troubleshooting_completion_gate_section_anchors():
    section = _section()
    missing = [a for g in SECTION_GROUPS for a in g if a not in section]
    assert missing == []
    firsts = [min(section.index(a) for a in g) for g in SECTION_GROUPS]
    assert firsts == sorted(firsts)
    # The new section is the last one in the file (AD12).
    assert "\n## " not in section[len(SECTION_HEADING):]


# ===========================================================================
# Set 15 T1 — goldens of `--completion-gate` output, captured before the
# `run_completion_gate` / `gate_verdict` extraction (design C3) so the
# extraction is proven byte-for-byte output-neutral.
# ===========================================================================

_GOLDEN_ROOT = "<ROOT>"
_GOLDEN_CMD = _re.compile(r"run: \S+ \S+validate_spec\.py ")


def _golden_case(name: str, gate_tree, tmp_path) -> tuple:
    """Build case `name`; return (spec_dir, root, extra CLI args)."""
    if name == "pass":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")),
                                   {"tests/test_x.py": "def test_a():\n    pass\n"})
        return spec_dir, root, []
    if name == "pass_with_warnings":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_missing")))
        return spec_dir, root, []
    if name == "fail":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_missing")))
        return spec_dir, root, ["--strict-r5"]
    if name == "stack_mismatch":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")),
                                   {"pr/pom.xml": "", "pr/test_x.py": "def test_a():\n    pass\n"})
        return spec_dir, root / "pr", []
    if name == "ambiguous":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")))
        (spec_dir / "03_tasks.md").write_text(_doc(_code_task("T1", "test_a")), encoding="utf-8")
        return spec_dir, root, []
    if name == "unreadable":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")))
        (spec_dir / "tasks.md").write_bytes(b"# Tasks \xff\xfe broken\n")
        return spec_dir, root, []
    if name == "reset_checkpoint":
        root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")), stack="generic")
        return spec_dir, root, []
    raise AssertionError(name)


_GOLDENS: dict = {
    'pass': (0, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        python (from config)',
        'Search root:     <ROOT>',
        'Not searched:    virtual environments (.venv/, venv/, any directory holding pyvenv.cfg), node_modules/, .git/. A test defined only in a directory not searched is reported "Not found".',
        '',
        '  [PASS] tasks.md exists — <ROOT>/specs/feat/tasks.md',
        '  [PASS] R5: test function exists — T1/test_a',
        '',
        'RESET-CHECKPOINT: Implement completion gate passed for this run (gate checks only — not an assertion of overall feature completion; immediate post-completion housekeeping may still benefit from current context). Highest-value reset point — offer the user a context reset before starting new work.',
        'Completion gate passed.',
        '',
    ])),
    'pass_with_warnings': (0, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        python (from config)',
        'Search root:     <ROOT>',
        'Not searched:    virtual environments (.venv/, venv/, any directory holding pyvenv.cfg), node_modules/, .git/. A test defined only in a directory not searched is reported "Not found".',
        '',
        '  [PASS] tasks.md exists — <ROOT>/specs/feat/tasks.md',
        '  [WARN] R5: test function exists — T1/test_missing — Not found under <ROOT> (see the "Not searched:" line). Next: write the test; if it was renamed, update the task\'s **Tests:** field; if it lives in a directory not searched, re-run with --project-root naming that directory.',
        '',
        'RESET-CHECKPOINT: Implement completion gate passed for this run (gate checks only — not an assertion of overall feature completion; immediate post-completion housekeeping may still benefit from current context). Highest-value reset point — offer the user a context reset before starting new work.',
        'Completion gate passed with warnings. Review WARN items above.',
        '',
    ])),
    'fail': (1, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        python (from config)',
        'Search root:     <ROOT>',
        'Not searched:    virtual environments (.venv/, venv/, any directory holding pyvenv.cfg), node_modules/, .git/. A test defined only in a directory not searched is reported "Not found".',
        '',
        '  [PASS] tasks.md exists — <ROOT>/specs/feat/tasks.md',
        '  [FAIL] R5: test function exists — T1/test_missing — Not found under <ROOT> (see the "Not searched:" line). Next: write the test; if it was renamed, update the task\'s **Tests:** field; if it lives in a directory not searched, re-run with --project-root naming that directory.',
        '',
        'Completion gate failed. See FAIL items above.',
        '',
    ])),
    'stack_mismatch': (0, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        python (from config)',
        "  [WARN] Stack: --project-root disagrees with the spec's project — <ROOT>/pr/pom.xml indicates java. The spec's project resolves python (from config, <ROOT>/.sdd/architecture.json), and the gate uses that: --project-root only sets where tests are searched. If java is right for this spec, run: <CMD> <ROOT>/specs/feat --set-language java; otherwise ignore this warning or remove <ROOT>/pr/pom.xml.",
        'Search root:     <ROOT>/pr',
        'Not searched:    virtual environments (.venv/, venv/, any directory holding pyvenv.cfg), node_modules/, .git/. A test defined only in a directory not searched is reported "Not found".',
        '',
        '  [PASS] tasks.md exists — <ROOT>/specs/feat/tasks.md',
        '  [PASS] R5: test function exists — T1/test_a',
        '',
        'RESET-CHECKPOINT: Implement completion gate passed for this run (gate checks only — not an assertion of overall feature completion; immediate post-completion housekeeping may still benefit from current context). Highest-value reset point — offer the user a context reset before starting new work.',
        'Completion gate passed with warnings. Review WARN items above.',
        '',
    ])),
    'ambiguous': (1, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        python (from config)',
        '',
        '  [FAIL] tasks.md resolves to one file — ambiguous: <ROOT>/specs/feat/tasks.md, <ROOT>/specs/feat/03_tasks.md; remove all but one and re-run.',
        '',
        'Completion gate failed. See FAIL items above.',
        '',
    ])),
    'unreadable': (1, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        python (from config)',
        '',
        '  [FAIL] tasks.md is readable — <ROOT>/specs/feat/tasks.md: not valid UTF-8; make it readable UTF-8 text and re-run.',
        '',
        'Completion gate failed. See FAIL items above.',
        '',
    ])),
    'reset_checkpoint': (0, "\n".join([
        'Completion gate: <ROOT>/specs/feat',
        'Language:        generic (from config)',
        '',
        '  [PASS] R5: completion-gate skipped — generic stack (from persisted config <ROOT>/.sdd/architecture.json) — 1 declared test name(s) not checked',
        '',
        'RESET-CHECKPOINT: Implement completion gate passed for this run (gate checks only — not an assertion of overall feature completion; immediate post-completion housekeeping may still benefit from current context). Highest-value reset point — offer the user a context reset before starting new work.',
        'Completion gate passed.',
        '',
    ])),
}


@pytest.mark.parametrize("name", [
    "pass", "pass_with_warnings", "fail", "stack_mismatch", "ambiguous",
    "unreadable", "reset_checkpoint",
])
def test_r2_completion_gate_stdout_matches_pre_extraction_golden(
        name, gate_tree, run_gate, tmp_path, no_ambient_git):
    no_ambient_git(tmp_path)
    spec_dir, search_root, extra = _golden_case(name, gate_tree, tmp_path)
    rc, out, _err = run_gate([spec_dir, "--completion-gate", "--project-root", search_root, *extra])
    shown = out.replace(str(tmp_path.resolve()), _GOLDEN_ROOT).replace(str(tmp_path), _GOLDEN_ROOT)
    # The O3 command names this run's interpreter and script path.
    shown = _GOLDEN_CMD.sub("run: <CMD> ", shown)
    assert (rc, shown) == _GOLDENS[name]


# ===========================================================================
# Set 15 T2 — `run_completion_gate` and `gate_verdict` (design C3, I10)
# ===========================================================================

def test_r2_gate_verdict_returns_the_three_handler_strings():
    passed = vs.ValidationResult()
    passed.add("a", True)
    warned = vs.ValidationResult()
    warned.add("a", True)
    warned.add("b", False, "why", warn_only=True)
    failed = vs.ValidationResult()
    failed.add("a", False, "why")
    assert vs.gate_verdict(passed) == VERDICT_PASS
    assert vs.gate_verdict(warned) == VERDICT_WARN
    assert vs.gate_verdict(failed) == VERDICT_FAIL


def test_r2_run_completion_gate_prints_nothing_and_emits_headers(gate_tree, capsys):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")),
                               {"tests/test_x.py": "def test_a():\n    pass\n"})
    emitted: list = []
    res = vs.run_completion_gate(spec_dir, root, emit=emitted.append)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert emitted[0] == f"Completion gate: {spec_dir}"
    assert emitted[1] == "Language:        python (from config)"
    assert res.passed and not res.has_warnings


@pytest.mark.parametrize("strict", [False, True])
def test_r2_run_completion_gate_strict_r5_fails_missing_test(gate_tree, capsys, strict):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_missing")))
    res = vs.run_completion_gate(spec_dir, root, strict_r5=strict, emit=None)
    assert capsys.readouterr().out == ""
    sev, _detail = _check(res, "R5: test function exists")
    if strict:
        assert sev == "FAIL" and not res.passed
        assert vs.gate_verdict(res) == VERDICT_FAIL
    else:
        assert sev == "WARN" and res.passed


def test_r2_run_completion_gate_keeps_stack_mismatch_warn(gate_tree):
    root, spec_dir = gate_tree(_doc(_code_task("T1", "test_a")),
                               {"pr/pom.xml": "", "pr/test_x.py": "def test_a():\n    pass\n"})
    emitted: list = []
    res = vs.run_completion_gate(spec_dir, root / "pr", emit=emitted.append)
    assert emitted[:2] == [f"Completion gate: {spec_dir}",
                           "Language:        python (from config)"]
    sev, _detail = _check(res, "Stack: --project-root disagrees with the spec's project")
    assert sev == "WARN"
    assert res.passed and res.has_warnings
