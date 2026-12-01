"""Cut a native voice to the units it plays (Speechify-style), losslessly coded. Uids, the unit table and indx
offsets are unchanged; cut units become unreachable and their audio is dropped.
  keep = usage set (mara_usage.py) + every uid in the voice's .s2m / .s2x + uid 0 and the last uid; a centre-only
         prsl group (92, c, 92) that would empty keeps its first 3 members (added to keep)
  VIN  prsl groups filtered to keep (empty exact / one-sided groups removed); _WORD_ / _SYL_ anchors whose span
       holds a cut uid removed from ckls and cklx (posting ids renumbered, keys stay sorted, empty keys removed);
       the join hash is NOT touched here (rebuild it with spfy_vb_build --s4-only on the cut VIN)
  VDB  <stem>16.vdb as SPZ (spz.py): per entry only the kept units' spans (PRE ms before, POST ms after: what the
       engine reads), zeros elsewhere
  python mara_cut.py VOICE_DIR USAGE.npz OUT_PARENT [--pre 11] [--post 21] [--min-count N] [--workers 22] [--no-vdb]"""
import re
import struct
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, r"/home/wags/Documents/Speechify/spfy/tools")
from gen_pitchmarks_real import load_vin_plain, parse_feat_filenames, vin_chunks  # noqa: E402
from n6_agree import arg  # noqa: E402
from n6_map import DUMP  # noqa: E402
from skin_bake import vdb_parts, xor  # noqa: E402
from spz import encode_entry  # noqa: E402
from vin_transplant import riff_chunks  # noqa: E402

TAG_SPZ = 0x535A


def read_prsl(pr):
    n_groups = struct.unpack_from("<I", pr, 0)[0]
    groups, p = {}, 4
    for _ in range(n_groups):
        n, key = struct.unpack_from("<II", pr, p)
        p += 8
        groups[key] = list(struct.unpack_from(f"<{n - 1}I", pr, p))
        p += 4 * (n - 1)
    return groups


def write_prsl(groups):
    body = bytearray(struct.pack("<I", len(groups)))
    for key in sorted(groups):
        g = groups[key]
        body += struct.pack("<II", len(g) + 1, key) + struct.pack(f"<{len(g)}I", *g)
    return bytes(body)


def read_ckls(b):
    p = 4
    groups = []
    for _ in range(struct.unpack_from("<I", b, 0)[0]):
        nl = struct.unpack_from("<H", b, p)[0]
        name = b[p + 2:p + 2 + nl]
        p += 2 + nl
        cnt = struct.unpack_from("<I", b, p)[0]
        p += 4
        unk0 = None
        recs = []
        if cnt:
            unk0 = b[p:p + 4]
            p += 4
        for k in range(cnt):
            tl = struct.unpack_from("<H", b, p)[0]
            text = b[p + 2:p + 2 + tl]
            p += 2 + tl
            s, e = struct.unpack_from("<II", b, p)
            p += 8
            fl = struct.unpack_from("<H", b, p)[0]
            fname = b[p + 2:p + 2 + fl]
            p += 2 + fl
            sep = None
            if k + 1 < cnt:
                sep = b[p:p + 4]
                p += 4
            recs.append([text, s, e, fname, sep])
        groups.append([name, unk0, recs])
    return groups, b[p:]


def write_ckls(groups, tail):
    out = bytearray(struct.pack("<I", len(groups)))
    for name, unk0, recs in groups:
        out += struct.pack("<H", len(name)) + name + struct.pack("<I", len(recs))
        if recs:
            out += unk0 or b"\0\0\0\0"
        elif not tail:
            out += b"\0\0\0\0"
        for k, (text, s, e, fname, sep) in enumerate(recs):
            out += struct.pack("<H", len(text)) + text + struct.pack("<II", s, e)
            out += struct.pack("<H", len(fname)) + fname
            if k + 1 < len(recs):
                out += sep if sep is not None else b"\0\0\0\0"
    return bytes(out) + tail


def read_cklx(b):
    p = 4
    groups = []
    for _ in range(struct.unpack_from("<I", b, 0)[0]):
        nl = struct.unpack_from("<H", b, p)[0]
        name = b[p + 2:p + 2 + nl]
        p += 2 + nl
        n = struct.unpack_from("<I", b, p)[0]
        p += 4
        ents = []
        for _ in range(n):
            kl = struct.unpack_from("<H", b, p)[0]
            key = b[p + 2:p + 2 + kl]
            p += 2 + kl
            npost = struct.unpack_from("<I", b, p)[0]
            p += 4
            ents.append([key, list(struct.unpack_from(f"<{npost}I", b, p))])
            p += 4 * npost
        groups.append([name, ents])
    return groups, b[p:]


def write_cklx(groups, tail):
    out = bytearray(struct.pack("<I", len(groups)))
    for name, ents in groups:
        out += struct.pack("<H", len(name)) + name + struct.pack("<I", len(ents))
        for key, posts in ents:
            out += struct.pack("<H", len(key)) + key + struct.pack("<I", len(posts))
            out += struct.pack(f"<{len(posts)}I", *posts)
    return bytes(out) + tail


def table_uids(path):
    """every uid named in an s2m / s2x table (fields after word prev next; '=' and signs ignored)"""
    if not path.exists():
        return set()
    out = set()
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.startswith("#"):
            continue
        for t in ln.split("#")[0].split()[3:]:
            if re.fullmatch(r"[+-]?\d+", t):
                out.add(abs(int(t)))
    return out


