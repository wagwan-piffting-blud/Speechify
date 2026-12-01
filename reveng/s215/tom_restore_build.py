"""P3 of the restore plan: write a complete Tom voice with gaps put back. Nothing under en-US/ is touched.
Input: restore/p0 (audio per gap) and restore/p1.json (units per gap). Output folder holds NAME.vin, NAME8.vdb,
NAME8.pmindex / .pmdata, NAME.vcf and uid_map.npy (old uid -> new uid).
  --gaps none | even | all | U,U,...   which gaps to insert (default none = the no-op build)
  --inert                        insert the units but leave them unreachable: in no candidate list, no new pair costs
What changes for an inserted gap after unit U (k units, H ms; the file kept 40 ms there):
  unit table   k new records after U; every later uid + k; later units of that recording start (H - 40) ms later;
               the old U+1 now continues what is before it. A new record starts as a copy of the nearer neighbour;
               set from the gap itself: start, length, pitch bytes, sound, neighbouring sounds, position bytes
               (+0x0C..0x0F), length code (+0x13), syllable-start byte (+0x15). Still copied: byte +0x16 (3 on
               every unit) and the penalty byte +0x1C (equal across a sound 99.8%; nearer end is right on 96%+
               when both ends agree, 69% when they differ).
               An odd k also adds one unreachable zero-length filler unit at a nearby chain break (filler_plan.py).
  prsl, hash, ckls, pitch marks   uids shifted; new units get their own-context candidate list and zero-cost pairs
               along the recording (not with --inert)
  vdb          the 40 ms replaced by the H ms of audio; later index offsets move
Checks printed at the end: with --gaps none every file must equal the source byte for byte.
  source tom_env.sh; MTCUF_DATA=/home/wags/Documents/mtcuf/data python tom_restore_build.py OUT_DIR [--name tomnoaa] [--gaps ...] [--inert]"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import parselmouth

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
import vb_vin as V  # noqa: E402

import sp_side  # noqa: E402
from filler_plan import plan, spans  # noqa: E402
from tom_choice import FE, arg  # noqa: E402
from tom_decode import fe_struct  # noqa: E402

SRC = Path("/home/wags/Documents/Speechify/en-US/tom")
RST = Path(os.environ.get("S215_RST", "/home/wags/ctmp/s2lab/restore"))
PACK = "/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_hash_pack"
F0A, F0B = -3.49, 25.53
LEN_A, LEN_B = 49.3548, -93.4809  # byte +0x13 = LEN_A * ln(whole sound's ms + 1) + LEN_B (field_rules.py)
LEN_TOL = 0.25  # a restored sound may differ from its length code by this much (natural log of the ratio)


def rd(path):
    return (np.fromfile(path, np.uint8) ^ np.uint8(0xCE)).tobytes()


def wr(path, data):
    (np.frombuffer(data, np.uint8) ^ np.uint8(0xCE)).tofile(path)


def sub(body):
    return V.split_chunks(body, 0, len(body))


def ulaw_tables():
    dec = np.empty(256, np.int32)
    for i in range(256):
        u = ~i & 0xFF
        sign, exp, mant = u & 0x80, (u >> 4) & 7, u & 0x0F
        mag = (((mant << 3) + 0x84) << exp) - 0x84
        dec[i] = -mag if sign else mag
    return dec


def ulaw_encode(x, dec):
    """int16 -> u-law byte whose decoded value is nearest (exact inverse on values that came from u-law)"""
    order = np.argsort(dec, kind="stable")
    vals = dec[order]
    i = np.clip(np.searchsorted(vals, x), 1, 255)
    pick = np.where(np.abs(vals[i] - x) < np.abs(vals[i - 1] - x), i, i - 1)
    return order[pick].astype(np.uint8)


def f0_bytes(pcm, rate, spans):
    """stored pitch bytes (start, end, mid) for each (a, b) sample span of pcm, 0 where unvoiced"""
    pt = parselmouth.Sound(pcm.astype(np.float64) / 32768.0, rate).to_pitch_ac(time_step=0.004, pitch_floor=60, pitch_ceiling=320)
    f, t = pt.selected_array["frequency"], pt.xs()
    out = []
    for a, b in spans:
        lo, hi = np.searchsorted(t, [a / rate, b / rate])
        v = f[lo:hi]
        if hi - lo < 1 or (v > 0).mean() < 0.5:
            out.append((0, 0, 0))
            continue
        k = max((hi - lo) // 3, 1)
        m = lambda z: int(round(F0A + F0B * np.log(np.median(z[z > 0])))) if (z > 0).any() else 0  # noqa: E731
        out.append((m(v[:k]), m(v[-k:]), m(v) if not (v[k:hi - lo - k] > 0).any() else m(v[k:hi - lo - k])))
    return out


def marks_for(pcm, rate, spans):
    """pitch-mark periods (samples) per span: the pitch period where voiced, 68 samples where not, first one = half"""
    pt = parselmouth.Sound(pcm.astype(np.float64) / 32768.0, rate).to_pitch_ac(time_step=0.004, pitch_floor=60, pitch_ceiling=320)
    f, t = pt.selected_array["frequency"], pt.xs()
    out = []
    for a, b in spans:
        per, pos = [], a
        while True:
            hz = f[min(np.searchsorted(t, pos / rate), len(f) - 1)] if len(f) else 0
            step = int(round(rate / hz)) if hz > 0 else 68
            step = step // 2 if not per else step
            if pos + step >= b:
                break
            per.append(step)
            pos += step
        out.append(per)
    return out


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    name, inert = arg("--name", "tomnoaa"), "--inert" in sys.argv
    want = arg("--gaps", "none")
    p1 = json.loads((RST / "p1.json").read_text())
    if want == "none":
        gaps = []
    elif want == "even":
        gaps = [g for g in p1 if g["k"] % 2 == 0]
    elif want == "all":
        gaps = list(p1)
    else:
        ids = {int(x) for x in want.split(",")}
        gaps = [g for g in p1 if g["unit"] in ids]
    gaps.sort(key=lambda g: g["unit"])
    print(f"{len(gaps)} gaps, {sum(g['k'] for g in gaps)} new units{', INERT' if inert else ''}")

    vin = rd(SRC / "tom.vin")
    R = V.Riff(vin)
    ver, data = V.unit_version(R)
    L = V.UNIT_LAYOUT[ver]
    S = L["size"]
    n = len(data) // S
    U = np.frombuffer(data, np.uint8).reshape(n, S).copy()
    u16 = lambda o: U[:, o].astype(np.int64) | (U[:, o + 1].astype(np.int64) << 8)  # noqa: E731
    fidx, lp, dur = u16(4), u16(6), u16(10)
    # labels (ccos order) and half-phone names (feat order)
    lb = next(b for t, b, _ in sub(R.get(b"ccos")) if t == b"labl")
    labels, p = [], 4
    for _ in range(struct.unpack_from("<I", lb, 0)[0]):
        ln = struct.unpack_from("<H", lb, p)[0]
        labels.append(lb[p + 2:p + 2 + ln].decode("latin-1").rstrip("\0"))
        p += 2 + ln
    lab_id = {s: i for i, s in enumerate(labels) if s}
    feat = R.get(b"feat")
    p = 4 if struct.unpack_from("<H", feat, 0)[0] > 64 else 0
    ln = struct.unpack_from("<H", feat, p)[0]
    assert feat[p + 2:p + 2 + ln] == b"name"
    p += 2 + ln
    hp_id = {}
    cnt = struct.unpack_from("<I", feat, p)[0]
    p += 4
    for _ in range(cnt):
        ln = struct.unpack_from("<H", feat, p)[0]
        hp_id[feat[p + 2:p + 2 + ln].decode("latin-1")] = struct.unpack_from("<I", feat, p + 2 + ln)[0]
        p += 6 + ln
    WILD = len(hp_id)

    # a sound split by a gap's edge has its whole length in the kept half's length code: the restored total must agree
    keep = []
    for g in gaps:
        u, gu, bad = g["unit"], g["units"], False
        for i, v, half in ((0, u, 1), (len(gu) - 1, u + 1, 0)):
            if gu[i]["half"] == half and lab_id[gu[i]["phone"]] == U[v, L["pc"]] and U[v, 19] > 0:
                est = np.exp((float(U[v, 19]) - LEN_B) / LEN_A) - 1
                tot = int(dur[v]) + gu[i]["dur_ms"]
                off = abs(np.log(tot / est)) > LEN_TOL
                bad |= off
                print(f"   {g['rec']} {u}: {gu[i]['phone']} is {tot} ms across the gap's {'start' if half else 'end'}; its kept half's length code says {est:.0f}{'  <-- DISAGREES' if off else ''}")
        if bad:
            print(f"REFUSED {g['rec']} after unit {u} ({g['hole_ms']} ms, {g['plays']} plays, {g['source']}): length code disagrees")
        else:
            keep.append(g)
    gaps = keep
    print(f"{len(gaps)} gaps kept, {sum(g['k'] for g in gaps)} new units")
    # an odd gap would change the odd/even position (the engine's unit class) of every later unit, so each one gets
    # an unreachable zero-length filler unit at a nearby chain break; only the units in between change position
    fill, flips = plan(gaps, U, L, fidx, spans(R))
    for a_, z_, (ns_, nu_) in flips:
        print(f"   position change: old units {a_}..{z_ - 1} ({nu_} units, {ns_} word/syllable span ends)")
    print(f"{len(fill)} filler units; {sum(f[2][1] for f in flips)} kept units change position")
    events = sorted([(g["unit"] + 1, "gap", g) for g in gaps] + [(b_, "fill", None) for b_ in fill], key=lambda e: e[0])
    ins_at = np.array([e[0] for e in events], np.int64)  # new units go before this old uid
    ins_k = np.array([e[2]["k"] if e[1] == "gap" else 1 for e in events], np.int64)
    cumz = np.r_[0, np.cumsum(ins_k)]
    old = np.arange(n)
    uid_map = old + cumz[np.searchsorted(ins_at, old, side="right")]
    np.save(out / "uid_map.npy", uid_map.astype(np.int64))

    dec = ulaw_tables()
    D = V.Riff(rd(SRC / "tom8.vdb"))
    dat = D.get(b"data")
    sys.path.insert(0, "/home/wags/Documents/mtcuf")
    from mtcuf import voicedb
    old_st, old_du = (x.astype(np.int64) for x in voicedb.units()[:2])
    PAD = 800

    def in_place(u, a16):
        """the gap's audio with 100 ms of the recording either side, so pitch can be read at its edges"""
        e_u, s_v = int(old_st[u] + old_du[u]), int(old_st[u + 1])
        pre = dec[np.frombuffer(dat[max(e_u - PAD, 0):e_u], np.uint8)]
        post = dec[np.frombuffer(dat[s_v:s_v + PAD], np.uint8)]
        return np.r_[pre, a16, post], len(pre)

    # ---- unit table ----
    pieces, prev = [], 0
    new_info = []  # per gap: list of (new uid, phone, half)
    audio = {}
    for at, kind, g in events:
        if kind == "fill":
            rec = U[at - 1].copy()
            rec[6:8] = np.frombuffer(struct.pack("<H", int(lp[at - 1] + dur[at - 1])), np.uint8)
            rec[10:12] = 0
            rec[L["flag_b"]] = 0
            rec[L["ccost"]] = 100
            pieces += [U[prev:at], rec[None]]
            prev = at
            continue
        u = g["unit"]
        H = g["hole_ms"]
        a16 = np.load(RST / "p0" / f"{g['rec']}_{u}.npy")
        assert len(a16) == 8 * H, (g["rec"], len(a16), H)
        audio[u] = a16
        e_ms = int(lp[u] + dur[u])
        wide, o_ = in_place(u, a16)
        f0s = f0_bytes(wide, 8000, [(o_ + 8 * x["start_ms"], o_ + 8 * (x["start_ms"] + x["dur_ms"])) for x in g["units"]])
        # phone_ctx = the two sounds before and the two after, counted in whole sounds. Build the recording's sound
        # sequence around the gap from what the kept neighbours remember plus the gap's own sounds.
        gu = g["units"]
        cu, cv = [int(z) for z in U[u, L["ctx"]:L["ctx"] + 4]], [int(z) for z in U[u + 1, L["ctx"]:L["ctx"] + 4]]
        pu, pv = int(U[u, L["pc"]]), int(U[u + 1, L["pc"]])
        full = [cu[0], cu[1]]
        if not (gu[0]["half"] == 1 and lab_id[gu[0]["phone"]] == pu):
            full.append(pu)
        pidx_of = []
        for i, x in enumerate(gu):
            if i == 0 or x["half"] == 0 or x["phone"] != gu[i - 1]["phone"]:
                if not (i == 0 and gu[0]["half"] == 1 and lab_id[x["phone"]] == pu):
                    full.append(lab_id[x["phone"]])
                elif i == 0:
                    full.append(pu)
            pidx_of.append(len(full) - 1)
        if not (gu[-1]["half"] == 0 and lab_id[gu[-1]["phone"]] == pv):
            full.append(pv)
        full += [cv[2], cv[3]]
        # position bytes, the syllable-start byte and the length code: rules of field_rules.py. The clip's own
        # target features say which syllable each new unit is in.
        tsp = sp_side.load(g["ref_stem"], fe_struct(FE / f"{g['ref_stem']}.fe"))
        tsy = sp_side.syllables(tsp)
        sl, sr = gu[0]["slot"] - 1, gu[-1]["slot"] + 1
        recs = []
        for i, x in enumerate(g["units"]):
            pi = pidx_of[i]
            rec = U[u if i < len(g["units"]) / 2 else u + 1].copy()
            s = x["slot"]
            if tsp[s] is not None:
                if sl >= 0 and tsy[s] == tsy[sl]:
                    rec[12:16] = U[u, 12:16]
                elif sr < len(tsy) and tsy[s] == tsy[sr]:
                    rec[12:16] = U[u + 1, 12:16]
                else:
                    rec[12:16] = tsp[s][:4]
                rec[21] = 1 if x["half"] == 0 and (s == 0 or tsy[s] != tsy[s - 1]) else 0
            j = i + 1 if x["half"] == 0 else i - 1
            if i == 0 and x["half"] == 1 and lab_id[x["phone"]] == pu:
                rec[19] = U[u, 19]
            elif i == len(gu) - 1 and x["half"] == 0 and lab_id[x["phone"]] == pv:
                rec[19] = U[u + 1, 19]
            elif 0 <= j < len(gu) and gu[j]["phone"] == x["phone"]:
                rec[19] = int(np.clip(round(LEN_A * np.log(x["dur_ms"] + gu[j]["dur_ms"] + 1) + LEN_B), 1, 255))
            new_uid = int(uid_map[u]) + 1 + i
            rec[0:4] = np.frombuffer(struct.pack("<I", new_uid), np.uint8)
            rec[6:8] = np.frombuffer(struct.pack("<H", e_ms + x["start_ms"]), np.uint8)
            rec[10:12] = np.frombuffer(struct.pack("<H", x["dur_ms"]), np.uint8)
            rec[L["f0"]], rec[L["f0"] + 1], rec[L["f0"] + 2] = f0s[i]
            rec[L["pc"]] = lab_id[x["phone"]]
            rec[L["ctx"]:L["ctx"] + 4] = [full[pi - 2], full[pi - 1], full[pi + 1], full[pi + 2]]
            rec[L["flag_b"]] = 1
            recs.append(rec)
        new_info.append([(int(uid_map[u]) + 1 + i, x["phone"], x["half"]) for i, x in enumerate(g["units"])])
        pieces += [U[prev:u + 1], np.stack(recs)]
        prev = u + 1
        # the old U+1 continues the restored audio; the rest of the recording moves later
        U[u + 1, L["flag_b"]] = 1
        later = np.flatnonzero((fidx == fidx[u]) & (old > u))
        nl = lp[later] + (H - 40)
        lp[later] = nl
        U[later, 6], U[later, 7] = nl & 0xFF, nl >> 8
    pieces.append(U[prev:])
    NU = np.concatenate(pieces) if events else U
    N = len(NU)
    ids = np.arange(N, dtype="<u4")
    NU[:, 0:4] = ids.view(np.uint8).reshape(N, 4)
    ch = sub(R.get(b"unit"))
    R.set(b"unit", V.join_chunks([(t, NU.tobytes() if t == b"data" else b, pd) for t, b, pd in ch]))
    c = bytearray(R.get(b"cnts"))
    struct.pack_into("<I", c, 8, N)
    R.set(b"cnts", bytes(c))

    # ---- prsl ----
    a = np.frombuffer(R.get(b"prsl"), "<u4").copy()
    ng = int(a[0])
    groups, p = {}, 1
    order = []
    is_uid = np.zeros(len(a), bool)
    for _ in range(ng):
        cnt = int(a[p])
        is_uid[p + 2:p + 1 + cnt] = True
        order.append(int(a[p + 1]))
        groups[int(a[p + 1])] = (p + 2, cnt - 1)
        p += 1 + cnt
    m = is_uid & (a < n)
    a[m] = uid_map[a[m]]
    if gaps and not inert:
        lists = {k: a[s:s + c2].tolist() for k, (s, c2) in groups.items()}
        hp = lambda phn, half: hp_id[f"{phn}{half + 1}"]  # noqa: E731
        added = 0
        for g, info in zip(gaps, new_info):
            u = g["unit"]
            # the classes either side: the unit before the gap is whichever half precedes the first new unit, and the
            # unit after it whichever half follows the last
            first, last = info[0], info[-1]
            seqc = ([hp(labels[U[u, L["pc"]]], 1 if first[2] == 0 else 0)] + [hp(ph_, h_) for _, ph_, h_ in info]
                    + [hp(labels[U[u + 1, L["pc"]]], 0 if last[2] == 1 else 1)])
            for i, (nu, _, _) in enumerate(info):
                lc, cc, rc = seqc[i], seqc[i + 1], seqc[i + 2]
                for key in (lc * 10000 + cc * 100 + rc, WILD * 10000 + cc * 100 + rc, WILD * 10000 + cc * 100 + WILD):
                    lists.setdefault(key, []).append(nu)
                    added += 1
        body = [np.array([len(lists)], "<u4")]
        for key in sorted(lists):
            body.append(np.array([len(lists[key]) + 1, key] + lists[key], "<u4"))
        R.set(b"prsl", np.concatenate(body).tobytes())
        print(f"prsl: {added} memberships added, {len(lists) - ng} new lists")
    else:
        R.set(b"prsl", a.tobytes())

    # ---- ckls: span uids in place ----
    b = bytearray(R.get(b"ckls"))
    p = 4
    for _ in range(struct.unpack_from("<I", b, 0)[0]):
        p += 2 + struct.unpack_from("<H", b, p)[0]
        cnt = struct.unpack_from("<I", b, p)[0]
        p += 4
        for _ in range(cnt):
            p += 4
            p += 2 + struct.unpack_from("<H", b, p)[0]
            s0, s1 = struct.unpack_from("<II", b, p)
            struct.pack_into("<II", b, p, int(uid_map[s0]) if s0 < n else s0, int(uid_map[s1]) if s1 < n else s1)
            p += 8
            p += 2 + struct.unpack_from("<H", b, p)[0]
    R.set(b"ckls", bytes(b))

    # ---- hash ----
    if events:
        h = dict((t, bd) for t, bd, _ in sub(R.get(b"hash")))
        n_rows, n_cells = struct.unpack_from("<II", h[b"head"], 0)
        rows = np.frombuffer(h[b"rows"], "<u4")
        ka = np.frombuffer(h[b"cell"], "<u4", n_cells)
        kb = np.frombuffer(h[b"cell"], "<f4", n_cells, n_cells * 4)
        idx = np.flatnonzero(ka < n_rows)
        r = ka[idx].astype(np.int64)
        left = idx.astype(np.int64) - rows[r].astype(np.int64)
        ok = (left >= 0) & (left < n) & (r < n)
        rr, ll, cc = uid_map[r[ok]], uid_map[left[ok]], kb[idx[ok]]
        extra = []
        if not inert:
            for g, info in zip(gaps, new_info):
                chain = [int(uid_map[g["unit"]])] + [x[0] for x in info] + [int(uid_map[g["unit"] + 1])]
                extra += [(chain[i + 1], chain[i]) for i in range(len(chain) - 1)]
        rec = np.zeros(len(rr) + len(extra), dtype=[("r", "<u4"), ("l", "<u4"), ("c", "<f4")])
        rec["r"][:len(rr)], rec["l"][:len(rr)], rec["c"][:len(rr)] = rr, ll, cc
        for i, (x, y) in enumerate(extra):
            rec["r"][len(rr) + i], rec["l"][len(rr) + i], rec["c"][len(rr) + i] = x, y, 0.0
        with tempfile.TemporaryDirectory() as td:
            rec.tofile(f"{td}/pairs.bin")
            pr = subprocess.run([PACK, f"{td}/pairs.bin", str(max(n_rows, N + 1)), f"{td}/hash.bin"], capture_output=True, text=True, timeout=1800)
            print(f"hash: {len(rr)} pairs kept, {len(extra)} added; packer: {pr.stdout.strip()[-160:]} {pr.stderr.strip()[-160:]}")
            R.set(b"hash", Path(f"{td}/hash.bin").read_bytes())
    wr(out / f"{name}.vin", R.to_bytes())

    # ---- vdb ----
    ix = D.get(b"indx")
    parts, prev, grow = [], 0, []
    for g in gaps:
        u = g["unit"]
        e_u, s_v = int(old_st[u] + old_du[u]), int(old_st[u + 1])
        enc = ulaw_encode(audio[u].astype(np.int32), dec)
        if g["source"] == "file only" and g["hole_ms"] * 8 >= 160:
            assert bytes(enc[:160]) == dat[e_u:e_u + 160], "file-only gap does not re-encode to the file's own bytes"
        parts += [dat[prev:e_u], enc.tobytes()]
        prev = s_v
        grow.append((e_u, len(enc) - (s_v - e_u)))
    parts.append(dat[prev:])
    nd = b"".join(parts)
    nix = bytearray(ix)
    p = 4
    for _ in range(struct.unpack_from("<I", ix, 0)[0] + 1):
        if p + 6 > len(ix):
            break
        o = struct.unpack_from("<I", ix, p)[0]
        struct.pack_into("<I", nix, p, o + sum(d for e, d in grow if e < o))
        p += 6 + struct.unpack_from("<H", ix, p + 4)[0]
    D.set(b"indx", bytes(nix))
    D.set(b"data", nd)
    wr(out / f"{name}8.vdb", D.to_bytes())

    # ---- pitch marks ----
    pi_raw = (SRC / "tom8.pmindex").read_bytes()
    pidx = np.frombuffer(pi_raw, ">u4", (len(pi_raw) - 12) // 4, 12).reshape(-1, 2).astype(np.int64)
    pdat = np.frombuffer((SRC / "tom8.pmdata").read_bytes(), ">i2")
    ni, nd2, prev = [], [], 0
    for at, kind, g in events:
        ni.append(pidx[prev:at, 1])
        nd2.append(pdat[pidx[prev, 0]:pidx[at - 1, 0] + pidx[at - 1, 1]])
        if kind == "fill":
            ni.append(np.zeros(1, np.int64))
        else:
            wide, o_ = in_place(g["unit"], audio[g["unit"]])
            mk = marks_for(wide, 8000, [(o_ + 8 * x["start_ms"], o_ + 8 * (x["start_ms"] + x["dur_ms"])) for x in g["units"]])
            ni.append(np.array([len(z) for z in mk], np.int64))
            nd2.append(np.array([q for z in mk for q in z], ">i2"))
        prev = at
    ni.append(pidx[prev:, 1])
    nd2.append(pdat[pidx[prev, 0]:] if prev < len(pidx) else pdat[:0])
    cnts = np.concatenate(ni)
    offs = np.r_[0, np.cumsum(cnts)[:-1]]
    if not events:
        offs = pidx[:, 0]
    (out / f"{name}8.pmindex").write_bytes(pi_raw[:12] + np.stack([offs, cnts], 1).astype(">u4").tobytes())
    (out / f"{name}8.pmdata").write_bytes(np.concatenate(nd2).astype(">i2").tobytes() if events else pdat.tobytes())
    shutil.copyfile(SRC / "tom.vcf", out / f"{name}.vcf")
    (out / "build.json").write_text(json.dumps({"gaps": [{"rec": g["rec"], "after_old_uid": g["unit"], "k": g["k"], "hole_ms": g["hole_ms"],
                                                           "new_uids": [x[0] for x in info]} for g, info in zip(gaps, new_info)],
                                                "fillers": [{"before_old_uid": int(b_), "new_uid": int(uid_map[b_]) - 1} for b_ in fill],
                                                "position_changed": [[int(a_), int(z_)] for a_, z_, _ in flips], "inert": inert, "n_units": N}))
    print(f"wrote {out}: {N} units ({N - n} new)")
    if not gaps:
        same = {f"{name}.vin": "tom.vin", f"{name}8.vdb": "tom8.vdb", f"{name}8.pmindex": "tom8.pmindex", f"{name}8.pmdata": "tom8.pmdata"}
        for a_, b_ in same.items():
            print(f"   {a_} == {b_}: {(out / a_).read_bytes() == (SRC / b_).read_bytes()}")


if __name__ == "__main__":
    main()
