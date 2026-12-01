"""Sanity-check the SPFY_UID_DUMP harness before trusting it.

THE QUESTION THAT MATTERS: is the picked UID always one of that slot's
candidates? If not, the two record types cannot simply be joined and
compared -- and there is a real reason it might not be. Word/Syllable slots
are chosen as ANCHORS spanning several half-phones, and the expansion writes
consecutive UIDs ss..se across them. Those UIDs need never have appeared in
each individual half-phone's own PRSL pool.

A harness whose join silently fails on some slots would send the closed-set
test looking for a candidate that was never offered.

    python uid_dump_check.py /home/wags/ctmp/uid_dump.jsonl
"""
import json
import sys
from collections import Counter


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else r"/home/wags/ctmp/uid_dump.jsonl"
    cands, picks = {}, {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        k = (r["phrase"], r["slot"])
        if r["t"] == "cands":
            cands[k] = r["uids"]
        else:
            picks[k] = r["uid"]

    print(f"{len(cands)} cand records, {len(picks)} pick records")
    missing_c = [k for k in picks if k not in cands]
    print(f"picks with no candidate record: {len(missing_c)}")

    inside = outside = forced = 0
    outs = []
    for k, u in picks.items():
        if k not in cands:
            continue
        if u < 0:
            forced += 1
        elif u in cands[k]:
            inside += 1
        else:
            outside += 1
            outs.append((k, u, len(cands[k])))
    tot = inside + outside
    print(f"\npicked UID is in its slot's candidate list: "
          f"{inside}/{tot} ({(inside/tot if tot else 0):.0%})")
    print(f"picked but NOT a candidate: {outside}   unset/forced: {forced}")
    if outs:
        print("\n  These are the anchor-expanded slots: a Word/Syl anchor")
        print("  spans several half-phones and writes consecutive UIDs, so")
        print("  the UID need never have been in that slot's own pool.")
        for (ph, sl), u, n in outs[:8]:
            print(f"    phrase {ph} slot {sl:3d}: picked {u}, "
                  f"pool of {n} does not contain it")
        print("\n  => the closed-set test MUST treat these slots separately;")
        print("     searching that slot's pool for S4's unit would be")
        print("     looking in a set the engine itself did not choose from.")

    sizes = [len(v) for v in cands.values()]
    if sizes:
        sizes.sort()
        print(f"\npool sizes: median {sizes[len(sizes)//2]}, "
              f"min {sizes[0]}, max {sizes[-1]}, "
              f"n=1 (forced) {Counter(sizes)[1]}")
        print(f"  -> chance for a closed-set guess is ~1/{sizes[len(sizes)//2]}"
              f", vs 1/169579 open-set")
    return 0


if __name__ == "__main__":
    sys.exit(main())
