---
name: project-blueprint
description: Guides project planning from scope through architecture to implementation plan. Use when user says "plan a project", "create a blueprint", "project blueprint", "scope a project", "architect a project", or "plan a new project". Walks through three phases — Scope, Architecture, Implementation Plan — with human review gates between each phase.
metadata:
  status: stable
---

# Project Blueprint

> **Status: Stable** — ready for day-to-day use.

A structured workflow that produces project planning documents before any feature development begins. Defines what the project is, how it's structured, and what order to build it in.

## Overview

Every project blueprint follows three gated phases (Scope, Architecture, Implementation Plan), plus an optional fourth Business Brief render step. **Always get user approval before moving to the next phase.**

1. **Scope** — Define what we're building and why (`SCOPE.md`) — drafted by the `telescoping-sdd:project-spec-analyst` agent
2. **Architecture** — Design how it fits together (`ARCHITECTURE.md`) — drafted by the `telescoping-sdd:project-architecture-analyst` agent
3. **Implementation Plan** — Break it into features and sequence them (`PLAN.md`) — drafted by the `telescoping-sdd:project-plan-analyst` agent
4. **Business Brief** — Optional. After PLAN approval, offer to render the three approved documents as self-contained HTML for stakeholder consumption.

**Each approval gate is a safe context-reset checkpoint.** Once a phase is approved, the orchestrator **offers a context reset** here — its decisions are durable on disk, so you can reset the context (`/clear`, `/compact`, or a fresh session) to cap window growth, then run `validate_blueprint.py blueprint/ --run-state` to rehydrate current phase / approval / hash / obligation state in one read-only screen. The offer is gate-triggered and non-blocking — accept or decline it; it is never automatic or forced. First confirm the phase's `## Approval` box is ticked and your conversational decisions are written into the artifact (a reset drops un-written nuance; not safe mid-panel-loop). Full doctrine: `references/workflow-overview.md` § "Context Management — Resetting at Gates".

All blueprint documents live in `blueprint/` at the project root.

Read `references/workflow-overview.md` for a quick-reference diagram of the full process.

### When to use this — and when a lighter path fits

The full three-phase loop is calibrated for **substantial, long-lived, multi-feature projects** — a blueprint that spawns many features and gets re-entered and amended. For a **small single-component project, a throwaway prototype, or an exploratory spike**, that's disproportionate. If the user says the work is small/throwaway and asks for a lighter review, run the panel in **lightweight mode** (one pass, dispose, self-check, archive, exit — no convergence loop, no strict-bar/halt/cross-check). Default stays the full loop; lightweight mode is opt-in, or selected by a persisted `vibe` posture (`references/panel-review.md` § Rigour posture). See `references/panel-review-modes.md` § "Lightweight Mode (single-pass panel)".

### Path placeholders

The commands in this skill reference two distinct script roots:

* `<script-path>` resolves to the skill's own `scripts/` directory — under the plugin install root at `skills/project-blueprint/scripts/` (e.g., `~/.claude/plugins/cache/<marketplace>/telescoping-sdd/<version>/skills/project-blueprint/scripts/` for marketplace installs, or `<plugin-dir>/skills/project-blueprint/scripts/` for `--plugin-dir` dev mode).
* `<shared-script-path>` resolves to `telescoping-sdd/scripts/` — the plugin-wide shared scripts directory, sibling of `telescoping-sdd/skills/`. `<shared-script-path>/archive_pass.py` is the cross-skill panel-archiving tool shared with `spec-driven-dev`.

Running `validate_blueprint.py` is **required before a fresh artifact's first panel pass** (`--pre-panel <phase>`, `panel-review.md` § Pre-panel validation) **and when entering or resuming a workflow with existing approved artifacts** — plain validation detects post-approval edits made outside the current session that would otherwise leave the chain silently out of sync. (Edits Claude makes mid-session don't need the validator to detect them — Claude already knows it edited the file. Both flows feed into the same handling — see "Re-Approval After Edits.") Running `archive_pass.py` is **required** between panel passes — it maintains `### Trajectory`, promotes `### Sealed dispositions`, and clears `### Latest pass detail` so the next pass starts cleanly.

### Phase shape (same every phase)

