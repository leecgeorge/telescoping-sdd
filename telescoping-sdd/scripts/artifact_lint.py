"""Shared artifact lint: altitude signals (R5) and SHA-shaped tokens (R8).

Set 14 (altitude enforcement). A stdlib-only leaf modelled on
`downstream_ref_guard.py`: it owns the altitude signals, the SHA token shape
and the section-skip table, and returns findings. It encodes no severity;
each validator turns findings into `warn_only=True` checks through
`blueprint_common.add_lint_checks`.

Layering: `{cfc_parser, project_link, content_hash}` <- `artifact_lint` <-
both validators.

Fences and inline code spans come from Set 4's reader, `cfc_parser.mask_code`
(design AD2); this module adds only `code_span_ranges`, which re-applies
CommonMark's closing rule to the openers `mask_code` chose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable, Literal, Mapping, NamedTuple, Optional

from cfc_parser import mask_code
from content_hash import approval_hash_matches
from project_link import MASTER_CONTRACT_HASH_LINE_RE

ArtifactKind = Literal["spec", "design", "tasks", "scope", "architecture", "plan"]

KINDS: "tuple[str, ...]" = ("spec", "design", "tasks", "scope", "architecture", "plan")
ALTITUDE_KINDS = frozenset({"spec", "scope"})
LINTS: "tuple[str, ...]" = ("altitude", "sha")


# ---------------------------------------------------------------------------
# Data models (design DM1-DM5)
# ---------------------------------------------------------------------------

class LintFinding(NamedTuple):
    """DM1. One finding on one line."""

    lint: str  # "altitude" or "sha"
    line_no: int  # 1-based
    label: str  # signal name (altitude) or the token (sha)
    check_name: str
    detail: str


class LintReport(NamedTuple):
    """DM2. Everything one artifact's lints produced."""

    findings: "tuple[LintFinding, ...]"
    lints_run: "tuple[str, ...]"
    suppressed: Optional[str]
    filename: str


@dataclass(frozen=True)
class LintView:
    """DM4. The artifact's text as the finders read it."""

    raw_lines: "tuple[str, ...]"
    unfenced_lines: "tuple[str, ...]"
    spans: "tuple[tuple[tuple[int, int], ...], ...]"
    skipped: "Mapping[str, tuple[bool, ...]]"


class AltitudeSignal(NamedTuple):
    """DM3. A named finder yielding 0-based line indexes."""

    name: str
    finder: "Callable[[LintView], Iterable[int]]"


# DM5 / AD6. Names are exact `##` heading texts.
_ALT_SPEC = frozenset({"Project Structure", "Decision Points", "Panel Review", "Approval"})
_SHA_ALL = frozenset({"Panel Review", "Approval"})
SKIP_SECTIONS: "Mapping[tuple[str, str], frozenset[str]]" = {
    ("altitude", "spec"): _ALT_SPEC,
    ("altitude", "scope"): _ALT_SPEC - {"Project Structure"},
    **{("sha", kind): _SHA_ALL for kind in KINDS},
}



# ---------------------------------------------------------------------------
# Inline code spans (I10)
# ---------------------------------------------------------------------------

def _backtick_runs(line: str) -> "list[tuple[int, int]]":
    runs: "list[tuple[int, int]]" = []
    i, n = 0, len(line)
    while i < n:
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            runs.append((i, j - i))
            i = j
        else:
            i += 1
    return runs


