// In-browser glue for the spfy WASM build.
//
// Lazy voice loading:
//   1. Load the emscripten factory (createSpfyModule) at RUNTIME via a
//      <script> tag (not webpack's static import) so the dev server is
//      happy even before ./build.sh has run.
//   2. Fetch voices/manifest.json - the catalog of shippable voices and
//      their asset URLs (produced by tools/stage_voices.py at build time).
//   3. On voice select: make sure we have a module instance for that
//      voice's LANGUAGE (the emulator FE boots one DLL per instance, so a
//      language change means a fresh module), fetch the voice's
//      vin/vdb/vcf over the network - stitching any >90 MiB file that was
//      split into <100 MB parts for GitHub Pages - stream them into the
//      emscripten FS, then call spfy_wasm_init('/voice', prefix). Parts are
//      kept in IndexedDB, so a return visit reads them from disk.
//   4. On Speak: spfy_wasm_synth(text), pack the int16 PCM from WASM memory
//      into a WAV blob and play it in the page's <audio> player, which can
//      be paused and seeked.
//   5. Stop pauses and rewinds; Save downloads that same WAV.
//
// Server mode ("Synthesize on the server") skips steps 1 and 3: each Speak
// posts the text to TTS_URL, which runs the native engine on the same voice
// files and returns the WAV. It is on by default in the in-app browsers
// that cannot keep a downloaded voice.
//
// Nothing is baked into the module: the page starts as just the ~14 MB
// wasm + tiny JS and pulls a voice only when one is chosen.

const MANIFEST_URL = "voices/manifest.json";
const TTS_URL = "https://speechifyviz.wagspuzzle.space/api/tts";
const SERVER_KEY = "spfy-server-synth";

// iOS in-app browsers (Google, Facebook, Instagram): the Google app's fetched
// the whole voice again on every visit.
const inAppBrowser = () => /iPhone|iPad|iPod/.test(navigator.userAgent)
    && /\b(GSA|FBAN|FBAV|Instagram)\b/.test(navigator.userAgent);

function loadEmscriptenFactory() {
    // The emscripten output is built with -s MODULARIZE=1
    // -s EXPORT_NAME=createSpfyModule, so loading the script via a <script>
    // tag attaches a `createSpfyModule` factory to window. The factory can
    // be called repeatedly to mint independent module instances (we do
    // that once per language). If the script 404s (build not run yet), the
    // rejection bubbles up to boot() which renders a friendly status.
    return new Promise((resolve, reject) => {
        if (window.createSpfyModule) { resolve(window.createSpfyModule); return; }
        const s = document.createElement("script");
        s.src = "spfy_wasm.js";
        s.async = true;
        s.onload = () => {
            if (window.createSpfyModule) resolve(window.createSpfyModule);
            else reject(new Error("spfy_wasm.js loaded but createSpfyModule is undefined"));
        };
        s.onerror = () => reject(new Error(
            "Failed to load spfy_wasm.js - run `./build.sh` to compile the WASM module first."));
        document.head.appendChild(s);
    });
}

const $ = (id) => document.getElementById(id);
const statusEl = $("status");
const progressEl = $("load-progress");
const cacheNote = $("cache-note");
const serverToggle = $("server-toggle");
const voiceSelect = $("voice-select");
const synthSec = $("synth-section");
const textInput = $("text-input");
const speakBtn = $("speak-btn");
const stopBtn = $("stop-btn");
const saveBtn = $("save-btn");
const player = $("player");
const metaBox = $("meta");
const metaRate = $("meta-rate");
const metaSamps = $("meta-samples");
const metaElapsed = $("meta-elapsed");
const optionsBox = $("options");
const s2mLabel = $("s2m-label");
const s2mToggle = $("s2m-toggle");
const s2mText = $("s2m-text");
const khzLabel = $("khz-label");
const khzToggle = $("khz-toggle");
const khzText = $("khz-text");

const state = {
    // Add-ons of the loaded voice (manifest keys "s2m" and "bank16"): whether
    // their files are in this module's FS, and whether the engine holds the
    // Speechify 2 model.
    extra: { s2m: false, bank16: false },
    s2mReady: false,
    manifest: null,
    module: null,        // current emscripten Module instance
    moduleLang: null,    // language its FE DLL was booted for
    api: null,           // cwrap'd entry points for state.module
    currentVoice: null,  // id of the voice currently loaded
    loading: false,
    lastUrl: null,       // object URL of the last synthesis's WAV
    noteSeq: 0,          // bumped per voice load; a late cache note for an older load is dropped
    server: false,       // synthesize on TTS_URL instead of in the page
};

