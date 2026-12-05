/* VDB Explorer - recordings by any key (name, uid:N, id:N, #N, a number, a word), waveform with units, cuts and spans */

let recPage = 0;
const REC_PER_PAGE = 50;
let recSort = 'name';
let recSortDir = 'asc';
let currentRec = null;

async function loadVdbExplorer() {
    window._vdbLoaded = true;
    // the previous voice's list and recording must not be clickable, or re-read from another bank, while this loads
    document.getElementById('rec-list').innerHTML = '';
    currentRec = null;
    const vi = await voiceInfo();
    const sel = document.getElementById('vdb-file');
    sel.innerHTML = vi.vdbs.map(v => `<option value="${esc(v.file)}" ${v.file === vi.default_vdb ? 'selected' : ''}>${esc(v.file)} · ${v.rate / 1000} kHz ${esc(v.kind)}</option>`).join('');
    document.getElementById('rec-info').innerHTML = '<p class="placeholder">Select a recording to view its waveform.</p>';
    loadRecordings();
}

function vdbParam() {
    const f = document.getElementById('vdb-file').value;
    return f ? `vdb=${encodeURIComponent(f)}` : '';
}

async function loadRecordings() {
    const q = document.getElementById('rec-search').value.trim();
    const ul = document.getElementById('rec-list');
    const data = await apiJson(`/api/vdb/recordings?page=${recPage}&per_page=${REC_PER_PAGE}&q=${encodeURIComponent(q)}&sort=${recSort}&sort_dir=${recSortDir}`);
    ul.innerHTML = '';
    data.items.forEach(rec => {
        const li = document.createElement('li');
        const cut = rec.n_holes ? `<span class="cut-badge" title="${rec.n_holes} cuts: units were dropped from this recording">✂${rec.n_holes}</span>` : '';
        li.innerHTML = `<span>${esc(rec.name)}${rec.matched ? `<br><small>${esc(rec.matched)}</small>` : ''}</span>
            <span class="dur">${cut}${(rec.duration_ms / 1000).toFixed(1)}s</span>`;
        li.dataset.name = rec.name;
        li.title = `stored id ${rec.file_id ?? '-'} · index position ${rec.index} · ${rec.n_units} units`;
        li.addEventListener('click', () => { selectRecording(rec.name, li, rec.matched_uid); revealDetail('rec-detail'); });
        ul.appendChild(li);
    });
    const how = { key: 'matched as a key', name: 'name contains', word: 'word / syllable match' }[data.matched_by] || '';
    const pages = Math.max(1, Math.ceil(data.total / REC_PER_PAGE));
    document.getElementById('rec-page-info').textContent = `Page ${data.page + 1} of ${pages} (${data.total}${how ? ', ' + how : ''})`;
    if (data.total === 1 && q) selectRecording(data.items[0].name, ul.firstChild, data.items[0].matched_uid);
}

async function selectRecording(name, li, highlightUid) {
    document.querySelectorAll('#rec-list li').forEach(l => l.classList.remove('active'));
    if (li) li.classList.add('active');
    AudioMgr.stopAll();
    const vp = vdbParam();
    const [rec, wf] = await Promise.all([
        apiTry(`/api/recording/${encodeURIComponent(name)}?marks=1`),
        apiTry(`/api/vdb/waveform/${encodeURIComponent(name)}${vp ? '?' + vp : ''}`),
    ]);
    const info = document.getElementById('rec-info');
    if (rec.error) { info.innerHTML = `<h3>${esc(name)}</h3><p>${esc(rec.error)}</p>`; return; }
    currentRec = rec;
    const dur = wf.total_samples ? wf.total_samples / wf.sample_rate : 0;
    info.innerHTML = `<h3>${esc(rec.name)}</h3>
        <p>Stored id: ${rec.file_id ?? '–'} | Index position: ${rec.index ?? '–'} | Units: ${rec.uid_first ?? '–'}–${rec.uid_last ?? '–'} (${rec.units.length})
           | Duration: ${dur.toFixed(2)}s at ${wf.sample_rate ? wf.sample_rate / 1000 : '?'} kHz | Offset: ${rec.offset != null ? '0x' + rec.offset.toString(16) : '–'} | Size: ${rec.size != null ? fmtBytes(rec.size) : '–'}</p>`;

    const audioDiv = document.getElementById('rec-audio');
    audioDiv.innerHTML = '';
    const audio = document.createElement('audio');
    audio.src = withVoice(`/api/vdb/audio/${encodeURIComponent(rec.name)}.wav${vp ? '?' + vp : ''}`);
    audio.style.display = 'none';
    audioDiv.appendChild(audio);
    const pb = document.createElement('button');
    pb.textContent = '▶ Play';
    AudioMgr._allBtns.add(pb);
    pb.addEventListener('click', () => AudioMgr.playManaged(audio, pb));
    audio.addEventListener('ended', () => { pb.textContent = '▶ Play'; });
    audioDiv.appendChild(pb);
    audioDiv.insertAdjacentHTML('beforeend', '<span class="hint" style="margin-left:10px">click the waveform to see the unit under the pointer</span>');

    if (wf.error || !wf.samples) {
        document.getElementById('waveform-canvas').getContext('2d').clearRect(0, 0, 4000, 400);
        info.insertAdjacentHTML('beforeend', '<p class="hint">This recording has no audio in the selected file.</p>');
    } else {
        drawWaveformWithUnits(document.getElementById('waveform-canvas'), wf.samples, wf.total_samples, rec.units, rec.name,
            { words: rec.words, syllables: rec.syllables }, { sampleRate: wf.sample_rate, holes: rec.holes, highlightUid, marks: rec.pitch_marks });
        attachWaveformCursor(audio);
    }
    renderRecDetail(rec, highlightUid);
}

