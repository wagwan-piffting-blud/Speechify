#!/usr/bin/env python3
"""Does a `_WORD_` anchor point at the audio of the word it names?

⛔⛔ THE ONE THAT PROMPTED THIS: donnaf0u's only `tornado` record spans uids
229970..229983, whose `phone_center` sequence is `m dh ix sh ih f t` -- "...m
the shift". Forcing that anchor renders "and the SHIFT watch remains in
effect". Anchors BYPASS preselection (spfy_synth.c:5104), so a mislabelled one
does not merely score badly: when it wins, the voice says a different word.

⭐ NO DICTIONARY NEEDED, AND THAT IS THE POINT. A token spoken N times should
have the SAME phone sequence every time, so the occurrences audit each other:
take the modal sequence per token and count how many occurrences match it. A
record that disagrees with its own token's consensus is pointing somewhere
else. Tokens with one occurrence cannot be checked this way -- which is exactly
the case `tornado` falls into, so they are reported separately as UNCHECKABLE
rather than as passing.

    py vb_anchoraudit.py --voice donnaf0u
    py vb_anchoraudit.py --voice donnaf0u --token tornado --show 20
"""
import argparse
import os
import struct
import sys
from collections import Counter, defaultdict

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

import vb_vin as V      # noqa: E402
import vb_listen as L   # noqa: E402
import vb_prsl as P     # noqa: E402
import vb_ckls as CK    # noqa: E402
import vb_build1        # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def vdir(v):
    if v not in L.VOICES:
        L.VOICES = L.discover()
    return L.VOICES[v]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default="donnaf0u")
    ap.add_argument("--group", default="_WORD_")
    ap.add_argument("--rvc-prefix", default="rvc")
    ap.add_argument("--token", default=None)
    ap.add_argument("--show", type=int, default=25)
    ap.add_argument("--fe", action="store_true",
                    help="⭐ compare every record against what the FE says the "
                         "token IS, by rendering the token through spfy_synth "
                         "and reading SPFY_SYNTH_DEBUG's per-slot ctx[2]. This "
                         "is the only check that reaches a token spoken once, "
                         "which is exactly where `tornado` lives")
    ap.add_argument("--workers", type=int, default=min(24, os.cpu_count() or 8))
    ap.add_argument("--stem-thresh", type=float, default=0.34,
                    help="a recording whose anchors match the FE less often "
                         "than this was paired with the wrong text")
    ap.add_argument("--emit-anchors", default=None,
                    help="write the bad anchor records for vb_vinpatch "
                         "--drop-anchors")
    a = ap.parse_args()

    d = vdir(a.voice)
    vin = V.Riff(V.read_encoded(d / f"{a.voice}.vin"))
    ver, ud = V.unit_version(vin)
    stride = V.UNIT_LAYOUT[ver]["size"]
    n = len(ud) // stride
    raw = np.frombuffer(ud, dtype=np.uint8, count=n * stride).reshape(n, stride)
    off = dict((f[0], f[1]) for f in V.UNIT_FIELDS[ver])
    names = {i: nm for nm, i in vb_build1.phone_index(vin.get(b"feat")).items()}
    l2f = P.labl_to_feat(vin)
    f2n = {l: names.get(f, "?") for l, f in l2f.items()} if l2f else names
    phone = np.array([f2n.get(int(x), "?")
                      for x in raw[:, off["phone_center"]]])
    fi = (raw[:, off["file_idx"]].astype(np.int64)
          | (raw[:, off["file_idx"] + 1].astype(np.int64) << 8))

    vdb = V.Riff(V.read_encoded(d / f"{a.voice}8.vdb"))
    ix = vdb.get(b"indx")
    cnt = struct.unpack_from("<I", ix, 0)[0]
    p, ents = 4, []
    for _ in range(cnt):
        o = struct.unpack_from("<I", ix, p)[0]
        p += 4
        nl = struct.unpack_from("<H", ix, p)[0]
        p += 2
        ents.append(ix[p:p + nl].decode("latin-1", "replace"))
        p += nl
    stem = np.array([ents[int(f)].split("~")[0] if int(f) < len(ents) else "?"
                     for f in fi])

    recs = None
    for name, rr in CK.decode_ckls(vin.get(b"ckls")):
        if name == a.group:
            recs = rr
    if recs is None:
        raise SystemExit(f"{a.voice}: no {a.group} group")

    def seq(ss, se):
        """collapse the half-phone pairs to a phone sequence"""
        out, prev = [], None
        for u in range(ss, min(se + 1, n)):
            if phone[u] != prev:
                out.append(str(phone[u]))
                prev = phone[u]
        return " ".join(out)

    by_tok = defaultdict(list)
    for tok, ss, se, _fn in recs:
        if se < ss or ss >= n:
            continue
        by_tok[tok].append((ss, min(se, n - 1)))

    if a.token:
        want = [t for t in by_tok if t.upper() == a.token.upper()]
        if not want:
            raise SystemExit(f"no token {a.token!r}")
        for t in want:
            print(f"\n  {t!r}: {len(by_tok[t])} occurrences")
            for ss, se in by_tok[t]:
                src = "rvc" if str(stem[ss]).startswith(a.rvc_prefix) else "HER"
                print(f"    {ss:>7d}..{se:<7d} {src}  {stem[ss]:<28s} "
                      f"{seq(ss, se)}")
        return 0

    if a.fe:
        # ⚠ FE ONLY FROM spfy_synth. The standalone text2tagged exe disagrees
        # with the hosted FE on real input ("mph" -> letters vs miles per
        # hour), and the engine selects against the hosted one.
        import json
        import subprocess
        import tempfile
        from concurrent.futures import ThreadPoolExecutor
        from paths import SYNTH_EXE

        hp92 = []
        q = 0
        feat = vin.get(b"feat")
        while q < len(feat):
            klen = struct.unpack_from("<H", feat, q)[0]
            q += 2
            key = feat[q:q + klen].decode("latin-1")
            q += klen
            c2 = struct.unpack_from("<I", feat, q)[0]
            q += 4
            vals = []
            for _ in range(c2):
                nl = struct.unpack_from("<H", feat, q)[0]
                q += 2
                vals.append(feat[q:q + nl].decode("latin-1"))
                q += nl + 4
            if key == "name":
                hp92 = vals

        def fe_seq(tok):
            fd, wav = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("SPFY_")}
            env["SPFY_SYNTH_DEBUG"] = "1"
            pr = subprocess.run(
                [str(SYNTH_EXE), str(d / f"{a.voice}.vin"),
                 str(d / f"{a.voice}8.vdb"), str(d / f"{a.voice}.vcf"),
                 tok, wav], capture_output=True, env=env, timeout=900)
            try:
                os.unlink(wav)
            except OSError:
                pass
            out, prev = [], None
            for line in pr.stderr.decode("utf-8", "replace").splitlines():
                if '"ctx":[' not in line or '"hp":' not in line:
                    continue
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                c = int(j["ctx"][2])
                nm = hp92[c] if c < len(hp92) else "?"
                base = nm[:-1] if nm and nm[-1].isdigit() else nm
                if base != prev:
                    out.append(base)
                    prev = base
            # strip the phrase-boundary pau the FE always adds
            while out and out[0] == "pau":
                out.pop(0)
            while out and out[-1] == "pau":
                out.pop()
            return " ".join(out)

        toks = sorted(by_tok)
        print(f"  asking the FE for {len(toks):,} tokens "
              f"({a.workers} workers)...")
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            fe = dict(zip(toks, ex.map(fe_seq, toks)))

        n_ok = n_bad = 0
        rows = []
        src_tally = {"HER": [0, 0], "rvc": [0, 0]}
        once_tally = [0, 0]
        for tok, occ in by_tok.items():
            want = fe.get(tok, "")
            if not want:
                continue
            for ss, se in occ:
                got = seq(ss, se)
                src = ("rvc" if str(stem[ss]).startswith(a.rvc_prefix)
                       else "HER")
                src_tally[src][1] += 1
                if len(occ) == 1:
                    once_tally[1] += 1
                if got == want:
                    n_ok += 1
                    src_tally[src][0] += 1
                    if len(occ) == 1:
                        once_tally[0] += 1
                else:
                    n_bad += 1
                    rows.append((tok, ss, se, got, want, src, stem[ss],
                                 len(occ)))
        tot = n_ok + n_bad
        print(f"\n{a.voice}: {tot:,} records checked against the FE\n")
        print(f"  match the FE's phone sequence   {n_ok:,}  "
              f"{100.0*n_ok/max(tot,1):.2f}%")
        print(f"  ⛔ DO NOT MATCH                  {n_bad:,}  "
              f"{100.0*n_bad/max(tot,1):.2f}%")
        for s in ("HER", "rvc"):
            ok, t = src_tally[s]
            if t:
                print(f"    {s}: {ok:,}/{t:,}  {100.0*ok/t:.2f}%")
        if once_tally[1]:
            print(f"    tokens spoken ONCE: {once_tally[0]:,}/"
                  f"{once_tally[1]:,}  "
                  f"{100.0*once_tally[0]/once_tally[1]:.2f}%   <- the "
                  f"gap-word material")
        # ⭐⭐ PER-STEM, WHICH IS WHERE THE DEFECT LIVES. A misaligned manifest
        # pairs a whole rendered phrase with somebody else's text, so the
        # tokens are wrong for EVERY word in that recording at once --
        # rvc_gapwd_0001 holds "by the time the shift ended they had finished"
        # and its anchors claim there/is/a/tornado/in/the/roads/have. The
        # PHONE labels are still right (they come from the engine's own
        # segmentation of the render, not from the text), so the audio is good
        # inventory and only the ANCHORS are poison.
        per_stem = defaultdict(lambda: [0, 0])
        for tok, occ in by_tok.items():
            want = fe.get(tok, "")
            if not want:
                continue
            for ss, se in occ:
                st_ = str(stem[ss])
                per_stem[st_][1] += 1
                if seq(ss, se) == want:
                    per_stem[st_][0] += 1
        bad_stems = {s: v for s, v in per_stem.items()
                     if v[1] >= 3 and v[0] / v[1] < a.stem_thresh}
        n_bad_rec = sum(v[1] for v in bad_stems.values())
        print(f"\n  ⛔ RECORDINGS WHOSE ANCHORS ARE WRONG WHOLESALE "
              f"(3+ records, under {a.stem_thresh:.0%} matching):")
        print(f"     {len(bad_stems):,} of {len(per_stem):,} recordings, "
              f"{n_bad_rec:,} anchor records")
        nr = sum(1 for s in bad_stems if s.startswith(a.rvc_prefix))
        print(f"     converted {nr:,}, hers {len(bad_stems)-nr:,}")
        if a.emit_anchors:
            import json as _json
            out = []
            for tok, occ in by_tok.items():
                for ss, se in occ:
                    if str(stem[ss]) in bad_stems:
                        out.append([a.group, tok, int(ss), int(se)])
            with open(a.emit_anchors, "w", encoding="utf-8") as f:
                _json.dump({"anchors": out,
                            "stems": sorted(bad_stems)}, f)
            print(f"\n  -> {a.emit_anchors}  ({len(out):,} anchor records "
                  f"over {len(bad_stems):,} recordings)")
            print(f"     ⚠ DROP THE ANCHORS, NOT THE UNITS. The audio and its "
                  f"phone labels are\n       fine -- only the word tokens are "
                  f"someone else's.")

        rows.sort(key=lambda r: (r[7], r[0]))
        print(f"\n  worst offenders (single-occurrence first, {a.show}):")
        for tok, ss, se, got, want, src, st, k in rows[:a.show]:
            print(f"    {tok!r:<16s} x{k:<4d} {ss:>7d}..{se:<7d} {src} "
                  f"{st:<26s}")
            print(f"        FE says {want}")
            print(f"        units   {got}")
        return 0

    n_one = n_ok = n_bad = 0
    bad_rows = []
    by_src = {"HER": [0, 0], "rvc": [0, 0]}
    for tok, occ in by_tok.items():
        if len(occ) < 2:
            n_one += len(occ)
            continue
        seqs = [seq(ss, se) for ss, se in occ]
        modal, k = Counter(seqs).most_common(1)[0]
        for (ss, se), s in zip(occ, seqs):
            src = "rvc" if str(stem[ss]).startswith(a.rvc_prefix) else "HER"
            by_src[src][1] += 1
            if s == modal:
                n_ok += 1
                by_src[src][0] += 1
            else:
                n_bad += 1
                bad_rows.append((tok, ss, se, s, modal, src, stem[ss]))

    tot = n_ok + n_bad
    print(f"{a.voice}: {len(recs):,} {a.group} records over "
          f"{len(by_tok):,} tokens\n")
    print(f"  checkable (token spoken 2+ times): {tot:,}")
    print(f"    agree with their token's modal phone sequence "
          f"{n_ok:,}  {100.0*n_ok/max(tot,1):.2f}%")
    print(f"    ⛔ DISAGREE                       {n_bad:,}  "
          f"{100.0*n_bad/max(tot,1):.2f}%")
    for src in ("HER", "rvc"):
        ok, t = by_src[src]
        if t:
            print(f"      {src}: {ok:,}/{t:,} agree  {100.0*ok/t:.2f}%")
    # ⚠ Was hardcoded as "and `tornado` is one of them", which was true of
    # donnaf0u and is NOT true of every voice -- crsmaraW has four mutually
    # consistent `tornado` records. A canned example printed as if measured
    # reads as a finding about the voice in front of you.
    print(f"\n  ⚠ UNCHECKABLE (token spoken once): {n_one:,} records -- this "
          f"method\n    cannot see them. Name one with --token to inspect it.")

    if bad_rows:
        print(f"\n  disagreeing records (first {a.show}):")
        for tok, ss, se, s, modal, src, st in bad_rows[:a.show]:
            print(f"    {tok!r:<18s} {ss:>7d}..{se:<7d} {src} {st:<24s}")
            print(f"        is    {s}")
            print(f"        modal {modal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