const MB = 1024 * 1024;
const fmtMB = (n) => (n / MB).toFixed(0);

function setStatus(text, cls = "") {
    statusEl.textContent = text;
    statusEl.className = "status" + (cls ? " " + cls : "");
}

// ---------------------------------------------------------------------
// Module bring-up (one instance per language)
// ---------------------------------------------------------------------

async function createModuleForLang(lang) {
    // Drop the old instance first so its wasm memory can be reclaimed.
    state.module = null;
    state.api = null;
    state.moduleLang = null;

    const createSpfyModule = await loadEmscriptenFactory();
    const mod = await createSpfyModule({
        print:    (msg) => console.log("[spfy]", msg),
        printErr: (msg) => console.warn("[spfy]", msg),
    });

    state.api = {
        init:       mod.cwrap("spfy_wasm_init",        "number", ["string", "string"]),
        initKhz:    mod.cwrap("spfy_wasm_init_khz",    "number", ["string", "string", "number"]),
        s2mError:   mod.cwrap("spfy_wasm_s2m_error",   "string", ["string"]),
        s2mRefresh: mod.cwrap("spfy_wasm_s2m_refresh", null,     []),
        freeVoice:  mod.cwrap("spfy_wasm_free_voice",  null,     []),
        synth:      mod.cwrap("spfy_wasm_synth",       "number", ["string"]),
        pcmPtr:     mod.cwrap("spfy_wasm_pcm_ptr",     "number", []),
        pcmLen:     mod.cwrap("spfy_wasm_pcm_len",     "number", []),
        sampleRate: mod.cwrap("spfy_wasm_sample_rate", "number", []),
        reset:      mod.cwrap("spfy_wasm_reset",       null,     []),
    };
    state.module = mod;
    state.moduleLang = lang;
    return mod;
}

// ---------------------------------------------------------------------
// Voice fetch → emscripten FS
// ---------------------------------------------------------------------

// Voice parts persist in IndexedDB across visits. GitHub Pages serves them
// with max-age=600 and gzips on the fly, so without this every visit after
// ten minutes re-downloads ~90 MB and waits out a CDN miss per file. A record
// is used only while it carries the manifest's sha for its file (external
// voices without a sha fall back to the byte count), so a rebuilt voice is
// fetched again. Keyed per PART, which keeps every stored blob under 100 MB.
//
// A write that fails (no storage, over quota) or a saved file the browser
// later deleted used to show only in the console, so a phone that could not
// keep a voice downloaded it again on every visit with no word why. Both now
// put a note under the status line.
const VOICE_DB = "spfy-voice-cache";
const VOICE_STORE = "parts";
let voiceDbPromise = null;

const noStorage = (cause) => Object.assign(new Error("site storage unavailable"), { name: "NoStorage", cause });

function openVoiceDb() {
    if (!voiceDbPromise) {
        voiceDbPromise = new Promise((resolve, reject) => {
            if (!window.indexedDB) { reject(noStorage()); return; }
            let req;
            try {
                req = indexedDB.open(VOICE_DB, 1);
            } catch (err) {
                reject(noStorage(err));
                return;
            }
            req.onupgradeneeded = () => req.result.createObjectStore(VOICE_STORE);
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => reject(noStorage(req.error));
        });
    }
    return voiceDbPromise;
}

// Which files were saved whole, and at which sha, kept in localStorage: a
// file that misses the cache at the sha it was saved under was deleted by
// the browser, not rebuilt.
const SAVED_KEY = "spfy-saved-files";

function savedMarks() {
    try {
        return JSON.parse(localStorage.getItem(SAVED_KEY)) || {};
    } catch (_) {
        return {};
    }
}

function markSaved(voice, f) {
    try {
        const marks = savedMarks();
        marks[`${voice.id}/${f.name}`] = { sha: f.sha || "", at: Date.now() };
        localStorage.setItem(SAVED_KEY, JSON.stringify(marks));
    } catch (_) { /* no localStorage: no eviction notes */ }
}

let persistAsked = false;

