"""Re-align a reference's per-word timings onto its CRS-corrected text.

The timings in `<stem>.words.json` were produced by Whisper against the S4
audio and are GOOD -- they mark where each sound actually is. What is wrong is
the TEXT. So this does not re-run ASR (which would risk new errors and would
need the corrected text as a constraint anyway); it maps the existing spans
onto the corrected token sequence.

The two sequences are identical almost everywhere. Where they differ it is
because the corrected text merges tokens:

    ['3', '.04', 'a', '.m.']   ->   ['3:04', 'AM']

For a differing block of N old tokens against M new ones, the block's total
time span is preserved and divided among the M new tokens in proportion to
their character length. That keeps every downstream measurement anchored to
real audio positions rather than to invented ones.

Originals are never modified. Output goes to `<stem>.crs.words.json` and
`<stem>.crs.txt`, so old and new can be compared directly.

    python crs_realign.py             # all references
    python crs_realign.py NWS_Warning # one, with a per-block report
"""
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

import crs_format


def norm_tok(t):
    """Comparison key: strip punctuation and case so only WORDS are matched."""
    return re.sub(r"[^\w]", "", t).lower()


def realign(words, new_text):
    """[{word,start,end}] on the corrected text, reusing the old timings."""
    new_toks = new_text.split()
    old_keys = [norm_tok(w["word"]) for w in words]
    new_keys = [norm_tok(t) for t in new_toks]

    out, blocks = [], []
    sm = SequenceMatcher(a=old_keys, b=new_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                out.append({"word": new_toks[j1 + k],
                            "start": words[i1 + k]["start"],
                            "end": words[i1 + k]["end"]})
            continue
        # Differing block: preserve its total span, split by char length.
        if i2 > i1:
            t0, t1 = words[i1]["start"], words[i2 - 1]["end"]
        elif out:                       # pure insertion: zero-width at cursor
            t0 = t1 = out[-1]["end"]
        else:
            t0 = t1 = words[0]["start"] if words else 0.0
        seg = new_toks[j1:j2]
        blocks.append((tag, [w["word"] for w in words[i1:i2]], seg, t0, t1))
        if not seg:
            continue
        total = sum(max(len(s), 1) for s in seg)
        cur = t0
        for s in seg:
            share = (t1 - t0) * (max(len(s), 1) / total)
            out.append({"word": s, "start": round(cur, 4),
                        "end": round(cur + share, 4)})
            cur += share
        if out:
            out[-1]["end"] = round(t1, 4)
    return out, blocks


def process(stem, verbose=False):
    text, src = crs_format.load_text(stem)
    new_text, applied = crs_format.normalise(text)
    words = json.loads(src.read_text())
    out, blocks = realign(words, new_text)

    Path(src.parent / f"{stem}.crs.words.json").write_text(
        json.dumps(out, indent=1))
    Path(src.parent / f"{stem}.crs.txt").write_text(new_text, encoding="utf-8")

    mono = all(out[i]["end"] <= out[i + 1]["start"] + 1e-6
               for i in range(len(out) - 1))
    span_ok = (abs(out[0]["start"] - words[0]["start"]) < 1e-6
               and abs(out[-1]["end"] - words[-1]["end"]) < 1e-6)
    print(f"{stem:28s} {len(words):4d} -> {len(out):4d} words, "
          f"{len(applied):2d} rule(s), {len(blocks):2d} remapped block(s)  "
          f"[monotonic={'ok' if mono else 'FAIL'} "
          f"span={'ok' if span_ok else 'FAIL'}]")
    if verbose:
        for tag, old, new, t0, t1 in blocks:
            print(f"    {tag:8s} {t0:7.2f}-{t1:6.2f}  {old}  ->  {new}")
    return mono and span_ok


def main():
    if len(sys.argv) > 1:
        ok = process(sys.argv[1], verbose=True)
        return 0 if ok else 1
    stems = sorted({p.stem.replace(".words", "")
                    for d in crs_format.REF_DIRS
                    for p in d.glob("*.words.json")
                    if ".crs" not in p.name})
    print(f"{'reference':28s} words            rules  blocks   checks")
    print("-" * 92)
    allok = all(process(s) for s in stems)
    print("\nWrote <stem>.crs.words.json and <stem>.crs.txt next to each "
          "original. Originals untouched.")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
