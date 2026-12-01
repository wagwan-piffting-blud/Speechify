"""Round-trip test of spz.py on random VDB16 entries: whole entries and random span subsets must decode bit-exact
(zeros outside spans); reports the coded size against PCM16.
  python spz_test.py VDB16 [--n 20]"""
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from n6_agree import arg  # noqa: E402
from skin_bake import vdb_parts  # noqa: E402
from spz import decode_entry, encode_entry  # noqa: E402


def main():
    buf, chunks, ents = vdb_parts(Path(sys.argv[1]))
    d = next(o for f, o, s in chunks if f == b"data")
    spans = [(ents[i][0], ents[i + 1][0]) for i in range(len(ents) - 1) if ents[i][1]]
    rnd = random.Random(5)
    rnd.shuffle(spans)
    qstep = int(arg("--qstep", "1"))
    raw = cod = ok = 0
    sig2 = err2 = 0.0
    t0 = time.time()
    for a, b in spans[:int(arg("--n", "20"))]:
        x = np.frombuffer(buf[d + a:d + b], dtype="<i2").copy()
        n = len(x)
        for sp in ([(0, n)], sorted({(s, min(n - s, rnd.randint(50, 3000))) for s in
                                     sorted(rnd.sample(range(0, max(1, n - 50)), min(5, max(1, n - 50))))})):
            sp = [(s, ln) for s, ln in sp if ln > 0]
            merged = []
            for s, ln in sorted(sp):
                if merged and s <= merged[-1][0] + merged[-1][1]:
                    e = max(merged[-1][0] + merged[-1][1], s + ln)
                    merged[-1] = (merged[-1][0], e - merged[-1][0])
                else:
                    merged.append((s, ln))
            blob = encode_entry(x, merged, qstep=qstep)
            want = np.zeros(n, np.int16)
            mask = np.zeros(n, bool)
            for s, ln in merged:
                want[s:s + ln] = x[s:s + ln]
                mask[s:s + ln] = True
            got = decode_entry(blob, qstep=qstep)
            if qstep == 1:
                ok += np.array_equal(got, want)
            else:
                diff = np.abs(got.astype(np.int32) - want.astype(np.int32))
                ok += bool(np.all(got[~mask] == 0) and (diff[mask].max() <= (qstep // 2) if mask.any() else True))
            if merged == [(0, n)]:
                raw += 2 * n
                cod += len(blob)
                sig2 += float(np.sum(want.astype(np.float64) ** 2))
                err2 += float(np.sum((got.astype(np.float64) - want.astype(np.float64)) ** 2))
    snr = f", SNR {10.0 * np.log10(sig2 / err2):.1f} dB" if err2 > 0 else ""
    kind = "bit-exact" if qstep == 1 else f"bounded (qstep={qstep}{snr})"
    print(f"{ok}/{2 * min(len(spans), int(arg('--n', '20')))} round trips {kind}; whole entries coded "
          f"{cod / raw:.1%} of PCM16; {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
