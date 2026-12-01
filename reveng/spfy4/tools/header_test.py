"""Q6: does CRS speak the segment HEADER, or only the forecast body?

A zone segment looks like this:

    CAZ034-035-161030-                      UGC          (machine, never spoken)
    SAN LUIS OBISPO COUNTY CENTRAL COAST-   zone names   <- spoken?
    INCLUDING...SAN LUIS OBISPO...PISMO...  city list    <- spoken?
    900 PM PDT FRI OCT 15 2004              timestamp    <- spoken?
    UPDATE                                  flag         <- spoken?
    .TONIGHT...LOW CLOUDS AND FOG. ...      body         (spoken)

I stripped all four by judgement when building `wb_format.py`, which is the
weakest link in the pipeline: it was my call, not a rule. `NWS_Warning.crs.txt`
DOES speak its header ("The National Weather Service in Melbourne, has issued
a tornado warning for."), so the answer is plainly not "headers are never
spoken" -- but that is a WARNING, and none of the 114 are warnings.

METHOD -- cumulative variants, duration residual, paired across files:

    A  body only
    B  zone names + body
    C  + city list
    D  + timestamp
    E  + UPDATE/flag

Render each, and compare to the real audio: residual = real - rendered.
The variant that is actually right should sit near ZERO.

⭐ WHY THIS SURVIVES THE FORMATTING BEING UNFINISHED. Body rules (`...` breaks,
decade plurals, mph) are still approximate, and that error lands on EVERY
variant equally -- it shifts all five residuals by the same amount. What
separates the variants is only the header, which is several seconds of speech.
So the RANKING is robust even while the absolute numbers are not, and the
ranking is the answer. ⚠ Read the ranking; do not quote the absolute residual.

Settled rules applied first (user-confirmed 2026-08-07):
  * `...` is the same phrase break as a period
  * the leading `.` of `.TONIGHT...` is NOT spoken
  * ALL CAPS is inert
  * `PERCENT` is natural

    python header_test.py
    python header_test.py --limit 20
"""
import argparse
import concurrent.futures as cf
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wb_format                                            # noqa: E402

TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
WORK = Path(r"/home/wags/ctmp/header_test")
SR = 8000

UGC_LINE = re.compile(r"^[A-Z]{2}[ZC]\d{3}[->\d\-]*-\s*$")
ZONE_LINE = re.compile(r"^[A-Z][A-Z \-/\.']*-\s*$")
TIME_LINE = re.compile(r"^\d{3,4} [AP]M [A-Z]{2,4} \w{3} \w{3} +\d{1,2} "
                       r"\d{4}\s*$")
INCL_LINE = re.compile(r"^INCLUDING")
BODY_LINE = re.compile(r"^\.")


def zone_of(url):
    m = re.search(r"([A-Z]{2}[ZC]\d{3})(?:\.\w+)?$",
                  os.path.basename(url or ""))
    return m.group(1) if m else None


def segment_for(raw, zone):
    """The `$$`-delimited segment whose UGC header names `zone`."""
    for seg in raw.split("$$"):
        head = "\n".join(seg.strip().splitlines()[:4])
        if zone and zone in head:
            return seg
    return None


def zone_names_for(seg, zone):
    """The ONE zone-name line matching `zone`, by position in the UGC list.

    A UGC header like `CAZ034-035-161030-` covers two zones, and the
    zone-name lines that follow are in the SAME ORDER. So the name for
    CAZ035 is the second line, not both lines joined. Confirmed by ear:
    the broadcast names only the zone the recording is for.
    """
    ugc = None
    for ln in seg.splitlines():
        t = ln.strip()
        if UGC_LINE.match(t):
            ugc = t
            break
    if not ugc:
        return None
    pre = zone[:3]                      # e.g. 'CAZ'
    codes, cur = [], None
    for tok in ugc.rstrip("-").split("-"):
        m = re.fullmatch(r"([A-Z]{2}[ZC])?(\d{3})", tok)
        if not m:
            continue
        if m.group(1):
            cur = m.group(1)
        if cur:
            codes.append(cur + m.group(2))
    if zone not in codes:
        return None
    idx = codes.index(zone)
    names = [ln.strip() for ln in seg.splitlines()
             if ZONE_LINE.match(ln.strip())]
    if idx < len(names):
        return [names[idx]]
    return names[:1] if names else None


def parts(seg):
    """-> dict(zones, incl, time, flag, body) as text blocks."""
    zones, incl, tstamp, flag, body = [], [], [], [], []
    in_body = False
    for ln in seg.splitlines():
        t = ln.strip()
        if not t:
            continue
        if in_body or BODY_LINE.match(t):
            in_body = True
            body.append(ln)
            continue
        if UGC_LINE.match(t):
            continue
        if INCL_LINE.match(t):
            incl.append(t)
        elif TIME_LINE.match(t):
            tstamp.append(t)
        elif ZONE_LINE.match(t):
            zones.append(t)
        elif re.fullmatch(r"[A-Z][A-Z ]{2,20}", t):
            flag.append(t)                       # UPDATE / CORRECTED / ...
    return {"zones": zones, "incl": incl, "time": tstamp, "flag": flag,
            "body": body}


