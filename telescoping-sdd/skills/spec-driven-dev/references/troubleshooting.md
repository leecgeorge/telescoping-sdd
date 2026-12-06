<!--
SHARED REFERENCE — keep in sync with the project-blueprint copy at
skills/project-blueprint/references/troubleshooting.md. Edits to shared entries must be mirrored in BOTH copies.

Intentional asymmetries vs the sibling (do NOT "sync" these away):
- Troubleshooting topics are skill-specific: each copy lists problems for its own phases (blueprint: scope/architecture/feature-sizing; spec-driven-dev: tasks/design/acceptance-criteria/requirement-coverage) — extra or differently-named sections are expected.
- Phase names + artifact filenames swap per skill (Scope/SCOPE.md/validate_blueprint.py vs Specify/spec.md/validate_spec.py, etc.).
- The "Validator shows warnings" entry lists spec-driven-dev-only advisory categories (type hints, test names, unresolved markers); blueprint intentionally has none.
- The shared "concern belongs in a later phase" entry cites each skill's real panelist (ops-reviewer for blueprint, testability-reviewer for spec-driven-dev; delivery-manager in both).
- The no-deferral fallback names the terminal Phase-3 artifact: PLAN.md / "last blueprint phase" vs tasks.md / "last artifact phase".
Otherwise the copies differ only cosmetically (terminology mapping, example wording).
-->

# Troubleshooting

## Spec validation fails

- **Cause:** Missing required sections in spec.md
- **Solution:** Run `validate_spec.py` to see which sections are missing, then add them

## Tasks are too large

- **Cause:** Task touches too many files or has unclear boundaries
- **Solution:** Split into smaller tasks, each with a single clear outcome

## Requirements change mid-implementation

- **Cause:** New information or feedback during development
- **Solution:** **Triage first** (`SKILL.md` § "Mid-implementation discovery"): a *major* deviation halts and backports immediately; a *minor* one is logged and deferred. **Caught-late** (you already wrote deviating code): implement to a stable point, then **backport** — edit the single highest-affected upstream (`spec.md`) and run *Re-Approval After Edits*; the cascade reconciles `design.md`/`tasks.md` and *produces* the task reconcile (mark superseded tasks `Withdrawn` with a `- **Withdrawn:** <reason>` line, add replacements) — don't hand-edit those ahead of it (a hand-edit races the cascade and silently no-ops it). **Catch-early** (preferred when achievable): notice before writing the deviating code, edit `spec.md` first, let it cascade, then implement. Either way edit only the highest-affected document — never co-edit the chain (`hash-and-cascade.md` § "Single-entry-point rule").

## Spec keeps changing before the design is written

- **Cause:** Requirements are not yet well understood
- **Solution:** Spend more time in Phase 1. Use the Open Questions section to capture unknowns. Do not move to Design until the user confirms the core requirements are stable.

## Design flaw discovered mid-implementation

- **Cause:** The design made an assumption that turned out wrong
- **Solution:** **Triage first** (`SKILL.md` § "Mid-implementation discovery"): a *major* deviation halts and backports immediately; a *minor* one is logged and deferred. **Caught-late** (the wrong assumption is already in code): implement to a stable point, then **backport** — edit the single highest-affected upstream (`design.md`) and run *Re-Approval After Edits*; the cascade surfaces the `tasks.md` mismatch and the reconcile (mark invalidated tasks `Withdrawn` in the summary table with a `- **Withdrawn:** <reason>` line, tick their task headings, add replacement tasks) is *produced by the cascade*, not a pre-emptive hand-edit. **Catch-early** (preferred): edit `design.md` before building further on the wrong assumption, let it cascade, then implement. Edit only the highest-affected document — never co-edit the chain (`hash-and-cascade.md` § "Single-entry-point rule").

## Tests pass but acceptance criteria feel wrong

