"""Plain helpers behind the completion-gate fixtures in this directory's conftest.py.

Moved verbatim from `test_completion_gate.py` (Set 4 T1, Decision Point 2) so
`gate_tree`, `run_gate` and `no_ambient_git` can live in `conftest.py` and
serve every test module here with no test module importing another. Imported
by name with this directory inserted into `sys.path`; a helper cannot be
imported from a `conftest` module by name, because `telescoping-sdd/scripts/tests/`
has a `conftest.py` too.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Optional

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

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
VALIDATE_SPEC = SCRIPTS_DIR / "validate_spec.py"
GATE_TIMEOUT_SECS = 60

_DEFAULT_STACK = "\x00python-default\x00"


def _git_entry_cause(path: Path) -> Optional[str]:
    """The first `.git` entry at or above `path`, with no level limit."""
    d = Path(path).resolve()
    while True:
        if os.path.lexists(d / ".git"):
            return f"a .git entry at {d / '.git'}"
        if d.parent == d:
            return None
        d = d.parent


def _ambient_stack_cause(spec_dir: Path) -> Optional[str]:
    """Why stack resolution or the work-tree probe could see the host, or None.

    Counts levels exactly as `_find_config_upwards` does: `spec_dir` itself is
    ancestor 0 and `_MAX_WALK_UP` directories are checked in all.
    """
    d = Path(spec_dir).resolve()
    for _ in range(arch_config._MAX_WALK_UP):
        cfg = d / arch_config.CONFIG_DIRNAME / arch_config.CONFIG_FILENAME
        if cfg.is_file():
            return f"a stack config at {cfg}"
        for lang in ("python", "java"):
            profile = vs.LANGUAGE_PROFILES[lang]
            for marker in profile["project_markers"]:
                if (d / marker).exists():
                    return f"a {lang} marker at {d / marker}"
            for marker in profile["dir_markers"]:
                if (d / marker).is_dir():
                    return f"a {lang} marker at {d / marker}"
        if d.parent == d:
            break
        d = d.parent
    return _git_entry_cause(spec_dir)


def _skip_or_fail(cause: str) -> None:
    msg = f"ambient host state would change this test's result: {cause}"
    if os.environ.get("CI"):
        pytest.fail(msg)
    pytest.skip(msg)
