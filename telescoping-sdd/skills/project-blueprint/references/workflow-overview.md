<!--
SHARED REFERENCE — keep in sync with the spec-driven-dev copy at
skills/spec-driven-dev/references/workflow-overview.md. Edits to shared content must be mirrored in BOTH copies.

Intentional asymmetries vs the sibling (do NOT "sync" these away):
- Phase model is skill-specific: blueprint has 3 phases (Scope/Architecture/Plan); spec-driven-dev has 4 (Specify/Design/Tasks/Implement) — diagram, headings, and phase count differ by design.
- spec-driven-dev's Phase 4 (Implement) is SDD-only: extra Phase-Summary row, "Phase 4 executed directly" note, a 4th review gate, and the "Implement task" quick command have no blueprint counterpart.
- Terminal Phase-3 artifact differs: PLAN.md (blueprint) vs tasks.md (spec-driven-dev), along with the File Layout tree (flat blueprint/ vs specs/F<n>-<slug>/).
- Blueprint-only doctrine sections (Handoff to Feature Development, Bound-Spec Immutability, Closed-Feature-Row Immutability) are PLAN/CFC-producer rules, intentionally absent from spec-driven-dev (the consumer).
Otherwise the copies differ only cosmetically (phase names, filenames, example feature names, quick-command phrasing, Principles wording).
-->

# Project Blueprint — Workflow Overview

## The Three Phases

```
  SCOPE             ARCHITECTURE       IMPLEMENTATION PLAN
 ┌──────────┐     ┌────────────────┐    ┌──────────┐
 │ SCOPE.md │────>│ARCHITECTURE.md │───>│ PLAN.md  │───> Feature Development
 └──────────┘     └────────────────┘    └──────────┘     (spec-driven-dev)
      │                  │                   │
   REVIEW             REVIEW              REVIEW
   GATE               GATE                GATE
```

**Discoveries flow back, too.** `Architecture/Plan ⤴ Scope — discovery → upstream edit`: a discovery during a later phase that contradicts an approved upstream is reconciled by editing the upstream *first* (the single highest-affected document) and letting the cascade reconcile downstream — not by editing forward only, and never by co-editing the chain. See `references/hash-and-cascade.md` § "Upstream backport — same-repo discovery".

## Phase Summary

| Phase | Input | Output | Drafted By | Key Question |
|-------|-------|--------|------------|-------------|
| Scope | User's project idea | `SCOPE.md` | `project-spec-analyst` subagent | **What** are we building and why? |
| Architecture | Approved scope | `ARCHITECTURE.md` | `project-architecture-analyst` subagent | **How** does it fit together? |
| Implementation Plan | Approved architecture | `PLAN.md` | `project-plan-analyst` subagent | **What** features, in what order? |

Each phase delegates to the corresponding subagent both the initial drafting AND substantial revisions of each artifact, via the Agent tool. The agent self-reviews its draft before returning. The calling Claude then performs its own review, runs cross-document consistency checks, validation, and approval gates.

**When to delegate vs. act directly.** The delegation rule is a three-way decision: *trivial out-of-loop* edits (typo, rename, formatting, single-sentence reword — no behavior change) stay orchestrator-direct; *in-loop* panel fixes — every `Addressed` row of a panel pass, however small — go to the artifact's drafting agent in one dispatch per pass, as `references/panel-review.md` § Applying a pass's fixes sets out; and a *substantial out-of-loop revision* — a cascade downstream fix, a panel-loop re-entry on a substantive gate-change, or an upstream backport — is delegated to the phase-correct analyst (the "Drafted By" analyst for the artifact being edited). See `references/hash-and-cascade.md` § "Revise the downstream" for the delegation brief the orchestrator supplies and the scope-verify check it runs before re-stamping. Each panel loop's default (full loop, tapered roster, or lightweight mode) comes from the project's rigour posture, resolved and stated at loop start per `references/panel-review.md` § Rigour posture.

## File Layout

```
project-root/
└── blueprint/
    ├── 01_SCOPE.md          # Phase 1 output
    ├── 02_ARCHITECTURE.md   # Phase 2 output
    └── 03_PLAN.md           # Phase 3 output
```

Artifacts emit with a two-digit `NN_` ordinal prefix by default (so a directory listing sorts in phase order). The bare form (`SCOPE.md`, `ARCHITECTURE.md`, `PLAN.md`) also resolves everywhere on read — the prose below uses the bare names as shorthand.

## Review Gates

Between each phase, stop and ask the user:

1. After Scope: "Here's the scope. Does this capture the project you want to build?"
2. After Architecture: "Here's the architecture. Does this structure make sense?"
3. After Implementation Plan: "Here's the plan. Is this the right set of features and build order?"