- **Cause:** Acceptance criteria in the spec don't fully capture the intended behavior
- **Solution:** **Triage first** (`SKILL.md` § "Mid-implementation discovery"): a *major* deviation halts and backports immediately; a *minor* one is logged and deferred. The fix is in the upstream, not the code: **backport** by refining the GIVEN/WHEN/THEN blocks in `spec.md` (the single highest-affected document) and running *Re-Approval After Edits* — the cascade ripples the change to `tasks.md` and *produces* the task/test revision as surfaced divergence, rather than you hand-editing `tasks.md`. Prefer catching this early (sharpen the AC before the tests encode it); when caught late, backport and then let the cascade reconcile. Never co-edit the chain (`hash-and-cascade.md` § "Single-entry-point rule").

## Validator shows warnings but no failures

- **Cause:** Advisory checks (type hints, test names, unresolved markers) found issues that don't block progress
- **Solution:** Review each WARN item. Fix if easy, otherwise note as a follow-up. Warnings don't block approval but may indicate incomplete work.
- **Limits worth knowing:**
  - `--heading-diff` counts ATX headings only, so a dropped Setext heading (text underlined with `=` or `-`) is not reported.
  - A `- [ ] Q<n>:` line gates even inside a fenced block or an HTML comment, because that rule reads the unmasked text; an unlabelled unchecked item inside an HTML comment in `## Open Questions` does not count.
  - On an approved `tasks.md`, an embellished `**Acceptance Criteria:**` marker, a `**Dependencies:**` value that is not a bare list and a summary-table mismatch are WARNs, not FAILs, and any recorded hash counts as approval, matching or not, so that downgrade is not an integrity signal.
  - A fence nested four or more spaces under a list item is not masked, so a marker or task-shaped line inside it is read as prose.
  - A missing heading whose text holds a backtick, for example `` ### R3: The `x` flag ``, is quoted in a double-backtick span with one space inside each end, `` HEADING-DIFF: missing ### R3: The `x` flag ``, as CommonMark requires for a span that holds a backtick (the two padding spaces are stripped, so the span's content is exactly the stdout line).

## Requirement not covered by any task

- **Cause:** A requirement from spec.md has no corresponding task in tasks.md
- **Solution:** The validator will warn about uncovered R-numbers. Add tasks to cover each missing requirement, or update the spec to remove requirements that are no longer needed.

## Panel keeps raising the same concern across passes

- **Cause:** The auto-fix didn't actually resolve the concern — the panel sees the same issue on the next pass.
- **Solution:** Stop the loop and ask the user. Either the fix was too shallow (apply a deeper one), or the concern is a judgment call that needs user input, or the concern should be `Accepted as risk`.

## Panel review hits the 5-pass cap with unresolved HIGH concerns remaining

- **Cause:** The panel and auto-fix loop is producing new HIGH-severity concerns every pass without converging. MEDIUM/LOW concerns alone do not trigger this — the loop exits on zero *unresolved* HIGHs — HIGHs other than those dismissed with a recorded `Defense:` — even if MEDIUM/LOW polish remains.
- **Solution:** Ask the user to decide, naming each option's cost: continue reviewing (another pass of up to the full roster; the cap counter resets, so the question does not return for 5 more passes), simplify or delete the passage the HIGHs keep landing in (one drafting dispatch, then the next pass reviews the result; the counter keeps counting), or move on (no further pass; each remaining HIGH stands as a known risk or, where a downstream artifact exists, is deferred to a later phase). When no single passage stands out, omit the simplify-or-delete choice and say so. Do not silently extend past 5 passes.

## The loop exited but the last Trajectory row still shows a HIGH

- **Cause:** A sealed exit. Every HIGH that pass was disposed `Sealed` or `Accepted as risk` with a recorded `Defense:`, so none was unresolved and the loop exited. The Notes cell reads `converged (0 unresolved HIGH); sealed=<N>`. The HIGHs column keeps recording HIGHs *raised*, which is why the two disagree — by design.
- **Solution:** No action required; this is expected behaviour. To see why each was sealed, read the `Defense:` text in `### Sealed dispositions` (cumulative across passes and severities; each entry names its pass). To dispute a seal, re-open the panel loop and raise it with **new substantive evidence** — that is the one route step 1's suppression instruction leaves open; simply running another pass will not re-litigate it.

