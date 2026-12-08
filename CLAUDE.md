# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This repo serves two purposes:

1. **A Claude Code plugin** at `telescoping-sdd/` — its skills are invoked as `/telescoping-sdd:<skill-name>` (e.g., `/telescoping-sdd:project-blueprint`). The plugin manifest is `telescoping-sdd/.claude-plugin/plugin.json` (name: `telescoping-sdd`).
2. **A Claude Code marketplace** defined by `.claude-plugin/marketplace.json` (name: `neonghost-marketplace`) that publishes the `telescoping-sdd` plugin.

**Telescoping Spec-Driven Development.** `project-blueprint` and `spec-driven-dev` compose into one methodology at two altitudes: `project-blueprint` emits `blueprint/PLAN.md` (which decomposes the project into ordered features), and `spec-driven-dev` consumes one feature from `PLAN.md` to drive its Specify → Design → Tasks → Implement loop. `PLAN.md` is the seam between the two tiers — a sequential handoff, not containment. A secondary seam runs through **Cross-Feature Contracts** (PLAN's optional `## Cross-Feature Contracts` section): each `### CFC-N` entry binds multiple features at PLAN time and surfaces in each participating feature's SDD cycle via `[CFC-N]` tags on acceptance criteria (spec.md) and enforcement tasks (tasks.md). The shared `scripts/cfc_parser.py` enforces format symmetry between producer and consumer; full design in `telescoping-sdd/documentation/CFC.md`.

**Stack profiles and the architecture-config seam.** `spec-driven-dev` selects a stack *profile* — `python`, `java`, or the architecture-neutral `generic` (for infra, static sites, Claude-skill authoring, and anything without a Python/Java marker; it disables the two language-specific advisory checks). The profile is resolved once via the precedence `explicit --language flag > persisted .sdd/architecture.json > marker auto-detect` (auto-detect falls back to `generic`, never silently to `python`) and persisted by an explicit op: `validate_spec.py --set-language` (SDD side) or `validate_blueprint.py --write-arch-config`, which reads the `**Architecture token:**` from `ARCHITECTURE.md` and writes the same store (blueprint side). The shared `scripts/arch_config.py` owns the read/write/resolve logic and the token grammar so the prose layer and both validators can't drift; `scripts/tests/test_arch_config.py` asserts the round-trip + producer/consumer vocabulary symmetry. The same store also holds the project's rigour **posture** (`critical`, `standard` or `vibe`), written only by either validator's `--set-posture`; `archive_pass.py --posture` overrides it for one run and `--posture-report` prints the resolved posture and the working-file root. The stack value is advisory, the posture selects the panel default, and neither is part of any content hash, so the store never interacts with the `--approve`/CFC cascade.

## Repository Layout

| Path | Purpose |
|---|---|
| `.claude-plugin/marketplace.json` | Marketplace manifest; lists `telescoping-sdd` at `./telescoping-sdd` |
| `telescoping-sdd/.claude-plugin/plugin.json` | Plugin manifest |
| `telescoping-sdd/skills/<name>/SKILL.md` | Plugin skills (`project-blueprint`, `spec-driven-dev`) — invoked as `/telescoping-sdd:<name>` |
| `telescoping-sdd/agents/*.md` | Every executor + persona invoked by a skill (auto-discovered by Claude Code at plugin tier 4) |
| `telescoping-sdd/agent-references/` | Canonical source for the shared self-review, memory and write-location discipline (`agent-self-review-instructions.md`, `agent-memory-instructions.md`, `agent-write-location-instructions.md`). The load-bearing content is **inlined into each executor agent body** (agent files are system prompts and cannot resolve a relative `Read` path at runtime); these files are the maintainer-facing source of truth — keep the inlined copies in sync with them. Kept OUT of `agents/` so the plugin loader does not mis-discover them as subagents. |
| `telescoping-sdd/scripts/` | Shared validators (`archive_pass.py`, `blueprint_common.py`, `trajectory.py`, `content_hash.py`, `artifact_resolution.py`, `approval_records.py`, `pending_review.py`, `cfc_parser.py`, `arch_config.py`, `done_definition.py`) and their tests, plus `panel_yield.py` — the read-only, maintainer-facing aggregator that reports `archive_pass.py`'s per-seat `panel=` yield tokens per artifact and pass. The God-module split (audit R3.1) extracted four concerns out of `blueprint_common` (2,153 → 771 lines at the split; 1,663 after v2.27.1 added the shared approval-flow wrappers — the convergence gate, `plan_approval`, binding reports and the audit): `trajectory.py` (the `### Trajectory` table machinery — a leaf), `content_hash.py` (the versioned content-hash basis + `## Approval` grammar — a layer over trajectory), `artifact_resolution.py` (the `NN_`-prefix-aware artifact resolver + `run_cli_failclosed` — a leaf), and `pending_review.py` (the `.sdd/pending-review.json` marker lifecycle). `blueprint_common` imports the leaves/layers at the top and `pending_review` at the bottom, and re-exports all of them, so `from blueprint_common import resolve_artifact` / `compute_content_hash` / `trim_trajectory_table` / `upsert_pending_entry` still resolve. `approval_records.py` (Unit C0) is a further leaf over `content_hash`: the `## Approval` record grammar (upstream bindings, convergence override), display safety, and shared operator text. Layering (no cycles): `{trajectory, artifact_resolution}` ← `content_hash` ← `approval_records` ← `blueprint_common` ← `pending_review`. `cfc_parser.py` is a stdlib-only leaf (the CFC grammar, the code mask and the task-line grammar) imported by `blueprint_common` and `archive_pass` as well as by both validators. `findings_removal.py` (an approval removes its own artifact's panel findings) and `working_state_checks.py` (the stray-`.sdd/` and `.gitignore`-coverage warnings) are leaves over `approval_records`, imported directly by both validators. `artifact_lint.py` (Set 14) is a stdlib-only leaf over `{cfc_parser, project_link, content_hash}` holding the altitude signals, the SHA-shaped-token shape and the section skips; both validators call its `lint_artifact` and report findings as WARN-only checks through `blueprint_common.add_lint_checks`, which imports `LintReport` only under `TYPE_CHECKING`. `pre_panel.py` (Set 14) classifies a `--pre-panel <phase>` run's checks as `EXPECTED`, `USER` or `DRAFTER` and renders the report; it sits over `blueprint_common` and `approval_records`, is imported by both validators, and no shared module imports it. `done_definition.py` (Set 15) holds the Definition of Done: R2's four conditions, the ledger reader, the milestone-row lookup and the one-byte, hash-neutral tick; it is a layer over `{blueprint_common, content_hash, cfc_parser, spec_dirname}`, takes the completion gate as an injected runner, and is imported only by the project-blueprint skill's `done_cli.py` (the `--check-done` / `--mark-done` modes and PLAN validation's Done WARNs). `check_approval` stays in `blueprint_common` (it builds a `ValidationResult`). |
| `telescoping-sdd/documentation/CFC.md` | Cross-Feature Contracts design spec (shared between the two skills) |

