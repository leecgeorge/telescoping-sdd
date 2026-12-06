# Tasks Template (Java)

Use this template when creating `tasks.md` for a Java project after an approved design.

## Written forms

Each form below leads with the line to copy into `tasks.md`.

**CFC enforcement task.** `### - [ ] T3: Add the ArchUnit rule [CFC-1]` — put the `[CFC-N]` tag at the end of the task heading line; a checkbox bullet in the task's detail block also counts. A tag in the Description, the summary table, a code span, a fenced block or an HTML comment binds nothing, and the validator warns about it.

**Requirement.** `- **Requirement:** owner-directed (owner decision 2026-11-20)` — for work the owner directed outside any requirement; the reference in parentheses is required. When the task also serves requirements, the R-list comes first in the field: `- **Requirement:** R1, owner-directed (follow-up to R3)`.

**Dependencies.** `- **Dependencies:** None` or `- **Dependencies:** T1, T2, T3` — a bare list: `None`, or task identifiers separated by commas, and nothing else. Values such as `None (first task)` or `T1–T3` fail it; put qualifiers in `**Description:**`.

**Task status.** The Summary-table Status decides a task's state, so the `tasks.md task heading checkbox agrees with its Status` WARN is expected between ticking a heading and updating its Status. It clears once the two agree. Convention: tick the heading when its Status is `Done` or `Withdrawn`; leave it unticked while the Status is `Not Started`, `In Progress` or `Blocked (environment)`.

- Withdrawn: Status `Withdrawn`, and one line in the task's detail block, `- **Withdrawn:** superseded by T7 after the design change`. A withdrawn task is exempt from the per-task field checks. `Withdrawn` replaces `Skipped`.
- Blocked by its environment: Status `Blocked (environment)`, and one line in the task's detail block, `- **Blocked (environment):** owner: platform team; re-evaluate when: the GPU runner is provisioned; capability tested: CUDA kernel build`. The completion gate lists it, and the feature is not shipped until the task is `Done` or `Withdrawn`.

Recording a task as `Withdrawn` or `Blocked (environment)` is a substantive edit that re-opens upstream review, not a pure tick: re-stamp with plain `--approve tasks`, not `--approve tasks --task-tick`.

**Citations.** Cite by stable name (a label, symbol, file path, PR number or release tag), never by a line number, commit SHA or blueprint hash, and never reference a commit SHA; a baseline that has to be pinned names a release tag or a PR. Cite a hand-off artifact by its path only. A derived spec's `**Master contract hash:**` field is the one exception.

---

# Tasks: [Feature Name]

**Spec:** `specs/[feature-name]/spec.md`
**Design:** `specs/[feature-name]/design.md`

## Summary

| Task | Description | Requirement | Dependencies | Parallel | Status |
|------|-------------|-------------|--------------|----------|--------|
| T1 | [Short description] | R1 | None | No | Not Started |
| T2 | [Short description] | R1 | T1 | Yes (with T3) | Not Started |
| T3 | [Short description] | R2 | T1 | Yes (with T2) | Not Started |
| T4 | [Short description] | R2 | T2, T3 | No | Not Started |

## Phase 1: Foundation

### - [ ] T1: [Short description]

- **Requirement:** R1
- **Description:** [What to do in 1-2 sentences]
- **Files:**
  - Read: `src/main/java/[package]/[Existing].java` — [what to understand from this file]
  - Create: `src/main/java/[package]/[NewClass].java`
  - Modify: `src/main/java/[package]/[Existing].java`
- **Dependencies:** None
- **Parallel:** No
- **Acceptance Criteria:**
  - GIVEN [precondition]
    WHEN [action]
    THEN [expected result]
- **Tests:**
  - `testExampleOne()` — [what this test verifies]
  - `testExampleTwo()` — [what this test verifies]
  - File: `src/test/java/[package]/[NewClass]Test.java`
- **Verification:** `mvn test -Dtest=[NewClass]Test`

### - [ ] T2: [Short description]