## Panel raises a concern that belongs in a later phase

- **Cause:** Expected — reviewers like `testability-reviewer` or `delivery-manager` sometimes surface concerns that belong downstream.
- **Solution:** Record the concern in `### Latest pass detail` with disposition `Deferred → <TARGET.md>` and move on. The downstream phase's panelists will see the deferral when they read the upstream artifact. For `tasks.md` (the last artifact phase), deferral is not available — mark the concern as `Addressed` in-phase, `Sealed` (user-directed), or `Accepted as risk` (with `Defense:` in Notes).

## Downstream identifier in upstream artifact

You ran the validator on `spec.md` or `design.md` and saw a finding such as `spec.md must not contain a downstream task-identifier heading (T5 at line 12)` — a **FAIL** that blocks `--approve` — or `design.md has a bare downstream task-identifier reference (T3 at line 47)` — a non-blocking **WARN**.

- **Why it fires:** task numbers (`T<n>`) are assigned *downstream*, in `03_tasks.md` — not in a spec or design document. Numbering a task in an upstream doc points at a breakdown that does not exist yet; when tasks are later renumbered, the upstream doc silently goes stale. The guard catches that early.
- **Why a heading blocks but a bare token only warns:** a line-start heading like `### T5: Setup` has no innocent reading in an upstream doc — it *is* a task breakdown, so it FAILs. A bare `T5` in running prose is often something else (a label, a local test-ID, an example), so it only WARNs and never blocks approval.
- **Tier asymmetry:** the SDD tier flags only `T<n>` (task IDs); the blueprint tier (`SCOPE.md` / `ARCHITECTURE.md`) flags only `F<n>` (feature IDs). The SDD tier never flags `F<n>` — your spec's own `**PLAN feature identifier:** F<n>` line is fine — and `03_tasks.md` itself is never scanned, since it legitimately mints `### T<n>:` headings.
- **What "backtick" means:** wrapping a token in backticks — `` `T5` `` — marks it as an inline code example, and the guard skips it. Use this only when you genuinely need to *show* the token as an example.
- **How to fix — pair the fix to what you have:**
  - A **heading** (`### T5: Setup`) → rename it in place and drop the number (`### Setup`); or, if the section really is the task breakdown, move it to `03_tasks.md`. A line-start heading cannot be backticked away.
  - A **bare reference** to a real downstream task → name the file or phase instead of the number (e.g. "see the Tasks phase" or "tasks.md").
  - An **example token**, or your document's own local label (e.g. a test-function ID) → backtick it (`` `T5` ``).


## Decline refused: obligations span more than one scope

You ran `validate_spec.py <dir> --decline-pending` and it exited 4 with "Refusing --decline-pending … span N scopes" (or "belong to the other tier").

- **Why it fires:** a decline never clears more than one scope's obligations. A *scope* is an artifact directory (`blueprint`, `specs/F1-x`). A root or parent target (`.`, `specs/`) reaches every directory below it, so it would clear reviews another session still owes. Nothing was cleared; `.sdd/pending-review.json` is byte-unchanged.
- **How to fix:** run the decline from each owning directory, using the command printed under each scope in the refusal. For a directory that no longer exists (a renamed or deleted spec dir), decline that one key from its nearest surviving ancestor with the per-key opt-in, `--decline-pending --decline-key=<key>` — this is a user decision; confirm before running. `--decline-key` must equal the marker key exactly and clears only that key.

## Pending elsewhere — not resolvable from here

`--run-state` lists a line "pending elsewhere — not resolvable from here: <scope> …".

