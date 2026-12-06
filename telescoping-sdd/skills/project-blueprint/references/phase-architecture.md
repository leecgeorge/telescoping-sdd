# Phase 2: Architecture

Drafts `blueprint/02_ARCHITECTURE.md` — how the system fits together. Requires an approved `blueprint/01_SCOPE.md` as upstream context.

> **Artifact filenames.** This skill emits blueprint artifacts with an `NN_` ordinal prefix (`01_SCOPE.md`, `02_ARCHITECTURE.md`, `03_PLAN.md`) so a directory listing sorts in phase order. The prefixed form is the emit default; **both** the bare and the prefixed form are accepted on read (the validators and scripts resolve either) — a project resuming with a bare `blueprint/01_SCOPE.md` etc. still validates.

## Drafting

Delegate drafting to the `telescoping-sdd:project-architecture-analyst` subagent via the Agent tool (`subagent_type: telescoping-sdd:project-architecture-analyst`).

When invoking the agent, provide:
- The template path: `references/architecture-template.md`
- The required sections (below) — the agent must produce exactly these
- The **path** of the approved `blueprint/01_SCOPE.md` as authoritative upstream context, with an instruction to **read it from disk in full** — do not paste or summarize its body into the prompt (the drafter reads the file(s) from disk, mirroring the panelist read-from-disk discipline)
- A clear instruction to self-review the draft before returning (up to 5 passes, but stop immediately after the first pass that finds no issues — do not keep reviewing once clean), and to use the `Write` tool to write the complete `ARCHITECTURE.md`, which addresses every goal and respects every constraint from the scope, to `blueprint/02_ARCHITECTURE.md`, and return only the canonical manifest: (1) the path written, (2) the line count, (3) the list of `##` section headings, (4) the open-questions / revision-points list — not the document body
- A clear instruction to reproduce the template's exact formatting for structural sections — in particular: Open Questions must use `- [ ] Q1:` checkbox format, and the Approval section must be exactly `- [ ] Approved to proceed to next phase` followed by `- **Content Hash:** \`pending\`` (not a table or other format). The agent must read the template file and match its syntax precisely.
- A clear instruction enforcing the downstream-identifier prohibition: **DO NOT use downstream identifier references in this artifact.** Feature IDs (`F<n>`) are minted downstream in `03_PLAN.md`, not in scope/architecture artifacts — a real `F<n>` token in prose or a `### F<n>:` heading creates a phantom coupling that goes stale when features are renumbered (the heading form blocks `--approve`). Allowed: naming the downstream file/phase (`PLAN`, `03_PLAN.md`, "the Implementation Plan"); an example token inside a backtick span (`` `F3` ``).

**Altitude rule.** An upstream artifact follows one rule: each artifact decides only what its altitude owns; it may constrain a lower altitude, never decide for it. ARCHITECTURE owns components, boundaries, technology and data flow. It does not own the feature breakdown and its order, which belong to PLAN, or function- and file-level structure, which belongs to the feature design. Litmus for every sentence you draft: *would this sentence still be true if the next phase chose a different, equally valid implementation?* If not, the sentence belongs a level down. If a mechanism matters, write "the Plan must decide X" under `## Decision Points`, never in the body and never as an unchecked Open Question.

Required sections:
- **System Overview** — High-level description of the system and its purpose
- **Components** — Major system components with responsibilities and boundaries
- **Component Interactions** — How components communicate with each other
- **Technology Choices** — Tech stack selections with rationale and alternatives considered
- **Data Architecture** — How data flows through the system and where it's stored
- **External Dependencies** — Third-party services, APIs, and infrastructure
- **Risks** — Technical risks with likelihood, impact, and mitigation strategies

The agent-written `ARCHITECTURE.md` is already on disk. `Read` `blueprint/02_ARCHITECTURE.md` (page with `offset`/`limit` as needed for large files), confirm the file is non-empty and its line count matches the manifest's reported line count before beginning self-review. If the file is missing or empty, treat it as a drafting failure and re-invoke the agent. On any re-invocation, re-`Read` `blueprint/02_ARCHITECTURE.md` before re-reviewing — do not reuse a stale in-context copy. Present the artifact to the user before approval.

## Architecture Self-Review

Review the ARCHITECTURE.md you just wrote, checking for:

1. **Inconsistencies** — Do components have overlapping responsibilities? Do technology choices conflict with each other? Are component interactions consistent with the component definitions?
2. **Inaccuracies** — Do technology choices match the constraints from the scope? Are external dependency assumptions correct? Does the data architecture support the stated goals?
3. **Gaps** — Is every goal from the scope addressable by at least one component? Are all data flows accounted for? Are risks identified for key architectural decisions?

For each issue found:
- **Fix it directly** if the correct resolution is clear (e.g., a missing component interaction, a technology choice that violates a constraint)
- **Stop and ask the user** if the resolution requires a judgment call (e.g., choosing between competing technology stacks, unclear scalability requirements)

If any issues were fixed, repeat the self-review on the updated architecture — fixes can introduce new issues. If a pass finds no issues, stop immediately. Do not exceed 5 review passes total.

## Scope-Architecture Consistency Check

After the architecture self-review is complete, cross-reference ARCHITECTURE.md against the approved SCOPE.md:

1. **Goal coverage** — Every goal in SCOPE.md must be addressable by at least one component or capability in the architecture.
2. **Constraint compliance** — The architecture must not violate any constraints from the scope (technical, timeline, team, budget, regulatory).
3. **User needs alignment** — The system overview and components must serve the target users defined in the scope.
4. **Non-goal respect** — The architecture should not introduce capabilities that fall under the scope's non-goals.
5. **Risk alignment** — Architectural risks should be consistent with the scope's constraints and not introduce unscoped concerns.

For each issue found:
- **Fix it directly** in ARCHITECTURE.md if the scope is clearly authoritative (e.g., a missing component for a stated goal, a technology choice that violates a constraint)
- **Stop and ask the user** if the conflict is ambiguous (e.g., the scope is underspecified and the architecture made a reasonable but uncertain assumption)

## Pre-panel validation

Before the panel's first pass, run `python <script-path>/validate_blueprint.py blueprint/ --pre-panel architecture` and route its result per `references/panel-review.md` § Pre-panel validation.

## Architecture Panel Review

After the scope-architecture consistency check is complete, run the architecture panel against `blueprint/02_ARCHITECTURE.md` following the loop described in `references/panel-review.md`.

Panelists: `telescoping-sdd:architect`, `telescoping-sdd:ops-reviewer`, `telescoping-sdd:security-reviewer`.

Pass the current ARCHITECTURE.md and the approved SCOPE.md. Deferred concerns from this panel can target `PLAN.md`.

## Validation and approval

After the panel review is complete, run validation:

```bash
python <script-path>/validate_blueprint.py blueprint/
```

**Stop and ask the user to review ARCHITECTURE.md before proceeding.**

If the user requests a change at this gate (before approving), do not apply it silently — route it through `references/panel-review-modes.md § "Handling change requests at the review gate"` (substantive change re-enters the panel loop; trivial wording is a synthesizer fix + Self-Check, panel-skip-eligible), then re-present. No hash exists yet, so there is no re-stamp or cascade.

When the user approves, run:

```bash
python <script-path>/validate_blueprint.py blueprint/ --approve architecture
```
