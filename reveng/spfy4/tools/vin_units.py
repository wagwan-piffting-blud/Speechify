"""Parse the VIN unit table so a VDB position can be turned into a UNIT ID.

`spfy_dump_voice --resolve` goes uid -> recording; recovering S4's selection
needs the inverse, and 169,579 CLI calls is not a route. This reads the
`unit` and `feat` chunks directly.

Record layout (from spfy/src/voice/unit_table.c): stride 29 for version
100006 (Tom/Jill/Javier/Felix), with a prefix common to every version --
    +0x00 u32 unit_id (equals the array index)
    +0x04 u16 file_idx
    +0x06 u16 local_pos   (ms)
    +0x0A u16 dur_like    (ms)
    +0x14 u8  phone_center
    +0x15 u8  is_first_half
The VIN is RIFF/svin, obfuscated against 0xCE like the VDB.
"""
import json
from pathlib import Path

import numpy as np

XOR = 0xCE
STRIDE = {100004: 23, 100005: 24, 100006: 29, 100007: 25, 100008: 30}
CACHE = Path(r"/home/wags/ctmp/spfy_vdb_cache")


def _chunks(buf, start, end):
    out = {}
    i = start
    while i + 8 <= end:
        cid = buf[i:i + 4].tobytes()
        sz = int.from_bytes(buf[i + 4:i + 8].tobytes(), "little")
        out[cid] = (i + 8, sz)
        i += 8 + sz + (sz & 1)
    return out


