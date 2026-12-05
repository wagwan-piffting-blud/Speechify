/* Canvas waveform renderer with unit boundary overlays + playback cursor */

// Phone classes: one colour each (--ph-* in css/main.css), shared by waveforms, tables and the tracers
const PHONE_CLASS = {};
(function() {
    const groups = {
        vowel: ['aa','ae','ah','ao','aw','ax','ay','eh','el','er','en','ey','ih','ix','iy','ow','oy','uh','uw'],
        fric: ['f','v','s','z','sh','zh','th','dh','hh'],
        stop: ['b','d','g','k','p','t','dx','ch','jh'],
        nasal: ['m','n','ng'],
        liquid: ['l','r','w','y'],
        sil: ['pau','xx',''],
    };
    for (const [cls, phones] of Object.entries(groups)) phones.forEach(p => PHONE_CLASS[p] = cls);
})();

// Labels of other languages are not in the lists above: a label that starts with a vowel letter is drawn as a vowel
function looksVowel(phone) {
    return /^[aeiouyAEIOUY@]/.test(phone || '');
}

function phoneClass(phone) {
    return PHONE_CLASS[phone] || (looksVowel(phone) ? 'vowel' : 'other');
}

function phoneColor(phone) {
    const cls = phoneClass(phone);
    return Theme.alpha('ph-' + cls, cls === 'sil' ? 0.12 : 0.2);
}

function phoneLabelColor(phone) {
    return Theme.get('ph-' + phoneClass(phone));
}

// A phone as a coloured chip, for table cells
function phoneChip(phone) {
    return `<span class="ph ph-${phoneClass(phone)}">${esc(phone)}</span>`;
}

// Global state for playback cursor
let _wfState = null;

function drawWaveform(canvas, samples, totalSamples) {
    drawWaveformWithUnits(canvas, samples, totalSamples, [], '', null);
}

// opts: sampleRate (default 8000), holes [{at_ms, gap_ms, dropped_start, dropped_end}], highlightUid, marks {uid: [ms...]}
function drawWaveformWithUnits(canvas, samples, totalSamples, units, recName, tokens, opts) {
    opts = opts || {};
    const w = canvas.parentElement.clientWidth - 8;
    const hasTokens = tokens && tokens.words && tokens.words.length > 0;
    const h = hasTokens ? 250 : 200;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.width = w + 'px';
    canvas.style.height = h + 'px';

    // Store state for cursor animation
    _wfState = { canvas, w, h, dpr, samples, totalSamples, units, recName, tokens, cursorTime: -1, sampleRate: opts.sampleRate || 8000,
                 holes: opts.holes || [], highlightUid: opts.highlightUid, marks: opts.marks || null };

    _drawFrame(_wfState);
}