## Context Management — Resetting at Gates

Long runs grow the context window until it hits involuntary compaction (the "compaction cliff"). You do not have to ride the window up to that cliff: the orchestrator **offers a context reset at each approval gate** — a `/clear`, `/compact`, or fresh session that drops the window back toward scaffolding size. This is not a passive option you might remember to reach for: at every gate the offer is **gate-triggered always** and surfaced to the user as a **plain-language, non-blocking conversational suggestion** they can accept or decline. It is never automatic, never forced, and never a validator gate that blocks anything.

**Read the gate advisory and act on it.** On every successful gate approval the validator prints a one-line `RESET-CHECKPOINT:` advisory to stdout naming the just-approved gate, the next step, and the exact files to re-read on resume. Read that advisory from your own CLI tool output, capture its re-read list, and translate it into the plain-language offer — do not echo the raw `RESET-CHECKPOINT:` token, the word "gate", or the file list verbatim at the user; speak it as a natural suggestion. (A companion `RESET-CHECKPOINT-DEBUG:` line may appear on **stderr** on the rare advisory-construction failure; it is a maintainer-facing trace, never surfaced to the user and never part of the offer.)

**1 — Gates are safe reset checkpoints.** Once a phase is approved, its decisions are captured in the artifact plus its content hash on disk. That is durable state, so the run can continue in a compacted or fresh session with **no state loss**.

**2 — The validator rehydrates you: `--run-state`.** After any reset (compaction, `/clear`, or a fresh session), run the validator to re-establish current run state: which artifacts exist and are approved vs pending, each approved artifact's content-hash status, the current phase, and any open obligations. `validate_blueprint.py blueprint/ --run-state` is the purpose-built, single-command way to print exactly that as a compact one-screen summary — read-only, it changes nothing. **Honest boundary:** `--run-state` re-derives all *disk-durable* state, but it **cannot** recover conversational nuance that was never written into an artifact. So a reset mitigates the compaction cliff by making a *deliberate* reset safe and a post-compaction *recovery* fast — it does **not** undo the loss an *involuntary* mid-phase compaction has already caused.

**3 — The caveat: a reset drops un-written conversational nuance.** A reset loses any conversational state not yet written into an artifact. Concretely that includes: panel concerns raised in the current pass but **not yet archived** by `archive_pass.py`; a pending strict-bar or halt-vote decision **awaiting the user**; an in-flight cascade or re-approval obligation **not yet acted on**; a **dispatched-but-not-yet-returned** background subagent (e.g. a panelist `Agent` call still running when the reset lands); and any decision **discussed but not yet written** into an artifact. Because of this, the safe reset point is a **phase-approval gate** — a clean boundary with no open loop — and **NOT mid-panel-loop**.

**`/clear` vs `/compact`.** Prefer `/clear` when the on-disk artifacts already hold everything that matters: it clears the visible conversation history and the next `--run-state` **reloads it verbatim** from disk — the highest-fidelity resume. Reach for `/compact` instead when live, un-written conversational nuance is still in play — but know that `/compact` keeps only a **lossy summary** of the prior turns, so write anything load-bearing into the artifact first. Either way the reset is a user-consented conversational step: the orchestrator issues the `/clear` (or `/compact`) only after the user accepts the offer, then re-reads the advisory's named files and continues.

**Escalation — leaning harder on the offer.** The offer is **gate-triggered always**, but its *tone* scales with the pressure proxies the orchestrator can actually observe: this phase's accumulated pass/turn count, the approximate elapsed session length, and whether a `/compact` has already fired this session. A live context-percentage gauge is **not** reliably observable, so it never drives the logic — the gate event triggers the offer, and those proxies only modulate how strongly it is recommended.

**Pre-reset check (before resetting at a gate):** confirm the phase's `## Approval` checkbox is ticked, and that any decisions made in conversation are actually reflected in the artifact. Don't rely on memory — read the artifact.

**Plan is the terminal blueprint gate.** The blueprint reset points are the **Scope → Architecture → Plan** approvals — Plan is the terminal gate, and the reset offered there, before handing off to per-feature spec-driven-dev, is the highest-value one; its `RESET-CHECKPOINT:` advisory frames Plan as the highest-value blueprint reset point and still lists the spec-driven-dev hand-off files to re-read. Note that CFC (Cross-Feature Contract) drift is **not** part of `--run-state`; run the full `validate_blueprint.py blueprint/` to check Cross-Feature Contracts before relying on a reset at the Plan gate.

