"""AT&T NV 5.1 Mara's played Crystal units for many texts: Donna cue texts from corpus.db in n6_scan.py's seeded
order, skipping the first SKIP (the scan's own sample), plus the TRAIN Wayback clips. Resumable.
  python att_trace_texts.py OUT.json [--skip 2000] [--n 3000] [--workers 12]
OUT.json {id: {"text": ..., "words": [[word, [[phone, half, unit], ...]], ...]}}  (id = cue_NNNN or the stem)"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from att_agree import att_words  # noqa: E402
from n6_agree import DONNA, ROWS, arg  # noqa: E402
from n6_scan import texts  # noqa: E402


def one(job):
    key, text = job
    try:
        return key, text, att_words(text)
    except Exception as e:
        return key, text, str(e)


def main():
    out = Path(sys.argv[1])
    skip, n = int(arg("--skip", "2000")), int(arg("--n", "3000"))
    ts, _ = texts(skip + n)
    jobs = [(f"cue_{i:05d}", t) for i, t in enumerate(ts) if i >= skip]
    stems = sorted({r["stem"] for r in json.loads(ROWS.read_text())})[0::2]
    jobs += [(s, (DONNA / f"{s}.txt").read_text(encoding="utf-8", errors="replace")) for s in stems]
    done = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    jobs = [j for j in jobs if j[0] not in done]
    print(f"{len(jobs)} to trace ({len(done)} already)", flush=True)
    bad = 0
    with ProcessPoolExecutor(int(arg("--workers", "12"))) as ex:
        for k, (key, text, w) in enumerate(ex.map(one, jobs, chunksize=4)):
            if isinstance(w, str):
                bad += 1
            else:
                done[key] = {"text": text, "words": w}
            if k % 250 == 0:
                print(f"  {k}/{len(jobs)} ({bad} failed)", flush=True)
                out.write_text(json.dumps(done), encoding="utf-8")
    out.write_text(json.dumps(done), encoding="utf-8")
    print(f"{len(done)} traced, {bad} failed -> {out}")


if __name__ == "__main__":
    main()
