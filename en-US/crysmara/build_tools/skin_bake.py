"""Voice skin, step 2: bake each Tom recording from its Crystal tiles (skin_tile.py) into new audio, then write a
Speechify voice: Tom's VIN with every unit's local_pos / dur rewritten to the baked audio, <name>16.vdb (PCM16)
and <name>8.vdb (u-law), Tom's VCF.
  python skin_bake.py TILES.json OUT_VOICE_DIR NAME [--pitch none|tom] [--dur crystal|tom] [--jobs 20]
Seams between tiles: WSOLA-aligned 5 ms raised-cosine crossfade. --pitch tom: Praat PSOLA onto Tom's own F0
contour for that recording, time-mapped unit by unit and scaled by Crystal/Tom median F0."""
import json
import shutil
import struct
import sys
from collections import OrderedDict, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import parselmouth
import soundfile as sf
from parselmouth.praat import call
from scipy.signal import resample_poly
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skin_tile import CRYSTAL_DAT, CRYSTAL_WAV, SPFY, crystal_seqs, tom_units  # noqa: E402

sys.path.insert(0, r"/home/wags/Documents/ATTTomMara/lib")
from att_dat import Dat  # noqa: E402

TOM = SPFY / "en-US" / "tom"
SR = 16000
EXT = 40          # 2.5 ms each side of a seam
SHIFT = 40        # WSOLA search, +-2.5 ms


def xor(b):
    return (np.frombuffer(b, dtype=np.uint8) ^ np.uint8(0xCE)).tobytes()


def vdb_parts(path):
    buf = xor(Path(path).read_bytes())
    chunks, p = [], 12
    while p + 8 <= len(buf):
        fcc, sz = buf[p:p + 4], struct.unpack_from("<I", buf, p + 4)[0]
        chunks.append((fcc, p + 8, sz))
        p += 8 + sz + (sz & 1)
    c = {f: (o, s) for f, o, s in chunks}
    q = c[b"indx"][0]
    count = struct.unpack_from("<I", buf, q)[0]
    q += 4
    ents = []
    for _ in range(count):
        o = struct.unpack_from("<I", buf, q)[0]
        nl = struct.unpack_from("<H", buf, q + 4)[0]
        ents.append((o, buf[q + 6:q + 6 + nl].decode("latin-1")))
        q += 6 + nl
    return buf, chunks, ents


def write_vdb(path, tpl_path, names, blobs, fmt=None, info=None):
    """Same chunk order and fmt as the template (or `fmt`, the raw fmt payload, when given); new indx offsets and
    data. `info`, when given, is the raw LIST payload to write instead of the template's."""
    buf, chunks, ents = vdb_parts(tpl_path)
    offs, o = [], 0
    for n in names:
        offs.append(o)
        o += len(blobs.get(n, b""))
    ix = bytearray(struct.pack("<I", len(names) + 1))
    for n, off in zip(names, offs):
        nb = n.encode("latin-1")
        ix += struct.pack("<IH", off, len(nb)) + nb
    ix += struct.pack("<IH", o, 0)
    data = b"".join(blobs.get(n, b"") for n in names)
    body = bytearray(b"WAVE")
    for fcc, off, sz in chunks:
        payload = (bytes(ix) if fcc == b"indx" else data if fcc == b"data"
                   else fmt if fcc == b"fmt " and fmt is not None
                   else info if fcc == b"LIST" and info is not None else buf[off:off + sz])
        body += fcc + struct.pack("<I", len(payload)) + payload
        if len(payload) & 1:
            body += b"\0"
    out = b"RIFF" + struct.pack("<I", len(body)) + bytes(body)
    Path(path).write_bytes(xor(out))


def ulaw_encode(x):
    x = np.clip(x.astype(np.int32), -32635, 32635)
    sign = (x < 0).astype(np.int32) << 7
    m = np.abs(x) + 0x84
    exp = np.floor(np.log2(np.maximum(m, 1))).astype(np.int32) - 7
    exp = np.clip(exp, 0, 7)
    mant = (m >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | mant) & 0xFF).astype(np.uint8)


_W = OrderedDict()


def crystal_wav(name):
    if name in _W:
        _W.move_to_end(name)
        return _W[name]
    x, sr = sf.read(str(CRYSTAL_WAV / f"{name}.wav"), dtype="float64")
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        x = resample_poly(x, SR, sr)
    x = x * 32768.0 * G["gain"]
    _W[name] = x
    if len(_W) > 400:
        _W.popitem(last=False)
    return x


