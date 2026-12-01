"""Load every voice with the visualizer's reader and print what it finds, so a layout mistake shows up as a wrong
count or an unreadable label instead of a silently wrong page.
  python viz/check_voices.py [lang/name ...]"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from viz.parsers import voice as V  # noqa: E402


def main():
    ids = sys.argv[1:] or [v["id"] for v in V.discover(ROOT)]
    for vid in ids:
        t = time.time()
        try:
            v = V.get(ROOT, vid)
        except Exception as e:  # noqa: BLE001
            print(f"{vid}: FAILED to load: {type(e).__name__}: {e}")
            continue
        o = v.overview()
        c = v.cnts()
        ck = v.ckls()
        print(f"{vid}: units {v.n} (cnts {c['n_units'] if c else '-'}), record v{v.unit_ver}, labels {len(v.labels)}, half-phone names {len(v.hp_names)}, "
              f"recordings {len(v.filenames)}, holes {o['n_holes']}, load {time.time() - t:.1f} s")
        print(f"   feat keys: {', '.join(f['key'] + ':' + str(len(f['values'])) for f in v.feat)}")
        print(f"   labels: {' '.join(v.labels[:14])} ...   half-phones: {' '.join(v.hp_names.get(i, '?') for i in range(8))} ...")
        print(f"   vdbs: {', '.join(f'{k} {x.rate} Hz {x.kind} {len(x.entries)}' for k, x in v.vdbs.items())}; default {v.default_vdb}")
        hs, ps = v.hash_stats(), v.prsl_stats()
        print(f"   hash: {hs['n_pairs'] if hs else '-'} pairs ({hs['adjacent_pairs'] if hs else '-'} adjacent); prsl: {ps['n_groups'] if ps else '-'} groups; "
              f"ckls: {', '.join(g + ' ' + str(len(r)) for g, r in ck.items())}; cklx: {', '.join(g + ' ' + str(len(r)) for g, r in v.cklx().items())}")
        for tag in ("f0tr", "durt"):
            ts = v.tree_summary(tag)
            print(f"   {tag}: {len(ts['trees']) if ts else '-'} trees, {ts['n_questions'] if ts else '-'} questions")
        vc = v.vcf()
        print(f"   vcf: {vc['file'] if vc else '-'}: {len(vc['scalars']) if vc else 0} values, {len(vc['matrices']) if vc else 0} matrices; "
              f"ccos data {v.ccos()['data_size']} (expected {v.ccos()['expected_size']})")
        u = min(v.n - 1, 1000)
        d = v.unit(u)
        print(f"   unit {u}: {d['phone']}{d['half_name']} in {d['rec_name']} at {d['local_pos']} ms for {d['dur']} ms, ctx {d.get('ctx')}, continues {d['continues']}")


if __name__ == "__main__":
    main()
