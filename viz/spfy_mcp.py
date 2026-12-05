#!/usr/bin/env python3
"""spfy tracer as an MCP server (stdio) for Claude Code and Gemini.

Runs our engine's traced build (spfy_synth_trace, the binary the visualizer's tracers run) and answers questions about
the voice files through the visualizer's own parsers and routes, so what comes back is what the Synthesis / Live trace /
VIN / VDB / VCF tabs show, as data.

Traces are kept as JSON under ~/.cache/spfy-trace/ (SPFY_TRACE_CACHE): every client runs its own copy of this server,
and any of them can open a trace another one made, by id.

  /home/wags/.venvs/speechify/bin/python viz/spfy_mcp.py        (stdio; registration in viz/README.md)
"""
import contextlib
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

PROJ_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJ_ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402

with contextlib.redirect_stdout(sys.stderr):
    from viz import app as A  # noqa: E402
    from viz.parsers import voice as V  # noqa: E402

CACHE = Path(os.environ.get("SPFY_TRACE_CACHE") or Path.home() / ".cache" / "spfy-trace")
DEFAULT_VOICE = "en-US/tom"
CLIENT = A.app.test_client()

INSTRUCTIONS = """spfy tracer: runs our Speechify engine (spfy) with tracing on and explains every unit it chose.

Start with `trace` (text + voice; k16 = 16 kHz bank, s2m = Speechify 2 mode, env = extra SPFY_* variables such as
SPFY_S215_MODEL=<file.s215> to try another model). It returns a trace id and one row per half-phone: the unit, its
recording, its target cost and rank among the candidates, and whether the join continues the recording. Then
`trace_slot` for one half-phone's top candidates with every cost component (3.0.5) or the learned selector's terms
(Speechify 2), `trace_rows` to page a long trace, `trace_diff` to find where two runs part and why.
Voice files: `voices`, `voice_info`, `unit`, `recording`, `resolve`, `recordings`, `vin`, `vcf`.
Big lists are cut to a page; every cut says how many more there are."""

mcp = MCPServer(name="spfy-trace", instructions=INSTRUCTIONS)


# ---------------------------------------------------------------- helpers

def _trim(obj, max_list=40, max_str=4000):
    """Lists past max_list keep their head and say how many were left out; long strings are cut."""
    if isinstance(obj, dict):
        return {k: _trim(x, max_list, max_str) for k, x in obj.items()}
    if isinstance(obj, list):
        head = [_trim(x, max_list, max_str) for x in obj[:max_list]]
        return head + ([{"_more": len(obj) - max_list}] if len(obj) > max_list else [])
    if isinstance(obj, str) and len(obj) > max_str:
        return obj[:max_str] + f"... [{len(obj) - max_str} more characters]"
    return obj


def _api(path, **params):
    """GET one of the visualizer's routes in-process -> its JSON (an error dict on failure). A bare list comes back as
    {"items": [...]}: an MCP tool's list result reaches the client as one message per item."""
    q = {k: ("1" if x is True else "" if x is False else x) for k, x in params.items() if x is not None}
    with contextlib.redirect_stdout(sys.stderr):
        r = CLIENT.get(path, query_string=q)
    try:
        d = r.get_json()
    except Exception:  # noqa: BLE001
        d = None
    if d is None:
        return {"error": f"HTTP {r.status_code}"}
    return {"items": d} if isinstance(d, list) else d


def _voice(voice):
    with contextlib.redirect_stdout(sys.stderr):
        v = V.get(str(PROJ_ROOT), voice or DEFAULT_VOICE)
    if v is None:
        raise ValueError(f"no voice '{voice}'; see the voices tool")
    return v


def _unit(v, uid):
    u = v.unit(uid) if isinstance(uid, int) and uid >= 0 else None
    return u or {}


def _r(x, n=4):
    return round(x, n) if isinstance(x, float) else x


def _trace_path(tid):
    return CACHE / f"{tid}.json"


def _load(tid):
    p = _trace_path(tid)
    if not p.is_file():
        raise ValueError(f"no trace '{tid}' (traces live in {CACHE}); see trace_list")
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- running and parsing a trace

def _parse_stdout(raw):
    """spfy's NDJSON trace stream -> list of (phrase, event). The phrase is the last `phrase` event's index."""
    out, phrase = [], 0
    for line in raw.splitlines():
        s = A._trace_line(line).strip()
        if not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        if ev.get("stage") == "phrase":
            phrase = ev.get("data", {}).get("idx", phrase)
        out.append((phrase, ev))
    return out


