"""
Speechify voice visualizer - Flask backend.
Run: python viz/run_viz.py   (or python viz/app.py)

Every voice under <lang>/<voice>/ is served (en-US, es-MX, fr-CA, ...); the `voice` query parameter is
"lang/name" or a bare name. All file layouts live in viz/parsers/voice.py. Synthesis tracing runs our own
engine (spfy_synth_trace): native where a native build exists, never the vendor's Speechify.exe.
"""
import collections
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJ_ROOT)

from flask import Flask, Response, jsonify, request, send_from_directory  # noqa: E402

from viz.parsers import voice as V  # noqa: E402

app = Flask(__name__, static_folder='static')


def _default_voice():
    vs = V.discover(PROJ_ROOT)
    for v in vs:
        if v["id"] == "en-US/tom":
            return v["id"]
    return vs[0]["id"] if vs else None


def _voice():
    """(Voice, id) for the request's `voice` parameter"""
    vid = request.args.get("voice") or _default_voice() or ""
    try:
        return V.get(PROJ_ROOT, vid), vid
    except (ValueError, OSError, KeyError) as e:
        print(f"  voice '{vid}' failed to load: {e}")
        return None, vid


def _need_voice():
    v, vid = _voice()
    if v is None:
        return None, (jsonify({"error": f"Voice '{vid}' not found"}), 404)
    return v, None


def _page():
    return request.args.get("page", 0, type=int), min(request.args.get("per_page", 50, type=int), 1000)


# -- static (no-cache so edits show up on reload) --

@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html', max_age=0)


@app.route('/favicon.ico')
def favicon():
    return Response(status=204)


@app.route('/static/<path:path>')
def serve_static(path):
    resp = send_from_directory(app.static_folder, path)
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp


# -- voices --

@app.route('/api/voices')
def api_voices():
    return jsonify(V.discover(PROJ_ROOT))


@app.route('/api/voices/current')
def api_voices_current():
    return jsonify({"voice": _default_voice()})


@app.route('/api/voices/select', methods=['POST'])
def api_voices_select():
    """Kept for the page's voice selector. Nothing to restart: spfy takes the voice per run."""
    body = request.get_json(force=True) or {}
    vid = (body.get('id') or body.get('name') or '').strip()
    hit = [v for v in V.discover(PROJ_ROOT) if vid in (v["id"], v["name"])]
    if not hit:
        return jsonify({"error": f"Voice '{vid}' not found"}), 404
    return jsonify({"ok": True, "voice": hit[0]["id"]})


@app.route('/api/voice/overview')
def api_voice_overview():
    v, err = _need_voice()
    return err or jsonify(v.overview())


@app.route('/api/resolve')
def api_resolve():
    """Any way of naming a recording or unit -> the readings that exist (see Voice.resolve)."""
    v, err = _need_voice()
    return err or jsonify({"query": request.args.get("q", ""), "matches": v.resolve(request.args.get("q", ""))})


def _rec_name(v, key):
    """recording given by name, uid:N, id:N, #N or a bare number that has exactly one reading"""
    if key in v.file_id or (v.vdb() and key in v.vdb().by_name):
        return key
    m = v.resolve(key)
    names = {x["rec_name"] for x in m if x["kind"] in ("uid", "file_id", "index", "name")}
    return names.pop() if len(names) == 1 else None


# -- VIN --

@app.route('/api/vin/chunks')
def api_vin_chunks():
    v, err = _need_voice()
    return err or jsonify(v.chunks())


@app.route('/api/vin/list_info')
def api_vin_list_info():
    v, err = _need_voice()
    return err or jsonify(v.list_info())


@app.route('/api/vin/vers')
def api_vin_vers():
    v, err = _need_voice()
    return err or jsonify({"version": v.vers()})


@app.route('/api/vin/cnts')
def api_vin_cnts():
    v, err = _need_voice()
    return err or jsonify(v.cnts())


@app.route('/api/vin/unit_fields')
def api_vin_unit_fields():
    v, err = _need_voice()
    return err or jsonify(v.unit_fields())


@app.route('/api/vin/units')
def api_vin_units():
    """Filters: phone, fidx (stored file id), rec (name / uid:N / id:N / #N), lo, hi (uid range), after_hole=1."""
    v, err = _need_voice()
    if err:
        return err
    page, per_page = _page()
    per_page = request.args.get("per_page", 100, type=int)
    fid = request.args.get("fidx", None, type=int)
    rec = request.args.get("rec", "").strip()
    if rec:
        nm = _rec_name(v, rec)
        if nm is None:
            return jsonify({"items": [], "total": 0, "page": 0, "per_page": per_page, "error": f"'{rec}' names no single recording"})
        fid = v.file_id.get(nm, -1)
    return jsonify(v.units_page(page, per_page, request.args.get("phone") or None, fid,
                                request.args.get("lo", None, type=int), request.args.get("hi", None, type=int),
                                request.args.get("after_hole", "") in ("1", "true")))


