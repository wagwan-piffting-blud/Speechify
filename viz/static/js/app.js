/* Speechify Visualizer - Main app (tab switching, fetch helpers, voice selector) */

const API = '';  // same origin

// Colours for canvas drawing, read from the CSS custom properties (css/main.css) so the light and dark palettes live
// in one place. A change of the system scheme fires 'vizthemechange' for the canvases to repaint.
const Theme = {
    _cs: null,
    get(name) {
        if (!this._cs) this._cs = getComputedStyle(document.documentElement);
        return this._cs.getPropertyValue('--' + name).trim();
    },
    alpha(name, a) {
        const h = this.get(name).replace('#', '');
        const n = parseInt(h.length === 3 ? h.split('').map(c => c + c).join('') : h, 16);
        return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
    },
    get dark() { return window.matchMedia('(prefers-color-scheme: dark)').matches; },
};
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    document.dispatchEvent(new Event('vizthemechange'));
});

function currentVoice() {
    return document.getElementById('voice-select').value || 'en-US/tom';
}

function withVoice(path) {
    return `${API}${path}${path.includes('?') ? '&' : '?'}voice=${encodeURIComponent(currentVoice())}`;
}

async function api(path, opts) {
    const resp = await fetch(withVoice(path), opts);
    if (!resp.ok) throw new Error(`API error: ${resp.status}`);
    return resp;
}

async function apiJson(path) {
    const resp = await api(path);
    return resp.json();
}

// like apiJson, but a 4xx answer with a JSON body is returned instead of thrown
async function apiTry(path) {
    const resp = await fetch(withVoice(path));
    try { return await resp.json(); } catch (_) { return { error: `HTTP ${resp.status}` }; }
}

function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// Jump box: any way of naming a unit or recording (name, uid:N, id:N, #N, a number, a word)
async function jumpTo(q) {
    const out = document.getElementById('jump-result');
    q = (q || '').trim();
    if (!q) return;
    const data = await apiTry(`/api/resolve?q=${encodeURIComponent(q)}`);
    const m = data.matches || [];
    if (!m.length) { out.innerHTML = `<span class="jump-none">nothing named "${esc(q)}"</span>`; return; }
    if (m.length === 1) { out.innerHTML = ''; openMatch(m[0]); return; }
    out.innerHTML = m.slice(0, 12).map((x, i) =>
        `<button class="jump-choice" data-i="${i}" title="${esc(x.label)}">${esc(x.kind.replace('_', ' '))}: ${esc(x.rec_name)}${x.uid != null ? ' u' + x.uid : ''}</button>`).join('') +
        (m.length > 12 ? `<span class="jump-none">+${m.length - 12} more</span>` : '');
    out.querySelectorAll('.jump-choice').forEach(b => b.addEventListener('click', () => { out.innerHTML = ''; openMatch(m[+b.dataset.i]); }));
}

function openMatch(m) {
    if (m.kind === 'uid') openUnit(m.uid);
    else openRecording(m.rec_name, m.uid);
}

// Phone layout (css/main.css, same width): the whole page scrolls instead of each tab, so each tab's scroll position
// is kept here, and picking an item in a list scrolls its detail (below the list) into view.
const Narrow = window.matchMedia('(max-width: 760px)');
const _tabScroll = {};

function revealDetail(id) {
    if (!Narrow.matches) return;
    const el = document.getElementById(id);
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (el) el.scrollIntoView({ block: 'start', behavior: still ? 'auto' : 'smooth' });
}

