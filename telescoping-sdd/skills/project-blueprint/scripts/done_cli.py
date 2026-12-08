"""The Done CLI modes and PLAN validation's Done WARNs (Set 15, design C4 and C5).

`--check-done F<n>` and `--mark-done F<n>` (R3, R4, R5) and the R6 WARNs.
`validate_blueprint.py` keeps only the two flags and thin call sites; this
module imports `done_definition` and other shared modules, and nothing from
`validate_blueprint` (no import cycle): the call sites pass in the walk's
entries, `_classified_spec_entries` and `_parse_implemented_by`.

The one stated exception to "project-blueprint does not import the consumer"
(AD2): `_load_gate_module` loads `spec-driven-dev/scripts/validate_spec.py`
by file path, resolved only from this file's own location in the plugin
tree, under a private module name, lazily, only when a Done mode or R6 needs
the completion gate.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Callable, Dict, List, Optional, Tuple

# The shared scripts directory, as `validate_blueprint.py` puts it on sys.path
# (guarded append), so this module also imports cleanly on its own.
_SHARED_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.append(str(_SHARED_SCRIPTS))

from blueprint_common import ArtifactAmbiguityError, ValidationResult, resolve_artifact  # noqa: E402
from arch_config import find_project_root as arch_find_project_root  # noqa: E402
from content_hash import read_hash_basis  # noqa: E402
from done_definition import (  # noqa: E402
    CONDITION_LABELS,
    GateOutcome,
    PlanHashState,
    PlanWriteError,
    decode_plan_bytes,
    evaluate_done,
    find_milestone_row,
    format_report,
    format_verdict,
    gate_line,
    is_done,
    milestone_rows,
    plan_hash_state,
    tick_is_hash_neutral,
    ticked_plan_bytes,
    ticked_plan_text,
    write_bytes_atomically,
)
from spec_dirname import classify_dirname, display_safe, parse_feature_number  # noqa: E402

SpecEntries = List[Tuple[Path, str]]
ClassifyEntries = Callable[[Path], SpecEntries]
ParseImplementedBy = Callable[[str, ValidationResult], Dict[int, str]]

# Decision Point (T10): the private name the plugin-tree `validate_spec.py` is
# registered under. An already-imported `validate_spec` is never reused,
# replaced or reloaded, and nothing on sys.path or in the working directory
# can stand in for the file.
_GATE_MODULE_NAME = "_done_cli_validate_spec"
_VALIDATE_SPEC = (Path(__file__).resolve().parent.parent.parent
                  / "spec-driven-dev" / "scripts" / "validate_spec.py")


def _load_gate_module() -> ModuleType:
    """Load the plugin tree's `validate_spec.py` once per process (AD2)."""
    module = sys.modules.get(_GATE_MODULE_NAME)
    if module is not None:
        return module
    spec = importlib.util.spec_from_file_location(_GATE_MODULE_NAME, _VALIDATE_SPEC)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load the completion gate from {_VALIDATE_SPEC}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_GATE_MODULE_NAME] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(_GATE_MODULE_NAME, None)
        raise
    return module


def completion_gate_runner(spec_dir: Path, project_root: Path) -> GateOutcome:
    """I8. The completion gate under `--strict-r5`, as condition 2 reads it.

    Calls `run_completion_gate(spec_dir, project_root, strict_r5=True,
    emit=None)` and maps its result: each FAIL and WARN (the stack-mismatch
    WARN included) to a `gate_line`, the verdict to `gate_verdict`'s string.
    Catches nothing: a gate exception propagates (exit 3 in a Done mode, a
    `done-check-error` WARN in R6)."""
    gate = _load_gate_module()
    result = gate.run_completion_gate(spec_dir, project_root, strict_r5=True, emit=None)
    fails = []
    warns = []
    for name, severity, detail in result.checks:
        if severity == "FAIL":
            fails.append(gate_line("FAIL", name, detail))
        elif severity == "WARN":
            warns.append(gate_line("WARN", name, detail))
    return GateOutcome(verdict=gate.gate_verdict(result), passed=result.passed,
                       fail_lines=tuple(fails), warn_lines=tuple(warns))



# ---------------------------------------------------------------------------
# I12 — spec-directory candidates and near-misses (R5)
# ---------------------------------------------------------------------------

