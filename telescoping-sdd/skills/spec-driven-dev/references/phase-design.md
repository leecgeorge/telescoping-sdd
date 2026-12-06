# Phase 2: Design

Drafts `specs/F<n>-<slug>/02_design.md` — how to build the feature. Requires an approved `spec.md` as upstream context.

> **Artifact filenames.** This skill emits artifacts with an `NN_` ordinal prefix (`01_spec.md`, `02_design.md`, `03_tasks.md`; blueprint tier: `01_SCOPE.md`, `02_ARCHITECTURE.md`, `03_PLAN.md`) so a directory listing sorts in phase order. The prefixed form is the emit default; **both** the bare and the prefixed form are accepted on read (the validators and scripts resolve either). Wherever a path below names an artifact file — including an upstream existence check such as `blueprint/PLAN.md` — read it as "bare **or** `NN_`-prefixed" (`blueprint/PLAN.md` or `blueprint/03_PLAN.md`).

## Drafting

Delegate drafting to the `telescoping-sdd:feature-architecture-analyst` subagent via the Agent tool (`subagent_type: telescoping-sdd:feature-architecture-analyst`).

When invoking the agent, provide:
- The resolved stack profile and the matching template path:
  - Python: `references/design-template-python.md`
  - Java: `references/design-template-java.md`
  - Generic (architecture-neutral — infra, static sites, config, docs, skill authoring): there is no `-generic` template; use `references/design-template-python.md` for the structural skeleton (the section list is identical across profiles), but instruct the agent to *reinterpret* the stack-shaped sections for the actual deliverable rather than inventing code — e.g. Data Models → config-file schemas / resource topology, Interfaces → shell-script or cross-component contracts, Testing Strategy → the command/manual/review checks the stack supports. All required section headings stay present (the validator checks presence); only their content adapts.
- The required sections (below) — the agent must produce exactly these
- The **path** of the approved `specs/F<n>-<slug>/01_spec.md` as authoritative upstream context, with an instruction to **read it from disk in full** — do not paste or summarize its body into the prompt (the drafter reads the file(s) from disk, mirroring the panelist read-from-disk discipline)
- A clear instruction that the design must address every requirement and respect every boundary from the spec
- If `blueprint/PLAN.md` (bare or `NN_`-prefixed) exists and contains a `## Cross-Feature Contracts` section, give the agent that **file path** plus the `CFC-N` ids naming this feature (in their Participating features) as an orientation aid, and instruct it to **read the entire `## Cross-Feature Contracts` section from disk** — do not paste or summarize the section into the prompt; the ids highlight the relevant contracts, they do not restrict what the agent reads. The agent's CFC obligation (below) requires this input.
- A clear instruction to self-review the draft before returning (up to 5 passes, but stop immediately after the first pass that finds no issues — do not keep reviewing once clean), and to use the `Write` tool to write the complete `design.md`, which fits into the existing codebase (the agent will read the repo to ground file paths and integration points), to `specs/F<n>-<slug>/02_design.md`, and return only the canonical manifest: (1) the path written, (2) the line count, (3) the list of `##` section headings, (4) the open-questions / revision-points list — not the document body
- A clear instruction to reproduce the template's exact formatting for structural sections — in particular: Open Questions must use `- [ ] Q1:` checkbox format, and the Approval section must be exactly `- [ ] Approved to proceed to next phase` followed by `- **Content Hash:** \`pending\`` (not a table or other format). The agent must read the template file and match its syntax precisely.
- A clear instruction enforcing the downstream-identifier prohibition: **DO NOT use downstream identifier references in this artifact.** Task IDs (`T<n>`) are minted downstream in `03_tasks.md`, not in spec/design artifacts — a real `T<n>` token in prose or a `### T<n>:` heading creates a phantom coupling that goes stale when tasks are renumbered (the heading form blocks `--approve`). Allowed: naming the downstream file/phase (`tasks.md`, `03_tasks.md`, "the Tasks phase", `Deferred → tasks.md`); an example token inside a backtick span (`` `T5` ``).

**CFC obligation.** For every `### CFC-N` in `blueprint/PLAN.md`'s Cross-Feature Contracts section that names this feature in its Participating features, the design must demonstrably honor the contract — code paths described in Architecture Decisions / Component Design / Interfaces / Error Handling must not contradict the CFC's `Contract` clause or its `Per-feature AC`. If this feature is named (as the bare token `F<n>` verbatim, word-boundary) in the CFC's `Enforcement` prose, the design must additionally specify how the verifying artifact named in Enforcement (ArchUnit rule, CI workflow, integration test, etc.) will be implemented and where it lives in the codebase (concrete file paths in File Structure, sequencing in Implementation Sequence). If the design cannot honor a binding CFC for this feature, the agent surfaces a candidate `Halt and re-scope` for the design panel rather than silently dropping the obligation.

**Altitude rule.** An upstream artifact follows one rule: each artifact decides only what its altitude owns; it may constrain a lower altitude, never decide for it. `design.md` owns structure, interfaces, error handling and test strategy. It does not own the task breakdown, which belongs to `tasks.md`. Litmus for every sentence you draft: *would this sentence still be true if the next phase chose a different, equally valid implementation?* If not, the sentence belongs a level down. If a mechanism matters, write "Tasks must decide X" under `## Decision Points`, never in the body and never as an unchecked Open Question.