// Saved data is "best effort" until the browser grants persistence; then it
// is not cleared to free space. Browsers decide without a prompt, except
// Firefox, which asks once.
function askPersist() {
    if (persistAsked || !navigator.storage || !navigator.storage.persist) return;
    persistAsked = true;
    navigator.storage.persist()
        .then((ok) => console.info(`[spfy] persistent storage ${ok ? "granted" : "not granted"}`))
        .catch(() => { });
}

// bytes: the size of the file that failed to store.
async function whyNotSaved(err, bytes) {
    const fix = " Opening the page in Chrome or Safari, outside private browsing, usually fixes this.";
    if (err.name === "NoStorage") {
        return "This browser doesn't let the page store data (private browsing and some in-app browsers block it)." + fix;
    }
    if (err.name === "QuotaExceededError") {
        // The estimate can claim plenty of room while writes fail; quote it
        // only when it explains the failure.
        try {
            const { quota, usage } = await navigator.storage.estimate();
            if (quota && quota - (usage || 0) < bytes) {
                return `The browser gives this page ${fmtMB(quota)} MB of storage, and ${fmtMB(usage || 0)} MB of it is in use.` + fix;
            }
        } catch (_) { /* no estimate */ }
        return "The browser has no storage space left for this page." + fix;
    }
    return `The browser refused to store it (${err.name || err}).`;
}

const SKIP_DOWNLOADS = " To skip downloads, tick \"Synthesize on the server\" above.";

// After a download: say if it could not be saved, or if it had been saved
// before and the browser deleted it since.
async function noteCaching(what, result) {
    const seq = state.noteSeq;
    const fail = await result.saved;
    let text = "";
    if (fail) {
        text = `${what} couldn't be saved on this device, so it will download again next time. `
            + await whyNotSaved(fail.err, fail.bytes) + SKIP_DOWNLOADS;
    } else if (result.evictedAt) {
        const when = new Date(result.evictedAt).toLocaleDateString();
        text = `${what} was saved on this device on ${when}, but the browser has since deleted it, so it `
            + "downloaded again. Browsers delete saved site data when the device is low on space or the "
            + "site goes unused for a while." + SKIP_DOWNLOADS;
    }
    if (!fail && result.stored) askPersist();
    if (!text || seq !== state.noteSeq) return;
    cacheNote.textContent = text;
    cacheNote.hidden = false;
}

async function voiceStore(mode, op) {
    const db = await openVoiceDb();
    return new Promise((resolve, reject) => {
        const tx = db.transaction(VOICE_STORE, mode);
        const req = op(tx.objectStore(VOICE_STORE));
        tx.oncomplete = () => resolve(req.result);
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
    });
}

const partKey = (voice, f, k) => `${voice.id}/${f.name}#${k}`;

async function cachedPart(voice, f, k) {
    try {
        const rec = await voiceStore("readonly", (s) => s.get(partKey(voice, f, k)));
        if (!rec || !(rec.blob instanceof Blob) || !rec.blob.size) return null;
        if (rec.sha !== (f.sha || "")) return null;
        // the size too: an off-site host serving an older file under a new manifest entry left that file cached
        // under the new sha (2026-12-05, crysmara.s215)
        if (f.parts.length === 1 && rec.blob.size !== f.bytes) return null;
        return rec.blob;
    } catch (_) {
        return null;
    }
}

// Resolves to null once stored, or to the error.
function storePart(voice, f, k, blob) {
    return voiceStore("readwrite", (s) =>
        s.put({ sha: f.sha || "", blob, savedAt: Date.now() }, partKey(voice, f, k)))
        .then(() => null, (err) => {
            console.warn("[spfy] voice cache write failed:", err);
            return err || new Error("write failed");
        });
}

async function pump(readable, sink) {
    const reader = readable.getReader();
    for (;;) {
        const { done, value } = await reader.read();
        if (done) return;
        sink(value);
    }
}

// Stream one voice's files into /voice on the module FS. Each file may be
// a single object or a list of <100 MB parts; parts are written back to
// back so the reassembled file is byte-identical. Returns { fromCache:
// bytes read from the browser cache, saved: promise of the first failed
// file's { err, bytes } or null, stored: whether anything was written, evictedAt:
// newest save time of a file the browser has since deleted, or 0 }.
function fetchVoiceIntoFS(voice, onProgress) {
    return fetchFilesIntoFS(voice, voice.files, voice.totalBytes, onProgress);
}

