"""Surgically re-add AT&T Mara's `vpq1_060.0` "for..." recording (`ef_fohr_20261015_123657`,
Crystal.dat `431644..431649`, `940..1490 ms` = `550 ms` pre-pausal `f ao r`) into CrysMara's
cut VDBs (`crysmara8.vdb` and `crysmara16.vdb`) and `crysmara.vin` at `uids 324182..324187`.

Why it was missing from the cut VDB:
  1. `crys_vpq1_060.0.txt` ("The pager number for Teresa McKnight...") had no comma after "for",
     so Speechify FE emitted unstressed 2-phone `f er` instead of `Crystal.dat`'s 3-phone `f ao r`,
     aligning `324182..324185` to `940..1250 ms` and orphaning `1250..1490 ms` (`240 ms` `/r/`).
  2. `mara_cut2.py` cut `324182..324196`, parking all of them at the end (`291 ms`) of entry
     `24631` (`crys_vpq1_060.0~c001`, which already holds `649..961 ms` of `crys_vpq1_060.0`!).

Surgical zero-side-effect restoration:
  - Extends ONLY entry `24631` (`crys_vpq1_060.0~c001`) from `[649..961 ms]` (`312 ms`) to
    `[649..1511 ms]` (`862 ms`, `1490 + 21 ms` WSOLA tail margin) from the uncut `rc/crysmara`
    8 kHz u-law and 16 kHz PCM16 (`SPZ2`, `qstep=12`) banks. All other `30,093` VDB entries keep
    their exact entry indices and encoded bytes untouched!
  - Repoints `uids 324182..324187` (`currently all dead/cut`) to the 6 unbroken half-phones
    `f_0, f_1, ao_0, ao_1, r_0, r_1` (`[291, 351, 411, 506, 601, 721]` ms, `dur = [60, 60, 95, 95, 120, 120]` ms)
    inside entry `24631`, and advances the parked cut units `324188..324196` from `291` to `841` ms
    to preserve `mara_cut2.py`'s WsolaUnit batcher invariant.
  - Verifies `spfy_vb_verify --expect-clean`, `vdb_overrun.py`, `s2m_verify.py --all`, and `spz_test.py`.
"""
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "/home/wags/Documents/Speechify/en-US/crysmara/build_tools")
sys.path.insert(0, "/home/wags/Documents/Speechify/reveng/spfy4/tools/voicebuild")

import spz
import vb_vin as V
from mara_cut2 import write_vdb
from skin_bake import vdb_parts

SHIP_VD = Path("/home/wags/Documents/Speechify/en-US/crysmara")
RC_VD = Path("/home/wags/ctmp/crysmara_rebuild_list/rc/crysmara")
BAK_DIR = Path("/home/wags/ctmp/s2lab/backups/crysmara_vdb_orig_20261204")
CLI = Path("/home/wags/ctmp/spfy_build_linux32/src/cli")
PY = Path("/home/wags/.venvs/speechify/bin/python")
BT = Path("/home/wags/Documents/Speechify/en-US/crysmara/build_tools")

TARGET_FI = 24631       # `crys_vpq1_060.0~c001` in cut VDB
RC_FI = 6132            # `crys_vpq1_060.0` in uncut RC VDB
SPAN_START_MS = 649     # Existing start of `crys_vpq1_060.0~c001` (unchanged!)
OLD_END_MS = 961        # Old end (`940 + 21`)
NEW_END_MS = 1511       # New end (`1490 + 21`, covering full `940..1490 ms` "for..." + 21ms post!)


