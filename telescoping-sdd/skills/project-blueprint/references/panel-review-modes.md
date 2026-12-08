# Panel Review — Modes (lightweight, panel skip, gate change requests)

> **Loaded on demand.** A situational sub-reference of `panel-review.md`. Load it only when: the user opts into a single-pass review (lightweight mode) or the project's persisted posture is `vibe` (`panel-review.md` § Rigour posture), a change is mechanical enough to skip the panel (when to skip the panel), a change request arrives at the review gate (handling change requests at the review gate), or a pass after a loop's first is about to be dispatched, which is scoped by default (scoped late pass). Every pass after a loop's first needs this file's scoped late pass section; the rest of the normal loop, panelists, format contract, and Synthesizer Self-Check all live in `panel-review.md`.

## Lightweight Mode (single-pass panel)

The default loop — drafting subagent (≤5 self-review passes) plus a ≤5-pass convergence panel of three personas, with strict-bar, halt-and-rescope, and the exit cross-check layered on — is calibrated for **substantial, long-lived, multi-feature work**: a blueprint other people will build a whole project against, that will be re-entered and amended, where a missed contradiction or unmet goal is expensive to discover late. On a small single-component project, a throwaway prototype, or an exploratory spike, that machinery is disproportionate — the strict-bar/halt/cross-check apparatus exists to *reach* convergence on rich documents, and there is little to converge on.

For those cases the user may opt into **lightweight mode** (a persisted `vibe` posture also selects it; `panel-review.md` § Rigour posture): one panel pass, then exit. This is distinct from `## When to Skip the Panel` below — skip is gated on *mechanical re-edits* of an already-reviewed artifact and explicitly cannot apply to a fresh draft; lightweight mode is the opposite, a single *genuine* panel pass on a fresh small artifact. The default stays the full loop; lightweight mode is **opt-in only** and never auto-selected from the work's size; a persisted `vibe` posture selects it (`panel-review.md` § Rigour posture).

**When it fits (the user says so, or the persisted posture is `vibe`):** the user describes the work as small, throwaway, exploratory, a prototype/spike, or a single-component project, and explicitly asks for a lighter review (e.g. "this is a throwaway prototype, do a light review", "single-pass panel", "lightweight mode"). If the user hasn't said the work is small and the persisted posture is not `vibe`, run the full loop. If you believe a nominally-small project is actually load-bearing (it will spawn many features, it commits a Cross-Feature Contract, it is the foundation other work depends on), say so and recommend the full loop before accepting the opt-in.

**The single pass:**

1. Run **one** NORMAL panel pass exactly as `## The Loop` steps 1–4 describe — same three panelists, dispatched together, synthesized in-thread, each concern disposed (`Addressed` / `Deferred → <target>` / `Sealed` / `Accepted as risk` / `User input needed`), every row written to `### Latest pass detail`. Phase 2/3 concern tagging still applies. The pass runs the condenser and the check as step 2 says.
2. Run the **Synthesizer Self-Check** (`panel-review.md § Synthesizer Self-Check`) against the fixes — this is *not* skipped; it is the cheap catch for synthesizer-introduced regressions and stays mandatory in lightweight mode.
3. Archive the pass with `python <shared-script-path>/archive_pass.py <artifact> --phase <N>` (add `--terminal` for the terminal Phase-3 artifact `PLAN.md`). No special flag exists for lightweight mode — it is an ordinary NORMAL archive; the single Trajectory row is the audit trail.
4. **Exit to validation regardless of remaining HIGHs.** Do not loop. Before exiting, surface any unresolved HIGH concerns to the user in one line each so the lighter bar is an informed choice ("Lightweight pass left 2 HIGH concerns unresolved: … — proceed to approval, or switch to the full loop?"). `User input needed` rows must still be resolved before validation can pass — lightweight mode does not relax the validator.

**What lightweight mode turns off:** the convergence loop (no second pass to drive HIGHs to zero), the strict-bar trigger and STRICT-BAR mode, the exit cross-check, and the 5-pass cap (there is only one pass). The `STRICT-BAR-SIGNAL:` advisory `archive_pass.py` may emit after the archive is informational only here — do not act on it.