function _drawFrame(st) {
    const { canvas, samples, totalSamples, units, cursorTime } = st;
    const ctx = canvas.getContext('2d');
    const w = st.w, h = st.h;
    ctx.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
    const mid = h / 2;
    const maxVal = 32768;
    const durSec = totalSamples / (st.sampleRate || 8000);
    // unit positions are stored in ms, whatever the sample rate of the file shown
    const msX = ms => (ms / 1000 / durSec) * w;
    const hasWords = st.tokens && st.tokens.words && st.tokens.words.length > 0;
    const wordZone = hasWords ? 24 : 0;  // bottom zone for word labels
    const labelZone = 28;  // top area for phone labels
    const timeZone = 16;   // bottom area for time ticks
    const wfTop = labelZone;
    const wfBot = h - timeZone - wordZone;
    const wfMid = (wfTop + wfBot) / 2;
    const wfH = (wfBot - wfTop) / 2;

    // Background
    ctx.fillStyle = Theme.get('canvas');
    ctx.fillRect(0, 0, w, h);

    if (!samples || samples.length === 0) return;
    const n = samples.length;

    // Sort units
    const sorted = units && units.length > 0
        ? [...units].sort((a, b) => a.local_pos - b.local_pos)
        : [];

    // Draw unit regions as colored bands
    // a unit covers exactly [start, start + length): a cut between two units stays visible as a gap
    sorted.forEach(u => {
        const x1 = msX(u.local_pos);
        const x2 = msX(u.local_pos + (u.dur_like || 0));
        ctx.fillStyle = phoneColor(u.phone);
        ctx.fillRect(x1, wfTop, x2 - x1, wfBot - wfTop);
        if (u.uid === st.highlightUid) {
            ctx.fillStyle = Theme.alpha('pick', 0.28);
            ctx.fillRect(x1, wfTop, x2 - x1, wfBot - wfTop);
        }
    });

    // cuts: the audio the file keeps between two units where units were dropped
    (st.holes || []).forEach(hl => {
        const x1 = msX(hl.at_ms), x2 = msX(hl.at_ms + hl.gap_ms);
        ctx.fillStyle = Theme.alpha('err', 0.22);
        ctx.fillRect(x1, wfTop, Math.max(x2 - x1, 2), wfBot - wfTop);
        ctx.strokeStyle = Theme.alpha('err', 0.9);
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, wfTop); ctx.lineTo(x1, wfBot);
        ctx.moveTo(x2, wfTop); ctx.lineTo(x2, wfBot);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = Theme.get('err');
        ctx.font = 'bold 10px monospace';
        const lab = hl.dropped_start ? `✂ ${hl.dropped_start.join(' ')} … ${hl.dropped_end.join(' ')}` : '✂';
        const tw = ctx.measureText(lab).width;
        ctx.fillText(lab, Math.min(Math.max((x1 + x2) / 2 - tw / 2, 2), w - tw - 2), wfBot - 5);
    });

    // Center line
    ctx.strokeStyle = Theme.get('line');
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, wfMid);
    ctx.lineTo(w, wfMid);
    ctx.stroke();

    // Waveform
    ctx.strokeStyle = Theme.get('wave');
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
        const x = (i / n) * w;
        const y = wfMid - (samples[i] / maxVal) * wfH * 0.92;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
    }
    ctx.stroke();

    // Unit boundary lines + labels
    // pitch marks, where the voice has them
    if (st.marks) {
        ctx.strokeStyle = Theme.alpha('ok', 0.55);
        ctx.lineWidth = 1;
        ctx.beginPath();
        sorted.forEach(u => {
            (st.marks[u.uid] || []).forEach(m => {
                const x = msX(u.local_pos + m);
                ctx.moveTo(x, wfBot - 8);
                ctx.lineTo(x, wfBot);
            });
        });
        ctx.stroke();
    }

    sorted.forEach((u, i) => {
        const x = msX(u.local_pos);

        // Solid boundary line
        ctx.strokeStyle = Theme.alpha('accent', 0.4);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x, wfTop);
        ctx.lineTo(x, wfBot);
        ctx.stroke();

        // Phone label in the label zone
        const halfStr = u.half === 0 ? '\u2081' : '\u2082';  // subscript 1/2
        const label = u.phone + halfStr;
        const color = phoneLabelColor(u.phone);

        // Center label in the unit region
        const x2 = msX(u.local_pos + (u.dur_like || 0));
        const regionW = x2 - x;

        ctx.font = 'bold 10px Recursive, ui-monospace, monospace';
        const textW = ctx.measureText(label).width;

        if (regionW > textW + 4) {
            // Centered in region
            ctx.fillStyle = color;
            const tx = x + (regionW - textW) / 2;
            const ty = (i % 2 === 0) ? 12 : 23;
            ctx.fillText(label, tx, ty);
        } else if (regionW > 8) {
            // Tiny region: just show phone initial
            ctx.fillStyle = color;
            ctx.font = '8px monospace';
            ctx.fillText(u.phone[0], x + 1, (i % 2 === 0) ? 12 : 23);
        }
    });

    // Label zone separator line
    ctx.strokeStyle = Theme.get('line-soft');
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, labelZone);
    ctx.lineTo(w, labelZone);
    ctx.stroke();

    // Time ticks at bottom
    ctx.fillStyle = Theme.get('dim');
    ctx.font = '9px sans-serif';
    const tickInterval = durSec > 5 ? 1 : durSec > 2 ? 0.5 : 0.1;
    for (let t = 0; t <= durSec + 0.001; t += tickInterval) {
        const x = (t / durSec) * w;
        ctx.strokeStyle = Theme.get('line-soft');
        ctx.lineWidth = 0.5;
        ctx.beginPath();
        ctx.moveTo(x, wfBot);
        ctx.lineTo(x, wfBot + 4);
        ctx.stroke();
        ctx.fillText(t.toFixed(1), x + 2, h - 3);
    }

    // Word spans in dedicated zone below waveform
    if (hasWords && sorted.length > 0) {
        const toks = st.tokens;
        const wordTop = wfBot + 1;

        // Separator line
        ctx.strokeStyle = Theme.get('line-soft');
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, wordTop);
        ctx.lineTo(w, wordTop);
        ctx.stroke();

        // Build a uid-sorted copy for span matching
        const byUid = [...sorted].sort((a, b) => a.uid - b.uid);

        toks.words.forEach((word, wi) => {
            const startU = byUid.find(u => u.uid >= word.span_start);
            const endU = byUid.filter(u => u.uid <= word.span_end).pop();

            if (startU && endU) {
                const x1 = msX(startU.local_pos);
                const x2 = msX(endU.local_pos + (endU.dur_like || 10));

                // Background highlight
                ctx.fillStyle = Theme.alpha('accent', 0.12);
                ctx.fillRect(x1, wordTop + 1, x2 - x1, wordZone - 2);

                // Bracket
                ctx.strokeStyle = Theme.get('accent');
                ctx.lineWidth = 1.5;
                ctx.beginPath();
                ctx.moveTo(x1, wordTop + 2);
                ctx.lineTo(x1, wordTop + wordZone - 4);
                ctx.stroke();
                ctx.beginPath();
                ctx.moveTo(x2, wordTop + 2);
                ctx.lineTo(x2, wordTop + wordZone - 4);
                ctx.stroke();

                // Word text centered
                ctx.font = 'bold 11px Recursive, ui-monospace, monospace';
                const tw = ctx.measureText(word.text).width;
                const cx = (x1 + x2) / 2;
                if (x2 - x1 > tw + 4) {
                    ctx.fillStyle = Theme.get('accent');
                    ctx.fillText(word.text, cx - tw / 2, wordTop + 16);
                } else if (x2 - x1 > 8) {
                    // Truncated
                    ctx.fillStyle = Theme.get('accent');
                    ctx.font = '8px monospace';
                    ctx.fillText(word.text.substring(0, 3), x1 + 2, wordTop + 14);
                }

                // Also draw a subtle highlight on the waveform area
                ctx.fillStyle = Theme.alpha('accent', 0.07);
                ctx.fillRect(x1, wfTop, x2 - x1, wfBot - wfTop);
            }
        });
    }

    // Playback cursor
    if (cursorTime >= 0 && cursorTime <= durSec) {
        const cx = (cursorTime / durSec) * w;
        ctx.strokeStyle = Theme.get('pick');
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(cx, 0);
        ctx.lineTo(cx, h);
        ctx.stroke();

        // Small triangle at top
        ctx.fillStyle = Theme.get('pick');
        ctx.beginPath();
        ctx.moveTo(cx - 4, 0);
        ctx.lineTo(cx + 4, 0);
        ctx.lineTo(cx, 6);
        ctx.closePath();
        ctx.fill();
    }
}

// Playback cursor: attach to audio elements
function attachWaveformCursor(audioElement) {
    if (!_wfState) return;

    function updateCursor() {
        if (!_wfState) return;
        _wfState.cursorTime = audioElement.currentTime;
        _drawFrame(_wfState);
        if (!audioElement.paused && !audioElement.ended) {
            requestAnimationFrame(updateCursor);
        }
        // Keep cursor visible on pause (don't clear)
    }

    audioElement.addEventListener('play', () => requestAnimationFrame(updateCursor));
    audioElement.addEventListener('pause', () => {
        if (_wfState) {
            _wfState.cursorTime = audioElement.currentTime;
            _drawFrame(_wfState);
        }
    });
    audioElement.addEventListener('ended', () => {
        if (_wfState) {
            _wfState.cursorTime = -1;
            _drawFrame(_wfState);
        }
    });
    audioElement.addEventListener('seeked', () => {
        if (_wfState) {
            _wfState.cursorTime = audioElement.currentTime;
            _drawFrame(_wfState);
        }
    });
}

document.addEventListener('vizthemechange', () => {
    if (_wfState && _wfState.canvas.isConnected) _drawFrame(_wfState);
});
