"""Call every read-only API route through Flask's test client for a few voices and print status + size, so a broken
route shows up before the page does. A voice with a 16 kHz bank also has its recording, unit and span audio read from
that bank (and checked to be 16 kHz); a voice without the bank or without a Speechify 2 model must be refused cleanly
when a run asks for it (no engine is started for that).
  python viz/check_api.py [lang/name ...]"""
import io
import json
import sys
import wave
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


def wav_rate(body):
    try:
        with wave.open(io.BytesIO(body)) as w:
            return w.getframerate()
    except (wave.Error, EOFError):
        return None


def main():
    c = A.app.test_client()
    voices = sys.argv[1:] or ["en-US/tom", "es-MX/javier", "es-MX/paulina", "fr-CA/felix", "en-US/jill"]
    print("voices:", [v["id"] for v in c.get("/api/voices").get_json()])
    bad = 0
    for vid in voices:
        print(f"--- {vid}")
        rec = None
        opts = {}
        for r in ROUTES:
            resp = c.get(r + ("&" if "?" in r else "?") + "voice=" + vid)
            ok = resp.status_code == 200
            bad += not ok
            body = resp.get_data()
            note = ""
            if r.startswith("/api/vdb/recordings?per_page") and ok:
                rec = resp.get_json()["items"][0]["name"]
            if r == "/api/voice/overview" and ok:
                opts = resp.get_json().get("synth") or {}
                note = f"synth options {json.dumps(opts)}"
            if not ok:
                note = body[:160].decode("utf-8", "replace")
            print(f"   {resp.status_code} {len(body):9d}  {r}  {note}")
        rv = A.V.get(A.PROJ_ROOT, vid)
        uid = 1001
        span = f"{uid}-{uid + 3}" if rv and uid + 3 < rv.n and rv.file_idx[uid] == rv.file_idx[uid + 3] else f"{uid}-{uid}"
        banks = [("", None)]
        if opts.get("vdb16"):
            banks.append((f"vdb={opts['vdb16']}", 16000))
        for q, want in banks:
            for r in (f"/api/recording/{rec}?marks=1", f"/api/vdb/waveform/{rec}", f"/api/vdb/audio/{rec}.wav", f"/api/vdb/unit_audio/{uid}.wav",
                      f"/api/vdb/span_audio/{span}.wav", f"/api/vin/recording_tokens/{rec}", f"/api/vin/units_for_recording/{rec}"):
                if q and not r.startswith("/api/vdb/"):
                    continue
                url = r + ("&" if "?" in r else "?") + (q + "&" if q else "") + "voice=" + vid
                resp = c.get(url)
                ok = resp.status_code == 200
                note = ""
                if ok and want and r.endswith(".wav"):
                    got = wav_rate(resp.get_data())
                    ok = got == want
                    note = f"{got} Hz"
                elif ok and want and "/waveform/" in r:
                    got = resp.get_json().get("sample_rate")
                    ok = got == want
                    note = f"{got} Hz, {resp.get_json().get('total_samples')} samples"
                bad += not ok
                print(f"   {resp.status_code} {len(resp.get_data()):9d}  {r}{' ' + q if q else ''}  {note}{'' if ok else '  FAIL'}")
        # a run the voice cannot do is refused before spfy starts
        refusals = []
        if not opts.get("vdb16"):
            refusals.append({"k16": True})
        if not opts.get("s215"):
            refusals.append({"s2m": True})
        for body in refusals:
            resp = c.post("/api/synth", json=dict(body, text="Test.", voice=vid))
            ok = resp.status_code == 400
            bad += not ok
            print(f"   {resp.status_code}            POST /api/synth {json.dumps(body)} refused: {resp.get_json().get('error')}{'' if ok else '  FAIL'}")
    print("status:", json.dumps(c.get("/api/synth/stream/status").get_json()))
    print(f"{bad} failing routes")


if __name__ == "__main__":
    main()