function renderRecDetail(rec, highlightUid) {
    const box = document.getElementById('rec-tokens');
    let html = '';
    if (rec.holes.length) {
        html += `<h4>Cuts (${rec.holes.length}) — units dropped from this recording</h4><table class="mini"><thead><tr><th>at</th><th>between units</th>
            <th title="audio kept in the file between the two units">kept</th><th title="what the neighbours remember of the dropped stretch">dropped sounds begin … end</th><th>hear the join</th></tr></thead><tbody>`;
        rec.holes.forEach(h => {
            html += `<tr data-a="${h.before_uid}" data-z="${h.after_uid}"><td class="mono">${h.at_ms} ms</td><td class="mono">${uidLink(h.before_uid)} | ${uidLink(h.after_uid)}</td>
                <td class="mono">${h.gap_ms} ms</td><td class="mono">${h.dropped_start ? esc(h.dropped_start.join(' ')) + ' … ' + esc(h.dropped_end.join(' ')) : 'not stored in this voice version'}</td><td class="play-cell"></td></tr>`;
        });
        html += '</tbody></table>';
    }
    const spans = (title, items, cls) => items.length ? `<div class="token-group"><span class="token-label">${title}:</span>` +
        items.map(w => `<span class="${cls}" data-a="${w.span_start}" data-z="${w.span_end}" title="units ${w.span_start}–${w.span_end}, record ${w.seq}">${esc(w.text)}</span>`).join('') + '</div>' : '';
    html += '<div class="token-section">' + spans('Words', rec.words, 'token-word') + spans('Syllables', rec.syllables, 'token-syl') +
        (!rec.words.length && !rec.syllables.length ? '<p class="hint">No whole-word or whole-syllable span points into this recording.</p>' : '') + '</div>';
    html += `<h4>Units (${rec.units.length})</h4><div class="table-wrap" style="max-height:38vh"><table class="sortable"><thead><tr><th data-sort="number">uid</th><th>sound</th><th>half</th>
        <th data-sort="number">start ms</th><th data-sort="number">ms</th><th>pitch s / m / e</th><th>recorded between</th><th>cont.</th><th>play</th></tr></thead><tbody>`;
    rec.units.forEach(u => {
        const ctx = u.ctx ? `${esc(u.ctx[0])} ${esc(u.ctx[1])} _ ${esc(u.ctx[2])} ${esc(u.ctx[3])}` : '';
        html += `<tr data-uid="${u.uid}" class="${u.after_hole ? 'row-hole' : ''} ${u.uid === highlightUid ? 'row-hit' : ''}"><td class="mono">${uidLink(u.uid)}</td><td>${phoneChip(u.phone)}</td>
            <td>${u.half_name}${u.parity_differs ? '*' : ''}</td><td class="mono">${u.local_pos}</td><td class="mono">${u.dur}</td>
            <td class="mono" title="${u.f0_start_hz} / ${u.f0_mid_hz} / ${u.f0_end_hz} Hz (estimate)">${u.f0_start} ${u.f0_mid} ${u.f0_end}</td><td class="mono">${ctx}</td>
            <td>${u.continues ? '✓' : (u.after_hole ? '✂' : '–')}</td><td class="play-cell"></td></tr>`;
    });
    box.innerHTML = html + '</tbody></table></div>';
    const vp = vdbParam();
    box.querySelectorAll('tr[data-uid] .play-cell').forEach(td => td.appendChild(playBtn(`/api/vdb/unit_audio/${td.parentElement.dataset.uid}.wav${vp ? '?' + vp : ''}`)));
    box.querySelectorAll('tr[data-a] .play-cell').forEach(td => {
        const tr = td.parentElement;
        td.appendChild(playBtn(`/api/vdb/span_audio/${Math.max(+tr.dataset.a - 5, rec.uid_first)}-${Math.min(+tr.dataset.z + 5, rec.uid_last)}.wav${vp ? '?' + vp : ''}`));
    });
    box.querySelectorAll('.token-word, .token-syl').forEach(el => {
        el.style.cursor = 'pointer';
        el.addEventListener('click', () => {
            const b = document.createElement('button');
            AudioMgr.play(`/api/vdb/span_audio/${el.dataset.a}-${el.dataset.z}.wav${vp ? '?' + vp : ''}`, b);
        });
    });
    scrollRowIntoWrap(box.querySelector('tr.row-hit'));
}

