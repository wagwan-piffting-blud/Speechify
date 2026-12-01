#!/usr/bin/env python3
"""Bulk phonemisation through the ENGINE'S OWN front end.

Every coverage number in this directory is read off `spfy_fe_text2tagged.exe`
rather than off CMUdict, and the difference is not cosmetic. CMUdict says
"the" is DH AH0; the FE says `dh ax`. It says "issued" is IH1 SH UW0 D; the FE
says `ih sh uw dx`. The VIN is indexed by the FE's inventory -- ax, ix, dx, el,
en are real phones there and absent from CMUdict -- so a coverage figure taken
from CMUdict measures a phone set the voice does not use.

The second reason matters more for THIS corpus: Donna's recordings are
Speechify output, not a human at a microphone. Her audio contains exactly the
phones this FE emits for her text. Phonemising her transcripts here is
therefore not an approximation of her inventory, it IS her inventory, modulo
the CRS text layer.

    --pipe reads one line per input and answers with a tagged block. The
    process is stateless between lines, so sharding across cores is safe.
"""
import os
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))

from paths import BUILD  # noqa: E402

# ⛔ NO LONGER BUILT. A default FE with no voice loaded, it disagreed with the
# engine on 48.7% of words -- `mph` came out as letters where spfy_synth says
# "miles per hour". Any path that reaches this now fails with a message saying
# what to use instead, rather than a bare "missing FE".
FE_EXE = BUILD / "src" / "cli" / "spfy_fe_text2tagged.exe"
_FE_GONE = ("spfy_fe_text2tagged was REMOVED: a voiceless default FE that "
            "disagrees with the engine on 48.7% of words. Pass vcf= to use "
            "the voice's own front end (spfy_synth), or call "
            "vb_fesrc.tagged_bodies() directly.")

# The `X(pNNN)` shape is the FE's general symbol form, NOT a phone marker.
# Word-class symbols wear it too -- `name`, `foreign` and seven language-origin
# tags are in fe_symbol_table.json and reached the phone stream on the first
# run here, inventing nine phones that no VIN can hold. The inventory below is
# the authority, straight from `spfy_dump_voice --phones <vin>`: 46 phones,
# hp_class = id*2 + half. Anything outside it is not a unit and not a phone.
PHONES = frozenset("""
    aa ae ah ao aw ax ay b ch d dh dx eh el en er ey f g hh ih ix iy jh k l m
    n ng ow oy p pau r s sh t th uh uw v w xx y z zh
""".split())

# pau is silence; xx is the FE's "no phone here" slot. Neither is a speech
# sound, and both must break adjacency or they fabricate diphones.
NON_SPEECH = frozenset(("pau", "xx"))

_SYMBOL = re.compile(r"^([a-z]+)\(p[^)]*\)$")
_DELIM = re.compile(r"^--- (.*) ---$")
_TAGGED = re.compile(r"tagged output \(\d+ bytes\):(.*)$", re.S)

# ---------------------------------------------------------------------------
# ⚠ WHICH FRONT END. There are two and they are different programs.
#
#   spfy_fe_text2tagged    a default FE, no voice involved
#   spfy_fe_host_dump      loads the FE image the VOICE'S VCF names -- which
#                          is what spfy_synth does, so it is the one that
#                          describes audio we actually rendered
#
# Measured on 1,200 random headwords: they disagree on **48.7%** of words.
# The commonest substitutions are ax->ih (193) and t->dx (63, the flap), plus
# 120 words where even the phone COUNT differs. Any coverage figure or
# alignment dictionary built on text2tagged describes a phone stream the
# renders do not contain, so pass `vcf=` and take the slower path.
#
# Neither is byte-identical to spfy_synth, which runs a further refinement;
# host_dump is much closer, not exact.
# ---------------------------------------------------------------------------
HOST_EXE = BUILD / "src" / "cli" / "spfy_fe_host_dump.exe"

BREAK = None            # phrase boundary marker inside a phone sequence


