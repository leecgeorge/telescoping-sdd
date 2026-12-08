"""Doctrine pins for the condenser-table check (Set 16).

Binds the finding-ID line form, the ten panelist prefixes, the condenser's
output and proposal rules and step 2's check sub-step across both tiers'
`panel-review.md`, the persona files and `agents/panel-condenser.md`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PLUGIN = _REPO_ROOT / "telescoping-sdd"
_SCRIPTS = _PLUGIN / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

SDD_PR = _PLUGIN / "skills" / "spec-driven-dev" / "references" / "panel-review.md"
BP_PR = _PLUGIN / "skills" / "project-blueprint" / "references" / "panel-review.md"
TIERS = (SDD_PR, BP_PR)
AGENTS = _PLUGIN / "agents"

# The ten pairs, held here so a drift in the code or either doctrine copy fails.
PREFIXES = {
    "architect": "arch",
    "critic": "crit",
    "delivery-manager": "dm",
    "devils-advocate": "da",
    "ops-reviewer": "ops",
    "pragmatist": "prag",
    "security-reviewer": "sec",
    "simplifier": "simp",
    "testability-reviewer": "tr",
    "user-advocate": "ua",
}

ID_LINE_FORM = "`- [SEVERITY] {<id>} <one-line concern> — <one-line rationale>`"
OLD_LINE_FORM = "`- [SEVERITY] <one-line concern> — <one-line rationale>`"
REGRESSION_ORDER = "any `[REGRESSION]` tag after the severity tag and before the ID"
ANCHOR_COPY = "its `id` copied from that `[HIGH]` line's ID in the file"
PAIR_RE = re.compile(r"`([a-z][a-z-]*)` `([a-z]{2,4})`")

# Personas that write findings files, by batch (T8–T10).
PERSONAS = [
    "architect",
    "critic",
    "delivery-manager",
    "devils-advocate",
    "ops-reviewer",
    "pragmatist",
    "security-reviewer",
    "simplifier",
    "testability-reviewer",
    "user-advocate",
]

CONDENSER = AGENTS / "panel-condenser.md"

# Files that write or read a findings line.
AGENT_FILES = [AGENTS / f"{name}.md" for name in PERSONAS] + [CONDENSER]

PERSONA_PREFIX_RE = re.compile(r"Your finding ID prefix is `([a-z]{2,4})`\.")
PERSONA_ANCHOR_COPY = "its `id` copied from that `[HIGH]` line's ID in the file you wrote"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _findings_paragraph(path: Path) -> str:
    lines = [l for l in _read(path).split("\n") if "**Findings to disk, manifest in-thread.**" in l]
    assert len(lines) == 1, path
    return lines[0]


# --- T7: step 1 -------------------------------------------------------------


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step1_findings_line_carries_id_both_tiers(path: Path) -> None:
    para = _findings_paragraph(path)
    assert ID_LINE_FORM in para
    assert REGRESSION_ORDER in para
    assert "`<prefix>-<NN>`" in para and "`<prefix>-D<NN>`" in para
    assert OLD_LINE_FORM not in _read(path)


def test_step1_findings_paragraph_identical_across_tiers() -> None:
    assert _findings_paragraph(SDD_PR) == _findings_paragraph(BP_PR)


def test_prefixes_unique_and_equal_to_code_and_both_copies() -> None:
    import compact_table

    assert len(set(PREFIXES.values())) == len(PREFIXES) == 10
    assert compact_table.FINDING_ID_PREFIXES == PREFIXES
    for path in TIERS:
        pairs = dict(PAIR_RE.findall(_findings_paragraph(path)))
        assert pairs == PREFIXES, path


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step1_anchors_copy_high_ids(path: Path) -> None:
    assert ANCHOR_COPY in _findings_paragraph(path)


# --- T8–T10: personas -------------------------------------------------------


def _output_format(path: Path) -> str:
    text = _read(path)
    start = text.index("## Output Format")
    nxt = text.find("\n## ", start + 1)
    return text[start : nxt if nxt != -1 else len(text)]


@pytest.mark.parametrize("path", AGENT_FILES, ids=lambda p: p.stem)
def test_agent_findings_line_carries_id(path: Path) -> None:
    text = _read(path)
    assert "{<id>}" in text, path
    assert OLD_LINE_FORM.strip("`") not in text, path


@pytest.mark.parametrize("name", PERSONAS)
def test_persona_states_its_own_prefix_once(name: str) -> None:
    section = _output_format(AGENTS / f"{name}.md")
    found = PERSONA_PREFIX_RE.findall(_read(AGENTS / f"{name}.md"))
    assert found == [PREFIXES[name]], (name, found)
    assert PERSONA_PREFIX_RE.search(section), name
    assert "`- [SEVERITY] {<id>} <one-line concern> — <one-line rationale>`" in section
    assert "`## Declined (strict-bar)`" in section


@pytest.mark.parametrize("name", PERSONAS)
def test_persona_anchor_ids_copied_from_file(name: str) -> None:
    section = _output_format(AGENTS / f"{name}.md")
    returned = next(l for l in section.split("\n") if l.startswith("**What you return in-thread**"))
    assert PERSONA_ANCHOR_COPY in returned, name


def test_persona_list_covers_all_ten_panelists() -> None:
    assert sorted(PERSONAS) == sorted(PREFIXES)


# --- T11: the condenser -----------------------------------------------------


def _section(text: str, heading: str) -> str:
    """The section under a line that is exactly `heading`, up to the next `## `."""
    m = re.search(rf"^{re.escape(heading)}$", text, re.MULTILINE)
    assert m, heading
    nxt = text.find("\n## ", m.end())
    return text[m.start() : nxt if nxt != -1 else len(text)]


def _condenser() -> str:
    return _read(CONDENSER)


def _step(n: int) -> str:
    what = _section(_condenser(), "## What to do")
    m = re.search(rf"^{n}\. .*$", what, re.MULTILINE)
    assert m, f"step {n}"
    return m.group(0)


def _set14_landed() -> bool:
    """The landed predicate: `**Altitude rule.**` occurs in § The Loop step 1 of
    the SDD panel-review.md."""
    text = _read(SDD_PR)
    loop = _section(text, "## The Loop")
    step1 = loop.split("\n2. ", 1)[0]
    return "**Altitude rule.**" in step1


def test_condenser_inputs_name_output_path_and_never_manifest() -> None:
    inputs = _section(_condenser(), "## Inputs (from the dispatch prompt)")
    assert "**output path**" in inputs
    assert "-p<PASS>-panel-condenser.md" in inputs
    assert "-p<PASS>-panel-condenser-repair.md" in inputs
    assert "**failed table's path**" in inputs
    assert "`ID-VIOLATION:` and `FILE:` lines" in inputs
    assert "never given manifest IDs, anchors or gists" in inputs


def test_condenser_altitude_input_follows_landed_predicate() -> None:
    inputs = _section(_condenser(), "## Inputs (from the dispatch prompt)")
    has_input = "`**Altitude rule.**` paragraph" in inputs
    assert has_input == _set14_landed()


def test_condenser_writes_table_and_returns_one_line() -> None:
    step5 = _step(5)
    assert "**Write the table, and nothing else, to the output path**" in step5
    assert "`CONDENSER WROTE <path> — <R> data rows.`" in step5
    assert "`[DECLINED]` rows included" in step5
    intro = _condenser().split("## Inputs", 1)[0]
    assert "return one line" in intro


def test_condenser_writes_no_other_file() -> None:
    body = _condenser()
    boundaries = _section(body, "## Boundaries (what you must NOT do)")
    assert "Write the table only to the output path you were given, and write no other file." in boundaries
    assert "write anything to disk" not in body
    for n in range(1, 6):
        _step(n)
    assert not re.search(r"^6\. ", _section(body, "## What to do"), re.MULTILINE)


def test_condenser_fail_closed_writes_no_table_file() -> None:
    section = _section(_condenser(), "## Fail closed on an unusable input")
    assert "write no table file" in section
    assert "`CONDENSER REFUSED — cannot read findings file(s): <path> (<reason>)" in section


def test_condenser_proposal_rule_reroute_and_altitude_only() -> None:
    step4 = _step(4)
    assert "`Sealed → [DEF-NN]`" in step4
    assert "re-raises an entry of the artifact's `### Deferred dispositions`" in step4
    altitude = "`Deferred → design.md` (spec) or `Deferred → ARCHITECTURE.md` (SCOPE)"
    assert (altitude in step4) == _set14_landed()
    assert "On a Phase 1 artifact" in step4
    assert "the orchestrator disposes" in step4


def test_condenser_never_proposes_addressed_or_user_decisions() -> None:
    step4 = _step(4)
    assert (
        "Never propose `Addressed`, `Accepted as risk`, `User input needed` or `Halt and re-scope`, "
        "and never `Sealed` except as the reroute." in step4
    )
    assert "given no terminality state" in step4


def test_condenser_empty_deferred_list_proposes_no_reroute() -> None:
    assert "when that list is empty, propose no reroute" in _step(4)


def test_condenser_declined_rows_described() -> None:
    body = _condenser()
    step1, step2 = _step(1), _step(2)
    assert "`## Declined (strict-bar)`" in step1
    assert "one `[DECLINED]` row per declined candidate or merged group of candidates" in step2
    assert "exactly `[DECLINED]` on a declined row" in body


def test_condenser_repair_is_id_only_with_nearest_earlier_merge() -> None:
    step2 = _step(2)
    assert "changes only `ANCHOR-REFS` and `SOURCE` cells and adds no row" in step2
    assert "attach an ID only to a row whose `CONCERN` states that finding" in step2
    assert (
        "merging it into the nearest earlier surviving row with equal `SEVERITY` (`[REGRESSION]` included) and `SCOPE`"
        in step2
    )
    assert "each ID appears in exactly one row" in step2
    assert "copied from the files and never invented" in step2


def test_fix_instruction_rule_agrees_with_validator() -> None:
    import compact_table

    bullet = next(l for l in _condenser().split("\n") if l.startswith("- **FIX-INSTRUCTION**"))
    assert "optional on every row" in bullet
    header = "| ROW | ANCHOR-REFS | SEVERITY | SOURCE | SCOPE | CONCERN | DISPOSITION-PROPOSAL | FIX-INSTRUCTION |"
    sep = "|---|---|---|---|---|---|---|---|"
    kinds = [
        ("arch-01", "[HIGH]", "[contract]", ""),
        ("arch-01", "[MED]", "", ""),
        ("arch-01", "[LOW] [REGRESSION]", "", ""),
        ("arch-D01", "[DECLINED]", "", ""),
        ("arch-01", "[HIGH]", "[contract]", "Sealed → [DEF-01]"),
    ]
    for anchors, sev, scope, proposal in kinds:
        for fix in ("", "edit it"):
            row = f"| 1 | {anchors} | {sev} | architect | {scope} | c | {proposal} | {fix} |"
            assert compact_table.validate_compact_table(f"{header}\n{sep}\n{row}\n", phase=3) == [], (sev, fix)


# --- T12: step 2 ------------------------------------------------------------

I9_COMMANDS = (
    "python -B <shared-script-path>/compact_table.py --check-findings --phase <N> "
    "'<findings-path-1>' '<findings-path-2>' '<findings-path-3>'",
    "python -B <shared-script-path>/compact_table.py --check '<table-path>' --expect-rows <R> --phase <N> "
    "'<findings-path-1>' '<findings-path-2>' '<findings-path-3>'",
    "python -B <shared-script-path>/compact_table.py --check '<repair-path>' --repair-of '<table-path>' "
    "--expect-rows <R> --phase <N> '<findings-path-1>' '<findings-path-2>' '<findings-path-3>'",
)
DM5_REGEX = r"`^CONDENSER WROTE (\S.*) — ([0-9]+) data rows\.$`"
OUTPUT_PATH = "`<root>/.sdd/panel-findings/<findings_scope>/<artifact-stem>-p<PASS>-panel-condenser.md`"


def _step2(path: Path) -> str:
    loop = _section(_read(path), "## The Loop")
    m = re.search(r"^2\. \*\*Synthesize in-thread\*\*.*?(?=^3\. For each remaining concern)", loop, re.S | re.M)
    assert m, path
    return m.group(0)


def _step2_main(path: Path) -> str:
    return _step2(path).split("\n", 1)[0]


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_check_substep_present(path: Path) -> None:
    block = _step2(path)
    assert "**Check sub-step — mechanical, read-only.**" in block
    assert "**Check sub-step**" in _step2_main(path)


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_runs_check_findings_before_dispatch(path: Path) -> None:
    block = _step2(path)
    assert "after the manifest-presence check has finished and before the condenser dispatch" in block
    assert "falls back without dispatching the condenser" in block
    assert "names each file and line" in block
    assert "`FILE:` line's `high=` list" in block


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_holds_i9_commands_verbatim(path: Path) -> None:
    block = _step2(path)
    for cmd in I9_COMMANDS:
        assert cmd in block, cmd
    assert "Add `--strict-bar` to every one of these commands on a STRICT-BAR pass only" in block
    assert "`'` inside a path as `'\\''`" in block


def test_step2_byte_identical_across_tiers() -> None:
    assert _step2(SDD_PR) == _step2(BP_PR)


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_dispatch_inputs_exact_and_no_manifest_data(path: Path) -> None:
    main = _step2_main(path)
    assert (
        "passing it exactly the N findings-file paths, the artifact-under-review path, the phase number "
        f"and the output path {OUTPUT_PATH}" in main
    )
    assert "never the manifests' IDs, anchors or gists" in main
    assert "`ROW | ANCHOR-REFS | SEVERITY | SOURCE | SCOPE | CONCERN | DISPOSITION-PROPOSAL | FIX-INSTRUCTION`" in main


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_dispatch_list_follows_landed_predicate(path: Path) -> None:
    has = "On a Phase 1 artifact the condenser dispatch also includes, verbatim, the `**Altitude rule.**` paragraph" in _step2_main(path)
    assert has == _set14_landed()


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_return_regex_and_path_match_is_failed_check(path: Path) -> None:
    block = _step2(path)
    assert DM5_REGEX in block
    assert "before you build any command" in block
    assert "not the output path you dispatched (an exact string match), is a failed check" in block


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_routes_by_exit_code(path: Path) -> None:
    block = _step2(path)
    assert "Exit 4 goes to the one repair dispatch" in block
    assert "any other non-zero exit, including one the check does not list, falls back" in block
    assert "There is never a second repair." in block
    assert "uncited IDs alone exit 1 and fall back" in block
    assert "no row is evidenced to state those findings" in block


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_repair_dispatch_merged_touched_by_eye(path: Path) -> None:
    block = _step2(path)
    assert "<artifact-stem>-p<PASS>-panel-condenser-repair.md`" in block
    assert "the failed table's path and the check's `ID-VIOLATION:` and `FILE:` lines verbatim" in block
    assert "each `MERGED:` pair's `CONCERN` cells" in block
    assert "each touched HIGH row's `CONCERN`" in block
    assert "no ID is lost" in block
    assert "diff -u" not in block


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_keeps_gist_comparison_and_manifest_presence(path: Path) -> None:
    main = _step2_main(path)
    assert "**manifest-presence check first.**" in main
    assert "its `CONCERN` matches the manifest gist" in main


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_has_no_census_or_awk(path: Path) -> None:
    block = _step2(path)
    assert "awk" not in block
    assert "Census sub-step" not in block
    assert "census" not in block.lower()


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_note_rows_regraded_under_guard(path: Path) -> None:
    main = _step2_main(path)
    assert "For each `NOTE:` line" in main
    assert "under step 3's **Re-grades** guard" in main


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_declined_rows_not_projected_audit_reads_them(path: Path) -> None:
    main = _step2_main(path)
    assert "`[DECLINED]` rows are never projected and never counted toward the pass's HIGHs" in main
    assert "the declined-candidate audit reads them from the table that passed the check" in main
    assert "`## Declined (strict-bar)` sections" in main


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_step2_table_files_removed_by_reentry_clear_and_approval(path: Path) -> None:
    main = _step2_main(path)
    assert "the next re-entry clear removes them" in main
    assert "an approval removes them with the findings files" in main


# --- T13: digest, Working files, Rigour posture, Tapered roster, Pass summary --


def _digest_item(path: Path, n: int) -> str:
    section = _section(_read(path), "## Minimum to run the NORMAL loop")
    m = re.search(rf"^{n}\. .*$", section, re.MULTILINE)
    assert m, (path, n)
    return m.group(0)


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_digest_names_check_and_lists_halt_and_rescope(path: Path) -> None:
    item2, item3 = _digest_item(path, 2), _digest_item(path, 3)
    assert "writes one compact disposition-proposal table to its output path" in item2
    assert "`compact_table.py`" in item3
    assert "by identity per anchor" not in item3
    assert "`Halt and re-scope`" in item3
    assert "fall back to the raw findings" in item3


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_tapered_roster_one_seat_runs_condenser_and_check(path: Path) -> None:
    section = _section(_read(path), "## Tapered roster")
    assert "A one-seat pass runs the condenser and the check like any other pass." in section
    assert not re.search(r"\d", section.split("\n", 1)[1].replace("`<k>` of 3", ""))
    assert len(section.split()) <= 400


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_rigour_posture_names_step2_check(path: Path) -> None:
    section = _section(_read(path), "## Rigour posture")
    assert "the step 2 check" in section
    assert "census" not in section


def _degraded_bullet(path: Path) -> str:
    section = _section(_read(path), "## Pass summary surface")
    return next(l for l in section.split("\n") if "degraded-mode disclosure" in l)


@pytest.mark.parametrize("path", TIERS, ids=["sdd", "blueprint"])
def test_pass_summary_names_failed_check_reattachment_and_limit(path: Path) -> None:
    bullet = _degraded_bullet(path)
    assert "the check failed" in bullet
    assert "census" not in bullet
    assert "a findings-file defect, by file and line" in bullet
    assert "the rows its `MERGED:` and `TOUCHED:` lines name" in bullet
    assert "more than five" in bullet


# --- T14: strict-bar inspectability instruction -----------------------------

STRICT_BAR_PROMPTS = tuple(
    _PLUGIN / "skills" / t / "references" / "strict-bar-prompts.md" for t in ("spec-driven-dev", "project-blueprint")
)


@pytest.mark.parametrize("path", STRICT_BAR_PROMPTS, ids=["sdd", "blueprint"])
def test_inspectability_instruction_names_declined_section(path: Path) -> None:
    section = _section(_read(path), "## Inspectability instruction (all phases)")
    quote = next(l for l in section.split("\n") if l.startswith("> "))
    assert "under a `## Declined (strict-bar)` heading in your findings file" in quote
    assert "`- {<prefix>-D<NN>} <candidate> — <exclusion category>`" in quote
    assert "never equals one of your finding IDs" in quote
    assert "`No new concerns` with an empty declined list is not a valid strict-bar response." in quote
    # The audit paragraph after the blockquote is unchanged.
    assert "The synthesizer reads each panelist's declined list" in section


# --- T15: mode statements in panel-review-modes.md --------------------------

MODES = tuple(
    _PLUGIN / "skills" / t / "references" / "panel-review-modes.md" for t in ("spec-driven-dev", "project-blueprint")
)
MODE_STATEMENTS = {
    "## Lightweight Mode (single-pass panel)": "The pass runs the condenser and the check as step 2 says.",
    "## When to Skip the Panel": "A skipped pass dispatches no panelist, so it runs neither the condenser nor the check.",
    "## Scoped late pass (manually scoped)": (
        "A scoped pass runs the condenser and the check as `panel-review.md` § The Loop step 2 says; "
        "the scope governs what panelists read, not how their findings are synthesized."
    ),
}


@pytest.mark.parametrize("heading", list(MODE_STATEMENTS))
@pytest.mark.parametrize("path", MODES, ids=["sdd", "blueprint"])
def test_modes_file_sections_state_condenser_use(path: Path, heading: str) -> None:
    # The same sentence, once, in each tier's section (the sections themselves
    # carry tier-specific wording elsewhere).
    section = _section(_read(path), heading)
    assert section.count(MODE_STATEMENTS[heading]) == 1


def test_scoped_statement_sits_in_summary_and_disposal_paragraph() -> None:
    for path in MODES:
        para = next(l for l in _read(path).split("\n") if l.startswith("**Summary and disposal.**"))
        assert MODE_STATEMENTS["## Scoped late pass (manually scoped)"] in para


# --- T16: mode statements in panel-review-convergence.md --------------------

CONVERGENCE = tuple(
    _PLUGIN / "skills" / t / "references" / "panel-review-convergence.md" for t in ("spec-driven-dev", "project-blueprint")
)


def _subsection(text: str, heading: str) -> str:
    m = re.search(rf"^{re.escape(heading)}$", text, re.MULTILINE)
    assert m, heading
    nxt = re.search(r"^#{2,3} ", text[m.end():], re.MULTILINE)
    return text[m.start() : m.end() + (nxt.start() if nxt else len(text))]


@pytest.mark.parametrize("path", CONVERGENCE, ids=["sdd", "blueprint"])
def test_strict_bar_pass_line_names_check_with_flag(path: Path) -> None:
    sub = _subsection(_read(path), "### Running a strict-bar pass")
    lines = [l for l in sub.split("\n") if "compact_table.py" in l and "--strict-bar" in l]
    assert len(lines) == 1, lines
    assert "Run the condenser and the check" in lines[0]


@pytest.mark.parametrize("path", CONVERGENCE, ids=["sdd", "blueprint"])
def test_exit_cross_check_runs_check_without_flag(path: Path) -> None:
    sub = _subsection(_read(path), "### Exit cross-check")
    assert "it runs the condenser and the check without `--strict-bar`" in sub
