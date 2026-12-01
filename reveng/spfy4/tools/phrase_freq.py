#!/usr/bin/env python3
"""
Step 2 — Phrase / template surfacing (Tom only).

Over the [Tom] cues in corpus.db:
  * cluster identical (normalized) whole cues  -> alignable templates
  * rank n-grams (n=1..6)                       -> confirm/discover templates
  * match user seed phrases (seed_phrases.txt)  -> pinned targets

Writes back into corpus.db:
  * phrases(phrase, n, count, kind, is_seed)    -> frequency report
  * targets(slug, kind, pattern, count)         -> what slice_refs consumes
  * target_members(slug, cue_id)                -> occurrences per target
And regenerates reveng/spfy4/01_corpus.md (human-readable ranked lists).

Usage:
    python phrase_freq.py
    python phrase_freq.py --min-count 30 --top-clusters 40
"""
import argparse
import hashlib
import re
import sqlite3
from collections import Counter

import config

WORD_RE = re.compile(r"[a-z0-9]+")


def normalize_text(t):
    t = (t or "").lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def slugify(s, n=48):
    base = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n].strip("-")
    h = hashlib.md5(s.encode("utf-8")).hexdigest()[:6]
    return f"{base}-{h}" if base else h


def load_seeds():
    seeds = []
    if config.SEED_PHRASES_PATH.exists():
        for ln in config.SEED_PHRASES_PATH.read_text(
                encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                seeds.append(ln)
    return seeds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-count", type=int, default=config.MIN_CLUSTER_COUNT)
    ap.add_argument("--top-clusters", type=int, default=config.TOP_CLUSTERS)
    ap.add_argument("--max-seed-occ", type=int, default=300)
    ap.add_argument("--min-year", type=int, default=config.ERA_MIN_YEAR)
    ap.add_argument("--max-year", type=int, default=config.ERA_MAX_YEAR)
    ap.add_argument("--any-year", action="store_true",
                    help="ignore the Speechify-4 era window (use ALL years)")
    args = ap.parse_args()

    con = sqlite3.connect(config.DB_PATH)
    cur = con.cursor()
    q = ("SELECT id, text FROM cues "
         "WHERE speaker=? AND text IS NOT NULL AND text != ''")
    params = [config.TARGET_SPEAKER]
    if not args.any_year:
        q += " AND year BETWEEN ? AND ?"
        params += [args.min_year, args.max_year]
    cur.execute(q, params)
    rows = cur.fetchall()
    era = "ALL years" if args.any_year else f"{args.min_year}-{args.max_year}"
    print(f"Loaded {len(rows)} [Tom] cues (era: {era})")
    args.era = era

    norm = {}        # cue_id -> normalized text
    cue_text = {}    # cue_id -> raw text
    for cid, text in rows:
        norm[cid] = normalize_text(text)
        cue_text[cid] = text

    # --- Whole-cue clusters -------------------------------------------------
    members = {}     # normtext -> [cue_id, ...]
    for cid, nt in norm.items():
        if nt:
            members.setdefault(nt, []).append(cid)
    clusters = [(nt, ids) for nt, ids in members.items()
                if len(ids) >= args.min_count]
    clusters.sort(key=lambda x: len(x[1]), reverse=True)
    clusters = clusters[:args.top_clusters]
    print(f"{len(clusters)} whole-cue clusters with count >= {args.min_count}")

    # representative raw text = most common raw text in the cluster
    cluster_info = []    # (slug, pattern, ids)
    for nt, ids in clusters:
        pattern = Counter(cue_text[i] for i in ids).most_common(1)[0][0]
        cluster_info.append((slugify(nt), pattern, ids))

    # --- N-grams ------------------------------------------------------------
    ngram_counts = {n: Counter() for n in
                    range(config.NGRAM_MIN_N, config.NGRAM_MAX_N + 1)}
    for nt in norm.values():
        toks = WORD_RE.findall(nt)
        for n in ngram_counts:
            for i in range(len(toks) - n + 1):
                ngram_counts[n][" ".join(toks[i:i + n])] += 1

    # --- Seeds --------------------------------------------------------------
    seeds = load_seeds()
    seed_hits = {}       # seed -> [cue_id, ...]
    for s in seeds:
        ns = normalize_text(s)
        seed_hits[s] = [cid for cid, nt in norm.items() if ns and ns in nt]
    print(f"{len(seeds)} seed phrases; "
          + ", ".join(f"{s!r}={len(h)}" for s, h in seed_hits.items()))

    # --- Write tables -------------------------------------------------------
    cur.executescript("""
        DROP TABLE IF EXISTS phrases;
        DROP TABLE IF EXISTS targets;
        DROP TABLE IF EXISTS target_members;
        CREATE TABLE phrases(
            phrase TEXT, n INTEGER, count INTEGER, kind TEXT, is_seed INTEGER);
        CREATE TABLE targets(
            slug TEXT PRIMARY KEY, kind TEXT, pattern TEXT, count INTEGER);
        CREATE TABLE target_members(slug TEXT, cue_id INTEGER);
        CREATE INDEX idx_tm_slug ON target_members(slug);
    """)

    for slug, pattern, ids in cluster_info:
        cur.execute("INSERT INTO phrases VALUES(?,?,?,?,?)",
                    (normalize_text(pattern), None, len(ids), "cue", 0))
        cur.execute("INSERT OR REPLACE INTO targets VALUES(?,?,?,?)",
                    (slug, "cue", pattern, len(ids)))
        cur.executemany("INSERT INTO target_members VALUES(?,?)",
                        [(slug, cid) for cid in ids])

    for n, cnt in ngram_counts.items():
        for gram, c in cnt.items():
            if c >= args.min_count:
                cur.execute("INSERT INTO phrases VALUES(?,?,?,?,?)",
                            (gram, n, c, "ngram", 0))

    for s, hits in seed_hits.items():
        cur.execute("INSERT INTO phrases VALUES(?,?,?,?,?)",
                    (normalize_text(s), None, len(hits), "seed", 1))
        if hits:
            slug = slugify("seed-" + s)
            cur.execute("INSERT OR REPLACE INTO targets VALUES(?,?,?,?)",
                        (slug, "seed", s, len(hits)))
            cur.executemany("INSERT INTO target_members VALUES(?,?)",
                            [(slug, cid) for cid in hits[:args.max_seed_occ]])
    con.commit()

    write_corpus_md(cur, cluster_info, ngram_counts, seed_hits, args)
    con.close()
    print(f"Wrote targets + updated {config.SPFY4_DIR / '01_corpus.md'}")


def write_corpus_md(cur, cluster_info, ngram_counts, seed_hits, args):
    def scalar(q, *a):
        cur.execute(q, a)
        return cur.fetchone()[0]

    n_cues = scalar("SELECT COUNT(*) FROM cues")
    n_tom = scalar("SELECT COUNT(*) FROM cues WHERE speaker=?",
                   config.TARGET_SPEAKER)
    n_tom_era = scalar(
        "SELECT COUNT(*) FROM cues WHERE speaker=? AND year BETWEEN ? AND ?",
        config.TARGET_SPEAKER, args.min_year, args.max_year)
    n_files = scalar("SELECT COUNT(*) FROM audio_files")

    L = []
    L.append("# 01 — Corpus index & target phrases\n")
    L.append("_Auto-generated by `phrase_freq.py`. Re-run to refresh._\n")
    L.append(f"**Targets mined over era: `{args.era}`** "
             "(Speechify-4 prime window; earlier years are pre-v4).\n")
    L.append("## Corpus totals\n")
    L.append(f"- Total cues: **{n_cues}**")
    L.append(f"- `[Tom]` cues (all years): **{n_tom}**")
    L.append(f"- `[Tom]` cues in era {args.min_year}-{args.max_year}: **{n_tom_era}**")
    L.append(f"- Source audio files: **{n_files}**\n")

    L.append("## `[Tom]` cues by year\n")
    L.append("| year | cues |")
    L.append("|-----:|-----:|")
    cur.execute("SELECT year, COUNT(*) FROM cues WHERE speaker=? "
                "GROUP BY year ORDER BY year", (config.TARGET_SPEAKER,))
    for yr, cnt in cur.fetchall():
        mark = " ◀ era" if config.in_era(yr) else ""
        L.append(f"| {yr if yr is not None else '(none)'} | {cnt}{mark} |")
    L.append("")

    L.append("## Auto-mined whole-cue templates "
             f"(count >= {args.min_count}, top {args.top_clusters})\n")
    L.append("| count | slug | text |")
    L.append("|------:|------|------|")
    for slug, pattern, ids in cluster_info:
        txt = (pattern or "")[:120].replace("|", "\\|")
        L.append(f"| {len(ids)} | `{slug}` | {txt} |")
    L.append("")

    L.append("## Seed phrases\n")
    L.append("| count | seed |")
    L.append("|------:|------|")
    for s, hits in seed_hits.items():
        esc = s.replace("|", "\\|")
        L.append(f"| {len(hits)} | {esc} |")
    L.append("")

    for n in sorted(ngram_counts):
        top = ngram_counts[n].most_common(20)
        if not top:
            continue
        L.append(f"## Top {n}-grams\n")
        L.append("| count | n-gram |")
        L.append("|------:|--------|")
        for gram, c in top:
            L.append(f"| {c} | {gram} |")
        L.append("")

    (config.SPFY4_DIR / "01_corpus.md").write_text("\n".join(L),
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()