@app.route('/api/vin/unit/<int:uid>')
def api_vin_unit(uid):
    v, err = _need_voice()
    if err:
        return err
    u = v.unit(uid)
    if u is None:
        return jsonify({"error": "Unit not found"}), 404
    u["prsl"] = (v.prsl_of_uid(uid) or {}).get("groups", [])
    u["spans"] = [dict(r, group=g) for g in v.ckls() for r in v.ckls_page(g, 0, 20, uid=uid)["items"]]
    u["prev"], u["next"] = v.unit(uid - 1), v.unit(uid + 1)
    if u["next"]:
        u["join_next"] = v.hash_lookup(uid, uid + 1)
    return jsonify(u)


@app.route('/api/vin/feat')
def api_vin_feat():
    v, err = _need_voice()
    return err or jsonify(v.feat_summary())


@app.route('/api/vin/feat/values/<key>')
def api_vin_feat_values(key):
    v, err = _need_voice()
    if err:
        return err
    vals = v.feat_values(key)
    if vals is None:
        return jsonify({"error": f"feat key '{key}' not found"}), 404
    q = request.args.get("q", "").lower()
    if q:
        vals = [x for x in vals if q in x["value"].lower() or q == str(x["id"])]
    page, per_page = _page()
    return jsonify({"key": key, "total": len(vals), "page": page, "items": vals[page * per_page:(page + 1) * per_page]})


@app.route('/api/vin/feat/filenames')
def api_vin_filenames():
    v, err = _need_voice()
    if err:
        return err
    q = request.args.get("q", "").lower()
    page, per_page = _page()
    items = sorted(v.filenames.items())
    if q:
        items = [(i, n) for i, n in items if q in n.lower() or q == str(i)]
    return jsonify({"items": [{"stored_id": i, "name": n} for i, n in items[page * per_page:(page + 1) * per_page]], "total": len(items), "page": page})


@app.route('/api/vin/f0tr')
def api_vin_f0tr():
    v, err = _need_voice()
    if err:
        return err
    t = v.trees("f0tr")
    if t is None:
        return jsonify(None)
    tr = t["trees"][0] if t["trees"] else {"nodes": []}
    return jsonify({"labels": t["labels"], "questions": t["questions"], "nodes": tr["nodes"]})


@app.route('/api/vin/durt')
def api_vin_durt():
    v, err = _need_voice()
    return err or jsonify(v.trees("durt"))


@app.route('/api/vin/durt/<phone>')
def api_vin_durt_phone(phone):
    v, err = _need_voice()
    if err:
        return err
    for tr in (v.trees("durt") or {"trees": []})["trees"]:
        if tr["phone"] == phone or str(tr["tree_idx"]) == phone:
            return jsonify(tr)
    return jsonify({"error": f"Phone '{phone}' not found"}), 404


@app.route('/api/vin/tree_summary/<tag>')
def api_vin_tree_summary(tag):
    v, err = _need_voice()
    if err:
        return err
    if tag not in ("f0tr", "durt"):
        return jsonify({"error": "tag must be f0tr or durt"}), 400
    return jsonify(v.tree_summary(tag))


@app.route('/api/vin/hash/stats')
def api_vin_hash_stats():
    v, err = _need_voice()
    return err or jsonify(v.hash_stats())


@app.route('/api/vin/hash/lookup')
def api_vin_hash_lookup():
    v, err = _need_voice()
    if err:
        return err
    left, right = request.args.get("left", type=int), request.args.get("right", type=int)
    if left is None or right is None:
        return jsonify({"error": "left and right params required"}), 400
    out = v.hash_lookup(left, right) or {"left": left, "right": right, "cost": None}
    out["left_unit"], out["right_unit"] = v.unit(left), v.unit(right)
    return jsonify(out)


@app.route('/api/vin/hash/partners')
def api_vin_hash_partners():
    v, err = _need_voice()
    if err:
        return err
    uid = request.args.get("uid", type=int)
    if uid is None:
        return jsonify({"error": "uid param required"}), 400
    return jsonify(v.hash_partners(uid, request.args.get("limit", 200, type=int)))


@app.route('/api/vin/mean')
def api_vin_mean():
    v, err = _need_voice()
    return err or jsonify(v.mean())


@app.route('/api/vin/hist')
def api_vin_hist():
    v, err = _need_voice()
    return err or jsonify(v.hist())


@app.route('/api/vin/prsl/stats')
def api_vin_prsl_stats():
    v, err = _need_voice()
    return err or jsonify(v.prsl_stats())