def load_units(vin_path):
    """-> (recarray of units, list of recording names indexed by file_idx)."""
    vin_path = Path(vin_path)
    CACHE.mkdir(parents=True, exist_ok=True)
    # keyed on size and mtime too: a rebuilt VIN with the same name must not get the old unit table
    st = vin_path.stat()
    tag = f"{vin_path.stem}.{st.st_size}.{st.st_mtime_ns}"
    npy = CACHE / f"{tag}.units.npy"
    jsn = CACHE / f"{tag}.feat.json"
    if npy.exists() and jsn.exists():
        return np.load(npy), json.loads(jsn.read_text())

    raw = np.fromfile(str(vin_path), dtype=np.uint8)
    raw ^= XOR
    if raw[:4].tobytes() != b"RIFF":
        raise SystemExit(f"{vin_path.name}: not RIFF after de-obfuscation")
    top = _chunks(raw, 12, len(raw))
    # LIST wrappers hold the real chunks; descend into any we find.
    for cid, (o, sz) in list(top.items()):
        if cid == b"LIST":
            top.update(_chunks(raw, o + 4, o + sz))

    if b"unit" not in top:
        raise SystemExit("no 'unit' chunk in VIN")
    uo, usz = top[b"unit"]
    sub = _chunks(raw, uo, uo + usz)
    vo, _ = sub[b"vers"]
    version = int.from_bytes(raw[vo:vo + 4].tobytes(), "little")
    stride = STRIDE.get(version)
    if stride is None:
        raise SystemExit(f"unknown unit_table version {version}")
    do, dsz = sub[b"data"]
    n = dsz // stride
    blk = raw[do:do + n * stride].reshape(n, stride)

    def u16(off):
        return (blk[:, off].astype(np.uint32)
                | (blk[:, off + 1].astype(np.uint32) << 8))

    # Version-dependent tail offsets, from UNIT_LAYOUTS in unit_table.c.
    # 100006 (Tom/Jill/Javier/Felix): f0_start 0x10 with end/mid/ctx at
    # +1/+2/+3, phone_ctx[4] at 0x17, flag_b 0x1B, context_cost 0x1C.
    lay = {100004: (0x10, None, None, None),
           100005: (0x10, None, None, 0x17),
           100006: (0x10, 0x17, 0x1B, 0x1C),
           100007: (0x11, None, None, 0x18),
           100008: (0x11, 0x18, 0x1C, 0x1D)}[version]
    f0o, ctxo, flago, cco = lay

    units = np.zeros(n, dtype=[
        ("file_idx", "u2"), ("local_pos", "u2"), ("dur_like", "u2"),
        ("phone_center", "u1"), ("is_first_half", "u1"),
        ("f0_start", "u1"), ("f0_end", "u1"), ("f0_mid", "u1"),
        ("f0_ctx", "u1"), ("flag_b", "u1"), ("context_cost", "u1"),
        ("sp_syl_in_phrase", "u1"), ("sp_syl_type", "u1"),
        ("sp_word_in_phrase", "u1"), ("sp_syl_in_word", "u1")])
    units["file_idx"] = u16(0x04)
    units["local_pos"] = u16(0x06)
    units["dur_like"] = u16(0x0A)
    units["sp_syl_in_phrase"] = blk[:, 0x0C]
    units["sp_syl_type"] = blk[:, 0x0D]
    units["sp_word_in_phrase"] = blk[:, 0x0E]
    units["sp_syl_in_word"] = blk[:, 0x0F]
    units["phone_center"] = blk[:, 0x14]
    units["is_first_half"] = blk[:, 0x15]
    units["f0_start"] = blk[:, f0o]
    units["f0_end"] = blk[:, f0o + 1]
    units["f0_mid"] = blk[:, f0o + 2]
    units["f0_ctx"] = blk[:, f0o + 3]
    if flago is not None:
        units["flag_b"] = blk[:, flago]
    if cco is not None:
        units["context_cost"] = blk[:, cco]

    # feat chunk (spfy/src/voice/feat_table.c):
    #     u16 key_len; char[key_len] key
    #     u32 entry_count
    #     per entry: u16 name_len; char[name_len] name; u32 stored_id
    # CRITICAL: unit.file_idx is the STORED_ID, not the positional index.
    # They coincide at the first and last entry, so a naive positional
    # lookup passes boundary checks and is wrong in the middle --
    # positional[3869] is 'news27_076' (stored_id 3969) while stored_id
    # 3869 is 'news26_067'.
    names = []
    if b"feat" in top:
        fo, fsz = top[b"feat"]
        blob = raw[fo:fo + fsz].tobytes()
        p = 0
        while p + 2 <= len(blob):
            klen = int.from_bytes(blob[p:p + 2], "little")
            p += 2
            if p + klen + 4 > len(blob):
                break
            key = blob[p:p + klen]
            p += klen
            cnt = int.from_bytes(blob[p:p + 4], "little")
            p += 4
            got = []
            for _ in range(cnt):
                if p + 2 > len(blob):
                    break
                nlen = int.from_bytes(blob[p:p + 2], "little")
                p += 2
                if p + nlen + 4 > len(blob):
                    break
                nm = blob[p:p + nlen].decode("latin1", "replace")
                p += nlen
                sid = int.from_bytes(blob[p:p + 4], "little")
                p += 4
                got.append((sid, nm))
            if key == b"filename" and got:
                m = max(s for s, _ in got)
                names = [""] * (m + 1)
                for sid, nm in got:
                    names[sid] = nm
                break

    np.save(npy, units)
    jsn.write_text(json.dumps(names))
    return units, names


def build_lookup(units):
    """file_idx -> (sorted local_pos array, uid array)."""
    order = np.lexsort((units["local_pos"], units["file_idx"]))
    fi = units["file_idx"][order]
    lp = units["local_pos"][order]
    idx = {}
    bounds = np.searchsorted(fi, np.arange(fi.max() + 2))
    for f in range(len(bounds) - 1):
        a, b = bounds[f], bounds[f + 1]
        if b > a:
            idx[f] = (lp[a:b], order[a:b])
    return idx


def uid_at(lookup, units, file_idx, pos_ms, tol_ms=0):
    """UID whose [local_pos, local_pos+dur_like) covers pos_ms."""
    e = lookup.get(int(file_idx))
    if e is None:
        return None
    lp, uids = e
    j = int(np.searchsorted(lp, pos_ms, side="right")) - 1
    for k in (j, j - 1, j + 1):
        if 0 <= k < len(uids):
            u = int(uids[k])
            a = int(units["local_pos"][u])
            b = a + int(units["dur_like"][u])
            if a - tol_ms <= pos_ms < b + tol_ms:
                return u
    return None