## Skill Structure

Every skill folder under `telescoping-sdd/skills/` follows this layout:

```
<skill-name>/
├── SKILL.md            # Required - main skill file with YAML frontmatter
├── scripts/            # Optional - executable code (Python, Bash, etc.)
├── references/         # Optional - documentation loaded as needed
└── assets/             # Optional - templates, fonts, icons
```

## Naming Conventions

- **Skill folders:** kebab-case only (`my-cool-skill`). No spaces, underscores, or capitals.
- **SKILL.md:** Must be exactly `SKILL.md` (case-sensitive). No variations.
- **No README.md** inside skill folders. All documentation goes in SKILL.md or `references/`.
- Skill and plugin names must not contain "claude" or "anthropic" (reserved).
- The `name` field in SKILL.md frontmatter must match the folder name.

## SKILL.md Format

Every SKILL.md requires YAML frontmatter with `---` delimiters:

```yaml
---
name: skill-name-in-kebab-case
description: What it does and when to use it. Include specific trigger phrases users would say.
---
```

- `description` must include BOTH what the skill does AND when to use it (trigger phrases), under 1024 characters
- No XML angle brackets (`<` `>`) anywhere in frontmatter
- Optional fields: `license`, `compatibility`, `allowed-tools`, `metadata` (author, version, mcp-server, tags, status)
- `metadata.status` is `stable` (ready for day-to-day use), `beta` (feature-complete and in regular use, but still hardening), or `experimental` (usable but in development). The README skill table mirrors this in a Status column.

