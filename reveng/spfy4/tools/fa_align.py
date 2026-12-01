"""Forced alignment against a KNOWN transcript -- the ruler whisper could not be.

Whisper was the only word-timing source here, and `uid_align.py` measured its
error at **89 ms** against the engine's own marks. A half-phone is ~35 ms, so
that ruler cannot tell a good map from one that is three units wrong, and
whisper-on-both-sides is no better: as a map backbone it scored 124 ms median
(max 607) because its errors do NOT cancel between two renders.

But whisper was never necessary. The text is KNOWN -- `NWS_Warning.vip.txt`
came from IEM and is near-verbatim what Tom said. That turns free recognition
into FORCED alignment: the word sequence is given, and the aligner only has to
place it. Different accuracy class entirely.

Model is WAV2VEC2_ASR_BASE_960H, already in the torch hub cache, so this needs
no download and no network.

⚠ THIS TOOL MUST BE MEASURED, NOT TRUSTED. `--selftest` renders our own engine,
which reports exact word-event samples, and scores the aligner against them.
Quote that number before using any alignment from here.

⚠ RUNS IN `spfy4_asr_venv`, WHICH HAS NO pyworld -- so this file imports torch
and stdlib only, never `uid_s4` / `features` / `spfy4m.core`. Callers in
`spfy4_venv` cross the venv boundary by subprocess, the same way whisper is
already invoked, using `--words-json` / `--out`.

    /home/wags/.venvs/speechify/bin/python fa_align.py --selftest
    ... fa_align.py --wav ref.wav --words-json w.json --out spans.json
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

# ⚠ torch is imported LAZILY, inside the functions that need it. That keeps
# this file importable from `spfy4_venv` (numpy/pyworld, no torch) so the map
# builder below can be used there while the alignment itself crosses the venv
# boundary via `align_via_subprocess`.

sys.path.insert(0, str(Path(__file__).resolve().parent))

FA_PY = Path(r"/home/wags/.venvs/speechify/bin/python")
TOM = Path(r"/home/wags/Documents/Speechify/en-US/tom")
EXE = Path(r"/home/wags/ctmp/spfy_build_linux32/src/cli/spfy_synth")
VIN, VDB, VCF = TOM / "tom.vin", TOM / "tom8.vdb", TOM / "tom.vcf"

# Persistent, content-addressed. The same reference wav gets aligned by
# several tools across many runs; paying the model load and a 50 s CPU
# inference each time is the difference between a usable probe and one that
# gets killed. Keyed by wav bytes + word list, so a changed render misses.
CACHE = Path(r"/home/wags/Documents/Speechify/reveng/spfy4/data/facache")
N_THREADS = min(24, os.cpu_count() or 8)

SR_FA = 16000
_KEEP = re.compile(r"[^A-Z']")

_BUNDLE = None
_MODEL = None
_DICT = None


def _load():
    """Lazily bring up the CTC model; cached so a batch pays the load once."""
    global _BUNDLE, _MODEL, _DICT
    if _MODEL is None:
        import torch
        import torchaudio
        torch.set_num_threads(N_THREADS)
        torch.set_num_interop_threads(1)
        print(f"fa_align: wav2vec2 on {N_THREADS} threads", file=sys.stderr)
        _BUNDLE = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
        _MODEL = _BUNDLE.get_model()
        _MODEL.eval()
        _DICT = {c: i for i, c in enumerate(_BUNDLE.get_labels())}
    return _MODEL, _DICT


def cache_key(wav, words):
    """Content address: the wav's bytes and the exact word list."""
    import hashlib
    h = hashlib.sha1()
    h.update(Path(wav).read_bytes())
    h.update(json.dumps(list(words)).encode("utf-8"))
    return h.hexdigest()[:16]


