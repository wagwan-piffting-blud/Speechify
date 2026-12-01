"""The learned 2.1.5 selector as ONE file the engine loads, and the reference clips as flat files its checker reads.
  model   GOLDEN/bundle.npz (per-voice tables, tom_chain.py --golden) + the LightGBM models -> OUT.s215
  gold    GOLDEN/<stem>.npz -> GOLDEN/<stem>.gold
Model file, little-endian: "S215" u32 version(1) u32 n_entries u32 0, then n_entries x
  { char name[24], u32 type (0 u8, 1 i32, 2 f32, 3 f64, 4 bytes), u32 ndim, u32 dims[4], u64 offset, u64 bytes },
then the data, each entry starting on a multiple of 8. Tree models are entries of type 4 holding a packed model
(gbdt_pack.py): m_stay, m_entry, m_pair, m_unit, m_prop<k>.
Gold file: see write_gold() below; spfy/src/cli/spfy_s215_check.c reads it in the same order.
  python s215_pack.py model GOLDEN_DIR CHAIN_DIR PROPS_DIR OUT.s215
  python s215_pack.py gold GOLDEN_DIR"""
import json
import struct
import sys
from pathlib import Path

import numpy as np

from gbdt_pack import pack

TYPES = {"u8": 0, "i32": 1, "f32": 2, "f64": 3, "bytes": 4}
WEIGHTS = ("wE", "bL", "wU", "jtb", "jtc", "cw", "wP")
INT = ("cls", "ctx", "ecols", "f0_start", "f0_mid", "f0_end", "dur_like", "file_idx", "jt_left", "jt_ptr", "list_keys", "list_ptr", "list_units", "l2f",
       "curve_off", "curve_max", "pau", "K", "LA", "EXT", "nl", "NF", "O_BRK", "O_PROP", "NPROP")
OPT_INT = ("v2_flags", "K_alt", "K_prop", "M_unlisted", "P_unlisted", "short_alt")
F32 = ("T", "llr", "U", "uprops", "prop_sd", "acz", "phone_dur", "jt_cost")
OPT_F32 = ("j_end", "j_start")


def write_model(gd, chain, props, out):
    b = np.load(gd / "bundle.npz", allow_pickle=True)
    ent = []
    for k in INT + tuple(k for k in OPT_INT if k in b.files):
        v = np.atleast_1d(b[k]).astype(np.int64)
        assert len(v) == 0 or np.abs(v).max() < 2 ** 31, k
        ent.append((k, "i32", v.astype("<i4")))
    for k in F32 + tuple(k for k in OPT_F32 if k in b.files):
        assert b[k].dtype == np.float32, (k, b[k].dtype)
        ent.append((k, "f32", b[k].astype("<f4")))
    ent.append(("cont", "u8", b["cont"].astype(np.uint8)))
    if "keep" in b.files:
        ent.append(("keep", "u8", b["keep"].astype(np.uint8)))
    if "carrier" in b.files:
        ent.append(("carrier", "u8", b["carrier"].astype(np.uint8)))
    if "compat" in b.files:
        ent.append(("compat", "u8", b["compat"].astype(np.uint8)))
    assert b["sp"].min() >= 0 and b["sp"].max() < 16
    ent.append(("sp", "u8", b["sp"].astype(np.uint8)))
    ent.append(("curve", "f64", b["curve"].astype("<f8")))
    if "j_scal" in b.files:
        ent.append(("j_scal", "f64", b["j_scal"].astype("<f8")))
    w = json.loads(str(b["weights"]))
    if "wF" in w or "f0Gain" in w:
        w.setdefault("f0Gain", 1.0)
        w_keys = WEIGHTS + ("wJ", "wT", "wLow", "wLowFree", "wLowVoiced", "wF", "wFree", "f0Gain")
    elif "wLow" in w:
        w_keys = WEIGHTS + ("wJ", "wT", "wLow", "wLowFree", "wLowVoiced")
    elif "wT" in w:
        w_keys = WEIGHTS + ("wJ", "wT")
    elif "wJ" in w or "v2_flags" in b.files:
        w_keys = WEIGHTS + ("wJ",)
    else:
        w_keys = WEIGHTS
    ent.append(("weights", "f64", np.array([w.get(k, 0.0) for k in w_keys], "<f8")))
    ent.append(("labels", "bytes", "\0".join(str(x) for x in b["labels"]).encode("latin-1") + b"\0"))
    for nm in ("stay", "entry", "pair", "unit"):
        ent.append((f"m_{nm}", "bytes", pack((chain / f"{nm}.txt").read_text())))
    for k in range(int(b["NPROP"])):
        ent.append((f"m_prop{k}", "bytes", pack((props / f"prop{k}.txt").read_text())))
    head = 16 + 64 * len(ent)
    off, table, blobs = head + (-head) % 8, bytearray(), []
    for name, ty, v in ent:
        raw = v if isinstance(v, bytes) else np.ascontiguousarray(v).tobytes()
        dims = (len(raw),) if isinstance(v, bytes) else v.shape
        assert len(name) < 24 and len(dims) <= 4
        table += name.encode().ljust(24, b"\0") + struct.pack("<II4IQQ", TYPES[ty], len(dims), *(list(dims) + [0] * (4 - len(dims))), off, len(raw))
        blobs.append(raw + b"\0" * ((-len(raw)) % 8))
        off += len(blobs[-1])
    out.write_bytes(b"S215" + struct.pack("<III", 1, len(ent), 0) + bytes(table) + b"\0" * ((-head) % 8) + b"".join(blobs))
    print(f"{out}: {len(ent)} entries, {out.stat().st_size / 1e6:.1f} MB (tables {sum(len(x) for (n_, _, _), x in zip(ent, blobs) if not n_.startswith('m_')) / 1e6:.1f}, "
          f"selector models {sum(len(x) for (n_, _, _), x in zip(ent, blobs) if n_.startswith('m_') and 'prop' not in n_) / 1e6:.1f}, "
          f"learned-target models {sum(len(x) for (n_, _, _), x in zip(ent, blobs) if n_.startswith('m_prop')) / 1e6:.1f})")