Required sections:
- **Goals and Non-Goals** — What is in scope and what is explicitly excluded
- **Architecture Decisions** — Key choices with rationale, alternatives rejected, and consequences
- **Component Design** — Modules/classes with responsibilities
- **Data Models** — Fields, types, constraints, and relationships between models
- **Interfaces** — Function signatures with type annotations and contracts
- **Error Handling** — Exception strategy, custom exceptions, logging approach
- **Testing Strategy** — Framework, mocking approach, coverage expectations, fixtures
- **File Structure** — Concrete file paths for all new and modified files
- **Dependencies** — External packages needed
- **Integration Points** — How new code connects to existing code, with direction and change required
- **Risks** — What could go wrong and concrete mitigation actions
- **Implementation Sequence** — High-level build order for components

The agent-written `design.md` is already on disk. `Read` `specs/F<n>-<slug>/02_design.md` (page with `offset`/`limit` as needed for large files), confirm the file is non-empty and its line count matches the manifest's reported line count before beginning self-review. If the file is missing or empty, treat it as a drafting failure and re-invoke the agent. On any re-invocation, re-`Read` `specs/F<n>-<slug>/02_design.md` before re-reviewing — do not reuse a stale in-context copy. Present the artifact to the user before approval.

## Design Self-Review

Review the design.md you just wrote, checking for:

1. **Inconsistencies** — Does the design contradict the approved spec? Do component designs align with the data models and interfaces? Are naming conventions consistent throughout?
2. **Inaccuracies** — Do file paths, class names, and package structures match the actual codebase? Are dependency versions and API signatures correct? Does the architecture fit the existing project structure?
3. **Gaps** — Is every spec requirement addressed by at least one component? Are error handling paths complete? Are integration points fully specified? Does the implementation sequence cover all components?

For each issue found:
- **Fix it directly** if the correct resolution is clear (e.g., a wrong file path, a missing error case, an interface that doesn't match the data model)
- **Stop and ask the user** if the resolution requires a judgment call (e.g., choosing between architectural approaches, unclear performance requirements, or scope questions)

If any issues were fixed, repeat the self-review on the updated design — fixes can introduce new issues. If a pass finds no issues, stop immediately. Do not exceed 5 review passes total.

## Spec-Design Consistency Check

After the design self-review is complete, cross-reference design.md against the approved spec.md:

1. **Requirement coverage** — Every requirement (R1, R2, etc.) in spec.md must be addressed by at least one component or interface in design.md. Flag any requirements with no corresponding design entry.
2. **Acceptance criteria alignment** — The design's testing strategy and component behavior must be capable of satisfying every GIVEN/WHEN/THEN criterion in the spec.
3. **Boundary compliance** — The design must not violate any "Never do" boundaries from the spec, and must incorporate all "Always do" items.
4. **Terminology and naming** — Names for modules, classes, and concepts should match between spec and design. Flag any divergences.
5. **Scope drift** — The design should not introduce capabilities or components that go beyond what the spec requires without justification.

Delegate this five-item cross-reference to `telescoping-sdd:consistency-reader` `[sonnet/high]` rather than reading `spec.md` and `design.md` in full on the main thread: pass it this reference file's path and the section name "Spec-Design Consistency Check" (so it reads the five items above from disk — never inline the criteria) plus the `spec.md` + `design.md` paths. It returns only a per-checklist-item discrepancy list (each `{checklist_item, file, quoted_span_or_line, description}`) or a single `clean` verdict — never the artifact bodies. If a returned discrepancy is too coarse to locate to a span, fall back to an in-main full-chain re-read of `spec.md` + `design.md` and disclose that heavier read (R3 AC1). The classification and any halt below stay yours — the reader only locates.

For each issue found:
- **Fix it directly** in design.md if the spec is clearly authoritative (e.g., a missing requirement, a naming mismatch, a boundary violation)
- **Stop and ask the user** if the conflict is ambiguous (e.g., the spec is underspecified and the design made a reasonable but uncertain assumption, or a spec requirement may need revision based on what the design revealed)

## Pre-panel validation

Before the panel's first pass, run `python <script-path>/validate_spec.py specs/F<n>-<slug>/ --pre-panel design` and route its result per `references/panel-review.md` § Pre-panel validation.

## Design Panel Review

After the spec-design consistency check is complete, run the design panel against `specs/F<n>-<slug>/02_design.md` following the loop described in `references/panel-review.md`.

Panelists: `telescoping-sdd:architect`, `telescoping-sdd:testability-reviewer`, `telescoping-sdd:security-reviewer`.

Pass the current design.md and the approved spec.md. Deferred concerns from this panel can target `tasks.md`.

## Validation and approval

After the panel review is complete, run validation:

```bash
python <script-path>/validate_spec.py specs/F<n>-<slug>/
```

**Stop and ask the user to review design.md before proceeding.**

If the user requests a change at this gate (before approving), do not apply it silently — route it through `references/panel-review-modes.md § "Handling change requests at the review gate"` (substantive change re-enters the panel loop; trivial wording is a synthesizer fix + Self-Check, panel-skip-eligible), then re-present. No hash exists yet, so there is no re-stamp or cascade.

When the user approves, run:

```bash
python <script-path>/validate_spec.py specs/F<n>-<slug>/ --approve design
```