def code_span_ranges(
    unfenced_line: str, span_masked_line: str
) -> "tuple[tuple[int, int], ...]":
    """I10. Inline code spans on one line, as 0-based inclusive column ranges.

    A backtick run not inside an earlier span opens a span when `mask_code`
    blanked it; the span closes on the next run of equal length (CommonMark).
    Linear: per-length cursors only move forward.
    """
    runs = _backtick_runs(unfenced_line)
    by_len: "dict[int, list[int]]" = {}
    for k, (_, length) in enumerate(runs):
        by_len.setdefault(length, []).append(k)
    cursor: "dict[int, int]" = {length: 0 for length in by_len}
    out: "list[tuple[int, int]]" = []
    k = 0
    while k < len(runs):
        start, length = runs[k]
        opens = start < len(span_masked_line) and span_masked_line[start] != "`"
        closer = None
        if opens:
            idxs = by_len[length]
            c = cursor[length]
            while c < len(idxs) and idxs[c] <= k:
                c += 1
            cursor[length] = c
            if c < len(idxs):
                closer = idxs[c]
        if closer is None:
            k += 1
            continue
        cstart, clen = runs[closer]
        out.append((start, cstart + clen - 1))
        k = closer + 1
    return tuple(out)


# ---------------------------------------------------------------------------
# Section skips (AD6)
# ---------------------------------------------------------------------------

_H2 = re.compile(r"^ {0,3}##(?:[ \t\r]|$)(.*)$")
_CLOSING = re.compile(r"(?:[ \t]+#+)?[ \t\r]*$")


def _h2_name(line: str) -> Optional[str]:
    """The heading text of a CommonMark ATX `##` line, or None."""
    m = _H2.match(line)
    if m is None:
        return None
    rest = m.group(1)
    rest = _CLOSING.sub("", rest, count=1)
    return rest.strip(" \t")


def _skip_flags(heading_lines: "tuple[str, ...]", names: frozenset) -> "tuple[bool, ...]":
    flags: "list[bool]" = []
    skipping = False
    for line in heading_lines:
        name = _h2_name(line)
        if name is not None:
            skipping = name in names
        flags.append(skipping)
    return tuple(flags)


def _split(text: str) -> "tuple[str, ...]":
    return tuple(text.split("\n"))


def build_view(content: str, kind: str) -> LintView:
    """Build the `LintView` the finders read (DM4)."""
    if kind not in KINDS:
        raise ValueError(f"unknown artifact kind: {kind!r}")
    raw = _split(content)
    unfenced = _split(mask_code(content, spans=False, mask_unclosed=False))
    span_masked = _split(mask_code(content, spans=True, mask_unclosed=False))
    headings = _split(
        mask_code(content, spans=False, html_comments=True, mask_unclosed=False)
    )
    spans = tuple(code_span_ranges(u, m) for u, m in zip(unfenced, span_masked))
    skipped = {
        lint: _skip_flags(headings, SKIP_SECTIONS.get((lint, kind), frozenset()))
        for lint in LINTS
    }
    return LintView(raw, unfenced, spans, skipped)


# ---------------------------------------------------------------------------
# Path classification (AD11)
# ---------------------------------------------------------------------------

# The closed file-extension set: R5's operational "ends in a file extension".
# It errs toward inclusion; compared case-insensitively.
FILE_EXTENSIONS = frozenset("""
py pyi pyc pyx ipynb java kt kts groovy gradle scala class jar js mjs cjs ts
tsx jsx vue json jsonl yaml yml toml ini cfg conf env properties xml html htm
css scss less md markdown rst txt adoc csv tsv sql sh bash zsh fish ps1 bat cmd
go mod sum rs rb php pl c h cpp hpp cc cs swift tf tfvars hcl nix lock log pdf
png jpg jpeg gif svg ico webp diff patch j2 jinja tpl tmpl proto graphql
dockerfile gitignore editorconfig whl zip tar gz
""".split())

_DIGITS = re.compile(r"[0-9]+")
_DIGIT_RANGE = re.compile(r"[0-9]+-[0-9]+")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _has_file_extension(path: str) -> bool:
    if not path or any(ch.isspace() for ch in path):
        return False
    segment = re.split(r"[/\\]", path)[-1]
    if "." not in segment:
        return False
    return segment.rsplit(".", 1)[1].lower() in FILE_EXTENSIONS


def _is_file_path(token: str) -> bool:
    """AD11: a path separator, or a final dot-segment in the closed set."""
    return ("/" in token or "\\" in token) or _has_file_extension(token)


