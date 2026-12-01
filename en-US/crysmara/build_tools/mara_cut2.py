"""Physical, vendor-shaped cut of a native voice to the units it plays (how SpeechWorks cut its own recordings):
every kept span becomes its own VDB entry "<entry>~c<j>", unit records are re-pointed (file_idx +4, local_pos +6 ms)
into the new entries, the feat "filename" list and the VDB indx are rebuilt, and units that are cut get 1 ms at the
end of the previous unit's entry (unreachable, safe for anything that walks the whole inventory, and no false
recording ends for the engine's WsolaUnit batcher; README.md, "The size cut"). Uids are unchanged.
  keep  usage set (mara_usage.py, --min-count) + every uid in the voice's .s2m / .s2x + uid 0 and the last uid;
        a centre-only prsl group (92, c, 92) that would empty keeps its first 3 members
  VIN   unit / feat re-pointed; prsl filtered; anchors holding a cut uid removed (mara_cut.py helpers); the join
        hash is left as is: rebuild it with spfy_vb_build --s4-only on the cut voice
  VDB   span = kept units' [local_pos - PRE, local_pos + dur + POST] ms (what the engine reads), merged per entry;
        <stem>8.vdb u-law 8 kHz (bytes copied from the voice's own 8 kHz VDB; vendor format),
        <stem>16.vdb SPZ lossless from the PCM16 VDB (spfy), and with --ulaw16 <stem>16u.vdb u-law 16 kHz (vendor)
  python mara_cut2.py VOICE_DIR USAGE.npz OUT_PARENT [--pre 11] [--post 21] [--min-count 1] [--ulaw16]"""
import struct
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, r"/home/wags/Documents/Speechify/spfy/tools")
from gen_pitchmarks_real import load_vin_plain, parse_unit_table, vin_chunks  # noqa: E402
from mara_cut import (TAG_SPZ, read_ckls, read_cklx, read_prsl, table_uids, write_ckls, write_cklx,  # noqa: E402
                      write_prsl)
from n6_agree import arg  # noqa: E402
from n6_map import DUMP  # noqa: E402
from skin_bake import ulaw_encode, vdb_parts, xor  # noqa: E402
from spz import encode_entry  # noqa: E402
from vin_transplant import riff_chunks  # noqa: E402


def read_feat(b):
    """[(key, [(name, id), ...] or raw entry bytes)] in file order"""
    out, p = [], 0
    while p < len(b):
        kl = struct.unpack_from("<H", b, p)[0]
        key = b[p + 2:p + 2 + kl]
        p += 2 + kl
        n = struct.unpack_from("<I", b, p)[0]
        p += 4
        ents = []
        for _ in range(n):
            nl = struct.unpack_from("<H", b, p)[0]
            ents.append((b[p + 2:p + 2 + nl], struct.unpack_from("<I", b, p + 2 + nl)[0]))
            p += 2 + nl + 4
        out.append((key, ents))
    return out


def write_feat(groups):
    o = bytearray()
    for key, ents in groups:
        o += struct.pack("<H", len(key)) + key + struct.pack("<I", len(ents))
        for nm, i in ents:
            o += struct.pack("<H", len(nm)) + nm + struct.pack("<I", i)
    return bytes(o)


def write_vdb(path, tpl_chunks, tpl_buf, names, blobs, fmt_payload=None, data_override=None):
    offs, o = [], 0
    for b in blobs:
        offs.append(o)
        o += len(b)
    ix = bytearray(struct.pack("<I", len(names) + 1))
    for nm, off in zip(names, offs):
        ix += struct.pack("<IH", off, len(nm)) + nm
    ix += struct.pack("<IH", o, 0)
    data = data_override if data_override is not None else b"".join(blobs)
    body = bytearray(b"WAVE")
    for fcc, off, sz in tpl_chunks:
        payload = tpl_buf[off:off + sz]
        if fcc == b"indx":
            payload = bytes(ix)
        elif fcc == b"data":
            payload = data
        elif fcc == b"fmt " and fmt_payload is not None:
            payload = fmt_payload
        body += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    Path(path).write_bytes(xor(b"RIFF" + struct.pack("<I", len(body)) + bytes(body)))
    return o


def spz_job(a):
    if len(a) == 3:
        k, x, qstep = a
    else:
        k, x = a
        qstep = 1
    return k, encode_entry(x, [(0, len(x))], qstep=qstep)