// The same for any list of the voice's files (its add-ons use it too).
async function fetchFilesIntoFS(voice, files, totalBytes, onProgress) {
    const FS = state.module.FS;
    try { FS.mkdir("/voice"); } catch (_) { /* already exists */ }

    // A part is normally a filename relative to voices/<dir>/, but may be
    // an absolute URL - that lets an over-100 MB voice be hosted off-Pages
    // (e.g. a GitHub Release asset or CDN) while the rest ship from the site.
    // Off-site files are cached "immutable" but rebuilt under the same name,
    // so their sha goes in the URL to make each build a new cache entry.
    // The size rides along so a URL a browser once fetched while the host still served an older file is
    // never asked for again (2026-12-05).
    const partUrl = (f, part) => /^https?:\/\//i.test(part)
        ? (f.sha ? part + "?v=" + f.sha + "." + f.bytes : part)
        : "voices/" + voice.dir + "/" + part;

    const cached = await Promise.all(files.map((f) =>
        Promise.all(f.parts.map((_, k) => cachedPart(voice, f, k)))));

    // Every download is requested NOW rather than when the previous file
    // finishes: a CDN miss costs 1-3 s before the first byte, and asking up
    // front overlaps those waits with the transfer in progress. Bodies are
    // still read in order; stream backpressure stops the queued ones from
    // buffering whole.
    const pending = files.map((f, i) => f.parts.map((part, k) => {
        if (cached[i][k]) return null;
        const p = fetch(partUrl(f, part));
        p.catch(() => { /* surfaced when awaited below */ });
        return p;
    }));

    let done = 0, fromCache = 0, evictedAt = 0;
    const marks = savedMarks();
    const saves = [];
    for (let i = 0; i < files.length; ++i) {
        const f = files[i];
        const stream = FS.open("/voice/" + f.name, "w");
        let pos = 0, fromDisk = false;
        const put = (chunk) => {
            FS.write(stream, chunk, 0, chunk.length, pos);
            pos += chunk.length;
            done += chunk.length;
            onProgress(done, totalBytes, fromDisk);
        };
        const fresh = [];
        try {
            for (let k = 0; k < f.parts.length; ++k) {
                const hit = cached[i][k];
                fromDisk = !!hit;
                if (hit) {
                    fromCache += hit.size;
                    await pump(hit.stream(), put);
                    continue;
                }
                const resp = await pending[i][k];
                if (!resp.ok) throw new Error(`fetch ${resp.url} → HTTP ${resp.status}`);
                const chunks = [];
                const keep = (c) => { chunks.push(c); put(c); };
                if (resp.body && resp.body.getReader) {
                    await pump(resp.body, keep);
                } else {
                    keep(new Uint8Array(await resp.arrayBuffer()));
                }
                fresh.push([k, new Blob(chunks)]);
            }
        } finally {
            FS.close(stream);
        }
        // cache only a file that arrived whole and at the manifest's size; a host still serving an older build
        // is used this once and asked again next time
        if (pos === f.bytes && fresh.length) {
            const mark = marks[`${voice.id}/${f.name}`];
            if (mark && mark.sha === (f.sha || "")) evictedAt = Math.max(evictedAt, mark.at);
            saves.push(Promise.all(fresh.map(([k, blob]) => storePart(voice, f, k, blob)))
                .then((errs) => {
                    const err = errs.find(Boolean);
                    if (!err) markSaved(voice, f);
                    return err ? { err, bytes: f.bytes } : null;
                }));
        } else if (fresh.length) {
            console.warn(`[spfy] ${f.name}: got ${pos} bytes, the manifest says ${f.bytes}; not cached`);
        }
    }
    return {
        fromCache,
        saved: Promise.all(saves).then((errs) => errs.find(Boolean) || null),
        stored: saves.length > 0,
        evictedAt,
    };
}

