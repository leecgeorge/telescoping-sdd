"""Set 4 R16 — the promotion check, `archive_pass.py --heading-diff` (C8, AD19).

`heading_diff` compares the ATX headings of a snapshot and an artifact as
multisets of `(level, text)`; `--heading-diff` is its read-only CLI mode. The
check never writes, renames or deletes a file: restoring the snapshot is the
orchestrator's step.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_TESTS = Path(__file__).resolve().parent
_SHARED = _TESTS.parent
for _p in (_TESTS, _SHARED):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import archive_pass as ap  # noqa: E402
import _regex_test_helpers as h  # noqa: E402


# ===========================================================================
# T25 — the pure heading multiset diff
# ===========================================================================

_SNAP = "# Spec\n\n## Requirements\n\n### R10: Ten\n\nx\n\n### R11: Eleven\n\ny\n\n### R12: Twelve\n\nz\n"


def test_heading_diff_reports_dropped_headings():
    art = "# Spec\n\n## Requirements\n\nshort\n"
    d = ap.heading_diff(_SNAP, art)
    assert d.missing == ["### R10: Ten", "### R11: Eleven", "### R12: Twelve"]
    assert d.added == []


def test_heading_diff_reports_added_heading():
    d = ap.heading_diff(_SNAP, _SNAP + "\n### R13: Thirteen\n")
    assert d.missing == [] and d.added == ["### R13: Thirteen"]


def test_heading_diff_counts_duplicate_instances():
    snap = "## Notes\n\n## Notes\n"
    d = ap.heading_diff(snap, "## Notes\n")
    assert d.missing == ["## Notes"] and d.added == []


def test_heading_diff_reworded_heading_is_missing_plus_added():
    d = ap.heading_diff("### R1: Old name\n", "### R1: New name\n")
    assert d.missing == ["### R1: Old name"] and d.added == ["### R1: New name"]


def test_heading_diff_ticked_task_heading_is_not_a_rename():
    d = ap.heading_diff("### - [ ] T1: Build\n", "### - [x] T1: Build\n")
    assert d.missing == [] and d.added == []
    d = ap.heading_diff("### - [ ] T1: Build\n", "### - [X] T1: Build\n")
    assert d.missing == [] and d.added == []


def test_heading_diff_ignores_fenced_and_commented_headings():
    snap = "# A\n\n```\n## In a fence\n```\n\n<!--\n## In a comment\n-->\n"
    d = ap.heading_diff(snap, "# A\n")
    assert d.missing == [] and d.added == []


@pytest.mark.parametrize("line,heading", [
    ("#tag", None),
    ("    # indented code", None),
    ("#", "#"),
    ("   ### three spaces", "### three spaces"),
    ("## Closing ##", "## Closing"),
    ("## Closing#", "## Closing#"),
    ("###### Six", "###### Six"),
    ("####### Seven", None),
    ("#\tTabbed", "# Tabbed"),
])
def test_heading_diff_atx_grammar_rows(line, heading):
    d = ap.heading_diff(line + "\n", "")
    assert d.missing == ([] if heading is None else [heading])


@pytest.mark.parametrize("text,lines,headings", [
    ("# A\r\n## B\r\n", 2, ["# A", "## B"]),
    ("# A\r## B\n", 1, ["# A\r## B"]),
    ("# A\f## B\n", 1, ["# A\f## B"]),
    ("# A ## B\n", 1, ["# A ## B"]),
])
def test_heading_diff_line_split_rows(text, lines, headings):
    d = ap.heading_diff(text, "")
    assert d.snapshot_lines == lines and d.missing == headings


def test_heading_diff_setext_heading_not_counted():
    d = ap.heading_diff("Title\n=====\n\nSub\n---\n", "")
    assert d.missing == []


def test_heading_diff_nfc_against_nfd_is_a_rename():
    nfc, nfd = "## Café\n", "## Café\n"
    d = ap.heading_diff(nfc, nfd)
    assert d.missing == ["## Café"] and d.added == ["## Café"]


def test_heading_diff_backticked_comment_opener_does_not_hide_headings():
    snap = "Prose quoting `<!--` here.\n\n## Later\n"
    assert ap.heading_diff(snap, "").missing == ["## Later"]


@pytest.mark.parametrize("opener", ["```", "<!--"])
def test_heading_diff_unclosed_fence_or_comment_hides_nothing(opener):
    snap = f"# A\n\n{opener}\n\n## After the stray opener\n"
    assert ap.heading_diff(snap, "# A\n").missing == ["## After the stray opener"]


def test_heading_diff_empty_and_identical_files():
    d = ap.heading_diff("", "")
    assert (d.missing, d.added, d.snapshot_lines, d.artifact_lines) == ([], [], 0, 0)
    d = ap.heading_diff(_SNAP, "")
    assert d.artifact_lines == 0 and len(d.missing) == 5
    d = ap.heading_diff(_SNAP, _SNAP)
    assert d.missing == d.added == [] and d.snapshot_lines == d.artifact_lines == _SNAP.count("\n")


# ===========================================================================
# T26 — `archive_pass.py --heading-diff` mode and guard rows (I19)
# ===========================================================================

import os  # noqa: E402
import time  # noqa: E402


def _pair(tmp_path, snap: str, art: str, art_name: str = "01_spec.md"):
    s = tmp_path / "snapshot.md"
    a = tmp_path / art_name
    s.write_text(snap, encoding="utf-8", newline="")
    a.write_text(art, encoding="utf-8", newline="")
    return s, a


def _cli(snap_path, art_path, *extra):
    rc, out = h.run_archive(art_path, "--phase", "2", "--heading-diff", snap_path, *extra)
    return rc, out.splitlines()


def test_heading_diff_cli_dropped_headings_exit_5(tmp_path):
    s, a = _pair(tmp_path, _SNAP, "# Spec\n\n## Requirements\n")
    rc, lines = _cli(s, a)
    assert rc == 5
    assert [ln for ln in lines if ln.startswith("HEADING-DIFF: missing")] == [
        "HEADING-DIFF: missing ### R10: Ten", "HEADING-DIFF: missing ### R11: Eleven",
        "HEADING-DIFF: missing ### R12: Twelve"]
    assert lines[-1] == "HEADING-DIFF: 3 heading(s) missing"


def test_heading_diff_cli_duplicate_heading_instance_exit_5(tmp_path):
    s, a = _pair(tmp_path, "## Notes\n\n## Notes\n", "## Notes\n")
    assert _cli(s, a)[0] == 5


def test_heading_diff_cli_reworded_heading_exit_5(tmp_path):
    s, a = _pair(tmp_path, "### R1: Old\n", "### R1: New\n")
    rc, lines = _cli(s, a)
    assert rc == 5 and "HEADING-DIFF: added ### R1: New" in lines


def test_heading_diff_cli_fenced_heading_lines_ignored_exit_0(tmp_path):
    s, a = _pair(tmp_path, "# A\n\n```\n## fenced\n```\n", "# A\n\n```\n```\n")
    rc, lines = _cli(s, a)
    assert rc == 0 and lines[-1] == "HEADING-DIFF: clean"


def _listing(d: Path) -> dict:
    return {p.name: p.read_bytes() for p in d.iterdir()}


@pytest.mark.parametrize("art,code", [(_SNAP, 0), ("# Spec\n", 5)])
def test_heading_diff_cli_leaves_files_and_directory_unchanged(tmp_path, art, code):
    s, a = _pair(tmp_path, _SNAP, art)
    before = _listing(tmp_path)
    assert _cli(s, a)[0] == code
    assert _listing(tmp_path) == before


def test_heading_diff_cli_added_heading_exit_0(tmp_path):
    s, a = _pair(tmp_path, "# A\n", "# A\n## New\n")
    rc, lines = _cli(s, a)
    assert rc == 0 and lines == ["HEADING-DIFF: lines snapshot=1 artifact=2",
                                 "HEADING-DIFF: added ## New", "HEADING-DIFF: clean"]


def test_heading_diff_cli_prints_line_counts_and_shorter_warn(tmp_path):
    s, a = _pair(tmp_path, "# A\nx\ny\nz\n", "# A\n")
    rc, lines = _cli(s, a)
    assert rc == 0 and lines == ["HEADING-DIFF: lines snapshot=4 artifact=1",
                                 "HEADING-DIFF: WARN artifact is 3 lines shorter than the snapshot",
                                 "HEADING-DIFF: clean"]


def test_heading_diff_cli_output_order(tmp_path):
    s, a = _pair(tmp_path, "# A\n## Gone\nx\n", "# A\n## New\n")
    rc, lines = _cli(s, a)
    assert rc == 5 and lines == [
        "HEADING-DIFF: lines snapshot=3 artifact=2",
        "HEADING-DIFF: WARN artifact is 1 lines shorter than the snapshot",
        "HEADING-DIFF: missing ## Gone", "HEADING-DIFF: added ## New",
        "HEADING-DIFF: 1 heading(s) missing"]


def test_heading_diff_cli_bom_on_one_file_only(tmp_path):
    s, a = _pair(tmp_path, "﻿# A\n", "# A\n")
    rc, lines = _cli(s, a)
    assert rc == 0 and lines[-1] == "HEADING-DIFF: clean"


def test_heading_diff_cli_unreadable_snapshot_exits_3(tmp_path):
    _, a = _pair(tmp_path, "", "# A\n")
    rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", tmp_path / "nope.md")
    assert rc == 3 and f"error: cannot read snapshot {tmp_path / 'nope.md'} (not found)" in out
    rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", tmp_path)
    assert rc == 3 and "(a directory)" in out


def test_heading_diff_cli_unreadable_or_non_utf8_artifact_exits_3(tmp_path):
    s, a = _pair(tmp_path, "# A\n", "")
    a.write_bytes(b"# A\n\xff\xfe broken\n")
    rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", s)
    assert rc == 3 and f"error: cannot read artifact {a} (not valid UTF-8)" in out
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        a.write_text("# A\n", encoding="utf-8")
        a.chmod(0)
        try:
            rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", s)
            assert rc == 3 and "error: cannot read artifact" in out
        finally:
            a.chmod(0o644)


@pytest.mark.parametrize("kind", ["missing", "directory", "fifo"])
def test_heading_diff_cli_missing_or_non_regular_artifact_keeps_not_found_exit_3(tmp_path, kind):
    s = tmp_path / "snap.md"
    s.write_text("# A\n", encoding="utf-8")
    art = tmp_path / "art.md"
    if kind == "directory":
        art.mkdir()
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("no FIFOs on this platform")
        os.mkfifo(art)
    rc, out = h.run_archive(art, "--phase", "2", "--heading-diff", s)
    assert rc == 3 and f"error: artifact not found: {art}" in out


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_heading_diff_cli_fifo_snapshot_exits_3_without_blocking(tmp_path):
    _, a = _pair(tmp_path, "", "# A\n")
    fifo = tmp_path / "snap.fifo"
    os.mkfifo(fifo)
    t0 = time.monotonic()
    rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", fifo)
    assert rc == 3 and "(not a regular file)" in out
    assert time.monotonic() - t0 < h.CLI_TIMEOUT_SECS


@pytest.mark.parametrize("which", ["snapshot", "artifact"])
def test_heading_diff_cli_one_byte_over_cap_exits_3(tmp_path, which):
    big = "# A\n" + "x" * (ap._HEADING_DIFF_MAX_BYTES + 1 - 4)
    assert len(big.encode()) == ap._HEADING_DIFF_MAX_BYTES + 1
    s, a = _pair(tmp_path, big if which == "snapshot" else "# A\n", big if which == "artifact" else "# A\n")
    rc, out = _cli(s, a)
    assert rc == 3 and f"error: cannot read {which}" in "\n".join(out) and "(over the 5 MiB cap)" in "\n".join(out)
    exact = big[:-1]
    s, a = _pair(tmp_path, exact, exact)
    assert _cli(s, a)[0] == 0


def test_heading_diff_cli_backtick_path_printed_through_fallback(tmp_path):
    _, a = _pair(tmp_path, "", "# A\n")
    bad = tmp_path / "snap`shot.md"
    rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", bad)
    shown = ap._shown_arg(str(bad))
    assert rc == 3 and f"error: cannot read snapshot {shown} (not found)" in out


@pytest.mark.parametrize("other", [["--zone-diff", "x.md"], ["--posture-report"], ["--check"], ["--dry-run"]])
def test_heading_diff_combined_with_other_mode_exits_1(tmp_path, other):
    s, a = _pair(tmp_path, "# A\n", "# A\n")
    rc, out = h.run_archive(a, "--phase", "2", "--heading-diff", s, *other)
    assert rc == 1 and "cannot be combined with" in out and "--heading-diff" in out


def test_heading_diff_cli_terminal_filename_needs_no_terminal_flag(tmp_path):
    s, a = _pair(tmp_path, "### - [ ] T1: A\n### - [ ] T2: B\n", "### - [x] T1: A\n### - [ ] T2: B\n",
                 art_name="03_tasks.md")
    rc, out = h.run_archive(a, "--phase", "3", "--heading-diff", s)
    assert rc == 0 and "TERMINAL_FILENAMES" not in out
    a.write_text("### - [x] T1: A\n", encoding="utf-8")
    rc, out = h.run_archive(a, "--phase", "3", "--heading-diff", s)
    assert rc == 5 and "TERMINAL_FILENAMES" not in out


# ===========================================================================
# T33 — the promotion-check step in both tiers' doctrine (AD20)
# ===========================================================================

_SKILLS = _SHARED.parent / "skills"
_TIERS = ("spec-driven-dev", "project-blueprint")
_AD20_SENTENCE = (
    "After promoting, run `archive_pass.py '<artifact>' --phase <N> --heading-diff '<snapshot>'`: "
    "any non-zero exit restores, unless exit 5 and work-list Notes or approved edits backtick each "
    "`HEADING-DIFF: missing` line, saying removed or renamed.")


def _applying(tier: str) -> str:
    text = (_SKILLS / tier / "references" / "panel-review.md").read_text(encoding="utf-8")
    start = text.index("## Applying a pass's fixes")
    nxt = text.find("\n## ", start + 3)
    return text[start:] if nxt == -1 else text[start:nxt]


def _step_c(tier: str) -> str:
    text = (_SKILLS / tier / "references" / "hash-and-cascade.md").read_text(encoding="utf-8")
    start = text.index("(c) on pass, snapshot the live artifact")
    return text[start:text.index("Structural validation alone is NOT sufficient", start)]


def test_applying_section_carries_heading_diff_step_both_tiers():
    a, b = (_applying(t) for t in _TIERS)
    assert a == b
    assert len(_AD20_SENTENCE.split()) == 31
    assert "restore per § Working files. " + _AD20_SENTENCE in a
    for needle in ("--heading-diff", "any non-zero exit", "backtick each `HEADING-DIFF: missing` line",
                   "saying removed or renamed"):
        assert needle in a


def test_applying_section_word_count_unchanged():
    assert len(_applying("spec-driven-dev").split()) <= 1496
    for gone in ("There is no fast path for a small or LOW-only fix.", ", perhaps by a legitimate hand edit",
                 "The pass summary lists flipped approval-state keys as expected.",
                 "; the live file stays untouched"):
        assert gone not in _applying("spec-driven-dev"), gone


def test_hash_and_cascade_step_c_runs_heading_diff_both_tiers():
    a, b = (_step_c(t) for t in _TIERS)
    assert a == b
    assert "--heading-diff '<snapshot>'" in a and "any non-zero exit fails the draft" in a
    assert "exit 5 is excused only by the user-approved approach (brief item 3)" in a


def test_hash_and_cascade_step_c_points_to_double_backtick_example():
    assert "`troubleshooting.md` § Validator shows warnings but no failures" in _step_c("spec-driven-dev")