**The priced-edit rule does not apply here** (`panel-review.md § The Loop`, step 8): lightweight mode is not a convergence exit — the loop is switched off after a single pass — so a row disposed `Addressed` on that pass does not make it non-terminal.

**Approval after a lightweight exit.** If the single pass did not converge, the artifact's first `--approve` is refused by the convergence gate; the route out is the convergence override (`--override-convergence "<reason>"`), a user decision the validator records in the artifact's `## Approval` section.

**What it keeps:** the drafting subagent and its self-review, your own re-review and any cross-doc consistency check, the full disposition vocabulary, the Synthesizer Self-Check, the format contract for `## Panel Review`, validation, and the human approval gate. The halt-and-rescope *disposition* is still available on the single pass — if the one pass surfaces a fundamentally-wrong scope (or an `[upstream]` tag in Phase 2/3), present the halt summary from `## Halt and Re-scope Exit` rather than waving it through; a project too big to review lightly is exactly the signal lightweight mode must not suppress.

**Mid-stream and re-approval interaction:** lightweight mode governs only the *fresh-artifact* panel. Re-Approval After Edits and mid-stream entry (their upstream panel re-review step) are governed by their own flow in `references/hash-and-cascade.md` and are unaffected; a small artifact's later edits still route through that flow normally.

## When to Skip the Panel

If the only edits since the last panel pass are **mechanical** — string substitutions, file moves, validator-driven changes, or removed-already-decided content with no new semantic content — replace the panel with an automated lint check. Lint-class work doesn't need a design review; running a full panel on a sed cleanup wastes cycles and risks the panel objecting to phrasing artifacts of the cleanup itself.

**A skipped pass is never the pass a loop exits on** (`panel-review.md § The Loop`, step 8, *The priced-edit rule*): the skip records a mechanical edit no panelist read, which is exactly the property that rule protects. This changes neither `--skip`'s semantics nor step 8's **What the skip forfeits.** clause.

**Mechanical vs. not:**

| ✅ Mechanical (eligible to skip)                     | ❌ Not mechanical (run panel)                  |
|------------------------------------------------------|------------------------------------------------|
| Rename throughout the doc                            | Add or remove a goal / constraint              |
| Fix typos, formatting, table alignment               | Reword to change intent                        |
| Drop sections already deferred to a later artifact   | Restructure features (split / merge / collapse) |
| Apply validator-flagged edits                        | Change a dep-table edge or milestone scope     |
| Cross-reference cleanup after a rename               | Add or remove a feature                        |

**Skip flow (no user gate; the Trajectory row is the audit trail):**

1. Synthesizer applies the fix and declares the change category: `Mechanical: <reason>` (e.g., "rename F26 → F26.1, 15 occurrences").
2. **Lint runs automatically:**
   - Run the validator (`<script-path>/validate_blueprint.py`) — must pass.
   - `grep` for sed-damage patterns: tautologies (e.g., `F26 + F26`, `F26/F26`), orphaned references (`see §X` where §X has been removed), unbalanced markers.
   - Synthesizer self-reads the diff — every changed line must be traceable to the declared rule. If any line introduces new semantic content, the change isn't mechanical; abort the skip and run a panel.
   - Cross-doc consistency — references in sibling artifacts (e.g., `SCOPE.md`, `ARCHITECTURE.md`, `PLAN.md`) still resolve.
3. **If lint fails:** auto-fall-back to a normal panel pass. The lint failure means the declaration was wrong.
4. **If lint passes:** invoke `python <shared-script-path>/archive_pass.py <artifact> --phase <N> --skip "<reason>"` to record a skipped row in `### Trajectory` (all count columns dashed; Notes set to `skipped (mechanical: <reason>)`). No confirm prompt — the trajectory row is the audit trail. A skipped pass dispatches no panelist, so it runs neither the condenser nor the check. (For the terminal Phase-3 artifact `PLAN.md`, add `--terminal` to the command above — `archive_pass.py` hard-rejects that filename without it; see the Terminal-archive invocation in `## The Loop`, step 6.) Proceed to the next pass (or to validation if convergence is met).