def _is_dotted_module(token: str) -> bool:
    """AD11: identifier segments joined by dots, at least two, and not a path."""
    if "." not in token or _is_file_path(token):
        return False
    return all(_IDENT.fullmatch(seg) for seg in token.split("."))


def _is_file_line(token: str) -> bool:
    """AD22 `file-line`: <path with closed-set extension>:N, :N-M or :N:C."""
    head, sep, last = token.rpartition(":")
    if not sep:
        return False
    if _DIGITS.fullmatch(last):
        head2, sep2, mid = head.rpartition(":")
        if sep2 and _DIGITS.fullmatch(mid) and _has_file_extension(head2):
            return True
        return _has_file_extension(head)
    if _DIGIT_RANGE.fullmatch(last):
        return _has_file_extension(head)
    return False


# ---------------------------------------------------------------------------
# Finder helpers
# ---------------------------------------------------------------------------

def _span_contents(view: LintView, i: int) -> "Iterable[str]":
    line = view.unfenced_lines[i]
    for a, b in view.spans[i]:
        j = a
        while j <= b and line[j] == "`":
            j += 1
        k = b
        while k >= j and line[k] == "`":
            k -= 1
        yield line[j:k + 1].strip()


def _prose(view: LintView, i: int) -> str:
    """The line with its inline code spans blanked."""
    line = view.unfenced_lines[i]
    spans = view.spans[i]
    if not spans:
        return line
    out = list(line)
    for a, b in spans:
        for c in range(a, b + 1):
            out[c] = " "
    return "".join(out)


_LEAD = "([\"'"
_TRAIL = ".,;:)]!?'\""


def _prose_tokens(text: str) -> "Iterable[str]":
    for tok in text.split():
        start, end = 0, len(tok)
        while start < end and tok[start] in _LEAD:
            start += 1
        while end > start and tok[end - 1] in _TRAIL:
            end -= 1
        if start < end:
            yield tok[start:end]


# ---------------------------------------------------------------------------
# The five candidate finders (AD22). Each yields 0-based line indexes, is
# pure, and runs in time linear in the line's length.
# ---------------------------------------------------------------------------

def _find_file_line(view: LintView) -> "Iterable[int]":
    for i in range(len(view.raw_lines)):
        if any(_is_file_line(c) for c in _span_contents(view, i)):
            yield i
        elif any(_is_file_line(t) for t in _prose_tokens(_prose(view, i))):
            yield i


def _is_call(content: str) -> bool:
    """An identifier or dotted identifier immediately followed by `(` whose
    closing `)` is in the same span. Each backward walk stops at the previous
    `(`, so the scan is linear."""
    last_close = content.rfind(")")
    prev = -1
    for p, ch in enumerate(content):
        if ch != "(":
            continue
        if p >= last_close:
            return False
        j = p
        while j > prev + 1 and (content[j - 1].isascii() and (content[j - 1].isalnum() or content[j - 1] in "_.")):
            j -= 1
        prev = p
        name = content[j:p]
        if name and all(_IDENT.fullmatch(seg) for seg in name.split(".")):
            return True
    return False


def _find_call_syntax(view: LintView) -> "Iterable[int]":
    for i in range(len(view.raw_lines)):
        if any(_is_call(c) for c in _span_contents(view, i)):
            yield i


def _find_dotted_module(view: LintView) -> "Iterable[int]":
    for i in range(len(view.raw_lines)):
        if any(_is_dotted_module(c) for c in _span_contents(view, i)):
            yield i