- **Why it fires:** the marker holds an obligation owned by another artifact directory. It is informational: it does not block "all clear", and it is never declined from the directory you are driving.
- **How to fix:** nothing, from here. Surface it to the user; whoever drives that directory resolves it there (its panel, or a decline run from that directory). If the line says the owning directory no longer exists on disk, it gives the vanished-directory route (`--decline-key`, a user decision).

## Upstream binding superseded or unbound

Validation FAILs `<artifact> upstream binding current` naming an upstream and two hashes (a **superseded binding**), or WARNs that it has no upstream binding (**unbound**); `--run-state` shows an `upstream-drift` obligation or "all clear (upstream binding unverified)".

- **What a binding is:** each approval of a downstream (design/tasks, ARCHITECTURE/PLAN) records the stamp of every upstream it was approved against, as ``- **Upstream binding:** `<name>` @ `<hash>` `` lines in `## Approval`. A binding records only that the approve ran against that upstream hash — not that anyone reviewed the pair.
- **Superseded:** the upstream was re-approved after the downstream. That includes an upstream re-approval with no reviewed-content change, such as a seal-promotion re-stamp. Run the consistency check against the current upstream, then re-approve the downstream (`--approve <phase>`), walking the chain top-down — each re-approval supersedes the bindings below it, so expect further FAILs until the walk reaches the bottom. A clean re-approval opens no pending-review obligation.
- **Unbound:** the downstream was approved before bindings existed (a one-time backlog after upgrading). It never blocks. Bind it the same way: consistency check, then `--approve <phase>`, top-down.

## Convergence gate refused a first approval

`--approve <phase>` FAILs `<artifact> convergence gate` on an artifact's first approval (no prior stamp). `--force` does not bypass it.