**User override (out-of-band, optional):**
- *Pre-empt:* user instructs "run a panel even though this is mechanical" before the pass starts (e.g., for fragile areas where they want extra eyes).
- *Retro-challenge:* user questions a recorded skip after the fact and requests a panel pass on the affected change.

**What the synthesizer must NOT do:**
- Skip without declaring the change category (no silent skips).
- Skip when the change is partly mechanical and partly semantic — split into two passes (mechanical first, semantic second).
- Skip when the synthesizer self-check flagged a new issue that wasn't fixed.
- Skip without lint actually running.

## Handling change requests at the review gate

The phase docs end with **"Stop and ask the user to review `<artifact>` before proceeding"** (`phase-{scope,architecture,plan}.md` § Validation and approval). The common case at that gate is the user reading the presented artifact and saying *"no, change X"* **before** approving. This is still a panel-relevant change, so it routes back into the loop above — it does **not** get applied silently and re-presented.

The artifact has **not been approved yet**, so it has no content hash. This is the load-bearing difference from `hash-and-cascade.md § "Re-Approval After Edits"` (which fires only on an *already-approved* document): there is **no re-stamp and no downstream cascade** at the pre-approval gate. You just incorporate the change, re-converge the panel, and re-present. (`Re-Approval After Edits` is the post-approval analogue — same idea, but it adds the hash re-stamp and the consistency-check cascade because approved downstreams may now be measured against stale upstream content.)

**Route by the size of the requested change** (the same trivial-vs-substantive cut the loop already uses):