_NAME = r"[A-Za-z][A-Za-z0-9_.\-]*"
_NB = r"(?<![A-Za-z0-9_.\-])"
_INSTALL_CMDS = (
    r"python -m pip install", r"uv pip install", r"pip3 install", r"pip install",
    r"uv add", r"poetry add", r"pipenv install", r"conda install", r"npm install",
    r"npm i", r"yarn add", r"pnpm add", r"gem install", r"cargo add", r"go get",
)
_LIBRARY_PATTERNS = (
    re.compile(_NB + r"import[ \t]+" + _NAME),
    re.compile(_NB + r"from[ \t]+" + _NAME + r"[ \t]+import(?![A-Za-z0-9_])"),
    re.compile(_NB + r"(?:" + "|".join(c.replace(" ", r"[ \t]+") for c in _INSTALL_CMDS)
               + r")[ \t]+" + _NAME),
)
# Name joined to a specifier with no whitespace; a digit-led dotted version.
_PINNED = re.compile(_NB + _NAME + r"(?:===|==|!=|~=|>=|<=|>|<)[0-9][A-Za-z0-9_\-]*(?:\.[A-Za-z0-9_\-]+)+")


def _find_library_name(view: LintView) -> "Iterable[int]":
    for i, line in enumerate(view.unfenced_lines):
        if any(p.search(line) for p in _LIBRARY_PATTERNS) or _PINNED.search(line):
            yield i