def _init(g):
    global G
    G = g


def bake_one(args):
    fidx, units, tiles, tom_pcm = args
    U, SEQ, POS = G["U"], G["SEQ"], G["POS"]
    out = np.zeros(0)
    pos = {}
    for t_uid, L, cidx in tiles:
        f, p = POS[cidx]
        name, idx = SEQ[f][0], SEQ[f][1]
        cs = int(U["start"][idx[p]]) * 16
        ce = (int(U["start"][idx[p + L - 1]]) + int(U["dur"][idx[p + L - 1]])) * 16
        w = crystal_wav(name)
        if not len(out):
            a = cs
            seg = w[a:ce + EXT]
            base = 0
        else:
            W = 2 * EXT
            tmpl = out[-W:]
            best, bs = -2.0, 0
            for s in range(-SHIFT, SHIFT + 1, 2):
                a = cs - EXT + s
                if a < 0 or a + W > len(w):
                    continue
                c = w[a:a + W]
                den = np.sqrt(np.dot(tmpl, tmpl) * np.dot(c, c)) + 1e-9
                r = np.dot(tmpl, c) / den
                if r > best:
                    best, bs = r, s
            a = max(0, cs - EXT + bs)
            seg = w[a:ce + EXT]
            fade = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, min(W, len(seg))))
            n = len(fade)
            mixed = out[-n:] * (1 - fade) + seg[:n] * fade
            base = len(out) - n + (cs - a)
            out = np.concatenate([out[:-n], mixed, seg[n:]])
            seg = None
        if seg is not None:
            out = seg.copy()
        for k in range(L):
            cu = idx[p + k]
            st = base + (int(U["start"][cu]) * 16 - cs)
            pos[t_uid + k] = (st, int(U["dur"][cu]) * 16)
    if G["pitch"] == "tile" and len(out) > 1600:
        try:
            out = tile_shift(out, units, pos, tiles)
        except parselmouth.PraatError:
            pass
    if G["pitch"] == "tom" and len(out) > 1600 and len(tom_pcm) > 1600:
        try:
            out = repitch(out, units, pos, tom_pcm)
        except parselmouth.PraatError:
            pass
    if G["dur"] in ("tom", "half") and len(out) > 1600:
        try:
            out, pos = retime(out, units, pos)
        except parselmouth.PraatError:
            pass
    return fidx, out.astype(np.float32), {u: (round(s / 16), max(1, round(d / 16))) for u, (s, d) in pos.items()}


def tile_shift(out, units, pos, tiles):
    """Each tile keeps its own contour, moved by one constant (median semitones to Tom's unit F0 x ratio, +-3 st)."""
    TF0, ratio = G["tf0"], G["ratio"]
    snd = parselmouth.Sound(out / 32768.0, SR)
    p = snd.to_pitch(time_step=0.005, pitch_floor=90, pitch_ceiling=500)
    pt, pf = p.xs(), p.selected_array["frequency"]
    shift = np.zeros(len(pt))
    for t_uid, L, _ in tiles:
        a = pos[t_uid][0] / SR
        b = (pos[t_uid + L - 1][0] + pos[t_uid + L - 1][1]) / SR
        sel = (pt >= a) & (pt < b)
        diffs = []
        for k in range(L):
            s, d = pos[t_uid + k]
            m = (pt >= s / SR) & (pt < (s + d) / SR) & (pf > 0)
            if m.any() and TF0[t_uid + k] > 0:
                diffs.append(12 * np.log2(TF0[t_uid + k] * ratio / np.median(pf[m])))
        if diffs:
            shift[sel] = float(np.clip(np.median(diffs), -3, 3))
    man = call(snd, "To Manipulation", 0.005, 90, 500)
    tier = call("Create PitchTier", "p", 0, snd.duration)
    for t, f, s in zip(pt, pf, shift):
        if f > 0:
            call(tier, "Add point", t, f * 2 ** (s / 12))
    call([tier, man], "Replace pitch tier")
    y = call(man, "Get resynthesis (overlap-add)").values[0] * 32768.0
    return y[:len(out)] if len(y) >= len(out) else np.pad(y, (0, len(out) - len(y)))