def main():
    vd, usage, parent = Path(sys.argv[1]), np.load(sys.argv[2]), Path(sys.argv[3])
    stem = vd.name
    out = parent / stem
    out.mkdir(parents=True, exist_ok=True)
    pre, post = int(arg("--pre", "11")), int(arg("--post", "21"))
    # Speechify 3.0.5 reads a unit's VDB entry index as a SIGNED 16-bit value ("invalid feature index", feature
    # filename): more than 32,767 entries and it renders nothing. Kept spans closer than this many ms in one recording
    # share an entry, gap audio included.
    merge_gap = int(arg("--merge-gap", "0"))
    rows = subprocess.run([DUMP, "--index", str(vd / f"{stem}.vin")], capture_output=True, text=True,
                          check=True).stdout.splitlines()[1:]
    idx = np.array([[int(c) for c in ln.split("\t")[1:4]] for ln in rows], dtype=np.int64)
    n_units = len(idx)
    keep = np.zeros(n_units, bool)
    sel = usage["counts"] >= int(arg("--min-count", "1"))
    keep[np.clip(usage["uids"][sel], 0, n_units - 1)] = True
    extra = table_uids(vd / f"{stem}.s2m") | table_uids(vd / f"{stem}.s2x")
    keep[[u for u in extra if u < n_units]] = True
    keep[0] = keep[n_units - 1] = True

    buf = load_vin_plain(vd / f"{stem}.vin")
    chunks = riff_chunks(buf)
    ch = {f.decode("latin-1"): p for f, p in chunks}
    groups = read_prsl(ch["prsl"])
    newg = {}
    for key, g in groups.items():
        f = [u for u in g if keep[u]]
        if not f and key // 10000 == 92 and key % 100 == 92:
            f = g[:3]
            keep[f] = True
        if f:
            newg[key] = f
    ck, ck_tail = read_ckls(ch["ckls"])
    cx, cx_tail = read_cklx(ch["cklx"])
    for gi in range(2):
        recs = ck[gi][2]
        remap, nr = {}, []
        for k, r in enumerate(recs):
            if all(keep[u] for u in range(r[1], min(r[2], n_units - 1) + 1)):
                remap[k] = len(nr)
                nr.append(r)
        ck[gi][2] = nr
        cx[gi][1] = [[key, [remap[p] for p in posts if p in remap]] for key, posts in cx[gi][1]
                     if any(p in remap for p in posts)]
    print(f"{n_units} units; keep {keep.sum()} ({keep.mean():.1%}); prsl {len(groups)} -> {len(newg)} groups; "
          f"anchors word {len(ck[0][2])} syl {len(ck[1][2])}", flush=True)

    feat = read_feat(ch["feat"])
    fi_key = next(i for i, (k, _) in enumerate(feat) if k == b"filename")
    old_names = {i: nm for nm, i in feat[fi_key][1]}
    by_name = {}
    v8buf, v8ch, e8 = vdb_parts(vd / f"{stem}8.vdb")
    v16buf, v16ch, e16 = vdb_parts(vd / f"{stem}16.vdb")
    for nm in old_names.values():
        by_name[nm] = None
    span_of = {}
    for u in np.nonzero(keep)[0]:
        fi, lp, du = idx[u]
        span_of.setdefault(int(fi), []).append((max(0, int(lp) - pre), int(lp) + int(du) + post, int(u)))
    e8i = {n.encode("latin-1"): i for i, (_, n) in enumerate(e8) if n}
    e16i = {n.encode("latin-1"): i for i, (_, n) in enumerate(e16) if n}
    d8 = next(o for f, o, s in v8ch if f == b"data")
    d16 = next(o for f, o, s in v16ch if f == b"data")
    new_names, b8, b16, new_pos, ent_ms = [], [], [], {}, []
    for fi in sorted(span_of, key=lambda f: old_names[f]):
        nm = old_names[fi]
        i8, i16 = e8i[nm], e16i[nm]
        len_ms = (e16[i16 + 1][0] - e16[i16][0]) // 32
        merged = []
        for s, e, u in sorted(span_of[fi]):
            e = min(e, len_ms)
            if merged and s <= merged[-1][1] + merge_gap:
                merged[-1][1] = max(merged[-1][1], e)
                merged[-1][2].append(u)
            else:
                merged.append([s, e, [u]])
        for j, (s, e, us) in enumerate(merged):
            new_fi = len(new_names)
            new_names.append(nm + b"~c%03d" % j)
            ent_ms.append(e - s)
            b8.append(v8buf[d8 + e8[i8][0] + s * 8:d8 + e8[i8][0] + e * 8])
            b16.append(v16buf[d16 + e16[i16][0] + s * 32:d16 + e16[i16][0] + e * 32])
            for u in us:
                new_pos[u] = (new_fi, int(idx[u][1]) - s)
    order = sorted(range(len(new_names)), key=lambda k: new_names[k])
    rank = {k: r for r, k in enumerate(order)}
    names_sorted = [new_names[k] for k in order]
    b8 = [b8[k] for k in order]
    b16 = [b16[k] for k in order]
    feat[fi_key] = (b"filename", [(new_names[k], rank[k]) for k in order])

    _, _, rs, uoff, _ = parse_unit_table(buf, *vin_chunks(buf)["unit"])
    vb = bytearray(buf)
    # v100008 (jill layout): dur_like +0x0A, flag_b +0x1C. A cut unit gets 1 ms inside the entry of the unit before
    # it (at that unit's end), and flag_b (natural continuation from uid - 1) is cleared wherever the unit or its
    # predecessor is cut. ⚠ NOT entry 0: the engine's WsolaUnit batcher (SWIttsUSel FUN_08e92450 / FUN_08e917a0)
    # treats a unit whose uid+1 lives in another entry as recording-final and lets it absorb the trailing pause pair
    # (n_units-2, n_units-1), read out of ITS entry -- past the end of a cut entry (README.md, "The size cut").
    assert rs == 30, f"unit stride {rs}: only the 100008 layout is handled"
    park = (0, 0)
    for u in range(n_units):
        p = uoff + u * rs
        if u in new_pos:
            fi, lp = new_pos[u]
            struct.pack_into("<HH", vb, p + 4, rank[fi], lp)
            if u == 0 or (u - 1) not in new_pos:
                vb[p + 0x1C] = 0
            du = struct.unpack_from("<H", vb, p + 0x0A)[0]
            park = (fi, min(lp + du, max(0, ent_ms[fi] - 1), 0xFFFF))
        else:
            struct.pack_into("<HH", vb, p + 4, rank[park[0]] if new_names else 0, park[1])
            struct.pack_into("<H", vb, p + 0x0A, 1)
            vb[p + 0x1C] = 0
    unit_payload = None
    for fcc, payload in riff_chunks(bytes(vb)):
        if fcc == b"unit":
            unit_payload = payload
    repl = {"prsl": write_prsl(newg), "ckls": write_ckls(ck, ck_tail), "cklx": write_cklx(cx, cx_tail),
            "feat": write_feat(feat), "unit": unit_payload}
    body = bytearray(buf[8:12])
    for fcc, payload in chunks:
        payload = repl.get(fcc.decode("latin-1"), payload)
        body += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    (out / f"{stem}.vin").write_bytes(xor(b"RIFF" + struct.pack("<I", len(body)) + bytes(body)))
    n8 = write_vdb(out / f"{stem}8.vdb", v8ch, v8buf, names_sorted, b8)
    spz_qstep = int(arg("--spz-qstep", "1"))
    pcm = [np.frombuffer(b, dtype="<i2") for b in b16]
    if spz_qstep > 1:
        from spz import _get_fast_lib
        _get_fast_lib()
    jobs = [(k, x, spz_qstep) for k, x in enumerate(pcm)] if spz_qstep > 1 else list(enumerate(pcm))
    with ProcessPoolExecutor(22) as ex:
        coded = dict(ex.map(spz_job, jobs, chunksize=32))
    blobs = [coded[k] for k in range(len(pcm))]
    tab = bytearray()
    o = 0
    for blob in blobs:
        tab += struct.pack("<II", o, len(blob))
        o += len(blob)
    tot = sum(len(b) for b in b16)
    if spz_qstep == 1:
        spzdata = b"SPZ1" + struct.pack("<II", len(blobs), tot) + bytes(tab) + b"".join(blobs)
    else:
        spzdata = b"SPZ2" + struct.pack("<III", len(blobs), tot, spz_qstep) + bytes(tab) + b"".join(blobs)
    fmt16 = next(v16buf[o:o + s] for f, o, s in v16ch if f == b"fmt ")
    write_vdb(out / f"{stem}16.vdb", v16ch, v16buf, names_sorted, b16,
              fmt_payload=struct.pack("<H", TAG_SPZ) + fmt16[2:], data_override=spzdata)
    if "--ulaw16" in sys.argv:
        # the voice's own 8 kHz u-law header (tag 7: the vendor's u-law banks), rate and byte rate set to 16 kHz;
        # tom16.vdb's header is linear PCM (tag 1), which made the engine read u-law bytes as PCM16 (half the audio)
        fmt8 = next(v8buf[o:o + s] for f, o, s in v8ch if f == b"fmt ")
        fmtu = fmt8[:4] + struct.pack("<II", 16000, 32000) + fmt8[12:]
        ul = [ulaw_encode(x.astype(np.float64)).tobytes() for x in pcm]
        write_vdb(out / f"{stem}16u.vdb", v8ch, v8buf, names_sorted, ul, fmt_payload=fmtu)
    np.save(out / "keep.npy", np.nonzero(keep)[0])
    sizes = {p.name: p.stat().st_size / 1e6 for p in out.iterdir() if p.suffix in (".vin", ".vdb")}
    print(f"kept audio {tot / 32000 / 3600:.2f} h in {len(names_sorted)} entries; " +
          ", ".join(f"{k} {v:.1f} MB" for k, v in sorted(sizes.items())))


if __name__ == "__main__":
    main()