async function loadVoice(voiceId) {
    if (state.loading) return;
    const voice = state.manifest.voices.find((v) => v.id === voiceId);
    if (!voice) return;

    if (state.server) {
        state.noteSeq += 1;
        cacheNote.hidden = true;
        state.currentVoice = voice.id;
        showOptions(voice);
        setStatus(`Ready - ${voice.display}, synthesized on the server.`, "ok");
        progressEl.value = 100;
        synthSec.hidden = false;
        speakBtn.disabled = false;
        return;
    }

    // Gate the heavy voices behind an explicit confirm.
    if (voice.large) {
        const ok = window.confirm(
            `${voice.display} is a large voice - about ${fmtMB(voice.totalBytes)} MB ` +
            `to download (mostly its unit-selection database). Continue?`);
        if (!ok) {
            if (state.currentVoice) voiceSelect.value = state.currentVoice;
            return;
        }
    }

    state.loading = true;
    voiceSelect.disabled = true;
    serverToggle.disabled = true;
    speakBtn.disabled = true;
    progressEl.value = 0;
    state.noteSeq += 1;
    cacheNote.hidden = true;

    try {
        // Always mint a fresh module instance for the selected voice. The
        // emulator boots exactly one SWIttsFe DLL per instance and treats
        // the boot as idempotent ("first voice wins"), so a fresh instance
        // - fresh WASM memory, hence a clean copy of the DLL's data segment
        // - is the robust way to (re)boot the right-language FE with no
        // carried-over state. The old instance's memory is dropped for GC.
        setStatus(`Loading engine for ${voice.lang}…`);
        await createModuleForLang(voice.lang);

        const total = voice.totalBytes;
        setStatus(`Downloading ${voice.display} … 0 / ${fmtMB(total)} MB`);
        const t0 = performance.now();
        const got = await fetchVoiceIntoFS(voice, (dl, _total, fromDisk) => {
            progressEl.value = total ? (dl / total) * 100 : 0;
            setStatus(`${fromDisk ? "Loading cached" : "Downloading"} ${voice.display} … `
                      + `${fmtMB(dl)} / ${fmtMB(total)} MB`);
        });
        const fromCache = got.fromCache;
        noteCaching(voice.display, got);

        setStatus(`Loading ${voice.display} …`);
        const rc = state.api.init("/voice", voice.prefix);
        if (rc !== 0) {
            setStatus(`Voice load failed (code ${rc}).`, "error");
            return;
        }

        state.currentVoice = voice.id;
        showOptions(voice);
        const dt = (performance.now() - t0).toFixed(0);
        const src = fromCache >= total ? " from browser cache"
                  : fromCache > 0 ? " (partly cached)" : "";
        setStatus(`Ready - ${voice.display} loaded${src} in ${dt} ms.`, "ok");
        progressEl.value = 100;
        synthSec.hidden = false;
        speakBtn.disabled = false;
    } catch (err) {
        console.error(err);
        setStatus(`Error loading ${voice.display}: ${err.message || err}`, "error");
    } finally {
        state.loading = false;
        voiceSelect.disabled = false;
        serverToggle.disabled = false;
    }
}

function setServerMode(on, remember) {
    state.server = on;
    serverToggle.checked = on;
    if (remember) {
        try { localStorage.setItem(SERVER_KEY, on ? "1" : "0"); } catch (_) { /* not remembered */ }
    }
    if (on) {
        // The page engine and its voice copy are only weight now.
        state.module = null;
        state.api = null;
        state.moduleLang = null;
    }
}

// ---------------------------------------------------------------------
// Add-ons: Speechify 2 selection (the voice's 2.1.5 model) and 16 kHz audio
// ---------------------------------------------------------------------

const currentVoice = () => state.manifest.voices.find((v) => v.id === state.currentVoice);
const paint = () => new Promise((r) => setTimeout(r, 30));

// A fresh module instance holds none of the add-ons, so every voice load
// starts with both switches off.
function showOptions(voice) {
    state.extra = { s2m: false, bank16: false };
    state.s2mReady = false;
    s2mToggle.checked = false;
    khzToggle.checked = false;
    s2mLabel.hidden = !voice.s2m;
    khzLabel.hidden = !voice.bank16;
    if (voice.s2m) {
        s2mText.textContent = state.server ? "Speechify 2 selection (2.1.5 model)"
            : `Speechify 2 selection (2.1.5 model, ${fmtMB(voice.s2m.totalBytes)} MB download)`;
    }
    if (voice.bank16) {
        khzText.textContent = state.server ? "16 kHz audio"
            : `16 kHz audio (${fmtMB(voice.bank16.totalBytes)} MB download)`;
    }
    optionsBox.hidden = !voice.s2m && !voice.bank16;
}

// Fetch one add-on's files into /voice, once per module instance.
async function ensureExtra(voice, key, what) {
    if (state.extra[key]) return false;
    const ex = voice[key];
    const total = ex.totalBytes;
    progressEl.value = 0;
    const got = await fetchFilesIntoFS(voice, ex.files, total, (dl, _t, fromDisk) => {
        progressEl.value = total ? (dl / total) * 100 : 0;
        setStatus(`${fromDisk ? "Loading cached" : "Downloading"} ${what} … `
                  + `${fmtMB(dl)} / ${fmtMB(total)} MB`);
    });
    noteCaching(what, got);
    progressEl.value = 100;
    state.extra[key] = true;
    return true;
}