def done_candidates(entries: SpecEntries, feature: int) -> List[Path]:
    """I12. The spec directories for `F<feature>` among the walk's entries
    (`_classified_spec_entries`): categories `bound` and `bare` whose parsed
    number equals `feature`, exactly as `_states_from_entries` admits them.
    Sorted by name."""
    out = [entry for entry, category in entries
           if category in ("bound", "bare") and parse_feature_number(entry.name) == feature]
    return sorted(out, key=lambda p: p.name)


def done_near_misses(specs_root: Path, feature: int) -> List[str]:
    """I12, DEF-12. Names in `specs_root` that look meant for `F<feature>`
    but the walk rejects: a symlink, or a directory `classify_dirname` calls
    `invalid`, whose name is `F`, optional zeros, then the feature's digits
    not followed by a digit. A stray file is never listed (the walk lists
    only directories); a valid standalone name never is. Escaped, sorted."""
    pattern = re.compile(rf"^F0*{feature}(?!\d)")
    try:
        entries = sorted(specs_root.iterdir())
    except OSError:
        return []
    out: List[str] = []
    for entry in entries:
        if not pattern.match(entry.name):
            continue
        if entry.is_symlink() or (entry.is_dir() and classify_dirname(entry.name) == "invalid"):
            out.append(display_safe(entry.name))
    return out



# ---------------------------------------------------------------------------
# I11 — the Done-mode argument check (AD14)
# ---------------------------------------------------------------------------

_FEATURE = re.compile(r"F[1-9][0-9]*")
_FIX = "fix the command and re-run."


def done_mode(args) -> Tuple[str, str]:
    """(flag, feature argument) of the Done mode `args` selects."""
    if getattr(args, "mark_done", None) is not None:
        return "--mark-done", args.mark_done
    return "--check-done", args.check_done


def done_argument_error(args) -> Optional[str]:
    """I11. One `argument error:` line, or None. Run first, before anything
    is read: a feature not matching `F[1-9][0-9]*` in full; any `--phase`
    (an explicit `all` included), `--force`, `--output json`,
    `--override-convergence`, `--decline-key`, `--source` or `--reason`; a
    blueprint directory or `--project-root` that is not a directory.
    `--project-root` and `--output text` are allowed."""
    flag, value = done_mode(args)
    if not isinstance(value, str) or not _FEATURE.fullmatch(value):
        return (f"argument error: {flag} takes a feature written F<n> (F, then a number with no "
                f"leading zero), not {display_safe(str(value))!r}; {_FIX}")
    companions = (
        ("--phase", getattr(args, "phase", None) is not None),
        ("--force", bool(getattr(args, "force", False))),
        ("--output json", getattr(args, "output", "text") == "json"),
        ("--override-convergence", getattr(args, "override_convergence", None) is not None),
        ("--decline-key", getattr(args, "decline_key", None) is not None),
        ("--source", getattr(args, "source", None) is not None),
        ("--reason", getattr(args, "reason", None) is not None),
    )
    for name, given in companions:
        if given:
            return f"argument error: {name} cannot be used with {flag}; {_FIX}"
    for label, raw in (("blueprint directory", args.blueprint_dir),
                       ("--project-root", getattr(args, "project_root", None))):
        if raw is not None and not Path(raw).is_dir():
            return f"argument error: {label} {display_safe(str(raw))} is not a directory; {_FIX}"
    return None



# ---------------------------------------------------------------------------
# I11 — setup refusals (R3, R4, R5)
# ---------------------------------------------------------------------------

_REFUSAL = "setup refusal: "


def _read_plan_bytes(path: Path) -> bytes:
    """DEF-05. The one function that reads the PLAN's raw bytes: the
    refusals read through it in both modes, and `handle_done` once more under
    `--mark-done`, just before evaluation. Tests monkeypatch it."""
    with open(path, "rb") as fh:
        return fh.read()


def _shown(path: Path) -> str:
    return display_safe(str(path))