// Tab switching with URL hash routing
function switchTab(tabId, pushState) {
    const prev = document.querySelector('.tab-content.active');
    if (Narrow.matches && prev) _tabScroll[prev.id] = window.scrollY;
    document.querySelectorAll('#tabs .tab').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
    const btn = document.querySelector(`[data-tab="${tabId}"]`);
    if (btn) btn.classList.add('active');
    const panel = document.getElementById(tabId);
    if (panel) panel.classList.add('active');
    if (Narrow.matches) {
        if (!prev || prev.id !== tabId) window.scrollTo(0, _tabScroll[tabId] || 0);
        const nav = document.getElementById('tabs');
        if (btn) {
            const nr = nav.getBoundingClientRect(), br = btn.getBoundingClientRect();
            nav.scrollLeft += (br.left + br.width / 2) - (nr.left + nr.width / 2);
        }
    }

    if (pushState !== false) {
        const hash = '#' + tabId;
        if (location.hash !== hash) history.pushState(null, '', hash);
    }

    // Trigger load for the tab if needed
    if (tabId === 'vin-explorer' && !window._vinLoaded) loadVinExplorer();
    if (tabId === 'vdb-explorer' && !window._vdbLoaded) loadVdbExplorer();
    if (tabId === 'trees' && !window._treesLoaded) loadTrees();
    if (tabId === 'voice-files' && !window._voiceLoaded) loadVoiceFiles();
    if (tabId === 'vcf-explorer' && !window._vcfLoaded) loadVcf();
}

document.querySelectorAll('#tabs .tab').forEach(btn => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
});

// Handle back/forward navigation
window.addEventListener('popstate', () => {
    const tab = location.hash.replace('#', '') || 'vin-explorer';
    switchTab(tab, false);
});

// Restore tab from URL hash on load
function restoreFromHash() {
    const hash = location.hash.replace('#', '');
    if (hash && document.getElementById(hash)) {
        switchTab(hash, false);
    }
}

// Voice selector
async function loadVoices() {
    const voices = await apiJson('/api/voices');
    const sel = document.getElementById('voice-select');
    const info = document.getElementById('voice-info');
    sel.innerHTML = '';
    // one group per language folder (en-US, es-MX, fr-CA, ...)
    const byLang = {};
    voices.forEach(v => (byLang[v.lang] = byLang[v.lang] || []).push(v));
    Object.keys(byLang).sort().forEach(lang => {
        const og = document.createElement('optgroup');
        og.label = lang;
        byLang[lang].forEach(v => {
            const opt = document.createElement('option');
            opt.value = v.id;
            opt.textContent = v.name;
            og.appendChild(opt);
        });
        sel.appendChild(og);
    });

    let current = null;
    try {
        const cur = await fetch('/api/voices/current').then(r => r.json());
        current = cur && cur.voice;
    } catch (_) { /* ignore */ }
    const fromUrl = new URLSearchParams(location.search).get('voice');
    const want = [fromUrl, current, 'en-US/tom'].find(x => x && sel.querySelector(`option[value="${x}"]`));
    if (want) sel.value = want;

    async function describe() {
        if (!info) return;
        try {
            const o = await voiceInfo();
            info.textContent = `${o.lang} \u00b7 ${o.n_units.toLocaleString()} units \u00b7 ${o.n_recordings.toLocaleString()} recordings`;
        } catch (e) { info.textContent = `error: ${e.message}`; }
    }
    describe();
    SynthOpts.refresh();

    sel.addEventListener('change', () => {
        AudioMgr.stopAll();
        window._voiceInfo = null;
        ['_vinLoaded', '_vdbLoaded', '_treesLoaded', '_voiceLoaded', '_vcfLoaded'].forEach(k => { window[k] = false; });
        describe();
        SynthOpts.refresh();
        const active = document.querySelector('#tabs .tab.active');
        if (active) active.click();
    });
}

// labels, half-phone names and the like for the selected voice, fetched once per voice
async function voiceInfo() {
    if (!window._voiceInfo) window._voiceInfo = apiJson('/api/voice/overview');
    return window._voiceInfo;
}