@app.route('/api/vin/prsl/lookup')
def api_vin_prsl_lookup():
    """One group, named by key=N, by left/center/right (half-phone ids or names such as k2 s2 t2, * = any side),
    or the old left_hp / center_hp / right_hp ids. uid=N lists the groups a unit sits in instead."""
    v, err = _need_voice()
    if err:
        return err
    a = request.args
    if a.get("uid", type=int) is not None:
        return jsonify(v.prsl_of_uid(a.get("uid", type=int)))
    key = a.get("key", type=int)
    if key is None:
        ids = [v.hp_id(a.get(n) if a.get(n) not in (None, "") else a.get(n + "_hp")) for n in ("left", "center", "right")]
        if ids[1] is None or -1 in ids:
            return jsonify({"error": "give key, or center plus left / right (ids or names); unknown half-phone name"}), 400
        if ids[0] is None or ids[2] is None:
            return jsonify(v.prsl_find(ids[0], ids[1], ids[2]))
        key = ids[0] * 10000 + ids[1] * 100 + ids[2]
    g = v.prsl_group(key)
    if g is None:
        return jsonify(dict(v.prsl_key(key), candidates=None, n_candidates=0, context_key=key))
    g["context_key"] = key
    return jsonify(g)


@app.route('/api/vin/ccos')
def api_vin_ccos():
    v, err = _need_voice()
    return err or jsonify(v.ccos())


@app.route('/api/vin/ccos/matrix')
def api_vin_ccos_matrix():
    v, err = _need_voice()
    if err:
        return err
    m = v.ccos_matrix(request.args.get("hp", 0, type=int), request.args.get("slot", 0, type=int))
    return jsonify(m) if m else (jsonify({"error": "no such table"}), 404)


@app.route('/api/vin/cklx')
def api_vin_cklx():
    v, err = _need_voice()
    if err:
        return err
    page, per_page = _page()
    groups = list(v.cklx())
    group = request.args.get("group") or (groups[0] if groups else "")
    if group not in groups:
        return jsonify({"error": f"Group '{group}' not found"}), 404
    return jsonify(v.cklx_page(group, page, per_page, request.args.get("q", "")))


@app.route('/api/vin/ckls')
def api_vin_ckls():
    """The span records themselves. Filters: group, q (text), rec (recording, any key), uid (spans holding that unit)."""
    v, err = _need_voice()
    if err:
        return err
    page, per_page = _page()
    groups = list(v.ckls())
    group = request.args.get("group") or (groups[0] if groups else "")
    rec = request.args.get("rec", "").strip()
    if rec:
        rec = _rec_name(v, rec) or rec
    return jsonify(v.ckls_page(group, page, per_page, request.args.get("q", ""), rec, request.args.get("uid", None, type=int)))


@app.route('/api/vin/recording_tokens/<path:rec_name>')
def api_vin_recording_tokens(rec_name):
    v, err = _need_voice()
    if err:
        return err
    t = v.ckls_by_recording().get(rec_name, {})
    return jsonify({"words": t.get("_WORD_", []), "syllables": t.get("_SYL_", [])})


@app.route('/api/vin/search_words')
def api_vin_search_words():
    v, err = _need_voice()
    if err:
        return err
    q = request.args.get("q", "").strip().lower()
    if not q:
        return jsonify({"error": "q param required"}), 400
    matches = []
    for g, ents in v.cklx().items():
        recs = v.ckls().get(g, [])
        for e in ents:
            if q in e["key"].lower():
                matches.append({"word": e["key"], "group": g, "posting_count": len(e["postings"]), "postings": e["postings"],
                                "recordings": sorted({recs[i]["filename"] for i in e["postings"] if i < len(recs)})})
    return jsonify({"query": q, "matches": matches})


@app.route('/api/vin/units_for_recording/<path:key>')
def api_vin_units_for_recording(key):
    v, err = _need_voice()
    if err:
        return err
    nm = _rec_name(v, key)
    return jsonify(v.recording(nm)["units"] if nm else [])


@app.route('/api/recording/<path:key>')
def api_recording(key):
    """Everything about one recording: where it is, its units, its holes, its word / syllable spans."""
    v, err = _need_voice()
    if err:
        return err
    nm = _rec_name(v, key)
    if nm is None:
        return jsonify({"error": f"'{key}' names no single recording", "matches": v.resolve(key)}), 404
    r = v.recording(nm)
    if request.args.get("marks"):
        r["pitch_marks"] = v.pitch_marks([u["uid"] for u in r["units"]])
    return jsonify(r)


# -- VDB --

@app.route('/api/vdb/recordings')
def api_vdb_recordings():
    """q: part of a name, or any key Voice.resolve understands (uid:N, id:N, #N, a number, a word)."""
    v, err = _need_voice()
    if err:
        return err
    q = request.args.get("q", "").strip()
    page, per_page = _page()
    sort, desc = request.args.get("sort", "name"), request.args.get("sort_dir", "asc") == "desc"
    recs = v.recordings()
    how = None
    if q:
        ql = q.lower()
        by_name = [r for r in recs if ql in r["name"].lower()]
        res = v.resolve(q)
        exact = [m for m in res if m["kind"] in ("uid", "file_id", "index", "name")]
        if exact and not (by_name and not re.search(r"\d", q) and ":" not in q and "#" not in q):
            names = {m["rec_name"]: m for m in exact}
            recs = [dict(r, matched=names[r["name"]]["label"], matched_uid=names[r["name"]]["uid"]) for r in recs if r["name"] in names]
            how = "key"
        elif by_name:
            recs, how = by_name, "name"
        else:
            names = {}
            for m in res:
                names.setdefault(m["rec_name"], m)
            recs = [dict(r, matched=names[r["name"]]["label"], matched_uid=names[r["name"]]["uid"]) for r in recs if r["name"] in names]
            how = "word"
    key = {"name": "name", "duration": "duration_ms", "size": "size", "index": "index", "holes": "n_holes", "units": "n_units", "id": "file_id"}.get(sort, "name")
    recs = sorted(recs, key=lambda r: (r.get(key) is None, r.get(key) or 0), reverse=desc)
    return jsonify({"items": recs[page * per_page:(page + 1) * per_page], "total": len(recs), "page": page, "matched_by": how})