def load_wav(path):
    """-> (1, n) float32 tensor, sample rate. stdlib `wave`, because
    torchaudio 2.11 dropped its own loader in favour of TorchCodec, which is
    not installed here."""
    import wave
    import torch
    with wave.open(str(path), "rb") as f:
        sr, nch, sw = f.getframerate(), f.getnchannels(), f.getsampwidth()
        raw = f.readframes(f.getnframes())
    if sw != 2:
        raise RuntimeError(f"{path}: expected 16-bit PCM, got {sw*8}-bit")
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if nch > 1:
        x = x.reshape(-1, nch).mean(1)
    return torch.from_numpy(x.copy()).unsqueeze(0), sr


def clean_words(words):
    """-> [(original_index, token_string)] for words the model can spell.

    A word with no usable characters (a bare number, punctuation) is DROPPED
    rather than approximated, and its index is reported, because inventing a
    spelling would put a confident anchor in the wrong place.
    """
    out = []
    for i, w in enumerate(words):
        t = _KEEP.sub("", w.upper())
        if t:
            out.append((i, t))
    return out


def align(wav_path, words, sr_out=8000, device="cpu"):
    """-> (spans, dropped) where spans[j] = (word_index, start, end) in samples
    at `sr_out`. Frame resolution is 20 ms; boundaries are interpolated to
    samples but are NOT more accurate than that -- see `--selftest`.
    """
    import torch
    import torchaudio.functional as AF
    model, dic = _load()
    wav, sr = load_wav(wav_path)
    if sr != SR_FA:
        wav = AF.resample(wav, sr, SR_FA)

    kept = clean_words(words)
    dropped = [i for i, _ in enumerate(words)] if not kept else \
        sorted(set(range(len(words))) - {i for i, _ in kept})

    tokens, word_of = [], []
    for n, (wi, t) in enumerate(kept):
        if n:
            tokens.append(dic["|"])
            word_of.append(-1)
        for ch in t:
            if ch in dic:
                tokens.append(dic[ch])
                word_of.append(wi)

    with torch.inference_mode():
        emis, _ = model(wav.to(device))
        emis = torch.log_softmax(emis, dim=-1)

    targets = torch.tensor([tokens], dtype=torch.int32, device=emis.device)
    path, scores = AF.forced_align(emis, targets, blank=0)
    spans = AF.merge_tokens(path[0], scores[0])
    if len(spans) != len(tokens):
        raise RuntimeError(f"aligner returned {len(spans)} spans for "
                           f"{len(tokens)} tokens -- refusing to guess")

    # Frames -> samples in the CALLER's rate, via the true frame stride.
    ratio = wav.shape[1] / emis.shape[1] * (sr_out / SR_FA)
    per = {}
    for sp, wi in zip(spans, word_of):
        if wi < 0:
            continue
        s, e = int(sp.start * ratio), int(sp.end * ratio)
        if wi in per:
            per[wi] = (per[wi][0], e)
        else:
            per[wi] = (s, e)
    return [(wi, s, e) for wi, (s, e) in sorted(per.items())], dropped


def align_many(wavs, words, cache_dir=None):
    """-> {wav_path: spans}. ONE subprocess, ONE model load, all wavs.

    Aligning each wav in its own subprocess paid the ~5 s model load every
    time and serialised inferences that have no reason to be serial. Cached
    entries never reach the subprocess at all, so a re-run is free.
    """
    cd = Path(cache_dir) if cache_dir else CACHE
    cd.mkdir(parents=True, exist_ok=True)
    out, todo = {}, []
    for w in wavs:
        cp = cd / f"{Path(w).stem}.{cache_key(w, words)}.json"
        if cp.exists():
            out[str(w)] = json.loads(cp.read_text(encoding="utf-8"))
        else:
            todo.append((str(w), cp))
    if todo:
        job = cd / "job.json"
        job.write_text(json.dumps(
            {"words": list(words),
             "items": [[w, str(cp)] for w, cp in todo]}), encoding="utf-8")
        r = subprocess.run([str(FA_PY), str(Path(__file__).resolve()),
                            "--batch", str(job)], capture_output=True,
                           text=True, check=False)
        for w, cp in todo:
            if not cp.exists():
                raise RuntimeError(f"fa_align failed for {w}:\n"
                                   f"{r.stderr[-2000:]}")
            out[w] = json.loads(cp.read_text(encoding="utf-8"))
    return out


