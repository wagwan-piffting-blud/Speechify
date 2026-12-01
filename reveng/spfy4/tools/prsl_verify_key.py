"""Confirm center_hp == hp_class, using the derivation already in the tree.

The convention was never actually unknown -- `voice/phone_order.h` documents
it and says it was verified byte-exact against a 169,579-entry Frida dump:

    hp_class(uid) = labl_to_feat[unit[uid].phone_center] * 2 + (uid & 1)

Two things my guesses got wrong, both stated right there: the phone index is
PERMUTED between the feat half-phone table and the ccos/labl table, and the
half side is the PARITY OF THE UNIT ID -- units are stored as consecutive
(left-half, right-half) pairs -- not the `is_first_half` byte, "which means
something else".

If center_hp == hp_class for every (group, unit) pair, the prsl key is fully
understood and a generator can be written.

    python prsl_verify_key.py
"""
from pathlib import Path

import numpy as np

VIN = Path(r"/home/wags/Documents/Speechify/en-US/tom/tom.vin")
XOR, STRIDE, PC_OFF = 0xCE, 29, 0x14


def chunks(buf, start, end):
    out = {}
    i = start
    while i + 8 <= end:
        cid = buf[i:i + 4].tobytes()
        sz = int.from_bytes(buf[i + 4:i + 8].tobytes(), "little")
        out.setdefault(cid, (i + 8, sz))
        i += 8 + sz + (sz & 1)
    return out


def feat_keys(raw, off, size):
    """-> {key: [names by stored_id]}. Layout in vin_units.load_units()."""
    blob = raw[off:off + size].tobytes()
    out, p = {}, 0
    while p + 2 <= len(blob):
        klen = int.from_bytes(blob[p:p + 2], "little")
        p += 2
        if p + klen + 4 > len(blob):
            break
        key = blob[p:p + klen].decode("latin1", "replace")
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
        if got:
            m = max(s for s, _ in got)
            arr = [""] * (m + 1)
            for sid, nm in got:
                arr[sid] = nm
            out[key] = arr
    return out


raw = np.fromfile(str(VIN), dtype=np.uint8) ^ XOR
top = chunks(raw, 12, len(raw))
for cid, (o, sz) in list(top.items()):
    if cid == b"LIST":
        for k, v in chunks(raw, o + 4, o + sz).items():
            top.setdefault(k, v)

fo, fsz = top[b"feat"]
feats = feat_keys(raw, fo, fsz)
print("feat keys:", ", ".join(f"{k}({len(v)})" for k, v in feats.items()))

# feat["name"] holds half-phone variants aa1/aa2/...; strip the trailing
# digit to recover the PHONE order.
names = feats.get("name") or feats.get("names")
if not names:
    raise SystemExit("no 'name' key in feat")
phones_feat = []
for nm in names:
    if not nm:
        continue
    base = nm[:-1] if nm and nm[-1] in "12" else nm
    if base not in phones_feat:
        phones_feat.append(base)
print(f"feat phone order ({len(phones_feat)}): {phones_feat[:12]} ...")

# ccos carries the labl table.
co, csz = top[b"ccos"]
sub = chunks(raw, co, co + csz)
print("ccos sub-chunks:", ", ".join(c.decode("latin1") for c in sub))
labl = None
for cid, (o, sz) in sub.items():
    if cid == b"labl":
        blob = raw[o:o + sz].tobytes()
        parts = [b.decode("latin1", "replace") for b in blob.split(b"\x00")]
        # Each entry carries a TRAILING control byte ('aa\x02', 'dx\x01',
        # 'p\x03') and two header entries precede the phones ('/', '\x02').
        # Strip both; labl index 0 is then 'aa'.
        labl = [p.rstrip("".join(chr(c) for c in range(32)))
                for p in parts[2:]]
        labl = [p for p in labl if p]
        break
if labl is None:
    raise SystemExit("no labl sub-chunk in ccos")
print(f"labl ({len(labl)}): {labl[:14]} ...")
# Sanity: the header in voice/phone_order.h says Tom's labl is NOT
# alphabetical -- it runs "ch dx d dh" and "el er en".
print(f"   labl[8:12] = {labl[8:12]}  (expect ch dx d dh)")

feat_index = {p: i for i, p in enumerate(phones_feat)}
labl_to_feat = np.full(len(labl) + 2, 255, dtype=np.int64)
for i, nm in enumerate(labl):
    if nm in feat_index:
        labl_to_feat[i] = feat_index[nm]
unmatched = [nm for nm in labl if nm not in feat_index]
print(f"labl entries with no feat phone: {unmatched}")

uo, usz = top[b"unit"]
do, dsz = chunks(raw, uo, uo + usz)[b"data"]
n_units = dsz // STRIDE
blk = raw[do:do + n_units * STRIDE].reshape(n_units, STRIDE)
pc = blk[:, PC_OFF].astype(np.int64)

uid = np.arange(n_units, dtype=np.int64)
hp_class = labl_to_feat[pc] * 2 + (uid & 1)

po, _ = top[b"prsl"]
gc = int.from_bytes(raw[po:po + 4].tobytes(), "little")
p = po + 4
cent, uids = [], []
for _ in range(gc):
    n = int.from_bytes(raw[p:p + 4].tobytes(), "little")
    key = int.from_bytes(raw[p + 4:p + 8].tobytes(), "little")
    nc = max(0, n - 1)
    c = np.frombuffer(raw[p + 8:p + 8 + 4 * nc].tobytes(),
                      dtype="<u4").astype(np.int64)
    c = c[c < n_units]
    cent.append(np.full(len(c), (key // 100) % 100, dtype=np.int64))
    uids.append(c)
    p += 8 + 4 * nc
cent = np.concatenate(cent)
uids = np.concatenate(uids)

pred = hp_class[uids]
acc = float((pred == cent).mean())
print(f"\n{len(uids)} (group, unit) pairs")
print(f"center_hp == labl_to_feat[phone_center]*2 + (uid&1): {acc:.6f}")
if acc > 0.9999:
    print("\n=> PRSL KEY FULLY UNDERSTOOD. A generator can be written.")
else:
    bad = np.nonzero(pred != cent)[0]
    print(f"   {len(bad)} mismatches; first few:")
    for i in bad[:10]:
        u = uids[i]
        print(f"     uid {u:6d} pc={pc[u]:2d} labl_to_feat={labl_to_feat[pc[u]]}"
              f" parity={u & 1} -> pred {pred[i]}, actual {cent[i]}")
