"""P6 of the restore plan: a NEW recording added to a built Tom voice. For audio 2.1.5 plays that no retail recording
holds (piece_units.py: restore/pieces/NAME.json + .npy, cut from a clean NOAA clip). Nothing existing is overwritten:
the voice of SRC_DIR (tom_restore_build.py's output, with its 16 kHz file) is read, OUT_DIR is written.
  the recording   a new file name sorting after every existing one, file id = the next free one; its audio is the
                  piece with 20 ms of the clip kept either side, appended at the END of both audio files
  its units       go in just before the LAST recording's first unit (unit 0 and the last unit stay where the engine
                  expects them); an odd count gets one unreachable zero-length filler unit after them so that every
                  later unit keeps its odd/even position. Only the last recording's units get new numbers.
  a new record    starts as a copy of a retail unit of the same sound and half with the nearest length; set from
                  the piece: file, start, length, pitch bytes, sound, neighbouring sounds, position bytes and
                  syllable-start byte (the clip's own target features), length code; it continues its predecessor
                  (not the first one), context cost 0
  prsl, hash      the new units join their own-context candidate lists (appended) and get zero-cost pairs along the
                  recording only: no pair into or out of it, so stock 3.0.5 output cannot change
  pitch marks     the pitch period where voiced, 68 samples where not
  16 kHz          the piece as expanded for the ear test (hole_restore16.py's 16k_1_piece.wav), pads upsampled
-> OUT_DIR/NAME.vin, NAME8.vdb, NAME16.vdb, NAME8.pmindex/.pmdata, NAME.vcf, uid_map.npy (retail uid -> new uid),
   uid_map_from_src.npy (SRC_DIR uid -> new uid), build.json (SRC's, renumbered, plus "pieces")
  source tom_env.sh; python tom_piece_build.py SRC_DIR OUT_DIR PIECE [--name tomnoaa] [--piece16 WAV] [--rec-name zz_noaa_PIECE]"""
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sg

sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")
sys.path.insert(0, "/home/wags/Documents/Speechify/en-US/crysmara/build_tools")
import vb_vin as V  # noqa: E402
from spz import decode_entry, encode_entry  # noqa: E402

import sp_side  # noqa: E402
from tom_choice import FE, arg  # noqa: E402
from tom_decode import fe_struct  # noqa: E402
from tom_restore_build import LEN_A, LEN_B, PACK, f0_bytes, marks_for, rd, sub, ulaw_encode, ulaw_tables, wr  # noqa: E402

PIECES = Path("/home/wags/ctmp/s2lab/restore/pieces")
WAV = Path("/mnt/d/__crs/wayback_by_speaker/tom")
PAD = 160  # 20 ms at 8 kHz kept either side, as every retail fragment has


