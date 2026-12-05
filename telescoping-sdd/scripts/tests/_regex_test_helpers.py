"""Shared builders, CLI runners and assertions for Set 4's validator-regex tests.

Both test directories import this module: the shared-scripts tests insert
this directory into `sys.path` (the `_flag_matrix` idiom), and the skill tests
insert `telescoping-sdd/scripts/tests` as `test_run_state_spec.py` inserts its
`_SHARED_TESTS`. No test module imports another (Decision Point 2).

* `tasks_md(...)`      - a template-shaped `tasks.md` (heading form
                         `### - [ ] T<n>:`, Summary row, every required field);
                         `approved=True` writes the real content hash.
* `cfc_fixture(...)`   - the spec preamble's CFC fixture: `blueprint/PLAN.md`
                         listing F1-F3 with `CFC-1` (participating F1, F2;
                         Enforcement owner F1), and an approved `spec.md` and
                         `design.md` under `specs/F1-demo/`.
* `run_validate`, `run_blueprint`, `run_archive` - CLI runners returning
                         `(rc, stdout)`; never hang.
* `assert_scales_linearly`          - the Linear-time test form.
* `assert_no_nested_unbounded_repeat` - the Bounded-pattern test form.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Iterable, Optional, Sequence

_TESTS_DIR = Path(__file__).resolve().parent
SHARED_SCRIPTS = _TESTS_DIR.parent
PLUGIN_ROOT = SHARED_SCRIPTS.parent
VALIDATE_SPEC = PLUGIN_ROOT / "skills" / "spec-driven-dev" / "scripts" / "validate_spec.py"
VALIDATE_BLUEPRINT = PLUGIN_ROOT / "skills" / "project-blueprint" / "scripts" / "validate_blueprint.py"
ARCHIVE_PASS = SHARED_SCRIPTS / "archive_pass.py"
CLI_TIMEOUT_SECS = 60

if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

import arch_config  # noqa: E402
from content_hash import compute_content_hash  # noqa: E402

# The stacks `arch_config.write_arch_config` accepts. Mirrors the keys of
# `validate_spec.LANGUAGE_PROFILES`; only membership is read.
_KNOWN_STACKS = {"python": {}, "java": {}, "generic": {}}

_DEFAULT = object()


# ---------------------------------------------------------------------------
# Stamping
# ---------------------------------------------------------------------------

def stamp(body: str) -> str:
    """`body` with its `pending` Content Hash replaced by the real hash."""
    return body.replace("`pending`", f"`{compute_content_hash(body)}`", 1)


_APPROVAL_PENDING = "## Approval\n\n- [{box}] Approved to proceed\n- **Content Hash:** `pending`\n"

_PANEL_REVIEW = (
    "## Panel Review\n\n"
    "### Trajectory\n\n"
    "| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |\n"
    "|------|------|-------|-------------|-----------|----------|--------|-------|\n"
    "| 1 | 2026-01-01 | 0 | 0 | 0 | 0 | 0 | clean |\n\n"
    "### Sealed dispositions\n\n"
    "### Latest pass detail\n\n"
    "| Severity | Source | Concern | Disposition | Notes |\n"
    "|----------|--------|---------|-------------|-------|\n"
)


# ---------------------------------------------------------------------------
# tasks_md
# ---------------------------------------------------------------------------

def default_task(n: int = 1, *, req: str = "R1", deps: str = "None",
                 box: str = " ") -> dict:
    """A task dict whose fields every per-task check accepts."""
    return {
        "id": f"T{n}",
        "title": f"Build part {n}",
        "box": box,
        "requirement": req,
        "description": f"Build part {n} of the demo.",
        "files": [f"Create: `src/part{n}.py`"],
        "dependencies": deps,
        "parallel": "No",
        "acceptance": ["GIVEN a precondition", "WHEN an action occurs", "THEN a result holds"],
        "tests": [f"`test_part{n}_works()` — checks part {n}", f"File: `tests/test_part{n}.py`"],
        "verification": f"`pytest tests/test_part{n}.py -q`",
        "status": "Not Started",
    }


def _render_task(t: dict) -> str:
    box = t.get("box")
    head = f"### - [{box}] {t['id']}: {t['title']}" if box is not None else f"### {t['id']}: {t['title']}"
    lines = [head, ""]
    if t.get("requirement") is not None:
        lines.append(f"- **Requirement:** {t['requirement']}")
    if t.get("description") is not None:
        lines.append(f"- **Description:** {t['description']}")
    if t.get("files") is not None:
        lines.append("- **Files:**")
        lines.extend(f"  - {f}" for f in t["files"])
    if t.get("dependencies") is not None:
        lines.append(f"- **Dependencies:** {t['dependencies']}")
    if t.get("parallel") is not None:
        lines.append(f"- **Parallel:** {t['parallel']}")
    if t.get("acceptance") is not None:
        lines.append("- **Acceptance Criteria:**")
        ac = t["acceptance"]
        if ac:
            lines.append(f"  - {ac[0]}")
            lines.extend(f"    {a}" for a in ac[1:])
    if t.get("tests") is not None:
        tests = t["tests"]
        if isinstance(tests, str):
            lines.append(f"- **Tests:** {tests}")
        else:
            lines.append("- **Tests:**")
            lines.extend(f"  - {x}" for x in tests)
    if t.get("verification") is not None:
        lines.append(f"- **Verification:** {t['verification']}")
    for extra in t.get("extra", ()):
        lines.append(extra)
    lines.append("")
    return "\n".join(lines)


def _summary_row(t: dict) -> str:
    return (f"| {t['id']} | {t['title']} | {t.get('requirement') or ''} | "
            f"{t.get('dependencies') or 'None'} | {t.get('parallel') or 'No'} | "
            f"{t.get('status', 'Not Started')} |")


def tasks_md(tasks: Optional[Sequence[dict]] = None, *, summary: Optional[str] = None,
             approved: bool = False, extra_sections: str = "",
             title: str = "Demo", bindings: Optional[dict] = None) -> str:
    """A template-shaped `tasks.md` from task dicts (see `default_task`).

    `summary` replaces the generated Summary table body (the rows only).
    `approved=True` ticks the `## Approval` box and writes the real content
    hash, so "approved, then a heading ticked" is reachable by editing after.
    `bindings` ({"spec.md": hash, ...}, see `fixture_bindings`) adds
    `**Upstream binding:**` lines to the approval block.
    """
    tasks = [default_task(1)] if tasks is None else list(tasks)
    rows = summary if summary is not None else "\n".join(_summary_row(t) for t in tasks)
    doc = (
        f"# Tasks: {title}\n\n"
        "**Spec:** `specs/F1-demo/spec.md`\n"
        "**Design:** `specs/F1-demo/design.md`\n\n"
        "## Summary\n\n"
        "| Task | Description | Requirement | Dependencies | Parallel | Status |\n"
        "|------|-------------|-------------|--------------|----------|--------|\n"
        f"{rows}\n\n"
        "## Phase 1: Foundation\n\n"
        + "\n".join(_render_task(t) for t in tasks)
        + "\n## Implementation Order\n\n"
        + "1. " + ", ".join(t["id"] for t in tasks) + " — in order.\n\n"
        + (extra_sections.rstrip("\n") + "\n\n" if extra_sections else "")
        + "## Open Questions\n\nNone.\n\n"
        + _PANEL_REVIEW + "\n"
        + _APPROVAL_PENDING.format(box="x" if approved else " ")
        + "".join(f"- **Upstream binding:** `{k}` @ `{v}`\n" for k, v in (bindings or {}).items())
    )
    return stamp(doc) if approved else doc


# ---------------------------------------------------------------------------
# cfc_fixture
# ---------------------------------------------------------------------------

FEATURE_DIRNAME = "F1-demo"


def _plan_text(cfc_section: bool) -> str:
    features = "\n\n".join(
        f"### F{n}: Feature {n}\n\n- **Description:** feature {n}\n- **Component:** c{n}"
        for n in (1, 2, 3)
    )
    cfc = (
        "## Cross-Feature Contracts\n\n"
        "### CFC-1: Shared rule\n\n"
        "- **Participating features:** F1, F2\n"
        "- **Contract:** both features honour the shared rule\n"
        "- **Per-feature AC:** WHEN the rule applies THEN the feature honours it\n"
        "- **Enforcement:** F1 owns the shared check\n\n"
    ) if cfc_section else ""
    return (
        "# Plan\n\n## Feature Breakdown\n\n" + features + "\n\n"
        "## MVP Definition\n\nMVP: F1, F2, F3\n\n" + cfc + "## Panel Review\n"
    )


def _spec_text(identifier: str, cfc_tag: bool) -> str:
    tag = " [CFC-1]" if cfc_tag else ""
    body = (
        "# Feature: Demo\n\n"
        f"**PLAN feature identifier:** `{identifier}`\n\n"
        "## Objective\n\nShow the demo works.\n\n"
        "## Requirements\n\n"
        "### R1: The demo runs\n\n"
        "**Acceptance Criteria:**\n\n"
        "- **AC-1.1** GIVEN a configured demo\n"
        "  WHEN it runs\n"
        f"  THEN the shared rule holds{tag}\n\n"
        "## Project Structure\n\n- `src/part1.py` — the demo\n\n"
        "## Boundaries\n\n- Always: keep the demo small.\n\n"
        "## Success Criteria\n\n- [ ] The demo runs.\n\n"
        "## Open Questions\n\nNone.\n\n"
        + _PANEL_REVIEW + "\n"
        + _APPROVAL_PENDING.format(box="x")
    )
    return stamp(body)


def _design_text(spec_hash: str) -> str:
    body = (
        "# Design: Demo\n\n"
        "**Spec:** `specs/F1-demo/spec.md`\n\n"
        "## Goals and Non-Goals\n\nGoal: run the demo.\n\n"
        "## Architecture Decisions\n\nOne module.\n\n"
        "## Component Design\n\nOne component.\n\n"
        "## Data Models\n\n```python\nclass Part:\n    name: str\n```\n\n"
        "## Interfaces\n\n```python\ndef run(name: str) -> bool: ...\n```\n\n"
        "## Error Handling\n\nNone needed.\n\n"
        "## Testing Strategy\n\nUnit tests.\n\n"
        "## File Structure\n\n- `src/part1.py`\n\n"
        "## Dependencies\n\nNone.\n\n"
        "## Integration Points\n\nNone.\n\n"
        "## Risks\n\nNone.\n\n"
        "## Implementation Sequence\n\n1. Build part 1.\n\n"
        "## Open Questions\n\nNone.\n\n"
        + _PANEL_REVIEW + "\n"
        + "## Approval\n\n- [x] Approved to proceed\n- **Content Hash:** `pending`\n"
        + f"- **Upstream binding:** `spec.md` @ `{spec_hash}`\n"
    )
    return stamp(body)


def _stored_hash(text: str) -> str:
    import re
    m = re.search(r"\*\*Content Hash:\*\*\s*`([0-9a-f]+)`", text)
    assert m, "fixture document has no stamped hash"
    return m.group(1)


def cfc_fixture(tmp_path: Path, identifier: str = "F1", plan: bool = True,
                cfc_section: bool = True, *, stack=_DEFAULT,
                cfc_tag: Optional[bool] = None) -> Path:
    """Build the CFC fixture under `tmp_path`; returns the feature directory.

    `stack` defaults to a python `.sdd/architecture.json`; `None` writes none.
    `cfc_tag` defaults to whether the PLAN carries `CFC-1`.
    """
    root = Path(tmp_path)
    if plan:
        (root / "blueprint").mkdir(parents=True, exist_ok=True)
        (root / "blueprint" / "PLAN.md").write_text(_plan_text(cfc_section), encoding="utf-8")
    spec_dir = root / "specs" / FEATURE_DIRNAME
    spec_dir.mkdir(parents=True, exist_ok=True)
    tag = (plan and cfc_section) if cfc_tag is None else cfc_tag
    spec = _spec_text(identifier, tag)
    (spec_dir / "spec.md").write_text(spec, encoding="utf-8")
    (spec_dir / "design.md").write_text(_design_text(_stored_hash(spec)), encoding="utf-8")
    if stack is not None:
        lang = "python" if stack is _DEFAULT else stack
        arch_config.write_arch_config(root, lang, _KNOWN_STACKS)
    return spec_dir


def fixture_bindings(spec_dir: Path) -> dict:
    """The stored hashes of the fixture's `spec.md` and `design.md`, for
    `tasks_md(bindings=...)`."""
    d = Path(spec_dir)
    return {name: _stored_hash((d / name).read_text(encoding="utf-8"))
            for name in ("spec.md", "design.md")}


def write_tasks(spec_dir: Path, text: str) -> Path:
    """Write `text` as `spec_dir/tasks.md`; returns its path."""
    p = Path(spec_dir) / "tasks.md"
    p.write_text(text, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# CLI runners
# ---------------------------------------------------------------------------

def _run(cmd: list, cwd=None, env=None) -> tuple:
    env = dict(os.environ) if env is None else env
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=CLI_TIMEOUT_SECS)
    except subprocess.TimeoutExpired:  # pragma: no cover - a hang is a failure
        raise AssertionError(f"CLI run exceeded {CLI_TIMEOUT_SECS}s: {' '.join(map(str, cmd))}")
    return proc.returncode, proc.stdout + proc.stderr


def run_validate(spec_dir: Path, *args, language=_DEFAULT, cwd=None, env=None) -> tuple:
    """Run `validate_spec.py <spec_dir> [args]`; `(rc, stdout)`.

    Passes `--language python` unless `language` names another stack (or
    `None` for no flag), so no run auto-detects `generic`.
    """
    cmd = [sys.executable, str(VALIDATE_SPEC), str(spec_dir), *map(str, args)]
    if language is not None:
        cmd += ["--language", "python" if language is _DEFAULT else language]
    return _run(cmd, cwd=cwd, env=env)


def run_blueprint(blueprint_dir: Path, *args, cwd=None, env=None) -> tuple:
    cmd = [sys.executable, str(VALIDATE_BLUEPRINT), str(blueprint_dir), *map(str, args)]
    return _run(cmd, cwd=cwd, env=env)


def run_archive(*args, cwd=None, env=None) -> tuple:
    cmd = [sys.executable, str(ARCHIVE_PASS), *map(str, args)]
    return _run(cmd, cwd=cwd, env=env)


# ---------------------------------------------------------------------------
# Linear-time test form
# ---------------------------------------------------------------------------

def _best_of(fn: Callable[[], object], runs: int = 5) -> float:
    best = float("inf")
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def assert_scales_linearly(fn: Callable[[str], object], make_input: Callable[[int], str],
                           *, target_secs: float = 0.02, start_n: int = 256,
                           max_n: int = 1 << 22, factor: int = 16,
                           ratio: float = 32.0) -> None:
    """Assert `fn` scales linearly on `make_input(n)` vs `make_input(16n)`.

    n doubles from `start_n` until one run on the n input takes `target_secs`
    (tens of milliseconds), then the best of five runs at n and at 16n are
    compared: a linear scan scales about 16x, n^1.5 about 64x, quadratic
    about 256x; the bound is 32x. No absolute wall-clock bound is asserted.
    """
    n = start_n
    small = make_input(n)
    while n < max_n and _best_of(lambda: fn(small), runs=1) < target_secs:
        n *= 2
        small = make_input(n)
    big = make_input(n * factor)
    t_small = _best_of(lambda: fn(small))
    t_big = _best_of(lambda: fn(big))
    assert t_big < ratio * t_small, (
        f"not linear: n={n} took {t_small:.4f}s, {factor}n took {t_big:.4f}s "
        f"(ratio {t_big / max(t_small, 1e-9):.1f}, bound {ratio})"
    )


# ---------------------------------------------------------------------------
# Bounded-pattern test form
# ---------------------------------------------------------------------------

def _sre_parser():
    try:
        import re._parser as p  # Python 3.11+
    except ImportError:  # pragma: no cover - Python 3.10
        import sre_parse as p  # type: ignore[no-redef]
    return p


def _sre_constants():
    try:
        import re._constants as c  # Python 3.11+
    except ImportError:  # pragma: no cover - Python 3.10
        import sre_constants as c  # type: ignore[no-redef]
    return c


def _walk(items, inside_unbounded: bool, c, problems: list, path: str) -> None:
    repeats = {c.MAX_REPEAT, c.MIN_REPEAT}
    poss = getattr(c, "POSSESSIVE_REPEAT", None)
    if poss is not None:
        repeats.add(poss)
    for op, av in items:
        if op in repeats:
            lo, hi, sub = av
            if inside_unbounded:
                problems.append(f"{path}: repeat inside an unbounded repeat")
            unbounded = hi == c.MAXREPEAT
            _walk(sub, inside_unbounded or unbounded, c, problems, path)
        elif op == c.GROUPREF or op == getattr(c, "GROUPREF_EXISTS", None):
            if inside_unbounded:
                problems.append(f"{path}: backreference inside an unbounded repeat")
            if op != c.GROUPREF:
                _, yes, no = av
                _walk(yes, inside_unbounded, c, problems, path)
                if no is not None:
                    _walk(no, inside_unbounded, c, problems, path)
        elif op == c.SUBPATTERN:
            _walk(av[-1], inside_unbounded, c, problems, path)
        elif op == c.BRANCH:
            for alt in av[1]:
                _walk(alt, inside_unbounded, c, problems, path)
        elif op in (c.ASSERT, c.ASSERT_NOT):
            _walk(av[1], inside_unbounded, c, problems, path)
        elif op == getattr(c, "ATOMIC_GROUP", None):
            _walk(av, inside_unbounded, c, problems, path)


def nested_unbounded_repeats(pattern) -> list:
    """Problems found in `pattern` (a compiled pattern or a pattern string)."""
    p, c = _sre_parser(), _sre_constants()
    src = getattr(pattern, "pattern", pattern)
    flags = getattr(pattern, "flags", 0)
    parsed = p.parse(src, flags)
    problems: list = []
    _walk(parsed, False, c, problems, repr(src))
    return problems


def all_repeats_bounded(pattern) -> bool:
    """True when every repeat in `pattern` has a finite maximum."""
    p, c = _sre_parser(), _sre_constants()
    src = getattr(pattern, "pattern", pattern)
    parsed = p.parse(src, getattr(pattern, "flags", 0))
    found = []

    def walk(items):
        for op, av in items:
            if op in (c.MAX_REPEAT, c.MIN_REPEAT) or op == getattr(c, "POSSESSIVE_REPEAT", None):
                if av[1] == c.MAXREPEAT:
                    found.append(op)
                walk(av[2])
            elif op == c.SUBPATTERN:
                walk(av[-1])
            elif op == c.BRANCH:
                for alt in av[1]:
                    walk(alt)
            elif op in (c.ASSERT, c.ASSERT_NOT):
                walk(av[1])
    walk(parsed)
    return not found


def assert_no_nested_unbounded_repeat(*patterns) -> None:
    """Fail when a repeat with no finite maximum holds another repeat or a
    backreference: the shapes that make a match backtrack."""
    problems = [p for pat in patterns for p in nested_unbounded_repeats(pat)]
    assert not problems, "backtracking-prone pattern shapes:\n" + "\n".join(problems)


__all__ = [
    "VALIDATE_SPEC", "VALIDATE_BLUEPRINT", "ARCHIVE_PASS", "CLI_TIMEOUT_SECS",
    "FEATURE_DIRNAME", "stamp", "fixture_bindings", "default_task", "tasks_md", "cfc_fixture", "write_tasks",
    "run_validate", "run_blueprint", "run_archive",
    "assert_scales_linearly", "assert_no_nested_unbounded_repeat",
    "nested_unbounded_repeats", "all_repeats_bounded", "compute_content_hash",
]
