"""A selector scored on the vote's test set: at the half-phones of the held-out recordings where the vote has a winner
(vote_tally.py --split), is the selector's first choice that unit? Seen contexts (the training clips carry labels
for them, from other recordings) and held-out contexts (no label anywhere) are counted apart; so are the words
next to a phrase break.
  python vote_score.py TEST_KEY.json NAME=PICKS.json [NAME=PICKS.json ...] [--minv 8] [--words PREV,WORD ...]
     PICKS.json: guided_cands.py output for the test clips ({stem: {half-phone: [unit, ...]}})
     --minv: only winners with that many votes      --words: also list those word pairs (winner / each selector's pick)"""
import json
import sys
from pathlib import Path


def main():
    key = json.loads(Path(sys.argv[1]).read_text())
    minv = int(sys.argv[sys.argv.index("--minv") + 1]) if "--minv" in sys.argv else 0
    models = [a.split("=", 1) for a in sys.argv[2:] if "=" in a]
    picks = {name: json.loads(Path(f).read_text()) for name, f in models}
    stems = [s for s in key if all(s in p for p in picks.values())]
    print(f"{len(stems)} of {len(key)} test clips have picks from every selector; winners with {minv}+ votes")
    for name, pk in picks.items():
        n = [[0, 0], [0, 0]]
        for s in stems:
            for slot, (u, unseen, v) in key[s].items():
                if v < minv or slot not in pk[s]:
                    continue
                n[unseen][0] += 1
                n[unseen][1] += pk[s][slot][0] == u
        tot, ok = n[0][0] + n[1][0], n[0][1] + n[1][1]
        print(f"   {name:14s} first choice = the vote's unit: all {100 * ok / max(tot, 1):5.1f}% of {tot};  seen contexts {100 * n[0][1] / max(n[0][0], 1):5.1f}% of {n[0][0]};  "
              f"held-out contexts {100 * n[1][1] / max(n[1][0], 1):5.1f}% of {n[1][0]}")
    if len(models) == 2:
        (a, pa), (b, pb) = picks.items()
        gain = loss = 0
        for s in stems:
            for slot, (u, unseen, v) in key[s].items():
                if v >= minv and slot in pa[s] and slot in pb[s]:
                    gain += pa[s][slot][0] != u and pb[s][slot][0] == u
                    loss += pa[s][slot][0] == u and pb[s][slot][0] != u
        print(f"   {b} against {a}: right where {a} was wrong {gain}, wrong where {a} was right {loss}")


if __name__ == "__main__":
    main()