@app.route('/api/vdb/audio/<path:rec_name>.wav')
def api_vdb_audio(rec_name):
    v, err = _need_voice()
    if err:
        return err
    x, rate = v.rec_pcm(rec_name, request.args.get("vdb"))
    if x is None:
        return jsonify({"error": "Recording not found"}), 404
    return Response(V.wav_bytes(x, rate), mimetype='audio/wav')


@app.route('/api/vdb/unit_audio/<int:uid>.wav')
def api_vdb_unit_audio(uid):
    v, err = _need_voice()
    if err:
        return err
    if not 0 <= uid < v.n:
        return jsonify({"error": "Unit not found"}), 404
    x, rate = v.unit_pcm(uid, request.args.get("vdb"), request.args.get("pad", 0, type=int))
    if x is None or not len(x):
        return jsonify({"error": "No audio for this unit"}), 404
    return Response(V.wav_bytes(x, rate), mimetype='audio/wav')


@app.route('/api/vdb/span_audio/<int:a>-<int:z>.wav')
def api_vdb_span_audio(a, z):
    """units a..z of one recording, played from the start of a to the end of z (cuts inside are heard)"""
    v, err = _need_voice()
    if err:
        return err
    if not 0 <= a <= z < v.n or v.file_idx[a] != v.file_idx[z]:
        return jsonify({"error": "not a span inside one recording"}), 404
    x, rate = v.rec_pcm(v.filenames.get(int(v.file_idx[a]), ""), request.args.get("vdb"))
    if x is None:
        return jsonify({"error": "No audio"}), 404
    k = rate // 1000
    seg = x[int(v.lp[a]) * k:(int(v.lp[z]) + int(v.dur[z])) * k]
    if not len(seg):
        return jsonify({"error": "No audio"}), 404
    return Response(V.wav_bytes(seg, rate), mimetype='audio/wav')


@app.route('/api/vdb/waveform/<path:rec_name>')
def api_vdb_waveform(rec_name):
    v, err = _need_voice()
    if err:
        return err
    data = v.waveform(rec_name, request.args.get("vdb"))
    return jsonify(data) if data else (jsonify({"error": "Recording not found"}), 404)


# -- VCF --

@app.route('/api/vcf')
def api_vcf():
    v, err = _need_voice()
    if err:
        return err
    c = v.vcf()
    return jsonify(c) if c else (jsonify({"error": "This voice has no VCF"}), 404)


# -- synthesis tracing: spfy only, run on this machine --

def _unit_or_stub(v, uid):
    u = v.unit(uid) if v is not None and isinstance(uid, int) else None
    return u or {"uid": uid, "phone": "?", "half": 0, "local_pos": 0, "dur_like": 0, "file_idx": -1, "rec_name": "?"}


def _build_dir():
    """where spfy/build_linux.sh puts the native build (its own default, unless BUILD_DIR is set)"""
    if os.environ.get("BUILD_DIR"):
        return os.environ["BUILD_DIR"]
    try:
        with open(os.path.join(PROJ_ROOT, "spfy", "build_linux.sh"), encoding="utf-8") as f:
            m = re.search(r'BUILD_DIR="\$\{BUILD_DIR:-([^}"]+)\}"', f.read())
        return m.group(1) if m else None
    except OSError:
        return None


def _trace_engine():
    """How to run our traced engine here -> dict(argv, native, how) or dict(argv=None, hint).
    A native binary always wins; on a non-Windows machine the Windows build is only used through wine as a last
    resort, and the page is told so instead of being shown a path."""
    win = platform.system() == "Windows"
    env = os.environ.get('SPFY_SYNTH_TRACE') or os.environ.get('SPFY_SYNTH_TRACE_EXE')
    exe_name = "spfy_synth_trace.exe" if win else "spfy_synth_trace"
    cands = [env] if env else []
    cands.append(os.path.join(PROJ_ROOT, "bin", exe_name))
    bd = _build_dir()
    if bd:
        cands.append(os.path.join(bd, "src", "cli", exe_name))
    for c in cands:
        if c and os.path.isfile(c):
            if win or not c.lower().endswith(".exe"):
                return {"argv": [c], "native": True, "how": f"native {platform.system()} build of spfy"}
            if shutil.which("wine"):
                return {"argv": ["wine", c], "native": False, "how": "Windows build of spfy, run through wine"}
    wexe = os.path.join(PROJ_ROOT, "bin", "spfy_synth_trace.exe")
    if not win and os.path.isfile(wexe) and shutil.which("wine"):
        return {"argv": ["wine", wexe], "native": False, "how": "Windows build of spfy, run through wine"}
    return {"argv": None, "native": False,
            "hint": "spfy is not built here. Run spfy\\build.bat" if win else "spfy is not built here. Run spfy/build_linux.sh"}


