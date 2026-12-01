"""The text CRS was handed for each archive file crs-iem matched to its IEM product: the product through the
NWRWAVES port in /home/wags/Documents/wrs-main (ProductParse -> per segment headline + body -> PostProcess).
The intro, the county list and the "Repeating," line are office settings and are not rebuilt here.
Run with wrs-main's own python (its modules need its venv):
  /home/wags/Documents/wrs-main/venv/bin/python product_text.py OUT.json
  -> {"<State (ST)>/<file>": {"product_id": ..., "pil": ..., "segments": [text, ...]}}"""
import datetime
import json
import sqlite3
import sys

sys.path.insert(0, "/home/wags/Documents/wrs-main")
from modules.nwrwaves import parse, wording  # noqa: E402

DB = "/home/wags/Documents/crs-iem/data/crs_iem.db"


def main():
    db = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True)
    q = ("select m.path, p.product_id, p.pil, p.issued_utc, p.text from matches m join products p using(product_id) "
         "where m.method like 'accepted%'")
    out, bad = {}, 0
    for path, pid, pil, issued, text in db.execute(q):
        try:
            when = datetime.datetime.fromisoformat(issued.replace("Z", "+00:00"))
            prod = parse.parse_product(text, pil, when)
            segs = [wording.post_process(((s.headline or "") + "\n" + s.text.strip() + "\n").upper()).replace("\n", " ").strip() for s in prod.segments]
        except Exception as e:  # noqa: BLE001
            bad += 1
            if bad <= 5:
                print(f"skip {pid}: {type(e).__name__} {e}")
            continue
        out[path.split("synced\\", 1)[-1].replace("\\", "/")] = {"product_id": pid, "pil": pil, "segments": [s for s in segs if s]}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(out, f)
    print(f"{len(out)} files written, {bad} products the parser refused -> {sys.argv[1]}")


if __name__ == "__main__":
    main()