def main():
    src, out, piece = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    name = arg("--name", "tomnoaa")
    rec_name = arg("--rec-name", f"zz_noaa_{piece}")
    out.mkdir(parents=True, exist_ok=True)
    P = json.loads((PIECES / f"{piece}.json").read_text())
    pcm = np.load(PIECES / f"{piece}.npy").astype(np.int16)
    H, units = P["ms"], P["units"]
    k = len(units)
    assert len(pcm) == 8 * H and sum(x["dur_ms"] for x in units) == H

    src_map = np.load(src / "uid_map.npy")
    R = V.Riff(rd(src / f"{name}.vin"))
    ver, data = V.unit_version(R)
    L = V.UNIT_LAYOUT[ver]
    S = L["size"]
    n = len(data) // S
    U = np.frombuffer(data, np.uint8).reshape(n, S).copy()
    u16 = lambda o: U[:, o].astype(np.int64) | (U[:, o + 1].astype(np.int64) << 8)  # noqa: E731
    fidx, dur = u16(4), u16(10)
    lb = next(b for t, b, _ in sub(R.get(b"ccos")) if t == b"labl")
    labels, p = [], 4
    for _ in range(struct.unpack_from("<I", lb, 0)[0]):
        ln = struct.unpack_from("<H", lb, p)[0]
        labels.append(lb[p + 2:p + 2 + ln].decode("latin-1").rstrip("\0"))
        p += 2 + ln
    lab_id = {s: i for i, s in enumerate(labels) if s}

    # ---- feat: half-phone ids, and the new file name ----
    feat = R.get(b"feat")
    p, hp_id, new_feat, file_id = 0, {}, None, None
    while p < len(feat):
        kl = struct.unpack_from("<H", feat, p)[0]
        key = feat[p + 2:p + 2 + kl]
        cnt = struct.unpack_from("<I", feat, p + 2 + kl)[0]
        q = p + 6 + kl
        ents = []
        for _ in range(cnt):
            nl = struct.unpack_from("<H", feat, q)[0]
            ents.append((feat[q + 2:q + 2 + nl], struct.unpack_from("<I", feat, q + 2 + nl)[0]))
            q += 6 + nl
        if key == b"name":
            hp_id = {a.decode("latin-1").rstrip("\0"): b for a, b in ents}
        if key == b"filename":
            term = ents[0][0][-1:] == b"\0"
            nm = rec_name.encode("latin-1") + (b"\0" if term else b"")
            assert all(nm > a for a, _ in ents), "the new recording's name must sort after every existing one"
            file_id = max(b for _, b in ents) + 1
            entry = struct.pack("<H", len(nm)) + nm + struct.pack("<I", file_id)
            new_feat = feat[:p + 2 + kl] + struct.pack("<I", cnt + 1) + feat[p + 6 + kl:q] + entry + feat[q:]
        p = q
    assert new_feat is not None and file_id == int(fidx.max()) + 1, (file_id, int(fidx.max()))
    R.set(b"feat", new_feat)
    WILD = len(hp_id)

    # ---- where the units go ----
    u0 = int(np.flatnonzero(fidx == fidx[-1])[0])
    first_odd = units[0]["half"] == 0  # a first half sits on an odd uid (the unit before the piece, a second half, is even)
    lead_fill = (u0 % 2 == 1) != first_odd
    n_fill = (k + (1 if lead_fill else 0)) % 2
    tot_new = k + (1 if lead_fill else 0) + n_fill
    assert tot_new % 2 == 0
    new_uid = [u0 + (1 if lead_fill else 0) + i for i in range(k)]
    fill_uid = ([u0] if lead_fill else []) + ([u0 + (1 if lead_fill else 0) + k] if n_fill else [])
    b2c = np.arange(n) + np.where(np.arange(n) >= u0, tot_new, 0)
    left, resume = int(src_map[P["left_unit"]]), int(src_map[P["resume_unit"]])
    print(f"{piece}: {H} ms, {k} units -> uids {new_uid[0]}..{new_uid[-1]}, filler {fill_uid}; file {rec_name} id {file_id}; the last recording's "
          f"{n - u0} units move up by {tot_new}; played after unit {left} ({labels[U[left, L['pc']]]}), the voice resumes at {resume} ({labels[U[resume, L['pc']]]})")

    # ---- audio ----
    y, sr = sf.read(WAV / f"{P['ref_stem']}.wav", dtype="float32")
    assert sr == 8000
    if y.ndim > 1:
        y = y.mean(axis=1)
    a = P["a"]
    cut = lambda i, j: np.clip(np.round(y[i:j] * P["gain"] * 32768), -32768, 32767).astype(np.int16)  # noqa: E731
    assert np.array_equal(cut(a, a + 8 * H), pcm), "the piece's audio is not where piece.json says"
    file8 = np.r_[cut(a - PAD, a), pcm, cut(a + 8 * H, a + 8 * H + PAD)]
    wide, o_ = np.r_[cut(a - 800, a), pcm, cut(a + 8 * H, a + 8 * H + 800)].astype(np.int32), 800
    spans8 = [(o_ + 8 * x["start_ms"], o_ + 8 * (x["start_ms"] + x["dur_ms"])) for x in units]
    f0s = f0_bytes(wide, 8000, spans8)
    marks = marks_for(wide, 8000, spans8)

    # ---- unit records ----
    st = fe_struct(FE / f"{P['ref_stem']}.fe")
    s0 = units[0]["slot"]
    assert [st[x["slot"] // 2][0] for x in units] == [x["phone"] for x in units], "the clip's front-end file no longer has the piece's sounds at its slots"
    tsp = sp_side.load(P["ref_stem"], st)
    tsy = sp_side.syllables(tsp)
    ph_at = lambda i: lab_id[st[i][0]]  # noqa: E731
    recs = []
    for i, x in enumerate(units):
        s, pc = x["slot"], lab_id[x["phone"]]
        pool = np.flatnonzero((U[:, L["pc"]] == pc) & ((np.arange(n) % 2 == 1) == (x["half"] == 0)) & (dur > 0) & (fidx < fidx[-1]))
        rec = U[pool[np.argmin(np.abs(dur[pool] - x["dur_ms"]))]].copy()
        rec[4:6] = np.frombuffer(struct.pack("<H", file_id), np.uint8)
        rec[6:8] = np.frombuffer(struct.pack("<H", 20 + x["start_ms"]), np.uint8)
        rec[10:12] = np.frombuffer(struct.pack("<H", x["dur_ms"]), np.uint8)
        if tsp[s] is not None:
            rec[12:16] = tsp[s][:4]
            rec[21] = 1 if x["half"] == 0 and (s == 0 or tsy[s] != tsy[s - 1]) else 0
        j = i + 1 if x["half"] == 0 else i - 1
        whole = x["dur_ms"] + units[j]["dur_ms"] if 0 <= j < k and units[j]["phone"] == x["phone"] else 2 * x["dur_ms"]
        rec[19] = int(np.clip(round(LEN_A * np.log(whole + 1) + LEN_B), 1, 255))
        rec[L["f0"]], rec[L["f0"] + 1], rec[L["f0"] + 2] = f0s[i]
        rec[L["pc"]] = pc
        pi = s // 2
        rec[L["ctx"]:L["ctx"] + 4] = [ph_at(pi - 2), ph_at(pi - 1), ph_at(pi + 1), ph_at(pi + 2)]
        rec[L["flag_b"]] = 0 if i == 0 else 1
        rec[L["ccost"]] = 0
        recs.append(rec)

    def filler(like, pos_ms):
        r = like.copy()
        r[6:8] = np.frombuffer(struct.pack("<H", pos_ms), np.uint8)
        r[10:12] = 0
        r[L["flag_b"]] = 0
        r[L["ccost"]] = 100
        return r

    block = ([filler(recs[0], 20)] if lead_fill else []) + recs + ([filler(recs[-1], 20 + H)] if n_fill else [])
    NU = np.concatenate([U[:u0], np.stack(block), U[u0:]])
    N = len(NU)
    NU[:, 0:4] = np.arange(N, dtype="<u4").view(np.uint8).reshape(N, 4)
    ch = sub(R.get(b"unit"))
    R.set(b"unit", V.join_chunks([(t, NU.tobytes() if t == b"data" else b, pd) for t, b, pd in ch]))
    c = bytearray(R.get(b"cnts"))
    struct.pack_into("<I", c, 8, N)
    R.set(b"cnts", bytes(c))

    # ---- prsl ----
    a_ = np.frombuffer(R.get(b"prsl"), "<u4").copy()
    ng = int(a_[0])
    groups, p = {}, 1
    is_uid = np.zeros(len(a_), bool)
    for _ in range(ng):
        cnt = int(a_[p])
        is_uid[p + 2:p + 1 + cnt] = True
        groups[int(a_[p + 1])] = (p + 2, cnt - 1)
        p += 1 + cnt
    m = is_uid & (a_ < n)
    a_[m] = b2c[a_[m]]
    lists = {key: a_[s:s + c2].tolist() for key, (s, c2) in groups.items()}
    hp = lambda phn, half: hp_id[f"{phn}{half + 1}"]  # noqa: E731
    seqc = ([hp(P["left_sound"], P["left_half"])] + [hp(x["phone"], x["half"]) for x in units] + [hp(P["right_sound"], P["right_half"])])
    added = 0
    for i, nu in enumerate(new_uid):
        lc, cc, rc = seqc[i], seqc[i + 1], seqc[i + 2]
        for key in (lc * 10000 + cc * 100 + rc, WILD * 10000 + cc * 100 + rc, WILD * 10000 + cc * 100 + WILD):
            lists.setdefault(key, []).append(nu)
            added += 1
    body = [np.array([len(lists)], "<u4")]
    for key in sorted(lists):
        body.append(np.array([len(lists[key]) + 1, key] + lists[key], "<u4"))
    R.set(b"prsl", np.concatenate(body).tobytes())
    print(f"prsl: {added} memberships added, {len(lists) - ng} new lists")

    # ---- ckls ----
    b = bytearray(R.get(b"ckls"))
    p = 4
    for _ in range(struct.unpack_from("<I", b, 0)[0]):
        p += 2 + struct.unpack_from("<H", b, p)[0]
        cnt = struct.unpack_from("<I", b, p)[0]
        p += 4
        for _ in range(cnt):
            p += 4
            p += 2 + struct.unpack_from("<H", b, p)[0]
            z0, z1 = struct.unpack_from("<II", b, p)
            struct.pack_into("<II", b, p, int(b2c[z0]) if z0 < n else z0, int(b2c[z1]) if z1 < n else z1)
            p += 8
            p += 2 + struct.unpack_from("<H", b, p)[0]
    R.set(b"ckls", bytes(b))

    # ---- hash ----
    h = dict((t, bd) for t, bd, _ in sub(R.get(b"hash")))
    n_rows, n_cells = struct.unpack_from("<II", h[b"head"], 0)
    rows = np.frombuffer(h[b"rows"], "<u4")
    ka = np.frombuffer(h[b"cell"], "<u4", n_cells)
    kb = np.frombuffer(h[b"cell"], "<f4", n_cells, n_cells * 4)
    idx = np.flatnonzero(ka < n_rows)
    r = ka[idx].astype(np.int64)
    lf = idx.astype(np.int64) - rows[r].astype(np.int64)
    ok = (lf >= 0) & (lf < n) & (r < n)
    rr, ll, cc_ = b2c[r[ok]], b2c[lf[ok]], kb[idx[ok]]
    extra = [(new_uid[i + 1], new_uid[i]) for i in range(k - 1)]
    rec = np.zeros(len(rr) + len(extra), dtype=[("r", "<u4"), ("l", "<u4"), ("c", "<f4")])
    rec["r"][:len(rr)], rec["l"][:len(rr)], rec["c"][:len(rr)] = rr, ll, cc_
    for i, (x_, y_) in enumerate(extra):
        rec["r"][len(rr) + i], rec["l"][len(rr) + i], rec["c"][len(rr) + i] = x_, y_, 0.0
    with tempfile.TemporaryDirectory() as td:
        rec.tofile(f"{td}/pairs.bin")
        pr = subprocess.run([PACK, f"{td}/pairs.bin", str(max(n_rows, N + 1)), f"{td}/hash.bin"], capture_output=True, text=True, timeout=3600)
        print(f"hash: {len(rr)} pairs kept, {len(extra)} added; packer: {pr.stdout.strip()[-160:]} {pr.stderr.strip()[-160:]}")
        R.set(b"hash", Path(f"{td}/hash.bin").read_bytes())
    wr(out / f"{name}.vin", R.to_bytes())

    # ---- 8 kHz audio: appended, a new index entry before the closing one ----
    def add_index(ix, at_off, end_off):
        cnt = struct.unpack_from("<I", ix, 0)[0]
        p, last = 4, None
        for _ in range(cnt):
            last = p
            p += 6 + struct.unpack_from("<H", ix, p + 4)[0]
        assert p == len(ix) and struct.unpack_from("<H", ix, last + 4)[0] == 0, "the index does not end with its closing entry"
        nm = rec_name.encode("latin-1")
        return struct.pack("<I", cnt + 1) + ix[4:last] + struct.pack("<IH", at_off, len(nm)) + nm + struct.pack("<IH", end_off, 0)

    D = V.Riff(rd(src / f"{name}8.vdb"))
    dat = D.get(b"data")
    enc = ulaw_encode(file8.astype(np.int32), ulaw_tables()).tobytes()
    D.set(b"indx", add_index(D.get(b"indx"), len(dat), len(dat) + len(enc)))
    D.set(b"data", dat + enc)
    wr(out / f"{name}8.vdb", D.to_bytes())

    # ---- pitch marks ----
    pi_raw = (src / f"{name}8.pmindex").read_bytes()
    pidx = np.frombuffer(pi_raw, ">u4", (len(pi_raw) - 12) // 4, 12).reshape(-1, 2).astype(np.int64)
    pdat = np.frombuffer((src / f"{name}8.pmdata").read_bytes(), ">i2")
    assert len(pidx) == n and (pidx[1:, 0] == pidx[:-1, 0] + pidx[:-1, 1]).all()
    blk_cnt = ([0] if lead_fill else []) + [len(z) for z in marks] + ([0] if n_fill else [])
    cnts = np.r_[pidx[:u0, 1], blk_cnt, pidx[u0:, 1]]
    offs = np.r_[0, np.cumsum(cnts)[:-1]]
    at = int(pidx[u0, 0])
    nd = np.r_[pdat[:at], np.array([q for z in marks for q in z], ">i2"), pdat[at:]]
    (out / f"{name}8.pmindex").write_bytes(pi_raw[:12] + np.stack([offs, cnts], 1).astype(">u4").tobytes())
    (out / f"{name}8.pmdata").write_bytes(nd.astype(">i2").tobytes())

    # ---- 16 kHz audio ----
    # a 16 kHz version from an ear test if there is one, else the 8 kHz audio upsampled: tom_piece16.py replaces it
    # with the expander's output either way
    p16 = Path(arg("--piece16", f"/home/wags/ctmp/s2lab/listen_holes/tier1/{piece}/16k_1_piece.wav"))
    up = lambda v: np.clip(np.round(sg.resample_poly(v.astype(np.float64), 2, 1)), -32768, 32767).astype(np.int16)  # noqa: E731
    if p16.exists():
        z, sr16 = sf.read(p16, dtype="int16")
        assert sr16 == 16000 and abs(len(z) - 16 * H) <= 8, (sr16, len(z))
        z = np.r_[z, np.zeros(max(0, 16 * H - len(z)), np.int16)][:16 * H]
    else:
        z = up(pcm)
    file16 = np.r_[up(file8[:PAD]), z, up(file8[-PAD:])]
    assert len(file16) == 2 * len(file8)
    blob = encode_entry(file16, [(0, len(file16))])
    assert np.array_equal(np.asarray(decode_entry(blob), np.int16), file16), "the 16 kHz entry does not decode back"
    D16 = V.Riff(rd(src / f"{name}16.vdb"))
    d16 = D16.get(b"data")
    assert d16[:4] == b"SPZ1"
    n16, tot = struct.unpack_from("<II", d16, 4)
    tab = d16[12:12 + 8 * n16]
    blobs = d16[12 + 8 * n16:]
    D16.set(b"indx", add_index(D16.get(b"indx"), tot, tot + 2 * len(file16)))
    D16.set(b"data", b"SPZ1" + struct.pack("<II", n16 + 1, tot + 2 * len(file16)) + tab + struct.pack("<II", len(blobs), len(blob)) + blobs + blob)
    wr(out / f"{name}16.vdb", D16.to_bytes())

    for f in (f"{name}.vcf", f"{name}.s2r"):
        if (src / f).exists():
            shutil.copyfile(src / f, out / f)
    np.save(out / "uid_map.npy", b2c[src_map].astype(np.int64))
    np.save(out / "uid_map_from_src.npy", b2c.astype(np.int64))
    bj = json.loads((src / "build.json").read_text())
    for g in bj.get("gaps", []):
        g["new_uids"] = [int(b2c[u]) for u in g["new_uids"]]
    for f in bj.get("fillers", []):
        f["new_uid"] = int(b2c[f["new_uid"]])
    # what clip labels say on the piece's slots: its own units, except where the piece only repeats a unit of the voice
    fill_units = [int(src_map[x["truth_unit"]]) if "truth_unit" in x else u for x, u in zip(units, new_uid)]
    bj.setdefault("pieces", []).append({"name": piece, "rec_name": rec_name, "file_id": int(file_id), "new_uids": new_uid, "fill_units": fill_units,
                                        "fillers": fill_uid, "after_unit": left,
                                        "resume_unit": resume, "ref_stem": P["ref_stem"], "slots": [x["slot"] for x in units], "from_voice": str(src)})
    bj["n_units"] = N
    (out / "build.json").write_text(json.dumps(bj))
    print(f"wrote {out}: {N} units ({N - n} new); 8 kHz audio + {len(enc)} bytes, 16 kHz entry {len(blob)} bytes")


if __name__ == "__main__":
    main()
