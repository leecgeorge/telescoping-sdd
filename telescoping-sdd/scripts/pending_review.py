"""Pending-review marker lifecycle — extracted from blueprint_common (audit R3.1).

The `.sdd/pending-review.json` marker: atomic read/write, the reentrant
cross-process advisory lock, the obligation lifecycle (upsert / preserve /
restamp / clear / reconcile / restore-anchor), and the reconcile_to_result
ValidationResult builder. Pulled into its own module so blueprint_common is no
longer a God module mixing pure parsing/hashing with filesystem I/O (a split the
module's own long-standing note had planned).

Import discipline: this module imports the hashing/trajectory/result PRIMITIVES
from blueprint_common, and blueprint_common re-exports the marker public names
from here at the BOTTOM of that file — so the load order is always
blueprint_common first, and every existing `from blueprint_common import
upsert_pending_entry` (etc.) keeps working unchanged. Do not import
pending_review before blueprint_common.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import AbstractSet, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # POSIX advisory file locking (audit R3.4)
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX
    _fcntl = None
try:  # Windows advisory file locking
    import msvcrt as _msvcrt
except ImportError:  # pragma: no cover - non-Windows
    _msvcrt = None

# approval_records is a leaf over content_hash (Unit C0 AD1): display safety
# and the operator text this module prints.
from approval_records import (  # noqa: E402
    BASIS_CHANGE_PART,
    BASIS_LABEL_MAX,
    BINDING_PART,
    PRODUCER_REFRESH_PART,
    DISPLAY_ARG_MAX,
    REPAD_PART,
    RESTAMP_CARVE_OUT_PREFIX,
    SEAL_PART,
    TIER_VALIDATOR_CMD,
    USER_DECISION_NOTE,
    display_arg,
    display_refusal_text,
    display_text,
    positional_arg,
    strip_binding_lines,
)
from content_hash import has_approval, read_stored_hash, verify_content_hash  # noqa: E402
from trajectory import (  # noqa: E402
    SEAL_ENTRY_RE,
    TRAJECTORY_KEEP_DEFAULT,
    _trajectory_bounds,
    render_trajectory_table,
    split_table_row,
    strip_upstream_tags,
)
from blueprint_common import (  # noqa: E402
    DECLINE_FLAGGED_ANOMALOUS_MSG,
    DECLINE_FLAGGED_ESCAPING_MSG,
    DECLINE_FLAGGED_MALFORMED_MSG,
    DECLINE_UNSATISFIABLE_HELD_BACK_MSG,
    EXIT_CLOSE_REFUSED,
    EXIT_DECLINE_HELD_BACK,
    HASH_BASIS_CURRENT,
    HASH_BASIS_MIGRATION_SUPPRESS_MSG,
    MARKER_RELPATH,
    MARKER_SCHEMA_VERSION,
    MarkerCorruptError,
    REAPPROVAL_REMINDER,
    REVERSED_ORDER_CREATE_WARN,
    STRANDED_OBLIGATION_TOKEN,
    UNSATISFIABLE_OBLIGATION_TOKEN,
    UPSTREAM_PANEL_TAG_RE,
    ValidationResult,
    _is_ascii_int,
    _is_valid_16_hex,
    _row_first_cell,
    _trajectory_data_rows,
    _trajectory_row_notes,
    changed_since_stamp,
    compute_content_hash,
    compute_content_hash_v2,
    content_for_hashing,
    find_orphaned_trajectory_rows,
    is_pure_basis_migration,
    now_iso_utc,
    read_hash_basis,
    stamped_at_pass_from_content,
    strip_artifact_prefix,
)


def _marker_path(project_root: Path) -> Path:
    return Path(project_root) / MARKER_RELPATH


# --- Cross-process marker lock (audit R3.4) --------------------------------
#
# Every .sdd/pending-review.json operation is a read-modify-write: write is
# atomic (mkstemp + os.replace), but two concurrent processes (e.g. parallel
# --approve runs in a multi-subagent workflow) can both read the same baseline
# and have the second os.replace erase the first's just-added entry — silently
# dropping a re-approval obligation (fail-open). An exclusive advisory lock on a
# sibling `.sdd/pending-review.lock` serializes the read→write so the loser
# re-reads the winner's state. Reentrant within a process (the operations nest:
# restamp_or_suppress -> upsert/preserve) via a depth counter; best-effort —
# where neither fcntl nor msvcrt exists the lock degrades to a no-op (single-
# process correctness is unaffected; only the cross-process race is left open).
_marker_lock_depth = 0


@contextlib.contextmanager
def _marker_lock(project_root: Path):
    global _marker_lock_depth
    if _marker_lock_depth > 0:  # already held by this process — reenter
        _marker_lock_depth += 1
        try:
            yield
        finally:
            _marker_lock_depth -= 1
        return
    lock_path = _marker_path(project_root).with_name("pending-review.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+")
    try:
        if _fcntl is not None:
            _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX)
        elif _msvcrt is not None:  # pragma: no cover - Windows
            fh.seek(0)
            _msvcrt.locking(fh.fileno(), _msvcrt.LK_LOCK, 1)
        _marker_lock_depth = 1
        try:
            yield
        finally:
            _marker_lock_depth = 0
            if _fcntl is not None:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
            elif _msvcrt is not None:  # pragma: no cover - Windows
                fh.seek(0)
                _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
    finally:
        fh.close()


def _empty_marker() -> dict:
    return {"schemaVersion": MARKER_SCHEMA_VERSION, "pending": {}}


def read_pending_review(project_root: Path, *, strict: bool = False) -> dict:
    """Read .sdd/pending-review.json. [T1; I3; AD11]

    ABSENT -> empty-pending dict (both modes). PRESENT-but-unparseable (bad
    JSON / missing 'pending' / wrong type): strict=False -> empty-pending;
    strict=True -> raise MarkerCorruptError (fail-closed; every ENFORCEMENT
    caller — the validate FAIL check, upsert, clear, reconcile — passes
    strict=True).
    """
    path = _marker_path(project_root)
    if not path.exists():
        return _empty_marker()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if strict:
            raise MarkerCorruptError(f"{path} is present but unreadable/unparseable")
        return _empty_marker()
    if not isinstance(data, dict) or not isinstance(data.get("pending"), dict):
        if strict:
            raise MarkerCorruptError(f"{path} has an invalid schema")
        return _empty_marker()
    # An UNKNOWN schemaVersion (a future v2 marker with a different entry shape)
    # must not be read as v1 with .get() defaults — fail closed under strict so
    # an old validator never silently mis-handles a newer marker. (Absent
    # version is back-compat: treat as v1.)
    ver = data.get("schemaVersion", MARKER_SCHEMA_VERSION)
    if ver != MARKER_SCHEMA_VERSION:
        if strict:
            raise MarkerCorruptError(
                f"{path} has unknown schemaVersion {ver!r} (this tool writes "
                f"v{MARKER_SCHEMA_VERSION})"
            )
        return _empty_marker()
    data["schemaVersion"] = MARKER_SCHEMA_VERSION
    return data


def write_pending_review(project_root: Path, data: dict) -> None:
    """Atomically write .sdd/pending-review.json via mkstemp + os.replace. [T1; I4]

    Uses a UNIQUE temp name (suffix '.tmp'), NOT a fixed `<file>.tmp`, because
    the marker is shared and may be written concurrently. Creates .sdd/ if
    absent.

    INVARIANT (load-bearing for `sweep_sdd_cruft`'s NB-gate correctness): every
    caller of this function MUST hold `_marker_lock`. The unique `.tmp` staged
    here lives, under that lock, for the whole write — so `sweep_sdd_cruft` can
    treat a successful non-blocking lock acquire as proof that no
    write_pending_review() is in flight and every `*.tmp` is genuinely abandoned.
    Held by every caller: upsert_pending_entry,
    clear_pending_entries_for_prefix, reconcile_pending_review,
    restore_anchor_for_prefix, partition_decline_clear (and so
    decline_pending_scoped), close_not_significant and reopen_not_significant.
    A future direct caller that omits the lock would
    silently reopen the concurrent-writer `*.tmp` race. (Enforced by docstring,
    not a runtime assert: test_write_pending_review_atomic calls this directly,
    without the lock, to exercise atomicity.)
    """
    path = _marker_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def upsert_pending_entry(
    project_root: Path,
    doc_path_rel: str,
    hash_val: str,
    stamped_at: str,
    stamped_at_pass: int,
    *,
    prior_hash: Optional[str] = None,
) -> None:
    """Add/replace one pending entry without disturbing others. [T1; I5]

    Reads strict=True so a corrupt SHARED marker is never clobbered (refusing to
    reset other features' obligations to {}). The read→write is held under the
    cross-process marker lock so a concurrent op can't lose this entry (R3.4).

    Set 8 (DM8, SEAL-02): ``prior_hash``, the Content-Hash the re-stamp
    replaced, is written onto the entry as 16 lowercase hex when it is a valid
    16-hex value; any other value writes no ``prior_hash`` key. Every other
    top-level key of the marker (the ``closed`` map included) round-trips.
    """
    with _marker_lock(project_root):
        data = read_pending_review(project_root, strict=True)
        entry = {
            "hash": hash_val,
            "stamped_at": stamped_at,
            "stamped_at_pass": stamped_at_pass,
        }
        normalised = normalise_prior_hash(prior_hash)
        if normalised is not None:
            entry["prior_hash"] = normalised
        data["pending"][doc_path_rel] = entry
        write_pending_review(project_root, data)


def normalise_prior_hash(value: object) -> Optional[str]:
    """A valid 16-hex value lowercased, else None (Set 8 SEAL-02). Pure."""
    if isinstance(value, str) and _is_valid_16_hex(value):
        return value.lower()
    return None


# ----- R9 obligation lifecycle: unconditional preserve (AD11) --------------


def read_open_obligation(*, marker_root: Path, doc_rel: str) -> Optional[dict]:
    """Return the OPEN pending-review entry for `doc_rel`, or None. [R9/AD11]

    The SINGLE dispatch read for restamp_or_suppress's "is an obligation open?"
    question. Reads strict=False, so a corrupt/unknown-schemaVersion/absent
    marker reads as no-open-obligation (None) — restamp_or_suppress then routes
    to the fresh-obligation / migration path rather than aborting here.

    H2 malformed-entry filter: an entry present but whose `hash` is absent/None/
    non-16-hex is treated as NOT open (returns None). Such an entry has no
    satisfiable closing condition (reconcile matches the tag against hash[:8]);
    preserving it would manufacture the unsatisfiable dead-end R9 exists to
    eliminate. A returned entry ALWAYS carries a valid 16-hex `hash`. A
    pre-existing malformed entry on disk is surfaced loudly by the STRICT
    reconcile readout, never silently carried.

    SCOPE OF strict=False (spec R9.AC4): fail-open is scoped ONLY to this
    dispatch question. The reconcile readout keeps its strict read and still
    surfaces MarkerCorruptError. The fail-open governs only WHICH branch is
    taken — on a corrupt marker the create/migrate branch's upsert_pending_entry
    (strict=True) WILL raise (the intended fail-closed abort; clobber-protection
    that must not be relaxed).

    Pure read.
    """
    data = read_pending_review(marker_root, strict=False)
    entry = data.get("pending", {}).get(doc_rel)
    if not isinstance(entry, dict):
        return None
    h = entry.get("hash")
    if not isinstance(h, str) or not _is_valid_16_hex(h):
        return None
    return entry


def _preserve_obligation_closing_condition(
    *, marker_root: Path, doc_rel: str, open_entry: dict
) -> None:
    """Re-write the obligation holding its closing condition VERBATIM. [R9/H6]

    Unconditional-preserve (AD11): re-upsert with the SAME `hash` and
    `stamped_at_pass` taken verbatim from `open_entry`; only `stamped_at` is
    refreshed (a liveness touch — DEF-11). The obligation `hash` IS the reconcile
    tag-match key, so it is written back byte-identical and NEVER recomputed.
    Precondition (guaranteed by read_open_obligation's H2 filter):
    open_entry['hash'] is a valid 16-hex string.
    """
    upsert_pending_entry(
        marker_root,
        doc_rel,
        open_entry["hash"],
        now_iso_utc(),
        open_entry.get("stamped_at_pass", 0),
        prior_hash=open_entry.get("prior_hash"),
    )


def restamp_or_suppress(
    content_hash: str,
    *,
    stored_hash: str,
    original_content: str,
    content_trimmed: str,
    marker_root: Path,
    doc_rel: str,
    final_content: Optional[str] = None,
) -> None:
    """Post-stamp decision: preserve, create, or suppress a pending-review marker.

    Called from both validators' approve_document() bodies, replacing the bare
    `if changed_since_stamp(...): upsert + REAPPROVAL_REMINDER` block. The
    dispatch is a TOTAL ordering on a SINGLE fact — *is an obligation already
    open for this document?* — with NO content classification (spec R9):

      changed_since_stamp? ── no ─→ (return; nothing owed)
            │ yes
            ├─ obligation open ─→ R9 UNCONDITIONAL PRESERVE: hold the closing
            │                     condition verbatim (H6); no REAPPROVAL_REMINDER.
            │                     R1/R4 suppression and R2 creation do NOT apply
            │                     — they only ever decide whether to CREATE a
            │                     marker, never override an open one (R4 "never
            │                     two markers" upheld; DEF-12 basis-agnostic).
            ├─ none open, not a basis migration ─→ R2 fresh obligation: create +
            │                     REAPPROVAL_REMINDER.
            └─ none open, pure basis migration ─→ R4 suppress: audit line only,
                                  no marker.

    Guarded-if (not early return), so suppression/preservation is scoped to the
    marker block. content_hash is positional; the rest are keyword-only (a
    same-typed-str positional swap is a TypeError — RISK-4).

    Unit C0 (R2, AD13): in the create arm only — after the preserve and
    basis-migration tests — ``classify_restamp_delta`` decides whether the
    delta is a recognised carve-out (seal promotion, upstream binding refresh,
    Trajectory re-pad). If so, one I9 audit line prints in place of
    REAPPROVAL_REMINDER and no marker is written. ``final_content`` is the
    approve core's post-transform, pre-rewrite snapshot (None means
    ``content_trimmed``). Any classifier exception means unrecognised, so the
    create arm runs — the carve-out can never fail open.
    """
    if not changed_since_stamp(content_hash, stored_hash, original_content):
        return
    # Hold the lock across read_open_obligation -> preserve/upsert so the whole
    # decision is atomic vs a concurrent marker op (R3.4). The nested upsert /
    # preserve reenter the lock (no-op).
    with _marker_lock(marker_root):
        _restamp_or_suppress_locked(
            content_hash,
            stored_hash=stored_hash,
            original_content=original_content,
            content_trimmed=content_trimmed,
            marker_root=marker_root,
            doc_rel=doc_rel,
            final_content=final_content,
        )


_BASIS_LABEL_RE = re.compile(r"v\d+")


def format_restamp_carve_out(
    doc_rel: str, delta: "RestampDelta", *, from_basis: "Optional[str]" = None
) -> str:
    """The I9 audit line: prefix plus the parts present (seal, binding, re-pad),
    joined by " and ". Unit F: when the stamp's basis `from_basis` is a `v<digits>`
    label other than the current one, the re-stamp also changes the basis, so
    `; hash basis <from> → <current>` (BASIS_CHANGE_PART) is appended."""
    parts = []
    if delta.promoted_seals:
        parts.append(SEAL_PART.format(ids=", ".join(f"[{s}]" for s in delta.promoted_seals)))
    if delta.binding_refresh:
        parts.append(BINDING_PART)
    if delta.repad:
        parts.append(REPAD_PART)
    prefix = RESTAMP_CARVE_OUT_PREFIX.format(
        doc_rel=display_text(doc_rel, max_len=DISPLAY_ARG_MAX)
    )
    line = prefix + " and ".join(parts)
    if (
        from_basis is not None
        and _BASIS_LABEL_RE.fullmatch(from_basis)
        and from_basis != HASH_BASIS_CURRENT
    ):
        line += "; " + BASIS_CHANGE_PART.format(
            old=display_text(from_basis, max_len=BASIS_LABEL_MAX), new=HASH_BASIS_CURRENT
        )
    return line


def format_hash_basis_migrated(
    doc_rel: str, *, from_basis: str, binding_refresh: bool, producer_refresh: bool
) -> str:
    """The `hash-basis-migrated:` audit line (Unit F AD9). Pure.

    `doc_rel` prints through display_text (as format_restamp_carve_out does);
    `from_basis` through display_text truncated to BASIS_LABEL_MAX. The refresh
    clause names a producer refresh (PLAN.md's CFC sub-block changed more than
    the binding lines) over a binding-lines-only refresh.
    """
    if producer_refresh:
        refresh = " with " + PRODUCER_REFRESH_PART
    elif binding_refresh:
        refresh = " with " + BINDING_PART
    else:
        refresh = ""
    return HASH_BASIS_MIGRATION_SUPPRESS_MSG.format(
        doc_rel=display_text(doc_rel, max_len=DISPLAY_ARG_MAX),
        from_basis=display_text(from_basis, max_len=BASIS_LABEL_MAX),
        to_basis=HASH_BASIS_CURRENT,
        refresh=refresh,
    )


def _restamp_or_suppress_locked(
    content_hash: str,
    *,
    stored_hash: str,
    original_content: str,
    content_trimmed: str,
    marker_root: Path,
    doc_rel: str,
    final_content: Optional[str] = None,
) -> None:
    open_entry = read_open_obligation(marker_root=marker_root, doc_rel=doc_rel)
    if open_entry is not None:
        _preserve_obligation_closing_condition(
            marker_root=marker_root, doc_rel=doc_rel, open_entry=open_entry
        )
        print(
            f"r9-preserve: obligation closing condition preserved for {doc_rel} "
            f"(preserved pre-panel hash {open_entry['hash'][:8]}, pass "
            f"{open_entry.get('stamped_at_pass', 0)}; differs by design from the "
            f"just-stamped Content-Hash — see hash-and-cascade.md)"
        )
    else:
        # Unit F (C4): a PURE basis migration (v1 or v2 stamp, unedited since) is
        # marker-free. The predicate AND its line are evaluated in one try: any
        # exception means "not a migration", so a failure after the stamp can
        # never skip the create arm (fail closed). A line prints only once built.
        migrated_line = None
        transformed = final_content if final_content is not None else content_trimmed
        try:
            if is_pure_basis_migration(
                original_content=original_content,
                stored_hash=stored_hash,
                content_trimmed=content_trimmed,
            ):
                # Name what the approve's producer hook changed beyond the stamp,
                # with the classifier's own binding-lines test: only binding lines
                # -> an upstream binding refresh; anything more -> a producer
                # refresh (PLAN.md's per-CFC sub-block).
                producer_refresh = strip_binding_lines(transformed) != strip_binding_lines(
                    content_trimmed
                )
                binding_refresh = not producer_refresh and transformed != content_trimmed
                migrated_line = format_hash_basis_migrated(
                    doc_rel,
                    from_basis=read_hash_basis(original_content),
                    binding_refresh=binding_refresh,
                    producer_refresh=producer_refresh,
                )
        except Exception:  # noqa: BLE001 — never fail open after the stamp
            migrated_line = None
        if migrated_line is not None:
            print(migrated_line)
            return
        carve_out_line = None
        try:
            delta = classify_restamp_delta(
                stored_hash=stored_hash,
                original_content=original_content,
                content_trimmed=content_trimmed,
                final_content=transformed,
            )
            if delta is not None:
                carve_out_line = format_restamp_carve_out(
                    doc_rel, delta, from_basis=read_hash_basis(original_content)
                )
        except Exception:  # noqa: BLE001 — never fail open after the stamp (AD13)
            carve_out_line = None
        if carve_out_line is not None:
            print(carve_out_line)
            return
        anchor = stamped_at_pass_from_content(original_content)
        upsert_pending_entry(
            marker_root,
            doc_rel,
            content_hash,
            now_iso_utc(),
            anchor,
            prior_hash=stored_hash,
        )
        print(REAPPROVAL_REMINDER)
        # R4/AD7: reversed-order ("review-then-approve") WARN — additive-only, this
        # create arm ONLY; a pure print gated on the content-derived signal, no
        # marker-state change (the R9-preserve and basis-migration arms are
        # untouched). Fires on Variant A (tag on the anchor row at approve time);
        # Variant B is an accepted no-fire caught downstream by the reconcile
        # UNSATISFIABLE-OBLIGATION diagnostic (RK-D2).
        if _anchor_row_carries_tag(original_content, anchor):
            print(REVERSED_ORDER_CREATE_WARN.format(doc_rel=doc_rel))


# ----- R2 restamp-delta classifier (Unit C0 AD13) -------------------------------

_SEALED_HEADING = "### Sealed dispositions"


@dataclass(frozen=True)
class RestampDelta:
    """DM7: what a recognised re-stamp delta consists of."""

    promoted_seals: "Tuple[str, ...]" = ()
    binding_refresh: bool = False
    repad: bool = False


def _sealed_entries(lines: "List[str]") -> "List[Tuple[int, int, int, str]]":
    """(line_idx, id, pass, id_text) for each `[SEAL-NN]` entry in the
    `### Sealed dispositions` section (ends at the next `### `/`## ` heading)."""
    try:
        start = next(i for i, ln in enumerate(lines) if ln.rstrip() == _SEALED_HEADING)
    except StopIteration:
        return []
    out = []
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("### ") or lines[i].startswith("## "):
            break
        m = SEAL_ENTRY_RE.match(lines[i].rstrip())
        if m:
            out.append((i, int(m.group(1)), int(m.group(3)), m.group(1)))
    return out


def _removal_consistent(removed, kept, sealed_by_pass) -> bool:
    """AD13: only seal lines with matching table evidence may be reversed."""
    per_pass: "Dict[int, int]" = {}
    for _idx, _id, p, _t in removed:
        cell = sealed_by_pass.get(p)
        if cell is None or not _is_ascii_int(cell):
            return False
        per_pass[p] = per_pass.get(p, 0) + 1
        if per_pass[p] > int(cell):
            return False
    top_kept = max((e[1] for e in kept), default=0)
    ids = sorted(e[1] for e in removed)
    return ids == list(range(top_kept + 1, top_kept + 1 + len(ids)))


def _strip_notes(row: "Dict[str, str]") -> "Dict[str, str]":
    if "Notes" not in row:
        return row
    return dict(row, Notes=strip_upstream_tags(row["Notes"]))


# Unit F AD5: the bases whose stamps predate header/separator canonicalisation.
# For any OTHER recognised basis the classifier's candidate set is the on-disk
# header only, so a re-pad of a table the basis does not canonicalise falls to
# the create arm. Keyed to the property, not the label, so a later basis
# inherits the rule without an edit here.
_PRE_CANONICAL_BASES = frozenset({"v1", "v2"})


def _classifier_hasher(basis: str):
    """The hasher a stamp of `basis` was made with, or None (unrecognised label).

    `v3` -> compute_content_hash (current), `v2` -> compute_content_hash_v2
    (frozen), `v1` -> compute_content_hash (the current basis, as before Unit F).
    Any other label (`v4`, `v03`, `v10`, ...) -> None, so the classifier returns
    None (the create-marker arm, AC-3.8). One of four basis -> hasher dispatch
    sites (DRK8): also `content_hash.is_pure_basis_migration`,
    `content_hash.verify_content_hash_any_basis` and
    `blueprint_common.check_convergence_gate`'s `prov=` dual-accept; each site's
    policy for v1 and unknown labels legitimately differs.
    """
    return {
        "v3": compute_content_hash,
        "v2": compute_content_hash_v2,
        "v1": compute_content_hash,
    }.get(basis)


def classify_restamp_delta(
    *,
    stored_hash: str,
    original_content: str,
    content_trimmed: str,
    final_content: str,
) -> "Optional[RestampDelta]":
    """Recognise a re-stamp whose delta is only seal promotion, binding refresh
    and/or an archive re-pad (AD13). None means unrecognised (create arm). Pure.

    Step 1 — producer check: the transformed content may differ from
    ``content_trimmed`` only in binding lines. Step 2 — reconstruct the stamped
    content from ``original_content``: for each cut point K ("no cut", then at
    most the newest TRAJECTORY_KEEP_DEFAULT distinct integer passes) reverse the
    `[SEAL-NN]` entries with pass > K when the reversal is table-consistent
    (both blank-line forms when it empties the section), and try four
    header/separator candidates built from the on-disk header cell text. The
    first candidate hashing to ``stored_hash`` wins. Step 3 — recognise seal
    promotion, binding refresh, or an archive re-pad (on-disk header differs
    from the match and equals an archive render of the current rows).
    """
    if strip_binding_lines(final_content) != strip_binding_lines(content_trimmed):
        return None
    binding_refresh = final_content != content_trimmed
    if not _is_valid_16_hex(stored_hash):
        return None
    stored = stored_hash.lower()
    basis = read_hash_basis(original_content)
    hasher = _classifier_hasher(basis)
    if hasher is None:
        return None
    ondisk_only = basis not in _PRE_CANONICAL_BASES

    bounds = _trajectory_bounds(original_content)
    if bounds is None:
        if binding_refresh and hasher(original_content) == stored:
            return RestampDelta(binding_refresh=True)
        return None
    lines = original_content.split("\n")
    h, first, term, _end = bounds
    header = split_table_row(lines[h])
    raw_rows = [split_table_row(ln) for ln in lines[first:term]]
    if "Pass" not in header or any(len(r) != len(header) for r in raw_rows):
        return None
    rows = [dict(zip(header, r)) for r in raw_rows]
    int_passes = sorted(
        {int(r["Pass"]) for r in rows if _is_ascii_int(r["Pass"])}, reverse=True
    )
    cut_points: "List[Optional[int]]" = [None] + int_passes[:TRAJECTORY_KEEP_DEFAULT]
    sealed_by_pass = {
        int(r["Pass"]): r.get("Sealed") for r in rows if _is_ascii_int(r["Pass"])
    }
    entries = _sealed_entries(lines)
    ondisk = lines[h:h + 2]

    def _render2(subset) -> "List[str]":
        return render_trajectory_table(subset, headers=header)[:2]

    def _candidates(k):
        if ondisk_only:
            return [ondisk]
        subset = [
            r for r in rows
            if k is None or not _is_ascii_int(r["Pass"]) or int(r["Pass"]) <= k
        ]
        newest = max(
            (i for i, r in enumerate(subset) if _is_ascii_int(r["Pass"])), default=None
        )
        cands = [ondisk, _render2(subset)]
        if newest is not None:
            cands.append(_render2(
                [(_strip_notes(r) if i == newest else r) for i, r in enumerate(subset)]
            ))
        cands.append(_render2([_strip_notes(r) for r in subset]))
        seen, out = set(), []
        for c in cands:
            key = tuple(c)
            if key not in seen:
                seen.add(key)
                out.append(c)
        return out

    for k in cut_points:
        removed = [] if k is None else [e for e in entries if e[2] > k]
        if removed and not _removal_consistent(
            removed, [e for e in entries if e not in removed], sealed_by_pass
        ):
            continue
        drop = {e[0] for e in removed}
        forms = [drop]
        if removed and len(removed) == len(entries):
            before = min(drop) - 1
            if before >= 0 and not lines[before].strip():
                forms.append(drop | {before})
        for form in forms:
            kept_lines = [ln for i, ln in enumerate(lines) if i not in form]
            hh = h - sum(1 for i in form if i < h)
            for cand in _candidates(k):
                trial = kept_lines[:hh] + list(cand) + kept_lines[hh + 2:]
                if hasher("\n".join(trial)) != stored:
                    continue
                repad = False
                if list(cand) != ondisk:
                    newest_all = max(
                        (i for i, r in enumerate(rows) if _is_ascii_int(r["Pass"])),
                        default=None,
                    )
                    renders = [_render2(rows)]
                    if newest_all is not None:
                        renders.append(_render2(
                            [(_strip_notes(r) if i == newest_all else r) for i, r in enumerate(rows)]
                        ))
                    if ondisk not in renders:
                        return None
                    repad = True
                promoted = tuple(f"SEAL-{e[3]}" for e in sorted(removed, key=lambda e: e[1]))
                if not (promoted or binding_refresh or repad):
                    return None
                return RestampDelta(promoted, binding_refresh, repad)
    return None


def clear_pending_entries_for_prefix(project_root: Path, prefix: str) -> list[str]:
    """Remove pending entries whose key == prefix or starts with prefix + '/'. [T1; I6]

    WARNING (order-independent-anchor / ARCH-M2): this is NO LONGER the CLI
    `--decline-pending` entry point — both validators now route through
    `partition_decline_clear`, which honors the hard floor (never clears an
    UNSATISFIABLE-with-tag obligation). This all-or-nothing primitive is retained
    for its other callers/tests; a NEW caller wiring `--decline-pending` back to it
    would silently reintroduce the mis-record bug `partition_decline_clear` closes.

    Pure string prefix-matching (no path resolution — needs no AD12 guard).
    `startswith(prefix + '/')` avoids prefix-bleed (feat-a vs feat-a-extra).
    Returns removed keys; deletes the marker file when `pending` becomes empty
    and there is no `closed` record (Set 8 SD10).
    Reads strict=True (refuse to clobber a corrupt marker). Read→write held under
    the cross-process marker lock (R3.4).
    """
    with _marker_lock(project_root):
        data = read_pending_review(project_root, strict=True)
        pending = data["pending"]
        removed = [k for k in list(pending) if _prefix_in_scope(k, prefix)]
        for k in removed:
            del pending[k]
        if not pending and not data.get("closed"):
            path = _marker_path(project_root)
            if path.exists():
                path.unlink()
        elif removed:
            write_pending_review(project_root, data)
        return removed


# ----- R2: partitioned --decline-pending (order-independent-anchor, C1) -----


def _doc_has_matching_orphaned_tag(content: str, hash_short: str) -> bool:
    """True iff a load-bearing ORPHANED Trajectory row carries THIS entry's own
    `upstream-panel <hash_short>` tag (SEC-H1 / SEC2-M1).

    `_obligation_is_unsatisfiable` only scans CONTIGUOUS rows, so a genuine tag
    stranded on an orphaned row (a stray blank line, or a hand-run archive_pass —
    the reversed-order operator's profile) is invisible to it and the key would
    mis-clear a performed panel. Hash-scoping to the entry's own hash[:8] stops a
    STALE prior-cycle orphaned tag from blocking a later, unrelated conscious-waive
    (SEC2-M1). RAW content only (never content_for_hashing output — H4-security).
    Pure read.
    """
    for orphan in find_orphaned_trajectory_rows(content):
        if orphan.get("has_upstream_tag") and _row_has_tag(orphan.get("text", ""), hash_short):
            return True
    return False


def _anchor_row_carries_tag(content: str, anchor_pass: int) -> bool:
    """True iff SOME `### Trajectory` row whose Pass == anchor_pass carries a
    genuine `upstream-panel` tag — the 'tag-before-approve' reversed-order
    fingerprint (R4/AD2).

    OR across every row matching anchor_pass (a hand-edited table may duplicate a
    pass), mirroring `_doc_has_qualifying_tag`'s per-row scan. anchor_pass <= 0 ->
    False (a first-approval anchor has no archived row to tag). RAW content only
    (never content_for_hashing output — the current basis strips every data row, tag included;
    H4-security). Pure read.

    COVERAGE (AD2): fires on Variant A (tag stamped on the anchor row BEFORE the
    create-approve). It CANNOT fire on Variant B (archive an untagged row ->
    approve -> tag afterward), which is content-identical at create time to the
    ordinary converged-untagged row (R4 AC2 no-fire) — Variant B is caught
    downstream by reconcile's UNSATISFIABLE-OBLIGATION diagnostic + the R2
    decline-guard (accepted no-fire, RK-D2).
    """
    if anchor_pass <= 0:
        return False
    for row in _trajectory_data_rows(content):
        first = _row_first_cell(row)
        if (
            _is_ascii_int(first)
            and int(first) == anchor_pass
            and UPSTREAM_PANEL_TAG_RE.search(_trajectory_row_notes(row))
        ):
            return True
    return False


def partition_decline_clear(
    project_root: Path,
    path_prefix: str,
    *,
    keys: "Optional[AbstractSet[str]]" = None,
) -> "tuple[list[str], list[str], list[str]]":
    """Selectively clear declinable pending entries under `path_prefix`. [R2/AD3]

    Partitions each in-scope key into three buckets, then clears only the
    declinable ones under ONE `_marker_lock` hold:
      - HELD BACK (the hard floor — never cleared; wins over FLAGGED): a valid
        16-hex, contained key that is either UNSATISFIABLE by
        `_obligation_is_unsatisfiable` (genuine contiguous tag on a pass <= anchor)
        OR carries a load-bearing ORPHANED tag matching its own hash[:8]
        (`_doc_has_matching_orphaned_tag`, SEC-H1). Declining either would
        mis-record a genuinely-performed panel as skipped.
      - FLAGGED (cleared, but surfaced with a distinct WARN): the entry could not
        be classified — malformed/non-16-hex hash, or a containment-escaping key.
        Cleared (a valid waive, matching clear_pending_entries_for_prefix's
        behavior) but never folded silently into the "cleared normally" narrative
        (SEC-M1).
      - CLEARED: everything else, incl. a genuinely-owed UNTAGGED obligation (the
        conscious-waive path — unaffected).
    Strict read (MarkerCorruptError propagates — never clobbers a corrupt shared
    marker). ONE `_read_contained_doc` per key threads both the unsatisfiable and
    orphaned-tag checks (single read — avoids a TOCTOU + redundant I/O). Persists
    via `_persist_or_unlink_marker` only when something was cleared or flagged.
    Iterates a `list(pending)` snapshot (delete-inside-loop safe). Returns
    `(cleared, held_back, flagged)`.

    Set form (Unit C0 AD15): with ``keys``, only pending keys in ``keys`` are
    considered and ``path_prefix`` is unused — still one strict read and at most
    one persist, so a caller that partitioned under the same lock clears exactly
    the set it counted.
    """
    with _marker_lock(project_root):
        data = read_pending_review(project_root, strict=True)
        pending = data["pending"]
        cleared: "list[str]" = []
        held_back: "list[str]" = []
        flagged: "list[str]" = []
        for key in list(pending):
            if keys is not None:
                if key not in keys:
                    continue
            elif not _prefix_in_scope(key, path_prefix):
                continue
            entry = pending[key]
            h = entry.get("hash")
            valid = (
                isinstance(h, str)
                and _is_valid_16_hex(h)
                and _key_is_contained(project_root, key)
            )
            held = False
            if valid:
                content = _read_contained_doc(project_root, key)
                hash_short = h[:8]
                if _obligation_is_unsatisfiable(project_root, key, entry) or (
                    content is not None
                    and _doc_has_matching_orphaned_tag(content, hash_short)
                ):
                    held = True
            if held:
                held_back.append(key)              # hard floor: NOT cleared
            elif not valid:
                flagged.append(key)                # cleared, but surfaced
                del pending[key]
            else:
                cleared.append(key)                # conscious-waive / declinable
                del pending[key]
        if cleared or flagged:
            _persist_or_unlink_marker(project_root, data)
        return cleared, held_back, flagged


def format_decline_output(
    cleared: "list[str]",
    held_back: "list[str]",
    flagged: "list[str]",
    *,
    restore_cmd: str,
    project_root: Optional[Path] = None,
    scope: Optional[str] = None,
) -> "tuple[str, int]":
    """Build the --decline-pending operator message + exit code. Pure. [R2/AD4/AD5]

    Names every NON-EMPTY set in one output (so a partial result is never misread
    as total failure by a scripted/CI caller); each held-back line states WHY
    decline is wrong here + names `restore_cmd` and never the word "legacy"; each
    flagged line is surfaced with the anomalous-key WARN. Exit code is 0 only when
    both `held_back` and `flagged` are empty, else EXIT_DECLINE_HELD_BACK (3). The
    all-three-empty no-op case is handled by the caller before this is invoked.

    Unit C0 (AD16): every key echo goes through ``display_text``. With
    ``project_root``, a flagged key gets the containment-escaping or the
    malformed message (by ``is_containment_escaping``); without it, the original
    anomalous message. With ``scope``, the cleared line names it (the
    ``--decline-key`` success line, AC-1.9).
    """
    def _dt(k: str) -> str:
        return display_text(k, max_len=DISPLAY_ARG_MAX)

    lines: "list[str]" = []
    if cleared:
        noun = "entry" if len(cleared) == 1 else "entries"
        where = f" (scope {_dt(scope)})" if scope is not None else ""
        lines.append(
            f"Declined upstream panel re-review; cleared {len(cleared)} pending "
            f"{noun}: {', '.join(_dt(k) for k in cleared)}{where}"
        )
    for key in held_back:
        lines.append(
            DECLINE_UNSATISFIABLE_HELD_BACK_MSG.format(doc_rel=_dt(key), restore_cmd=restore_cmd)
        )
    for key in flagged:
        if project_root is None:
            msg = DECLINE_FLAGGED_ANOMALOUS_MSG
        elif is_containment_escaping(project_root, key):
            msg = DECLINE_FLAGGED_ESCAPING_MSG
        else:
            msg = DECLINE_FLAGGED_MALFORMED_MSG
        lines.append(msg.format(doc_rel=_dt(key)))
    code = 0 if (not held_back and not flagged) else EXIT_DECLINE_HELD_BACK
    return "\n".join(lines), code


# ----- reconcile: clear satisfied entries, return still-pending (R2 clear) --


def _key_is_contained(project_root: Path, key: str) -> bool:
    """True iff `key` resolves to a path inside project_root (AD12 guard)."""
    if os.path.isabs(key) or ".." in Path(key).parts:
        return False
    root = Path(project_root).resolve()
    try:
        candidate = (root / key).resolve()
    except (OSError, ValueError, RuntimeError):
        # ValueError: an embedded NUL in a hand-edited key; RuntimeError: a
        # symlink loop (before Python 3.13). Either way the key is not contained.
        return False
    try:
        return os.path.commonpath([str(root), str(candidate)]) == str(root)
    except ValueError:
        return False


def _prefix_in_scope(key: str, prefix: str) -> bool:
    """True iff `key` falls under `prefix`. An empty or '.' prefix — the scoped
    dir IS the project root, so its relpath is '.' — matches ALL keys (otherwise
    a marker written with a bare key like 'PLAN.md' would never match '.' and the
    gate would silently pass). Otherwise exact match or `prefix + '/'` startswith
    (the latter avoids prefix-bleed: feat-a vs feat-a-extra)."""
    if prefix in ("", "."):
        return True
    return key == prefix or key.startswith(prefix + "/")


# ----- R1 scope and tier model (Unit C0 AD14) --------------------------------

BLUEPRINT_ARTIFACT_NAMES = frozenset({"SCOPE.md", "ARCHITECTURE.md", "PLAN.md"})
SDD_ARTIFACT_NAMES = frozenset({"spec.md", "design.md", "tasks.md"})


def scope_of_key(key: str) -> str:
    """A key's scope: its raw parent path, ``key.rpartition("/")[0] or "."``.

    Deliberately a raw string split, never ``PurePosixPath(key).parent`` (which
    collapses ``./`` and ``//``), so the scope string is byte-consistent with the
    raw ``_prefix_in_scope`` lane the approval gate uses (AD14).
    """
    return key.rpartition("/")[0] or "."


def _tier_of_name(key: str) -> Optional[str]:
    name = strip_artifact_prefix(key.rpartition("/")[2])
    if name in BLUEPRINT_ARTIFACT_NAMES:
        return "blueprint"
    if name in SDD_ARTIFACT_NAMES:
        return "sdd"
    return None


def tier_of_scope(keys: Iterable[str]) -> Optional[str]:
    """'blueprint' | 'sdd' | None for the keys of one scope.

    Names are read through ``strip_artifact_prefix``; unrecognised names (e.g.
    ``tasks-python.md``) are ignored. None iff no recognised name, or names from
    both tiers (R1, AC-1.4).
    """
    tiers = {t for t in (_tier_of_name(k) for k in keys) if t is not None}
    return tiers.pop() if len(tiers) == 1 else None


def partition_keys(keys: Iterable[str], target_rel: str) -> "Tuple[List[str], List[str]]":
    """(in_scope, elsewhere) by the raw ``_prefix_in_scope`` test — the same test
    the target's ``reconcile_to_result`` gate applies (AC-1.3). Order preserved."""
    in_scope: "List[str]" = []
    elsewhere: "List[str]" = []
    for k in keys:
        (in_scope if _prefix_in_scope(k, target_rel) else elsewhere).append(k)
    return in_scope, elsewhere


def is_containment_escaping(project_root: Path, key: str) -> bool:
    """Label only — never chooses a lane (AD14).

    True when the key is absolute, holds a NUL, resolves outside the resolved
    project root, or ``resolve()`` raises (OSError / ValueError / RuntimeError).
    Unlike ``_key_is_contained``, an in-project key with a ``..`` part that
    resolves inside the root is NOT escaping.
    """
    if "\x00" in key or os.path.isabs(key):
        return True
    try:
        root = Path(project_root).resolve()
        candidate = (root / key).resolve()
    except (OSError, ValueError, RuntimeError):
        return True
    try:
        return os.path.commonpath([str(root), str(candidate)]) != str(root)
    except ValueError:
        return True


# ----- R1 owning-directory routes (Unit C0 AD16) ------------------------------

ROUTE_USES = ("run-state", "refusal", "stranded", "gate-fail")
_ROOT_CLAUSE = "(run from the project root)"
_ESCAPING_SIDE_EFFECT = (
    "this also clears every other obligation that decline reaches"
)
_ANOMALOUS_SEGMENTS_TEXT = "has `.`, `..` or empty path segments"
_ASCII_ECHO_MAX = 120


def _ascii_echo(key: str) -> str:
    a = ascii(key)
    if len(a) > _ASCII_ECHO_MAX:
        return f"{a[:_ASCII_ECHO_MAX]}… ({len(key)} chars)"
    return a


def _inspect_by_hand(key: str, reason_text: str) -> str:
    return (
        f"no command can be printed for {_ascii_echo(key)}: it {reason_text}; "
        f"inspect .sdd/pending-review.json by hand"
    )


def _has_anomalous_segments(scope: str) -> bool:
    if scope == ".":
        return False
    return any(seg in ("", ".", "..") for seg in scope.split("/"))


def _route_cmds(tier: Optional[str], running_tier: str) -> "List[str]":
    """Validator command(s) for a key: its tier's, or both when untiered."""
    if tier is None:
        return [TIER_VALIDATOR_CMD["sdd"], TIER_VALIDATOR_CMD["blueprint"]]
    return [TIER_VALIDATOR_CMD[tier]]


def _cmd_text(cmds: "List[str]", args: str) -> str:
    return " or ".join(f"`{c} {args}`" for c in cmds)


def _key_route_tier(key: str, keys: "List[str]") -> Optional[str]:
    """The key's own name tier, else its scope's tier (an unrecognised name in
    a scope that also holds recognised names takes that scope's tier)."""
    t = _tier_of_name(key)
    if t is not None:
        return t
    scope = scope_of_key(key)
    return tier_of_scope([k for k in keys if scope_of_key(k) == scope])


def _nearest_surviving_ancestor(project_root: Path, scope: str) -> str:
    rel = scope
    while rel not in ("", "."):
        rel = rel.rpartition("/")[0] or "."
        if rel == "." or (Path(project_root) / rel).is_dir():
            return rel
    return "."


def owning_dir_route(
    project_root: Path,
    key: str,
    keys: Iterable[str],
    *,
    target_rel: str,
    running_tier: str,
    use: str,
) -> str:
    """The one route builder for an obligation owned by ``key``'s scope (AD16).

    ``use`` selects the template for its call site: 'run-state', 'refusal',
    'stranded' or 'gate-fail'. ``keys`` are every marker key (used for the
    vanished-directory ancestor walk). Every interpolated key, scope and target
    goes through ``display_arg`` (commands) or ``display_text`` (prose); a key
    that cannot be printed safely gets the inspect-by-hand form, no command.
    """
    if use not in ROUTE_USES:
        raise ValueError(f"unknown route use {use!r}")
    keys = list(keys)
    root = Path(project_root)
    key_txt = display_text(key, max_len=DISPLAY_ARG_MAX)
    cmds = _route_cmds(_key_route_tier(key, keys), running_tier)

    # A containment-escaping key belongs to no scope: never the ancestor walk.
    # Its commands are built from the target or the root, never from the key,
    # so the key need not be quotable — it is echoed through display_text only.
    if is_containment_escaping(root, key):
        if _prefix_in_scope(key, target_rel):
            target_arg = display_arg(positional_arg(target_rel)).quoted or "."
            cmds_t = [TIER_VALIDATOR_CMD.get(running_tier, cmds[0])]
            return (
                f"containment-escaping key {key_txt} — decline it from here: "
                f"{_cmd_text(cmds_t, f'{target_arg} --decline-pending')}"
            )
        return (
            f"containment-escaping key {key_txt} belongs to no scope — decline it "
            f"from the project root: {_cmd_text(cmds, '. --decline-pending')}; "
            f"{_ESCAPING_SIDE_EFFECT}, so it works once the other scopes' "
            f"obligations are resolved — {USER_DECISION_NOTE} {_ROOT_CLAUSE}"
        )

    shown = display_arg(key)
    if shown.quoted is None:
        reason = display_refusal_text(key, shown.reason)
        return _inspect_by_hand(key, reason)
    scope = scope_of_key(key)
    if _has_anomalous_segments(scope):
        return _inspect_by_hand(key, _ANOMALOUS_SEGMENTS_TEXT)
    scope_txt = display_text(scope, max_len=DISPLAY_ARG_MAX)
    scope_arg = display_arg(positional_arg(scope)).quoted

    if scope == "." or (root / scope).is_dir():
        cmd = _cmd_text(cmds, f"{scope_arg} --decline-pending")
        if use == "run-state":
            return (
                f"owned by {scope_txt} — resolve it from that directory: run its "
                f"panel, or run the decline there: {cmd}"
            )
        if use == "refusal":
            return cmd
        if use == "stranded":
            return (
                f"for the session or user that owns {scope_txt}: {cmd} — "
                f"{USER_DECISION_NOTE}"
            )
        return f"owned by {scope_txt}: decline it from there: {cmd}"

    # Owning directory vanished: walk up to the nearest surviving ancestor A.
    ancestor = _nearest_surviving_ancestor(root, scope)
    anc_arg = display_arg(positional_arg(ancestor)).quoted
    in_lane, _ = partition_keys(keys, ancestor)
    escaping_in_lane = [k for k in in_lane if is_containment_escaping(root, k)]
    scopes = {scope_of_key(k) for k in in_lane if k not in escaping_in_lane}
    lead = f"the owning directory {scope_txt} no longer exists on disk"
    if scopes <= {scope}:
        text = (
            f"{lead} — decline it from its nearest surviving ancestor: "
            f"{_cmd_text(cmds, f'{anc_arg} --decline-pending')}"
        )
        if escaping_in_lane:
            text += f"; {_ESCAPING_SIDE_EFFECT}"
        return f"{text} {_ROOT_CLAUSE}"
    return (
        f"{lead}, and its nearest surviving ancestor {display_text(ancestor)} "
        f"also holds other scopes' obligations — decline this one key: "
        f"{_cmd_text(cmds, f'{anc_arg} --decline-pending --decline-key={shown.quoted}')} "
        f"— {USER_DECISION_NOTE} {_ROOT_CLAUSE}"
    )


# ----- R1 scoped decline (Unit C0 AD15) ---------------------------------------

DECLINE_REFUSAL_REASONS = (
    "multi-scope", "other-tier", "key-not-in-marker", "key-escaping",
    "key-not-in-scope", "key-dir-exists", "key-other-tier",
)


@dataclass(frozen=True)
class DeclineRefusal:
    """DM8. Why a decline was refused, plus what the refusal message prints."""

    reason: str
    keys_by_scope: "Dict[str, Tuple[str, ...]]" = field(default_factory=dict)
    escaping_keys: "Tuple[str, ...]" = ()
    ancestor_routes: "Dict[str, str]" = field(default_factory=dict)
    decline_key: Optional[str] = None
    key_route: Optional[str] = None


@dataclass(frozen=True)
class DeclineResult:
    """DM8. All three tuples are empty when refused."""

    cleared: "Tuple[str, ...]" = ()
    held_back: "Tuple[str, ...]" = ()
    flagged: "Tuple[str, ...]" = ()
    refusal: Optional[DeclineRefusal] = None


def _group_by_scope(keys: Iterable[str]) -> "Dict[str, Tuple[str, ...]]":
    groups: "Dict[str, List[str]]" = {}
    for k in keys:
        groups.setdefault(scope_of_key(k), []).append(k)
    return {s: tuple(v) for s, v in sorted(groups.items())}


def decline_pending_scoped(
    project_root: Path,
    target_rel: str,
    *,
    running_tier: str,
    decline_key: Optional[str] = None,
) -> DeclineResult:
    """The scoped ``--decline-pending`` (AD15), under ONE ``_marker_lock`` hold.

    Strict read (MarkerCorruptError propagates); partition the marker by the raw
    ``_prefix_in_scope`` lane; group non-escaping in-scope keys by scope
    (containment-escaping keys belong to no scope and are excluded from the
    count). Without ``decline_key``: refuse when the in-scope keys span more
    than one scope, or the single scope is positively of the other tier;
    otherwise clear exactly the in-scope set with one set-form
    ``partition_decline_clear``. With ``decline_key`` K, only K is ever
    cleared (through the same set form, so the held-back floor still applies),
    and only when K is an exact marker key, not containment-escaping, in scope,
    its owning directory is gone, and its tier is not positively the other
    tier. A refusal writes nothing.
    """
    root = Path(project_root)
    with _marker_lock(root):
        data = read_pending_review(root, strict=True)
        all_keys = list(data["pending"])
        in_scope, _ = partition_keys(all_keys, target_rel)
        escaping = tuple(k for k in in_scope if is_containment_escaping(root, k))
        groups = _group_by_scope(k for k in in_scope if k not in escaping)

        def _ancestor_routes() -> "Dict[str, str]":
            out: "Dict[str, str]" = {}
            for scope, ks in groups.items():
                if (
                    scope != "."
                    and not _has_anomalous_segments(scope)
                    and not (root / scope).is_dir()
                ):
                    for k in ks:
                        out[k] = owning_dir_route(
                            root, k, all_keys, target_rel=target_rel,
                            running_tier=running_tier, use="refusal",
                        )
            return out

        if decline_key is None:
            reason = None
            if len(groups) > 1:
                reason = "multi-scope"
            elif len(groups) == 1:
                tier = tier_of_scope(next(iter(groups.values())))
                if tier is not None and tier != running_tier:
                    reason = "other-tier"
            if reason is not None:
                return DeclineResult(refusal=DeclineRefusal(
                    reason=reason, keys_by_scope=groups, escaping_keys=escaping,
                    ancestor_routes=_ancestor_routes(),
                ))
            cleared, held, flagged = partition_decline_clear(
                root, target_rel, keys=set(in_scope)
            )
            return DeclineResult(tuple(cleared), tuple(held), tuple(flagged))

        k = decline_key
        reason = None
        if k not in data["pending"]:
            reason = "key-not-in-marker"
        elif is_containment_escaping(root, k):
            reason = "key-escaping"
        elif k not in in_scope:
            reason = "key-not-in-scope"
        elif scope_of_key(k) == "." or (root / scope_of_key(k)).exists():
            reason = "key-dir-exists"
        else:
            tier = _key_route_tier(k, all_keys)
            if tier is not None and tier != running_tier:
                reason = "key-other-tier"
        if reason is not None:
            route = None
            if reason != "key-not-in-marker":
                route = owning_dir_route(
                    root, k, all_keys, target_rel=target_rel,
                    running_tier=running_tier, use="refusal",
                )
            return DeclineResult(refusal=DeclineRefusal(
                reason=reason, decline_key=k, key_route=route,
            ))
        cleared, held, flagged = partition_decline_clear(root, target_rel, keys={k})
        return DeclineResult(tuple(cleared), tuple(held), tuple(flagged))


_KEY_REFUSAL_TEXT = {
    "key-not-in-marker": (
        "it is not a key in .sdd/pending-review.json (`--decline-key` must equal "
        "a marker key exactly)"
    ),
    "key-escaping": (
        "it is containment-escaping (its path resolves outside the project); such "
        "a key belongs to no scope and is cleared only by a prefix decline"
    ),
    "key-not-in-scope": "it is not under this run's target",
    "key-dir-exists": (
        "its owning directory still exists, so decline it from that directory "
        "instead"
    ),
    "key-other-tier": "it belongs to the other tier than this validator's",
}


def format_decline_refusal(
    refusal: DeclineRefusal,
    *,
    project_root: Path,
    target_rel: str,
    running_tier: str,
) -> str:
    """The refusal message (AC-1.4 / AC-1.9): names the failed condition, lists
    every in-scope key grouped by scope (escaping keys after the groups), and
    states the two routes out with a concrete command each. Every key goes
    through ``display_text``; commands come from ``owning_dir_route``."""
    root = Path(project_root)
    target_txt = display_text(positional_arg(target_rel), max_len=DISPLAY_ARG_MAX)

    def _dt(k: str) -> str:
        return display_text(k, max_len=DISPLAY_ARG_MAX)

    def _route(k: str, keys: "List[str]") -> str:
        return owning_dir_route(
            root, k, keys, target_rel=target_rel,
            running_tier=running_tier, use="refusal",
        )

    if refusal.decline_key is not None:
        k = refusal.decline_key
        lines = [
            f"Refusing --decline-key {_dt(k)} on {target_txt}: "
            f"{_KEY_REFUSAL_TEXT[refusal.reason]}. Nothing was cleared; "
            f".sdd/pending-review.json is unchanged."
        ]
        if refusal.key_route:
            lines.append(f"  route: {refusal.key_route}")
        return "\n".join(lines)

    n = len(refusal.keys_by_scope)
    if refusal.reason == "multi-scope":
        why = (
            f"its in-scope obligations span {n} scopes, and a decline never "
            f"clears more than one scope's obligations"
        )
    else:
        why = (
            f"its obligations belong to the other tier than this validator's "
            f"({running_tier})"
        )
    lines = [
        f"Refusing --decline-pending on {target_txt}: {why}. Nothing was "
        f"cleared; .sdd/pending-review.json is unchanged.",
        "In-scope obligations, by scope:",
    ]
    all_keys = [k for ks in refusal.keys_by_scope.values() for k in ks]
    all_keys += list(refusal.escaping_keys)
    anomalous: "List[str]" = []
    clean_scope_routes = 0
    for scope, ks in refusal.keys_by_scope.items():
        tier = tier_of_scope(ks)
        tier_label = f"{tier} tier" if tier else "tier undeterminable"
        lines.append(f"  {_dt(scope)} ({tier_label}):")
        for k in ks:
            lines.append(f"    {_dt(k)}")
        if _has_anomalous_segments(scope):
            anomalous.extend(ks)
            lines.append(f"    route: {_route(ks[0], all_keys)}")
        elif any(k in refusal.ancestor_routes for k in ks):
            for k in ks:
                lines.append(f"    route for {_dt(k)}: {refusal.ancestor_routes[k]}")
        else:
            rep = next((k for k in ks if _tier_of_name(k) is not None), ks[0])
            clean_scope_routes += 1
            lines.append(f"    route: {_route(rep, all_keys)}")
    if refusal.escaping_keys:
        lines.append(
            "  containment-escaping (no scope; cleared by any decline whose "
            "prefix matches it):"
        )
        for k in refusal.escaping_keys:
            lines.append(f"    {_dt(k)}")
    lines.append(
        "Two routes out: (1) run the decline from each owning directory, with "
        "the command shown under its scope; (2) for an owning directory that no "
        "longer exists, decline that one key with the per-key opt-in "
        f"(`--decline-key`) shown under it — {USER_DECISION_NOTE}."
    )
    if anomalous and clean_scope_routes:
        lines.append(
            "Note: " + ", ".join(_ascii_echo(k) for k in anomalous)
            + f" {_ANOMALOUS_SEGMENTS_TEXT}, so no printed command can decline "
            "it; a command above whose directory's lane also holds it stays "
            "refused until it is resolved by hand in .sdd/pending-review.json."
        )
    return "\n".join(lines)


def _row_has_tag(row: str, hash_short: str) -> bool:
    """True iff `row`'s Notes cell carries an `upstream-panel <hash_short>` tag.

    The single per-row tag-scan shared by `_doc_has_qualifying_tag` (which adds
    the `> anchor` filter) and `_doc_has_any_qualifying_tag` (which does not), so
    the two cannot drift in how they match the tag. RAW row text only — never
    content_for_hashing() output (the current basis strips every data row, tag included — H4-security).
    """
    notes = _trajectory_row_notes(row)
    return any(m.group(1) == hash_short for m in UPSTREAM_PANEL_TAG_RE.finditer(notes))


def _doc_has_any_qualifying_tag(content: str, hash_short: str) -> bool:
    """True iff Trajectory carries `upstream-panel <hash_short>` on ANY pass. [R9/C3]

    No `> anchor` filter — used by the unsatisfiable-state detector to ask
    "does a genuine tag exist at all?". Scans RAW document text (NEVER
    content_for_hashing() output, which strips every Trajectory tag — H4-security).
    """
    return any(_row_has_tag(row, hash_short) for row in _trajectory_data_rows(content))


def _doc_has_qualifying_tag(content: str, hash_short: str, stamped_at_pass: int) -> bool:
    """True iff Trajectory has `upstream-panel <hash_short>` on a Pass > stamped_at_pass.

    Delegates the tag-scan to the shared `_row_has_tag` and re-adds the
    strictly-`> anchor` filter (H4-security: RAW text only).
    """
    for row in _trajectory_data_rows(content):
        first = _row_first_cell(row)
        if not _is_ascii_int(first) or int(first) <= stamped_at_pass:
            continue
        if _row_has_tag(row, hash_short):
            return True
    return False


def _persist_or_unlink_marker(project_root: Path, data: dict) -> None:
    """Write the marker, or delete the file when no obligations remain.

    The shared tail of every read-modify-clear marker op (reconcile / restore),
    so the "unlink when the last obligation clears" invariant lives in ONE place.
    Callers invoke it only after they actually changed `data`. Set 8 (SD10):
    the file is unlinked only when both `pending` and `closed` are empty, so a
    not-significant close record outlives the obligations around it.
    """
    root = Path(project_root)
    if not data["pending"] and not data.get("closed"):
        mpath = _marker_path(root)
        if mpath.exists():
            mpath.unlink()
    else:
        write_pending_review(root, data)


def _entry_anchor(entry: dict) -> int:
    """The entry's `stamped_at_pass` coerced to int (non-int/absent -> 0) — the
    shared tolerance for hand-edited markers used by reconcile and the
    unsatisfiable detector."""
    anchor = entry.get("stamped_at_pass", 0)
    return anchor if isinstance(anchor, int) else 0


def _read_contained_doc(project_root: Path, key: str) -> "Optional[str]":
    """Doc text for a pending-marker `key`, or None when the key escapes the
    project root (AD12 containment) or the file can't be read. Silent — the
    reconcile readout keeps its OWN containment guard because it additionally
    WARNs and keeps the entry pending on an escaping key."""
    root = Path(project_root)
    if not _key_is_contained(root, key):
        return None
    try:
        return (root / key).read_text(encoding="utf-8-sig")  # BOM-tolerant (R2.5)
    except OSError:
        return None


def reconcile_pending_review(
    project_root: Path, path_prefix: str
) -> list[tuple[str, str]]:
    """Clear satisfied pending entries; return still-pending (doc, expected_tag). [T3; I7]

    For each entry whose key == path_prefix or starts with path_prefix + '/',
    applies the AD12 containment guard, reads the doc's Trajectory, and clears
    the entry when a qualifying `upstream-panel <hash-short>` tag appears on a
    Pass > stamped_at_pass. Reads strict=True (corrupt marker ->
    MarkerCorruptError; the caller converts it to a FAIL). A hostile key
    (absolute / '..' / escapes root) is skipped with a WARN and kept pending; a
    missing/unreadable target doc is also kept pending (both fail-closed).
    The read→write is held under the cross-process marker lock (R3.4) so a
    concurrent upsert can't be lost — a clear is idempotently re-derivable from
    the Trajectory, but a reconcile interleaving an upsert could otherwise
    resurrect a just-cleared entry or drop a just-created one.

    With no marker file there is nothing to clear: return [] before taking
    the lock, so plain validation creates no `.sdd/` (Set 14 R10, AD13).
    """
    if not _marker_path(project_root).exists():
        return []
    with _marker_lock(project_root):
        data = read_pending_review(project_root, strict=True)
        pending = data["pending"]
        still_pending, satisfied = _still_pending_in_scope(project_root, path_prefix, pending)
        for key in satisfied:
            del pending[key]
        if satisfied:
            _persist_or_unlink_marker(Path(project_root), data)
        return still_pending


def _still_pending_in_scope(
    project_root: Path, path_prefix: str, pending: dict
) -> "tuple[list[tuple[str, str]], list[str]]":
    """AD14 (Set 14). For the in-scope entries of `pending`: the still-pending
    `(doc, expected_tag)` pairs and the satisfied keys. Reads the target docs;
    writes nothing and takes no lock (`reconcile_pending_review` calls it under
    its lock; `pending_review_readout` calls it without one). A hostile key is
    reported on stderr and kept pending; an unreadable doc is kept pending."""
    root = Path(project_root)
    still_pending: list[tuple[str, str]] = []
    satisfied: list[str] = []
    for key in list(pending):
        if not _prefix_in_scope(key, path_prefix):
            continue
        entry = pending[key]
        hash_short = str(entry.get("hash", ""))[:8]
        anchor = _entry_anchor(entry)
        expected_tag = f"upstream-panel {hash_short}"
        if not _key_is_contained(root, key):
            print(
                f"WARNING: pending-review marker key {key!r} escapes the project "
                f"root; skipping (not read).",
                file=sys.stderr,
            )
            still_pending.append((key, expected_tag))
            continue
        try:
            doc_content = (root / key).read_text(encoding="utf-8-sig")  # BOM-tolerant (R2.5)
        except OSError:
            still_pending.append((key, expected_tag))
            continue
        if _doc_has_qualifying_tag(doc_content, hash_short, anchor):
            satisfied.append(key)
        else:
            still_pending.append((key, expected_tag))
    return still_pending, satisfied


def _obligation_is_unsatisfiable(project_root: Path, key: str, entry: dict) -> bool:
    """True iff `entry` is a legacy re-anchored obligation that reconcile can never
    clear: a genuine `upstream-panel <hash[:8]>` tag EXISTS in the doc's
    Trajectory, but only on a pass `<= stamped_at_pass` (incl. the exact
    `== stamped_at_pass` F47 boundary, since the clear test is strictly `>`). [R9/C3]

    A fresh obligation with NO tag yet (the healthy post-archive-pre-stamp or
    just-created window) is NOT unsatisfiable. A malformed/short hash, a
    containment-failing key, or an unreadable doc reads as not-unsatisfiable
    (falls back to the generic pending message). Pure read.
    """
    hash_short = str(entry.get("hash", ""))[:8]
    if len(hash_short) < 8:
        return False
    content = _read_contained_doc(project_root, key)
    if content is None:
        return False
    anchor = _entry_anchor(entry)
    return _doc_has_any_qualifying_tag(content, hash_short) and not _doc_has_qualifying_tag(
        content, hash_short, anchor
    )


def restore_anchor_for_prefix(project_root: Path, path_prefix: str) -> list[str]:
    """Content-attested remedy for unsatisfiable obligations — a fresh reversed-order re-approval OR a legacy re-anchored marker. [R9/C3]

    For each pending entry under `path_prefix` whose doc carries a GENUINE
    `upstream-panel <hash[:8]>` tag on ANY archived Trajectory row, clear the
    obligation — the tag is the proof the panel ran, so restoring the anchor so
    it reconciles is equivalent to clearing it. It clears ONLY when the genuine
    tag is present (content-attested — never a free "mark satisfied", H5); an
    obligation with no qualifying tag is left pending. Reads strict=True (a
    corrupt SHARED marker is never clobbered). A tag stranded on an ORPHANED row
    is invisible here (R10 surfaces it first); the operator makes it contiguous,
    then this clears it. Returns the cleared keys. Read→write held under the
    cross-process marker lock (R3.4).
    """
    with _marker_lock(project_root):
        data = read_pending_review(project_root, strict=True)
        pending = data["pending"]
        restored: list[str] = []
        for key in list(pending):
            if not _prefix_in_scope(key, path_prefix):
                continue
            hash_short = str(pending[key].get("hash", ""))[:8]
            if len(hash_short) < 8:
                continue
            content = _read_contained_doc(project_root, key)
            if content is None:
                continue
            if _doc_has_any_qualifying_tag(content, hash_short):
                del pending[key]
                restored.append(key)
        if restored:
            _persist_or_unlink_marker(project_root, data)
        return restored


# ----- Set 8 R9: the recorded not-significant close (SD10, DM5, DM6, SI6) -----

CLOSE_REFUSAL_REASONS = (
    "not-approved", "stale-hash", "obligation-predates-restamp", "held-back",
)
CLOSE_KIND_NOT_SIGNIFICANT = "not-significant"


@dataclass(frozen=True)
class CloseResult:
    """DM6. Exactly one of: `closed` (the record written), `refusal` (one of
    CLOSE_REFUSAL_REASONS; nothing written) or `nothing_open` (no obligation to
    close; nothing written)."""

    closed: Optional[dict] = None
    refusal: Optional[str] = None
    nothing_open: bool = False


def _closed_map_strict(data: dict) -> dict:
    """The marker's `closed` map for a WRITER: absent -> a new empty dict set on
    `data`; present but not an object -> MarkerCorruptError (fail closed, as the
    strict readers do for `pending`)."""
    closed = data.get("closed")
    if closed is None:
        closed = {}
        data["closed"] = closed
    elif not isinstance(closed, dict):
        raise MarkerCorruptError(
            f"{MARKER_RELPATH} has an invalid schema: 'closed' is not an object"
        )
    return closed


def _artifact_approval_state(artifact_path: Path) -> "Tuple[Optional[str], Optional[str]]":
    """(refusal, stored_hash_lower) from a FRESH read of the artifact, with the
    checks check_approval makes: approved (box ticked in ## Approval), then the
    stored Content-Hash verifies under the current basis. An unreadable artifact
    reads as not approved."""
    try:
        content = Path(artifact_path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return "not-approved", None
    if not has_approval(content):
        return "not-approved", None
    stored = read_stored_hash(content)
    if not _is_valid_16_hex(stored) or not verify_content_hash(content, stored):
        return "stale-hash", None
    return None, stored.lower()


def close_not_significant(
    project_root: Path,
    doc_rel: str,
    *,
    artifact_path: Path,
    source: str,
    reason: str,
) -> CloseResult:
    """SI6: close `doc_rel`'s open obligation as not significant, with a record.

    Under one `_marker_lock` hold: a strict read of the marker
    (MarkerCorruptError propagates; a `closed` value that is not an object is
    raised as MarkerCorruptError), then a fresh read of `artifact_path`.
    Refuses, writing nothing, in this order: not approved -> 'not-approved';
    hash not current -> 'stale-hash'; no `pending[doc_rel]`, or one a
    qualifying `upstream-panel <hash8>` tag already satisfies ->
    `nothing_open`; obligation hash != stored hash (case-insensitive) ->
    'obligation-predates-restamp'; unsatisfiable or a matching orphaned tag ->
    'held-back'. Otherwise removes `pending[doc_rel]`, sets `closed[doc_rel]` to
    the DM5 record (replacing any earlier one) and writes once.
    """
    root = Path(project_root)
    with _marker_lock(root):
        data = read_pending_review(root, strict=True)
        closed = _closed_map_strict(data)
        refusal, stored = _artifact_approval_state(artifact_path)
        if refusal is not None:
            return CloseResult(refusal=refusal)
        entry = data["pending"].get(doc_rel)
        if not isinstance(entry, dict):
            return CloseResult(nothing_open=True)
        entry_hash = entry.get("hash")
        if not isinstance(entry_hash, str) or not _is_valid_16_hex(entry_hash):
            return CloseResult(refusal="obligation-predates-restamp")
        content = _read_contained_doc(root, doc_rel)
        if content is not None and _doc_has_qualifying_tag(
            content, entry_hash[:8], _entry_anchor(entry)
        ):
            return CloseResult(nothing_open=True)
        if entry_hash.lower() != stored:
            return CloseResult(refusal="obligation-predates-restamp")
        if _obligation_is_unsatisfiable(root, doc_rel, entry) or (
            content is not None and _doc_has_matching_orphaned_tag(content, entry_hash[:8])
        ):
            return CloseResult(refusal="held-back")
        record = {
            "hash": stored,
            "old_hash": normalise_prior_hash(entry.get("prior_hash")),
            "source": source,
            "stamped_at": entry.get("stamped_at"),
            "stamped_at_pass": _entry_anchor(entry),
            "closed_at": now_iso_utc(),
            "kind": CLOSE_KIND_NOT_SIGNIFICANT,
            "reason": reason,
        }
        del data["pending"][doc_rel]
        closed[doc_rel] = record
        write_pending_review(root, data)
        return CloseResult(closed=dict(record))


REOPEN_REFUSAL_REASONS = ("not-approved", "stale-hash", "superseded")


@dataclass(frozen=True)
class ReopenResult:
    """DM6b. Exactly one of: `reopened` (the restored `pending` entry),
    `refusal` (one of REOPEN_REFUSAL_REASONS; nothing written) or
    `nothing_to_reopen` (no not-significant record for the key, or an
    obligation already open for it; nothing written)."""

    reopened: Optional[dict] = None
    refusal: Optional[str] = None
    nothing_to_reopen: bool = False


def reopen_not_significant(
    project_root: Path,
    doc_rel: str,
    *,
    artifact_path: Path,
) -> ReopenResult:
    """SI6b: restore the obligation a not-significant close removed.

    Under one `_marker_lock` hold, the same strict marker read and fresh
    artifact checks as `close_not_significant`. Refuses, writing nothing: not
    approved -> 'not-approved'; hash not current -> 'stale-hash'. No
    `closed[doc_rel]` of kind 'not-significant', or `pending[doc_rel]` already
    open -> `nothing_to_reopen`. Record hash != stored hash -> 'superseded'.
    Otherwise sets `pending[doc_rel]` from the record (hash, stamped_at,
    stamped_at_pass, and prior_hash when old_hash is not null), deletes the
    record and writes once.
    """
    root = Path(project_root)
    with _marker_lock(root):
        data = read_pending_review(root, strict=True)
        closed = _closed_map_strict(data)
        refusal, stored = _artifact_approval_state(artifact_path)
        if refusal is not None:
            return ReopenResult(refusal=refusal)
        record = closed.get(doc_rel)
        if (
            not isinstance(record, dict)
            or record.get("kind") != CLOSE_KIND_NOT_SIGNIFICANT
            or doc_rel in data["pending"]
        ):
            return ReopenResult(nothing_to_reopen=True)
        rec_hash = record.get("hash")
        if not isinstance(rec_hash, str) or rec_hash.lower() != stored:
            return ReopenResult(refusal="superseded")
        anchor = record.get("stamped_at_pass")
        entry = {
            "hash": stored,
            "stamped_at": record.get("stamped_at"),
            "stamped_at_pass": anchor if _is_strict_int(anchor) else 0,
        }
        prior = normalise_prior_hash(record.get("old_hash"))
        if prior is not None:
            entry["prior_hash"] = prior
        data["pending"][doc_rel] = entry
        del closed[doc_rel]
        write_pending_review(root, data)
        return ReopenResult(reopened=dict(entry))


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _close_record_is_well_formed(record: object) -> bool:
    """SI7's per-record checks (SEAL-08): a 16-hex hash, kind
    'not-significant', string source / reason / closed_at, an old_hash that is
    null or a string, and an integer stamped_at_pass."""
    if not isinstance(record, dict):
        return False
    h = record.get("hash")
    if not isinstance(h, str) or not _is_valid_16_hex(h):
        return False
    if record.get("kind") != CLOSE_KIND_NOT_SIGNIFICANT:
        return False
    if not all(isinstance(record.get(f), str) for f in ("source", "reason", "closed_at")):
        return False
    old = record.get("old_hash")
    if old is not None and not isinstance(old, str):
        return False
    return _is_strict_int(record.get("stamped_at_pass"))


def read_not_significant_closes(
    data: dict, path_prefix: str, *, project_root: Path
) -> "List[Tuple[str, dict]]":
    """SI7: `(doc_rel, record)` for each in-scope not-significant close record,
    sorted by key. Skips a `closed` value that is not an object, any
    containment-escaping key, any key outside `path_prefix`
    (`_prefix_in_scope`), and any malformed record
    (`_close_record_is_well_formed`). Pure over the marker dict apart from the
    containment check's path resolution."""
    closed = data.get("closed") if isinstance(data, dict) else None
    if not isinstance(closed, dict):
        return []
    out = []
    for key in sorted(k for k in closed if isinstance(k, str)):
        if not _prefix_in_scope(key, path_prefix):
            continue
        if is_containment_escaping(Path(project_root), key):
            continue
        record = closed[key]
        if _close_record_is_well_formed(record):
            out.append((key, record))
    return out


def format_close_pass_detail(doc_rel: str, record: dict) -> str:
    """SI8's PASS detail for one close record; every echo through display_text."""

    def _dt(text: str) -> str:
        return display_text(text, max_len=DISPLAY_ARG_MAX)

    old = record.get("old_hash")
    return (
        f"closed as not significant: {_dt(doc_rel)} (re-stamp hash "
        f"{_dt(record['hash'])}, replaced {_dt(old) if old is not None else 'unknown'}, "
        f"source {_dt(record['source'])}, {_dt(record['closed_at'])}): "
        f"{_dt(record['reason'])}"
    )


# ----- Set 8 SI9: the validators' close / reopen CLI, shared by both tiers -----

CLOSE_SOURCES = ("user-edit", "claude-edit", "git-pull", "git-merge", "branch-switch")
CLOSE_REASON_MAX = 200


def close_reason_error(raw: str) -> Optional[str]:
    """SI9's `--reason` check, or None when acceptable. In order: any line
    boundary `str.splitlines` recognises in the RAW value is refused; then the
    stripped value must be non-blank and at most CLOSE_REASON_MAX code points."""
    lines = raw.splitlines()
    if lines and lines != [raw]:   # "" splits to []: blank, checked below
        return "--reason must be one line (it contains a line break)"
    stripped = raw.strip()
    if not stripped:
        return "--reason must not be blank"
    if len(stripped) > CLOSE_REASON_MAX:
        return f"--reason must be at most {CLOSE_REASON_MAX} characters (got {len(stripped)})"
    return None


def _close_next_step(reason: str, *, validator_cmd: str, phase: str) -> str:
    if reason in ("not-approved", "stale-hash"):
        what = ("it is not approved" if reason == "not-approved"
                else "its Content-Hash is not current")
        return (f"{what}; re-stamp it with `{validator_cmd} --approve {phase}` first "
                f"(step 2 precedes step 3).")
    if reason == "obligation-predates-restamp":
        return ("the open obligation covers an earlier edit: run the panel and stamp its "
                "tag, or ask the user about `--decline-pending`.")
    if reason == "held-back":
        return ("the obligation is held back (unsatisfiable, or a matching orphaned "
                f"tag): run `{validator_cmd} --restore-anchor`.")
    if reason == "superseded":
        return ("a later re-stamp replaced the closed edit, so step 3 judges that later "
                "edit instead.")
    return reason  # pragma: no cover - every reason is mapped above


def run_close_not_significant_cli(
    *, marker_root: Path, doc_rel: str, artifact_path: Path, phase: str,
    source: str, reason: str, validator_cmd: str,
) -> int:
    """SI9's `--close-not-significant` output and exit code (0, 1 or 4)."""
    shown = display_text(doc_rel, max_len=DISPLAY_ARG_MAX)
    try:
        res = close_not_significant(marker_root, doc_rel, artifact_path=artifact_path,
                                    source=source, reason=reason)
    except MarkerCorruptError as exc:
        print(f"Cannot close: {exc}. The marker is corrupt; inspect or delete "
              f".sdd/pending-review.json manually.")
        return 1
    if res.refusal is not None:
        print(f"Not closed: {shown} — "
              f"{_close_next_step(res.refusal, validator_cmd=validator_cmd, phase=phase)}")
        return EXIT_CLOSE_REFUSED
    if res.nothing_open:
        print(f"No open pending-review obligation for {shown}; nothing to close.")
        return 0
    print(f"Closed upstream panel re-review as not significant: {shown} (re-stamp hash "
          f"{res.closed['hash']}). Reason: {display_text(reason, max_len=DISPLAY_ARG_MAX)}")
    return 0


def run_reopen_not_significant_cli(
    *, marker_root: Path, doc_rel: str, artifact_path: Path, phase: str, validator_cmd: str,
) -> int:
    """SI9's `--reopen-not-significant` output and exit code (0, 1 or 4)."""
    shown = display_text(doc_rel, max_len=DISPLAY_ARG_MAX)
    try:
        res = reopen_not_significant(marker_root, doc_rel, artifact_path=artifact_path)
    except MarkerCorruptError as exc:
        print(f"Cannot reopen: {exc}. The marker is corrupt; inspect or delete "
              f".sdd/pending-review.json manually.")
        return 1
    if res.refusal is not None:
        print(f"Not reopened: {shown} — "
              f"{_close_next_step(res.refusal, validator_cmd=validator_cmd, phase=phase)}")
        return EXIT_CLOSE_REFUSED
    if res.nothing_to_reopen:
        open_now = doc_rel in read_pending_review(marker_root, strict=False)["pending"]
        why = ("an obligation is already open" if open_now
               else "no not-significant close recorded")
        print(f"Nothing to reopen for {shown}: {why}.")
        return 0
    print(f"Reopened upstream panel re-review obligation for {shown} (hash "
          f"{res.reopened['hash']}); run the panel and stamp its tag.")
    return 0


def reconcile_to_result(
    project_root: Path,
    path_prefix: str,
    *,
    decline_cmd: str,
    restore_cmd: str = "",
    running_tier: Optional[str] = None,
) -> ValidationResult:
    """Reconcile pending obligations under `path_prefix` and fold the outcome
    into a `ValidationResult` (one `pending-review` FAIL per still-pending doc).

    Shared by both validators so the FAIL prose cannot drift. `decline_cmd` is
    the validator-specific decline command shown in the generic FAIL detail;
    `restore_cmd` is the validator-specific anchor-restoration command shown in
    the R9 UNSATISFIABLE-OBLIGATION diagnostic. A corrupt marker yields a single
    fail-closed FAIL (AD11) — the reconcile readout stays STRICT, so a corrupt /
    unknown-schemaVersion marker surfaces loudly here (spec R9.AC4), never the
    dispatch read's fail-open.

    Per still-pending doc: a legacy re-anchored obligation whose genuine tag sits
    on a pass `<= anchor` (unsatisfiable) gets a distinct UNSATISFIABLE-OBLIGATION
    diagnostic naming the content-attested anchor-restoration remedy; every other
    still-pending doc gets the generic pending-review FAIL.

    Unit C0 (AD16): ``running_tier`` (optional; existing callers are unchanged)
    feeds ``owning_dir_route``. The stranded WARN routes through
    ``use="stranded"``, and a pending FAIL for an in-scope key owned by another
    scope (a root or parent target, R1's known limit) through
    ``use="gate-fail"``; a key in the target's own scope keeps ``decline_cmd``.
    Every key and ``expected_tag`` echo goes through ``display_text``.
    """
    try:
        still_pending = reconcile_pending_review(project_root, path_prefix)
    except MarkerCorruptError as exc:
        return _corrupt_marker_result(exc, decline_cmd)
    # The marker parsed (reconcile_pending_review succeeded above); a non-strict
    # re-read fetches the post-clear entries and close records.
    marker = read_pending_review(project_root, strict=False)
    return obligations_to_result(
        project_root, path_prefix, marker, still_pending,
        decline_cmd=decline_cmd, restore_cmd=restore_cmd, running_tier=running_tier,
    )


def pending_review_readout(
    project_root: Path,
    path_prefix: str,
    *,
    decline_cmd: str,
    restore_cmd: str = "",
    running_tier: Optional[str] = None,
) -> ValidationResult:
    """I6 (Set 14). The checks `reconcile_to_result` would report for
    `path_prefix`, with no clearing, no lock and no file created or removed.
    An obligation whose qualifying tag is already present reads as satisfied:
    its key is left out of the `pending` map passed to `obligations_to_result`.
    A corrupt or unknown-schema marker gives the same single `pending-review`
    FAIL; a non-object entry under an in-scope key raises as reconcile does."""
    if not _marker_path(project_root).exists():
        return ValidationResult()
    try:
        data = read_pending_review(project_root, strict=True)
    except MarkerCorruptError as exc:
        return _corrupt_marker_result(exc, decline_cmd)
    still_pending, satisfied = _still_pending_in_scope(
        project_root, path_prefix, data["pending"]
    )
    gone = set(satisfied)
    marker = dict(data)
    marker["pending"] = {k: v for k, v in data["pending"].items() if k not in gone}
    return obligations_to_result(
        project_root, path_prefix, marker, still_pending,
        decline_cmd=decline_cmd, restore_cmd=restore_cmd, running_tier=running_tier,
    )


def obligations_to_result(
    project_root: Path,
    path_prefix: str,
    marker: dict,
    still_pending: "Sequence[tuple[str, str]]",
    *,
    decline_cmd: str,
    restore_cmd: str = "",
    running_tier: Optional[str] = None,
) -> ValidationResult:
    """AD14 (Set 14). The stranded WARNs, Set 8's close-record PASS lines and
    the per-obligation FAILs, with `reconcile_to_result`'s prose. `marker` is
    the whole marker data, its `pending` map holding no satisfied key. Writes
    nothing and takes no lock."""
    tier_arg = running_tier or ""

    def _dt(text: str) -> str:
        return display_text(text, max_len=DISPLAY_ARG_MAX)

    result = ValidationResult()
    # Stranded-obligation surfacing (audit 3.5d). A pending entry whose target
    # file no longer exists AND is outside this run's prefix scope is typically a
    # renamed/deleted spec directory: the file moved out of scope, so the
    # prefix-scoped reconcile never sees it and it can't be declined from the new
    # directory. Surface it as a WARN (out-of-scope only — an in-scope missing
    # file already surfaces as the FAIL below) so the obligation is never silent.
    root = Path(project_root)
    pending = marker.get("pending", {}) if isinstance(marker, dict) else {}
    all_keys = list(pending)
    for key in pending:
        if _prefix_in_scope(key, path_prefix):
            continue
        if not _key_is_contained(root, key):
            continue  # hostile keys own a separate WARN inside reconcile
        if not (root / key).exists():
            route = owning_dir_route(
                root, key, all_keys, target_rel=path_prefix,
                running_tier=tier_arg, use="stranded",
            )
            result.add(
                "pending-review",
                False,
                f"{STRANDED_OBLIGATION_TOKEN} pending-review entry for {_dt(key)} "
                f"points at a file that no longer exists (likely a renamed or "
                f"deleted spec directory). The obligation is outside this run's "
                f"scope, so it can neither reconcile nor be declined from here. "
                f"To resolve it, restore the original path; otherwise, {route}",
                warn_only=True,
            )

    # Set 8 SI8: one PASS line per in-scope not-significant close record,
    # emitted before the nothing-pending return (the usual state after a close).
    for doc_rel, record in read_not_significant_closes(
        marker, path_prefix, project_root=root
    ):
        result.add("pending-review", True, format_close_pass_detail(doc_rel, record))

    if not still_pending:
        return result
    for doc_rel, expected_tag in still_pending:
        entry = pending.get(doc_rel, {})
        if _obligation_is_unsatisfiable(project_root, doc_rel, entry):
            restore_hint = (
                f" Restore the anchor so the existing genuine tag reconciles: "
                f"`{restore_cmd}`."
                if restore_cmd
                else ""
            )
            result.add(
                "pending-review",
                False,
                f"{UNSATISFIABLE_OBLIGATION_TOKEN} {_dt(doc_rel)} carries a genuine "
                f"`{_dt(expected_tag)}` tag, but only on a Trajectory pass <= the "
                f"recorded anchor, so the standard reconcile (which clears strictly "
                f"above the anchor) can never satisfy it. It arose either as a fresh "
                f"reversed-order re-approval (a panel pass archived before the "
                f"re-approve) or a legacy re-anchored marker.{restore_hint} "
                f"Content-attested: it clears only because the "
                f"genuine tag is present — no marker-cache editing, no "
                f"`{decline_cmd}` needed.",
            )
        else:
            own_scope = path_prefix if path_prefix not in ("", ".") else "."
            if scope_of_key(doc_rel) != own_scope:
                decline_part = owning_dir_route(
                    root, doc_rel, all_keys, target_rel=path_prefix,
                    running_tier=tier_arg, use="gate-fail",
                )
            else:
                decline_part = f"decline: `{decline_cmd}`"
            result.add(
                "pending-review",
                False,
                f"upstream panel re-review pending for {_dt(doc_rel)}. Expected "
                f"Trajectory Notes tag: `{_dt(expected_tag)}`. Resolve by running the "
                f"panel and stamping that tag per hash-and-cascade.md step 3e (after "
                f"`archive_pass.py {_dt(doc_rel)} --phase <N>`), OR {decline_part}.",
            )
    return result




def _corrupt_marker_result(exc: Exception, decline_cmd: str) -> ValidationResult:
    result = ValidationResult()
    result.add(
        "pending-review",
        False,
        f"`.sdd/pending-review.json` is unreadable/corrupt ({exc}). Cannot "
        f"verify upstream-panel obligations — inspect it, or clear with "
        f"`{decline_cmd}`.",
    )
    return result


# ----- Best-effort .sdd/ cruft cleanup ------------------------------------


def sweep_sdd_cruft(marker_root: Path) -> None:
    """Best-effort cleanup of orphaned .sdd/ cruft.

    Removes *.tmp files (abandoned atomic-write temps from write_pending_review())
    and unlinks pending-review.lock when provably uncontested. A single non-blocking
    LOCK_EX | LOCK_NB acquire on pending-review.lock is the unified gate for BOTH
    operations: a successful acquire proves no write_pending_review() is in flight
    (so every *.tmp is genuinely abandoned and both files are safe to remove);
    BlockingIOError / OSError means a concurrent writer holds the lock, so cleanup
    skips both and leaves them for a later run.

    On platforms without fcntl or msvcrt, runs both cleanup operations
    unconditionally (the lock is already a no-op there; nothing to protect).

    INVARIANT (load-bearing for gate correctness): every caller of
    write_pending_review() MUST hold _marker_lock. Verified for every caller:
    upsert_pending_entry, clear_pending_entries_for_prefix,
    reconcile_pending_review, restore_anchor_for_prefix, partition_decline_clear
    (and so decline_pending_scoped), close_not_significant and
    reopen_not_significant. A future direct caller
    that violates this invariant reopens the concurrent-writer *.tmp race.

    Never raises. Never changes the caller's process exit code. Never touches
    panel-findings/ (findings stay until the loop re-entry clear or a successful
    --approve of their own artifact; see findings_removal.py), scratch/,
    architecture.json or pending-review.json. Never calls mkdir; if .sdd/ is absent,
    returns immediately.

    Args:
        marker_root: The project root that *contains* .sdd/ — pass the first
            element of _resolve_marker_root_and_key(spec_dir, project_root), the
            SAME write-side root the run's marker operations use. NOT the .sdd/
            directory itself; NOT raw args.project_root (which may be None and,
            when a non-ancestor --project-root is supplied, differs from the
            write-side root — using it would sweep the wrong .sdd/).
    """
    try:
        sdd_dir = _marker_path(marker_root).parent          # marker_root/.sdd
        if not sdd_dir.is_dir():
            return
        lock_path = _marker_path(marker_root).with_name("pending-review.lock")

        if _fcntl is None and _msvcrt is None:              # no-lock platform (AD3)
            # Sweep *.tmp BEFORE unlinking lock — reversing this order reopens
            # Risk-1b obligation-drop.
            for tmp in sdd_dir.glob("*.tmp"):
                try:
                    tmp.unlink()
                except OSError:
                    pass
            try:
                lock_path.unlink()
            except OSError:
                pass
            return

        # Locking platform: gate both operations on a single NB exclusive acquire.
        try:
            fh = open(lock_path, "a+")                      # creates file if absent
        except OSError:
            return
        try:
            try:
                if _fcntl is not None:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                else:                                        # _msvcrt is not None
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
            except (BlockingIOError, OSError):
                return                                       # peer holds lock; skip both
            # Acquire succeeded: no write_pending_review() is in flight, so every
            # *.tmp is genuinely abandoned. Sweep *.tmp BEFORE unlinking lock —
            # reversing this order reopens Risk-1b obligation-drop (a peer could
            # re-rendezvous on the freed path and stage a live temp our sweep
            # would then delete).
            for tmp in sdd_dir.glob("*.tmp"):
                try:
                    tmp.unlink()
                except OSError:
                    pass
            try:
                lock_path.unlink()                          # accepted race window (AD2)
            except OSError:
                pass                                        # Windows: unlink-while-open
            try:
                if _fcntl is not None:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
                else:
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        finally:
            fh.close()                                      # fd always released
    except Exception:
        pass                                                # best-effort (R4)
