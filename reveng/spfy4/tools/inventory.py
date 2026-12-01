"""What can this voice actually SAY? — contiguity search over the whole VIN.

WHY THIS EXISTS
---------------
"Does the voice contain the word X as one recorded stretch?" was only ever
answerable by reading the candidate POOLS of a render, which answers something
narrower (what the preselect surfaced for one slot of one sentence) and says
nothing at all about a word nobody rendered. This reads the unit table itself,
via `spfy_dump_voice --index`, so the question becomes a substring search over
every recording in the voice.

It reports the thing that actually governs how a word comes out:

    "the voice can say `radar` in at best N contiguous pieces"

A piece boundary is a join. A join inside a diphthong is what a listener
reports as "it says it like two words". So the piece count is not a curiosity;
it is the mechanism.

WHAT A UNIT IS, MEASURED RATHER THAN ASSUMED
--------------------------------------------
`/home/wags/ctmp/index_check.py` on Tom, 169 579 units:

  * `local_pos` never decreases within a recording -> uid order IS time order.
  * a phone occupies a RUN of consecutive units: 79 153 runs of length 2,
    8 812 of length 1, 237 of 3, 427 of 4. So it is NOT a clean
    two-half-phones-per-phone table, and 3 263 of 6 849 recordings hold an
    odd number of units.
  * ⚠ neither the uid parity nor the `is_first_half` byte survives as a
    "which half" flag: in recording 2160 the pairs begin on an ODD uid while
    at uid 0 they begin even, and `is_first_half` reads 0 for BOTH members of
    several pairs.

So this file uses neither. It collapses each maximal run of one phone name
into one phone and matches query phones against runs. One consequence, stated
because it is a real limit: a query containing the SAME phone twice in a row
can never match, since two adjacent runs of one phone are by definition one
run. `find_seq` refuses such a query rather than returning a silent zero.

USAGE
-----
    python inventory.py word radar
    python inventory.py word radar --sentence "This is a radar indicated threat."
    python inventory.py seq r ey d aa r --voice jill
    python inventory.py ngram ey d aa
    python inventory.py compare radar --voices tom jill aicraig
"""
import argparse
import collections
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent.parent.parent
DUMP = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_dump_voice")
FE_EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_fe_text2tagged.exe")
CACHE = TOOLS.parent / "data" / "inventory"

# Every shipped voice, by the VIN's directory. The clones are listed because
# their VINs are byte-identical to tom.vin -- which makes them a control for
# "is a coverage difference really an inventory difference" -- but their VDB
# audio is synthetic and is NOT evidence about SpeechWorks.
VOICES = {
    "tom": REPO / "en-US" / "tom" / "tom.vin",
    "jill": REPO / "en-US" / "jill" / "jill.vin",
    "aicraig": REPO / "en-US" / "aicraig" / "aicraig.vin",
    "aimara": REPO / "en-US" / "aimara" / "aimara.vin",
    "aimara2": REPO / "en-US" / "aimara2" / "aimara2.vin",
    "javier": REPO / "es-MX" / "javier" / "javier.vin",
    "paulina": REPO / "es-MX" / "paulina" / "paulina.vin",
    "felix": REPO / "fr-CA" / "felix" / "felix.vin",
}


# ----------------------------------------------------------------- index ----
def index_path(voice):
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE / f"{voice}.index.tsv"


def build_index(voice, force=False):
    """-> path to the TSV, generating it if absent. One dump per voice."""
    vin = VOICES.get(voice)
    if vin is None:
        raise SystemExit(f"unknown voice {voice!r}; known: "
                         f"{', '.join(sorted(VOICES))}")
    if not vin.exists():
        raise SystemExit(f"{vin} does not exist")
    p = index_path(voice)
    if p.exists() and not force:
        return p
    r = subprocess.run([str(DUMP), "--index", str(vin)],
                       capture_output=True, text=True, check=False)
    if r.returncode != 0 or not r.stdout:
        raise SystemExit(f"spfy_dump_voice --index failed:\n{r.stderr[-800:]}")
    p.write_text(r.stdout, encoding="utf-8")
    return p


