#!/usr/bin/env python3
"""Turn a vendor voice into a supervised phone corpus in its OWN phone set.

⭐ WHY THIS IS THE RIGHT TRAINING DATA. tom and jill are real human speech,
never converted, and their VCFs declare `phoneset = swi_plus_ix` -- the same
inventory our voice is indexed by. Their unit tables carry `local_pos`,
`dur_like` and `phone_center` per half-phone, so we already hold EXACT phone
boundaries on genuine speech in the target phone set. ~272 minutes over two
speakers, one of each sex.

That matters because aligning through `english_us_arpa` is not 1:1: `vb_dict`
maps `dx` onto `T` (colliding with a real `t`, and looking for a 60-90 ms stop
where the audio has a ~20 ms flap) and expands `el`/`en` into `AH0 L` / `AH0 N`
(one engine phone becoming two intervals). 43 of 46 phones map cleanly; those
three do not, and they are common.

Emits an MFA-ready corpus plus the truth to score any aligner against:

    <out>/<speaker>/<utt>.wav      8 kHz PCM, decoded from the VDB's u-law
    <out>/<speaker>/<utt>.lab      the phone sequence, one phone per "word"
    <out>/swi_plus_ix.dict         identity dictionary, 46 entries
    <out>/truth.json              {utt: [[phone, start_s, end_s], ...]}

⭐ PHONE-AS-WORD, DELIBERATELY. Writing the phones into the .lab and giving
MFA an identity dictionary makes word boundaries coincide with phone
boundaries, so `dx`, `el` and `en` stay single segments and nothing has to be
collapsed. The alternative -- one pseudo-word per utterance with a 400-phone
pronunciation -- trains the same acoustics but gives the aligner no boundary
structure to hold onto.

    py vb_vendorcorpus.py --voices tom,jill --out /home/wags/ctmp/swi_corpus
"""
import argparse
import audioop
import json
import os
import struct
import sys
import wave
from collections import defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402
import vb_build1        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BPMS = 8            # u-law bytes per ms at 8 kHz
SR = 8000
CHUNK_SEP = "~"

# The mapping `vb_dict.py` uses to reach english_us_arpa, reproduced here so
# the floor arm is scored through EXACTLY the collapse the current pipeline
# applies. ⚠ `dx` and `t` both land on T, and el/en become two tokens -- those
# three are the whole question.
_V = {"aa": "AA", "ae": "AE", "ah": "AH", "ao": "AO", "aw": "AW", "ay": "AY",
      "eh": "EH", "er": "ER", "ey": "EY", "ih": "IH", "iy": "IY", "ow": "OW",
      "oy": "OY", "uh": "UH", "uw": "UW"}
_C = {"b": "B", "ch": "CH", "d": "D", "dh": "DH", "dx": "T", "f": "F",
      "g": "G", "hh": "HH", "jh": "JH", "k": "K", "l": "L", "m": "M",
      "n": "N", "ng": "NG", "p": "P", "r": "R", "s": "S", "sh": "SH",
      "t": "T", "th": "TH", "v": "V", "w": "W", "y": "Y", "z": "Z",
      "zh": "ZH"}
ARPA = {k: [v + "1"] for k, v in _V.items()}
ARPA.update({k: [v] for k, v in _C.items()})
ARPA.update({"ax": ["AH0"], "ix": ["IH0"],
             "el": ["AH0", "L"], "en": ["AH0", "N"]})

# ⛔ NEVER PUT `pau` OR `xx` IN A LAB. Mapping them to `sil`/`spn` makes them
# WORDS in the dictionary, and those two are reserved: MFA owns silence via its
# own optional-silence mechanism, and a dictionary entry for them makes graph
# compilation exit 5 with nothing but "Compiling graphs for arpa" in the log.
# Leave them out; MFA inserts silence where it belongs, the scorer drops those
# intervals, and `lab_map` remembers which TRUTH phone each lab token was.
NOT_A_WORD = {"pau", "xx"}


def vdir(v):
    if v not in L.VOICES:
        L.VOICES = L.discover()
    return L.VOICES[v]