def retime(out, units, pos):
    """PSOLA each baked half-phone to Tom's duration for that unit (factor clamped); unit positions follow."""
    segs = []
    for uid, _, _, dl, _, _ in units:
        if uid in pos and pos[uid][1] > 0:
            s, d = pos[uid]
            r = dl * 16 / d
            if G["dur"] == "half":
                r = np.sqrt(r)
            segs.append((s, s + d, float(np.clip(r, 0.4, 2.5)), uid))
    segs.sort()
    clean, last = [], 0
    for a, b, f, uid in segs:
        a = max(a, last)
        if b - a < 8:
            continue
        clean.append((a, b, f, uid))
        last = b
    snd = parselmouth.Sound(out / 32768.0, SR)
    man = call(snd, "To Manipulation", 0.005, 75, 600)
    tier = call("Create DurationTier", "d", 0, snd.duration)
    for a, b, f, _ in clean:
        call(tier, "Add point", (a + 1) / SR, f)
        call(tier, "Add point", (b - 1) / SR, f)
    call([tier, man], "Replace duration tier")
    y = call(man, "Get resynthesis (overlap-add)").values[0] * 32768.0
    # new time = integral of the factor as Praat reads the tier: linear between points, constant past the ends
    knots_t, knots_f = [0.0], [clean[0][2]]
    for a, b, f, _ in clean:
        knots_t += [a + 1, b - 1]
        knots_f += [f, f]
    knots_t.append(float(len(out)))
    knots_f.append(clean[-1][2])
    kt, kf = np.array(knots_t), np.array(knots_f)
    cum = np.concatenate([[0.0], np.cumsum(np.diff(kt) * (kf[1:] + kf[:-1]) / 2)])
    newt = lambda t: float(np.interp(t, kt, cum))
    npos = {}
    for uid, (s, d) in pos.items():
        a2, b2 = newt(s), newt(s + d)
        npos[uid] = (a2, max(16.0, b2 - a2))
    return y, npos


def repitch(out, units, pos, tom_pcm):
    ratio = G["ratio"]
    tsnd = parselmouth.Sound(tom_pcm.astype(np.float64), SR)
    tp = tsnd.to_pitch(time_step=0.005, pitch_floor=60, pitch_ceiling=300)
    tt = tp.xs()
    tf = tp.selected_array["frequency"]
    snd = parselmouth.Sound(out / 32768.0, SR)
    man = call(snd, "To Manipulation", 0.005, 100, 500)
    tier = call("Create PitchTier", "p", 0, snd.duration)
    pts = 0
    for uid, _, lp, dl, _, _ in units:
        if uid not in pos or dl <= 0:
            continue
        b0, bd = pos[uid]
        sel = (tt >= lp / 1000) & (tt < (lp + dl) / 1000) & (tf > 0)
        for t, f in zip(tt[sel], tf[sel]):
            bt = (b0 + (t * 1000 - lp) / dl * bd) / SR
            call(tier, "Add point", bt, f * ratio)
            pts += 1
    if pts < 3:
        return out
    call([tier, man], "Replace pitch tier")
    res = call(man, "Get resynthesis (overlap-add)")
    y = res.values[0] * 32768.0
    return y[:len(out)] if len(y) >= len(out) else np.pad(y, (0, len(out) - len(y)))


def soft_limit(y, knee=29000.0, ceil=32000.0):
    """identity below the knee, tanh into the ceiling above it"""
    y = np.asarray(y, dtype=np.float64)
    a = np.abs(y)
    over = a > knee
    room = ceil - knee
    out = y.copy()
    out[over] = np.sign(y[over]) * (knee + room * np.tanh((a[over] - knee) / room))
    return out


def median_f0(xs):
    vals = []
    for x in xs:
        p = parselmouth.Sound(x / 32768.0, SR).to_pitch(time_step=0.01, pitch_floor=60, pitch_ceiling=500)
        f = p.selected_array["frequency"]
        vals.append(f[f > 0])
    return float(np.median(np.concatenate(vals)))