After frontmatter, write instructions in Markdown following this structure: Instructions/Steps, Examples, Troubleshooting.

## Progressive Disclosure

Skills use three levels to minimize token usage:

1. **YAML frontmatter** — always in Claude's system prompt (trigger info only)
2. **SKILL.md body** — loaded when Claude determines the skill is relevant
3. **Linked files** (`references/`, `scripts/`, `assets/`) — loaded only as needed

Keep SKILL.md under 5,000 words. Move detailed docs to `references/` and link to them.

## Subagent Priority (load-bearing)

Claude Code resolves `subagent_type` invocations by priority, highest to lowest: CLI `--agents` → project `.claude/agents/` → user `~/.claude/agents/` → plugin `agents/` → built-in.

Every executor and panel persona invoked by the skills lives at `telescoping-sdd/agents/` and is auto-discovered at plugin tier 4 — no separate install step is required. Skills call them with the namespaced form (`subagent_type: "telescoping-sdd:architect"`, etc.), which resolves directly via the plugin tier.

Skills relying on this are the per-phase drafting + panel-review steps inside `project-blueprint` and `spec-driven-dev`.

## Common Commands

```bash
# Validate the marketplace and plugin
claude plugin validate .
claude plugin validate ./telescoping-sdd

# When releasing: bump `version` in BOTH telescoping-sdd/.claude-plugin/plugin.json
# AND .claude-plugin/marketplace.json's plugin entry; keep them in lockstep.
# plugin.json is authoritative — the marketplace entry mirror exists for metadata display.

# Validate skill-specific artifacts (end-user facing)
python telescoping-sdd/skills/spec-driven-dev/scripts/validate_spec.py specs/F1-<slug>/
python telescoping-sdd/skills/project-blueprint/scripts/validate_blueprint.py blueprint/
# Read-only check before an artifact's first panel pass (writes nothing; exit 1 on a DRAFTER item)
python telescoping-sdd/skills/spec-driven-dev/scripts/validate_spec.py specs/F1-<slug>/ --pre-panel spec

# Run the test suite (python/pip are NOT on PATH — use the venv directly).
# One-time setup (the .venv is gitignored, so a fresh clone must create it; Python 3.10+):
#   python3 -m venv .venv && .venv/bin/pip install pytest -r telescoping-sdd/skills/project-blueprint/scripts/requirements.txt
.venv/bin/pytest telescoping-sdd/ -q                                 # full suite
.venv/bin/pytest telescoping-sdd/scripts/tests/ -q                   # shared-script tests only
.venv/bin/pytest telescoping-sdd/scripts/tests/test_archive_pass.py::test_mode_flags_are_mutually_exclusive -q  # single test
```

Tests live in three places: `telescoping-sdd/scripts/tests/` covers shared scripts (`archive_pass.py`, `blueprint_common.py`), fixture-manifest consistency, and skill→subagent resolution; per-skill tests live under `telescoping-sdd/skills/project-blueprint/scripts/tests/` **and** `telescoping-sdd/skills/spec-driven-dev/scripts/tests/`. There is no pytest config file. CI runs the full suite on Python 3.10, 3.12 and 3.13 via `.github/workflows/tests.yml`; you can also run it manually with the `.venv/bin/pytest telescoping-sdd/ -q` invocation above.

