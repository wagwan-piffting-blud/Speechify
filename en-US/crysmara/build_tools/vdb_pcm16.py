"""From a 16 kHz u-law VDB built off a WAV corpus, write <name>16.vdb (PCM16, the source's own samples) and
<name>8.vdb (u-law at 8 kHz) with the same indx names. Each indx entry (<stem> or <stem>~k, the builder's splits
at gaps) is located in the corpus <stem>.wav by cross-correlating its decoded audio, searching forward from the
previous split; an entry that does not match (normalised corr < MIN_R) is kept as decoded u-law and reported.
  python vdb_pcm16.py BUILT_ULAW16.vdb CORPUS_DIR OUT_DIR NAME"""
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve, resample_poly

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skin_bake import SPFY, ulaw_encode, vdb_parts, write_vdb  # noqa: E402

MIN_R = 0.98


def ulaw_dec():
    out = np.empty(256, dtype=np.float64)
    for i in range(256):
        u = ~i & 0xFF
        s, e, m = u & 0x80, (u >> 4) & 7, u & 15
        mag = (((m << 3) + 0x84) << e) - 0x84
        out[i] = -mag if s else mag
    return out


def locate_exact(seg_bytes, seg_dec, enc_bytes, start, key=64):
    """offset of the split inside the u-law-encoded source: find its LOUDEST `key`-byte window (unique, unlike the
    near-silent split head), back off to the split start, confirm the whole span; None if no exact hit"""
    n = len(seg_bytes)
    if n < key:
        return None
    e = np.convolve(seg_dec ** 2, np.ones(key), mode="valid")
    o = int(np.argmax(e))
    probe = seg_bytes[o:o + key]
    k = enc_bytes.find(probe, start + o)
    tries = 0
    while k >= 0 and tries < 8:
        s = k - o
        if s >= start and enc_bytes[s:s + n] == seg_bytes:
            return s
        k = enc_bytes.find(probe, k + 1)
        tries += 1
    return None


def locate(seg, src, start, window=48000):
    """offset of seg inside src[start:start+window+len], and its normalised correlation"""
    hay = src[start:start + window + len(seg)]
    n = len(seg)
    if n < 16 or len(hay) < n:
        return None, 0.0
    c = fftconvolve(hay, seg[::-1], mode="valid")
    cs = np.concatenate([[0.0], np.cumsum(hay ** 2)])
    e = np.sqrt(np.maximum(cs[n:] - cs[:-n], 0) * np.dot(seg, seg)) + 1e-9
    r = c / e
    k = int(np.argmax(r))
    return start + k, float(r[k])


def main():
    built, corpus, out, name = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
    out.mkdir(parents=True, exist_ok=True)
    buf, chunks, ents = vdb_parts(built)
    fmt = next(struct.unpack_from("<HHIIHH", buf, o) for f, o, s in chunks if f == b"fmt ")
    assert fmt[0] == 7 and fmt[2] == 16000, f"expected 16 kHz u-law, got {fmt}"
    info = next(bytes(buf[o:o + s]) for f, o, s in chunks if f == b"LIST")
    d = next(o for f, o, s in chunks if f == b"data")
    raw = np.frombuffer(buf, dtype=np.uint8, offset=d, count=ents[-1][0])
    dec = ulaw_dec()
    names = [n for _, n in ents if n]
    spans = {n: (ents[i][0], ents[i + 1][0]) for i, (_, n) in enumerate(ents[:-1]) if n}
    by_stem = defaultdict(list)
    for n in names:
        by_stem[n.split("~")[0]].append(n)
    b16, b8, bad, worst = {}, {}, [], 1.0
    n_exact = 0
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
    if limit:
        by_stem = dict(list(by_stem.items())[:limit])
        names = [n for ps in by_stem.values() for n in ps]
    for si, (stem, parts) in enumerate(by_stem.items()):
        if si % 200 == 0:
            print(f"  {si}/{len(by_stem)} recordings", flush=True)
        x, sr = sf.read(str(corpus / f"{stem}.wav"), dtype="int16")
        assert sr == 16000
        src = x.astype(np.float64)
        enc = ulaw_encode(src).tobytes()
        pos = 0
        for n in parts:
            a, b = spans[n]
            seg = dec[raw[a:b]]
            k = locate_exact(raw[a:b].tobytes(), seg, enc, pos)
            if k is not None:
                n_exact += 1
                r = 1.0
            else:
                k, r = locate(seg, src, pos)
            if k is not None and r >= MIN_R:
                pcm = src[k:k + len(seg)]
                pos = k + len(seg)
                worst = min(worst, r)
            else:
                pcm = seg
                bad.append((n, round(r, 3)))
            y = np.clip(np.round(pcm), -32768, 32767).astype("<i2")
            b16[n] = y.tobytes()
            y8 = resample_poly(y.astype(np.float64), 1, 2)
            b8[n] = ulaw_encode(y8).tobytes()
    tpl16 = SPFY / "en-US" / "tom" / "tom16.vdb"
    tpl8 = SPFY / "en-US" / "tom" / "tom8.vdb"
    # Tom's VDBs are only the chunk-order template: PCM16 is stated outright (tom16.vdb has been SPZ since
    # 2026-11-14), and the LIST is the builder's, not SpeechWorks' 2003 copyright
    write_vdb(out / f"{name}16.vdb", tpl16, names, b16, fmt=struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16),
              info=info)
    write_vdb(out / f"{name}8.vdb", tpl8, names, b8, info=info)
    print(f"{len(names)} entries; matched {len(names) - len(bad)} ({n_exact} byte-exact, min r {worst:.4f}); "
          f"kept u-law for {len(bad)}: "
          f"{bad[:6]}")


if __name__ == "__main__":
    main()