function optionsBusy(busy) {
    s2mToggle.disabled = busy;
    khzToggle.disabled = busy;
    speakBtn.disabled = busy;
    voiceSelect.disabled = busy;
}

async function toggleS2m() {
    const voice = currentVoice();
    if (state.server && voice) {
        setStatus(`Speechify 2 selection ${s2mToggle.checked ? "on" : "off"}.`, "ok");
        return;
    }
    if (!voice || !voice.s2m || !state.api) return;
    if (!s2mToggle.checked) {
        setStatus("Speechify 2 selection off.", "ok");
        return;
    }
    if (state.s2mReady) {
        setStatus("Speechify 2 selection on.", "ok");
        return;
    }
    optionsBusy(true);
    try {
        if (await ensureExtra(voice, "s2m", `${voice.display}'s Speechify 2 model`)) {
            // The engine remembers a model it once failed to find.
            state.api.s2mRefresh();
        }
        setStatus("Loading the Speechify 2 model …");
        await paint();
        const why = state.api.s2mError("\\!s2m x");
        if (why) throw new Error(`Speechify 2 mode: ${why}`);
        // The engine holds the model now; the file copy is only weight.
        for (const f of voice.s2m.files) {
            if (f.name.endsWith(".s215")) {
                try { state.module.FS.unlink("/voice/" + f.name); } catch (_) { /* gone already */ }
            }
        }
        state.s2mReady = true;
        setStatus("Speechify 2 selection on. It works for several seconds per sentence.", "ok");
    } catch (err) {
        console.error(err);
        s2mToggle.checked = false;
        setStatus(`${err.message || err}`, "error");
    } finally {
        optionsBusy(false);
    }
}

async function toggleKhz() {
    const voice = currentVoice();
    const want = khzToggle.checked ? 16 : 8;
    if (state.server && voice) {
        setStatus(`${voice.display} at ${want} kHz.`, "ok");
        return;
    }
    if (!voice || !state.api) return;
    optionsBusy(true);
    try {
        if (want === 16) await ensureExtra(voice, "bank16", `${voice.display}'s 16 kHz bank`);
        setStatus(`Loading ${voice.display} at ${want} kHz …`);
        await paint();
        const rc = state.api.initKhz("/voice", voice.prefix, want);
        if (rc !== 0) throw new Error(`Voice load at ${want} kHz failed (code ${rc}).`);
        setStatus(`${voice.display} at ${want} kHz.`, "ok");
    } catch (err) {
        console.error(err);
        khzToggle.checked = want !== 16;
        setStatus(`${err.message || err}`, "error");
    } finally {
        optionsBusy(false);
    }
}

function populateVoicePicker(voices) {
    voiceSelect.innerHTML = "";
    for (const v of voices) {
        const opt = document.createElement("option");
        opt.value = v.id;
        const size = `~${fmtMB(v.totalBytes)} MB`;
        opt.textContent = `${v.display} (${v.lang}) - ${size}${v.large ? " ⚠" : ""}`;
        voiceSelect.appendChild(opt);
    }
    voiceSelect.disabled = false;
}