def encode_job(args):
    k, x, spans = args
    return k, encode_entry(x, spans)


def main():
    vd, usage, parent = Path(sys.argv[1]), np.load(sys.argv[2]), Path(sys.argv[3])
    stem = vd.name
    out = parent / stem
    out.mkdir(parents=True, exist_ok=True)
    # the engine reads W = 10 ms of pre-roll before a unit and 2W = 20 ms past it (spfy_synth.c decode_unit_samples)
    pre_ms, post_ms = int(arg("--pre", "11")), int(arg("--post", "21"))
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
    print(f"{n_units} units; keep {keep.sum()} ({keep.mean():.1%}) incl. {len(extra)} table uids", flush=True)

    buf = load_vin_plain(vd / f"{stem}.vin")
    chunks = riff_chunks(buf)
    ch = {f.decode("latin-1"): p for f, p in chunks}
    groups = read_prsl(ch["prsl"])
    newg, kept_back = {}, 0
    for key, g in groups.items():
        f = [u for u in g if keep[u]]
        if not f and key // 10000 == 92 and key % 100 == 92:
            f = g[:3]
            keep[f] = True
            kept_back += len(f)
        if f:
            newg[key] = f
    print(f"prsl: {len(groups)} -> {len(newg)} groups; {kept_back} units kept back for centre-only groups", flush=True)
    ck, ck_tail = read_ckls(ch["ckls"])
    cx, cx_tail = read_cklx(ch["cklx"])
    for gi in range(2):
        recs = ck[gi][2]
        alive = [all(keep[u] for u in range(s, min(e, n_units - 1) + 1)) for _, s, e, _, _ in recs]
        remap, nr = {}, []
        for k, (r, a) in enumerate(zip(recs, alive)):
            if a:
                remap[k] = len(nr)
                nr.append(r)
        ck[gi][2] = nr
        ents = []
        for key, posts in cx[gi][1]:
            p2 = [remap[p] for p in posts if p in remap]
            if p2:
                ents.append([key, p2])
        print(f"anchors {ck[gi][0].decode()}: {len(recs)} -> {len(nr)} postings, {len(cx[gi][1])} -> {len(ents)} keys",
              flush=True)
        cx[gi][1] = ents
    repl = {"prsl": write_prsl(newg), "ckls": write_ckls(ck, ck_tail), "cklx": write_cklx(cx, cx_tail)}
    body = bytearray(buf[8:12])
    for fcc, payload in chunks:
        payload = repl.get(fcc.decode("latin-1"), payload)
        body += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    (out / f"{stem}.vin").write_bytes(xor(b"RIFF" + struct.pack("<I", len(body)) + bytes(body)))
    np.save(out / "keep.npy", np.nonzero(keep)[0])
    if "--no-vdb" in sys.argv:
        return

    names = parse_feat_filenames(buf, *vin_chunks(buf)["feat"])
    vbuf, vch, ents = vdb_parts(vd / f"{stem}16.vdb")
    d = next(o for f, o, s in vch if f == b"data")
    fmt_off = next(o for f, o, s in vch if f == b"fmt ")
    entry_of = {n: i for i, (_, n) in enumerate(ents) if n}
    spans = [[] for _ in range(len(ents) - 1)]
    sps = 16
    for u in np.nonzero(keep)[0]:
        fi, lp, du = idx[u]
        e = entry_of.get(names[fi])
        if e is None:
            continue
        spans[e].append((max(0, (lp - pre_ms) * sps), (lp + du + post_ms) * sps))
    jobs = []
    for k in range(len(ents) - 1):
        a, b = ents[k][0], ents[k + 1][0]
        x = np.frombuffer(vbuf[d + a:d + b], dtype="<i2")
        merged = []
        for s, e in sorted(spans[k]):
            s, e = min(s, len(x)), min(e, len(x))
            if e <= s:
                continue
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        jobs.append((k, x.copy(), [(s, e - s) for s, e in merged]))
    blobs = [b""] * len(jobs)
    with ProcessPoolExecutor(int(arg("--workers", "22"))) as ex:
        for k, blob in ex.map(encode_job, jobs, chunksize=16):
            blobs[k] = blob
    tab = bytearray()
    o = 0
    for blob in blobs:
        tab += struct.pack("<II", o, len(blob))
        o += len(blob)
    pcm = ents[-1][0]
    data = b"SPZ1" + struct.pack("<II", len(blobs), pcm) + bytes(tab) + b"".join(blobs)
    vb = bytearray(b"WAVE")
    for fcc, off, sz in vch:
        payload = vbuf[off:off + sz]
        if fcc == b"data":
            payload = data
        elif fcc == b"fmt ":
            payload = struct.pack("<H", TAG_SPZ) + vbuf[off + 2:off + sz]
        vb += fcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
    (out / f"{stem}16.vdb").write_bytes(xor(b"RIFF" + struct.pack("<I", len(vb)) + bytes(vb)))
    kept_s = sum(n for _, _, sp in jobs for _, n in sp)
    print(f"VDB16: kept {kept_s / 16000 / 3600:.2f} h of {pcm / 2 / 16000 / 3600:.2f} h; "
          f"{len(data) / 1e6:.1f} MB coded (PCM16 of the kept spans {kept_s * 2 / 1e6:.1f} MB)", flush=True)


if __name__ == "__main__":
    main()
