"""Recover which VOICE-DATABASE RECORDINGS a clean reference was built from.

S4 renders from the same VDB we hold but selects different units (memory:
reference_s4_selects_different_units). Because the reference is cut from
recordings we have, each piece can be located and NAMED -- giving S4's unit
selection as ground truth, instead of inferring it from output statistics.

Method, per word:
  * whisper word alignment on the reference and on our render
  * short probes (~40 ms) so they sit INSIDE a unit. At 150 ms a probe
    straddles WSOLA joins and even our OWN render only scores 0.94, which
    makes the control look like a failure.
  * batched normalised cross-correlation over the whole database (vdb_index)
  * map the match offset through the VDB `indx` to a recording name + offset

On tom16.vdb: reading it as PCM here is correct and is NOT what the "never use
the 16k VDB" rule warns about. That rule concerns the SYNTH path, where the
engine decodes it as u-law and produces garbage. Verified independently --
16 k downsampled by 2 matches the 8 k u-law data at NCC 0.997.

    python recover_s4_units.py <clean_ref.wav> [--ours <render.wav>]
                               [--probes 3] [--dur 0.04] [--min-ncc 0.90]
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

sys.path.insert(0, str(Path(__file__).parent))
import vdb_index as vx                                    # noqa: E402

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
FW = Path(r"/home/wags/.venvs/speechify/bin/python")
_ALIGN_SRC = """import json,sys
from pathlib import Path
from faster_whisper import WhisperModel
m=WhisperModel('medium.en',device='cpu',compute_type='int8')
for w in sys.argv[1:]:
    p=Path(w); segs,_=m.transcribe(str(p),word_timestamps=True,
                                   vad_filter=False,beam_size=5)
    o=[{'word':x.word.strip().strip(',.'),'start':x.start,'end':x.end}
       for s in segs for x in (s.words or [])]
    p.with_suffix('.words.json').write_text(json.dumps(o))
"""


def align(paths):
    todo = [p for p in paths if not p.with_suffix(".words.json").exists()]
    if not todo:
        return
    script = Path(__file__).with_name("_fw_align.py")
    script.write_text(_ALIGN_SRC, encoding="utf-8")
    subprocess.run([str(FW), str(script)] + [str(p) for p in todo],
                   capture_output=True, check=False)


def word_probes(path, sr_t, n_probes, dur):
    """-> [(word, [probe, ...]), ...] highest-energy windows inside each word."""
    words = json.loads(path.with_suffix(".words.json").read_text())
    x, sr = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(1)
    if sr != sr_t:
        g = np.gcd(sr, sr_t)
        x = signal.resample_poly(x, sr_t // g, sr // g)
        sr = sr_t
    n = int(dur * sr)
    out = []
    for w in words:
        a, b = int(w["start"] * sr), int(w["end"] * sr)
        if b - a < n:
            continue
        cand = sorted(((float(np.sum(x[s:s + n] ** 2)), s)
                       for s in range(a, b - n, max(1, n // 3))), reverse=True)
        out.append((w["word"],
                    [x[s:s + n].astype(np.float32) for _, s in cand[:n_probes]]))
    return out


def best_for_words(full, dec, wp, decim=4):
    """One batched search over every probe of every word."""
    flat, owner = [], []
    for i, (_, ps) in enumerate(wp):
        for p in ps:
            flat.append(p)
            owner.append(i)
    if not flat:
        return {}
    best, pos = vx.search(full, dec, flat, decim=decim)
    out = {}
    for i, (word, _) in enumerate(wp):
        m = [k for k, o in enumerate(owner) if o == i]
        if not m:
            continue
        k = max(m, key=lambda t: best[t])
        out[word.lower().strip(".,!?")] = (float(best[k]), int(pos[k]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("reference")
    ap.add_argument("--ours", default=None)
    ap.add_argument("--probes", type=int, default=3)
    ap.add_argument("--dur", type=float, default=0.040)
    ap.add_argument("--min-ncc", type=float, default=0.90,
                    help="rows below this are flagged as low confidence")
    ap.add_argument("--verify", action="store_true",
                    help="run the search self-test first")
    ap.add_argument("--vdb16", action="store_true",
                    help="search tom16.vdb for the reference. OFF by default: "
                         "tom16.vdb is NOT an original, it was built locally "
                         "by upsampling the 8 kHz audio and holds nothing "
                         "above 4 kHz, so a full-band reference correlates "
                         "against it at an artificially depressed NCC. The "
                         "default path downsamples the reference to 8 kHz and "
                         "searches the genuine tom8.vdb, putting both sides on "
                         "the same real material.")
    args = ap.parse_args()

    ref = Path(args.reference)
    ours = Path(args.ours) if args.ours else None
    align([p for p in (ref, ours) if p])

    a8, d8, e8 = vx.load(TOM / "tom8.vdb")
    if args.verify:
        print("search self-test (tom8, the genuine original):")
        if not vx.verify_search(a8, d8, n=2):
            raise SystemExit("search verification FAILED")
        print()

    if args.vdb16:
        a16, d16, e16 = vx.load(TOM / "tom16.vdb")
        ref_db, ref_dec, ref_idx, ref_sr, b_per_ms = a16, d16, e16, 16000, 32.0
    else:
        ref_db, ref_dec, ref_idx, ref_sr, b_per_ms = a8, d8, e8, 8000, 8.0

    r = best_for_words(ref_db, ref_dec,
                       word_probes(ref, ref_sr, args.probes, args.dur))
    o = best_for_words(a8, d8, word_probes(ours, 8000, args.probes,
                                           args.dur)) if ours else {}

    print(f"{'word':13s} {'NCC':>6s}  {'S4 recording':26s} {'+ms':>7s}"
          f"   | {'NCC':>6s}  {'ours recording':26s} {'+ms':>7s}")
    print("-" * 104)
    same = same_rec = diff = 0
    low = 0
    for word, (n1, i1) in r.items():
        # 8 k u-law is 1 byte/sample; the 16 k copy is 2.
        nm1, off1 = vx.locate(ref_idx, i1 * (2 if args.vdb16 else 1))
        ms1 = off1 / b_per_ms
        flag = " ?" if n1 < args.min_ncc else "  "
        low += n1 < args.min_ncc
        row = f"{word:13s} {n1:6.3f}{flag}{nm1[:26]:26s} {ms1:7.0f}"
        if word in o:
            n2, i2 = o[word]
            nm2, off2 = vx.locate(e8, i2)           # 8 k: 1 byte/sample
            ms2 = off2 / 8.0
            row += f"   | {n2:6.3f}  {nm2[:26]:26s} {ms2:7.0f}"
            if nm1 == nm2:
                gap = abs(ms1 - ms2)
                if gap < 60:
                    row += "  SAME UNIT"
                    same += 1
                else:
                    row += f"  same rec +{gap:.0f}ms"
                    same_rec += 1
            else:
                diff += 1
        print(row)

    if o:
        tot = same + same_rec + diff
        print()
        print(f"{same} same unit / {same_rec} same recording elsewhere / "
              f"{diff} different recording, of {tot} words")
    if low:
        print(f"{low} row(s) marked '?' scored below {args.min_ncc:.2f} — the "
              f"best match may not be the true source; weight them lightly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
