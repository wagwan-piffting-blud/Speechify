"""2.1.5 Tom gold in vendor tom8 unit ids, same tracer and row format as gold_pv.py (Donna), so donna_census.py and
the fit tools run on the VENDOR voice (SpeechWorks' own labels, joins and trees).
  wavs OUTDIR                 tom8.vdb recordings -> 8 kHz PCM16 <name>.wav (the matcher's haystack input)
  rows RUNS.json OUT.json     Wayback Tom TextGrid half-phone midpoints -> landmark runs -> tom8 unit
                              ("unit" = top run with >= 10 votes, "pv" = every run with >= --min-votes 3)
Between the two: ATTTOMMARA_SPFY2=/home/wags/ctmp/s215/tom/wbm python ATTTomMara/lib/spfy/wb_match.py
  build tomvdb OUTDIR   and   query tomvdb /mnt/d/__crs/wayback_by_speaker/tom RUNS.json"""
import json
import re
import sys
import wave
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/spfy/tools")
from gen_pitchmarks_real import _ulaw_table, load_vdb, load_vin_plain, parse_feat_filenames, vin_chunks  # noqa: E402

TOM = Path("/home/wags/Documents/Speechify/en-US/tom")
CLIPS = Path("/mnt/d/__crs/wayback_by_speaker/tom")
VOTES = 10
SKIP = {"", "sil", "sp", "spn"}
_G = {}


def wavs(out):
    out.mkdir(parents=True, exist_ok=True)
    buf, data_off, _, recs = load_vdb(TOM / "tom8.vdb")
    lut = _ulaw_table()
    for name, (off, size) in recs.items():
        pcm = lut[np.frombuffer(buf, np.uint8, size, data_off + off)]
        with wave.open(str(out / f"{name}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(pcm.astype("<i2").tobytes())
    print(f"{len(recs)} recordings -> {out}")


def tiers(tg):
    t = tg.read_text(encoding="utf-8", errors="replace")
    w, p = t.split('name = "phones"')
    rx = r'xmin = ([\d.]+)\s*\n\s*xmax = ([\d.]+)\s*\n\s*text = "(.*?)"'
    words = [(float(a), float(b), s.strip().lower()) for a, b, s in re.findall(rx, w) if s.strip()]
    phones = [(float(a), float(b), re.sub(r"\d", "", s.strip().lower())) for a, b, s in re.findall(rx, p)]
    return words, [x for x in phones if x[2] not in SKIP]


def init(runs_path):
    from rank_fit import Voice
    vo = Voice(TOM)
    vbuf = load_vin_plain(TOM / "tom.vin")
    names = parse_feat_filenames(vbuf, *vin_chunks(vbuf)["feat"])
    by = {}
    for fi in np.unique(vo.file_idx):
        u = np.flatnonzero(vo.file_idx == fi)
        u = u[np.argsort(vo.local_pos[u], kind="stable")]
        if fi < len(names):
            by[names[fi]] = (vo.local_pos[u].tolist(), u.tolist())
    _G.update(by=by, runs={s: rs for s, n, rs in json.loads(Path(runs_path).read_text())})


def unit_at(wavfile, t):
    ent = _G["by"].get(wavfile[:-4] if wavfile.endswith(".wav") else wavfile)
    if ent is None:
        return -1
    pos, uid = ent
    k = bisect_right(pos, t * 1000.0) - 1
    return uid[k] if k >= 0 else -1


def one(job):
    tg, min_votes = job
    stem = tg.stem
    rs = [r for r in _G["runs"].get(stem, []) if r["votes"] >= min_votes and "file" in r]
    if not rs:
        return []
    ws, ph = tiers(tg)
    out = []
    for wi, (a, b, w) in enumerate(ws):
        wp = [p for p in ph if p[0] >= a - 1e-6 and p[1] <= b + 1e-6]
        for pk, (pa, pb, lab) in enumerate(wp):
            for half, (qa, qb) in enumerate(((pa, (pa + pb) / 2), ((pa + pb) / 2, pb))):
                mid = (qa + qb) / 2
                cover = sorted((r for r in rs if r["clip_t"][0] / 8000 <= mid <= r["clip_t"][1] / 8000),
                               key=lambda r: -r["votes"])
                units = []
                for r in cover:
                    u = unit_at(r["file"], r["file_t"][0] / 8000 + (mid - r["clip_t"][0] / 8000))
                    if u >= 0 and u not in units:
                        units.append(u)
                if not units:
                    continue
                top = cover[0]
                top_u = unit_at(top["file"], top["file_t"][0] / 8000 + (mid - top["clip_t"][0] / 8000))
                out.append({"stem": stem, "wi": wi, "word": w, "k": pk, "half": half + 1, "phone": lab, "np": len(wp),
                            "unit": top_u if top["votes"] >= VOTES else -1, "votes": top["votes"], "pv": units})
    return out


def rows(runs_path, out):
    mv = int(sys.argv[sys.argv.index("--min-votes") + 1]) if "--min-votes" in sys.argv else 3
    tgs = sorted(CLIPS.glob("*.TextGrid"))
    with ProcessPoolExecutor(20, initializer=init, initargs=(runs_path,)) as ex:
        res = [r for rr in ex.map(one, [(t, mv) for t in tgs], chunksize=8) for r in rr]
    Path(out).write_text(json.dumps(res))
    top = sum(r["unit"] >= 0 for r in res)
    print(f"{len(tgs)} TextGrids; {len(res)} half-phones with a >= {mv}-vote run; {top} with a >= {VOTES}-vote top run; "
          f"{len({r['stem'] for r in res})} stems")


def idmap(out):
    from rank_fit import Voice
    n = Voice(TOM).n
    Path(out).write_text(json.dumps({"map": {str(u): u for u in range(n)}}))
    print(f"identity map for {n} units -> {out}")


if __name__ == "__main__":
    if sys.argv[1] == "wavs":
        wavs(Path(sys.argv[2]))
    elif sys.argv[1] == "idmap":
        idmap(sys.argv[2])
    else:
        rows(sys.argv[2], sys.argv[3])