async function boot() {
    setStatus("Loading voice catalog…");

    let resp;
    try {
        resp = await fetch(MANIFEST_URL);
    } catch (e) {
        throw new Error("Could not fetch voices/manifest.json - run `./build.sh` first.");
    }
    if (!resp.ok) throw new Error(`voices/manifest.json → HTTP ${resp.status}`);
    state.manifest = await resp.json();

    const voices = state.manifest.voices || [];
    if (!voices.length) { setStatus("No voices available in the manifest.", "error"); return; }

    populateVoicePicker(voices);
    voiceSelect.addEventListener("change", () => loadVoice(voiceSelect.value));

    // Auto-load the default voice through the same lazy path so the demo is
    // ready to speak on arrival.
    //
    // ⛔ NOT voices[0]. The manifest is sorted language-then-id for a readable
    // diff, so relying on position meant that adding a voice whose id sorted
    // earlier silently changed which voice the page opens with -- which is
    // exactly what adding aicraig/crsmara did. stage_voices.py now names the
    // default explicitly; falling back to the first entry keeps an older
    // manifest working.
    const wanted = state.manifest.default;
    const chosen = voices.some((v) => v.id === wanted) ? wanted : voices[0].id;
    if (wanted && chosen !== wanted) {
        console.warn(`[spfy] manifest default '${wanted}' is not in the ` +
                     `catalog; opening '${chosen}'`);
    }
    voiceSelect.value = chosen;

    let saved = null;
    try { saved = localStorage.getItem(SERVER_KEY); } catch (_) { /* nothing remembered */ }
    const auto = saved === null && inAppBrowser();
    setServerMode(saved === "1" || auto, false);
    serverToggle.addEventListener("change", () => {
        setServerMode(serverToggle.checked, true);
        loadVoice(voiceSelect.value);
    });

    await loadVoice(chosen);
    if (auto) {
        cacheNote.textContent = "Server synthesis is on because this looks like an in-app browser, which "
            + "often can't keep a downloaded voice between visits. Untick it to download the voice instead.";
        cacheNote.hidden = false;
    }
}

// ---------------------------------------------------------------------
// Synth + playback
// ---------------------------------------------------------------------

function stopPlayback() {
    player.pause();
    if (state.lastUrl) player.currentTime = 0;
}

// Play a finished synthesis and show its numbers; both paths end here.
function showResult(wav, nSamples, rate, dt, where) {
    if (state.lastUrl) URL.revokeObjectURL(state.lastUrl);
    state.lastUrl = URL.createObjectURL(wav);

    const done = `Synthesized ${nSamples.toLocaleString()} samples${where} in ${dt} ms.`;
    setStatus(done, "ok");

    metaRate.textContent = `Sample rate: ${rate} Hz`;
    metaSamps.textContent = `Duration: ${(nSamples / rate).toFixed(2)} s`;
    metaElapsed.textContent = `Synth time: ${dt} ms`;
    metaBox.hidden = false;

    saveBtn.disabled = false;
    speakBtn.disabled = false;   // re-enable for back-to-back synth

    player.src = state.lastUrl;
    player.hidden = false;
    // A long synthesis can outlast the click's permission to start audio
    // (Safari especially); the player is then one press away.
    player.play().catch((err) => {
        if (err.name === "NotAllowedError") setStatus(`${done} Press play to listen.`, "ok");
    });
}

// { rate, samples } from a WAV's fmt and data chunks, or null.
function wavInfo(buf) {
    const dv = new DataView(buf);
    if (dv.byteLength < 12 || dv.getUint32(0) !== 0x52494646 || dv.getUint32(8) !== 0x57415645) return null;
    let rate = 0, align = 0;
    for (let off = 12; off + 8 <= dv.byteLength;) {
        const id = dv.getUint32(off), size = dv.getUint32(off + 4, true);
        if (id === 0x666d7420 && off + 20 <= dv.byteLength) {          // "fmt "
            rate = dv.getUint32(off + 12, true);
            align = dv.getUint16(off + 20, true);
        } else if (id === 0x64617461) {                                 // "data"
            return rate && align ? { rate, samples: Math.floor(size / align) } : null;
        }
        off += 8 + size + (size & 1);
    }
    return null;
}

async function speakServer(text) {
    stopPlayback();
    speakBtn.disabled = true;
    const s2m = s2mToggle.checked && !s2mLabel.hidden;
    const k16 = khzToggle.checked && !khzLabel.hidden;
    setStatus(s2m ? "Synthesizing on the server with Speechify 2 selection…" : "Synthesizing on the server…");
    const t0 = performance.now();
    try {
        let resp;
        try {
            resp = await fetch(TTS_URL, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ voice: state.currentVoice, text, s2m, k16 }),
            });
        } catch (_) {
            throw new Error("Couldn't reach the synthesis server. Check the connection, or untick "
                + "\"Synthesize on the server\" to download the voice instead.");
        }
        if (!resp.ok) {
            let why = `HTTP ${resp.status}`;
            try { why = (await resp.json()).error || why; } catch (_) { /* not JSON */ }
            throw new Error(`Server synthesis failed: ${why}`);
        }
        const wav = await resp.blob();
        const info = wavInfo(await wav.slice(0, 4096).arrayBuffer());
        if (!info || !info.samples) throw new Error("The server sent back no audio.");
        showResult(wav, info.samples, info.rate, (performance.now() - t0).toFixed(0), " on the server");
    } catch (err) {
        setStatus(err.message || String(err), "error");
        speakBtn.disabled = false;
    }
}

