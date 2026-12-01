"""Harvest the captures unlocked by the corrected PIL, and pick their segments.

Combines two results from 2026-08-07:

  [[reference_crs_filename_suffix_is_zone_not_pil]]
      `key_for()` reads the CRS filename suffix (NW1 / Z06 / 060 / ORF) as an
      AFOS site id, but it is a TRANSMITTER or ZONE slot. Correct PIL is
      <product><OFFICE>. 270 Tom captures resolve, and the office-day listings
      that prove it are ALREADY CACHED.

  [[reference_asr_as_retrieval_key]]
      Whisper cannot supply a transcript, but it picks the right zone segment
      out of 6-16 at 95.0% (chance 9.2%), so no transmitter->zone map is
      needed for the 175 captures whose suffix is a city or a slot number.

Pipeline, saturating at every stage:

    1  fetch the distinct product BODIES          126 fetches, 1.5 s delay
    2  ASR every candidate recording              GPU, cached by content hash
    3  pick the segment + the zone within it      24 threads
    4  render it and check length against audio   24 threads

Stage 4 is the honest gate: a correct segment renders to ~1.0x the recording,
and a whole-product render lands 5-15x ([[reference_wayback_114_usable_state]]).

⚠ CLI and HWR are RAW DATA products -- CRS composes the prose, so their text
can never match. They are carried through and reported, never counted as wins.

    python pil_refix_harvest.py --limit 20     # smoke
    python pil_refix_harvest.py                # full
"""
import argparse
import collections
import concurrent.futures as cf
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wb_format                                             # noqa: E402
import wb_text                                               # noqa: E402
import asr_segment_pick as asp                               # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
BASE = "https://mesonet.agron.iastate.edu/api/1"
NW = 24
RAW_DATA_PILS = ("CLI", "HWR", "CLM", "RWS")


def flatten(s):
    """CR/LF -> spaces before synthesis (user, 2026-08-07): hard-wrapped
    product text synthesises slower and less reliably with the breaks in."""
    return re.sub(r"\s+", " ", (s or "").replace("\r", " ")
                  .replace("\n", " ")).strip()


def wayback_dt(ts):
    return datetime(int(ts[0:4]), int(ts[4:6]), int(ts[6:8]), int(ts[8:10]),
                    int(ts[10:12]), int(ts[12:14]), tzinfo=timezone.utc)


def pick_issue(rows, pil, cap_dt):
    """Latest issuance of `pil` at or before the capture instant."""
    best = None
    for r in rows:
        if r.get("pil") != pil:
            continue
        try:
            ent = datetime.fromisoformat(r["entered"].replace("Z", "+00:00"))
        except (KeyError, ValueError, AttributeError):
            continue
        if ent > cap_dt or (best and ent <= best[0]):
            continue
        best = (ent, r)
    return best


def candidates():
    """Recompute the 270 from scratch -- cache only, no network."""
    cc = sqlite3.connect(DATA / "iem_cache.sqlite")
    cache = {u: b for u, b, s in cc.execute("select url,body,status from cache")
             if s == 200 and b}

    def day_rows(office, ymd):
        b = cache.get(
            f"{BASE}/nws/afos/list.json?cccc=K{office.upper()}&date={ymd}")
        if not b:
            return None
        try:
            return json.loads(b).get("data") or []
        except json.JSONDecodeError:
            return []

    c = sqlite3.connect(DATA / "wayback.sqlite")
    tri = json.load(open(DATA / "wb_triage.json", encoding="utf-8"))
    tom = {os.path.normcase(x["path"]) for x in tri if x["klass"] == "tom"}
    fpath = dict(c.execute("select digest,path from files"))

    out = []
    for d, off, _stem, pil, st, ts in c.execute(
            "select digest,office,stem,pil,status,timestamp from texts "
            "where pil is not null"):
        p = fpath.get(d)
        if st == "ok" or not p or os.path.normcase(p) not in tom:
            continue
        ymd = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
        rr = day_rows(off, ymd)
        if rr is None:
            continue
        prev = (datetime.strptime(ymd, "%Y-%m-%d")
                - timedelta(days=1)).strftime("%Y-%m-%d")
        hit = pick_issue(rr + (day_rows(off, prev) or []),
                         f"{pil[:3]}{off.upper()}", wayback_dt(ts))
        if hit:
            out.append({"digest": d, "office": off, "old_pil": pil,
                        "pil": f"{pil[:3]}{off.upper()}", "ts": ts,
                        "audio": p, "pid": hit[1].get("product_id", ""),
                        "suffix": pil[3:]})
    return out