def _hash_refusal(blueprint_dir: Path, plan_text: str) -> Optional[str]:
    """AD12: an approved PLAN whose hash fails under the current basis."""
    state = plan_hash_state(plan_text)
    if state not in (PlanHashState.MIGRATION, PlanHashState.EDITED):
        return None
    basis = display_safe(read_hash_basis(plan_text))
    head = (f"{_REFUSAL}the approved PLAN's content hash does not verify under the current hash "
            f"basis (recorded basis: {basis}); ")
    if state is PlanHashState.MIGRATION:
        return (head + "this is a pure hash-basis migration: re-approve the PLAN "
                f"(validate_blueprint.py {_shown(blueprint_dir)} --approve plan), then re-run.")
    return (head + "the PLAN was edited since approval: take the full re-approval path with its "
            "upstream panel re-review step (project-blueprint/SKILL.md § Re-Approval After "
            "Edits), then re-run.")


def _row_refusal(feature: int, plan_text: str) -> Optional[str]:
    """The mark-done-only milestone-row refusals (AD11)."""
    look = find_milestone_row(plan_text, feature)
    if look.problem == "no-section":
        return f"{_REFUSAL}the PLAN has no `## Milestones` section; add it with an `F{feature}` row."
    if look.problem == "no-row":
        return f"{_REFUSAL}no `F{feature}` row in the PLAN's `## Milestones` section; add one."
    if look.problem == "outside-neutral" or not tick_is_hash_neutral(plan_text, look.row):
        heading = display_safe(look.heading or "## Milestones")
        return (f"{_REFUSAL}F{feature}'s row is under `{heading}`, where a tick is not "
                "hash-neutral; move the row into the first exact `## Milestones` section.")
    return None


def done_setup_refusals(args, blueprint_dir: Path, walk_root: Path, *, mark: bool,
                        classify_entries: ClassifyEntries,
                        parse_implemented_by: ParseImplementedBy) -> Tuple[List[str], Optional[Path]]:
    """I11. Every applicable `setup refusal:` line, and the one spec
    directory when there is exactly one candidate.

    Both modes: two PLAN forms; a PLAN not UTF-8; a delegated feature
    (`**Implemented by:**`), which replaces no-match, ambiguous and
    missing-row for it; no spec directory (near-misses named as rejected,
    else not started); more than one. `--mark-done` only, whatever the row's
    state: no PLAN; no `## Milestones`; no row; a row outside the
    hash-neutral section or a tick that is not hash-neutral; an approved PLAN
    hash that fails under the current basis. The PLAN is read only through
    `_read_plan_bytes`; an OSError there propagates (exit 3)."""
    _flag, value = done_mode(args)
    feature = int(value[1:])
    refusals: List[str] = []

    plan_text: Optional[str] = None
    plan_path: Optional[Path] = None
    try:
        plan_path = resolve_artifact(blueprint_dir, "PLAN.md")
    except ArtifactAmbiguityError as exc:
        forms = ", ".join(_shown(p) for p in exc.conflicting_paths)
        refusals.append(f"{_REFUSAL}more than one PLAN form: {forms}; remove all but one.")
    if plan_path is not None:
        if plan_path.is_file():
            try:
                plan_text = decode_plan_bytes(_read_plan_bytes(plan_path))
            except UnicodeDecodeError:
                refusals.append(f"{_REFUSAL}{_shown(plan_path)} is not valid UTF-8; make it "
                                "readable UTF-8 text.")
        elif mark:
            refusals.append(f"{_REFUSAL}no PLAN at {_shown(plan_path)}; --mark-done ticks the "
                            "PLAN's milestone row.")

    alias = None
    if plan_text is not None:
        alias = parse_implemented_by(plan_text, ValidationResult()).get(feature)

    spec_dir: Optional[Path] = None
    if alias is not None:
        refusals.append(f"{_REFUSAL}F{feature} is implemented by {display_safe(alias)}; its row is "
                        "ticked by hand once that repo's feature is Done, so it is not evaluated "
                        "here.")
    else:
        specs = walk_root / "specs"
        candidates = done_candidates(classify_entries(walk_root), feature)
        if not candidates:
            near = done_near_misses(specs, feature)
            if near:
                names = ", ".join(f"'{n}'" for n in near)
                refusals.append(f"{_REFUSAL}no spec directory for F{feature} under {_shown(specs)}; "
                                f"rejected as not a valid spec directory: {names}. Rename it to "
                                f"F{feature}-<slug>.")
            else:
                refusals.append(f"{_REFUSAL}no spec directory for F{feature} under {_shown(specs)}: "
                                f"not started (F{feature} has no spec directory yet).")
        elif len(candidates) > 1:
            names = ", ".join(f"'{display_safe(c.name)}'" for c in candidates)
            refusals.append(f"{_REFUSAL}more than one spec directory for F{feature}: {names}; "
                            "keep one.")
        else:
            spec_dir = candidates[0]

    if mark and plan_text is not None:
        if alias is None:
            row = _row_refusal(feature, plan_text)
            if row is not None:
                refusals.append(row)
        hashed = _hash_refusal(blueprint_dir, plan_text)
        if hashed is not None:
            refusals.append(hashed)
    return refusals, (spec_dir if not refusals else None)