def _voice_assets(v, which=None):
    """(vin, vdb, vcf) paths for a run; the 8 kHz file unless another is asked for"""
    vdb = v.vdbs.get(which) if which else v.vdb()
    vcf = v.dir / f"{v.name}.vcf"
    if vdb is None or not vcf.exists():
        return None
    return str(v.vin_path), str(vdb.path), str(vcf)


def _flag(x):
    """a request value -> True / False, or None when it was not given"""
    if x is None or x == "":
        return None
    if isinstance(x, bool):
        return x
    return str(x).strip().lower() in ("1", "true", "on", "yes")


def _synth_plan(v, k16, s2m, which=None):
    """-> (flags, vdb file, mode) for one run, or (None, why, None) when the voice cannot do what was asked.
    As the desktop GUI runs spfy (spfy/gui/src-tauri/src/main.rs synth_wav): --16k for the 16 kHz bank; -2 or --no-s2m
    only when the choice was made, otherwise the voice's own .s2m-enable decides."""
    o = v.synth_options()
    flags = []
    if k16:
        if not o["vdb16"] or o["vdb16"] not in v.vdbs:
            return None, f"{v.name} has no 16 kHz bank ({v.name}16.vdb)", None
        which = o["vdb16"]
        flags.append("--16k")
    if s2m and not o["s215"]:
        return None, f"{v.name} has no Speechify 2 model ({v.name}.s215)", None
    if s2m is not None:
        flags.append("-2" if s2m else "--no-s2m")
    vdb = v.vdbs.get(which) if which else v.vdb()
    mode = {"k16": bool(vdb is not None and vdb.rate == 16000), "s2m": o["s2m_default"] if s2m is None else s2m}
    return flags, which, mode


def _run_argv(eng, v, txt_path, wav_path, flags, which=None):
    """The text goes in a file (-f), as the GUI passes it, so a text that starts with '-' is never read as a flag."""
    assets = _voice_assets(v, which)
    if not assets:
        return None
    return eng["argv"] + ["--trace-stream", "--silent", *flags, "-f", txt_path, *assets, wav_path]


def _synth_env(why_path):
    """With SPFY_S2M_ERROR_FILE set, a Speechify 2 model that cannot be used makes spfy write the reason there, speak
    nothing and exit 3, instead of quietly speaking with the 3.0.5 selector. The weekly update check (a GitHub request
    after the WAV is written) is off: a page waiting on the run has no use for it."""
    return dict(os.environ, SPFY_S2M_ERROR_FILE=why_path, SPFY_NO_UPDATE_CHECK="1")


def _synth_error(v, rc, why_path, stderr):
    """None when the run succeeded, else what to tell the user; paths of this machine are cut down to file names"""
    msg = ""
    if rc == 3:
        try:
            with open(why_path, encoding="utf-8", errors="replace") as f:
                reason = f.read().strip()
        except OSError:
            reason = ""
        if reason:
            msg = f"Speechify 2 mode: {reason.rstrip('.')}."
    if not msg and rc != 0:
        msg = (stderr or "").strip()[-400:] or f"spfy exited with code {rc}"
    if not msg:
        return None
    for d in (str(v.dir), str(v.dir.resolve()), PROJ_ROOT):
        msg = msg.replace(d + os.sep, "")
    return msg


def _wav_name(kind):
    return f"{kind}_{int(time.time())}_{secrets.token_hex(3)}.wav"