// Synthesis options, as the desktop GUI has them (spfy/gui/web/index.js): "16 kHz" uses <voice>16.vdb, "Speechify 2
// mode" the voice's learned selector <voice>.s215. A box the voice cannot honour is disabled, never silently ignored,
// and the choice is remembered per voice. Every .synth-opts block on the page shows the same choice.
const SynthOpts = {
    voice: null,
    info: null,    // overview.synth: {vdb16, s215, s2r, s2m_default}

    saved() {
        let s = null;
        try { s = JSON.parse(localStorage.getItem(`viz.synth.${this.voice}`) || 'null'); } catch (_) { }
        return { k16: s ? !!s.k16 : false, s2m: s ? !!s.s2m : !!(this.info && this.info.s2m_default) };
    },

    store() {
        const k = document.querySelector('.opt-k16'), m = document.querySelector('.opt-s2m');
        if (!this.voice || !k || !m) return;
        try { localStorage.setItem(`viz.synth.${this.voice}`, JSON.stringify({ k16: k.checked, s2m: m.checked })); } catch (_) { }
    },

    async refresh() {
        const want = currentVoice();
        let o;
        try { o = await voiceInfo(); } catch (_) { return; }
        if (want !== currentVoice()) return;
        this.voice = `${o.lang}/${o.name}`;
        this.info = o.synth || {};
        const has16 = !!this.info.vdb16, hasModel = !!this.info.s215, s = this.saved();
        document.querySelectorAll('.opt-k16').forEach(b => { b.disabled = !has16; b.checked = has16 && s.k16; });
        document.querySelectorAll('.opt-s2m').forEach(b => { b.disabled = !hasModel; b.checked = hasModel && s.s2m; });
        const missing = [];
        if (!has16) missing.push(`no 16 kHz bank (${o.name}16.vdb)`);
        if (!hasModel) missing.push(`no Speechify 2 model (${o.name}.s215)`);
        document.querySelectorAll('.opt-help').forEach(el => { el.textContent = missing.length ? `${o.name} has ${missing.join(' and ')}.` : ''; });
        document.querySelectorAll('.opt-s2m').forEach(b => {
            b.parentElement.title = hasModel ? `${o.name}.s215${this.info.s2m_default ? ', on by default (.s2m-enable)' : ''}` : '';
        });
    },

    // what a run is told: k16 as a plain flag; s2m only when it differs from what the voice does by itself, so a
    // leading `\!s2m` in the text still works for a voice whose mode is off
    request() {
        const k = document.querySelector('.opt-k16'), m = document.querySelector('.opt-s2m');
        const k16 = !!(k && !k.disabled && k.checked);
        let s2m = null;
        if (m && !m.disabled && m.checked) s2m = true;
        else if (this.info && this.info.s2m_default) s2m = false;
        return { k16, s2m, vdb: k16 ? this.info.vdb16 : null };
    },

    query() {
        const r = this.request();
        return `&k16=${r.k16 ? 1 : 0}` + (r.s2m === null ? '' : `&s2m=${r.s2m ? 1 : 0}`);
    },

    describe(mode) {
        if (!mode) return '';
        return `${mode.k16 ? '16 kHz' : '8 kHz'}${mode.s2m ? ', Speechify 2 mode' : ''}`;
    },
};

document.addEventListener('change', e => {
    const cls = ['opt-k16', 'opt-s2m'].find(c => e.target.classList && e.target.classList.contains(c));
    if (!cls) return;
    document.querySelectorAll('.' + cls).forEach(b => { b.checked = e.target.checked; });
    SynthOpts.store();
});

// Helper: format bytes
function fmtBytes(n) {
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
}

// Global audio manager: single audio context, play/pause/stop across all
const AudioMgr = {
    _current: null,      // {audio, btn, onStop}
    _allBtns: new Set(),

    stopAll() {
        if (this._current) {
            this._current.audio.pause();
            this._current.audio.currentTime = 0;
            this._current.btn.textContent = '\u25B6';
            if (this._current.onStop) this._current.onStop();
            this._current = null;
        }
        // Also stop any stray <audio> elements
        document.querySelectorAll('audio').forEach(a => { a.pause(); a.currentTime = 0; });
        this._allBtns.forEach(b => { b.textContent = '\u25B6'; });
    },

    play(url, btn, onStop) {
        // If clicking the currently playing button, pause/resume
        if (this._current && this._current.btn === btn) {
            if (this._current.audio.paused) {
                this._current.audio.play();
                btn.textContent = '\u23F8';  // pause icon
                return;
            } else {
                this._current.audio.pause();
                btn.textContent = '\u25B6';
                return;
            }
        }

        // Stop whatever else is playing
        this.stopAll();

        const audio = new Audio(withVoice(url));

        this._current = { audio, btn, onStop };
        btn.textContent = '\u23F8';  // pause icon

        audio.play();
        audio.addEventListener('ended', () => {
            btn.textContent = '\u25B6';
            if (onStop) onStop();
            this._current = null;
        });
        audio.addEventListener('error', () => {
            btn.textContent = '\u25B6';
            this._current = null;
        });
    },

    // For managed <audio> elements (VDB explorer, synth tracer)
    playManaged(audioEl, btn) {
        if (this._current && this._current.btn === btn) {
            if (audioEl.paused) {
                audioEl.play();
                btn.textContent = '\u23F8';
            } else {
                audioEl.pause();
                btn.textContent = '\u25B6';
            }
            return;
        }

        this.stopAll();
        this._current = { audio: audioEl, btn, onStop: null };
        btn.textContent = '\u23F8';
        audioEl.play();
        audioEl.addEventListener('ended', () => {
            btn.textContent = '\u25B6';
            this._current = null;
        }, { once: true });
    }
};