# ---------------------------------------------------------------------------
# I11 — handle_done: the Done modes' one entry point
# ---------------------------------------------------------------------------

def _internal_error_line(mark: bool, feature: str, exc: BaseException) -> str:
    cls = type(exc).__name__
    if mark:
        return (f"internal error: {cls} while checking or ticking {feature}; this is not a "
                "verdict; the PLAN may already have been written, so check "
                f"{feature}'s milestone row before re-running, and report it if it repeats.")
    return (f"internal error: {cls} while checking {feature}; this is not a verdict; re-run, "
            "and report it if it repeats.")


def handle_done(args, blueprint_dir: Path, project_root: Optional[Path], *, mark: bool,
                classify_entries: ClassifyEntries,
                parse_implemented_by: ParseImplementedBy) -> int:
    """I11. `--check-done` / `--mark-done`: the argument check first, then
    the setup refusals, then the evaluation with the real gate runner and the
    report. Returns 0 (Done), 1 (not Done), 2 (argument error or setup
    refusal) or 3: any exception exits 3 with one `internal error:` line, so
    a crash never reads as a verdict (AD14). The argument check runs inside
    the guard (DEF-04); the exit-3 print is itself guarded (DEF-10)."""
    try:
        error = done_argument_error(args)
        if error is not None:
            print(error)
            return 2
        _flag, value = done_mode(args)
        feature = int(value[1:])
        bp = Path(blueprint_dir).resolve()
        pr = Path(project_root).resolve() if project_root else None
        walk_root = arch_find_project_root(bp, pr) or bp.parent
        refusals, spec_dir = done_setup_refusals(
            args, bp, walk_root, mark=mark, classify_entries=classify_entries,
            parse_implemented_by=parse_implemented_by)
        if refusals:
            for line in refusals:
                print(line)
            print(f"setup refusal: F{feature} not evaluated — {len(refusals)} refusal(s) above; "
                  "fix the named project state and re-run.")
            return 2
        if mark:
            # DEF-05: one raw read after the refusals and before evaluation;
            # the same bytes are the write's `expected_before`, so an edit
            # made while the gate runs is a ConcurrentEditError.
            plan_path = resolve_artifact(bp, "PLAN.md")
            raw = _read_plan_bytes(plan_path)
            plan_text = decode_plan_bytes(raw)
            row = find_milestone_row(plan_text, feature).row
        report = evaluate_done(spec_dir, walk_root, gate_runner=completion_gate_runner)
        for line in format_report(feature, report):
            print(line)
        done = is_done(report)
        if not mark:
            print(format_verdict(feature, report))
            return 0 if done else 1
        if row.ticked:
            tick = "already"
        elif not done:
            tick = "not-ticked"
        else:
            try:
                data = ticked_plan_bytes(raw, row, expected_text=ticked_plan_text(plan_text, row))
                write_bytes_atomically(plan_path, data, expected_before=raw)
            except PlanWriteError as exc:
                print(f"write failure: {exc}")
                return 2
            tick = "ticked"
        print(format_verdict(feature, report, tick=tick))
        return 0 if done else 1
    except Exception as exc:  # AD14: a crash never reads as a verdict
        shown = display_safe(str(done_mode(args)[1]))
        try:
            print(_internal_error_line(mark, shown, exc), flush=True)
        except (OSError, ValueError):
            pass
        return 3



# ---------------------------------------------------------------------------
# I13 — R6: PLAN validation's Done WARNs (AD8, AD9)
# ---------------------------------------------------------------------------

