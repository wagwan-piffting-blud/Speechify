"""Byte-level WAV diff between native and oracle outputs.

  python wav_diff.py NATIVE_DIR ORACLE_DIR [--strict] [--filter REGEX]

Strict mode (M5 acceptance): every WAV must hexdump-identical or this
script exits non-zero. Non-strict mode reports byte mismatch + first
divergent sample index + RMS error so you can localise progress.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import time
from pathlib import Path


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def first_diff_byte(a: bytes, b: bytes) -> int:
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    return n if len(a) != len(b) else -1


def rms_error_s16(a: bytes, b: bytes, data_off: int = 44) -> float:
    """Quick RMS over s16le PCM. Assumes standard 44-byte WAV header."""
    n = min(len(a), len(b))
    if n <= data_off:
        return float("inf")
    sa = struct.unpack(f"<{(n - data_off) // 2}h", a[data_off:data_off + ((n - data_off) // 2) * 2])
    sb = struct.unpack(f"<{(n - data_off) // 2}h", b[data_off:data_off + ((n - data_off) // 2) * 2])
    if not sa:
        return 0.0
    sse = sum((x - y) ** 2 for x, y in zip(sa, sb))
    return (sse / len(sa)) ** 0.5


def per_phrase_record(corpus_id: str, mode: str,
                      native: Path, oracle: Path,
                      uid_match_pct: float | None = None,
                      slot_match_pct: float | None = None,
                      n_slots: int | None = None,
                      stage_first_divergence: str | None = None) -> dict:
    """Build the D-12 per-phrase JSONL record. Phase 6 reads only these fields.

    uid_match_pct / slot_match_pct / n_slots / stage_first_divergence are
    threaded through by an external orchestrator (Phase 6); wav_diff.py
    itself NEVER computes them -- see CONTEXT.md D-12 + RESEARCH.md note.

    The `mode` argument is passed through verbatim (`"text"` or `"spr"`);
    wav_diff.py defaults to `"text"` when invoked from its own per-pair
    loop because it only sees WAV files in directories, not corpus rows.
    A Phase 6 orchestrator that knows the corpus row's mode can override
    by calling `per_phrase_record()` directly with the correct value.
    """
    rec = {
        "id": corpus_id, "mode": mode,
        "byte_exact": None, "first_diff_byte": None, "rms_s16": None,
        "sha256_native": None, "sha256_oracle": None,
        "uid_match_pct": uid_match_pct,
        "slot_match_pct": slot_match_pct,
        "n_slots": n_slots,
        "stage_first_divergence": stage_first_divergence,
        "present_native": native.exists(),
        "present_oracle": oracle.exists(),
    }
    if not (native.exists() and oracle.exists()):
        return rec
    a = native.read_bytes(); b = oracle.read_bytes()
    rec["sha256_native"] = file_sha256(native)
    rec["sha256_oracle"] = file_sha256(oracle)
    if a == b:
        rec["byte_exact"] = True
        return rec
    rec["byte_exact"] = False
    rec["first_diff_byte"] = first_diff_byte(a, b)
    rec["rms_s16"] = rms_error_s16(a, b)
    return rec


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("native", type=Path)
    ap.add_argument("oracle", type=Path)
    ap.add_argument("--strict", action="store_true",
                    help="exit non-zero on any mismatch")
    ap.add_argument("--filter", default=None,
                    help="regex applied to wav stem; only matching files compared")
    ap.add_argument("--emit-jsonl", type=Path, default=None,
                    help="write per-phrase JSONL records (D-12) to PATH; "
                         "preserves stdout output")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    flt = re.compile(args.filter) if args.filter else None

    pairs = []
    for nat in sorted(args.native.glob("*.wav")):
        if flt and not flt.search(nat.stem):
            continue
        ora = args.oracle / nat.name
        pairs.append((nat, ora))

    if not pairs:
        print(f"no WAVs found in {args.native}", file=sys.stderr)
        return 1

    n_ok = n_mismatch = n_missing = 0
    records: list[dict] = []
    for nat, ora in pairs:
        if args.emit_jsonl:
            records.append(per_phrase_record(nat.stem, "text", nat, ora))
        if not ora.exists():
            print(f"  MISSING ORACLE  {nat.name}")
            n_missing += 1
            continue
        a = nat.read_bytes()
        b = ora.read_bytes()
        if a == b:
            print(f"  OK              {nat.name}  ({len(a)} bytes)")
            n_ok += 1
            continue
        idx = first_diff_byte(a, b)
        rms = rms_error_s16(a, b)
        sa, sb = file_sha256(nat), file_sha256(ora)
        print(f"  MISMATCH        {nat.name}")
        print(f"      native={len(a)}B oracle={len(b)}B first_diff_byte={idx}")
        print(f"      rms_s16={rms:.2f}  sha256_native={sa[:16]}.. sha256_oracle={sb[:16]}..")
        n_mismatch += 1

    if args.emit_jsonl:
        args.emit_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with args.emit_jsonl.open("w", encoding="utf-8") as fp:
            for r in records:
                fp.write(json.dumps(r) + "\n")

    total = n_ok + n_mismatch + n_missing
    print(f"\n{n_ok}/{total} byte-exact match. mismatch={n_mismatch}, missing_oracle={n_missing}")
    if args.strict and (n_mismatch or n_missing):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
