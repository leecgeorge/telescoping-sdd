"""pytest configuration for spec-driven-dev script tests.

Snapshots and restores `sys.path` around each test so the `_load_validate_*`
helpers (which prepend to `sys.path`) don't leave stale entries between
tests in this and sibling skills' test suites. Per P3-11 from the
post-implementation code review.

Also holds the completion-gate fixtures `gate_tree`, `run_gate` and
`no_ambient_git`, moved verbatim from `test_completion_gate.py` (Set 4 T1,
Decision Point 2) so every module here gets them from pytest.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

import pytest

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
    arch_config,
    vs,
)


@pytest.fixture(autouse=True)
def _restore_sys_path():
    """Restore `sys.path` after each test."""
    snapshot = list(sys.path)
    yield
    sys.path[:] = snapshot


@pytest.fixture
def no_ambient_git() -> Callable[[Path], None]:
    def guard(path: Path) -> None:
        cause = _git_entry_cause(path)
        if cause:
            _skip_or_fail(cause)
    return guard


@pytest.fixture
def gate_tree(tmp_path):
    """Factory: build `<root>/specs/feat/` with `tasks` (text, or None for no
    tasks.md) and `files` ({relpath: text}). `stack` defaults to a python
    config; `stack=None` plants none (after the ambient-stack guard)."""

    def build(tasks: Optional[str] = None, files: Optional[dict] = None, *,
              stack=_DEFAULT_STACK, root: Optional[Path] = None,
              tasks_name: str = "tasks.md"):
        root = Path(root) if root is not None else tmp_path
        spec_dir = root / "specs" / "feat"
        if stack is None:
            cause = _ambient_stack_cause(spec_dir)
            if cause:
                _skip_or_fail(cause)
        spec_dir.mkdir(parents=True, exist_ok=True)
        if tasks is not None:
            (spec_dir / tasks_name).write_text(tasks, encoding="utf-8")
        for rel, text in (files or {}).items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        if stack is not None:
            lang = "python" if stack == _DEFAULT_STACK else stack
            arch_config.write_arch_config(root, lang, vs.LANGUAGE_PROFILES)
        return root, spec_dir

    return build


@pytest.fixture
def run_gate():
    """Run validate_spec.py; returns (rc, stdout, stderr). Never hangs."""

    def run(args, *, cwd=None, env=None, stdout_path=None, append=False):
        cmd = [sys.executable, str(VALIDATE_SPEC), *[str(a) for a in args]]
        env = dict(os.environ) if env is None else env
        try:
            if stdout_path is None:
                proc = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True,
                                      timeout=GATE_TIMEOUT_SECS)
                return proc.returncode, proc.stdout, proc.stderr
            with open(stdout_path, "ab" if append else "wb") as out:
                proc = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=subprocess.PIPE,
                                      timeout=GATE_TIMEOUT_SECS)
            return (proc.returncode, Path(stdout_path).read_text(encoding="utf-8"),
                    proc.stderr.decode("utf-8", "replace"))
        except subprocess.TimeoutExpired:
            pytest.fail(f"gate run exceeded {GATE_TIMEOUT_SECS}s: {' '.join(cmd)}")

    return run