| Requested change | Route | Records a Trajectory pass? |
|---|---|---|
| **Substantive** — adds/removes/reshapes a goal, constraint, requirement, AC, scope boundary, component, dependency edge, or any intent-bearing content | Treat as a new panel-relevant change. Re-enter the loop: apply the change (**re-drafting via the phase's analyst agent — mandatory for all substantive gate-change requests**, per the delegation brief in `references/hash-and-cascade.md` § "Revise the downstream"; the scope-verify + content-preservation check applies before re-stamp), then run a fresh panel pass (§ The Loop). | **Yes** — a normal NORMAL pass via `archive_pass.py <artifact> --phase <N>`. |
| **Trivial wording** — typo, phrasing, formatting, or other change with no new semantic content | Apply as a synthesizer fix, then run the **Synthesizer Self-Check** (`panel-review.md § Synthesizer Self-Check`) against it. If the Self-Check stays clean (nothing in (a)/(b)), it is mechanical and **panel-skip-eligible** under `## When to Skip the Panel` — record a skipped Trajectory row, do not run a full panel. | **Yes** — either a NORMAL pass or a `--skip` row; never a silent edit. |

**Rule of thumb:** if the change could alter what a panelist would say (a goal, a constraint, a component, a contract, a boundary), re-run the panel. If it only changes how existing intent is *worded*, it is a candidate for the panel skip — but the Synthesizer Self-Check decides: a "wording" change that the Self-Check finds touches a contract or an implementability claim is no longer trivial, and the skip aborts to a full panel (per `## When to Skip the Panel`, "abort the skip and run a normal panel pass").

**Either way, the change is recorded as a Trajectory pass** — it is another panel-relevant change to a not-yet-approved artifact, so it counts against the 5-pass cap exactly like any other pass (a skip is still a loop iteration). Dispose any concerns it surfaces with the normal vocabulary (`Addressed` / `Deferred` / `Sealed` / `Accepted as risk`). Then re-present the updated artifact at the same gate. Only when the user approves does the phase run its validator (`validate_blueprint.py --approve <phase>`) and stamp the first content hash — at which point any *later* edit becomes a `Re-Approval After Edits` event, not a gate change request.

**What the synthesizer must not do:** apply a gate change request silently without a Trajectory row (no audit trail); re-stamp or run a cascade (no hash exists yet — those belong to the post-approval flow); or treat a substantive scope/requirement change as trivial to avoid a panel pass.

## Scoped late pass (manually scoped)

On every pass after a loop's first, the dispatch is scoped by default, for an artifact of any size. From the previous pass's work-list rows and the drafting agent's return, the orchestrator writes a scope brief that names what changed since the previous pass and what is settled: the changed regions, and optionally specific facts an earlier pass established so they are not re-derived. Panelists then **self-select depth** against that scope. That self-selection is the saving; the brief does not say how much of the unchanged body to read.

**Dispatched unscoped instead:**

- the previous pass raised two or more HIGHs;
- a loop's second pass dispatched with less than the full roster, for any reason, so pass 2 is never both tapered and scoped;
- a STRICT-BAR pass;
- a cross-check pass;
- a pass the user asked to have reviewed in full;
- after a context reset, when you hold neither the previous pass's work-list rows nor the drafting agent's return.

From pass 3, a tapered pass is also scoped unless another exception applies. A pass dispatched unscoped under one of these exceptions says which one in its summary.

**What the brief carries.** For each fix the previous pass applied, the brief names the new claim or rationale that fix introduced, as the likeliest place for the next findings. The brief names the `### Sealed dispositions` and `### Deferred dispositions` lists as suppression inputs to read, as every dispatch does. A clean result is an acceptable answer for a scoped pass. The brief says so.

**Summary and disposal.** A scoped pass's summary ends with the line `This pass was scoped; say "full read next pass" to have the next pass reviewed in full.` A request made there is honoured on the next pass. Under the scope, a finding outside the changed regions is disposed under step 8's priced-edit rule like any other; one that belongs to a later phase is accepted with a `Defense:` that names its downstream owner, not disposed `Deferred`. A scoped pass runs the condenser and the check as `panel-review.md` § The Loop step 2 says; the scope governs what panelists read, not how their findings are synthesized.

A specimen of the orchestrator's message:

> Changed since pass 3: § Interfaces and DM4. Settled: the route count (pass 2), the regression list (enumerated pass 3). Read what you judge necessary.

**Evidence condition.** The orchestrator may pre-load evidence it **already holds** from having applied the fixes — supplying evidence is structural (it is context), not behavioural (it is not depth). Only what is already held. Gathering evidence *specially* in order to pre-load it moves verification onto the main thread and forfeits the saving entirely.

**Fresh-context corollary.** An orchestrator resuming a mid-loop artifact after a **context reset** holds no such evidence, so it supplies none — and must not go and gather some in order to have something to pre-load. A fresh context makes that the default temptation rather than an unusual one.

**Scope, not bar.** This sanctions the **scope** a panelist is pointed at, never the **severity bar** it applies. Raising the bar is a different and already-shipped mode, user-requestable at any pass — see `panel-review-convergence.md` § Strict-Bar Convergence Mode, which carries an exit cross-check that a hand-rolled bar-raise does not.

**Backstops are unchanged.** Every existing backstop still applies — in particular the **Synthesizer Self-Check**, which reviews the delta every pass regardless of how deeply the panel read.

### What must never be added (the obligation test)

The discriminator for any future edit to this section: **a clause that removes work is admissible; a clause that creates an obligation is not.** A clause that creates an obligation rebuilds precisely the cost this mode exists to remove. Apply that test before adding anything here.

Four shapes are therefore prohibited:

- **No depth prescription.** Never direct a panelist to read at full depth, or to any other prescribed depth. It converts a permission into a mandate, which is the whole cost back.
- **No read-through floor** for the unchanged remainder, at any non-zero value. A floor is a mandate wearing a smaller number.
- **No tool-call budget.** It measures the wrong thing, and is satisfied by a panelist that reads less carefully in fewer calls.
- **No escalation hatch** — no needs-verification route handing work back to the orchestrator. It relocates verification onto the main thread, the most expensive context available, and is unenforceable on a stateless agent besides.

**The withdrawn-attempt record.** A mechanized form of this idea was built here and then withdrawn, after an A/B dogfood measured it *increasing* panelist tool-use — attributed to exactly the full-depth mandate and non-zero read-through floor prohibited above. A reviewer proposing a safety clause here is proposing to re-run that experiment.