_EMPHASIS = re.compile(r"[*_`]")
_SEPARATOR_CELL = re.compile(r":?-+:?")
_KEY_COLUMNS = frozenset({"field", "name", "column", "attribute"})
_TYPE_EXPR = (
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\[[^\[\]`]*\])?\??"
)
_TYPED_SPAN = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*[ \t]*:[ \t]*" + _TYPE_EXPR
    + r"(?:[ \t]*\|[ \t]*" + _TYPE_EXPR + r")*"
)


def _cells(line: str) -> "Optional[list[str]]":
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    inner = stripped[1:-1] if stripped.endswith("|") and len(stripped) > 1 else stripped[1:]
    return [c.strip() for c in inner.split("|")]


def _is_separator(line: str) -> bool:
    cells = _cells(line)
    return bool(cells) and all(_SEPARATOR_CELL.fullmatch(c) for c in cells)


def _is_schema_header(line: str, nxt: str) -> bool:
    cells = _cells(line)
    if not cells or not _is_separator(nxt):
        return False
    names = [_EMPHASIS.sub("", c).strip().lower() for c in cells]
    for k, name in enumerate(names):
        if name == "type":
            if (k > 0 and names[k - 1] in _KEY_COLUMNS) or (
                k + 1 < len(names) and names[k + 1] in _KEY_COLUMNS
            ):
                return True
    return False


def _find_field_list(view: LintView) -> "Iterable[int]":
    lines = view.unfenced_lines
    for i in range(len(lines)):
        if i + 1 < len(lines) and _is_schema_header(lines[i], lines[i + 1]):
            yield i
            continue
        typed = sum(1 for c in _span_contents(view, i) if _TYPED_SPAN.fullmatch(c))
        if typed >= 2:
            yield i


ALTITUDE_CANDIDATES: "tuple[AltitudeSignal, ...]" = (
    AltitudeSignal("file-line", _find_file_line),
    AltitudeSignal("call-syntax", _find_call_syntax),
    AltitudeSignal("dotted-module", _find_dotted_module),
    AltitudeSignal("library-name", _find_library_name),
    AltitudeSignal("field-list", _find_field_list),
)

# The shipped subset, in candidate order: the owner reviewed the calibration
# record and approved these three (Set 14, AD8). `library-name` was dropped
# (mostly the English word "import"); `field-list` had no hits.
_SHIPPED = frozenset({"file-line", "call-syntax", "dotted-module"})
ALTITUDE_SIGNALS: "tuple[AltitudeSignal, ...]" = tuple(
    s for s in ALTITUDE_CANDIDATES if s.name in _SHIPPED
)


# ---------------------------------------------------------------------------
# Altitude scan (I1)
# ---------------------------------------------------------------------------

_ALTITUDE_REMEDY = {
    "spec": (
        "Move this mechanism under `## Decision Points` as \"Design must decide "
        "...\", or delete it; leave it only if it names something visible at the "
        "feature's boundary, and say so."
    ),
    "scope": (
        "Move this mechanism under `## Decision Points` as \"Architecture must "
        "decide ...\", or delete it; leave it only if it names something visible "
        "at the project's boundary, and say so."
    ),
}


def scan_altitude(
    content: str,
    kind: str,
    filename: str,
    *,
    signals: "Optional[Iterable[AltitudeSignal]]" = None,
) -> "list[LintFinding]":
    """I1. Altitude findings for one artifact; one per (line, signal)."""
    if kind not in ALTITUDE_KINDS:
        return []
    chosen = tuple(ALTITUDE_SIGNALS if signals is None else signals)
    if not chosen:
        return []
    view = build_view(content, kind)
    skipped = view.skipped["altitude"]
    hits: "set[tuple[int, int]]" = set()
    for order, sig in enumerate(chosen):
        for idx in sig.finder(view):
            if not skipped[idx]:
                hits.add((idx, order))
    remedy = _ALTITUDE_REMEDY[kind]
    out: "list[LintFinding]" = []
    for idx, order in sorted(hits):
        name = chosen[order].name
        out.append(LintFinding(
            "altitude", idx + 1, name,
            f"{filename} altitude: {name} at line {idx + 1}", remedy,
        ))
    return out


# ---------------------------------------------------------------------------
# SHA scan (I2, AD10)
# ---------------------------------------------------------------------------

# A run of lower-case hex with no Unicode word character on either side; the
# length and the digit-and-letter rule are checked on the match. Each start
# needs a non-word character before it, so the scan stays linear.
_HEX_RUN = re.compile(r"(?<!\w)[0-9a-f]+(?!\w)")
_HAS_DIGIT = re.compile(r"[0-9]")
_HAS_LETTER = re.compile(r"[a-f]")

_SHA_REMEDY = (
    "Cite a release tag, PR number or path instead; if the token is not a "
    "commit hash (a URL part, a sample in a fenced block), leave it and say so."
)


def _is_sha_token(tok: str) -> bool:
    n = len(tok)
    return (7 <= n <= 40 or n == 64) and bool(_HAS_DIGIT.search(tok)) and bool(
        _HAS_LETTER.search(tok)
    )


def scan_sha(content: str, kind: str, filename: str) -> "list[LintFinding]":
    """I2. SHA-shaped tokens outside `## Panel Review` and `## Approval`,
    fenced code included; one finding per (line, token)."""
    view = build_view(content, kind)
    skipped = view.skipped["sha"]
    out: "list[LintFinding]" = []
    for i, line in enumerate(view.raw_lines):
        if skipped[i]:
            continue
        body = line[:-1] if line.endswith("\r") else line
        if kind == "spec" and MASTER_CONTRACT_HASH_LINE_RE.match(body):
            continue
        seen: "set[str]" = set()
        for m in _HEX_RUN.finditer(body):
            tok = m.group(0)
            if tok in seen or not _is_sha_token(tok):
                continue
            seen.add(tok)
            out.append(LintFinding(
                "sha", i + 1, tok,
                f"{filename} SHA-shaped token at line {i + 1}",
                f"`{tok}`: {_SHA_REMEDY}",
            ))
    return out


# ---------------------------------------------------------------------------
# Entry point (I3)
# ---------------------------------------------------------------------------

def lint_artifact(
    content: str,
    kind: str,
    filename: str,
    *,
    signals: "Optional[Iterable[AltitudeSignal]]" = None,
) -> LintReport:
    """I3. Both lints that apply to `kind`, altitude first; a suppressed
    report when the artifact is approved and unchanged since approval."""
    lints_run = LINTS if kind in ALTITUDE_KINDS else ("sha",)
    if approval_hash_matches(content):
        return LintReport((), lints_run, "approved-unchanged", filename)
    findings = scan_altitude(content, kind, filename, signals=signals) + scan_sha(
        content, kind, filename
    )
    return LintReport(tuple(findings), lints_run, None, filename)
