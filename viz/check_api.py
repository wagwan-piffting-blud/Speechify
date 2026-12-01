"""Call every read-only API route through Flask's test client for a few voices and print status + size, so a broken
route shows up before the page does.
  python viz/check_api.py [lang/name ...]"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from viz import app as A  # noqa: E402

ROUTES = [
    "/api/voice/overview", "/api/vin/chunks", "/api/vin/list_info", "/api/vin/vers", "/api/vin/cnts", "/api/vin/unit_fields",
    "/api/vin/units?per_page=5", "/api/vin/units?after_hole=1&per_page=3", "/api/vin/unit/1001", "/api/vin/feat",
    "/api/vin/feat/values/name?per_page=4", "/api/vin/feat/filenames?per_page=3", "/api/vin/f0tr", "/api/vin/durt/0",
    "/api/vin/tree_summary/f0tr", "/api/vin/tree_summary/durt", "/api/vin/hash/stats", "/api/vin/hash/lookup?left=1000&right=1001",
    "/api/vin/hash/partners?uid=1001&limit=3", "/api/vin/mean", "/api/vin/hist", "/api/vin/prsl/stats", "/api/vin/prsl/lookup?uid=1001",
    "/api/vin/ccos", "/api/vin/ccos/matrix?hp=0&slot=1", "/api/vin/cklx?per_page=2", "/api/vin/ckls?per_page=2", "/api/vin/ckls?uid=1001",
    "/api/resolve?q=1001", "/api/vdb/recordings?per_page=3", "/api/vdb/recordings?q=uid:1001", "/api/vcf", "/api/synth/stream/status",
]


def main():
    c = A.app.test_client()
    voices = sys.argv[1:] or ["en-US/tom", "es-MX/javier", "es-MX/paulina", "fr-CA/felix", "en-US/jill"]
    print("voices:", [v["id"] for v in c.get("/api/voices").get_json()])
    bad = 0
    for vid in voices:
        print(f"--- {vid}")
        rec = None
        for r in ROUTES:
            resp = c.get(r + ("&" if "?" in r else "?") + "voice=" + vid)
            ok = resp.status_code == 200
            bad += not ok
            body = resp.get_data()
            note = ""
            if r.startswith("/api/vdb/recordings?per_page") and ok:
                rec = resp.get_json()["items"][0]["name"]
            if not ok:
                note = body[:160].decode("utf-8", "replace")
            print(f"   {resp.status_code} {len(body):9d}  {r}  {note}")
        for r in (f"/api/recording/{rec}?marks=1", f"/api/vdb/waveform/{rec}", f"/api/vdb/audio/{rec}.wav", "/api/vdb/unit_audio/1001.wav",
                  f"/api/vin/recording_tokens/{rec}", f"/api/vin/units_for_recording/{rec}"):
            resp = c.get(r + ("&" if "?" in r else "?") + "voice=" + vid)
            bad += resp.status_code != 200
            print(f"   {resp.status_code} {len(resp.get_data()):9d}  {r}")
    print("status:", json.dumps(c.get("/api/synth/stream/status").get_json()))
    print(f"{bad} failing routes")


if __name__ == "__main__":
    main()