def load_runs(voice, force=False):
    """-> (runs, n_units, n_recordings).

    runs[k] = (file_idx, phone, uid0, uid1, pos_ms, dur_ms), in table order.
    A run is one maximal stretch of the same phone inside one recording; runs
    that are adjacent in this list AND share a file_idx are adjacent in time,
    which is what makes the contiguity search a plain scan.
    """
    rows = []
    with open(build_index(voice, force), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            rows.append((int(f[0]), int(f[1]), int(f[2]), int(f[3]), f[4]))
    runs = []
    i = 0
    while i < len(rows):
        j = i
        while (j + 1 < len(rows) and rows[j + 1][4] == rows[i][4]
               and rows[j + 1][1] == rows[i][1]):
            j += 1
        dur = sum(rows[k][3] for k in range(i, j + 1))
        runs.append((rows[i][1], rows[i][4], rows[i][0], rows[j][0],
                     rows[i][2], dur))
        i = j + 1
    return runs, len(rows), len({r[0] for r in runs})


# ---------------------------------------------------------------- search ----
def _starts_by_phone(runs):
    d = collections.defaultdict(list)
    for k, r in enumerate(runs):
        d[r[1]].append(k)
    return d


def match_len(runs, k, phones):
    """How many of `phones` match consecutively starting at run k."""
    n = 0
    while (n < len(phones) and k + n < len(runs)
           and runs[k + n][1] == phones[n]
           and runs[k + n][0] == runs[k][0]):          # same recording
        n += 1
    return n


def find_seq(runs, phones, starts=None):
    """-> (full_matches, longest_from) for the phone sequence.

    full_matches: [(file_idx, uid0, uid1, pos_ms, dur_ms)] where the WHOLE
    sequence is one contiguous stretch of one recording.
    longest_from[i]: the longest contiguous run of phones[i:] anywhere.
    """
    for a, b in zip(phones, phones[1:]):
        if a == b:
            raise SystemExit(
                f"query has {a!r} twice in a row. Adjacent runs of one phone "
                f"are one run by construction, so this can never match and a "
                f"zero here would be an artefact, not a result.")
    starts = starts or _starts_by_phone(runs)
    full, longest = [], [0] * len(phones)
    for i in range(len(phones)):
        best = 0
        for k in starts.get(phones[i], ()):
            n = match_len(runs, k, phones[i:])
            if n > best:
                best = n
            if i == 0 and n == len(phones):
                last = runs[k + n - 1]
                full.append((runs[k][0], runs[k][2], last[3], runs[k][4],
                             sum(runs[k + m][5] for m in range(n))))
        longest[i] = best
    return full, longest


def min_pieces(runs, phones, starts=None):
    """-> (n_pieces, [(i, j, n_sources)]) — the fewest contiguous stretches the
    voice can build the sequence from, and where the seams fall.

    This is the number that governs how the word comes out. `n_sources` is how
    many distinct recordings can supply that piece: a piece with one source is
    a piece the cost function has no choice about.
    """
    starts = starts or _starts_by_phone(runs)
    K = len(phones)
    reach = [0] * K
    for i in range(K):
        for k in starts.get(phones[i], ()):
            n = match_len(runs, k, phones[i:])
            if n > reach[i]:
                reach[i] = n
    if any(r == 0 for r in reach):
        missing = [phones[i] for i, r in enumerate(reach) if r == 0]
        return None, missing
    INF = float("inf")
    cost = [INF] * (K + 1)
    nxt = [None] * (K + 1)
    cost[K] = 0
    for i in range(K - 1, -1, -1):
        for L in range(reach[i], 0, -1):
            if cost[i + L] + 1 < cost[i]:
                cost[i] = cost[i + L] + 1
                nxt[i] = i + L
    cut, i = [], 0
    while i < K:
        j = nxt[i]
        n_src = sum(1 for k in starts.get(phones[i], ())
                    if match_len(runs, k, phones[i:j]) == j - i)
        cut.append((i, j, n_src))
        i = j
    return int(cost[0]), cut


def count_ngram(runs, phones, starts=None):
    starts = starts or _starts_by_phone(runs)
    return sum(1 for k in starts.get(phones[0], ())
               if match_len(runs, k, phones) == len(phones))


# ------------------------------------------------------------------- FE ----
def word_phones(word, sentence=None):
    """-> (phones, tagged_body).

    With `--sentence`, the phones come from the ENGINE's own tagged dump for
    that sentence, which is the post-reduction form (`ix`, `dx`) and is what
    actually gets selected. Without one, from the standalone FE exe, which
    does NOT run the reduction pass -- the two genuinely differ and the
    difference lands on exactly the phones a pronunciation question turns on.
    """
    if sentence:
        from ab_view import render, tagged_words                 # noqa: E402
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            _m, err = render(sentence, Path(td) / "x.wav",
                             env_extra={"SPFY_ETAGS_DUMP": "1"},
                             word_events=False)
        for w, _pos, _lv, body in tagged_words(err):
            if w.lower() == word.lower():
                return [t for t in body.split() if not t.startswith(".")], body
        raise SystemExit(f"{word!r} is not a word of {sentence!r}")
    r = subprocess.run([str(FE_EXE), "--pipe"], input=word + "\n",
                       capture_output=True, text=True, check=False)
    import re
    m = re.search(r"<" + re.escape(word.lower()) + r"\(\d+,\d+\)[^\[]*\[(.*?)\]",
                  r.stdout)
    if not m:
        raise SystemExit(f"the FE returned no pronunciation for {word!r}")
    body = " ".join(re.sub(r"\(p\d+\)", "", m.group(1)).split())
    return [t for t in body.split() if not t.startswith(".")], body


# ------------------------------------------------------------------ cli ----
def report(voice, phones, body, args):
    runs, n_units, n_rec = load_runs(voice, args.force)
    starts = _starts_by_phone(runs)
    print(f"\n=== {voice}: {n_units} units, {len(runs)} phone runs, "
          f"{n_rec} recordings")
    print(f"    query: {' '.join(phones)}"
          + (f"      (FE: {body})" if body else ""))

    full, longest = find_seq(runs, phones, starts)
    print(f"\n  contiguous instances of the WHOLE sequence: {len(full)}")
    if full:
        print("    ⚠ PHONE-sequence matches, not word matches — the context "
              "line is what tells you which word it came from. On Tom, "
              "`r ey dx er` hits are the tail of GREATER and `r ey d` hits "
              "are TRADE / BELGRADE / RAID; on Jill, `r ey d aa r` really is "
              "the word, in `is radar indicated`.")
    idx = {r[2]: k for k, r in enumerate(runs)}          # uid0 -> run index
    for f in full[:args.top]:
        print(f"    file {f[0]:5d}  uid {f[1]}..{f[2]}  at {f[3]} ms  "
              f"{f[4]} ms long")
        # The neighbours make a match READABLE: a hit surrounded by
        # `d aa p l er | ... | ih n d` is the word in its phrase, not a
        # coincidence of phones spanning a word boundary.
        k = idx.get(f[1])
        if k is not None and args.context:
            c = args.context
            lo = max(0, k - c)
            hi = min(len(runs), k + len(phones) + c)
            left = [runs[m][1] for m in range(lo, k)
                    if runs[m][0] == f[0]]
            right = [runs[m][1] for m in range(k + len(phones), hi)
                     if runs[m][0] == f[0]]
            print(f"      …{' '.join(left)} [ {' '.join(phones)} ] "
                  f"{' '.join(right)}…")
    if not full:
        print("    (none — the voice has never recorded this in one piece)")

    n, cut = min_pieces(runs, phones, starts)
    if n is None:
        print(f"\n  CANNOT BE BUILT AT ALL: no unit for {cut}")
        return
    print(f"\n  fewest contiguous pieces: {n}")
    for i, j, src in cut:
        seam = "" if j == len(phones) else f"   seam after {phones[j - 1]}"
        print(f"    {' '.join(phones[i:j]):24s} {src:5d} source "
              f"recording(s){seam}")
    thin = [c for c in cut if c[2] <= 2]
    if thin:
        print(f"    ⚠ {len(thin)} piece(s) come from <=2 recordings — the "
              f"selector has essentially no choice there")

    print("\n  longest contiguous stretch starting at each phone:")
    print("    " + "  ".join(f"{p}:{longest[i]}" for i, p in enumerate(phones)))
    for k in (2, 3):
        if len(phones) >= k:
            grams = [(tuple(phones[i:i + k]),
                      count_ngram(runs, phones[i:i + k], starts))
                     for i in range(len(phones) - k + 1)]
            print(f"  {k}-gram counts: "
                  + "  ".join(f"{'-'.join(g)}:{c}" for g, c in grams))


def cmd_word(args):
    phones, body = word_phones(args.word, args.sentence)
    for v in args.voices:
        report(v, phones, body, args)
    return 0


def cmd_seq(args):
    for v in args.voices:
        report(v, args.phones, "", args)
    return 0


def cmd_ngram(args):
    for v in args.voices:
        runs, _n, _r = load_runs(v, args.force)
        c = count_ngram(runs, args.phones)
        print(f"{v:9s} {'-'.join(args.phones)}: {c} contiguous occurrence(s)")
    return 0


def cmd_stats(args):
    for v in args.voices:
        runs, n_units, n_rec = load_runs(v, args.force)
        ph = collections.Counter(r[1] for r in runs)
        print(f"\n=== {v}: {n_units} units, {len(runs)} runs, "
              f"{n_rec} recordings")
        print("  rarest phones: " + ", ".join(
            f"{p}:{c}" for p, c in ph.most_common()[:-16:-1]))
        print("  commonest:     " + ", ".join(
            f"{p}:{c}" for p, c in ph.most_common(10)))
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    # The shared options hang off each SUBCOMMAND, not off the top level:
    # `--voices` takes nargs="+", so as a global it swallowed the subcommand
    # name and every invocation died on "the following arguments are
    # required: cmd". Options go after the subcommand.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--voices", nargs="+", default=["tom"])
    common.add_argument("--force", action="store_true",
                        help="rebuild the cached index")
    common.add_argument("--top", type=int, default=10)
    common.add_argument("--context", type=int, default=6,
                        help="phones of surrounding context per match — this "
                             "is what identifies the WORD a match came from")

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("word", parents=[common],
                       help="look a word up through the FE")
    w.add_argument("word")
    w.add_argument("--sentence", help="take the phones from the engine's own "
                                      "tagged dump for THIS sentence "
                                      "(post-reduction) instead of the FE exe")
    w.set_defaults(fn=cmd_word)

    s = sub.add_parser("seq", parents=[common],
                       help="an explicit phone sequence")
    s.add_argument("phones", nargs="+")
    s.set_defaults(fn=cmd_seq)

    g = sub.add_parser("ngram", parents=[common],
                       help="count contiguous occurrences")
    g.add_argument("phones", nargs="+")
    g.set_defaults(fn=cmd_ngram)

    t = sub.add_parser("stats", parents=[common],
                       help="phone inventory census")
    t.set_defaults(fn=cmd_stats)

    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