async function speak() {
    let text = textInput.value.trim();
    if (!state.currentVoice || !text) return;
    if (state.server) return speakServer(text);
    if (!state.api) return;

    stopPlayback();
    speakBtn.disabled = true;
    const s2m = s2mToggle.checked && state.s2mReady;
    if (s2m) {
        // `\!s2m` turns the mode on for this call. Without a usable model the
        // engine would speak with the 3.0.5 selector and say nothing: ask it.
        text = "\\!s2m " + text;
        const why = state.api.s2mError(text);
        if (why) {
            setStatus(`Speechify 2 mode: ${why}`, "error");
            speakBtn.disabled = false;
            return;
        }
        // The call below blocks the page for several seconds per sentence.
        setStatus("Synthesizing with Speechify 2 selection … (several seconds per sentence)");
        await paint();
    } else {
        setStatus("Synthesizing…");
    }

    const t0 = performance.now();
    // Marshalling the JS string through the cwrap'd `string` arg copies it
    // into a temporary on the WASM stack; the C side strdups what it needs.
    const rc = state.api.synth(text);
    if (rc !== 0) {
        setStatus(`Synthesis failed (code ${rc}).`, "error");
        speakBtn.disabled = false;
        return;
    }

    const ptr = state.api.pcmPtr();
    const nSamples = state.api.pcmLen();
    const rate = state.api.sampleRate();
    if (!ptr || !nSamples) {
        setStatus("Synthesis returned empty PCM.", "error");
        speakBtn.disabled = false;
        return;
    }

    // packWav copies the samples out of the wasm heap before anything can
    // realloc it.
    const wav = packWav(state.module.HEAP16.subarray(ptr >> 1, (ptr >> 1) + nSamples), rate);
    showResult(wav, nSamples, rate, (performance.now() - t0).toFixed(0), "");
}

// ---------------------------------------------------------------------
// Save as WAV (RIFF header + s16 mono LE).
// ---------------------------------------------------------------------

function packWav(pcm, rate) {
    const dataBytes = pcm.length * 2;
    const buf = new ArrayBuffer(44 + dataBytes);
    const dv = new DataView(buf);
    const writeStr = (off, s) => {
        for (let i = 0; i < s.length; i++) dv.setUint8(off + i, s.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    dv.setUint32(4, 36 + dataBytes, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    dv.setUint32(16, 16, true);             // PCM chunk size
    dv.setUint16(20, 1, true);             // format = 1 (PCM)
    dv.setUint16(22, 1, true);             // channels = 1
    dv.setUint32(24, rate, true);           // sample rate
    dv.setUint32(28, rate * 2, true);       // byte rate (rate * bytes/sample)
    dv.setUint16(32, 2, true);              // block align
    dv.setUint16(34, 16, true);             // bits per sample
    writeStr(36, "data");
    dv.setUint32(40, dataBytes, true);
    // PCM payload - little-endian s16.
    let off = 44;
    for (let i = 0; i < pcm.length; i++, off += 2) dv.setInt16(off, pcm[i], true);
    return new Blob([buf], { type: "audio/wav" });
}

function downloadWav() {
    if (!state.lastUrl) return;
    const a = document.createElement("a");
    a.href = state.lastUrl;
    a.download = `spfy_${state.currentVoice || "synth"}.wav`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
}

// ---------------------------------------------------------------------
// Wire up
// ---------------------------------------------------------------------

speakBtn.addEventListener("click", () => {
    speak().catch(err => {
        console.error(err);
        setStatus(`Error: ${err.message || err}`, "error");
        speakBtn.disabled = false;
    });
});
stopBtn.addEventListener("click", stopPlayback);
saveBtn.addEventListener("click", downloadWav);
// The player also fires "pause" when it reaches the end.
player.addEventListener("play", () => { stopBtn.disabled = false; });
player.addEventListener("pause", () => { stopBtn.disabled = true; });
s2mToggle.addEventListener("change", toggleS2m);
khzToggle.addEventListener("change", toggleKhz);

// Pressing Enter (without Shift) inside the textarea also speaks.
textInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        speak();
    }
});

boot().catch(err => {
    console.error(err);
    setStatus(`Failed to start: ${err.message || err}`, "error");
});