def main():
    tiles = {int(k): v for k, v in json.loads(Path(sys.argv[1]).read_text()).items()}
    vdir, name = Path(sys.argv[2]), sys.argv[3]
    pitch = sys.argv[sys.argv.index("--pitch") + 1] if "--pitch" in sys.argv else "none"
    jobs_n = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 20
    vdir.mkdir(parents=True, exist_ok=True)
    d = Dat(CRYSTAL_DAT)
    U = {"start": np.asarray(d.units["start"]), "dur": np.asarray(d.units["dur"])}
    seqs = crystal_seqs()
    POS = {}
    for f, s in seqs.items():
        idx = s[1]
        for p, i in enumerate(idx):
            POS[i] = (f, p)
    tbuf, _, tents = vdb_parts(TOM / "tom16.vdb")
    dpos = next(o for fcc, o, s in vdb_parts(TOM / "tom16.vdb")[1] if fcc == b"data")
    tom_all = np.frombuffer(tbuf, dtype="<i2", offset=dpos, count=(tents[-1][0]) // 2)
    names = [n for _, n in tents if n]
    rec_span = {n: (tents[i][0] // 2, tents[i + 1][0] // 2) for i, (_, n) in enumerate(tents[:-1])}
    vbuf = xor((TOM / "tom.vin").read_bytes())
    from gen_pitchmarks_real import parse_feat_filenames, parse_unit_table, vin_chunks  # noqa: E402
    ch = vin_chunks(vbuf)
    n_u, _, rs, uoff, _ = parse_unit_table(vbuf, *ch["unit"])
    feat_names = parse_feat_filenames(vbuf, *ch["feat"])
    by_file = defaultdict(list)
    for row in tom_units():
        by_file[row[1]].append(row)
    # level and register from a sample of both voices
    rng = np.random.default_rng(1)
    some = rng.choice(sorted(seqs), 60, replace=False)
    cr = []
    for f in some:
        x, _ = sf.read(str(CRYSTAL_WAV / f"{seqs[f][0]}.wav"), dtype="float64")
        cr.append(x * 32768.0)
    tm = [tom_all[slice(*rec_span[n])].astype(np.float64) for n in rng.choice(names, 60, replace=False)
          if rec_span[n][1] > rec_span[n][0]]
    rms = lambda xs: np.median([np.sqrt(np.mean(x[np.abs(x) > 300] ** 2)) for x in xs if (np.abs(x) > 300).any()])
    gain = float(sys.argv[sys.argv.index("--gain") + 1]) if "--gain" in sys.argv else rms(tm) / rms(cr)
    ratio = median_f0(cr) / median_f0(tm) if pitch in ("tom", "tile") else 1.0
    print(f"gain {gain:.3f}  f0 ratio {ratio:.3f}")
    dur = sys.argv[sys.argv.index("--dur") + 1] if "--dur" in sys.argv else "crystal"
    g = {"U": U, "SEQ": seqs, "POS": POS, "pitch": pitch, "ratio": ratio, "gain": gain, "dur": dur,
         "tf0": np.load(r"/home/wags/ctmp/t51/ear_fixer/tom8_unit_f0.npy")}
    jobs = []
    for f, us in by_file.items():
        us = sorted(us, key=lambda r: r[2])
        rn = feat_names[f] if f < len(feat_names) else None
        if rn not in rec_span:
            continue
        jobs.append((f, us, tiles[f], tom_all[slice(*rec_span[rn])]))
    jobs.sort(key=lambda j: -len(j[1]))
    blobs16, blobs8, newpos = {}, {}, {}
    with ProcessPoolExecutor(jobs_n, initializer=_init, initargs=(g,)) as ex:
        for f, y, pos in tqdm(ex.map(bake_one, jobs, chunksize=4), total=len(jobs)):
            rn = feat_names[f]
            y16 = np.clip(np.round(soft_limit(y)), -32768, 32767).astype("<i2")
            blobs16[rn] = y16.tobytes()
            blobs8[rn] = ulaw_encode(resample_poly(y16.astype(np.float64), 1, 2)).tobytes()
            newpos.update(pos)
    vin = bytearray(vbuf)
    for u, (lp, dl) in newpos.items():
        p = uoff + u * rs
        struct.pack_into("<H", vin, p + 6, min(lp, 65535))
        struct.pack_into("<H", vin, p + 0x0A, min(dl, 65535))
    (vdir / f"{name}.vin").write_bytes(xor(bytes(vin)))
    write_vdb(vdir / f"{name}16.vdb", TOM / "tom16.vdb", names, blobs16)
    write_vdb(vdir / f"{name}8.vdb", TOM / "tom8.vdb", names, blobs8)
    shutil.copy2(TOM / "tom.vcf", vdir / f"{name}.vcf")
    print(f"wrote {vdir}: {len(blobs16)} recordings, {len(newpos):,} units repositioned")


if __name__ == "__main__":
    sys.path.insert(0, str(SPFY / "spfy" / "tools"))
    main()