// Stop all audio on tab switch
document.querySelectorAll('#tabs .tab').forEach(btn => {
    btn.addEventListener('click', () => AudioMgr.stopAll(), true);
});

// Helper: create audio play button (uses global AudioMgr)
function playBtn(url) {
    const btn = document.createElement('button');
    btn.className = 'play-btn';
    btn.textContent = '\u25B6';
    btn.title = 'Play';
    AudioMgr._allBtns.add(btn);
    btn.addEventListener('click', (e) => {
        e.stopPropagation();
        AudioMgr.play(url, btn);
    });
    return btn;
}

// Sortable tables: click any <th> with data-sort to sort its table
// data-sort="string|number" on <th>, data-sort-key="value" on <td>
function makeSortable(table) {
    const headers = table.querySelectorAll('th[data-sort]');
    headers.forEach(th => {
        th.style.cursor = 'pointer';
        th.addEventListener('click', () => {
            const colIdx = Array.from(th.parentNode.children).indexOf(th);
            const tbody = table.querySelector('tbody');
            if (!tbody) return;
            const rows = Array.from(tbody.querySelectorAll('tr:not(.row-candidates)'));
            const type = th.dataset.sort; // 'string' or 'number'
            const asc = th.dataset.sortDir !== 'asc';
            th.dataset.sortDir = asc ? 'asc' : 'desc';

            // Clear other sort indicators
            headers.forEach(h => { if (h !== th) { h.dataset.sortDir = ''; h.classList.remove('sort-asc', 'sort-desc'); } });
            th.classList.toggle('sort-asc', asc);
            th.classList.toggle('sort-desc', !asc);

            rows.sort((a, b) => {
                const cellA = a.children[colIdx];
                const cellB = b.children[colIdx];
                if (!cellA || !cellB) return 0;
                let va = cellA.dataset.sortKey !== undefined ? cellA.dataset.sortKey : cellA.textContent.trim();
                let vb = cellB.dataset.sortKey !== undefined ? cellB.dataset.sortKey : cellB.textContent.trim();
                if (type === 'number') {
                    va = parseFloat(va) || 0;
                    vb = parseFloat(vb) || 0;
                    return asc ? va - vb : vb - va;
                }
                return asc ? va.localeCompare(vb) : vb.localeCompare(va);
            });

            rows.forEach(r => tbody.appendChild(r));
        });
    });
}

// Auto-init sortable tables after DOM mutations
const _sortObserver = new MutationObserver(() => {
    document.querySelectorAll('table.sortable:not([data-sort-init])').forEach(t => {
        t.dataset.sortInit = '1';
        makeSortable(t);
    });
});
_sortObserver.observe(document.body, { childList: true, subtree: true });

document.getElementById('jump-btn')?.addEventListener('click', () => jumpTo(document.getElementById('jump-input').value));
document.getElementById('jump-input')?.addEventListener('keydown', e => {
    if (e.key === 'Enter') jumpTo(e.target.value);
    if (e.key === 'Escape') document.getElementById('jump-result').innerHTML = '';
});
// the matches open as a drop-down over the page: any click outside the jump box closes it
document.addEventListener('click', e => {
    if (!e.target.closest('#jump-box')) document.getElementById('jump-result').innerHTML = '';
});

// Boot
loadVoices().then(() => {
    restoreFromHash();
    // If no hash, default to vin-explorer
    if (!location.hash) loadVinExplorer();
});