def _failing_phrase(numbers: List[int]) -> str:
    parts = [f"{n} ({CONDITION_LABELS[n]})" for n in numbers]
    if len(parts) == 1:
        return f"condition {parts[0]}"
    return f"conditions {', '.join(parts[:-1])} and {parts[-1]}"


def _check_feature(feature: int, ticked: bool, entries: SpecEntries, walk_root: Path,
                   bp: str, result: ValidationResult) -> None:
    """One non-delegated feature's R6 check. Ticked rows evaluate conditions
    1, 3 and 4 (no gate); unticked rows with one spec directory evaluate all
    four, the gate included (AD8). A directory with no `is_shipped` verdict
    draws no WARN."""
    candidates = done_candidates(entries, feature)
    if len(candidates) != 1:
        if ticked:
            head = f"F{feature} is ticked but its Done state cannot be determined: "
            if not candidates:
                specs = _shown(walk_root / "specs")
                tail = f"no spec directory for F{feature} under {specs}"
            else:
                names = ", ".join(f"'{display_safe(c.name)}'" for c in candidates)
                tail = f"more than one spec directory: {names} (see duplicate-feature-dir)"
            result.add("done-ticked-undetermined", False, head + tail, warn_only=True)
        return
    runner = None if ticked else completion_gate_runner
    report = evaluate_done(candidates[0], walk_root, gate_runner=runner)
    if report.shipped_verdict is None:
        return
    if ticked:
        failing = [c.number for c in report.conditions if c.status == "FAIL"]
        if failing:
            result.add("done-ticked-not-done", False,
                       f"F{feature} is ticked in ## Milestones but not Done: "
                       f"{_failing_phrase(failing)} fail. Details: validate_blueprint.py {bp} "
                       f"--check-done F{feature}", warn_only=True)
    elif is_done(report):
        result.add("done-unticked-done", False,
                   f"F{feature} meets the definition of Done; its milestone row is not ticked yet. "
                   f"To record it: validate_blueprint.py {bp} --mark-done F{feature} "
                   "(hash-neutral, no re-approval)", warn_only=True)


def emit_done_warns(content: str, entries: SpecEntries, implemented_by: Dict[int, str],
                    walk_root: Path, blueprint_dir: Path, result: ValidationResult) -> None:
    """I13. Add R6's `warn_only` Done checks to PLAN validation's result:
    `done-ticked-not-done`, `done-unticked-done`, `done-ticked-undetermined`,
    `done-specs-absent` and `done-check-error`. Delegated features are
    skipped. Raises no Exception: one feature's exception (a gate exception
    included) becomes its `done-check-error` and the rest are still checked;
    one outside the per-feature checks becomes a single run-level
    `done-check-error`, feature unknown. `SystemExit` and
    `KeyboardInterrupt` propagate. Adds nothing else and changes no status."""
    try:
        bp = _shown(blueprint_dir)
        rows = milestone_rows(content)
        specs = walk_root / "specs"
        local = {f: r for f, r in sorted(rows.items()) if f not in implemented_by}
        ticked = [f for f, r in local.items() if r.ticked]
        specs_absent = bool(ticked) and not specs.is_dir()
        if specs_absent:
            names = ", ".join(f"F{f}" for f in ticked)
            result.add("done-specs-absent", False,
                       f"{_shown(specs)}/ not found, so the Done state of ticked {names} is not "
                       "checked. Expected in a fresh clone, a CI checkout or a project that "
                       "git-ignores specs/; otherwise pass --project-root <dir holding specs/>",
                       warn_only=True)
        for feature, row in local.items():
            if row.ticked and specs_absent:
                continue
            try:
                _check_feature(feature, row.ticked, entries, walk_root, bp, result)
            except Exception as exc:
                result.add("done-check-error", False,
                           f"F{feature}'s Done state could not be checked: {type(exc).__name__}. "
                           "PLAN validation is otherwise unaffected. Details: "
                           f"validate_blueprint.py {bp} --check-done F{feature}", warn_only=True)
    except Exception as exc:
        result.add("done-check-error", False,
                   "The Done state of the features in ## Milestones could not be checked "
                   f"(feature unknown): {type(exc).__name__}. PLAN validation is otherwise "
                   "unaffected.", warn_only=True)
