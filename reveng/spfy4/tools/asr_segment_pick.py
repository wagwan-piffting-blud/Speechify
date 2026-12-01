"""Use ASR as a RETRIEVAL KEY, not as a transcript.

⚠ Whisper text is NOT admissible for synthesis -- it is wrong in exactly the
places that matter (place names, markup, numerals) and the project has already
paid for that lesson. This tool never feeds ASR text to the engine. It uses the
transcript only to CHOOSE among texts we already hold verbatim from IEM, which
is a far lower bar: the transcript can be sloppy and still point at the right
document.

Two jobs, both blocked on the same instrument:

  1. SEGMENT SELECTION. A ZFP holds up to 20 zone segments and the recording is
     one of them. 175 of the 270 captures recoverable via
     [[reference_crs_filename_suffix_is_zone_not_pil]] have an `AAA`/`AA9`
     suffix that needs a transmitter->zone map we do not have. Picking the
     segment acoustically removes the need for that map entirely.
  2. PAIRING VALIDATION. Stale web audio mispaired 25 of 114 files by 2 days to
     5 years ([[reference_wayback_114_usable_state]]). If the transcript does
     not match the segment, the pair is bad -- a check that is currently done
     by duration alone, which is blind to the carrier phrase.

⭐ WHY WITHIN-PRODUCT IDF. Every segment of one ZFP is a weather forecast for an
adjacent zone, so they share nearly all their vocabulary ("TONIGHT", "PARTLY
CLOUDY"). The discriminating tokens are the zone NAME and the specific numbers.
Weighting by IDF computed ACROSS THE SEGMENTS OF THE SAME PRODUCT scores
exactly that and ignores the boilerplate.

VALIDATION FIRST. This runs against the files whose true segment is already
known from the URL's UGC zone, so rank-1 accuracy is measurable and the 19+
wrong segments per file are a built-in null. An instrument that cannot be shown
to work here is not applied to the unknowns.

    python asr_segment_pick.py --validate --limit 40
"""
import argparse
import collections
import concurrent.futures as cf
import json
import math
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wb_format                                             # noqa: E402
import header_test as ht                                     # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
CACHE_DIR = DATA / "asrcache"
MODEL = "large-v3"

# ⚠ spfy4_fw_venv has ctranslate2 but no CUDA runtime of its own, so the model
# LOADS on cuda and then dies at the first encode with "cublas64_12.dll is not
# found". Borrow the runtime from the system CUDA install and cuDNN 9 from the
# crepe venv's torch. Must run BEFORE faster_whisper is imported.
CUDA_DLL_DIRS = [
    r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v12.9\bin",
    r"C:\tmp\spfy4_crepe_venv\Lib\site-packages\torch\lib",
]


def add_cuda_dlls():
    """Windows only: elsewhere the CUDA libraries resolve through the normal loader path."""
    if os.name != "nt":
        return
    for d in CUDA_DLL_DIRS:
        if os.path.isdir(d):
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")

WORD = re.compile(r"[A-Z0-9]+")
# Spoken boilerplate that carries no zone information at all.
STOP = set("""THE A AN AND OR OF TO IN ON FOR IS ARE WILL BE WITH AT AS BY
THIS THAT IT FROM NOT NEAR AROUND ABOUT THEN THAN""".split())


def norm(s):
    return WORD.findall((s or "").upper())