Each phase delegates to a specialist subagent, via the Agent tool, both the initial drafting AND substantial post-draft revisions of each artifact. Trivial out-of-loop edits stay orchestrator-direct; in-loop fixes go to the drafting agent (`references/panel-review.md` § Applying a pass's fixes); a substantial *out-of-loop* revision — a cascade fix, a panel-loop re-entry on a substantive gate-change, or an upstream backport — is delegated to the phase-correct analyst (see `references/workflow-overview.md` § Phase Summary for the decision line and `references/hash-and-cascade.md` § "Revise the downstream" for the delegation brief). For the *initial* draft, the agent writes to the artifact's target path using the `Write` tool and self-reviews it (up to 5 passes — fixing issues it can resolve, flagging others with `[TBD]`), returning a manifest. You (the calling Claude) then `Read` the artifact from disk, confirm it is non-empty, perform your own review, run any cross-document consistency check, then invoke a **panel review** (three personas; passes after a loop's first may run fewer — `references/panel-review.md` § Tapered roster) to stress-test the artifact for blind-spot and quality issues. The panel runs a review loop (auto-fix or ask the user, up to 5 passes). When the panel exits — i.e., a pass returns no HIGH-severity concerns other than those dismissed with a recorded `Defense:` (disposed `Sealed` / `Accepted as risk`) and disposed nothing `Addressed` — run validation and present the document to the user. The agent catches internal issues; the panel catches blind-spot and quality issues; you catch cross-document and conversation-context issues.

**The shared panel-review machinery — the loop, panelists, synthesizer self-check, concern tagging, and the format contract for `## Panel Review` — lives in `references/panel-review.md`; read it before running any phase's panel. The situational modes load on demand from two siblings: strict-bar convergence and halt-and-rescope exit in `references/panel-review-convergence.md`, and lightweight mode, panel skip, and gate change requests in `references/panel-review-modes.md`.**

## Artifact filenames and the ordering-prefix offer

This skill emits blueprint artifacts with a two-digit `NN_` ordinal prefix (`01_SCOPE.md`, `02_ARCHITECTURE.md`, `03_PLAN.md`) so a directory listing sorts in phase order. Resolution is **additive** — every validator and script accepts BOTH the bare and the prefixed form, so an existing project with bare filenames keeps working untouched.

**Interactive rename offer (at most once per directory per session).** When you enter the workflow on an existing project, assess whether to offer the hash-safe renamer:

1. **Run the gate:** `python <shared-script-path>/artifact_prefix.py --check blueprint/`. Offer the rename **only if** stdout is exactly `OFFER`. The gate prints `OFFER` only for a *mixed* (bare + prefixed) directory in an interactive, non-CI session; otherwise it prints `SUPPRESS` and you say nothing about renaming.
2. **Pending-review pre-check.** Before presenting the offer as actionable, confirm the directory has no open `.sdd/pending-review.json` obligation. If one exists, surface that pending obligation instead of the offer — the renamer refuses while a review is pending (a rename would orphan the relpath-keyed marker), so resolve or `--decline-pending` the review first.
3. **If you offer and the user accepts:** run `python <shared-script-path>/artifact_prefix.py blueprint/` (renames in place; file content is untouched, so no approval or content hash is invalidated).
4. **If the user declines:** reply with this reassurance verbatim — "No problem — the bare filenames work exactly as well; both forms are accepted everywhere, so the prefix is purely cosmetic ordering." Do **not** re-offer for that same directory again this session.

## Phase 1: Scope

Output: `blueprint/01_SCOPE.md`. Drafted by `telescoping-sdd:project-spec-analyst`.

Required sections: Problem Statement, Target Users, Goals, Non-Goals, Constraints, Success Criteria.

Panelists: `telescoping-sdd:user-advocate`, `telescoping-sdd:devils-advocate`, `telescoping-sdd:pragmatist`.

**Read `references/phase-scope.md` for the full Phase 1 workflow — drafting, self-review, panel, validation, and approval.**

## Phase 2: Architecture

Output: `blueprint/02_ARCHITECTURE.md`. Drafted by `telescoping-sdd:project-architecture-analyst`. Requires approved `SCOPE.md`.

Required sections: System Overview, Components, Component Interactions, Technology Choices, Data Architecture, External Dependencies, Risks.

Panelists: `telescoping-sdd:architect`, `telescoping-sdd:ops-reviewer`, `telescoping-sdd:security-reviewer`.

**Read `references/phase-architecture.md` for the full Phase 2 workflow — drafting, self-review, scope-architecture consistency check, panel, validation, and approval.**

## Phase 3: Implementation Plan

Output: `blueprint/03_PLAN.md`. Drafted by `telescoping-sdd:project-plan-analyst`. Requires approved `SCOPE.md` and `ARCHITECTURE.md`.

Required sections: Feature Breakdown, MVP Definition, Feature Dependencies, Implementation Order, Milestones.

Panelists: `telescoping-sdd:delivery-manager`, `telescoping-sdd:critic`, `telescoping-sdd:simplifier`.

**Read `references/phase-plan.md` for the full Phase 3 workflow — drafting, self-review, scope-architecture-plan consistency check, panel, validation, and approval. This is the last blueprint phase; concerns cannot be deferred forward.**

## Phase 4: Business Brief

Output: `blueprint/business-brief/scope.html`, `architecture.html`, `plan.html`. Requires approved `SCOPE.md`, `ARCHITECTURE.md`, AND `PLAN.md`.

**Optional and re-runnable.** Phase 4 renders the three approved blueprint documents as self-contained HTML for business-stakeholder consumption. After the user approves PLAN.md, present a clear yes/no prompt to the user: `Generate a Business Brief for stakeholders? [y/n]`. If the user answers `y`/`yes` (case-insensitive, whitespace tolerated), invoke the script below and report the three output paths. If the user answers `n`/`no`, exit Phase 4 gracefully and confirm the brief was skipped. For any other response, re-prompt.

If all three phase artifacts (SCOPE.md, ARCHITECTURE.md, PLAN.md) are already approved on entry, offer the Phase 4 prompt directly rather than re-entering Phase 1.

**First-time setup.** Phase 4 needs two pip packages — `markdown>=3.4` and `bleach>=6.0,<7.0` — that the rest of the skill does not. Install them once into the Python environment that will invoke the script:

```bash
pip install -r <script-path>/requirements.txt
```

Invocation:

```bash
python <script-path>/render_business_brief.py blueprint/
# Optional overrides:
python <script-path>/render_business_brief.py blueprint/ --project-name "Acme Q3 Initiative"
python <script-path>/render_business_brief.py blueprint/ --dry-run          # preview paths, write nothing
python <script-path>/render_business_brief.py blueprint/ --logo /path/to/logo.png  # custom branding
```

The script filters workflow-internal content (YAML frontmatter, Panel Review, Approval blocks, inline tags like `[SEAL-NN]`, content-hash stamps), renders the remaining markdown to clean HTML with inline CSS, embeds the Neon Ghost brand logo as a base64 data URL in each file's footer, and writes three self-contained files to `blueprint/business-brief/`. The output files are email-able / SharePoint-droppable / offline-openable — no external CSS, JS, fonts, or images.

**Read `references/phase-business-brief.md` for the full Phase 4 workflow — the prompt, re-running behaviour, the upstream approval guard, and the brand-logo asset.**

## Validation Rules

Before any document can be approved, it must pass validation:

1. **All required sections present** — Every section listed for the phase must exist in the document, including `## Panel Review`
2. **No unresolved items** — No `[TBD]`, `TODO`, `FIXME`, `???`, unchecked open questions (`- [ ] Q1:`), or panel concerns still in `User input needed` disposition
3. **No empty sections** — Each section must contain substantive content (including `## Panel Review` — populated `### Trajectory`, plus any `### Sealed dispositions` and `### Latest pass detail` rows produced during panel cycles)
4. **Previous phase approved** — Architecture requires approved scope; Plan requires approved architecture
5. **Hash integrity** — If a document is edited after approval, the hash is invalidated

## Handoff to Feature Development

Once the implementation plan is approved, each feature (F1, F2, etc.) in PLAN.md is ready to be developed using the spec-driven-dev workflow. Follow the implementation order defined in PLAN.md:

1. Pick the next feature from the implementation order
2. Use `/spec-driven-dev` to create a spec, plan, and tasks for that feature
3. Implement the feature
4. Move to the next feature

**Carry the declared stack across the seam (once, before the first feature).** `ARCHITECTURE.md` declares the project's stack via its `**Architecture token:**` field (`python` / `java` / `generic`). Persist it so spec-driven-dev resolves it instead of re-detecting the language per feature:

```bash
python <script-path>/validate_blueprint.py blueprint/ --write-arch-config
```

This reads the token and writes `<project-root>/.sdd/architecture.json` (the declare-once store spec-driven-dev reads). It is a standalone step — it touches no content hash and is independent of `--approve`, so it never interacts with the PLAN approval or the CFC cascade. Commit the file. Re-run it only if the token changes.

The blueprint documents remain the source of truth for project direction. If scope changes, update SCOPE.md first and cascade changes through ARCHITECTURE.md and PLAN.md.

## Marking a feature Done

A PLAN feature is marked Done in three steps:

1. Run `python <script-path>/validate_blueprint.py blueprint/ --check-done F<n>`. It is read-only and prints each condition below as PASS or FAIL with what failed.
2. Fix what fails.
3. Run `python <script-path>/validate_blueprint.py blueprint/ --mark-done F<n>`. It re-checks the four conditions and, only when all pass, ticks the feature's row in `## Milestones`.

Both commands exit 0 when Done, 1 when a condition fails, 2 on an argument error, a setup refusal or a write failure, and 3 on an internal error (never a verdict).

**Terms.** *Done* is the four conditions below. *Closed* is a task's state as `is_shipped` decides it. *Ticked* is the `- [x] F<n>` milestone box. Condition 1 is narrower than Done, and is not the merged-branch regime marker of `spec-driven-dev/SKILL.md` § In-flight vs shipped.

**The four conditions**, all evaluated on every run, for the one spec directory `specs/F<n>-<slug>/`:

1. **Artifacts approved and tasks closed.** `spec.md`, `design.md` and `tasks.md` are each approved with a content hash that matches, and every task is closed, where each task's Summary Status decides: `Done` or `Withdrawn` closed, `Skipped` closed too, `Blocked (environment)` open, as is any other value; a task with no Summary row or an empty Status is closed only when its heading is ticked.
2. **Completion gate passes.** The Phase 4 completion gate passes under its `--strict-r5` behaviour, so a missing declared test fails; any other WARN is printed and does not block.
3. **Ledger rows resolved.** Every `## Implementation Deviations` row reads `backported` or `declined`, and every `## TDD Exceptions` row reads `accepted`.
4. **Declined deviations paired.** Every `declined` Deviations row is paired with an `## Accepted Divergences` entry in the form `spec-driven-dev/references/hash-and-cascade.md` states: the entry cites that row's task id.

**A passing `--completion-gate` does not decide Done.** Cases where the gate passes and Done fails include: a missing declared test on an unblocked task (the gate WARNs; Done fails); an absent `tasks.md` on an explicit `generic` stack (the gate's test-existence check skip-PASSes; Done fails); and a `Blocked (environment)` task (it passes the Phase 4 final check and is open under condition 1). Done also needs conditions 1, 3 and 4, which the `--completion-gate` command does not read.

**Fixing conditions 3 and 4** edits `tasks.md`, which then goes through the full re-stamp path, the upstream panel re-review step included (`spec-driven-dev/SKILL.md` § Re-Approval After Edits), after which condition 1 can pass. Never re-stamp to hide an edit.

**The tick.**

- Made only by `--mark-done`, never by a hand edit or a drafter, except a feature with `**Implemented by:** <project>`, ticked by hand once that repo's feature is Done.
- Hash-neutral: it needs no PLAN re-approval. `--mark-done` refuses an approved PLAN whose recorded hash does not verify under the current hash basis. For a pure hash-basis migration, re-approve the PLAN; for a PLAN edited since approval, take the full re-approval path with its upstream panel re-review step (§ Re-Approval After Edits).
- A `TickMismatchError` write failure means the PLAN's line separators prevent a one-byte tick: normalise them to LF or CRLF and re-run `--mark-done`. The file is unchanged.
- While the milestone box is ticked, the feature's `### F<n>:` row and its bullets are byte-frozen under Closed-Feature-Row Immutability (`references/workflow-overview.md`). Un-ticking is a by-hand edit, only for a feature marked Done in error.

**Not part of Done, intentionally not read:** merging, which stays a separate owner step; post-ship obligations (`ROADMAP.md` 10.3); and an open pending-review obligation.

## Entering the Workflow Mid-Stream

If users already have artifacts (SCOPE.md, ARCHITECTURE.md, and/or PLAN.md), validate them before doing any phase work. The procedure — structural-validity check, auto-restamp on stale hashes (which then routes through the upstream panel re-review step before cascading, exactly as in "Re-Approval After Edits"), halt-and-ask on unchecked boxes, then routing to the right phase — lives in **`references/hash-and-cascade.md` § "Entering the Workflow Mid-Stream"**. Read it before resuming. A stale-hash mid-stream entry is a top-level entry of the re-approval flow; step 3 runs the significance judgment.

## Re-Approval After Edits

When an approved document is edited (by Claude at the user's request, by the user directly, or via a `git` operation), the response is automatic: (1) verify structural validity, (2) re-stamp the edited document silently, (3) **run the upstream panel re-review step** to decide whether to stress-test the edited document itself before its changes propagate, then (4) run the consistency-check cascade against approved downstream artifacts. **Do not prompt for permission to re-stamp** — the user has already authorized the edit by making it. Step 3 (upstream panel re-review) **fires on every top-level entry** and asks a re-review question only for a **significant** edit (four conditions in the reference); any skip emits a one-line note. Going from re-stamp to cascade without the significance judgment is a flow violation. The full flow — structural-validity precondition, four-criterion triviality test, significance judgment, roster-naming re-review prompts, halt-on-substantive-divergence behavior, resolution paths (revise or accept), and the downstream optional panel re-review recommendation — lives in **`references/hash-and-cascade.md` § "Re-Approval After Edits"**.

> **WARNING:** Re-stamping is silent; **The panel-review DECISION is not.** The "do not prompt to re-stamp" momentum of steps 1–2 must NOT carry past step 3: going straight from re-stamp → cascade without the significance judgment is a **flow violation**. The git-ignored `.sdd/pending-review.json` marker turns a skipped step 3 into a later validation FAIL, and `--decline-pending` and `--close-not-significant` are **doctrine-classified, auditable acts** (a user-surfaced decline; a recorded not-significant close) — never agent convenience skips to dodge a panel it judged "unnecessary". (project-blueprint has no Phase-4 task-tick carve-out.)

## Communication

Keep operator-facing output brief. The mandated surfaces (tier announce, pass summary, gate prompts, reset offer) are the communication budget — say what they require and stop. Brevity never means dropping a mandated surface or omitting what it requires. When a pass or phase finishes, lead with the outcome: the first sentence answers "what happened," with supporting detail after it. Only correct an earlier statement when the error changes the user's decision; otherwise fix it and move on.

## See also

- `references/hash-and-cascade.md` — full hash-handling flow: mid-stream entry, re-approval after edits, the cascade, the halt-on-substantive-divergence rule, and the optional panel re-review recommendation. Read this whenever an approved document changes.
- `references/panel-review.md` — the shared panel-review loop, panelists, synthesizer self-check, concern tagging, and the `## Panel Review` format contract. Read before running any phase's panel. See its `## Autonomy Boundary` for what Claude runs autonomously vs. the real gates (loop continuation is not a user decision).
- `references/panel-review-convergence.md` — situational convergence modes (strict-bar convergence + halt-and-rescope exit), loaded on demand when `archive_pass.py` emits a `STRICT-BAR-SIGNAL:` or an `[upstream]` tag / two consecutive halt votes appear.
- `references/panel-review-modes.md` — situational panel modes (lightweight single-pass mode, when to skip the panel, and handling change requests at the review gate), loaded on demand.
- `references/strict-bar-prompts.md` — per-phase prompt additions for strict-bar passes. Loaded only when a strict-bar pass runs.
- `references/phase-scope.md`, `references/phase-architecture.md`, `references/phase-plan.md` — full per-phase workflows.
- `references/phase-business-brief.md` — optional Phase 4 workflow: render the three approved blueprint documents as self-contained HTML for stakeholders.
- `references/workflow-overview.md` — quick-reference diagram of the full process.
- `references/scope-template.md`, `references/architecture-template.md`, `references/plan-template.md` — document templates the drafting agents must follow exactly.
- `references/examples.md` — end-to-end walkthroughs for common entry points (new project, resuming, plan-only, blueprint complete).
- `references/troubleshooting.md` — failure modes and recovery (validation failures, scope drift, panel non-convergence, etc.).