def _parse_comps(stderr, slot_order):
    """SPFY_HP_COMP_DUMP=1 lines on stderr: a header per scored slot, then one line per candidate. Headers are matched to
    the trace's slot events in order (both come from the same loop)."""
    comps, j, key = {}, 0, None
    for line in stderr:
        s = line.decode("utf-8", "replace").strip() if isinstance(line, bytes) else line.strip()
        if not s.startswith('{"hp_comp'):
            continue
        try:
            d = json.loads(s)
        except json.JSONDecodeError:
            continue
        if "hp_comp_slot" in d:
            while j < len(slot_order) and slot_order[j][1] != d.get("hp"):
                j += 1
            key = f"{slot_order[j][0]}:{slot_order[j][1]}" if j < len(slot_order) else None
            j += 1
            continue
        if key is None:
            continue
        c = comps.setdefault(key, {"targets": None, "cands": {}})
        if c["targets"] is None:
            c["targets"] = {"dur_mean": d.get("dm"), "dur_var": d.get("dv"), "f0_mean": d.get("fm"), "f0_var": d.get("fv"),
                            "pos_target": d.get("spt")}
        c["cands"][str(d["uid"])] = {"total": _r(d.get("total")), "pos": _r(d.get("sp")), "flag": _r(d.get("flag")),
                                     "ctx": _r(d.get("ccos")), "dur": _r(d.get("d")), "f0": _r(d.get("f0")),
                                     "pos_k": [_r(x) for x in d.get("spk", [])], "ctx_k": [_r(x) for x in d.get("cc", [])]}
    return comps


def _parse_joins(path, slots, picks):
    """SPFY_JOIN_DUMP: one line per edge the Viterbi weighed. Kept: the edges INTO each slot's played unit -> the cost
    from the unit actually before it, and the cheapest predecessor."""
    out, phrase, last = {}, 0, -1
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for s in f:
            if not s.startswith('{"join"'):
                continue
            try:
                d = json.loads(s)
            except json.JSONDecodeError:
                continue
            cs = d.get("curr_slot", 0)
            if cs < last:
                phrase += 1
            last = cs
            key = f"{phrase}:{cs}"
            if d.get("curr_uid") != picks.get(key):
                continue
            prev = slots.get(f"{phrase}:{d.get('prev_slot')}")
            pi = d.get("prev_idx", -1)
            prev_uid = prev["order"][pi] if prev and 0 <= pi < len(prev["order"]) else None
            e = out.setdefault(key, {"from_played": None, "cheapest": None})
            c = {"prev_uid": prev_uid, "cost": _r(d.get("cost")), "path": d.get("path"), "f0_pen": _r(d.get("f0_pen"))}
            if prev_uid is not None and prev_uid == picks.get(f"{phrase}:{d.get('prev_slot')}"):
                e["from_played"] = c
            if e["cheapest"] is None or (c["cost"] is not None and c["cost"] < e["cheapest"]["cost"]):
                e["cheapest"] = c
    return out