def align_many_varied(items, cache_dir=None, shards=None, threads=None):
    """[(wav, words)] -> {wav_path: spans}. Like `align_many`, but each wav
    carries its OWN word list, and the work is SHARDED ACROSS PROCESSES.

    `align_many` assumes one transcript for every wav, which is right when the
    arms of one comparison are being aligned together. A corpus sweep is the
    other shape: many recordings, each with a different text.

    ⚠ ONE PROCESS WITH 24 TORCH THREADS IS THE SLOW WAY. wav2vec2's conv
    frontend does not scale to 24 threads on one utterance -- intra-op
    parallelism saturates early and the rest of the box idles. Several
    processes each holding a few threads runs the same total work far faster,
    at the cost of one model copy per shard (~400 MB).
    """
    cd = Path(cache_dir) if cache_dir else CACHE
    cd.mkdir(parents=True, exist_ok=True)
    out, todo = {}, []
    for w, words in items:
        cp = cd / f"{Path(w).stem}.{cache_key(w, words)}.json"
        if cp.exists():
            out[str(w)] = json.loads(cp.read_text(encoding="utf-8"))
        else:
            todo.append((str(w), cp, list(words)))
    if not todo:
        return out

    ncpu = os.cpu_count() or 8
    k = shards or max(1, min(len(todo), ncpu // 3))
    thr = threads or max(1, ncpu // k)
    # Longest first, dealt round-robin: without it one shard inherits every
    # long recording and the others finish in a third of the wall clock.
    todo.sort(key=lambda t: -Path(t[0]).stat().st_size)
    parts = [todo[i::k] for i in range(k)]
    parts = [p for p in parts if p]

    # torch.set_num_threads alone does not stop OpenMP/MKL from each spinning
    # up a full-width pool per process; K shards would then fight over 24 cores.
    env = dict(os.environ)
    env.update({"OMP_NUM_THREADS": str(thr), "MKL_NUM_THREADS": str(thr)})
    procs = []
    for i, part in enumerate(parts):
        job = cd / f"job_shard{i}_{len(part)}.json"
        job.write_text(json.dumps(
            {"items": [[w, str(cp), ws] for w, cp, ws in part]}),
            encoding="utf-8")
        procs.append(subprocess.Popen(
            [str(FA_PY), str(Path(__file__).resolve()), "--batch", str(job),
             "--threads", str(thr)], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True))
    print(f"fa_align: {len(todo)} wavs over {len(parts)} processes x {thr} "
          f"threads", file=sys.stderr)
    errs = [p.communicate()[1] or "" for p in procs]

    missing = []
    for w, cp, _ws in todo:
        if cp.exists():
            out[w] = json.loads(cp.read_text(encoding="utf-8"))
        else:
            missing.append(w)
    if missing:
        # A sweep must not die because one recording refused to align, but it
        # must not hide it either -- the caller reports the count.
        tail = "\n".join(e[-600:] for e in errs if e)
        print(f"⚠ fa_align produced nothing for {len(missing)} of "
              f"{len(todo)} wavs; first: {missing[:3]}\n{tail}",
              file=sys.stderr)
        if not out:
            raise RuntimeError("fa_align produced nothing at all")
    return out


def align_via_subprocess(wav, words, cache=None):
    """Single-wav convenience wrapper over `align_many`."""
    return align_many([wav], words,
                      cache_dir=Path(cache).parent if cache else None)[str(wav)]


def fa_map(wav_src, wav_dst, words, n_src, n_dst, cache_dir=None,
           use_ends=True):
    """-> (f, info). f(sample in wav_src) = sample in wav_dst.

    Both sides are force-aligned to the SAME word sequence, so the anchors
    pair by index with no fuzzy matching -- and the aligner's systematic
    +65 ms lead (it marks recognisable energy, the engine marks where it wrote
    the unit) is IDENTICAL on both sides and cancels in the difference. What
    survives is its 15 ms scatter.

    Between anchors this interpolates linearly, which is right for a
    concatenative engine: within a word nothing reorders, and the pause
    structure that DOES differ is carried by the anchors themselves.

    ⚠ The premise is that both recordings say `words` in that order. It is not
    checked here; `info["degenerate"]` counts words whose span collapsed,
    which is the symptom when that premise fails.
    """
    both = align_many([wav_src, wav_dst], words, cache_dir=cache_dir)
    sa, sb = both[str(wav_src)], both[str(wav_dst)]
    da = {int(w): (int(s), int(e)) for w, s, e in sa}
    db = {int(w): (int(s), int(e)) for w, s, e in sb}
    shared = sorted(set(da) & set(db))
    degenerate = sum(1 for w in shared
                     if da[w][1] <= da[w][0] or db[w][1] <= db[w][0])

    xs, ys = [0.0], [0.0]
    for w in shared:
        xs.append(float(da[w][0]))
        ys.append(float(db[w][0]))
        if use_ends:
            xs.append(float(da[w][1]))
            ys.append(float(db[w][1]))
    xs.append(float(n_src))
    ys.append(float(n_dst))
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    o = np.argsort(xs, kind="stable")
    xs, ys = xs[o], np.maximum.accumulate(ys[o])
    # Duplicate x's would make np.interp pick an arbitrary branch.
    keep = np.concatenate(([True], np.diff(xs) > 0))
    xs, ys = xs[keep], ys[keep]

    info = {"anchors": len(xs), "shared_words": len(shared),
            "degenerate": degenerate}
    # int, to match `sample_map`'s contract -- callers slice arrays with it.
    return (lambda pos: int(round(float(np.interp(pos, xs, ys))))), info


def render_words(text, out_wav):
    """[(word, sample)] from the engine itself -- stdlib only, no pyworld."""
    from spfy4m.fe_tags import parse_tagged                   # noqa: E402
    wev = Path(str(out_wav) + ".wev")
    env = {k: v for k, v in os.environ.items() if not k.startswith("SPFY_")}
    env["SPFY_ETAGS_DUMP"] = "1"
    env["SPFY_WORD_EVENTS_FILE"] = str(wev)
    r = subprocess.run([str(EXE), str(VIN), str(VDB), str(VCF), text,
                        str(out_wav)], capture_output=True, text=True,
                       env=env, check=False)
    tagged = ""
    for line in r.stderr.splitlines():
        if "tagged output" in line:
            tagged = line.split(":", 1)[1]
    labels = [l["word"] for l in parse_tagged(tagged)]
    ev = [int(line.split()[0]) for line in
          wev.read_text(encoding="utf-8").splitlines() if line.split()]
    if len(labels) != len(ev):
        return [], (f"FE tagged {len(labels)} words but {len(ev)} events "
                    f"were emitted -- pairing is void")
    return list(zip(labels, ev)), ""


def selftest(text=None):
    """Score the aligner against the engine's own word events. No ASR anywhere
    in the truth: `SPFY_WORD_EVENTS_FILE` is what the engine actually emitted.

    `text` lets the caller measure the aligner ON THE MATERIAL IT WILL BE USED
    ON, which is worth more than one hardcoded sentence -- alignment error is
    not constant across texts. Falls back to the original reference file when
    no text is given, and says so plainly if that file has gone.
    """
    import tempfile
    if text is None:
        ref = Path(r"/home/wags/ctmp/extra_refs/NWS_Warning.crs.txt")
        if not ref.exists():
            print(f"ABORT: {ref} is gone. Pass --selftest-text \"...\" to "
                  f"measure the aligner on the text you actually care about.")
            return 1
        text = ref.read_text(encoding="utf-8").strip()
    tmp = Path(tempfile.mkdtemp(prefix="fa_self_"))
    ours, why = render_words(text, tmp / "ours.wav")
    if not ours:
        print(f"ABORT: {why}")
        return 1
    words = [w for w, _ in ours]
    marks = np.array([s for _, s in ours], dtype=float)

    spans, dropped = align(tmp / "ours.wav", words)
    print(f"{len(words)} words, {len(spans)} aligned, {len(dropped)} dropped"
          f"{': ' + ', '.join(words[i] for i in dropped[:8]) if dropped else ''}")

    signed = np.array([s - marks[wi] for wi, s, _e in spans]) / 8000 * 1000
    err = np.abs(signed)
    print(f"\nFORCED-ALIGNER ERROR vs the engine's exact marks")
    print(f"  n={len(err)}  median {np.median(err):6.1f} ms  "
          f"p90 {np.percentile(err, 90):6.1f}  max {err.max():7.1f}")
    print(f"  whisper, same measurement, was 89.2 ms median")

    # A constant lead/lag is a DEFINITION difference (the engine marks where a
    # word's first unit was written; the aligner marks where its energy is
    # recognisable), not aligner noise -- and it cancels in a MAP, which only
    # ever uses differences. Scatter does not cancel, so report them apart.
    off = np.median(signed)
    dev = np.abs(signed - off)
    print(f"\n  signed offset {off:+6.1f} ms  <- systematic, cancels in a map")
    print(f"  scatter about it: median {np.median(dev):6.1f} ms  "
          f"p90 {np.percentile(dev, 90):6.1f}  max {dev.max():7.1f}")
    print(f"  -> as a MAP ruler the aligner is worth "
          f"{np.median(dev):.0f} ms, not {np.median(err):.0f}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--selftest-text",
                    help="measure the aligner on THIS text instead of the "
                         "hardcoded reference; alignment error is not constant "
                         "across texts, so use the one you will actually align")
    ap.add_argument("--wav")
    ap.add_argument("--words-json", help="JSON list of words to force-align")
    ap.add_argument("--out", help="write [[word_idx, start, end], ...] here")
    ap.add_argument("--batch", help="job file: {words, items:[[wav, out]]}")
    ap.add_argument("--threads", type=int,
                    help="torch intra-op threads for THIS process. Sharding a "
                         "sweep over several processes with a few threads each "
                         "beats one process with all of them")
    a = ap.parse_args()
    if a.threads:
        global N_THREADS                                   # noqa: PLW0603
        N_THREADS = max(1, a.threads)
    if a.selftest:
        return selftest(a.selftest_text)
    if a.batch:
        job = json.loads(Path(a.batch).read_text(encoding="utf-8"))
        items = job["items"]
        for n, it in enumerate(items, 1):
            # 2-tuple: the whole batch shares job["words"] (the original
            # contract). 3-tuple: this wav carries its own word list, which is
            # what a corpus sweep needs -- many recordings, many transcripts,
            # still one model load.
            wav, out = it[0], it[1]
            words = it[2] if len(it) > 2 else job["words"]
            try:
                spans, dropped = align(wav, words)
            except (RuntimeError, ValueError, OSError) as e:
                print(f"[{n}/{len(items)}] {Path(wav).name}: FAILED {e}",
                      file=sys.stderr)
                continue
            Path(out).write_text(json.dumps(spans), encoding="utf-8")
            print(f"[{n}/{len(items)}] {Path(wav).name}: {len(spans)} aligned, "
                  f"{len(dropped)} dropped", file=sys.stderr)
        return 0
    if not (a.wav and a.words_json):
        ap.error("need --wav and --words-json, or --selftest")
    words = json.loads(Path(a.words_json).read_text(encoding="utf-8"))
    spans, dropped = align(a.wav, words)
    if a.out:
        Path(a.out).write_text(json.dumps(spans), encoding="utf-8")
    else:
        for wi, s, e in spans:
            print(f"{words[wi]:20s} {s/8000:8.3f} {e/8000:8.3f}")
    print(f"({len(spans)} aligned, {len(dropped)} dropped)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