def load(voice):
    d = vdir(voice)
    vin = V.Riff(V.read_encoded(d / f"{voice}.vin"))
    vdb = V.Riff(V.read_encoded(d / f"{voice}8.vdb"))
    ver, ud = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])

    def u16(nm):
        return (raw[:, off[nm]].astype(np.int64)
                | (raw[:, off[nm] + 1].astype(np.int64) << 8))

    names = {i: nm for nm, i in vb_build1.phone_index(vin.get(b"feat")).items()}
    l2f = P.labl_to_feat(vin)
    f2n = {l: names.get(f, "?") for l, f in l2f.items()} if l2f else names
    phone = np.array([f2n.get(int(x), "?")
                      for x in raw[:, off["phone_center"]]])

    ix = vdb.get(b"indx")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    for _ in range(cnt):
        o = struct.unpack_from("<I", ix, p)[0]
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        ents.append((o, ix[p:p + nl].decode("latin-1", "replace")))
        p += nl
    data = vdb.get(b"data")
    # ⚠⚠ A RECORDING'S SIZE IS THE NEXT ENTRY'S OFFSET MINUS ITS OWN, and the
    # engine bounds every read by it (`rec_n = rec_size / bps`, then
    # `if (off >= rec_n) return`). jill has 6,460 distinct offsets across 7,871
    # entries -- `date_002`..`date_006` all sit at 3744 -- so ~1,400 entries
    # are ZERO LENGTH. Ignoring size and slicing from the offset reads
    # straight through into the neighbours, which is how two different
    # utterances came out byte-identical.
    size = {}
    for i, (o, _nm) in enumerate(ents):
        nxt = ents[i + 1][0] if i + 1 < len(ents) else len(data)
        size[i] = max(0, nxt - o)

    # ⚠⚠ `file_idx` INDEXES `feat.filename`, NOT `indx`. The engine resolves
    # the name and then looks the VDB up BY NAME (spfy_synth.c:461-465). They
    # coincide on jill (7,870/7,870) and NOT on tom (674/8,139), so indexing
    # `indx` directly silently reads another recording on 92% of tom.
    feat = vin.get(b"feat")
    q, fnames = 0, []
    while q < len(feat):
        kl = struct.unpack_from("<H", feat, q)[0]
        q += 2
        key = feat[q:q + kl].decode("latin-1")
        q += kl
        c = struct.unpack_from("<I", feat, q)[0]
        q += 4
        vals = []
        for _ in range(c):
            nl = struct.unpack_from("<H", feat, q)[0]
            q += 2
            vals.append(feat[q:q + nl].decode("latin-1"))
            q += nl + 4
        if key == "filename":
            fnames = vals
    by_name = {}
    for i, (_o, nm) in enumerate(ents):
        by_name.setdefault(nm, i)
    return {"n": n, "fi": u16("file_idx"), "lp": u16("local_pos"),
            "dur": u16("dur_like"), "phone": phone, "ents": ents,
            "size": size, "fnames": fnames, "by_name": by_name,
            "data": data, "bpms": (vdb_bpms(vdb))}