def _build(v, text, mode, events, comps_raw, joins_path, top):
    """Events -> the stored trace: rows (what was played, half-phone by half-phone) and per-slot candidate data."""
    slots, slot_order, picks_ev, units, words, phrases, viterbi = {}, [], {}, [], [], [], []
    s2m = {"info": None, "slots": {}, "path": {}, "props": {}}
    meta, done = {}, {}
    for ph, ev in events:
        st, d = ev.get("stage"), ev.get("data", {})
        if st == "meta":
            meta = d
        elif st == "phrase":
            phrases.append(d)
        elif st == "word":
            words.append({"text": d.get("text", "?"), "phones": d.get("phones", [])})
        elif st == "slot":
            key = f"{ph}:{d['slot']}"
            pid = d.get("phone")
            try:
                name = v.hp_name(pid) if isinstance(pid, int) else None
            except (IndexError, KeyError, TypeError):
                name = None
            slots[key] = {"phone": name, "pool_n": d.get("pool_n", 0), "cands": {}, "order": []}
            slot_order.append((ph, d["slot"]))
        elif st == "cand":
            s = slots.get(f"{ph}:{d['slot']}")
            if s is not None:
                s["cands"][str(d["uid"])] = _r(d.get("tc"))
                s["order"].append(d["uid"])
        elif st == "viterbi":
            viterbi.append({k: _r(x) for k, x in d.items()})
        elif st == "pick":
            picks_ev[f"{ph}:{d['slot']}"] = d
        elif st == "unit":
            units.append((ph, d))
        elif st == "done":
            done = d
        elif st == "s2m_info":
            s2m["info"] = d
        elif st == "s2m_slot":
            s2m["slots"][f"{d.get('phrase')}:{d.get('slot')}"] = d
        elif st == "s2m_path":
            s2m["path"][str(d.get("k"))] = d
        elif st == "s2m_props":
            s2m["props"][str(d.get("k"))] = d

    # what was played: unit events carry a run of consecutive units each; `ws` is the word index per half-phone
    played = {}
    for ph, d in units:
        run = d.get("run", 1) or 1
        ws = d.get("ws") if isinstance(d.get("ws"), list) else [d.get("w", -1)] * run
        for i in range(run):
            played.setdefault(f"{ph}:{d['slot'] + i}", {"uid": d["uid"] + i, "w": ws[i] if i < len(ws) else -1,
                                                       "t": d.get("t") if i == 0 else None})
    for key, p in picks_ev.items():
        played.setdefault(key, {"uid": p["uid"], "w": -1, "t": None})

    comps = comps_raw or {}
    rows, prev = [], None
    keys = sorted(played, key=lambda k: tuple(int(x) for x in k.split(":")))
    picks = {k: played[k]["uid"] for k in keys}
    for k, key in enumerate(keys):
        p = played[key]
        uid = p["uid"]
        u = _unit(v, uid)
        s = slots.get(key, {})
        cands = s.get("cands", {})
        ranked = sorted(cands.items(), key=lambda c: (c[1] if c[1] is not None else 1e18))
        rank = next((i for i, (c, _) in enumerate(ranked) if c == str(uid)), None)
        pe = picks_ev.get(key, {})
        anchor = None
        # no pick event: the half-phone was played inside a whole word / syllable the search took as one node
        if pe.get("anchor") or key not in picks_ev:
            sp = v.span_of(uid) if isinstance(uid, int) else None
            anchor = f"whole {'word' if 'WORD' in sp['group'] else 'syllable'} \"{sp['text']}\"" if sp else "part of a span"
        cont = prev is not None and uid == prev + 1 and u.get("continues")
        ph, sl = (int(x) for x in key.split(":"))
        sound = (u.get("phone") or "?") + {"L": "1", "R": "2"}.get(u.get("half_name"), "")
        row = {"k": k, "phrase": ph, "slot": sl, "word": words[p["w"]]["text"] if 0 <= p["w"] < len(words) else None,
               "sound": sound, "uid": uid, "rec": u.get("rec_name"), "lp": u.get("local_pos"), "dur": u.get("dur_like"),
               "tc": cands.get(str(uid)), "rank": rank, "n": s.get("pool_n", len(cands)),
               "join": "start" if prev is None else ("continues" if cont else "switch")}
        if s.get("phone") and s["phone"] != sound:
            row["target"] = s["phone"]
        if anchor:
            row["anchor"] = anchor
        row = {x: y for x, y in row.items() if y is not None}
        if ranked and rank not in (0, None):
            row["best_tc"] = {"uid": int(ranked[0][0]), "tc": ranked[0][1]}
        sm = s2m["slots"].get(key)
        if sm:
            # the audible pass plays the selector's picks as one-unit pools: its 3.0.5 cost and rank say nothing
            for x in ("tc", "rank", "n", "best_tc"):
                row.pop(x, None)
            row["s2m"] = {"k": sm.get("k"), "rank": sm.get("pick_rank"), "n": sm.get("n"),
                          "local": next((c.get("local") for c in sm.get("top", []) if c.get("uid") == uid), None)}
            if sm.get("swap"):
                row["s2m"]["swap"] = 1
            pa = s2m["path"].get(str(sm.get("k")))
            if pa:
                row["s2m"].update({"move": pa.get("move"), "trans": pa.get("trans"), "cum": pa.get("cum")})
        rows.append(row)
        prev = uid

    joins = _parse_joins(joins_path, slots, picks) if joins_path else {}
    for row in rows:
        j = joins.get(f"{row['phrase']}:{row['slot']}")
        if j:
            row["join_cost"] = j["from_played"]["cost"] if j["from_played"] else None
            if j["cheapest"] and j["from_played"] and j["cheapest"]["prev_uid"] != j["from_played"]["prev_uid"]:
                row["cheapest_join"] = j["cheapest"]

    store_slots = {}
    for key, s in slots.items():
        ranked = sorted(s["cands"].items(), key=lambda c: (c[1] if c[1] is not None else 1e18))
        store_slots[key] = {"phone": s["phone"], "pool_n": s["pool_n"], "cands": [[int(c), tc] for c, tc in ranked],
                            "comps": comps.get(key), "joins": joins.get(key)}
    switches = sum(1 for r in rows if r["join"] == "switch")
    return {"meta": meta, "done": done, "phrases": phrases, "words": [w["text"] for w in words], "viterbi": viterbi,
            "rows": rows, "slots": store_slots, "s2m": s2m if s2m["info"] or s2m["slots"] else None,
            "stats": {"half_phones": len(rows), "recordings": len({r["rec"] for r in rows}), "switches": switches,
                      "not_cheapest": sum(1 for r in rows if (r.get("rank") or (r.get("s2m") or {}).get("rank")) not in (0, None)
                                          and not r.get("anchor")),
                      "anchored": sum(1 for r in rows if r.get("anchor"))}}