def parse_block(body, keep_pau=False):
    """Tagged text -> phone list, with None wherever adjacency is broken.

    `keep_pau=True` returns `pau` as an ordinary phone instead of a break.
    A VOICE BUILD needs that: `pau` is hp_class 64/65 and the inventory must
    contain silence units or the engine has nothing to select for a pause.
    Coverage measurement wants the opposite, since a pause is not a diphone.
    """
    out = []
    for tok in body.split():
        m = _SYMBOL.match(tok)
        if not m:
            continue
        ph = m.group(1)
        if ph not in PHONES:
            continue
        if ph in NON_SPEECH:
            if keep_pau and ph == "pau":
                out.append(ph)
            elif out and out[-1] is not BREAK:
                out.append(BREAK)
        else:
            out.append(ph)
    while out and out[-1] is BREAK:
        out.pop()
    return out


def _run_shard(lines):
    """Feed one FE process a batch of lines; return phone lists in order."""
    # A newline inside an input would desynchronise the reply stream, so the
    # caller's line discipline is enforced here rather than trusted.
    payload = "".join(l.replace("\n", " ").replace("\r", " ") + "\n"
                      for l in lines)
    r = subprocess.run([str(FE_EXE), "--pipe"], input=payload,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    blocks, cur = [], None
    for line in r.stdout.splitlines():
        if _DELIM.match(line):
            if cur is not None:
                blocks.append(cur)
            cur = []
        elif cur is not None:
            cur.append(line)
    if cur is not None:
        blocks.append(cur)

    got = [parse_block(" ".join(b)) for b in blocks]
    # A short reply means the FE dropped an input; padding keeps the caller's
    # index alignment honest instead of silently shifting every later result.
    while len(got) < len(lines):
        got.append([])
    return got[:len(lines)]


SYNTH_EXE = BUILD / "src" / "cli" / "spfy_synth.exe"


def synth_bodies(lines, voice_dir, voice, workers=None):
    """Tagged lines from SYNTHESIS itself -- the reduction pass included.

    The audio is a by-product and is thrown away. This is the only exact
    source: host_dump gets the word class and the syllables right but not the
    reductions (`ax`->`ix`, `ax l`->`el`, `t`->`dx`), and those ARE different
    phones in the VIN.
    """
    import tempfile
    vin = voice_dir / f"{voice}.vin"
    vdb = voice_dir / f"{voice}8.vdb"
    vcf = voice_dir / f"{voice}.vcf"
    scratch = Path(tempfile.mkdtemp(prefix="vb_synthfe_"))
    workers = workers or min(24, (os.cpu_count() or 4))

    def one(idx_text):
        i, text = idx_text
        tmp = scratch / f"{i % 512}.wav"
        r = subprocess.run([str(SYNTH_EXE), str(vin), str(vdb), str(vcf),
                            text, str(tmp)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        m = _TAGGED.search(r.stderr + "\n" + r.stdout)
        return m.group(1) if m else ""

    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(one, enumerate(lines)))


def _host_body(vcf, text):
    """⛔ REMOVED. host_dump is no longer built -- see host_bodies()."""
    if not HOST_EXE.is_file():
        raise SystemExit(
            "spfy_fe_host_dump was REMOVED: right words, WRONG phones (the "
            "synth applies a reduction pass ax->ix, t->dx that it does not). "
            "Use host_bodies(), which now runs spfy_synth.")
    r = subprocess.run([str(HOST_EXE), str(vcf), text],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=180)
    m = _TAGGED.search(r.stdout + "\n" + r.stderr)
    return m.group(1) if m else ""


def host_bodies(lines, vcf, workers=None):
    """Tagged lines for the VOICE's front end, from spfy_synth.

    ⛔ WAS spfy_fe_host_dump, WHICH IS NO LONGER BUILT. It got the word
    sequence right -- 0 of 40,556 corpus words differed from the synth, `mph`
    included -- but not the phones: the synth applies a reduction pass it does
    not (ax->ix, ih->ix, `ax l`->el, t->dx), so a unit labelled from it carries
    a phone the audio does not have. Mixing the two put the phone stream and
    the captured sp slots on different indices once already (ctx cross-check
    42.18% against 99.70%).

    ⚠ The voice files are derived from the VCF's own path -- `<dir>/<name>.vin`
    and `<dir>/<name>8.vdb`, the layout every voice in this tree uses -- so
    callers that only ever had a VCF keep working unchanged.
    """
    from pathlib import Path
    vcf = Path(vcf)
    name = vcf.stem
    vin, vdb = vcf.with_name(f"{name}.vin"), vcf.with_name(f"{name}8.vdb")
    for p in (vin, vdb):
        if not p.is_file():
            raise SystemExit(
                f"host_bodies now runs spfy_synth and needs {p}. "
                f"spfy_fe_host_dump was removed: it disagrees with the "
                f"engine on phones.")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from vb_fesrc import tagged_bodies
    return tagged_bodies(lines, vin, vdb, vcf, workers)


def phonemize(lines, workers=None, chunk=500, vcf=None):
    """Phonemise many lines. Returns one phone list per input line.

    Pass `vcf` for the front end the VOICE loads. Without it this is the
    default FE, which disagrees with the renders about half the time -- see
    the block above before using the fast path for anything measured.
    """
    lines = list(lines)
    if not lines:
        return []
    if vcf is not None:
        return [parse_block(b) for b in host_bodies(lines, vcf, workers)]
    if not FE_EXE.is_file():
        raise SystemExit(_FE_GONE)
    workers = workers or min(24, (os.cpu_count() or 4))
    shards = [lines[i:i + chunk] for i in range(0, len(lines), chunk)]
    if len(shards) == 1:
        return _run_shard(shards[0])
    out = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_run_shard, shards):
            out.extend(res)
    return out


# ⚠ THE OFFSET PAIR MAY BE EMPTY. The synth writes `<sunday () noun,2 [...]`
# beside `<cloudy (?d,6) adj,1 [...]`, and a pattern that demands digits drops
# every word of the first kind SILENTLY. That is not cosmetic: these words fed
# the .lab files handed to MFA, so the aligner was told the audio contained
# fewer words than it does, stretched its segments across the missing ones, and
# every unit cut from those recordings carried a label describing different
# audio. 55% of the built recordings were affected.
_OFFPAIR = r"\(\s*(?:(?:\?d|\d+)\s*,\s*\d+)?\s*\)"
_WORD = re.compile(r"<([^(<>\s]+)\s*" + _OFFPAIR)


def parse_words(body):
    """The word tokens the FE decided to SPEAK, in order.

    This is not the input text. `30s` leaves the FE as `thirty` + `s`, `10` as
    `ten`, and `mph` is spoken letter by letter. Labelling a render with its
    input text therefore labels it with words the audio does not contain --
    which is the same error as trusting a transcript, arrived at from the
    other direction.
    """
    return _WORD.findall(body)


# Both FEs use the same word block, but host_dump puts a space before the
# offset pair and writes `?d` where text2tagged writes a number:
#   text2tagged   <say(0,3) verb,1 [ .1,H* s(p100) ey(p100) ]>
#   host_dump     <say (?d,3) verb,0 [.1 s(p100) ey(p100) ] >
# ⚠ Do NOT split on whitespace here. The synth writes `<zone (?d,4)` with a
# space inside the word token and `[.1,H*` with the bracket glued to the first
# syllable marker, so a naive split loses every word and the first syllable of
# each. Scan in positional order instead.
_SPAN_TOK = re.compile(
    r"<(?P<w>[^(<>\s]+)\s*" + _OFFPAIR +            # word start (pair may be ())
    r"|(?P<wend>\]\s*>)"                            # word end
    r"|(?P<syl>\.\d)"                               # syllable head
    r"|(?P<ph>[a-z]+)\(p[^)]*\)"                    # phone
)


def parse_spans(body):
    """(words, syls) as [(text, first_phone_idx, last_phone_idx)].

    Phone indices count EVERY phone the FE emits, `pau` included, so they line
    up with the unit table built from the same sequence. `ckls` needs exactly
    this: span_start is the L unit of a token's first phone and span_end the R
    unit of its last.

    Syllable keys are the token's phones joined with '_' -- Tom's `_SYL_`
    stream carries `d_ey`, `m_aa_r`, `n_y_uw`.
    """
    words, syls = [], []
    idx = 0
    w_text, w_start = None, None
    s_start, s_phones = None, []

    def close_syl(end):
        if s_start is not None and s_phones:
            syls.append(("_".join(s_phones), s_start, end))

    for m in _SPAN_TOK.finditer(body):
        if m.group("w") is not None:
            w_text, w_start = m.group("w"), None
            continue
        if m.group("syl") is not None:
            close_syl(idx - 1)
            s_start, s_phones = idx, []
            continue
        if m.group("wend") is not None:
            close_syl(idx - 1)
            if w_text is not None and w_start is not None:
                words.append((w_text, w_start, idx - 1))
            w_text, w_start, s_start, s_phones = None, None, None, []
            continue
        ph = m.group("ph")
        if ph not in PHONES:
            continue
        if ph in NON_SPEECH:
            idx += 1          # pau occupies a phone slot in the unit table
            continue
        if w_text is not None and w_start is None:
            w_start = idx
        if s_start is not None:
            s_phones.append(ph)
        idx += 1
    return words, syls


_WORDBLK = re.compile(r"<(\S+?)\s*" + _OFFPAIR + r"\s+[^\[]*\[(.*?)\]\s*>",
                      re.S)
_SYL = re.compile(r"^\.(\d)")


def parse_word_prons(body):
    """[(word, [(stress, phone), ...]), ...] exactly as the FE pronounced it.

    Stress comes from the syllable head the FE prints before each syllable
    (`.1,H*`, `.0;L-L%`, `.2`), so a pronunciation carries the stress pattern
    this utterance actually used rather than a dictionary's citation form.
    """
    out = []
    for word, inner in _WORDBLK.findall(body):
        stress, phones = "0", []
        for tok in inner.split():
            m = _SYL.match(tok)
            if m:
                stress = m.group(1)
                continue
            m = _SYMBOL.match(tok)
            if not m:
                continue
            ph = m.group(1)
            if ph in PHONES and ph not in NON_SPEECH:
                phones.append((stress, ph))
        if phones:
            out.append((word, phones))
    return out


def _run_shard_prons(lines):
    payload = "".join(l.replace("\n", " ").replace("\r", " ") + "\n"
                      for l in lines)
    r = subprocess.run([str(FE_EXE), "--pipe"], input=payload,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    blocks, cur = [], None
    for line in r.stdout.splitlines():
        if _DELIM.match(line):
            if cur is not None:
                blocks.append(cur)
            cur = []
        elif cur is not None:
            cur.append(line)
    if cur is not None:
        blocks.append(cur)
    got = [parse_word_prons(" ".join(b)) for b in blocks]
    while len(got) < len(lines):
        got.append([])
    return got[:len(lines)]


def word_prons(lines, workers=None, chunk=500, vcf=None):
    """Per line, the FE's word-by-word pronunciation with stress."""
    lines = list(lines)
    if not lines:
        return []
    if vcf is not None:
        return [parse_word_prons(b) for b in host_bodies(lines, vcf, workers)]
    workers = workers or min(24, (os.cpu_count() or 4))
    shards = [lines[i:i + chunk] for i in range(0, len(lines), chunk)]
    if len(shards) == 1:
        return _run_shard_prons(shards[0])
    out = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_run_shard_prons, shards):
            out.extend(res)
    return out


def _run_shard_words(lines):
    payload = "".join(l.replace("\n", " ").replace("\r", " ") + "\n"
                      for l in lines)
    r = subprocess.run([str(FE_EXE), "--pipe"], input=payload,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    blocks, cur = [], None
    for line in r.stdout.splitlines():
        if _DELIM.match(line):
            if cur is not None:
                blocks.append(cur)
            cur = []
        elif cur is not None:
            cur.append(line)
    if cur is not None:
        blocks.append(cur)
    got = [parse_words(" ".join(b)) for b in blocks]
    while len(got) < len(lines):
        got.append([])
    return got[:len(lines)]


def spoken_words(lines, workers=None, chunk=500, vcf=None):
    """Per line, the word sequence the engine actually renders."""
    lines = list(lines)
    if not lines:
        return []
    if vcf is not None:
        return [parse_words(b) for b in host_bodies(lines, vcf, workers)]
    workers = workers or min(24, (os.cpu_count() or 4))
    shards = [lines[i:i + chunk] for i in range(0, len(lines), chunk)]
    if len(shards) == 1:
        return _run_shard_words(shards[0])
    out = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(_run_shard_words, shards):
            out.extend(res)
    return out


def diphones(seq):
    """Ordered phone pairs, never spanning a phrase break."""
    return [(a, b) for a, b in zip(seq, seq[1:])
            if a is not BREAK and b is not BREAK]


if __name__ == "__main__":
    demo = ["measure the closure", "xerxes rejoiced", "a boy toy"]
    for text, seq in zip(demo, phonemize(demo)):
        pretty = " ".join("|" if p is BREAK else p for p in seq)
        print(f"{text:24s} {pretty}")