def fmt(lines):
    """Apply the settled, user-confirmed text rules."""
    t = "\n".join(lines)
    t = re.sub(r"^\s*\.(?=[A-Z])", "", t, flags=re.M)   # leading '.' unspoken
    t = t.replace("...", ". ")                          # same phrase break
    t = re.sub(r"-\s*$", ".", t, flags=re.M)            # zone-name line end
    t = re.sub(r"\s+", " ", t).strip()
    return t


def variants(p, one_zone=None):
    """A-E are text-only assemblies. F/G add the CARRIER PHRASE.

    ⭐ EAR-CONFIRMED 2026-08-07: the broadcast does not simply read the zone
    name, it says **"The forecast for <ZONE> follows."** That wording appears
    NOWHERE in the product -- CRS generates it. And it names only the ONE zone
    the recording is for, even when the UGC header covers several.

    So B was wrong in two ways at once on multi-zone segments: missing the
    carrier, and reading every zone name instead of one.
    """
    a = fmt(p["body"])
    b = fmt(p["zones"] + p["body"])
    c = fmt(p["zones"] + p["incl"] + p["body"])
    d = fmt(p["zones"] + p["incl"] + p["time"] + p["body"])
    e = fmt(p["zones"] + p["incl"] + p["time"] + p["flag"] + p["body"])
    out = {"A body": a, "B +zones": b, "C +cities": c, "D +time": d,
           "E +flag": e}
    z1 = one_zone if one_zone else p["zones"][:1]
    if z1:
        nm = fmt(z1).rstrip(".")
        out["F carrier1"] = f"The forecast for {nm} follows. " + a
    if p["zones"]:
        nm_all = fmt(p["zones"]).rstrip(".")
        out["G carrierAll"] = f"The forecast for {nm_all} follows. " + a
    return out


def render_dur(text, out_wav):
    Path(out_wav).unlink(missing_ok=True)
    subprocess.run([str(EXE), str(TOM / "tom.vin"), str(TOM / "tom8.vdb"),
                    str(TOM / "tom.vcf"), text, str(out_wav)],
                   capture_output=True, check=False, timeout=600)
    if not Path(out_wav).exists():
        return None
    with wave.open(str(out_wav), "rb") as f:
        return f.getnframes() / float(f.getframerate())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="hdr_", dir=str(WORK)))

    import sqlite3
    c = sqlite3.connect(wb_format.DATA / "wayback.sqlite")
    orig = {d: o for d, o in c.execute("select digest,original from files")}
    d_of = {}
    for d, path in c.execute("select digest,path from texts"):
        if path:
            d_of[path] = d

    rows = wb_format.load_114()
    cases = []
    for r in rows:
        # ⚠ USE THE ROW'S OWN DIGEST. An earlier version re-looked-up the
        # digest by (office, stem) and took the FIRST match -- with 87 LOX
        # captures of the same products, that routinely returned a different
        # capture, so the zone came from one recording's URL while the
        # duration came from another's.
        z = zone_of(orig.get(r["digest"]))
        if not z:
            continue
        seg = segment_for(r["raw"], z)
        if not seg:
            continue
        p = parts(seg)
        if not p["body"] or not p["zones"]:
            continue
        cases.append((r, z, variants(p, zone_names_for(seg, z))))
        if a.limit and len(cases) >= a.limit:
            break

    print(f"{len(cases)} zone-resolved segments with a parseable header")
    if not cases:
        return 1
    keys = list(cases[0][2])
    jobs = [(i, k) for i in range(len(cases)) for k in keys]
    nw = min(24, len(jobs))
    print(f"rendering {len(jobs)} variants with {nw} workers\n")

    def run(j):
        i, k = j
        r, _z, v = cases[i]
        d = render_dur(v[k], tmp / f"{i}_{k[0]}.wav")
        return i, k, d

    res = {}
    with cf.ThreadPoolExecutor(max_workers=nw) as ex:
        for i, k, d in ex.map(run, jobs):
            res[(i, k)] = d

    print(f"{'variant':<12s} {'n':>4s} {'median resid':>13s} "
          f"{'mean|resid|':>12s} {'within 2s':>10s}")
    print("-" * 56)
    best = None
    for k in keys:
        rs = []
        for i, (r, _z, _v) in enumerate(cases):
            d = res.get((i, k))
            if d:
                rs.append(r["secs"] - d)
        if not rs:
            continue
        rs = np.array(rs)
        med = float(np.median(rs))
        mad = float(np.mean(np.abs(rs)))
        w2 = 100.0 * float((np.abs(rs) <= 2.0).mean())
        mark = ""
        if best is None or abs(med) < abs(best[1]):
            best = (k, med)
        print(f"{k:<12s} {len(rs):>4d} {med:>+13.2f} {mad:>12.2f} "
              f"{w2:>9.1f}%{mark}")
    print(f"\nclosest to zero: {best[0]}  (median residual "
          f"{best[1]:+.2f}s)")
    print("⚠ RANKING is the result; the absolute residual still carries")
    print("  whatever the body rules get wrong, equally on every variant.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