This section promotes the `references/hash-and-cascade.md` § "Entering the Workflow Mid-Stream" path into a **proactive, first-class context-management practice** you are told about in advance — not only a crash-recovery procedure.

## Validation Before Approval

Each document must pass validation before approval:

- All required sections present
- No `[TBD]`, `TODO`, `FIXME`, `???` markers
- No unchecked open questions (`- [ ] Q1:`)
- Previous phase approved (for Architecture and Plan)

## Quick Commands

| User Says | Start At |
|-----------|----------|
| "Plan a new project" | Phase 1 — Scope |
| "Create a blueprint for X" | Phase 1 — Scope |
| "Design the architecture" | Phase 2 — Architecture (needs scope) |
| "Create an implementation plan" | Phase 3 — Plan (needs architecture) |
| "What features should I build first?" | Phase 3 — Plan (needs architecture) |

## Handoff to Feature Development

Once the blueprint is complete:

```
PLAN.md Feature List          spec-driven-dev
┌─────────────────────┐      ┌─────────────────────┐
│ F1: User Auth       │─────>│ specs/F1-user-auth/  │
│ F2: Data Models     │─────>│ specs/F2-data-models/│
│ F3: API Endpoints   │─────>│ specs/F3-api-endpoints/ │
│ F4: Dashboard       │─────>│ specs/F4-dashboard/  │
└─────────────────────┘      └─────────────────────┘
```

Each feature becomes a candidate for `/spec-driven-dev`, following the implementation order from PLAN.md.

## Bound-Spec Immutability — Implications of PLAN Edits