## Loading the Plugin

**Dev mode (edits propagate live, session only):**
```bash
# from the repo root:
claude --plugin-dir "$(pwd)/telescoping-sdd"
```
Or use an absolute path to the plugin folder. Run `/reload-plugins` after edits.

**Persistent install (cache-backed, edits require reinstall to take effect):**
```
/plugin marketplace add /absolute/path/to/telescoping-sdd
/plugin install telescoping-sdd@neonghost-marketplace
```

## Panel Review: Phase-Dependent Triggers and Strict-Bar Convergence Mode

Both skills share a panel-review loop. On rich documents the panel keeps surfacing real-but-downstream-deferrable HIGH concerns and never converges. **Strict-bar mode** recalibrates the panel to *this-phase* concerns once the trajectory shows convergence-shaped spinning; an **exit cross-check** runs one normal pass to audit the filter before exiting.

`archive_pass.py` requires `--phase {1,2,3}` and drives phase-dependent trigger logic:
- **Phase 1:** existing `Deferred → DOWNSTREAM` accumulation drives the strict-bar signal; no tag mechanism.
- **Phase 2 / 3:** the synthesizer prefixes every HIGH `Concern` with `[contract]`, `[detail]` (Phase 3 only), or `[upstream]` when recording it (the tags are synthesizer-owned advisory labels — see `panel-review.md` § Concern tagging). `[upstream]` auto-routes to halt votes regardless of disposition. Phase 3's strict-bar signal switches from `Deferred → DOWNSTREAM` accumulation to `[detail]`-tag accumulation (Phase 3 has no further phase to defer to). The script stashes a `tags=dXuYcZ` substring in the `### Trajectory` Notes so subsequent passes can compare.

Auto-detection is live: after every NORMAL archive `archive_pass.py` emits a `STRICT-BAR-SIGNAL:` advisory on stdout when both trigger conditions are met. The synthesizer reads the advisory and asks the user before switching mode.

The shared `telescoping-sdd/scripts/archive_pass.py` carries `--strict-bar` / `--cross-check` flags that stamp the `### Trajectory` Notes column.

The **authoritative operational spec** is each skill's `references/panel-review.md` (`## Concern tagging (Phase 2 and 3)`) and `references/panel-review-convergence.md` (`## Strict-Bar Convergence Mode`) plus `references/strict-bar-prompts.md`.

## Cross-Feature Contracts (CFC)

PLAN's optional `## Cross-Feature Contracts` section commits invariants that span multiple features. Each `### CFC-N` entry has four required fields (Participating features, Contract, Per-feature AC, Enforcement) and is bound mechanically:
- **Producer** (`validate_blueprint.py`) parses the section. On `--approve plan` it refreshes a per-CFC content-hash sub-block before computing the document hash; on PLAN validation (`--phase plan` / default) it emits `orphaned-stale-content` WARNs when a previously-bound spec drifts from the current CFC text.
- **Consumer** (`validate_spec.py`) parses participating-feature membership and enforces that each participating feature's `spec.md` carries the `Per-feature AC` line with a `[CFC-N]` tag on a THEN clause; for features named in `Enforcement` prose (bare `F<n>` token, word-boundary), `tasks.md` must carry a `[CFC-N]`-tagged enforcement task.
- **Shared parser** (`scripts/cfc_parser.py`) owns all CFC regexes and the four-field `CFCEntry` so producer and consumer can never drift in format interpretation. The parser-contract test suite (`scripts/tests/test_cfc_parser_contract.py`) asserts the symmetry.

Authoring discipline lives in `skills/project-blueprint/references/plan-template.md` (`## Cross-Feature Contracts` section), with consumer-side obligations in `skills/spec-driven-dev/references/phase-{specify,design,tasks}.md`. The full design rationale and v1/v2 split is in `telescoping-sdd/documentation/CFC.md`.