- **Why it fires:** the pass that closed the panel loop does not meet the exit predicate: no converged stamp, an `Addressed` or `Deferred` count above 0, a strict-bar sequence fault (a strict-bar closing pass, or a NORMAL pass after a strict-bar pass — usually a missing `--cross-check` stamp), a Halt-and-re-scope disposition, no converged panel pass recorded at all, or content edited after the closing pass (`edited-after-pass`, checked through the row's provenance token `prov=<hash>`).
- **How to fix:** run another panel pass and archive it. For a mechanical edit made after the pass (typo, renumbering), record it with `archive_pass.py <artifact> --phase <N> --skip "<what changed>"` instead — only per `panel-review-modes.md` § When to Skip the Panel. To accept a lighter bar knowingly, approve with `--override-convergence "<reason>"` — this is a user decision; confirm before running; the reason is recorded in `## Approval`.
- **Legacy rows:** a closing row archived before provenance tokens existed is **legacy**: the gate only WARNs on it and runs no freshness check. Size the whole backlog read-only with `validate_spec.py <dir> --audit-convergence`, which reports every approved artifact as converged, overridden, unconverged or with no converged panel pass recorded, plus a `legacy` label.

## Dangling AC label

Validation FAILs `<file> AC labels resolve` listing `AC-<r>.<n>:<line>` pairs.

- **Why it fires:** the file cites an AC label that `spec.md` does not define. A definition is an unindented line-start list item whose first token is the bold label, e.g. `- **AC-1.2**` (trailing text allowed); only `spec.md` defines labels. A citation is any word-bounded `AC-<r>.<n>` token outside fenced blocks (backtick or tilde), inline code spans, the definition's own leading bold token, and the whole `## Panel Review` section (it holds history that cites since-renumbered labels).
- **How to fix:** define the label, fix the citation, or — for a deliberate reference to another feature's label — quote it in a code span (`` `AC-2.6` ``). That fix is a mechanical edit eligible for `panel-review-modes.md` § When to Skip the Panel. A `spec.md` that defines no labels never FAILs: a citation there only WARNs, as illustrative. The check verifies only that a label exists, not that it is the right one.

## Completion gate is slow, skipped the existence check, or left no verdict

`--completion-gate` ran slowly, reported a test "Not found" that exists, FAILed with "R5: completion-gate not run", or its log ends without a verdict line.

- **What is not searched:** below the search root, the R5 existence check skips virtual environments (`.venv/`, `venv/`, and any directory holding `pyvenv.cfg`), `node_modules/` and `.git/`. When the search root is inside a git work tree, it also skips git-ignored directories. A git-ignored directory that holds a tracked file is still searched, but its untracked ignored subdirectories are not. A git-ignored file in a searched directory is still read. When the search root is itself git-ignored, no git-ignored directory below it is skipped, and the `Not searched:` line says why. When the ignore rules could not be determined (git missing, failing or too slow), git-ignored directories are searched and the `Not searched:` line names the cause and the next step. A test defined only in a directory not searched is reported "Not found"; if it really lives there, re-run with --project-root naming that directory.
- **Where the stack comes from:** the gate resolves the stack from the spec's project, as plain validation does: `--language`, then `.sdd/architecture.json`, then markers. --project-root only sets where tests are searched. When the --project-root directory holds a config or marker for another stack, the gate prints one `Stack: --project-root disagrees with the spec's project` WARN, which names what disagrees and the command to persist that stack if it is the right one. A smaller --project-root no longer needs --language: earlier releases resolved the stack from --project-root, so a root holding no config or marker silently skipped the check.
- **Fallback FAIL against explicit `generic`:** with no `--language`, no usable `.sdd/architecture.json` and no python or java marker reachable from the spec's project, the stack fell back to generic. If tasks declare tests, that is a FAIL (`R5: completion-gate not run — stack fell back to generic`), because earlier releases passed it as skipped and an unchecked gate could pass. The FAIL names any config it found but could not use and prints a `--set-language` command; run it (or pass `--language` for one run, choosing `generic` if the project is neither python nor java) and re-run. By contrast, an explicit `generic` is a skip-PASS: `--language generic` or a persisted `generic` config passes and reports how many declared tests it did not check.
- **Reading the result:** on a finished run, the verdict is the last line of stdout (`Completion gate passed.`, `... passed with warnings ...` or `... failed ...`), with any `RESET-CHECKPOINT:` line just above it. Each line is printed as soon as it is known, so a killed or interrupted run keeps the lines it reached and has no verdict. A log with neither a verdict nor a named guard error is unfinished: treat the gate as not run. Argument guard errors and tracebacks go to stderr, so telling the two apart needs stderr as well as stdout.
- **Audit counts and missing tests:** on a python or java stack the gate re-surfaces the `tasks.md R4 test-exempt overrides` and `tasks.md cross-reference test delegations` audit counts, so test-exempt and delegated tasks are visible at the gate. A declared test that is not found is WARN by default: surface it and let the practitioner decide (write the test, or accept a known boundary such as a renamed function). Add `--strict-r5` to make it a FAIL (exit 1) that blocks the gate. Non-code tasks, R4-override tasks and cross-reference tasks declare no test of their own, so R5 does not check them.
- **Blocked and withdrawn tasks:** the gate lists each `Blocked (environment)` task in one `tasks.md blocked task listed` WARN, last among its checks, naming its owner, re-evaluation trigger, capability tested and any declared test not yet written. The run passes with warnings, so Phase 4 can close with blocked tasks, but the feature is not shipped until each blocked task is `Done` or `Withdrawn`. To hand a permanently blocked task to another feature, withdraw it: `- **Withdrawn:** handed on to F7, which owns the GPU runner`. Recording `Withdrawn` or `Blocked (environment)` is a substantive edit, re-stamped with plain `--approve tasks`, not `--approve tasks --task-tick`. A withdrawn task's declared tests are not looked up, so a test delegated by cross-reference to a withdrawn task is not existence-checked.
- **Node-ids and renamed tests:** the existence lookup matches a node-id's test name only (`tests/test_cache.py::TestCache::test_hit[case-1]` looks up `test_hit`); it never checks the class or the file. A test that is not found but whose name begins another definition, such as `test_x` beside `test_x_no_cache`, gets a possible-rename hint; it may be a sibling test, so the hint never changes the result.
