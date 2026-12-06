"""Shared CFC (Cross-Feature Contracts) parser.

Imported by both `validate_blueprint.py` (producer) and `validate_spec.py`
(consumer). Owns:
  * The CFC section header / entry / field regexes.
  * The four-field `CFCEntry` parsed representation.
  * `extract_cfc_section`, `parse_cfc_entries`, `detect_near_miss_cfc_header`.
  * Whole-number `[CFC-N]` tag regex and a `extract_cfc_tags` helper.
  * Word-boundary `\\bF\\d+\\b` feature-ID matcher.
  * Normalization primitive used by structured content hashing.

Per CFC.md `## Deferred to v2`, the *cascade machinery* (`cfc_consistency.py`)
is intentionally deferred. The *parser layer* is shared here to prevent
producer/consumer drift on the file format itself.

The module is dependency-free (stdlib only) so both validators can import
it without sys.path acrobatics beyond the existing
telescoping-sdd/scripts/ path-append they already do for `blueprint_common`.

See `documentation/CFC.md` (the spec) and CFC.md decision C from the
post-implementation review for context.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional


# ---------------------------------------------------------------------------
# CFC section + entry parsing
# ---------------------------------------------------------------------------

# Strict header regex — case-sensitive, no trailing colon, no extra spaces.
CFC_HEADER_PATTERN = re.compile(r"^##\s+Cross-Feature Contracts\s*$", re.MULTILINE)

# `### CFC-N: <title>` entry header. The number must be a non-zero, no-
# leading-zero decimal integer — `CFC-007` and `CFC-7` would int() to the
# same number and silently collide with each other in the uniqueness check
# (per P3-12 from the post-implementation review).
CFC_ENTRY_PATTERN = re.compile(r"^###\s+CFC-(\d+):\s*(.+?)\s*$", re.MULTILINE)
CFC_ENTRY_NUMBER_FORMAT = re.compile(r"^(0|[1-9]\d*)$")

# Field-detection patterns. Each accepts an optional markdown bullet prefix
# (`- ` or `* `) so the plan-template's bulleted form works. The post-marker
# whitespace uses `[ \t]*` (horizontal whitespace only) rather than `\s*`
# (which would match newlines via backtracking on empty values and slurp the
# next line into the captured group — see decision P1-9 from the post-
# implementation code review for the bug this guards against).
_FIELD_PREFIX = r"^[ \t]*(?:[-*][ \t]+)?"
CFC_FIELD_PATTERNS: dict[str, re.Pattern[str]] = {
    "Participating features": re.compile(
        _FIELD_PREFIX + r"\*\*Participating features:\*\*[ \t]*(.+)$", re.MULTILINE
    ),
    "Contract": re.compile(
        _FIELD_PREFIX + r"\*\*Contract:\*\*[ \t]*(.+)$", re.MULTILINE
    ),
    "Per-feature AC": re.compile(
        _FIELD_PREFIX + r"\*\*Per-feature AC:\*\*[ \t]*(.+)$", re.MULTILINE
    ),
    "Enforcement": re.compile(
        _FIELD_PREFIX + r"\*\*Enforcement:\*\*[ \t]*(.+)$", re.MULTILINE
    ),
}
CFC_FIELD_ORDER: tuple[str, ...] = (
    "Participating features",
    "Contract",
    "Per-feature AC",
    "Enforcement",
)

# Strict value regex for the Participating features field: F<n>, F<n>, ... only.
CFC_PARTICIPATING_VALUE_PATTERN = re.compile(r"^F\d+(?:,\s*F\d+)*$")

# Word-boundary feature-ID matcher for free-prose detection (per CFC.md M2).
FEATURE_ID_WORD_PATTERN = re.compile(r"\bF(\d+)\b")

# Whole-number CFC tag matcher (per CFC.md M2 — `[CFC-1]` must not match
# inside `[CFC-10]`). Code paths that ask "does this artifact contain
# `[CFC-<M>]`" must parse the captured integer and compare to <M>.
CFC_TAG_PATTERN = re.compile(r"\[CFC-(\d+)\]")

# --- Cross-skill seam grammars (audit R2.3) --------------------------------
#
# The producer (validate_blueprint) and consumer (validate_spec) sit on either
# side of the PLAN→spec/tasks seam and MUST interpret these formats identically.
# They previously compiled separate byte-identical copies in each validator with
# no symmetry test — the exact drift channel cfc_parser exists to close. They now
# live here, the single format owner, imported by both. test_cfc_parser_contract
# pins the symmetry.

# The `**PLAN feature identifier:** `F<n>`|`n/a`` line a spec.md carries to bind
# itself to a PLAN feature (or declare itself non-native, for CPD).
PLAN_FEATURE_ID_PATTERN = re.compile(
    r"^\*\*PLAN feature identifier:\*\*\s*`(F\d+|n/a)`", re.MULTILINE
)

# A tasks.md `[CFC-N]` enforcement-task binding is read by `find_cfc_tag_occurrences`
# (consumer) and `task_line_cfc_tags` (producer), below (Set 4 AD2): every tag on a
# task heading line or a detail-block checkbox bullet, outside code, comments and
# `## Panel Review`. The single-tag, checkbox-only TASKS_CHECKBOX_CFC_PATTERN is gone.

# A `### F<n>:` feature heading (captures the number).
FEATURE_HEADING_PATTERN = re.compile(r"^###\s+F(\d+):", re.MULTILINE)

_FEATURE_BREAKDOWN_SECTION = re.compile(
    r"## Feature Breakdown\s*\n(.*?)(?=\n## |\Z)", re.DOTALL
)


def feature_breakdown_numbers(plan_content: str) -> list[int]:
    """Feature numbers (`### F<n>:`) declared inside PLAN's ## Feature Breakdown,
    in document order (duplicates preserved so a caller can detect them).

    The producer and consumer both resolve "which features exist" through this
    one function, so a `### F<n>:` heading placed outside Feature Breakdown can't
    validate clean on the producer side while breaking every consuming spec
    (audit R2.3). Returns [] when the section is absent.
    """
    m = _FEATURE_BREAKDOWN_SECTION.search(plan_content)
    body = m.group(1) if m else ""
    return [int(g) for g in FEATURE_HEADING_PATTERN.findall(body)]


class CFCEntry:
    """Parsed representation of one ### CFC-N entry.

    Construction parses the four required fields out of the entry body via
    CFC_FIELD_PATTERNS. Producer-side adds extension behaviour
    (`structured_content_hash`) by mixing in or subclassing this type; the
    consumer side uses the parsed fields directly via the `fields` dict.
    """

    def __init__(
        self,
        number: int,
        title: str,
        body: str,
    ):
        self.number = number
        self.title = title
        self.body = body
        self.fields: dict[str, Optional[str]] = {
            name: None for name in CFC_FIELD_ORDER
        }
        self.field_order_observed: list[str] = []
        self.field_duplicates: dict[str, int] = {}
        self._parse_fields()

    def _parse_fields(self) -> None:
        observed: list[tuple[int, str, str]] = []
        for name, pattern in CFC_FIELD_PATTERNS.items():
            for m in pattern.finditer(self.body):
                observed.append((m.start(), name, m.group(1).strip()))
        observed.sort(key=lambda t: t[0])
        seen: dict[str, int] = {}
        for _pos, name, value in observed:
            seen[name] = seen.get(name, 0) + 1
            if self.fields[name] is None:
                self.fields[name] = value
                self.field_order_observed.append(name)
        self.field_duplicates = {
            name: count for name, count in seen.items() if count > 1
        }

    def participating_features(self) -> list[int]:
        """Return the integer F<n> identifiers from Participating features, or [] if unparseable.

        Duplicates are preserved in the return order (matches the source) so
        a duplicate-detection check elsewhere can flag them. The
        `structured_content_hash` consumer sorts AND dedupes — a benign
        cosmetic-fix-causes-orphan WARN is prevented by deduping before
        hashing (per P2-9 from the post-implementation review).
        """
        value = self.fields.get("Participating features")
        if value is None:
            return []
        if not CFC_PARTICIPATING_VALUE_PATTERN.match(value):
            return []
        return [int(m.group(1)) for m in FEATURE_ID_WORD_PATTERN.finditer(value)]

    def enforcement_owners(self) -> list[int]:
        """Return F<n> identifiers named in the Enforcement field (word-boundary), or [] if absent."""
        value = self.fields.get("Enforcement")
        if value is None:
            return []
        return [int(m.group(1)) for m in FEATURE_ID_WORD_PATTERN.finditer(value)]


def extract_cfc_section(content: str) -> Optional[tuple[int, int, str]]:
    """Locate the `## Cross-Feature Contracts` section.

    Returns `(start_offset, end_offset, body_text)` where start/end bound
    the section body (not including the header line itself), or None if
    the section is absent.

    The header must match `^## Cross-Feature Contracts\\s*$` exactly. Near-miss
    variants (lowercase 'f', trailing colon, extra whitespace) are rejected;
    use `detect_near_miss_cfc_header` to surface them.
    """
    m = CFC_HEADER_PATTERN.search(content)
    if m is None:
        return None
    body_start = m.end()
    next_h2 = re.search(r"^## ", content[body_start:], re.MULTILINE)
    body_end = body_start + next_h2.start() if next_h2 else len(content)
    return (body_start, body_end, content[body_start:body_end])


def parse_cfc_entries(section_body: str) -> list[CFCEntry]:
    """Parse all `### CFC-N` entries from a section body.

    Returns a list in document order. Each entry has its fields populated.
    Leading-zero or zero CFC numbers (`CFC-0`, `CFC-007`) are silently
    dropped — they collide with their canonical forms (`CFC-7`) under
    `int()` parsing and the soft-validation layer above flags the malformed
    heading. Use `parse_cfc_entries_with_malformed` if you need to surface
    the malformed entries for diagnostics.
    """
    entries, _malformed = parse_cfc_entries_with_malformed(section_body)
    return entries


def parse_cfc_entries_with_malformed(
    section_body: str,
) -> tuple[list[CFCEntry], list[str]]:
    """Same as `parse_cfc_entries` but also returns malformed heading strings.

    Headings whose number portion is not in the canonical decimal form
    (`^(0|[1-9]\\d*)$`) — e.g. `CFC-007` or `CFC-0` — are dropped from the
    returned `entries` list and surfaced in `malformed` so the validator
    can emit a clear "leading-zero / zero number rejected" diagnostic
    instead of silently accepting and colliding (per P3-12).
    """
    entries: list[CFCEntry] = []
    malformed: list[str] = []
    matches = list(CFC_ENTRY_PATTERN.finditer(section_body))
    if not matches:
        return entries, malformed
    for i, m in enumerate(matches):
        raw_number = m.group(1)
        title = m.group(2).strip()
        if not CFC_ENTRY_NUMBER_FORMAT.match(raw_number) or raw_number == "0":
            malformed.append(f"CFC-{raw_number}: {title}")
            continue
        number = int(raw_number)
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(section_body)
        entries.append(
            CFCEntry(
                number=number,
                title=title,
                body=section_body[body_start:body_end],
            )
        )
    return entries, malformed


def detect_near_miss_cfc_header(content: str) -> Optional[str]:
    """Return the offending line if a near-miss CFC header is present.

    Catches case-drift, trailing punctuation, indentation, and stray
    whitespace that would cause silent extractor failure. Returns None if
    no near-miss is found (which includes the canonical-header case — that
    is handled by `extract_cfc_section` directly).

    Per P3-6 from the post-implementation review: indented headers
    (`   ## Cross-Feature Contracts`) are also detected — Markdown renderers
    sometimes treat indented `##` as a heading, but `CFC_HEADER_PATTERN`
    requires column-zero. The indented form is rejected with the same
    near-miss diagnostic so the user notices.
    """
    if CFC_HEADER_PATTERN.search(content):
        return None
    near_miss = re.compile(
        r"^[ \t]*##\s*[Cc]ross[-\s][Ff]eature\s+[Cc]ontracts?[\s:]*$",
        re.MULTILINE,
    )
    m = near_miss.search(content)
    if m:
        return m.group(0).rstrip()
    return None


# ---------------------------------------------------------------------------
# Shared Markdown code grammar (Set 4 C1, AD1)
# ---------------------------------------------------------------------------

# Moved verbatim from validate_spec.py (`_FENCE_OPEN_RE`, `_CODE_SPAN_RE`), which
# now aliases these objects. `collect_ac_citations` reads them unchanged;
# `mask_code` applies C1's fence rule on top of `FENCE_OPEN_PATTERN`.
FENCE_OPEN_PATTERN = re.compile(r"^[ \t]*(`{3,}|~{3,})")
CODE_SPAN_PATTERN = re.compile(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)")

_MAX_FENCE_INDENT = 3


def _fence_run(line: str) -> "Optional[tuple[str, int, int]]":
    """(char, run length, end of run) when `line` (no newline) starts with a
    fence-shaped run indented at most three spaces (CommonMark; a tab is not
    an indent here), else None."""
    m = FENCE_OPEN_PATTERN.match(line)
    if m is None:
        return None
    start = m.start(1)
    if start > _MAX_FENCE_INDENT or line[:start].strip(" "):
        return None
    run = m.group(1)
    return run[0], len(run), m.end(1)


def _fence_opener(line: str) -> "Optional[tuple[str, int]]":
    """(char, length) when `line` opens a fence under C1's fence rule: a
    backtick opener whose info string holds a backtick is not an opener."""
    run = _fence_run(line)
    if run is None:
        return None
    char, length, end = run
    if char == "`" and "`" in line[end:]:
        return None
    return char, length


def _fence_closer(line: str) -> "Optional[tuple[str, int]]":
    """(char, length) when `line` is closer-shaped: indent at most three
    spaces, a fence run, and nothing after it but whitespace."""
    run = _fence_run(line)
    if run is None:
        return None
    char, length, end = run
    if line[end:].strip():
        return None
    return char, length


def mask_code(text: str, *, spans: bool = True, html_comments: bool = False,
              mask_unclosed: bool = True) -> str:
    """I1. Same length and line count as `text`. Blanks fenced code blocks
    (C1's fence rule; the fence lines included), inline code spans per line
    when `spans` (an unclosed backtick masks nothing), and HTML comments when
    `html_comments`, in C1's single left-to-right scan: the first construct to
    open wins. An unclosed fence or comment runs to end of text, or masks
    nothing when `mask_unclosed` is False (C1's fail-safe). Spans are
    recognised even when `spans` is False. Pure.

    Linear time (design [SEAL-08]): spans pair each backtick run with the next
    unused run of equal length on its line through per-length cursors that
    only move forward; a failed `-->` search is cached, so k unclosed comment
    openers cost one search; fence closers come from a table of the longest
    closer-shaped line after each line, so an opener with no closer costs no
    search, and an opener with one is searched only up to it.
    """
    n = len(text)
    if n == 0:
        return text
    out = list(text)

    def blank(a: int, b: int) -> None:
        for i in range(a, b):
            if out[i] != "\n" and out[i] != "\r":
                out[i] = " "

    # Line table: start offsets and bodies (no trailing \n or \r).
    starts: "list[int]" = []
    bodies: "list[str]" = []
    pos = 0
    while pos <= n:
        nl = text.find("\n", pos)
        end = n if nl == -1 else nl
        starts.append(pos)
        body = text[pos:end]
        bodies.append(body[:-1] if body.endswith("\r") else body)
        if nl == -1:
            break
        pos = nl + 1
    nlines = len(starts)

    def line_end(i: int) -> int:
        nxt = starts[i + 1] - 1 if i + 1 < nlines else n
        return nxt

    # Longest closer-shaped line strictly after each line, per character.
    after_bt = [0] * nlines
    after_tl = [0] * nlines
    best_bt = best_tl = 0
    for i in range(nlines - 1, -1, -1):
        after_bt[i], after_tl[i] = best_bt, best_tl
        c = _fence_closer(bodies[i])
        if c is not None:
            if c[0] == "`":
                best_bt = max(best_bt, c[1])
            else:
                best_tl = max(best_tl, c[1])

    no_comment_close_from = n + 1  # a failed `-->` search from p caches p

    line = 0
    col = 0  # offset within the current line where scanning resumes
    while line < nlines:
        lstart = starts[line]
        body = bodies[line]
        if col == 0:
            op = _fence_opener(body)
            if op is not None:
                char, length = op
                limit = after_bt[line] if char == "`" else after_tl[line]
                close = -1
                if limit >= length:
                    for j in range(line + 1, nlines):
                        c = _fence_closer(bodies[j])
                        if c is not None and c[0] == char and c[1] >= length:
                            close = j
                            break
                if close != -1:
                    blank(lstart, line_end(close))
                    line = close + 1
                    col = 0
                    continue
                if mask_unclosed:
                    blank(lstart, n)
                    break
                # Fail-safe: the opener masks nothing; scan the line as text.
        # Inline scan of `body` from `col`: backtick runs and `<!--`.
        runs: "list[tuple[int, int]]" = []
        k = 0
        blen = len(body)
        while True:
            k = body.find("`", k)
            if k == -1:
                break
            e = k
            while e < blen and body[e] == "`":
                e += 1
            runs.append((k, e - k))
            k = e
        by_len: "dict[int, list[int]]" = {}
        for idx, (_, rl) in enumerate(runs):
            by_len.setdefault(rl, []).append(idx)
        cursor: "dict[int, int]" = {}
        ri = 0
        p = col
        jumped = False
        # Cached `<!--` position on this line: p only moves forward, so a
        # found opener at or after p is still the next one, and a failed
        # search stays failed (keeps the scan linear on a line of many
        # backtick runs and no comment opener).
        cmt_q = -2  # -2: not searched yet
        while True:
            while ri < len(runs) and runs[ri][0] < p:
                ri += 1
            next_run = runs[ri][0] if ri < len(runs) else blen
            next_cmt = -1
            if html_comments:
                if cmt_q == -2 or (cmt_q != -1 and cmt_q < p):
                    cmt_q = body.find("<!--", p)
                q = cmt_q
                if q != -1 and lstart + q < no_comment_close_from:
                    next_cmt = q
                elif q != -1:
                    # Known unclosed: every later opener is unclosed too.
                    next_cmt = -1
            if next_cmt != -1 and next_cmt < next_run:
                a = lstart + next_cmt
                close_at = text.find("-->", a + 4)
                if close_at == -1:
                    no_comment_close_from = a
                    if mask_unclosed:
                        blank(a, n)
                        return "".join(out)
                    p = next_cmt + 4
                    continue
                b = close_at + 3
                blank(a, b)
                # Resume after the comment, possibly on a later line.
                if b > lstart + blen:
                    nl_line = line
                    while nl_line + 1 < nlines and starts[nl_line + 1] <= b:
                        nl_line += 1
                    line = nl_line
                    col = b - starts[line]
                    jumped = True
                    break
                p = next_cmt + (b - a)
                continue
            if ri >= len(runs):
                break
            rstart, rl = runs[ri]
            lst = by_len[rl]
            c = cursor.get(rl, 0)
            while c < len(lst) and lst[c] <= ri:
                c += 1
            cursor[rl] = c
            if c < len(lst):
                closer_idx = lst[c]
                cstart, _ = runs[closer_idx]
                if spans:
                    blank(lstart + rstart, lstart + cstart + rl)
                p = cstart + rl
                ri = closer_idx + 1
                cursor[rl] = c + 1
            else:
                p = rstart + rl
                ri += 1
        if jumped:
            # Landing exactly at a line start re-enables the fence check there.
            if col > len(bodies[line]) and line + 1 < nlines:
                line += 1
                col = 0
            continue
        line += 1
        col = 0
    return "".join(out)


# ---------------------------------------------------------------------------
# Task-line grammar and [CFC-N] occurrences (Set 4 C1, AD2; I2–I5)
# ---------------------------------------------------------------------------

# Design [SEAL-11]: a [CFC-N] tag, a task id or a range endpoint whose digit run
# is longer than this is prose, decided by len() before any int() call, so the
# rule does not depend on the interpreter's integer-string conversion limit.
MAX_ID_DIGITS = 9

# A task heading line, with or without the `- [ ]`/`- [x]`/`- [X]` box.
# Departure from validate_spec's TASK_ENTRY_PATTERN (design [SEAL-15]): that
# pattern's `^###\s+` lets `\s` match a newline, so a bare `###` line followed
# by a `T3:` line read as one heading; `[ \t]+` keeps a heading on one line,
# and the box may be followed by any run of spaces or tabs, not only one space.
TASK_HEADING_PATTERN = re.compile(r"^###[ \t]+(?:- \[([ xX])\][ \t]+)?(T\d{1,9}):", re.MULTILINE)

# A `-` list item at any indent whose box is `[ ]`, `[x]` or `[X]`. A `*` or `+`
# item is not a checkbox bullet (AD2).
CHECKBOX_BULLET_PATTERN = re.compile(r"^[ \t]*-[ \t]+\[([ xX])\](?:[ \t]|$)", re.MULTILINE)

_SECTION_HEADING = re.compile(r"^##[ \t]")
_BULLET_MODE_EXCLUDED = re.compile(
    r"^##[ \t]+(?:Open Questions|Success Criteria|Approval|Panel Review)[ \t]*$"
)
_PANEL_REVIEW_HEADING = re.compile(r"^##[ \t]+Panel Review[ \t]*$")


@dataclass(frozen=True)
class TaskLine:
    """DM1. A task heading line or a checkbox bullet task line."""

    lineno: int
    kind: str  # "heading" | "bullet"
    task_id: Optional[str]
    checked: Optional[bool]
    text: str


@dataclass(frozen=True)
class CfcTagOccurrence:
    """DM2. One `[CFC-N]` tag outside code, comments and `## Panel Review`."""

    number: int
    lineno: int
    on_task_line: bool
    line: str
    task_id: Optional[str]


def _task_mask_lines(text: str) -> "list[str]":
    """C1's mask for the task-line readers: fences and HTML comments,
    fail-safe, with inline spans masked too."""
    return mask_code(text, html_comments=True, mask_unclosed=False).split("\n")


def _scan_task_lines(masked: "list[str]") -> "list[TaskLine]":
    has_heading = any(TASK_HEADING_PATTERN.match(line) for line in masked)
    out: "list[TaskLine]" = []
    if has_heading:
        current: "Optional[str]" = None
        for i, line in enumerate(masked):
            m = TASK_HEADING_PATTERN.match(line)
            if m:
                current = m.group(2)
                box = m.group(1)
                out.append(TaskLine(i + 1, "heading", current,
                                    None if box is None else box in "xX", line))
                continue
            if _SECTION_HEADING.match(line):
                current = None
                continue
            if current is not None:
                b = CHECKBOX_BULLET_PATTERN.match(line)
                if b:
                    out.append(TaskLine(i + 1, "bullet", current, b.group(1) in "xX", line))
        return out
    excluded = False
    for i, line in enumerate(masked):
        if _SECTION_HEADING.match(line):
            excluded = bool(_BULLET_MODE_EXCLUDED.match(line))
            continue
        if excluded:
            continue
        b = CHECKBOX_BULLET_PATTERN.match(line)
        if b:
            out.append(TaskLine(i + 1, "bullet", None, b.group(1) in "xX", line))
    return out


def iter_task_headings(text: str) -> "list[TaskLine]":
    """I2. Task heading lines (kind="heading") outside fenced code and HTML
    comments, fail-safe (C1's mask-scope table), in order. Pure."""
    return [t for t in _scan_task_lines(_task_mask_lines(text)) if t.kind == "heading"]


def iter_task_lines(text: str) -> "list[TaskLine]":
    """I3. AD2's task lines in order: headings plus detail-block checkbox
    bullets when any heading exists, else the bullet-form tasks. Pure."""
    return _scan_task_lines(_task_mask_lines(text))


def find_cfc_tag_occurrences(text: str) -> "list[CfcTagOccurrence]":
    """I4. Every [CFC-N] outside fenced code, inline code, HTML comments and
    ## Panel Review (read over mask_code(text, html_comments=True,
    mask_unclosed=False)). Every tag on a line is yielded. A digit run longer
    than MAX_ID_DIGITS is prose. Pure."""
    raw = text.split("\n")
    masked = _task_mask_lines(text)
    by_line = {t.lineno: t for t in _scan_task_lines(masked)}
    out: "list[CfcTagOccurrence]" = []
    in_panel = False
    for i, line in enumerate(masked):
        if _SECTION_HEADING.match(line):
            in_panel = bool(_PANEL_REVIEW_HEADING.match(line))
        if in_panel:
            continue
        task = by_line.get(i + 1)
        for m in CFC_TAG_PATTERN.finditer(line):
            digits = m.group(1)
            if len(digits) > MAX_ID_DIGITS:
                continue
            out.append(CfcTagOccurrence(
                number=int(digits), lineno=i + 1, on_task_line=task is not None,
                line=raw[i].rstrip("\r"), task_id=task.task_id if task else None,
            ))
    return out


def task_line_cfc_tags(text: str) -> "list[int]":
    """I5. CFC numbers of the I4 occurrences with on_task_line=True. Pure."""
    return [o.number for o in find_cfc_tag_occurrences(text) if o.on_task_line]


# ---------------------------------------------------------------------------
# CFC tag extraction
# ---------------------------------------------------------------------------

# Fenced code-block matcher (triple-backtick or triple-tilde). Used to strip
# code examples before scanning for THEN lines / tag matches, so an
# illustrative AC inside a code example doesn't count as a real binding.
_FENCED_CODE_BLOCK = re.compile(
    r"(?ms)^([ \t]*)(?P<fence>`{3,}|~{3,})[^\n]*\n.*?\n[ \t]*(?P=fence)[ \t]*$"
)


def _strip_fenced_code_blocks(text: str) -> str:
    """Return `text` with fenced code blocks replaced by blank lines (preserves line numbers)."""
    def _blank_replacement(m: re.Match[str]) -> str:
        return "\n" * m.group(0).count("\n")
    return _FENCED_CODE_BLOCK.sub(_blank_replacement, text)


# THEN-line matcher: accepts optional leading whitespace and an optional
# markdown bullet prefix (`- ` or `* `) so list-style ACs are detected
# alongside narrative-style ones. Per P2-5 from the post-implementation
# code review.
_THEN_LINE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?THEN\b[^\n]*$", re.MULTILINE)


def extract_cfc_tags(text: str) -> list[int]:
    """Return CFC numbers from `[CFC-N]` tags on THEN-prefixed lines (whole-number, per M2).

    Fenced code blocks are stripped before the scan — an illustrative `THEN ...
    [CFC-1]` line inside a triple-backtick code example does not count as a
    real binding (per P2-4 from the post-implementation code review).

    The THEN-line matcher accepts optional bullet prefixes (`- THEN`, `* THEN`)
    per P2-5. Tags anywhere else in the text are ignored here — use
    `find_misplaced_cfc_tags` to surface tags outside THEN-binding contexts.
    """
    text = _strip_fenced_code_blocks(text)
    numbers: list[int] = []
    for m in _THEN_LINE.finditer(text):
        line = m.group(0)
        numbers.extend(int(g) for g in CFC_TAG_PATTERN.findall(line))
    return numbers


def find_misplaced_cfc_tags(text: str) -> list[tuple[int, str]]:
    """Return `[CFC-N]` tags that appear outside an acceptable location.

    Acceptable locations per the spec: a THEN line inside an
    `**Acceptance Criteria:**` block (spec.md) or a checkbox line (tasks.md
    — checked by the caller, not here). Fenced code blocks are excluded
    entirely. This helper exists so consumer-side validation can emit
    "tag in wrong location" rather than the misleading "missing tag"
    when an author put `[CFC-N]` on a GIVEN/WHEN line, in a requirement
    header, in body prose, or in a single-line GIVEN/WHEN/THEN compression.

    Returns a list of `(cfc_number, offending_line)` tuples. Per P2-3.
    """
    stripped = _strip_fenced_code_blocks(text)
    misplaced: list[tuple[int, str]] = []
    for m in CFC_TAG_PATTERN.finditer(stripped):
        # Find the full line containing this match.
        line_start = stripped.rfind("\n", 0, m.start()) + 1
        line_end = stripped.find("\n", m.end())
        if line_end == -1:
            line_end = len(stripped)
        line = stripped[line_start:line_end]
        # Acceptable on a THEN line (multi-line GIVEN/WHEN/THEN form).
        if _THEN_LINE.match(line):
            continue
        misplaced.append((int(m.group(1)), line.strip()))
    return misplaced


# ---------------------------------------------------------------------------
# Hashing normalization primitive
# ---------------------------------------------------------------------------

def normalize_for_hash(text: str) -> str:
    """Apply the CFC.md normalization rules: NFC + whitespace collapse + line trim + blank-line collapse.

    Used by per-CFC structured content hashing (producer side). The four
    steps run in order:

      1. Unicode NFC normalization (visually-identical strings with different
         code-point sequences hash identically).
      2. Whitespace collapse: every run of `[ \\t]+` collapses to a single
         space. NBSP (U+00A0) is intentionally NOT included — it must
         survive as a distinct character to defeat whitespace-trick edits.
      3. Line trim: leading and trailing whitespace per line is stripped.
      4. Blank-line collapse: runs of consecutive blank lines reduce to one.
    """
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