// scroll only the table, never the whole panel (that would push the waveform out of view)
function scrollRowIntoWrap(tr) {
    const wrap = tr && tr.closest('.table-wrap');
    if (wrap) wrap.scrollTop = Math.max(0, tr.offsetTop - wrap.clientHeight / 2);
}

// Cross-links used all over the page
async function openRecording(name, highlightUid) {
    switchTab('vdb-explorer');
    if (!window._vdbLoaded) await loadVdbExplorer();
    const li = [...document.querySelectorAll('#rec-list li')].find(l => l.dataset.name === name);
    selectRecording(name, li || null, highlightUid);
    revealDetail('rec-detail');
}

// kept for older callers: a stored file id
async function showRecordingForUnit(fileIdx) {
    const d = await apiTry(`/api/resolve?q=${encodeURIComponent('id:' + fileIdx)}`);
    if (d.matches && d.matches.length) openRecording(d.matches[0].rec_name);
}

let _recSearchTimer = null;
document.getElementById('rec-search').addEventListener('input', () => {
    clearTimeout(_recSearchTimer);
    _recSearchTimer = setTimeout(() => { recPage = 0; loadRecordings(); }, 220);
});
document.getElementById('vdb-file').addEventListener('change', () => { if (currentRec) selectRecording(currentRec.name, document.querySelector('#rec-list li.active')); });

document.querySelectorAll('.sort-btn').forEach(btn => {
    btn.addEventListener('click', () => {
        const s = btn.dataset.sort;
        if (recSort === s) recSortDir = recSortDir === 'asc' ? 'desc' : 'asc';
        else { recSort = s; recSortDir = (s === 'holes' || s === 'duration') ? 'desc' : 'asc'; }
        document.querySelectorAll('.sort-btn').forEach(b => { b.classList.remove('active'); b.textContent = b.dataset.label; });
        btn.classList.add('active');
        btn.textContent = btn.dataset.label + (recSortDir === 'asc' ? ' ▲' : ' ▼');
        recPage = 0;
        loadRecordings();
    });
});
document.getElementById('rec-prev').addEventListener('click', () => { if (recPage > 0) { recPage--; loadRecordings(); } });
document.getElementById('rec-next').addEventListener('click', () => { recPage++; loadRecordings(); });

// click on the waveform -> the unit under the pointer
document.getElementById('waveform-canvas').addEventListener('click', e => {
    if (!currentRec || !_wfState) return;
    const r = e.target.getBoundingClientRect();
    const ms = ((e.clientX - r.left) / r.width) * (_wfState.totalSamples / _wfState.sampleRate) * 1000;
    const u = currentRec.units.find(x => ms >= x.local_pos && ms < x.local_pos + x.dur);
    if (!u) return;
    _wfState.highlightUid = u.uid;
    _drawFrame(_wfState);
    const tr = document.querySelector(`#rec-tokens tr[data-uid="${u.uid}"]`);
    document.querySelectorAll('#rec-tokens tr.row-hit').forEach(x => x.classList.remove('row-hit'));
    if (tr) { tr.classList.add('row-hit'); scrollRowIntoWrap(tr); }
});
