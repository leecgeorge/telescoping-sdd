"""Fence-reader parity table (Set 4 T3; design C1 fence rule, Testing Strategy).

One fixture set runs through the four fence readers — `cfc_parser.mask_code`,
`cfc_parser._strip_fenced_code_blocks`, `validate_spec.collect_ac_citations`
and `downstream_ref_guard._blank_fenced_blocks` — and asserts each reader's
documented result, so an undocumented drift in any of them fails.

Each fixture holds a probe line citing `AC-1.1` inside the block and a tail
line citing `AC-1.2` after the block's last line. A cell is probe/tail, each
hidden (H) or visible (V). `mask_code` runs as `mask_code(text,
html_comments=True)`, so an unclosed fence masks to end of text.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SHARED = _REPO_ROOT / "telescoping-sdd" / "scripts"
_SDD = _REPO_ROOT / "telescoping-sdd" / "skills" / "spec-driven-dev" / "scripts"


def _load(name: str, where: Path):
    if str(where) not in sys.path:
        sys.path.insert(0, str(where))
    return sys.modules.get(name) or importlib.import_module(name)


FIXTURES = {
    "closed": "```\nprobe AC-1.1\n```\ntail AC-1.2\n",
    "longer-closer": "```\nprobe AC-1.1\n`````\ntail AC-1.2\n",
    "unclosed": "```\nprobe AC-1.1\ntail AC-1.2\n",
    "tilde": "~~~\nprobe AC-1.1\n~~~\ntail AC-1.2\n",
    "in-comment": "<!--\n```\nprobe AC-1.1\n```\n-->\ntail AC-1.2\n",
    "four-space-indent": "    ```\n    probe AC-1.1\n    ```\ntail AC-1.2\n",
    "closer-with-text": "```\nprobe AC-1.1\n``` trailing\ntail AC-1.2\n",
    "backtick-info-string": "```foo`bar\nprobe AC-1.1\n```\ntail AC-1.2\n",
}

READERS = ("mask_code", "strip_fenced", "collect_ac_citations", "blank_fenced_blocks")

# fixture -> {reader: "probe/tail"}, in READERS order (decided in T3 from C1).
EXPECTED = {
    "closed":               ("H/V", "H/V", "H/V", "H/V"),
    "longer-closer":        ("H/V", "V/V", "H/V", "H/V"),
    "unclosed":             ("H/H", "V/V", "H/H", "V/V"),
    "tilde":                ("H/V", "H/V", "H/V", "H/V"),
    "in-comment":           ("H/V", "H/V", "H/V", "H/V"),
    "four-space-indent":    ("V/V", "H/V", "H/V", "H/V"),
    "closer-with-text":     ("H/H", "V/V", "H/V", "V/V"),
    "backtick-info-string": ("V/H", "H/V", "H/V", "H/V"),
}


def _read(reader: str, text: str) -> str:
    if reader == "collect_ac_citations":
        vs = _load("validate_spec", _SDD)
        labels = {label for label, _ in vs.collect_ac_citations(text, is_spec=False)}
        return "/".join("V" if lab in labels else "H" for lab in ("AC-1.1", "AC-1.2"))
    if reader == "mask_code":
        out = _load("cfc_parser", _SHARED).mask_code(text, html_comments=True)
    elif reader == "strip_fenced":
        out = _load("cfc_parser", _SHARED)._strip_fenced_code_blocks(text)
    else:
        out = _load("downstream_ref_guard", _SHARED)._blank_fenced_blocks(text)
    return "/".join("V" if lab in out else "H" for lab in ("AC-1.1", "AC-1.2"))


_CASES = [
    pytest.param(fx, reader, EXPECTED[fx][i], id=f"{fx}-{reader}")
    for fx in FIXTURES
    for i, reader in enumerate(READERS)
]


@pytest.mark.parametrize("fixture,reader,expected", _CASES)
def test_fence_reader_parity_table(fixture, reader, expected):
    assert _read(reader, FIXTURES[fixture]) == expected
