# Scope Template

Use this template when creating `SCOPE.md` for a new project blueprint.

**Citations.** Cite by stable name (a label, symbol, file path, PR number or release tag), never by a line number, commit SHA or blueprint hash, and never reference a commit SHA; a baseline that has to be pinned names a release tag or a PR. Cite a hand-off artifact by its path only. A derived spec's `**Master contract hash:**` field is the one exception.

---

# Project: [Project Name]

## Problem Statement

[What problem exists today? Who is affected? Why does this need to be solved? What happens if we don't solve it?]

## Target Users

### [User Type 1]

- **Role:** [Who they are]
- **Needs:** [What they need from this project]
- **Current Pain:** [How they solve this today and why it's inadequate]

### [User Type 2]

- **Role:** [Who they are]
- **Needs:** [What they need from this project]
- **Current Pain:** [How they solve this today and why it's inadequate]

## Goals

- [Goal 1 — specific, measurable outcome this project achieves]
- [Goal 2 — another concrete outcome]
- [Goal 3 — another concrete outcome]

## Non-Goals

- [Thing that could reasonably be in scope but is explicitly excluded, and why]
- [Another excluded item with rationale]
- [Another excluded item with rationale]

## Constraints

| Constraint | Details |
|-----------|---------|
| Timeline | [Deadline or time budget] |
| Team | [Team size, skill sets available] |
| Technology | [Required tech, existing systems to integrate with] |
| Budget | [Budget limitations if applicable] |
| Regulatory | [Compliance requirements if applicable] |

## Open Questions

> All questions must be resolved before proceeding to the next phase.

<!-- - [>] Q2: Which cache backend? — handed on to F7
     A question handed on to a later feature (F<n>) or another artifact is written as
     above, "handed on to <destination>": it is not answered, and it does not block.
     A resolved question is ticked, with its resolution:
     - [x] Q1: [Question] — Resolution: [answer] -->

- [ ] Q1: [Question about scope, users, or constraints]
- [ ] Q2: [Another question]

## Decision Points

- [Architecture must decide … — a choice that belongs to the architecture, recorded here instead of decided in this document. Not an approval gate.]
- [Another point the architecture must decide]

## Success Criteria

- [ ] [Measurable condition 1 — e.g., "Users can complete X in under Y seconds"]
- [ ] [Measurable condition 2]
- [ ] [Measurable condition 3]

## Panel Review

<!-- Populated by the skill across panel-review passes. archive_pass.py manages
     Trajectory and Sealed dispositions automatically; the synthesizer populates
     Latest pass detail per pass.

     Disposition vocabulary: Addressed / Deferred → <TARGET.md> / Sealed /
     Accepted as risk / User input needed / Halt and re-scope. Sealed and
     Accepted as risk must include "Defense: <reason>" in Notes. Severity tags
     in Latest pass detail are bracketed: [HIGH] / [MED] / [LOW], optionally
     [REGRESSION].

     See SKILL.md "Panel Review section format" for the normative spec. -->

### Trajectory

| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |
|------|------|-------|-------------|-----------|----------|--------|-------|

### Sealed dispositions

### Deferred dispositions

<!-- Auto-populated by archive_pass.py when a Deferred-disposed row is promoted; remains empty until first deferral. -->

### Latest pass detail

| Severity | Source | Concern | Disposition | Notes |
|----------|--------|---------|-------------|-------|

## Approval

- [ ] Approved to proceed to next phase
- **Content Hash:** `pending`