def _run(text, voice, k16=False, s2m=None, env=None, binary=None, costs=True, joins=False, top=20):
    v = _voice(voice)
    eng = {"argv": [binary], "how": f"given binary {binary}"} if binary else A._trace_engine()
    if not eng.get("argv"):
        raise RuntimeError(eng.get("hint") or "spfy_synth_trace is not built")
    flags, which, mode = A._synth_plan(v, bool(k16), s2m)
    if flags is None:
        raise ValueError(which)
    CACHE.mkdir(parents=True, exist_ok=True)
    tid = time.strftime("%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    wav = CACHE / f"{tid}.wav"
    with tempfile.TemporaryDirectory(prefix="spfy_mcp_") as td:
        txt, why, jpath = os.path.join(td, "text.txt"), os.path.join(td, "s2m.txt"), os.path.join(td, "joins.ndjson")
        with open(txt, "w", encoding="utf-8") as f:
            f.write(text)
        argv = A._run_argv(eng, v, txt, str(wav), flags, which)
        if argv is None:
            raise ValueError(f"voice '{voice}' lacks a vdb or vcf")
        e = A._synth_env(why)
        e["SPFY_TRACE_TOP"] = str(top)
        # 3.0.5 cost breakdown: not for Speechify 2 runs, where the audible pass plays pinned units and the scored
        # pass is the hidden planning pass
        if costs and not mode["s2m"]:
            e["SPFY_HP_COMP_DUMP"] = "1"
        if joins and not mode["s2m"]:
            e["SPFY_JOIN_DUMP"] = jpath
        e.update({k: str(x) for k, x in (env or {}).items()})
        t0 = time.time()
        proc = subprocess.run(argv, capture_output=True, timeout=600, env=e)
        secs = time.time() - t0
        err = A._synth_error(v, proc.returncode, why, proc.stderr.decode("utf-8", "replace"))
        if err:
            raise RuntimeError(err)
        events = _parse_stdout(proc.stdout)
        slot_order = [(ph, ev["data"]["slot"]) for ph, ev in events if ev.get("stage") == "slot"]
        comps = _parse_comps(proc.stderr.splitlines(), slot_order) if "SPFY_HP_COMP_DUMP" in e else {}
        tr = _build(v, text, mode, events, comps, jpath if "SPFY_JOIN_DUMP" in e else None, top)
    data = wav.read_bytes()
    with wave.open(str(wav), "rb") as w:
        rate, frames = w.getframerate(), w.getnframes()
    tr.update({"id": tid, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "text": text, "voice": v.lang + "/" + v.name,
               "mode": mode, "flags": flags, "env": env or {}, "engine": eng.get("how"), "binary": argv[0] if not binary else binary,
               "wav": str(wav), "wav_sha256": hashlib.sha256(data).hexdigest(), "sample_rate": rate,
               "seconds": round(frames / rate, 3), "run_seconds": round(secs, 2)})
    _trace_path(tid).write_text(json.dumps(tr, separators=(",", ":")), encoding="utf-8")
    return tr


def _summary(tr, offset=0, limit=120):
    rows = tr["rows"][offset:offset + limit]
    out = {k: tr.get(k) for k in ("id", "text", "voice", "mode", "flags", "env", "engine", "wav", "wav_sha256",
                                  "sample_rate", "seconds", "stats", "words", "viterbi")}
    if tr.get("s2m") and tr["s2m"].get("info"):
        out["s2m_info"] = tr["s2m"]["info"]
    elif tr["mode"].get("s2m"):
        out["s2m_note"] = ("this engine build emits no Speechify 2 trace events; the rows show what was played but "
                           "not the learned selector's reasons (rebuild spfy_synth_trace)")
    out["rows"] = rows
    if offset + limit < len(tr["rows"]):
        out["rows_more"] = {"next_offset": offset + limit, "left": len(tr["rows"]) - offset - limit}
    return out


ROW_FIELDS = """Each row: k = half-phone index (use it with trace_slot), phrase / slot = the engine's slot, word, sound = the
played unit's half-phone (target = the slot's, shown only when it differs), uid, rec = recording, lp / dur = start and
length in ms within the recording, tc = target cost, rank = its place among n candidates by tc (0 = cheapest; a higher
rank means joins outweighed it; best_tc = the cheapest then), join = start / continues (the next unit of the same
recording) / switch, anchor = played inside a whole recorded word or syllable, join_cost / cheapest_join (joins=true),
s2m = the learned selector's rank by its local cost, n, local, and the decoded step (move, trans, cum)."""


# ---------------------------------------------------------------- tools: tracing

TRACE_DOC = """Synthesize `text` with spfy, tracing every decision, and return a trace id plus one row per half-phone
played.

voice: "en-US/tom", "en-US/tomnoaa", ... (see voices). k16: use the 16 kHz bank. s2m: Speechify 2 mode on (true), off
(false), or the voice's own default (null). env: extra engine variables, e.g. {"SPFY_S215_MODEL":
"/path/to/candidate.s215"} to try another model. binary: another spfy_synth_trace build to run (A/B a change). costs:
record the 3.0.5 cost components per candidate (for trace_slot). joins: also record the join costs into each played unit
(large dump; slower). top: candidates kept per slot by the Speechify 2 trace. limit: rows returned here (page the rest
with trace_rows). The WAV is written beside the trace; wav_sha256 compares runs byte for byte.

""" + ROW_FIELDS


@mcp.tool(description=TRACE_DOC)
def trace(text: str, voice: str = DEFAULT_VOICE, k16: bool = False, s2m: bool | None = None,
          env: dict[str, str] | None = None, binary: str | None = None, costs: bool = True, joins: bool = False,
          top: int = 20, limit: int = 120) -> dict:
    """Synthesize `text` with spfy, tracing every decision, and return a trace id plus one row per half-phone played.

    voice: "en-US/tom", "en-US/tomnoaa", ... (see voices). k16: use the 16 kHz bank. s2m: Speechify 2 mode on (true),
    off (false), or the voice's own default (null). env: extra engine variables, e.g. {"SPFY_S215_MODEL":
    "/path/to/candidate.s215"} to try another model. binary: another spfy_synth_trace build to run (A/B a change).
    costs: record the 3.0.5 cost components per candidate (for trace_slot). joins: also record the join costs into each
    played unit (large dump; slower). top: candidates kept per slot by the Speechify 2 trace. limit: rows returned
    here (page the rest with trace_rows). The WAV is written beside the trace; wav_sha256 compares runs byte for byte."""
    tr = _run(text, voice, k16, s2m, env, binary, costs, joins, max(1, min(int(top), 200)))
    return _summary(tr, 0, max(1, int(limit)))


@mcp.tool()
def trace_rows(id: str, offset: int = 0, limit: int = 120) -> dict:
    """Reopen a stored trace (any client's) by id: the same summary as trace, from row `offset`."""
    return _summary(_load(id), max(0, int(offset)), max(1, int(limit)))


@mcp.tool()
def trace_list(limit: int = 20) -> dict:
    """The most recent stored traces: id, when, voice, mode, text."""
    out = []
    if CACHE.is_dir():
        for p in sorted(CACHE.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:max(1, int(limit))]:
            try:
                t = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            out.append({"id": t["id"], "created": t["created"], "voice": t["voice"], "mode": t["mode"],
                        "env": t.get("env") or None, "text": t["text"][:120], "half_phones": t["stats"]["half_phones"]})
    return {"traces": out}


def _slot_key(tr, k=None, phrase=None, slot=None):
    if k is not None:
        if not 0 <= int(k) < len(tr["rows"]):
            raise ValueError(f"k must be 0..{len(tr['rows']) - 1}")
        r = tr["rows"][int(k)]
        return f"{r['phrase']}:{r['slot']}", r
    key = f"{int(phrase or 0)}:{int(slot)}"
    return key, next((r for r in tr["rows"] if f"{r['phrase']}:{r['slot']}" == key), None)


def _cand(v, uid, tc=None, comp=None, rank=None):
    u = _unit(v, uid)
    c = {"uid": uid, "rank": rank, "tc": tc, "rec": u.get("rec_name"), "phone": u.get("phone"), "half": u.get("half_name"),
         "lp": u.get("local_pos"), "dur": u.get("dur_like"), "ctx": u.get("ctx"),
         "f0_hz": [u.get("f0_start_hz"), u.get("f0_mid_hz"), u.get("f0_end_hz")], "context_cost": u.get("context_cost")}
    if comp:
        c["cost"] = comp
    return c


@mcp.tool()
def trace_slot(id: str, k: int | None = None, phrase: int | None = None, slot: int | None = None, top: int = 10) -> dict:
    """One half-phone of a trace in full: its targets, the played unit, and the `top` candidates (cheapest first) with
    every cost component. Name it by row k, or by phrase + slot.

    3.0.5 cost components (cost): total = pos + flag + ctx + dur + f0 (+ energy / bias when set). pos = prosodic
    position (pos_k: syllable in phrase, syllable type, word in phrase, syllable in word, phone in syllable; target
    positions in targets.pos_target), flag = the unit's stored context flag, ctx = neighbouring-phone costs (ctx_k: 4
    neighbours), dur = squared distance from the duration target, f0 = from the pitch target. joins (when the trace
    recorded them): the join cost from the unit actually before this one, and the cheapest predecessor if it differs.
    Speechify 2 (s2m; replaces the 3.0.5 list, whose pool only holds the selector's pick): s2m.slot = label, half,
    tg (stock targets: duration mean / var, pitch mean / var), n candidates, pick, pick_rank (-1 = not a candidate),
    swap (an SPFY_S215_SWAP override). s2m.candidates, cheapest first by local = w.E*e + w.U*uc + td: e = landing cost,
    uc = unit cost (minus the per-unit score), td = target distance, z = stay/leave score (below 0 = stay), stay /
    leave = that candidate's stay and leave costs. s2m.path = what the decoder did here: move = start / stay (next unit
    of the same recording) / jump / pair (a join the voice's table lists) / drop, from = the unit before, cum = the path
    cost so far = min(stay, jump) + own, prev = cum at the unit before, trans = the transition paid (for a jump the
    total; leave broken out), land / own = this slot's landing and own cost. s2m.props = the learned targets against
    the pick's own values (48 unnamed properties; their layout is the model packer's, reveng/s215). s2m.weights =
    the model's weights."""
    tr = _load(id)
    v = _voice(tr["voice"])
    key, row = _slot_key(tr, k, phrase, slot)
    s = tr["slots"].get(key)
    top = max(1, min(int(top), 100))
    out = {"id": id, "key": key, "row": row}
    sm = (tr.get("s2m") or {}).get("slots", {}).get(key)
    if s and not sm:
        comps = (s.get("comps") or {}).get("cands", {})
        out["target_phone"] = s["phone"]
        out["n_candidates"] = s["pool_n"]
        out["targets"] = (s.get("comps") or {}).get("targets")
        cl = [_cand(v, uid, tc, comps.get(str(uid)), i) for i, (uid, tc) in enumerate(s["cands"][:top])]
        if row and all(c["uid"] != row["uid"] for c in cl):
            i = next((i for i, (uid, _) in enumerate(s["cands"]) if uid == row["uid"]), None)
            tc = s["cands"][i][1] if i is not None else None
            cl.append(_cand(v, row["uid"], tc, comps.get(str(row["uid"])), i))
        out["candidates"] = cl
        if s.get("joins"):
            out["joins"] = s["joins"]
    if sm:
        kk = str(sm.get("k"))
        cl = sm.get("top", [])
        shown = cl[:top]
        if sm.get("pick") is not None and all(c.get("uid") != sm["pick"] for c in shown):
            shown += [c for c in cl if c.get("uid") == sm["pick"]]
        info = (tr.get("s2m") or {}).get("info") or {}
        out["s2m"] = {"slot": {x: sm[x] for x in sm if x != "top"},
                      "weights": info.get("w"),
                      "candidates": [dict(c, rank=sm.get("pick_rank") if c.get("uid") == sm.get("pick") else i,
                                          **{kx: vx for kx, vx in _cand(v, c.get("uid")).items() if kx not in ("uid", "rank", "tc")})
                                     for i, c in enumerate(shown)],
                      "path": tr["s2m"]["path"].get(kk), "props": tr["s2m"]["props"].get(kk)}
    return _trim(out, 120)


@mcp.tool()
def trace_diff(a_id: str | None = None, b_id: str | None = None, text: str | None = None, voice: str = DEFAULT_VOICE,
               a: dict | None = None, b: dict | None = None, limit: int = 30) -> dict:
    """Where two runs part, and why. Either two stored trace ids, or text + voice + two option sets a / b (keys of
    trace: k16, s2m, env, binary), e.g. a={"s2m": true}, b={"s2m": true, "env": {"SPFY_S215_MODEL": "/tmp/new.s215"}}.
    Returns: same_audio (WAV bytes equal), the half-phones whose unit differs, and for the first ones each side's unit
    with its cost and its rank in the OTHER run's candidate list (a unit missing there was not a candidate)."""
    def get(tid, opts):
        if tid:
            return _load(tid)
        if not text:
            raise ValueError("give a_id and b_id, or text with a and b")
        o = dict(opts or {})
        return _run(text, voice, o.get("k16", False), o.get("s2m"), o.get("env"), o.get("binary"),
                    o.get("costs", True), o.get("joins", False), int(o.get("top", 20)))
    ta, tb = get(a_id, a), get(b_id, b)
    ra = {f"{r['phrase']}:{r['slot']}": r for r in ta["rows"]}
    rb = {f"{r['phrase']}:{r['slot']}": r for r in tb["rows"]}
    aligned = set(ra) == set(rb)
    if aligned:
        pairs = [(k, ra[k], rb[k]) for k in sorted(ra, key=lambda x: tuple(int(y) for y in x.split(":")))]
    else:
        pairs = [(f"k{i}", x, y) for i, (x, y) in enumerate(zip(ta["rows"], tb["rows"]))]
    diffs = [(key, x, y) for key, x, y in pairs if x["uid"] != y["uid"]]

    def cross(tr, key, uid):
        sm = (tr.get("s2m") or {}).get("slots", {}).get(key)
        if sm:
            top = sm.get("top", [])
            i = next((i for i, c in enumerate(top) if c.get("uid") == uid), None)
            if i is None:
                return {"s2m_rank": None, "note": f"not among the selector's top {len(top)}"}
            rank = sm.get("pick_rank") if uid == sm.get("pick") else i
            return {"s2m_rank": rank, "local": top[i].get("local")}
        s = tr["slots"].get(key)
        if not s:
            return None
        i = next((i for i, (u, _) in enumerate(s["cands"]) if u == uid), None)
        return {"rank": i, "tc": s["cands"][i][1]} if i is not None else {"rank": None, "note": "not a candidate"}

    def side(r):
        return {x: r.get(x) for x in ("uid", "rec", "phone", "half", "tc", "rank", "join", "anchor", "s2m") if r.get(x) is not None}
    out = {"a": {x: ta[x] for x in ("id", "voice", "mode", "env", "wav_sha256", "seconds")},
           "b": {x: tb[x] for x in ("id", "voice", "mode", "env", "wav_sha256", "seconds")},
           "same_audio": ta["wav_sha256"] == tb["wav_sha256"], "same_slots": aligned,
           "half_phones": [len(ta["rows"]), len(tb["rows"])], "n_diff": len(diffs),
           "stats": {"a": ta["stats"], "b": tb["stats"]}}
    if not aligned:
        out["note"] = "the runs have different half-phone slots (other text processing); compared in row order"
    rows = []
    for key, x, y in diffs[:max(1, int(limit))]:
        d = {"key": key, "k": x["k"], "word": x.get("word"), "a": side(x), "b": side(y)}
        if aligned:
            d["a_unit_in_b"] = cross(tb, key, x["uid"])
            d["b_unit_in_a"] = cross(ta, key, y["uid"])
        rows.append(d)
    out["diffs"] = rows
    if len(diffs) > len(rows):
        out["diffs_more"] = len(diffs) - len(rows)
    return out


# ---------------------------------------------------------------- tools: the voice files

@mcp.tool()
def voices() -> dict:
    """Every voice in the repo: id, language, and what it can do (16 kHz bank, Speechify 2 model, s2m on by default)."""
    out = []
    for x in V.discover(str(PROJ_ROOT)):
        try:
            o = _voice(x["id"]).synth_options()
        except Exception as e:  # noqa: BLE001
            o = {"error": str(e)}
        out.append({"id": x["id"], "k16": bool(o.get("vdb16")), "s215": o.get("s215"), "s2m_default": o.get("s2m_default")})
    return {"voices": out}


@mcp.tool()
def voice_info(voice: str = DEFAULT_VOICE) -> dict:
    """A voice's overview: unit and recording counts, sound labels, its audio files, what synthesis options it has,
    and the files in its folder (what the Voice files tab shows)."""
    return _trim(_api("/api/voice/overview", voice=voice), 80)


@mcp.tool()
def unit(uid: int, voice: str = DEFAULT_VOICE) -> dict:
    """Everything known about one unit: recording, position, pitch, context, the candidate lists and word / syllable
    spans holding it, its neighbours (what the VIN tab's unit page shows)."""
    return _trim(_api(f"/api/vin/unit/{int(uid)}", voice=voice), 60)


@mcp.tool()
def recording(key: str, voice: str = DEFAULT_VOICE, marks: bool = False, limit: int = 80) -> dict:
    """One recording by name, uid:N, id:N (stored file id), #N (index position) or a number: where it is in the vdb,
    its units, its cuts (dropped units), its word / syllable spans. marks: add the pitch marks."""
    return _trim(_api(f"/api/recording/{key}", voice=voice, marks=marks or None), max(1, int(limit)))


@mcp.tool()
def resolve(q: str, voice: str = DEFAULT_VOICE) -> dict:
    """Every reading of a name or number: uid:N, id:N, #N, a bare number, a recording name, a word or syllable."""
    return _trim(_api("/api/resolve", voice=voice, q=q), 60)


@mcp.tool()
def recordings(voice: str = DEFAULT_VOICE, q: str = "", sort: str = "name", desc: bool = False, page: int = 0,
               per_page: int = 50) -> dict:
    """The VDB tab's recording list. q: part of a name, or any key resolve understands. sort: name, duration, index,
    id or holes (cuts)."""
    return _trim(_api("/api/vdb/recordings", voice=voice, q=q, sort=sort, sort_dir="desc" if desc else "asc",
                      page=page, per_page=per_page), 200)


VIN_TABLES = {
    "chunks": ("/api/vin/chunks", "the VIN's chunks with offsets and sizes"),
    "list_info": ("/api/vin/list_info", "the LIST chunk"),
    "vers": ("/api/vin/vers", "version"),
    "cnts": ("/api/vin/cnts", "counts"),
    "unit_fields": ("/api/vin/unit_fields", "the unit record layout"),
    "units": ("/api/vin/units", "unit table; params: page, per_page, phone, fidx, rec, lo, hi, after_hole"),
    "feat": ("/api/vin/feat", "feature summary"),
    "feat_values": ("/api/vin/feat/values/{key}", "values of one feature; params: key, q"),
    "filenames": ("/api/vin/feat/filenames", "recording file names; params: q"),
    "f0tr": ("/api/vin/f0tr", "the pitch tree (large)"),
    "durt": ("/api/vin/durt", "the duration trees, by phone"),
    "durt_phone": ("/api/vin/durt/{phone}", "one phone's duration tree; params: phone"),
    "tree_summary": ("/api/vin/tree_summary/{tag}", "summary of a tree; params: tag = f0tr or durt"),
    "hash_stats": ("/api/vin/hash/stats", "join-cost hash statistics"),
    "hash_lookup": ("/api/vin/hash/lookup", "stored join cost of a unit pair; params: left, right (uids)"),
    "hash_partners": ("/api/vin/hash/partners", "stored joins of one unit; params: uid, limit"),
    "mean": ("/api/vin/mean", "the mean chunk"),
    "hist": ("/api/vin/hist", "the hist chunk"),
    "prsl_stats": ("/api/vin/prsl/stats", "candidate-list statistics"),
    "prsl_lookup": ("/api/vin/prsl/lookup", "one candidate list; params: key, or left/center/right (half-phone names "
                    "like k2 s2 t2, * = any), or uid (the lists holding that unit)"),
    "ccos": ("/api/vin/ccos", "context-cost tables"),
    "ccos_matrix": ("/api/vin/ccos/matrix", "one context-cost matrix; params: hp, slot"),
    "cklx": ("/api/vin/cklx", "word / syllable index; params: group, q, page, per_page"),
    "ckls": ("/api/vin/ckls", "word / syllable span records; params: group, q, rec, uid, page, per_page"),
    "recording_tokens": ("/api/vin/recording_tokens/{rec}", "a recording's words and syllables; params: rec"),
    "search_words": ("/api/vin/search_words", "recorded words containing q; params: q"),
}


@mcp.tool()
def vin(table: str, voice: str = DEFAULT_VOICE, params: dict | None = None, limit: int = 60) -> dict:
    """The voice index (.vin) as the VIN tab reads it. table: chunks, list_info, vers, cnts, unit_fields, units, feat,
    feat_values, filenames, f0tr, durt, durt_phone, tree_summary, hash_stats, hash_lookup, hash_partners, mean, hist,
    prsl_stats, prsl_lookup, ccos, ccos_matrix, cklx, ckls, recording_tokens, search_words. params: that table's
    parameters (call with table="help" for the list). limit: list items returned."""
    if table == "help" or table not in VIN_TABLES:
        return {"tables": {k: d for k, (_, d) in VIN_TABLES.items()}, **({} if table == "help" else {"error": f"no table '{table}'"})}
    path, _ = VIN_TABLES[table]
    p = dict(params or {})
    for name in ("key", "phone", "tag", "rec"):
        if "{" + name + "}" in path:
            if name not in p:
                return {"error": f"table '{table}' needs params.{name}"}
            path = path.replace("{" + name + "}", str(p.pop(name)))
    return _trim(_api(path, voice=voice, **p), max(1, int(limit)))


@mcp.tool()
def vcf(voice: str = DEFAULT_VOICE, raw: bool = False) -> dict:
    """The voice's selector settings (.vcf): scalar weights, weight lists and cost matrices. raw: include the XML."""
    d = _api("/api/vcf", voice=voice)
    if not raw and isinstance(d, dict):
        d.pop("xml", None)
    return _trim(d, 120)


if __name__ == "__main__":
    mcp.run()