- **Requirement:** R1
- **Description:** [What to do]
- **Files:**
  - Read: `src/main/java/[package]/[Class].java` — [context needed from T1's output]
  - Create: `src/main/java/[package]/[NewClass].java`
- **Dependencies:** T1
- **Parallel:** Yes (with T3) — both depend only on T1 and touch separate files
- **Acceptance Criteria:**
  - GIVEN [precondition]
    WHEN [action]
    THEN [expected result]
- **Tests:**
  - `testExampleScenario()` — [what this test verifies]
  - File: `src/test/java/[package]/[NewClass]Test.java`
- **Verification:** `mvn test -Dtest=[NewClass]Test`

## Phase 2: Core Logic

### - [ ] T3: [Short description]

- **Requirement:** R2
- **Description:** [What to do]
- **Files:**
  - Read: `src/main/java/[package]/[Class].java` — [context needed]
  - Modify: `src/main/java/[package]/[Class].java`
- **Dependencies:** T1
- **Parallel:** Yes (with T2) — both depend only on T1 and touch separate files
- **Acceptance Criteria:**
  - GIVEN [precondition]
    WHEN [action]
    THEN [expected result]
- **Tests:**
  - `testExampleScenario()` — [what this test verifies]
  - File: `src/test/java/[package]/[Class]Test.java`
- **Verification:** `mvn test -Dtest=[Class]Test`

### - [ ] T4: [Short description]

- **Requirement:** R2
- **Description:** [What to do]
- **Files:**
  - Read: `src/main/java/[package]/[Class].java` — [context needed]
  - Modify: `src/main/java/[package]/[Class].java`
- **Dependencies:** T2, T3
- **Parallel:** No
- **Acceptance Criteria:**
  - GIVEN [precondition]
    WHEN [action]
    THEN [expected result]
- **Tests:**
  - `testIntegrationExample()` — [what this test verifies]
  - File: `src/test/java/[package]/[Class]Test.java`
- **Verification:** `mvn test` or `gradle test`

## Implementation Order

1. T1 — [rationale for going first]
2. T2, T3 — [can run in parallel, rationale]
3. T4 — [rationale, depends on T2 and T3]

## Implementation Deviations

> Phase-4 minor-deviation ledger — populated by the triage gate's minor path (`SKILL.md` § "Mid-implementation discovery"). Append-only during Phase 4; resolved at the Final-Check completion gate. Leave empty until a deviation is logged.

| Date | Task | What spec/design said | What was actually done | Why | Classification | Backport status |
|------|------|-----------------------|------------------------|-----|----------------|-----------------|

## TDD Exceptions

> Phase-4 TDD-cycle-skip log — appended by the calling Claude during Phase 4 when the test-first red→green→refactor cycle is skipped for a code-stack task. Append-only during Phase 4; `Resolution`-column updates (`pending` → `accepted` or `remediate`) are resolved at the Final-Check completion gate. Leave empty until a skip is logged. **Code stacks (python/java) only.** Not applicable for generic-profile tasks. (A code task that genuinely needs *no* test at all is not a skip — use the `**Tests:** none — <reason>` override instead.)

| Date | Task | Skip Reason | Resolution |
|------|------|-------------|------------|

## Open Questions

> All questions must be resolved before proceeding to implementation.

<!-- - [>] Q2: Which cache backend? — handed on to design.md
     A question handed on to a later feature (F<n>) or another artifact is written as
     above, "handed on to <destination>": it is not answered, and it does not block.
     A resolved question is ticked, with its resolution:
     - [x] Q1: [Question] — Resolution: [answer] -->

- [ ] Q1: [Task breakdown or ordering question]
  - **Resolution:** [To be filled when answered]

## Panel Review


<!-- Terminal Phase: must NOT contain a ### Deferred dispositions sub-section. archive_pass.py rejects --terminal archives with Deferred rows; validate_spec.py fails it in tasks.md, as validate_blueprint.py does for PLAN.md. -->
<!-- Populated by the skill across panel-review passes. archive_pass.py manages
     Trajectory and Sealed dispositions automatically; the synthesizer populates
     Latest pass detail per pass.

     This is the last artifact phase before implementation; concerns cannot be
     deferred forward. Disposition vocabulary: Addressed / Sealed / Accepted as
     risk / User input needed / Halt and re-scope. Sealed and Accepted as risk
     must include "Defense: <reason>" in Notes. Severity tags in Latest pass
     detail are bracketed: [HIGH] / [MED] / [LOW], optionally [REGRESSION].

     See SKILL.md "Panel Review section format" for the normative spec. -->

### Trajectory

| Pass | Date | HIGHs | Regressions | Addressed | Deferred | Sealed | Notes |
|------|------|-------|-------------|-----------|----------|--------|-------|

### Sealed dispositions

### Latest pass detail

| Severity | Source | Concern | Disposition | Notes |
|----------|--------|---------|-------------|-------|

## Approval

- [ ] Approved to proceed to implementation
- **Content Hash:** `pending`