Once a feature has **shipped** (Phase 4 complete in `spec-driven-dev`: all phases approved, every task closed — each task's Summary-table Status decides, `Done` or `Withdrawn` closing it, and a `Blocked (environment)` task keeps the feature in flight — and `tasks.md`'s `## Approval` hash matches current content), its `spec.md` becomes a **historical commitment** to the PLAN state at ship time. When you edit PLAN.md mid-stream and the edit affects a feature whose spec has shipped, you must NOT plan for that shipped spec to be edited in-place to absorb your change — that would falsify the audit trail (the spec would claim to have committed to text it didn't commit to) and break load-bearing tag-binding semantics (`[CFC-N]` tags point at "the contract this feature shipped against," not "the contract as it now reads").

**Before Phase 4 completes**, the feature is *in flight* — its spec, design, and tasks can all be amended in place via SDD's existing hash-and-cascade flow, because no code has shipped yet and amendment is cheap. The immutability rule applies only after the feature ships.

### Remediation paths for shipped features

When a PLAN edit creates drift on a shipped feature, choose one of:

1. **Create a new feature** in `## Feature Breakdown` scoped to the remediation work. Example: a Cross-Feature Contract's text is tightened after F11 shipped against the old version; PLAN gains a new `F37: <CFC-N> remediation for F11` feature whose scope is "bring F11's code paths into compliance with the updated contract." F37 runs through its own SDD cycle binding to the updated PLAN state.
2. **Fold the remediation into an in-flight unbound spec.** If an in-progress feature whose Phase 4 has not yet completed can reasonably absorb the remediation work, expand that spec's scope to include it.

The shipped spec conventionally receives an `## Accepted Divergences` entry at the bottom documenting the drift and pointing at the chosen remediation. Authors who fix typos in non-commitment-content sections (`## Objective`, `## Out of Scope`, `## Open Questions`, `## Accepted Divergences`, comments, `## Approval`) do so at their own discretion — v1 does not mechanically distinguish typo fixes from substantive amendments on a shipped spec. Substantive edits to commitment-content sections (`## Requirements`, acceptance criteria, design decisions) on a shipped spec are immutability violations by doctrine; v1 detects the *consequence* (orphan-tag drift on a re-stamped spec) but not the violation directly. The per-artifact structured-content hash that would mechanically distinguish typo fixes from amendments is deferred to v2.

### What this means at PLAN-edit time

When you edit PLAN.md, consider downstream impact **at edit time**, not at validation time. The validator will flag mechanically-detectable drift (currently: Cross-Feature Contract content drift, via the `orphaned-stale-content` orphan-tag scan in `validate_blueprint.py`), but most PLAN edits don't have explicit tag-binding and so rely on author discipline.

Edits that may create drift on shipped features:

- Cross-Feature Contract content edits (mechanically detected — the validator will surface affected specs and offer to scaffold a remediation feature)
- Feature Dependencies graph changes (no mechanical detection in v1 — author discipline)
- Milestone reassignment (no mechanical detection in v1 — author discipline)
- MVP / Post-MVP boundary moves (no mechanical detection in v1 — author discipline)
- Implementation Order changes affecting features whose design assumed a prior order (no mechanical detection in v1 — author discipline)
- Promotion of an `## Acknowledged Risk` to a feature (no mechanical detection in v1 — author discipline)

For each affected shipped feature, plan the remediation work as part of your PLAN edit. Don't defer to "the validator will catch it" — for the non-CFC cases, the validator won't.

### Mechanical detection is opportunistic

Cross-Feature Contracts are the only PLAN element with explicit tag-binding in v1 (`[CFC-N]` tags carried by feature specs). The orphan-tag scan in `validate_blueprint.py` mechanically detects three drift subtypes on CFC tags: `orphaned-missing` (CFC removed), `orphaned-departed` (feature removed from Participating list), and `orphaned-stale-content` (CFC contents changed since the spec's last approval). Future tag-binding classes can extend mechanical coverage incrementally (dependency tags, milestone tags, etc.) if real projects surface drift evidence at those levels — the doctrine doesn't change.

### Doctrine is producer-only

This rule constrains PLAN-author behavior at edit time — it is not enforced by `spec-driven-dev`. SDD does not refuse to edit a bound spec; within an SDD cycle the author has full edit control over their artifacts and SDD's hash-and-cascade flow handles whatever the author does. The "don't amend shipped specs to absorb PLAN drift" rule is a PLAN-author discipline, surfaced by `validate_blueprint.py`'s `orphaned-stale-content` WARN at validation time (not by `validate_spec.py`). v1 detects drift mechanically; remediation is author-driven — the user reads the WARN, chooses a remediation path (new feature, fold into an in-flight unbound spec, or `## Accepted Divergences` entry), and applies it by hand. Interactive remediation prompts and validator-driven scaffolding are deferred to v2 of the CFC spec; see `documentation/CFC.md § Deferred to v2`.

## Closed-Feature-Row Immutability — PLAN-row analog of bound-spec immutability

Bound-Spec Immutability (above) governs *shipped feature artifacts* downstream of PLAN (`spec.md`, `design.md`, `tasks.md`). Closed-Feature-Row Immutability is the same doctrine one altitude up: the **`### F<n>:` row inside PLAN.md itself** — its title and its bullet content — is byte-frozen **while** F<n>'s milestone checkbox in `## Milestones` reads `[x]`. Marking a feature **Done** (flipping `- [ ] F<n>` <-> `- [x] F<n>`) is **hash-neutral in both directions** — a progress marker, not contract content, so it never moves the PLAN `## Approval` hash or requires re-approval — and un-ticking a feature marked Done in error **re-opens** the row for editing (a row is closed only while its box reads `[x]`).

**The two altitudes:**

| Altitude | What's immutable | Trigger | Detection |
|---|---|---|---|
| `spec.md` / `design.md` / `tasks.md` | Phase-4 complete (shipped) | Every task closed (the Summary-table Status decides) + content hash matches | `validate_blueprint.py orphaned-stale-content` WARN (CFC tag binding only) |
| PLAN `### F<n>:` row + bullets | Milestone checkbox `[x]` | `^- \[[ xX]\] F<n>\b` in `## Milestones` (closed iff the matched checkbox is `[x]`) | None — author + synthesizer discipline |

The remediation pattern is identical at both altitudes: when a PLAN update (or a CFC content edit, or a panelist proposal at panel-review time) creates an obligation that *would* require editing a closed feature, route the obligation to a new amending feature in `## Feature Breakdown`, or to an in-flight unbound feature that can absorb it, or to the relevant `M*N Deliverable` narrative explaining who actually ships the artefact. Never edit a `[x]`-bound feature row in place — not even to add a single AC bullet that cross-references a CFC. The deferred-amendment-avoidance pattern preserves the audit trail.

### Why this lives here

A panel-review synthesizer pass on a project with `[x]`-checked features can be tempted to apply a panelist-proposed fix that edits a closed feature row, especially under cap-pressure. The synthesizer self-check in `references/panel-review.md` carries the operational gate (check (e), Phase 3 only) — but the *doctrine* lives here because it also governs hand-edits to PLAN.md outside the panel loop. Any author editing PLAN.md is bound by this rule; the panel-review check is one enforcement site, not the source of truth.

### Lookup mechanic for the panel-review synthesizer

When the synthesizer is deciding whether a proposed fix may edit content under an `### F<n>:` heading, locate F<n>'s milestone checkbox deterministically: search `## Milestones` for a line matching `^- \[[ xX]\] F<n>\b` (the row that lists F<n> as a deliverable of a milestone, regardless of which `### Milestone N:` block contains it). If F<n> appears in multiple milestone blocks, take the latest by milestone number. If the matched checkbox is `[x]`, the fix is editing a closed feature — halt and re-route per the remediation paths above. If F<n> is not found in any milestone block, the feature has not been milestoned yet and the row remains editable; proceed.

### Producer-only — same as Bound-Spec Immutability

Closed-Feature-Row Immutability constrains PLAN-author and panel-review-synthesizer behaviour at edit time. There is no validator gate in v1 — no per-feature-row content-hash tracking, no `--approve plan` check that compares row content against a prior approval baseline. A per-feature-row hash check (mirroring `cfc_parser.py`'s `structured_content_hash` machinery) is deferred and would only be built if doctrine-miss recurs after the instruction-document fixes land. The instruction-document gates (panelist prompt constraint, synthesizer self-check (e), and the cap-pressure caveat in panel-review.md's loop documentation) catch the violation at proposal/disposition time, before any edit lands; a downstream validator would only catch it after the fact.

<!-- CPD-START -->
## Cross-Project Derivation

Most projects are single-repo: one `blueprint/PLAN.md` drives one `specs/` tree. **Cross-Project Derivation (CPD)** is the exception — it binds one repo's *master feature* to its *derived implementation* in a **different** repo, stretching the `PLAN → spec` handoff across a repo boundary. A *master* project (e.g. `residents`) defines a feature whose work is delegated to a *derived* project (e.g. `vps-edge`): the master `### F<n>` row carries `**Implemented by:** <derived-project>`, and the derived repo implements it as a normal SDD cycle in a specially-named directory.

**Derived directory form.** A derived feature lives in `specs/<project>--F<n>-<slug>/`, where `<project>` is the master-project alias, `F<n>` is the master's own feature number, and `--` is the unambiguous sentinel (the slug grammar forbids consecutive hyphens). Example: `specs/residents--F7-resident-sync/`. Its `spec.md` carries `**PLAN feature identifier:** ` + `` `n/a` `` (it is not a native feature of the derived repo's PLAN) plus two provenance fields: `**Derived from:** ` + `` `<project>:F<n>` `` (the master qualified id, the authoritative join key) and `**Master contract hash:** ` + `` `<hash>` `` (the master feature's contract hash at bind time, or the literal `` `unbound` `` until the first reconcile stamps it). The derived directory is excluded from the derived repo's own local PLAN coverage walk — it belongs to `reconcile`, not to that repo's PLAN.

**Reconcile beats.** `reconcile` is the only cross-repo checker; standalone validation in each repo never reaches across the boundary. It runs only when both repos are present (located via `.sdd/projects.json`) and checks bijection (every master `Implemented by` has exactly one matching derived dir and vice-versa), contract drift (the master feature's current contract hash vs. the derived spec's stored `**Master contract hash:**`), and surfaces open Upstream Change Requests. A missing or unconfigured sibling is a WARN-skip, never a FAIL. Prompt the user to run `reconcile` at two deterministic beats: **after the master's `--approve plan`** (the master feature may have changed) and **after a derived feature ships** (stamp its first real hash if still `unbound`; confirm the bijection). A shipped feature still on `unbound` gets a distinct, louder WARN, since it has no drift detection until stamped.

**UCR flow (soft-halt).** When a derived feature discovers the *master* feature is wrong, it does not hard-halt (no atomic two-repo edit exists, and the master may be owned by someone else). Instead: (1) **record** an Upstream Change Request as a `## Upstream Change Requests` stanza entry in the derived `spec.md` — id, `**Target:**` (the master qualified id), `**Status:**` (`open`/`applied`/`withdrawn`), `**Proposed change:**`, `**Rationale:**`; this is the single source of truth, no separate marker file in v1; (2) **proceed** against the current master with an `## Accepted Divergences`-style note rather than blocking; (3) **surface** the open UCR at the next reconcile, against the master; (4) the master author **applies** the change through the master's normal approve cycle (producing a new contract hash) and marks the UCR `applied`; (5) the next reconcile sees the derived spec's stored hash is now stale → drift WARN → the derived author **re-specs and re-stamps**, closing the loop. This mirrors the same-repo PLAN→spec cascade, one altitude up.

<!-- CPD-END -->

## Principles

- **Scope before structure.** Define what you're building before deciding how.
- **Architecture before features.** Understand the system before breaking it into parts.
- **Decisions are explicit.** Every choice is documented with rationale.
- **Risks surface early.** Identify what could go wrong before committing to a build order.
- **Features feed into specs.** The blueprint's output is the input for spec-driven development.
- **Human decides.** Claude proposes, the user approves.