def vdb_bpms(vdb):
    """Bytes per millisecond, from the VDB's own `fmt` chunk -- never assumed.

    `decode_unit_samples` computes `sps = sample_rate/1000` and
    `bps = fmt_tag == 0x0007 ? 1 : 2`, so a 16 kHz PCM16 voice addresses at 32
    bytes/ms where an 8 kHz u-law one uses 8.
    """
    fmt = vdb.get(b"fmt ") or vdb.get(b"fmt")
    if not fmt or len(fmt) < 16:
        return 8
    tag = struct.unpack_from("<H", fmt, 0)[0]
    sr = struct.unpack_from("<I", fmt, 4)[0]
    return max(1, sr // 1000) * (1 if tag == 0x0007 else 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voices", default="tom,jill")
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-phones", type=int, default=4,
                    help="skip recordings shorter than this")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--arpa", action="store_true",
                    help="⭐ ALSO write the ARPA-mapped labs, so the CURRENT "
                         "pipeline can be scored on the SAME audio against the "
                         "SAME truth. Without this arm there is no floor and "
                         "any swi_plus_ix number means nothing. `el`/`en` "
                         "become two tokens; the scorer merges them back by "
                         "position")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    truth = {}
    lab_map = {}
    arpa_map, arpa_toks = {}, set()
    seen_phones = set()
    tot_ms = 0
    n_utt = 0

    for voice in [x.strip() for x in a.voices.split(",") if x.strip()]:
        d = load(voice)
        n = d["n"]
        # ⚠ ONE RECORDING CAN OWN SEVERAL indx ENTRIES (the `~N` chunks the
        # build adds at gaps). Group on the stem so a recording is one
        # utterance, and resolve each unit's absolute ms from ITS OWN entry.
        bpms = d["bpms"]
        by_stem = defaultdict(list)
        n_unres = n_empty = 0
        for u in range(n):
            f = int(d["fi"][u])
            if f >= len(d["fnames"]):
                n_unres += 1
                continue
            ei = d["by_name"].get(d["fnames"][f])
            if ei is None:
                n_unres += 1
                continue
            if d["size"][ei] <= 0:
                n_empty += 1
                continue
            by_stem[d["fnames"][f]].append((int(d["lp"][u]), u, ei))
        print(f"    {voice}: {n_unres:,} units unresolvable, {n_empty:,} in a "
              f"zero-length recording, bytes/ms {bpms}")

        sdir = os.path.join(a.out, voice)
        adir = os.path.join(a.out + "_arpa", voice)
        os.makedirs(sdir, exist_ok=True)
        n_v = 0
        for stem, rows in sorted(by_stem.items()):
            rows.sort()
            # ⚠ A PHONE IS TWO HALF-PHONES. Consecutive units of the same
            # phone_center in one recording are its left and right halves; the
            # phone spans from the first's start to the second's end.
            phones = []
            i = 0
            while i < len(rows):
                ms0, u0, _e = rows[i]
                ph = str(d["phone"][u0])
                j = i
                end = ms0 + int(d["dur"][u0])
                while (j + 1 < len(rows)
                       and str(d["phone"][rows[j + 1][1]]) == ph
                       and j + 1 - i < 2):
                    j += 1
                    end = rows[j][0] + int(d["dur"][rows[j][1]])
                phones.append((ph, ms0, end))
                i = j + 1
            if len(phones) < a.min_phones:
                continue
            ei = rows[0][2]
            b0 = d["ents"][ei][0]
            rec_bytes = d["size"][ei]
            # ⚠ CLAMP TO THE RECORDING, exactly as the engine does. A unit
            # whose local_pos runs past the record decodes to nothing there.
            lo = b0 + phones[0][1] * bpms
            hi = b0 + phones[-1][2] * bpms
            if hi - b0 > rec_bytes:
                continue
            ulaw = d["data"][lo:hi]
            if len(ulaw) < bpms * 20:
                continue
            utt = f"{voice}_{stem}"
            pcm = audioop.ulaw2lin(ulaw, 2)
            with wave.open(os.path.join(sdir, utt + ".wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SR)
                w.writeframes(pcm)
            shift = phones[0][1]
            keep = [k for k, p in enumerate(phones) if p[0] not in NOT_A_WORD]
            if len(keep) < a.min_phones:
                continue
            with open(os.path.join(sdir, utt + ".lab"), "w",
                      encoding="utf-8") as f:
                f.write(" ".join(phones[k][0] for k in keep) + "\n")
            lab_map[utt] = keep
            if a.arpa:
                toks, spans = [], []
                for i, k in enumerate(keep):
                    m = ARPA.get(phones[k][0])
                    if m is None:
                        toks, spans = None, None
                        break
                    spans.append((len(toks), len(toks) + len(m), i))
                    toks.extend(m)
                if toks:
                    os.makedirs(adir, exist_ok=True)
                    with wave.open(os.path.join(adir, utt + ".wav"),
                                   "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(SR)
                        w.writeframes(pcm)
                    with open(os.path.join(adir, utt + ".lab"), "w",
                              encoding="utf-8") as f:
                        f.write(" ".join(toks) + "\n")
                    arpa_map[utt] = spans
                    arpa_toks.update(toks)
            truth[utt] = [[p[0], round((p[1] - shift) / 1000.0, 4),
                           round((p[2] - shift) / 1000.0, 4)] for p in phones]
            seen_phones.update(phones[k][0] for k in keep)
            tot_ms += phones[-1][2] - phones[0][1]
            n_v += 1
            n_utt += 1
            if a.limit and n_v >= a.limit:
                break
        print(f"  {voice}: {n_v:,} utterances")

    dic = os.path.join(a.out, "swi_plus_ix.dict")
    with open(dic, "w", encoding="utf-8") as f:
        for ph in sorted(seen_phones):
            f.write(f"{ph}\t{ph}\n")
    with open(os.path.join(a.out, "truth.json"), "w", encoding="utf-8") as f:
        json.dump(truth, f)
    with open(os.path.join(a.out, "lab_map.json"), "w", encoding="utf-8") as f:
        json.dump(lab_map, f)
    if a.arpa:
        adir = a.out + "_arpa"
        with open(os.path.join(adir, "arpa.dict"), "w", encoding="utf-8") as f:
            for t in sorted(arpa_toks):
                f.write(f"{t}\t{t}\n")
        with open(os.path.join(adir, "arpa_map.json"), "w",
                  encoding="utf-8") as f:
            json.dump(arpa_map, f)
        print(f"  ARPA arm  -> {adir}  ({len(arpa_map):,} utterances, "
              f"{len(arpa_toks)} tokens)")
    print(f"\n  {n_utt:,} utterances, {tot_ms/60000.0:,.1f} min, "
          f"{len(seen_phones)} phones")
    print(f"  dictionary -> {dic}")
    print(f"  truth      -> {os.path.join(a.out, 'truth.json')}")
    print(f"\n  phones: {' '.join(sorted(seen_phones))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