def _trace_line(raw):
    """one line of spfy's trace stream -> str. Word texts come from the front end in Latin-1 ("mañana" holds byte 0xF1),
    so a line that is not UTF-8 is read as Latin-1."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


@app.route('/api/synth', methods=['POST'])
def api_synth():
    """Batch trace for the Synthesis Tracer tab: runs spfy, reshapes its event stream.
    Body: text, voice, and optionally k16 (16 kHz bank), s2m (true = -2, false = --no-s2m, absent = the voice's default)."""
    body = request.get_json(force=True) or {}
    text = body.get("text", "")
    if not text or not text.strip():
        return jsonify({"error": "No text provided"}), 400
    vid = body.get("voice") or _default_voice()
    eng = _trace_engine()
    if not eng["argv"]:
        return jsonify({"error": eng["hint"]}), 503
    v = V.get(PROJ_ROOT, vid)
    if v is None:
        return jsonify({"error": f"Voice '{vid}' not found"}), 404
    flags, which, mode = _synth_plan(v, _flag(body.get("k16")), _flag(body.get("s2m")), body.get("vdb"))
    if flags is None:
        return jsonify({"error": which}), 400
    wav_dir = os.path.join(app.static_folder, "synth_output")
    os.makedirs(wav_dir, exist_ok=True)
    wav_name = _wav_name("synth")
    with tempfile.TemporaryDirectory(prefix="viz_synth_") as td:
        txt, why = os.path.join(td, "text.txt"), os.path.join(td, "s2m.txt")
        with open(txt, "w", encoding="utf-8") as f:
            f.write(text)
        argv = _run_argv(eng, v, txt, os.path.join(wav_dir, wav_name), flags, which)
        if argv is None:
            return jsonify({"error": f"Voice '{vid}' lacks a vdb or vcf"}), 404
        try:
            proc = subprocess.run(argv, capture_output=True, timeout=120, env=_synth_env(why))
        except subprocess.TimeoutExpired:
            return jsonify({"error": "Synthesis timed out (120s)"}), 500
        err = _synth_error(v, proc.returncode, why, proc.stderr.decode("utf-8", "replace"))
    if err:
        try:
            os.remove(os.path.join(wav_dir, wav_name))
        except OSError:
            pass
        if err.startswith("Speechify 2 mode"):
            return jsonify({"error": err, "mode": mode}), 400
        return jsonify({"error": f"Synthesis failed: {err}", "mode": mode}), 500

    slots, picks, words, runs = {}, [], [], []
    for raw in proc.stdout.splitlines():
        line = _trace_line(raw).strip()
        if not line or line[0] != '{':
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        st, d = obj.get("stage"), obj.get("data", {})
        if st == "slot":
            slots[d["slot"]] = {"phone": d.get("phone"), "pool_n": d.get("pool_n", 0), "cands": [], "pick": None}
        elif st == "cand":
            s = slots.get(d["slot"])
            if s is not None:
                s["cands"].append((d["uid"], d["tc"]))
        elif st == "pick":
            s = slots.get(d["slot"])
            if s is not None:
                s["pick"] = d["uid"]
            picks.append({"slot": d["slot"], "uid": d["uid"], "anchor": d.get("anchor")})
        elif st == "unit":
            runs.append((d["slot"], d["uid"], d.get("run", 1)))
        elif st == "word":
            words.append({"word": d.get("text", "?"), "phones": [{"phone": p, "stress": 0} for p in d.get("phones", [])]})

    # What was PLAYED, half-phone by half-phone, comes from the unit events (a run of consecutive units each). The pick
    # events are only the search's own nodes: a whole recorded word or syllable wins as ONE node, and an engine built
    # before 2026-11-26 reports no pick for its half-phones, so they must not be the source of the list.
    by_slot = {}
    for slot, uid, run in runs:
        for i in range(run):
            by_slot.setdefault(slot + i, uid + i)
    picked = {p["slot"]: p for p in picks}
    for p in picks:
        by_slot.setdefault(p["slot"], p["uid"])
    order = sorted(by_slot)
    wsola_units, pre = [], []
    for slot in order:
        uid = by_slot[slot]
        u = dict(_unit_or_stub(v, uid))
        p = picked.get(slot)
        anchor = (p is None) or bool(p.get("anchor"))
        if anchor:
            sp = v.span_of(uid) if isinstance(uid, int) else None
            u["anchor"] = (f"whole {'word' if 'WORD' in sp['group'] else 'syllable'} \"{sp['text']}\" (units {sp['span_start']}-{sp['span_end']})"
                           if sp else "part of a whole word / syllable")
        wsola_units.append(u)
        # per slot: the candidate that is best on target cost alone, plus the top few; a mismatch with the pick means
        # the join cost changed the choice. Does not apply inside a whole word / syllable.
        s = slots.get(slot, {})
        cands = [] if anchor else s.get("cands", [])
        best = min(cands, key=lambda c: c[1]) if cands else (uid, 0.0)
        top = sorted(cands, key=lambda c: c[1])[:6] if cands else [(uid, 0.0)]
        hp = dict(_unit_or_stub(v, best[0]))
        hp.update({"total": best[1], "n_cand": s.get("pool_n", len(cands)), "top": [{"uid": x, "total": t} for x, t in top], "anchor": u.get("anchor")})
        pre.append(hp)
    vdb = v.vdbs.get(which) if which else v.vdb()
    return jsonify({"ok": True, "wav_url": f"/static/synth_output/{wav_name}", "wsola_units": wsola_units, "pre_prune_hps": pre,
                    "word_phones": words, "n_hps": len(pre), "n_wsola": len(wsola_units), "mode": mode,
                    "vdb": vdb.path.name if vdb else None, "sample_rate": vdb.rate if vdb else None})


@app.route('/api/synth/stream/status')
def api_synth_stream_status():
    eng = _trace_engine()
    return jsonify({"available": eng["argv"] is not None, "engine": "spfy", "native": eng.get("native", False),
                    "how": eng.get("how"), "hint": eng.get("hint"), "platform": platform.system()})


def sse(obj):
    return f"data: {json.dumps(obj, separators=(',', ':'))}\n\n"


@app.route('/api/synth/stream')
def api_synth_stream():
    """SSE: spawns spfy with tracing on and relays its NDJSON events as they arrive. Takes k16 and s2m as /api/synth
    does; the meta event is given the run's vdb and mode. A voice that cannot do what was asked gets a single error
    event (an EventSource never sees the body of an HTTP error)."""
    text = request.args.get("text", "").strip()
    if not text:
        return jsonify({"error": "No text provided"}), 400
    eng = _trace_engine()
    if not eng["argv"]:
        return jsonify({"error": eng["hint"]}), 503
    v, vid = _voice()
    if v is None:
        return jsonify({"error": f"Voice '{vid}' not found"}), 404
    flags, which, mode = _synth_plan(v, _flag(request.args.get("k16")), _flag(request.args.get("s2m")), request.args.get("vdb"))
    if flags is None:
        return Response(sse({"stage": "error", "data": {"message": which}}), mimetype='text/event-stream',
                        headers={'Cache-Control': 'no-cache'})
    wav_dir = os.path.join(app.static_folder, "synth_output")
    os.makedirs(wav_dir, exist_ok=True)
    wav_name = _wav_name("live")
    wav_path = os.path.join(wav_dir, wav_name)
    td = tempfile.mkdtemp(prefix="viz_live_")
    txt, why = os.path.join(td, "text.txt"), os.path.join(td, "s2m.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write(text)
    argv = _run_argv(eng, v, txt, wav_path, flags, which)
    if argv is None:
        shutil.rmtree(td, ignore_errors=True)
        return jsonify({"error": f"Voice '{vid}' lacks a vdb or vcf"}), 404
    vdb = v.vdbs.get(which) if which else v.vdb()

    def generate():
        errf = tempfile.TemporaryFile(mode="w+b")
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=errf, env=_synth_env(why))
        except Exception as e:  # noqa: BLE001
            shutil.rmtree(td, ignore_errors=True)
            yield sse({"stage": "error", "data": {"message": str(e)}})
            return
        n = 0
        try:
            for raw in proc.stdout:
                line = _trace_line(raw).strip()
                if not line or line[0] != '{':
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                # the Speechify 2 selector's own events (s2m_*) are for viz/spfy_mcp.py; the page has no use for them
                if str(obj.get("stage", "")).startswith("s2m_"):
                    continue
                if obj.get("stage") == "meta":
                    obj.setdefault("data", {}).update({"vdb": vdb.path.name if vdb else None, "mode": mode})
                if obj.get("stage") in ("unit", "pick"):
                    d = obj.get("data", {})
                    u = v.unit(d.get("uid")) if isinstance(d.get("uid"), int) else None
                    if u:
                        d.update({k: u[k] for k in ("phone", "half", "file_idx", "rec_name")})
                    if d.get("anchor") and u:
                        sp = v.span_of(u["uid"])
                        if sp:
                            d["anchor_text"] = sp["text"]
                n += 1
                yield sse(obj)
            proc.wait()
        finally:
            try:
                proc.stdout.close()
            except Exception:  # noqa: BLE001
                pass
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            errf.seek(0)
            err = _synth_error(v, proc.returncode, why, errf.read().decode("utf-8", "replace"))
            errf.close()
            shutil.rmtree(td, ignore_errors=True)
        if err or n == 0:
            msg = err or f"exit code {proc.returncode}"
            yield sse({"stage": "error", "data": {"message": msg if msg.startswith("Speechify 2 mode") else "spfy stopped: " + msg[-300:]}})
            return
        yield sse({"stage": "complete", "data": {"wav_url": f"/static/synth_output/{wav_name}", "mode": mode}})

    return Response(generate(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'})


# ---------------------------------------------------------------------------
# Speech for the web demo (spfy/wasm/web). A browser that cannot keep a downloaded voice (the iOS Google app's
# built-in browser fetched it again on every visit) sends its text here and plays the WAV that comes back. Public, so
# it is limited: the demo's voices only, a text cap, ten runs at once, and a per-client request budget.

TTS_VOICES = {"tom", "tomnoaa", "crysmara", "jill", "mikecraig", "javier", "paulina", "felix"}
TTS_ORIGIN_RE = re.compile(r"https://wagwan-piffting-blud\.github\.io|http://(127\.0\.0\.1|localhost)(:\d+)?")
TTS_MAX_CHARS = 3000
TTS_WINDOW_S, TTS_PER_WINDOW = 300, 40
TTS_RUNS = threading.BoundedSemaphore(10)
_tts_hits = {}
_tts_lock = threading.Lock()


def _tts_cors(resp):
    origin = request.headers.get("Origin", "")
    if TTS_ORIGIN_RE.fullmatch(origin):
        resp.headers.update({
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Expose-Headers": "X-Spfy-Synth-Ms",
            "Access-Control-Max-Age": "86400",
            "Vary": "Origin",
        })
    return resp


def _tts_fail(msg, code, retry_after=None):
    resp = jsonify({"error": msg})
    resp.status_code = code
    if retry_after:
        resp.headers["Retry-After"] = str(retry_after)
    return _tts_cors(resp)


def _tts_client():
    """The caller's address as Cloudflare passes it on through Nginx Proxy Manager. A request sent to the origin
    directly can forge it and dodge the per-client budget; TTS_RUNS still caps the load."""
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return request.headers.get("CF-Connecting-IP") or request.headers.get("X-Real-IP") or fwd or request.remote_addr or "?"


def _tts_wait(client):
    """0 when the client may run another synthesis now, else the seconds until it may"""
    now = time.time()
    with _tts_lock:
        hits = _tts_hits.setdefault(client, collections.deque())
        while hits and hits[0] <= now - TTS_WINDOW_S:
            hits.popleft()
        if len(hits) >= TTS_PER_WINDOW:
            return int(hits[0] + TTS_WINDOW_S - now) + 1
        hits.append(now)
        if len(_tts_hits) > 5000:
            for k in [k for k, q in _tts_hits.items() if not q or q[-1] <= now - TTS_WINDOW_S]:
                del _tts_hits[k]
    return 0


@app.route('/api/tts', methods=['POST', 'OPTIONS'])
def api_tts():
    """Body (JSON): voice (a web demo voice id such as "tom"), text, and k16 / s2m (both off unless true, as the demo's
    checkboxes start). Answers audio/wav, or JSON {error}."""
    if request.method == 'OPTIONS':
        return _tts_cors(Response(status=204))
    body = request.get_json(force=True, silent=True) or {}
    text = str(body.get("text", "")).strip()
    vid = str(body.get("voice", ""))
    if not text:
        return _tts_fail("No text provided.", 400)
    if len(text) > TTS_MAX_CHARS:
        return _tts_fail(f"The text is over {TTS_MAX_CHARS} characters. Split it into shorter pieces.", 413)
    if vid not in TTS_VOICES:
        return _tts_fail(f"Unknown voice '{vid}'.", 404)
    wait = _tts_wait(_tts_client())
    if wait:
        return _tts_fail(f"Too many requests. Try again in {wait} s.", 429, wait)
    eng = _trace_engine()
    v = V.get(PROJ_ROOT, vid) if eng["argv"] else None
    if v is None:
        return _tts_fail("Synthesis is unavailable on the server right now.", 503)
    flags, which, _mode = _synth_plan(v, _flag(body.get("k16")) is True, _flag(body.get("s2m")) is True)
    if flags is None:
        return _tts_fail(which, 400)
    assets = _voice_assets(v, which)
    if not assets:
        return _tts_fail("Synthesis is unavailable on the server right now.", 503)
    if not TTS_RUNS.acquire(timeout=30):
        return _tts_fail("The server is busy. Try again in a moment.", 503, 5)
    try:
        with tempfile.TemporaryDirectory(prefix="viz_tts_") as td:
            txt, why, wav = (os.path.join(td, n) for n in ("text.txt", "s2m.txt", "out.wav"))
            with open(txt, "w", encoding="utf-8") as f:
                f.write(text)
            t0 = time.time()
            try:
                proc = subprocess.run(eng["argv"] + ["--silent", *flags, "-f", txt, *assets, wav],
                                      capture_output=True, timeout=90, env=_synth_env(why))
            except subprocess.TimeoutExpired:
                return _tts_fail("Synthesis took too long. Try a shorter text.", 504)
            ms = int((time.time() - t0) * 1000)
            err = _synth_error(v, proc.returncode, why, proc.stderr.decode("utf-8", "replace"))
            if err:
                if err.startswith("Speechify 2 mode"):
                    return _tts_fail(err, 400)
                app.logger.warning("tts %s failed: %s", vid, err)
                return _tts_fail("Synthesis failed on the server.", 500)
            with open(wav, "rb") as f:
                data = f.read()
    finally:
        TTS_RUNS.release()
    return _tts_cors(Response(data, mimetype="audio/wav",
                              headers={"Cache-Control": "no-store", "X-Spfy-Synth-Ms": str(ms)}))


PORT = int(os.environ.get('SPFY_VIZ_PORT', 5000))
# Loopback unless asked: a public instance sits behind a reverse proxy. Flask's debug mode serves an interactive
# debugger on any error, so it is opt-in for local work.
HOST = os.environ.get('SPFY_VIZ_HOST', '127.0.0.1')
DEBUG = os.environ.get('SPFY_VIZ_DEBUG') == '1'


def main():
    print("=" * 60)
    print("  Speechify voice visualizer")
    print("=" * 60)
    print(f"  Project root: {PROJ_ROOT}")
    vs = V.discover(PROJ_ROOT)
    print(f"  Voices: {', '.join(v['id'] for v in vs)}")
    eng = _trace_engine()
    print(f"  Tracing engine: {eng.get('how') or eng.get('hint')}")
    d = _default_voice()
    if d:
        print(f"\n  Pre-loading {d}...")
        V.get(PROJ_ROOT, d)
    print(f"\n  Starting server on http://localhost:{PORT}...")
    print("=" * 60)
    # threaded so an open SSE stream does not block the page's other requests
    app.run(host=HOST, port=PORT, debug=DEBUG, use_reloader=False, threaded=True)


if __name__ == '__main__':
    main()
