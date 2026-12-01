"""A second restore input folder: everything of restore/p0 plus the gaps taken from ScanSoft / RealSpeak
(gap_from_inventory.py, restore/p0_inventory). The first folder and the voice built from it stay as they are.
-> /home/wags/ctmp/s2lab/restore_b/p0 (links to the existing gap audio, the new audio, p0.json with the new rows
   accepted). Then: hole_units.py restore_b/p0  and  S215_RST=restore_b tom_restore_build.py restore_b/voice/all
  python restore_b_setup.py"""
import json
import shutil
from pathlib import Path

A = Path("/home/wags/ctmp/s2lab/restore")
B = Path("/home/wags/ctmp/s2lab/restore_b")


def main():
    (B / "p0").mkdir(parents=True, exist_ok=True)
    rows = json.loads((A / "p0" / "p0.json").read_text())
    new = {(r["rec"], r["unit"]): r for r in json.loads((A / "p0_inventory" / "rows.json").read_text()) if r["status"] == "ok"}
    for f in (A / "p0").glob("*.npy"):
        if not (B / "p0" / f.name).exists():
            (B / "p0" / f.name).symlink_to(f)
    for r in rows:
        n = new.get((r["rec"], r["unit"]))
        if n is None:
            continue
        shutil.copyfile(A / "p0_inventory" / f"{r['rec']}_{r['unit']}.npy", B / "p0" / f"{r['rec']}_{r['unit']}.npy")
        r.update({"status": "ok", "source": n["inventory"], "hole": n["hole"], "hole_true": n["hole_true"],
                  "was": r["status"], "inventory": {k: n[k] for k in ("h_ms_measured", "c_left", "c_right", "pad_l", "pad_r", "gain") if k in n}})
        print(f"{r['rec']} after unit {r['unit']}: accepted from {n['inventory']}, {r['hole'] / 8:.1f} ms (was: {r['was']})")
    (B / "p0" / "p0.json").write_text(json.dumps(rows))
    print(f"{sum(r['status'] == 'ok' for r in rows)} of {len(rows)} gaps accepted in {B / 'p0'}")


if __name__ == "__main__":
    main()
