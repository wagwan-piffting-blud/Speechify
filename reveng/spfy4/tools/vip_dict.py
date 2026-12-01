"""CLI over the VIP pre-processor dictionary. The implementation lives in
`spfy4m/vip_dict.py` — this file is a front end and holds NO logic of its own.

⚠⚠ WHY THIS FILE IS NOW A WRAPPER, 2026-08-12.

There used to be two independent copies of this module and they gave OPPOSITE
advice. This one said the file was "a MENU an operator picked from, not a
substitution list that ran end to end" and refused wholesale application;
`spfy4m/vip_dict.py` said "WHY THIS IS THE MISSING STAGE" and applied all 505
entries via `crs_input()`. Neither referenced the other, and the spfy4m copy
was the one wired into the VIN tests — so the cautious semantics documented
here were never actually in force where it mattered.

`examples/vip20guide2.pdf`, the VIP v2.0 operations manual, settles it in
favour of the caution: the deployed `opsub.dic` format has no comment syntax,
so a file full of `#` annotations is a worksheet; and there is no per-voice
dictionary, so the `"ok" for donna` notes are audition records rather than
runtime conditions. Details in `spfy4m/vip_dict.py`'s docstring.

A copy drifts silently. There is now one implementation.

WHAT THE DICTIONARY IS GOOD FOR
-------------------------------
    ✅ as EVIDENCE for a specific question -- "what did LOX do about mph"
    🚫 as a wholesale pre-processor over product text

⭐ IT ANSWERS QUESTIONS THE AUDIO WOULD OTHERWISE HAVE TO:
    mph              -> miles-an-hour        (settles the per-office mph form
                                              for LOX, which is 87 of the 114)
    mid 50s          -> \\![.1mIdd.2fIf.0tiz] ("mid fifties")
    '@@@ AM'         -> '@:@@ Ay em'          independently CONFIRMS
                                              crs_format's time_hhmm rule,
                                              which had been inferred from
                                              rendered word counts

    python vip_dict.py --stats
    python vip_dict.py --dupes
    python vip_dict.py --apply <file> [--content] [--spr]
"""
import argparse
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spfy4m.vip_dict import apply, parse, split       # noqa: E402,F401


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--dupes", action="store_true")
    ap.add_argument("--apply", default=None)
    ap.add_argument("--content", action="store_true",
                    help="also apply the 22 rewrites that change WORDS")
    ap.add_argument("--spr", action="store_true",
                    help="also apply \\![SPR] pronunciation values")
    a = ap.parse_args()
    entries = parse()
    safe, amb, exc = split(entries)

    if a.dupes:
        seen = {}
        for e in amb:
            seen.setdefault(e["pat"].lower(), []).append(e["rep"])
        print(f"{len(seen)} keys carry CONFLICTING values -- the menu. None of")
        print("these can be resolved from the file; do not apply one silently.")
        for k, v in seen.items():
            print(f"  {k!r}: {v}")
        print(f"\nVoice-marked (EXCLUDED): {len(exc)}")
        for e in exc:
            print(f"  {e['pat']!r} -> {e['rep']!r}   {{{e['note']}}}")
        return 0

    if a.stats or not a.apply:
        c = collections.Counter(e["kind"] for e in entries)
        print(f"{len(entries)} entries: {dict(c)}")
        print(f"\n  SAFE      (unique key, unmarked)   : {len(safe)}")
        print(f"  AMBIGUOUS (menu, conflicting)      : {len(amb)}"
              f"  across {len({e['pat'].lower() for e in amb})} keys")
        print(f"  EXCLUDED  (voice-marked)           : {len(exc)}")
        print("\n  of SAFE, what apply() uses by default:")
        usable = [e for e in safe
                  if e["kind"] not in ("content", "spr", "pause")]
        print(f"    {len(usable)} entries "
              f"({collections.Counter(e['kind'] for e in usable)})")
        print("\nentries that settle open questions:")
        want = ("mph", "miles an hour", "mid 50s", "mid 80s",
                "@@@ am", "@@@@ am", "@@@ pm")
        for e in safe:
            if e["pat"].lower() in want:
                print(f"  {e['pat']!r:20s} -> {e['rep']!r}   [{e['kind']}]")
        miss = [w for w in want
                if not any(e["pat"].lower() == w for e in safe)]
        if miss:
            print(f"  ⚠ NOT in the safe set (ambiguous or absent): {miss}")
        return 0

    src = Path(a.apply).read_text(encoding="utf-8", errors="replace")
    out, hits = apply(src, safe, content=a.content, spr=a.spr)
    print(out)
    print("\n--- applied ---", file=sys.stderr)
    for pat, rep, n in sorted(hits, key=lambda t: -t[2])[:25]:
        print(f"  {pat!r} -> {rep!r} x{n}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