def main():
    BAK_DIR.mkdir(parents=True, exist_ok=True)
    for fn in ("crysmara.vin", "crysmara8.vdb", "crysmara16.vdb"):
        bak_p = BAK_DIR / fn
        if not bak_p.exists():
            shutil.copy2(SHIP_VD / fn, bak_p)
            print(f"Backed up original {fn} -> {bak_p}", flush=True)

    # Always read from clean original backup so script is 100% idempotent!
    v8_orig, v8ch, e8 = vdb_parts(BAK_DIR / "crysmara8.vdb")
    v16_orig, v16ch, e16 = vdb_parts(BAK_DIR / "crysmara16.vdb")
    v8_rc, v8ch_rc, e8_rc = vdb_parts(RC_VD / "crysmara8.vdb")
    v16_rc, v16ch_rc, e16_rc = vdb_parts(RC_VD / "crysmara16.vdb")

    assert e8[TARGET_FI][1] == "crys_vpq1_060.0~c001", e8[TARGET_FI]
    assert e16[TARGET_FI][1] == "crys_vpq1_060.0~c001", e16[TARGET_FI]
    assert e8_rc[RC_FI][1] == "crys_vpq1_060.0", e8_rc[RC_FI]
    assert e16_rc[RC_FI][1] == "crys_vpq1_060.0", e16_rc[RC_FI]

    # 1. Rebuild `crysmara8.vdb` extending ONLY entry `24631` from 312 ms -> 862 ms!
    d8 = next(o for f, o, s in v8ch if f == b"data")
    d8_rc = next(o for f, o, s in v8ch_rc if f == b"data")
    n_ent = len(e8) - 1
    names_b = [nm.encode("latin-1") for _, nm in e8[:-1]]
    blobs8 = [v8_orig[d8 + e8[i][0]:d8 + e8[i + 1][0]] for i in range(n_ent)]
    assert blobs8[TARGET_FI] == v8_rc[d8_rc + e8_rc[RC_FI][0] + SPAN_START_MS * 8:d8_rc + e8_rc[RC_FI][0] + OLD_END_MS * 8]
    blobs8[TARGET_FI] = v8_rc[d8_rc + e8_rc[RC_FI][0] + SPAN_START_MS * 8:d8_rc + e8_rc[RC_FI][0] + NEW_END_MS * 8]
    write_vdb(SHIP_VD / "crysmara8.vdb", v8ch, v8_orig, names_b, blobs8)
    print(f"Updated crysmara8.vdb: entry {TARGET_FI} ({e8[TARGET_FI][1]}) {OLD_END_MS - SPAN_START_MS}ms -> {NEW_END_MS - SPAN_START_MS}ms "
          f"(+{len(blobs8[TARGET_FI]) - (OLD_END_MS - SPAN_START_MS) * 8} bytes)", flush=True)

    # 2. Rebuild `crysmara16.vdb` (`SPZ2`, `qstep=12`) re-encoding ONLY entry `24631`!
    d16 = next(o for f, o, s in v16ch if f == b"data")
    d16_sz = next(s for f, o, s in v16ch if f == b"data")
    d16_rc = next(o for f, o, s in v16ch_rc if f == b"data")
    spz_raw = v16_orig[d16:d16 + d16_sz]
    assert spz_raw[:4] == b"SPZ2", spz_raw[:4]
    n_spz, old_tot_pcm_bytes, qstep = struct.unpack_from("<III", spz_raw, 4)
    assert n_spz == n_ent, (n_spz, n_ent)

    data_base = 16 + n_ent * 8
    spz_blobs = []
    for i in range(n_ent):
        boff, blen = struct.unpack_from("<II", spz_raw, 16 + i * 8)
        spz_blobs.append(spz_raw[data_base + boff:data_base + boff + blen])

    pcm_new = np.frombuffer(
        v16_rc[d16_rc + e16_rc[RC_FI][0] + SPAN_START_MS * 32:d16_rc + e16_rc[RC_FI][0] + NEW_END_MS * 32],
        dtype="<i2",
    )
    assert len(pcm_new) == (NEW_END_MS - SPAN_START_MS) * 16
    old_blob_len = len(spz_blobs[TARGET_FI])
    spz_blobs[TARGET_FI] = spz.encode_entry(pcm_new, [(0, len(pcm_new))], qstep=qstep)

    # Virtual PCM16 byte lengths per entry for `indx` chunk
    pcm_lens = [e16[i + 1][0] - e16[i][0] for i in range(n_ent)]
    assert pcm_lens[TARGET_FI] == (OLD_END_MS - SPAN_START_MS) * 32
    pcm_lens[TARGET_FI] = (NEW_END_MS - SPAN_START_MS) * 32
    new_tot_pcm_bytes = sum(pcm_lens)
    assert new_tot_pcm_bytes - old_tot_pcm_bytes == (NEW_END_MS - OLD_END_MS) * 32

    tab = bytearray()
    cur_o = 0
    for bl in spz_blobs:
        tab += struct.pack("<II", cur_o, len(bl))
        cur_o += len(bl)
    new_spzdata = b"SPZ2" + struct.pack("<III", n_ent, new_tot_pcm_bytes, qstep) + bytes(tab) + b"".join(spz_blobs)

    # Pass virtual dummy slices of length `pcm_lens[i]` so `write_vdb` builds exact virtual PCM16 `indx` offsets!
    dummy_pcm_slices = [b"\0" * L for L in pcm_lens]
    write_vdb(SHIP_VD / "crysmara16.vdb", v16ch, v16_orig, names_b, dummy_pcm_slices, data_override=new_spzdata)
    print(f"Updated crysmara16.vdb (SPZ2 qstep={qstep}): entry {TARGET_FI} SPZ blob {old_blob_len} -> {len(spz_blobs[TARGET_FI])} bytes", flush=True)

    # 3. Update `crysmara.vin` unit records `324182..324187` + parked `324188..324196`!
    r_vin = V.Riff(V.read_encoded(BAK_DIR / "crysmara.vin"))
    ver, udata = V.unit_version(r_vin)
    assert ver == 100008
    ubuf = bytearray(udata)

    # Phone IDs in `crysmara.vin`: b=7, er=15, f=17, ao=3, r=33, pau=32
    # Calibrated F0 byte transfer (`0.0964 * Hz + 111.98`) measured on `crys_vpq1_060.0` `940..1490 ms`:
    #   f_0  (940..1000ms): unvoiced (0, 0, 0, 142)
    #   f_1 (1000..1060ms): unvoiced (0, 0, 0, 142)
    #   ao_0(1060..1155ms): 185 -> 174 -> 167 Hz => (130, 129, 128, 160)
    #   ao_1(1155..1250ms): 167 -> 166 -> 166 Hz => (128, 128, 128, 160)
    #   r_0 (1250..1370ms): 166 -> 163 -> 162 Hz => (128, 128, 128, 160)
    #   r_1 (1370..1490ms): 162 -> 164 -> 160 Hz => (128, 128, 127, 160)
    spec_6 = [
        # (uid, lp, dur, pc, is_fh, ctx4, f0_s, f0_m, f0_e, f0_c, pis)
        (324182, 940 - SPAN_START_MS,  60, 17, 1, bytes([7, 15, 3, 33]),   0,   0,   0, 142, 1),
        (324183, 1000 - SPAN_START_MS, 60, 17, 0, bytes([7, 15, 3, 33]),   0,   0,   0, 142, 1),
        (324184, 1060 - SPAN_START_MS, 95,  3, 0, bytes([15, 17, 33, 32]), 130, 129, 128, 160, 3),
        (324185, 1155 - SPAN_START_MS, 95,  3, 0, bytes([15, 17, 33, 32]), 128, 128, 128, 160, 3),
        (324186, 1250 - SPAN_START_MS, 120, 33, 0, bytes([17, 3, 32, 32]), 128, 128, 128, 160, 5),
        (324187, 1370 - SPAN_START_MS, 120, 33, 0, bytes([17, 3, 32, 32]), 128, 128, 127, 160, 5),
    ]
    base_324182 = V.unpack_unit(ubuf, 324182 * 30, ver)
    for uid, lp, dur, pc, is_fh, ctx4, fs, fm, fe, fc, pis in spec_6:
        rec = V.unpack_unit(ubuf, uid * 30, ver)
        rec["file_idx"] = TARGET_FI
        rec["local_pos"] = lp
        rec["dur_like"] = dur
        rec["u08"] = base_324182["u08"]
        rec["sp_syl_in_phrase"] = base_324182["sp_syl_in_phrase"]
        rec["sp_syl_type"] = base_324182["sp_syl_type"]
        rec["sp_word_in_phrase"] = base_324182["sp_word_in_phrase"]
        rec["sp_syl_in_word"] = base_324182["sp_syl_in_word"]
        rec["phone_in_syl"] = pis
        rec["f0_start"] = fs
        rec["f0_mid"] = fm
        rec["f0_end"] = fe
        rec["f0_context"] = fc
        rec["phone_center"] = pc
        rec["is_first_half"] = is_fh
        rec["phone_ctx"] = ctx4
        rec["flag_b"] = 1
        ubuf[uid * 30:(uid + 1) * 30] = V.pack_unit(rec, ver)

    # Advance parked cut units `324188..324196` to end of `324187` (`721 + 120 = 841 ms`)!
    new_park_lp = (1370 - SPAN_START_MS) + 120  # 841 ms (entry len is 862 ms -> 21 ms tail margin!)
    for uid in range(324188, 324197):
        rec = V.unpack_unit(ubuf, uid * 30, ver)
        assert rec["file_idx"] == TARGET_FI and rec["dur_like"] == 1
        rec["local_pos"] = new_park_lp
        rec["flag_b"] = 0
        ubuf[uid * 30:(uid + 1) * 30] = V.pack_unit(rec, ver)

    # Repack `unit` chunk preserving `vers` subchunk verbatim
    unit_subs = V.split_chunks(r_vin.get(b"unit"), 0, len(r_vin.get(b"unit")))
    new_unit_subs = [(t, bytes(ubuf) if t == b"data" else b, p) for t, b, p in unit_subs]
    r_vin.set(b"unit", V.join_chunks(new_unit_subs))
    V.write_encoded(SHIP_VD / "crysmara.vin", r_vin.to_bytes())
    print("Updated crysmara.vin: restored uids 324182..324187 (f ao r, 550ms) and parked 324188..324196 at 841ms.", flush=True)

    # 4. Run all verification gates!
    print("\nRunning verification gates on en-US/crysmara...", flush=True)
    r1 = subprocess.run([str(CLI / "spfy_vb_verify"), "--vin", str(SHIP_VD / "crysmara.vin"),
                         "--vdb", str(SHIP_VD / "crysmara8.vdb"), "--expect-clean"],
                        capture_output=True, text=True, check=True)
    print("  [spfy_vb_verify]", r1.stdout.strip().splitlines()[-1], flush=True)
    r2 = subprocess.run([str(PY), str(BT / "vdb_overrun.py"), str(SHIP_VD / "crysmara.vin"),
                         str(SHIP_VD / "crysmara8.vdb")],
                        capture_output=True, text=True, check=True)
    print("  [vdb_overrun]   ", r2.stdout.strip().splitlines()[-1], flush=True)
    r3 = subprocess.run([str(PY), str(BT / "s2m_verify.py"), str(SHIP_VD),
                         str(SHIP_VD / "crysmara.s2m"), "--all"],
                        capture_output=True, text=True, check=True)
    s3_out = (r3.stdout + "\n" + r3.stderr).strip()
    print("  [s2m_verify]    ", s3_out.splitlines()[-1] if s3_out else "OK (0 errors)", flush=True)
    r4 = subprocess.run([str(PY), str(BT / "spz_test.py"), str(SHIP_VD / "crysmara16.vdb"), "--n", "50"],
                        capture_output=True, text=True, check=True)
    s4_out = (r4.stdout + "\n" + r4.stderr).strip()
    print("  [spz_test]      ", s4_out.splitlines()[-1] if s4_out else "OK", flush=True)


if __name__ == "__main__":
    main()