def audio_secs(p):
    r = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries",
                        "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=False)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def render_secs(text, out):
    subprocess.run([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text[:12000], str(out)],
                   capture_output=True, check=False, timeout=900)
    if not out.exists():
        return None
    with wave.open(str(out), "rb") as f:
        return f.getnframes() / float(f.getframerate())


def best_zone(transcript, seg):
    """Which zone WITHIN the chosen segment the carrier phrase names.

    A segment can cover several zones; the recording is for exactly one, and
    the preamble says which. Same token-recall scoring as the segment pick.
    """
    p = wb_format.parse_segment(seg)
    head = set(asp.norm(transcript[:400])) - asp.STOP
    best, bz = -1.0, None
    for i, nm in enumerate(p["names"]):
        toks = set(asp.norm(nm)) - asp.STOP
        if not toks:
            continue
        sc = len(toks & head) / len(toks)
        if sc > best:
            best, bz = sc, (p["codes"][i] if i < len(p["codes"]) else None)
    return bz or (p["codes"][0] if p["codes"] else None), max(best, 0.0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--device", default="cuda")
    a = ap.parse_args()

    cand = candidates()
    if a.limit:
        cand = cand[:a.limit]
    pids = sorted({g["pid"] for g in cand})
    print(f"{len(cand)} candidate captures over {len(pids)} distinct products")

    # ---- PHASE 1: product bodies ---------------------------------------
    iem = wb_text.iem_db()
    bodies, fetched = {}, 0
    for i, pid in enumerate(pids, 1):
        body, from_cache = wb_text.cached_get(iem, f"{BASE}/nwstext/{pid}",
                                              a.delay)
        if body:
            bodies[pid] = body
        fetched += 0 if from_cache else 1
        if i % 20 == 0 or i == len(pids):
            print(f"  phase 1: {i}/{len(pids)} products "
                  f"({fetched} fetched, {i-fetched} cached)")
    cand = [g for g in cand if g["pid"] in bodies]
    print(f"  {len(bodies)}/{len(pids)} bodies obtained; "
          f"{len(cand)} captures still live\n")

    # ---- PHASE 2: ASR ---------------------------------------------------
    if a.device == "cuda":
        asp.add_cuda_dlls()
    from faster_whisper import WhisperModel, BatchedInferencePipeline
    print(f"phase 2: ASR {len(cand)} recordings, {asp.MODEL} on {a.device}")
    wm = WhisperModel(asp.MODEL, device=a.device,
                      compute_type="float16" if a.device == "cuda" else "int8")
    model = BatchedInferencePipeline(model=wm)
    asp.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    import hashlib
    for i, g in enumerate(cand, 1):
        h = hashlib.sha1(Path(g["audio"]).read_bytes()).hexdigest()
        cp = asp.CACHE_DIR / f"{h}.json"
        if cp.exists():
            g["text"] = json.loads(cp.read_text(encoding="utf-8"))["text"]
        else:
            segs, _ = model.transcribe(str(g["audio"]), language="en",
                                       batch_size=8, vad_filter=True)
            g["text"] = " ".join(s.text for s in segs)
            cp.write_text(json.dumps({"text": g["text"]}), encoding="utf-8")
        if i % 25 == 0 or i == len(cand):
            print(f"  phase 2: {i}/{len(cand)}")
    del model, wm

    # ---- PHASE 3: segment + zone pick, 24 threads -----------------------
    print(f"\nphase 3: picking segments, {NW} workers")

    def text_for(g, segs, run, carrier):
        """Render text for a RUN of segments, each with its own carrier+zone.

        A multi-zone broadcast announces every zone as it reaches it, so the
        carrier repeats per segment -- it is not one preamble over a blob.
        """
        parts = []
        for i in run:
            z, _s = best_zone(g["text"], segs[i])
            parts.append(wb_format.segment_to_speechify(
                segs[i], zone=z, pil=g["pil"], office=g["office"],
                carrier=carrier))
        return flatten(" ".join(parts))

    def pick(g):
        segs = bodies[g["pid"]].split("$$")
        if len(segs) > 1:
            ranked = asp.score_segments(g["text"], segs)
            gi, top = ranked[0]
            second = ranked[1][1] if len(ranked) > 1 else 0.0
            g["margin"] = (top - second) / (top or 1.0)
            g["seg_score"] = {i: s for i, s in ranked}
        else:
            gi, g["margin"], g["seg_score"] = 0, 1.0, {0: 1.0}
        g["seg_i"], g["n_seg"], g["segs"] = gi, len(segs), segs
        g["zone"], g["zone_score"] = best_zone(g["text"], segs[gi])
        g["run"] = [gi]
        for c in ("global", "asr"):
            try:
                g[f"text_{c}"] = text_for(g, segs, [gi], c)
            except Exception as e:                  # noqa: BLE001
                g[f"text_{c}"], g["err"] = "", f"{type(e).__name__}: {e}"
        g["render_text"] = g["text_global"]
        return g

    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        cand = list(ex.map(pick, cand))

    # ---- PHASE 4: render + duration gate, 24 threads --------------------
    live = [g for g in cand if len(g.get("text_global", "")) >= 80]
    print(f"phase 4: rendering {len(live)} x2 preambles, {NW} workers")
    tmp = Path(tempfile.mkdtemp(prefix="refix_"))

    def fit(secs, audio):
        return abs(1.0 - secs / audio) if (secs and audio) else 9.9

    def measure(i_g):
        """Render BOTH preambles, keep the better fit, then -- if the audio is
        still much longer than the text -- try a contiguous RUN of segments."""
        i, g = i_g
        a_s = g["audio_secs"] = audio_secs(g["audio"])
        best = None
        for c in ("global", "asr"):
            t = g.get(f"text_{c}") or ""
            if len(t) < 80:
                continue
            s = render_secs(t, tmp / f"{i}_{c}.wav")
            if s and (best is None or fit(s, a_s) < fit(best[1], a_s)):
                best = (c, s, t)
        if best is None:
            return g
        g["carrier"], g["render_secs"], g["render_text"] = best
        g["ratio"] = g["render_secs"] / a_s if a_s else None

        # ---- mode C: the recording covers MORE than one segment ----------
        # Calibrate words/sec from THIS file's own single-segment render, so
        # no global speaking-rate constant is needed (rate is per-office,
        # [[reference_per_office_prosody_profile]]).
        if g["ratio"] and g["ratio"] < 0.75 and g["n_seg"] > 1:
            wps = len(g["render_text"].split()) / g["render_secs"]
            target = a_s * wps
            gi, segs = g["seg_i"], g["segs"]
            cands = []
            for lo in range(0, gi + 1):
                for hi in range(gi, len(segs)):
                    run = list(range(lo, hi + 1))
                    try:
                        t = text_for(g, segs, run, g["carrier"])
                    except Exception:               # noqa: BLE001
                        continue
                    nw_ = len(t.split())
                    sc = sum(g["seg_score"].get(k, 0) for k in run) / len(run)
                    cands.append((abs(nw_ - target) / max(1, target), -sc,
                                  run, t))
            cands.sort()
            for dev, _nsc, run, t in cands[:3]:
                if dev > 0.35 or run == [gi]:
                    continue
                s = render_secs(t, tmp / f"{i}_run.wav")
                if s and fit(s, a_s) < fit(g["render_secs"], a_s):
                    g["run"], g["render_secs"], g["render_text"] = run, s, t
                    g["ratio"] = s / a_s
                break
        return g

    with cf.ThreadPoolExecutor(max_workers=NW) as ex:
        live = list(ex.map(measure, list(enumerate(live))))

    # ---- report ---------------------------------------------------------
    import statistics as st
    ok = [g for g in live if 0.85 <= g.get("ratio", 0) <= 1.20]
    raw = [g for g in live if g["pil"][:3] in RAW_DATA_PILS]
    prose = [g for g in live if g["pil"][:3] not in RAW_DATA_PILS]
    prose_ok = [g for g in prose if 0.85 <= g.get("ratio", 0) <= 1.20]

    print("\n" + "=" * 70)
    print(f"candidates {len(cand)}   rendered {len(live)}")
    print(f"  PROSE products (ZFP/CWF/HWO/...): {len(prose)}   "
          f"within 0.85-1.20: {len(prose_ok)} = "
          f"{100*len(prose_ok)/max(1,len(prose)):.1f}%")
    print(f"  RAW-DATA products (CLI/HWR/...) : {len(raw)}   "
          f"(cannot match by construction; excluded from the win count)")
    r = [g["ratio"] for g in prose if "ratio" in g]
    if r:
        r.sort()
        print(f"  prose ratio: p10 {r[len(r)//10]:.2f}  median "
              f"{st.median(r):.2f}  p90 {r[-max(1,len(r)//10)]:.2f}")
    print(f"\n  ** USABLE NEW (audio, verbatim text) PAIRS: {len(prose_ok)}")

    byoff = collections.Counter(g["office"] for g in prose_ok)
    print("  by office: " + "  ".join(f"{k}:{v}" for k, v in byoff.most_common()))
    bypil = collections.Counter(g["pil"][:3] for g in prose_ok)
    print("  by product: " + "  ".join(f"{k}:{v}" for k, v in bypil.most_common()))
    bysfx = collections.Counter(
        "Z99/999" if re.fullmatch(r"(Z\d\d|\d{3})", g["suffix"]) else "AAA/AA9"
        for g in prose_ok)
    print("  by suffix kind: " + "  ".join(f"{k}:{v}" for k, v in bysfx.items()))

    carr = collections.Counter(g.get("carrier", "?") for g in prose_ok)
    print("  preamble that WON on duration fit: "
          + "  ".join(f"{k}:{v}" for k, v in carr.most_common()))
    byoff_c = collections.defaultdict(collections.Counter)
    for g in prose_ok:
        byoff_c[g["office"]][g.get("carrier", "?")] += 1
    print("    per office: " + "  ".join(
        f"{o}={'/'.join(f'{k}:{v}' for k, v in c.most_common())}"
        for o, c in sorted(byoff_c.items())))
    runs = [g for g in prose_ok if len(g.get("run", [])) > 1]
    print(f"  multi-segment RUNS accepted: {len(runs)}"
          + (f"  (sizes {collections.Counter(len(g['run']) for g in runs)})"
             if runs else ""))

    man = [{k: v for k, v in g.items()
            if k not in ("seg", "segs", "text", "seg_score")}
           for g in prose_ok]
    out = DATA / "pil_refix_manifest.json"
    out.write_text(json.dumps(man, indent=1), encoding="utf-8")
    print(f"\nwrote {out}  ({len(man)} pairs)")

    bad = sorted((g for g in prose if "ratio" in g and
                  not 0.85 <= g["ratio"] <= 1.20),
                 key=lambda g: -abs(1 - g["ratio"]))
    if bad:
        print(f"\n{len(bad)} prose files outside the gate (worst 12):")
        for g in bad[:12]:
            print(f"  {g['office']:<5s} {g['old_pil']:<9s} -> {g['pil']:<8s} "
                  f"sfx={g['suffix']:<4s} seg {g['seg_i']:>2d}/{g['n_seg']:<3d} "
                  f"zone={str(g['zone']):<8s} ratio {g['ratio']:.2f} "
                  f"margin {g.get('margin', 0):.2f} "
                  f"zscore {g.get('zone_score', 0):.2f}")
        # Keep the transcript head with each failure so the failure MODE can be
        # diagnosed without re-running ASR or re-fetching anything.
        dbg = [{"office": g["office"], "old_pil": g["old_pil"],
                "pil": g["pil"], "suffix": g["suffix"], "ts": g["ts"],
                "pid": g["pid"], "audio": g["audio"],
                "seg_i": g["seg_i"], "n_seg": g["n_seg"], "zone": g["zone"],
                "ratio": g.get("ratio"), "margin": g.get("margin"),
                "zone_score": g.get("zone_score"),
                "audio_secs": g.get("audio_secs"),
                "render_secs": g.get("render_secs"),
                "asr_head": (g.get("text") or "")[:400],
                "render_head": (g.get("render_text") or "")[:400]}
               for g in bad]
        dp = DATA / "pil_refix_failures.json"
        dp.write_text(json.dumps(dbg, indent=1), encoding="utf-8")
        print(f"\nwrote {dp}  ({len(dbg)} failures, with transcript heads)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