def write_gold(npz, labels, nf):
    """"GOLD" u32 version(1) u32 NF u32 n_phones u32 n_stretch | i32 label[n] cat[n] phrase[n] edge[n] | f64 tg[2n*5] |
    f32 brk[n*16] | u32 NPROP NPX | f32 props[2n*NPROP] | f32 propx[2n*NPX] | per stretch: u32 n_slots, i32 slot[], i32 pick[],
    per slot: i32 valid, then if valid: i32 tgt[7], u32 n_cand, i32 cand[], f32 F[n_cand*NF], f64 z[], f32 look[n_cand*12], f32 e[],
    f32 uc[], u32 n_pairs, i32 pair_cand[], i32 pair_prev[], f32 pair_cost[], f32 pair_e[]"""
    d = np.load(npz, allow_pickle=True)
    lid = {nm: i for i, nm in enumerate(labels) if nm}
    n = len(d["st_name"])
    o = [b"GOLD", struct.pack("<IIII", 1, nf, n, int(d["n_stretch"]))]
    o.append(np.array([lid.get(str(x), -1) for x in d["st_name"]], "<i4").tobytes())
    for k in ("st_cat", "st_phrase", "st_edge"):
        o.append(d[k].astype("<i4").tobytes())
    o.append(d["tg"].astype("<f8").tobytes())
    o.append(d["brk"].astype("<f4").tobytes())
    assert d["tg"].shape == (2 * n, 5) and d["brk"].shape == (n, 16) and np.array_equal(d["brk"].astype(np.float32), d["brk"])
    o.append(struct.pack("<II", d["props"].shape[1], d["propx"].shape[1]))
    o.append(d["props"].astype("<f4").tobytes())
    o.append(d["propx"].astype("<f4").tobytes())
    for i in range(int(d["n_stretch"])):
        slots = d[f"{i}_slots"]
        o += [struct.pack("<I", len(slots)), slots.astype("<i4").tobytes(), d[f"{i}_picks"].astype("<i4").tobytes()]
        for k in range(len(slots)):
            if f"{i}_{k}_cand" not in d.files:
                o.append(struct.pack("<i", 0))
                continue
            cand, F = d[f"{i}_{k}_cand"], d[f"{i}_{k}_F"]
            assert F.shape == (len(cand), nf) and F.dtype == np.float32
            o += [struct.pack("<i", 1), d[f"{i}_{k}_tgt"].astype("<i4").tobytes(), struct.pack("<I", len(cand)), cand.astype("<i4").tobytes(), F.tobytes(),
                  d[f"{i}_{k}_z"].astype("<f8").tobytes(), d[f"{i}_{k}_look"].astype("<f4").tobytes(), d[f"{i}_{k}_e"].astype("<f4").tobytes(),
                  d[f"{i}_{k}_uc"].astype("<f4").tobytes()]
            if f"{i}_{k}_pair_cand" in d.files:
                pc = d[f"{i}_{k}_pair_cand"]
                o += [struct.pack("<I", len(pc)), pc.astype("<i4").tobytes(), d[f"{i}_{k}_pair_prev"].astype("<i4").tobytes(),
                      d[f"{i}_{k}_pair_cost"].astype("<f4").tobytes(), d[f"{i}_{k}_pair_e"].astype("<f4").tobytes()]
            else:
                o.append(struct.pack("<I", 0))
    out = npz.with_suffix(".gold")
    out.write_bytes(b"".join(o))
    print(f"{out.name}: {n} sounds, {int(d['n_stretch'])} stretches, {out.stat().st_size / 1e6:.0f} MB; tg {d['tg'].dtype}, props {d['props'].dtype}")


def main():
    gd = Path(sys.argv[2])
    if sys.argv[1] == "model":
        write_model(gd, Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
    else:
        b = np.load(gd / "bundle.npz", allow_pickle=True)
        for f in sorted(gd.glob("*.npz")):
            if f.name != "bundle.npz":
                write_gold(f, [str(x) for x in b["labels"]], int(b["NF"]))


if __name__ == "__main__":
    main()