def asr(path, model):
    """Transcribe once, ever. Content-addressed by the audio's own bytes."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    import hashlib
    h = hashlib.sha1(Path(path).read_bytes()).hexdigest()
    cp = CACHE_DIR / f"{h}.json"
    if cp.exists():
        return json.loads(cp.read_text(encoding="utf-8"))
    segs, _info = model.transcribe(str(path), language="en", beam_size=5,
                                   vad_filter=False)
    out = {"text": " ".join(s.text for s in segs)}
    cp.write_text(json.dumps(out), encoding="utf-8")
    return out


def zone_name_score(transcript, seg):
    """⭐ The CARRIER PHRASE names the zone: "The forecast for <ZONE> follows."
    ([[reference_crs_speaks_zone_name_only]]). That is an almost direct label,
    and it is INDEPENDENT of the forecast body -- which matters because
    adjacent zones in one product often share body text word for word.

    Whisper mangles place names, so this is deliberately a TOKEN-RECALL score
    over the first part of the transcript, not an exact match.
    """
    head = set(norm(transcript[:400])) - STOP
    if not head:
        return 0.0
    best = 0.0
    for nm in wb_format.parse_segment(seg)["names"]:
        toks = set(norm(nm)) - STOP
        if not toks:
            continue
        best = max(best, len(toks & head) / len(toks))
    return best


def score_segments(transcript, segments, zone_weight=0.35):
    """-> [(idx, score)] best first, using IDF over THESE segments only."""
    docs = [set(norm(s)) - STOP for s in segments]
    n = len(docs)
    df = collections.Counter()
    for d in docs:
        for t in d:
            df[t] += 1
    idf = {t: math.log((n + 1) / (c + 0.5)) for t, c in df.items()}
    q = collections.Counter(t for t in norm(transcript) if t not in STOP)
    raw = []
    for i, d in enumerate(docs):
        # Sum IDF of query tokens present in this segment, normalised by the
        # segment's own total IDF mass so long segments do not simply win.
        hit = sum(idf.get(t, 0.0) * min(c, 3) for t, c in q.items() if t in d)
        mass = sum(idf.get(t, 0.0) for t in d) or 1.0
        raw.append(hit / math.sqrt(mass))
    top = max(raw) or 1.0
    out = [(i, raw[i] / top + zone_weight * zone_name_score(transcript, s))
           for i, s in enumerate(segments)]
    out.sort(key=lambda kv: -kv[1])
    return out


def body_text(seg):
    """The spoken body only -- for asking whether a 'wrong' pick would in fact
    have produced the SAME audio. Adjacent zones frequently share it."""
    return " ".join(norm(" ".join(wb_format.parse_segment(seg)["body"])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--zone-weight", type=float, default=0.35,
                    help="0 ablates the carrier-phrase signal, leaving the "
                         "body-IDF score alone")
    a = ap.parse_args()

    c = sqlite3.connect(DATA / "wayback.sqlite")
    orig = dict(c.execute("select digest,original from files"))

    # ---- build the VALIDATION set: true segment known from the URL zone ----
    cases = []
    for r in wb_format.load_114():
        z = ht.zone_of(orig.get(r["digest"]))
        if not z:
            continue
        segs = r["raw"].split("$$")
        true_i = None
        for i, s in enumerate(segs):
            head = "\n".join(s.strip().splitlines()[:4])
            if z in head:
                true_i = i
                break
        if true_i is None or len(segs) < 3:
            continue
        cases.append({"digest": r["digest"], "office": r["office"],
                      "pil": r["pil"], "audio": r["audio"], "zone": z,
                      "segs": segs, "true": true_i})
    if a.limit:
        cases = cases[:a.limit]
    print(f"validation set: {len(cases)} files with a KNOWN true segment")
    print(f"  segments per product: "
          f"{min(len(x['segs']) for x in cases)}-"
          f"{max(len(x['segs']) for x in cases)}  "
          f"(chance rank-1 ~ "
          f"{100/ (sum(len(x['segs']) for x in cases)/len(cases)):.1f}%)\n")

    if a.device == "cuda":
        add_cuda_dlls()
    from faster_whisper import WhisperModel, BatchedInferencePipeline
    print(f"loading {MODEL} on {a.device}")
    wm = WhisperModel(MODEL, device=a.device,
                      compute_type="float16" if a.device == "cuda" else "int8")
    model = BatchedInferencePipeline(model=wm)

    def transcribe(x):
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        import hashlib
        h = hashlib.sha1(Path(x["audio"]).read_bytes()).hexdigest()
        cp = CACHE_DIR / f"{h}.json"
        if cp.exists():
            x["text"] = json.loads(cp.read_text(encoding="utf-8"))["text"]
            return x
        # ⚠ BatchedInferencePipeline REQUIRES vad_filter=True -- it derives its
        # clip timestamps from the VAD. Harmless here: we want content words,
        # not timing, and dropped silence cannot change the token bag.
        segs, _ = model.transcribe(str(x["audio"]), language="en",
                                   batch_size=8, vad_filter=True)
        x["text"] = " ".join(s.text for s in segs)
        cp.write_text(json.dumps({"text": x["text"]}), encoding="utf-8")
        return x

    done = []
    for i, x in enumerate(cases, 1):
        done.append(transcribe(x))
        if i % 10 == 0 or i == len(cases):
            print(f"  asr {i}/{len(cases)}")

    # ---- score, 24 threads (pure CPU, independent per file) --------------
    NW = 24
    print(f"\nscoring on {NW} workers")

    def one(x):
        ranked = score_segments(x["text"], x["segs"], a.zone_weight)
        pos = [i for i, (idx, _s) in enumerate(ranked) if idx == x["true"]][0]
        top = ranked[0][1]
        second = ranked[1][1] if len(ranked) > 1 else 0.0
        # ⭐ A "wrong" pick is HARMLESS if the picked segment's spoken body is
        # identical to the true one -- adjacent zones share forecast text, and
        # the render would be the same. Score that separately from rank.
        same_body = body_text(x["segs"][ranked[0][0]]) == body_text(
            x["segs"][x["true"]])
        return {"office": x["office"], "pil": x["pil"], "zone": x["zone"],
                "n_seg": len(x["segs"]), "rank": pos + 1,
                "margin": (top - second) / (top or 1.0),
                "picked_true": ranked[0][0] == x["true"],
                "same_body": bool(same_body)}

    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        res = list(ex.map(one, done))

    n = len(res)
    r1 = sum(1 for r in res if r["rank"] == 1)
    r3 = sum(1 for r in res if r["rank"] <= 3)
    print("\n" + "=" * 62)
    print(f"RANK-1 (picked the true segment): {r1}/{n} = {100*r1/n:.1f}%")
    print(f"RANK<=3                          : {r3}/{n} = {100*r3/n:.1f}%")
    exp = sum(1.0 / r["n_seg"] for r in res)
    print(f"chance baseline                  : {exp:.1f}/{n} = {100*exp/n:.1f}%")
    marg = sorted(r["margin"] for r in res if r["rank"] == 1)
    if marg:
        print(f"margin over runner-up, when correct: "
              f"p10 {marg[len(marg)//10]:.3f}  median {marg[len(marg)//2]:.3f}")
    eff = sum(1 for r in res if r["rank"] == 1 or r["same_body"])
    print(f"TEXT-EQUIVALENT (right, or a segment with the SAME spoken body): "
          f"{eff}/{n} = {100*eff/n:.1f}%")
    bad = [r for r in res if r["rank"] > 1]
    if bad:
        print(f"\n{len(bad)} misses:")
        for r in bad[:15]:
            print(f"  {r['office']:<5s} {r['pil']:<9s} {r['zone']:<9s} "
                  f"rank {r['rank']}/{r['n_seg']}"
                  + ("   (same body -- harmless)" if r["same_body"] else ""))
    out = DATA / "asr_segment_validation.json"
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
