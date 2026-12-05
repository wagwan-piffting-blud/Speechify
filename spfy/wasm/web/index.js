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
//   4. On Speak: spfy_wasm_synth(text), read the int16 PCM from WASM
//      memory, convert to Float32 [-1,1], feed an AudioBuffer.
//   5. Stop cancels playback; Save packs the last PCM into a WAV blob.
//
// Nothing is baked into the module: the page starts as just the ~14 MB
// wasm + tiny JS and pulls a voice only when one is chosen.

const MANIFEST_URL = "voices/manifest.json";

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
const voiceSelect = $("voice-select");
const synthSec = $("synth-section");
const textInput = $("text-input");
const speakBtn = $("speak-btn");
const stopBtn = $("stop-btn");
const saveBtn = $("save-btn");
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
    audioCtx: null,
    activeSource: null,
    lastPcm: null,       // Int16Array, the last synthesis
    lastRate: 0,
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
const VOICE_DB = "spfy-voice-cache";
const VOICE_STORE = "parts";
let voiceDbPromise = null;

function openVoiceDb() {
    if (!voiceDbPromise) {
        voiceDbPromise = new Promise((resolve, reject) => {
            if (!window.indexedDB) { reject(new Error("IndexedDB unavailable")); return; }
            const req = indexedDB.open(VOICE_DB, 1);
            req.onupgradeneeded = () => req.result.createObjectStore(VOICE_STORE);
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => reject(req.error);
        });
    }
    return voiceDbPromise;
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

function storePart(voice, f, k, blob) {
    return voiceStore("readwrite", (s) =>
        s.put({ sha: f.sha || "", blob, savedAt: Date.now() }, partKey(voice, f, k)))
        .catch((err) => console.warn("[spfy] voice cache write failed:", err));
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
// back so the reassembled file is byte-identical. Returns how many bytes
// came from the browser cache.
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

    let done = 0, fromCache = 0;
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
        if (pos === f.bytes) {
            for (const [k, blob] of fresh) storePart(voice, f, k, blob);
        } else if (fresh.length) {
            console.warn(`[spfy] ${f.name}: got ${pos} bytes, the manifest says ${f.bytes}; not cached`);
        }
    }
    return fromCache;
}

async function loadVoice(voiceId) {
    if (state.loading) return;
    const voice = state.manifest.voices.find((v) => v.id === voiceId);
    if (!voice) return;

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
    speakBtn.disabled = true;
    progressEl.value = 0;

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
        const fromCache = await fetchVoiceIntoFS(voice, (dl, _total, fromDisk) => {
            progressEl.value = total ? (dl / total) * 100 : 0;
            setStatus(`${fromDisk ? "Loading cached" : "Downloading"} ${voice.display} … `
                      + `${fmtMB(dl)} / ${fmtMB(total)} MB`);
        });

        setStatus(`Loading ${voice.display} …`);
        const rc = state.api.init("/voice", voice.prefix);
        if (rc !== 0) {
            setStatus(`Voice load failed (code ${rc}).`, "error");
            return;
        }

        state.currentVoice = voice.id;
        state.lastRate = state.api.sampleRate();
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
        s2mText.textContent = `Speechify 2 selection (2.1.5 model, ${fmtMB(voice.s2m.totalBytes)} MB download)`;
    }
    if (voice.bank16) {
        khzText.textContent = `16 kHz audio (${fmtMB(voice.bank16.totalBytes)} MB download)`;
    }
    optionsBox.hidden = !voice.s2m && !voice.bank16;
}

// Fetch one add-on's files into /voice, once per module instance.
async function ensureExtra(voice, key, what) {
    if (state.extra[key]) return false;
    const ex = voice[key];
    const total = ex.totalBytes;
    progressEl.value = 0;
    await fetchFilesIntoFS(voice, ex.files, total, (dl, _t, fromDisk) => {
        progressEl.value = total ? (dl / total) * 100 : 0;
        setStatus(`${fromDisk ? "Loading cached" : "Downloading"} ${what} … `
                  + `${fmtMB(dl)} / ${fmtMB(total)} MB`);
    });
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
    if (!voice || !state.api) return;
    const want = khzToggle.checked ? 16 : 8;
    optionsBusy(true);
    try {
        if (want === 16) await ensureExtra(voice, "bank16", `${voice.display}'s 16 kHz bank`);
        setStatus(`Loading ${voice.display} at ${want} kHz …`);
        await paint();
        const rc = state.api.initKhz("/voice", voice.prefix, want);
        if (rc !== 0) throw new Error(`Voice load at ${want} kHz failed (code ${rc}).`);
        state.lastRate = state.api.sampleRate();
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
    await loadVoice(chosen);
}

// ---------------------------------------------------------------------
// Synth + playback
// ---------------------------------------------------------------------

function ensureAudio() {
    if (!state.audioCtx) {
        state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (state.audioCtx.state === "suspended") state.audioCtx.resume();
    return state.audioCtx;
}

function stopPlayback() {
    if (state.activeSource) {
        try { state.activeSource.stop(); } catch (_) { }
        state.activeSource.disconnect();
        state.activeSource = null;
    }
    stopBtn.disabled = true;
    speakBtn.disabled = false;
}

async function speak() {
    if (!state.currentVoice || !state.api) return;
    let text = textInput.value.trim();
    if (!text) return;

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

    // The pointer is into the wasm module's HEAP16 view. Copy out so a
    // future synth (which may realloc the buffer) can't invalidate the
    // typed-array view we hand to AudioBuffer.
    const pcmView = state.module.HEAP16.subarray(ptr >> 1, (ptr >> 1) + nSamples);
    const pcmCopy = new Int16Array(pcmView);   // .slice(), basically
    state.lastPcm = pcmCopy;
    state.lastRate = rate;

    const dt = (performance.now() - t0).toFixed(0);
    setStatus(`Synthesized ${nSamples.toLocaleString()} samples in ${dt} ms.`, "ok");

    metaRate.textContent = `Sample rate: ${rate} Hz`;
    metaSamps.textContent = `Duration: ${(nSamples / rate).toFixed(2)} s`;
    metaElapsed.textContent = `Synth time: ${dt} ms`;
    metaBox.hidden = false;

    saveBtn.disabled = false;

    // Convert s16 → f32 [-1, 1] for Web Audio.
    const audio = ensureAudio();
    const float = new Float32Array(nSamples);
    for (let i = 0; i < nSamples; i++) float[i] = pcmCopy[i] / 32768;

    const buf = audio.createBuffer(1, nSamples, rate);
    buf.copyToChannel(float, 0);

    const src = audio.createBufferSource();
    src.buffer = buf;
    src.connect(audio.destination);
    src.onended = () => {
        if (state.activeSource === src) stopPlayback();
    };
    src.start();
    state.activeSource = src;
    stopBtn.disabled = false;
    speakBtn.disabled = false;   // re-enable for back-to-back synth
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
    if (!state.lastPcm) return;
    const blob = packWav(state.lastPcm, state.lastRate);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `spfy_${state.currentVoice || "synth"}.wav`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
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
