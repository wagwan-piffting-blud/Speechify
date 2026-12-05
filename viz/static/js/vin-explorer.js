/* VIN Explorer - every chunk of the .vin gets a real viewer. All labels come from the voice, nothing is English-only. */

let vinChunks = [];
const VIN = { unitPage: 0, unitQ: {}, ckls: { group: null, page: 0 }, cklx: { group: null, page: 0 }, feat: { key: 'filename', page: 0 } };
const PER = 50;

const CHUNK_DESCRIPTIONS = {
    'LIST': 'INFO metadata (copyright, creation date)',
    'vers': 'Voice format version string',
    'cnts': 'Three counts: half-phone names, feat keys, units',
    'feat': 'Value lists: half-phone names, recording names with their stored ids, label sets',
    'mean': 'Per half-phone class means used to normalise duration / pitch / voicing / power',
    'hash': 'Join costs for stored unit pairs (perfect hash keyed by the right unit)',
    'ckls': 'Whole words and syllables as unit spans: text, first unit, last unit, recording',
    'cklx': 'Index over ckls: token text -> the ckls records that hold it',
    'unit': 'Unit table: one record per half-phone unit',
    'f0tr': 'Pitch target tree (one CART)',
    'durt': 'Duration target trees (one CART per sound)',
    'ccos': 'Context cost tables: mismatch cost between recorded and wanted neighbour sounds',
    'prsl': 'Candidate lists: (left, centre, right) half-phone key -> ordered unit ids',
    'hist': 'Histogram used to turn a normalised value into a cost',
};

async function loadVinExplorer() {
    window._vinLoaded = true;
    try {
        vinChunks = await apiJson('/api/vin/chunks');
        renderChunkList();
        const info = document.getElementById('chunk-info');
        info.innerHTML = '<p class="placeholder">Select a chunk from the sidebar to inspect it.</p>';
    } catch (e) {
        console.error('Failed to load VIN:', e);
    }
}

function renderChunkList() {
    const ul = document.getElementById('chunk-list');
    ul.innerHTML = '';
    vinChunks.forEach(c => {
        const li = document.createElement('li');
        li.title = CHUNK_DESCRIPTIONS[c.tag] || '';
        li.dataset.tag = c.tag;
        li.innerHTML = `<span>${esc(c.tag)}</span><span class="size">${fmtBytes(c.size)}</span>`;
        li.addEventListener('click', () => { selectChunk(c, li); revealDetail('chunk-detail'); });
        ul.appendChild(li);
    });
}

function chunkHeader(chunk) {
    return `<h3>${esc(chunk.tag)}</h3>
        <p class="chunk-desc">${CHUNK_DESCRIPTIONS[chunk.tag] || ''}</p>
        <p class="chunk-meta">Offset: 0x${chunk.offset.toString(16)} | Size: ${fmtBytes(chunk.size)}</p>`;
}

function stat(val, label) {
    return `<div class="chunk-stat"><span class="stat-val">${val}</span><span class="stat-label">${label}</span></div>`;
}

function pager(page, total, per, id) {
    const pages = Math.max(1, Math.ceil(total / per));
    return `<div class="pagination"><button id="${id}-prev" ${page <= 0 ? 'disabled' : ''}>Prev</button>
        <span>Page ${page + 1} of ${pages} (${total.toLocaleString()})</span>
        <button id="${id}-next" ${page >= pages - 1 ? 'disabled' : ''}>Next</button></div>`;
}

function wirePager(id, state, render, total, per) {
    document.getElementById(`${id}-prev`)?.addEventListener('click', () => { if (state.page > 0) { state.page--; render(); } });
    document.getElementById(`${id}-next`)?.addEventListener('click', () => { if ((state.page + 1) * per < total) { state.page++; render(); } });
}

function uidLink(u) {
    return `<a class="uid-link" onclick="openUnit(${u})">${u}</a>`;
}

function recLink(name, uid) {
    return `<a class="rec-link" onclick="openRecording('${esc(name).replace(/'/g, "\\'")}'${uid != null ? ',' + uid : ''})">${esc(name)}</a>`;
}

function selectChunkByTag(tag) {
    const c = vinChunks.find(x => x.tag === tag);
    const li = document.querySelector(`#chunk-list li[data-tag="${tag}"]`);
    if (c && li) selectChunk(c, li);
}

function selectChunk(chunk, li) {
    document.querySelectorAll('#chunk-list li').forEach(l => l.classList.remove('active'));
    li.classList.add('active');
    const f = { unit: renderUnits, hash: renderHash, f0tr: () => renderTreeChunk(chunk), durt: () => renderTreeChunk(chunk), feat: renderFeat,
                ckls: renderCkls, cklx: renderCklx, prsl: renderPrsl, ccos: renderCcos, mean: renderMean, hist: renderHist,
                vers: renderVers, cnts: renderCnts, LIST: renderList }[chunk.tag];
    window._chunk = chunk;
    VIN.unitPage = 0;
    VIN.ckls.page = VIN.cklx.page = VIN.feat.page = 0;
    if (f) f(); else document.getElementById('chunk-info').innerHTML = chunkHeader(chunk) + '<p class="placeholder">No viewer for this chunk.</p>';
}

// ---- small chunks ----
async function renderVers() {
    const d = await apiJson('/api/vin/vers');
    document.getElementById('chunk-info').innerHTML = chunkHeader(window._chunk) + `<pre class="chunk-pre">${esc(d.version || '(empty)')}</pre>`;
}

async function renderCnts() {
    const d = await apiJson('/api/vin/cnts');
    document.getElementById('chunk-info').innerHTML = chunkHeader(window._chunk) + `<div class="chunk-grid">
        ${stat(d.n_units.toLocaleString(), 'Units')}${stat(d.n_halfphone_names, 'Half-phone names')}${stat(d.n_feat_keys, 'feat keys')}
        ${stat(d.unit_table_records.toLocaleString(), 'Records in the unit table')}</div>
        <p class="hint">The engine takes the unit count from here; it must equal the number of records in <b>unit</b>.</p>`;
}

async function renderList() {
    const d = await apiJson('/api/vin/list_info');
    const names = { ICOP: 'Copyright', ICRD: 'Creation date', INAM: 'Name', IART: 'Artist', ICMT: 'Comment', ISFT: 'Software', IPRD: 'Product' };
    let html = chunkHeader(window._chunk);
    Object.entries((d && d.fields) || {}).forEach(([k, v]) => {
        html += `<div class="kv"><span class="k">${names[k] || k} <small>(${esc(k)})</small></span><span class="v">${esc(v)}</span></div>`;
    });
    document.getElementById('chunk-info').innerHTML = html;
}

async function renderMean() {
    const d = await apiJson('/api/vin/mean');
    let html = chunkHeader(window._chunk) + `<p>${d.n_classes} half-phone classes x ${d.n_features} features</p>
        <div class="table-wrap" style="max-height:62vh"><table class="sortable"><thead><tr><th data-sort="number">#</th><th data-sort="string">Half-phone</th>`;
    d.features.forEach(f => { html += `<th data-sort="number">${esc(f)}</th>`; });
    html += '</tr></thead><tbody>';
    d.rows.forEach(r => {
        html += `<tr><td class="mono">${r.index}</td><td>${esc(r.halfphone)}</td>` + d.features.map(f => `<td class="mono" data-sort-key="${r[f]}">${r[f].toFixed(3)}</td>`).join('') + '</tr>';
    });
    document.getElementById('chunk-info').innerHTML = html + '</tbody></table></div>';
}

async function renderHist() {
    const d = await apiJson('/api/vin/hist');
    let html = chunkHeader(window._chunk) + `<p>${d.n_bins} bins | normalised values ${d.range_start} to ${d.range_start + d.n_bins - 1} | bar = cost (-log P): low = common</p>`;
    const W = 720, H = 200, M = 30, mx = Math.max(...d.bins.map(b => b.neg_log_p)), bw = (W - M) / d.n_bins;
    html += `<svg width="${W}" height="${H + M}" style="display:block;margin:12px 0">`;
    d.bins.forEach((b, i) => {
        const h = (b.neg_log_p / mx) * H;
        html += `<rect x="${M + i * bw}" y="${H - h}" width="${Math.max(bw - 1, 1)}" height="${h}" fill="hsl(${(1 - b.neg_log_p / mx) * 120},50%,45%)" opacity="0.8">
            <title>value ${b.z_score}: cost ${b.neg_log_p.toFixed(3)}</title></rect>`;
    });
    for (let z = Math.ceil(d.range_start / 10) * 10; z < d.range_start + d.n_bins; z += 10) {
        html += `<text x="${M + (z - d.range_start) * bw}" y="${H + 14}" class="svg-axis" font-size="9" text-anchor="middle">${z}</text>`;
    }
    document.getElementById('chunk-info').innerHTML = html + '</svg>';
}

// ---- feat ----
async function renderFeat() {
    const info = document.getElementById('chunk-info');
    const sum = await apiJson('/api/vin/feat');
    const st = VIN.feat;
    const q = document.getElementById('feat-search')?.value || '';
    const d = await apiJson(`/api/vin/feat/values/${encodeURIComponent(st.key)}?page=${st.page}&per_page=${PER}&q=${encodeURIComponent(q)}`);
    let html = chunkHeader(window._chunk) + '<div class="table-controls">';
    sum.forEach(k => {
        html += `<button class="${k.key === st.key ? 'on' : ''}" ${k.count ? '' : 'disabled'} data-key="${esc(k.key)}" title="${esc(k.sample.join(', '))}">${esc(k.key)} (${k.count})</button>`;
    });
    html += `</div><div class="table-controls"><input id="feat-search" type="text" placeholder="value or id..." value="${esc(q)}" style="width:220px">
        <button id="feat-search-btn">Search</button><span class="hint">keys with 0 values are declared but carry no list</span></div>
        <div class="table-wrap" style="max-height:52vh"><table class="sortable"><thead><tr><th data-sort="number">Stored id</th><th data-sort="string">Value</th><th></th></tr></thead><tbody>`;
    d.items.forEach(it => {
        const go = st.key === 'filename' ? `<button class="play-btn" title="Open in VDB Explorer" onclick="openRecording('${esc(it.value).replace(/'/g, "\\'")}')">\u279C</button>` : '';
        html += `<tr><td class="mono">${it.id}</td><td>${esc(it.value)}</td><td>${go}</td></tr>`;
    });
    info.innerHTML = html + '</tbody></table></div>' + pager(st.page, d.total, PER, 'feat');
    info.querySelectorAll('button[data-key]').forEach(b => b.addEventListener('click', () => { st.key = b.dataset.key; st.page = 0; renderFeat(); }));
    document.getElementById('feat-search-btn').addEventListener('click', () => { st.page = 0; renderFeat(); });
    document.getElementById('feat-search').addEventListener('keydown', e => { if (e.key === 'Enter') { st.page = 0; renderFeat(); } });
    wirePager('feat', st, renderFeat, d.total, PER);
}

// ---- unit table ----
async function renderUnits() {
    const info = document.getElementById('chunk-info');
    const [vi, fields] = await Promise.all([voiceInfo(), apiJson('/api/vin/unit_fields')]);
    const q = VIN.unitQ;
    let url = `/api/vin/units?page=${VIN.unitPage}&per_page=100`;
    if (q.phone) url += `&phone=${encodeURIComponent(q.phone)}`;
    if (q.rec) url += `&rec=${encodeURIComponent(q.rec)}`;
    if (q.lo !== undefined && q.lo !== '') url += `&lo=${q.lo}`;
    if (q.hi !== undefined && q.hi !== '') url += `&hi=${q.hi}`;
    if (q.hole) url += '&after_hole=1';
    const d = await apiJson(url);
    let html = chunkHeader(window._chunk) + `<p class="hint">record v${fields.version}, ${fields.record_size} bytes each, ${fields.n_units.toLocaleString()} units.
        <a onclick="document.getElementById('unit-fields').hidden = !document.getElementById('unit-fields').hidden">record layout</a></p>
        <div id="unit-fields" hidden><table class="mini"><thead><tr><th>field</th><th>offset</th><th>bytes</th><th>meaning</th></tr></thead><tbody>` +
        fields.fields.map(f => `<tr><td class="mono">${esc(f.name)}</td><td class="mono">+0x${f.offset.toString(16).toUpperCase()}</td><td class="mono">${f.size}</td><td>${esc(f.doc)}</td></tr>`).join('') +
        `</tbody></table></div>
        <div class="table-controls">
            <label>Sound: <select id="uq-phone"><option value="">all</option>${vi.labels.filter(x => x).map(p => `<option ${q.phone === p ? 'selected' : ''}>${esc(p)}</option>`).join('')}</select></label>
            <label>Recording: <input id="uq-rec" type="text" placeholder="name, id:N, #N, uid:N" value="${esc(q.rec || '')}" style="width:190px"></label>
            <label>uid from <input id="uq-lo" type="number" value="${q.lo ?? ''}" style="width:86px"> to <input id="uq-hi" type="number" value="${q.hi ?? ''}" style="width:86px"></label>
            <label title="units that come right after a cut in their recording"><input id="uq-hole" type="checkbox" ${q.hole ? 'checked' : ''}> after a cut</label>
            <button id="uq-go">Filter</button><button id="uq-clear">Clear</button>
            <span class="hint">${d.error ? esc(d.error) : d.total.toLocaleString() + ' units'}</span>
        </div>
        <div class="table-wrap" style="max-height:56vh"><table class="sortable"><thead><tr>
            <th data-sort="number">uid</th><th data-sort="string">sound</th><th title="which half of the sound; * = the engine's parity class disagrees">half</th>
            <th data-sort="string">recording</th><th data-sort="number" title="start in the recording, ms">start</th><th data-sort="number" title="length, ms">dur</th>
            <th title="stored pitch start / middle / end (log scale; hover for Hz)">pitch</th><th title="the two sounds recorded before and after, kept even where those units were dropped">recorded between</th>
            <th title="continues the unit before it (a join from uid-1 is free)">cont.</th><th title="context cost flag">cc</th><th>play</th></tr></thead><tbody>`;
    d.items.forEach(u => {
        const ctx = u.ctx ? `<span class="ctx">${esc(u.ctx[0])} ${esc(u.ctx[1])}</span> _ <span class="ctx">${esc(u.ctx[2])} ${esc(u.ctx[3])}</span>` : '';
        html += `<tr class="${u.after_hole ? 'row-hole' : ''}" data-uid="${u.uid}">
            <td class="mono" data-sort-key="${u.uid}">${uidLink(u.uid)}</td><td>${phoneChip(u.phone)}</td>
            <td title="${u.parity_differs ? 'the engine classes this unit by uid parity as the other half' : ''}">${u.half_name}${u.parity_differs ? '*' : ''}</td>
            <td title="stored file id ${u.file_idx}">${recLink(u.rec_name, u.uid)}</td>
            <td class="mono" data-sort-key="${u.local_pos}">${u.local_pos}</td><td class="mono" data-sort-key="${u.dur}">${u.dur}</td>
            <td class="mono" title="${u.f0_start_hz} / ${u.f0_mid_hz} / ${u.f0_end_hz} Hz (estimate)">${u.f0_start} ${u.f0_mid} ${u.f0_end}</td>
            <td class="mono">${ctx}</td>
            <td title="${u.after_hole ? 'cut before this unit: ' + u.gap_before_ms + ' ms jump in the audio' : ''}">${u.continues ? '\u2713' : (u.after_hole ? '\u2702' : '\u2013')}</td>
            <td class="mono">${u.context_cost ?? ''}</td><td class="play-cell"></td></tr>`;
    });
    info.innerHTML = html + '</tbody></table></div>' + pager(VIN.unitPage, d.total, 100, 'unit');
    info.querySelectorAll('tr[data-uid] .play-cell').forEach(td => td.appendChild(playBtn(`/api/vdb/unit_audio/${td.parentElement.dataset.uid}.wav`)));
    const read = () => { VIN.unitQ = { phone: document.getElementById('uq-phone').value, rec: document.getElementById('uq-rec').value.trim(),
        lo: document.getElementById('uq-lo').value, hi: document.getElementById('uq-hi').value, hole: document.getElementById('uq-hole').checked }; VIN.unitPage = 0; renderUnits(); };
    document.getElementById('uq-go').addEventListener('click', read);
    ['uq-rec', 'uq-lo', 'uq-hi'].forEach(id => document.getElementById(id).addEventListener('keydown', e => { if (e.key === 'Enter') read(); }));
    document.getElementById('uq-clear').addEventListener('click', () => { VIN.unitQ = {}; VIN.unitPage = 0; renderUnits(); });
    const st = { get page() { return VIN.unitPage; }, set page(v) { VIN.unitPage = v; } };
    wirePager('unit', st, renderUnits, d.total, 100);
}

// One unit, everything known about it. Reachable from every uid link and from the jump box.
async function openUnit(uid) {
    switchTab('vin-explorer');
    if (!window._vinLoaded) await loadVinExplorer();
    revealDetail('chunk-detail');
    document.querySelectorAll('#chunk-list li').forEach(l => l.classList.toggle('active', l.dataset.tag === 'unit'));
    window._chunk = vinChunks.find(c => c.tag === 'unit') || window._chunk;
    const info = document.getElementById('chunk-info');
    const u = await apiTry(`/api/vin/unit/${uid}`);
    if (u.error) { info.innerHTML = `<h3>unit ${uid}</h3><p>${esc(u.error)}</p>`; return; }
    const nb = x => x ? `${uidLink(x.uid)} ${esc(x.phone)}${x.half_name} <small>${esc(x.rec_name)}</small>` : '\u2013';
    let html = `<h3>unit ${u.uid} \u2014 ${esc(u.phone)} ${u.half_name === 'L' ? 'left' : 'right'} half</h3>
        <p class="chunk-meta"><a onclick="selectChunkByTag('unit')">\u2190 unit table</a> | previous ${nb(u.prev)} | next ${nb(u.next)}</p>
        <div class="chunk-grid">${stat(recLink(u.rec_name, u.uid), 'Recording (stored id ' + u.file_idx + ')')}${stat(u.local_pos + ' ms', 'Start')}${stat(u.dur + ' ms', 'Length')}
            ${stat(`${u.f0_start} ${u.f0_mid} ${u.f0_end}`, 'Stored pitch start / mid / end')}${stat(`${u.f0_start_hz} ${u.f0_mid_hz} ${u.f0_end_hz}`, 'about, in Hz')}</div>
        <div id="unit-play" class="table-controls"></div>
        <table class="mini"><tbody>
        <tr><td>recorded between</td><td class="mono">${u.ctx ? esc(u.ctx[0]) + ' ' + esc(u.ctx[1]) + ' _ ' + esc(u.ctx[2]) + ' ' + esc(u.ctx[3]) : 'not stored in this voice version'}</td></tr>
        <tr><td>continues the unit before</td><td>${u.continues ? 'yes: a join from ' + (u.uid - 1) + ' is free' : (u.after_hole ? `no: cut before it, the audio jumps ${u.gap_before_ms} ms` : 'no')}</td></tr>
        <tr><td>half</td><td>${u.half_name === 'L' ? 'left' : 'right'} (from the recording)${u.parity_differs ? '; the engine classes it by uid parity as the OTHER half' : ''}</td></tr>
        <tr><td>position labels</td><td class="mono">syl in phrase ${u.sp_syl_in_phrase}, syl type ${u.sp_syl_type}, word in phrase ${u.sp_word_in_phrase}, syl in word ${u.sp_syl_in_word}${u.phone_in_syl !== undefined ? ', phone in syl ' + u.phone_in_syl : ''}</td></tr>
        <tr><td>duration code / syllable-start byte / context cost</td><td class="mono">${u.dur_code} / ${u.syl_start} / ${u.context_cost ?? 'n/a'}</td></tr>
        <tr><td>join to the next unit</td><td>${u.join_next ? esc(u.join_next.verdict) : '\u2013'}</td></tr>
        </tbody></table>`;
    html += `<h4>Candidate lists holding this unit (${u.prsl.length})</h4>`;
    html += u.prsl.length ? '<table class="mini"><thead><tr><th>key</th><th>left</th><th>centre</th><th>right</th><th>rank</th><th>of</th></tr></thead><tbody>' +
        u.prsl.map(g => `<tr><td class="mono"><a onclick="openPrsl(${g.key})">${g.key}</a></td><td>${esc(g.left_name)}</td><td>${esc(g.center_name)}</td><td>${esc(g.right_name)}</td><td class="mono">${g.rank}</td><td class="mono">${g.n_candidates}</td></tr>`).join('') +
        '</tbody></table>' : '<p class="hint">In no list: the engine can only reach it by continuing from the unit before, or through a word / syllable span.</p>';
    html += `<h4>Word / syllable spans holding this unit (${u.spans.length})</h4>` + (u.spans.length ? spanTable(u.spans, true) : '<p class="hint">none</p>');
    html += '<h4>Stored join costs</h4><div id="unit-partners"><p class="hint">loading...</p></div>';
    info.innerHTML = html;
    const pl = document.getElementById('unit-play');
    pl.appendChild(playBtn(`/api/vdb/unit_audio/${u.uid}.wav`));
    pl.insertAdjacentHTML('beforeend', '<span class="hint">the unit</span>');
    pl.appendChild(playBtn(`/api/vdb/unit_audio/${u.uid}.wav?pad=250`));
    pl.insertAdjacentHTML('beforeend', '<span class="hint">with 250 ms either side</span>');
    const p = await apiJson(`/api/vin/hash/partners?uid=${u.uid}&limit=12`);
    const side = (rows) => rows.length ? rows.map(r => `${uidLink(r.uid)} ${esc(r.phone)} <b>${r.cost}</b> <small>${esc(r.rec_name)}</small>`).join('<br>') : '<span class="hint">none</span>';
    document.getElementById('unit-partners').innerHTML = `<div class="two-col"><div><p>followed by (${p.n_as_left} stored, cheapest first)</p>${side(p.as_left)}</div>
        <div><p>preceded by (${p.n_as_right} stored)</p>${side(p.as_right)}</div></div>`;
}

// ---- hash ----
async function renderHash() {
    const info = document.getElementById('chunk-info');
    const d = await apiJson('/api/vin/hash/stats');
    info.innerHTML = chunkHeader(window._chunk) + `<div class="chunk-grid">${stat(d.n_pairs.toLocaleString(), 'Stored pairs')}${stat(d.adjacent_pairs.toLocaleString(), 'of them uid, uid+1')}
        ${stat(d.zero_cost_pairs.toLocaleString(), 'Zero-cost pairs')}${stat(d.cost_median, 'Median cost')}${stat(d.cost_max, 'Highest cost')}${stat(d.n_rows.toLocaleString(), 'Rows')}${stat(d.n_cells.toLocaleString(), 'Cells')}</div>
        <p class="hint">A pair (left, right) is stored at cell rows[right] + left and counts only if that cell names right. A pair that is not stored costs ${d.missing_join_cost}.
        Consecutive units where the right one continues the left are free whatever is stored.</p>
        <div class="inline-form"><label>Left uid: <input id="hash-left" type="number" style="width:90px"></label>
            <label>Right uid: <input id="hash-right" type="number" style="width:90px"></label><button id="hash-go">Look up pair</button>
            <label style="margin-left:18px">All partners of uid: <input id="hash-uid" type="number" style="width:90px"></label><button id="hash-partners">List</button></div>
        <div id="hash-out"></div>`;
    const out = document.getElementById('hash-out');
    document.getElementById('hash-go').addEventListener('click', async () => {
        const l = document.getElementById('hash-left').value, r = document.getElementById('hash-right').value;
        if (l === '' || r === '') return;
        const x = await apiJson(`/api/vin/hash/lookup?left=${l}&right=${r}`);
        const who = u => u ? `${uidLink(u.uid)} ${esc(u.phone)}${u.half_name} in ${recLink(u.rec_name, u.uid)}` : 'no such unit';
        out.innerHTML = `<p><b>${esc(x.verdict)}</b></p><p>left: ${who(x.left_unit)}<br>right: ${who(x.right_unit)}</p>`;
    });
    document.getElementById('hash-partners').addEventListener('click', async () => {
        const u = document.getElementById('hash-uid').value;
        if (u === '') return;
        const p = await apiJson(`/api/vin/hash/partners?uid=${u}&limit=100`);
        const tab = rows => '<table class="mini"><thead><tr><th>uid</th><th>sound</th><th>cost</th><th>recording</th></tr></thead><tbody>' +
            rows.map(r => `<tr><td class="mono">${uidLink(r.uid)}</td><td>${phoneChip(r.phone)}</td><td class="mono">${r.cost}</td><td>${recLink(r.rec_name, r.uid)}</td></tr>`).join('') + '</tbody></table>';
        out.innerHTML = `<div class="two-col"><div><p>${u} followed by (${p.n_as_left})</p>${tab(p.as_left)}</div><div><p>${u} preceded by (${p.n_as_right})</p>${tab(p.as_right)}</div></div>`;
    });
}

// ---- prsl ----
async function renderPrsl() {
    const info = document.getElementById('chunk-info');
    const d = await apiJson('/api/vin/prsl/stats');
    const opts = '<option value="">any</option><option value="*">* (back-off)</option>' + d.halfphone_names.map(h => `<option value="${h.id}">${esc(h.name)} (${h.id})</option>`).join('');
    info.innerHTML = chunkHeader(window._chunk) + `<div class="chunk-grid">${stat(d.n_groups.toLocaleString(), 'Lists')}${stat(d.total_candidates.toLocaleString(), 'Candidates in all')}
        ${stat(d.avg_candidates, 'Average per list')}${stat(d.min_candidates, 'Shortest')}${stat(d.max_candidates.toLocaleString(), 'Longest')}</div>
        <p class="hint">key = left x 10000 + centre x 100 + right, each a half-phone id; id ${d.halfphone_names.length} (shown *) is "any" in the back-off lists. The order of a list is the order the engine scores it in.</p>
        <div class="inline-form"><label>Left <select id="prsl-l">${opts}</select></label><label>Centre <select id="prsl-c">${opts}</select></label>
            <label>Right <select id="prsl-r">${opts}</select></label><button id="prsl-go">Find</button>
            <label style="margin-left:14px">or key <input id="prsl-key" type="number" style="width:100px"></label><button id="prsl-key-go">Open</button>
            <label style="margin-left:14px">or lists holding uid <input id="prsl-uid" type="number" style="width:90px"></label><button id="prsl-uid-go">Find</button></div>
        <div id="prsl-out"></div>`;
    const out = document.getElementById('prsl-out');
    const groups = gs => '<table class="mini sortable"><thead><tr><th data-sort="number">key</th><th>left</th><th>centre</th><th>right</th><th data-sort="number">candidates</th>' + (gs[0] && gs[0].rank !== undefined ? '<th>rank</th>' : '') + '</tr></thead><tbody>' +
        gs.map(g => `<tr><td class="mono"><a onclick="openPrsl(${g.key})">${g.key}</a></td><td>${esc(g.left_name)}</td><td>${esc(g.center_name)}</td><td>${esc(g.right_name)}</td><td class="mono">${g.n_candidates}</td>${g.rank !== undefined ? `<td class="mono">${g.rank}</td>` : ''}</tr>`).join('') + '</tbody></table>';
    document.getElementById('prsl-go').addEventListener('click', async () => {
        const v = id => document.getElementById(id).value;
        if (v('prsl-c') === '') { out.innerHTML = '<p class="hint">pick a centre half-phone</p>'; return; }
        const x = await apiTry(`/api/vin/prsl/lookup?left=${encodeURIComponent(v('prsl-l'))}&center=${encodeURIComponent(v('prsl-c'))}&right=${encodeURIComponent(v('prsl-r'))}`);
        if (x.error) { out.innerHTML = `<p>${esc(x.error)}</p>`; return; }
        if (x.groups) out.innerHTML = `<p>${x.total} lists${x.total > x.groups.length ? ', first ' + x.groups.length + ' shown' : ''}</p>` + groups(x.groups);
        else showPrslGroup(x, out);
    });
    document.getElementById('prsl-key-go').addEventListener('click', () => { const k = document.getElementById('prsl-key').value; if (k !== '') openPrsl(+k); });
    document.getElementById('prsl-uid-go').addEventListener('click', async () => {
        const u = document.getElementById('prsl-uid').value;
        if (u === '') return;
        const x = await apiJson(`/api/vin/prsl/lookup?uid=${u}`);
        out.innerHTML = x.groups.length ? `<p>unit ${uidLink(+u)} is in ${x.groups.length} lists</p>` + groups(x.groups) : `<p>unit ${u} is in no list</p>`;
    });
    if (window._prslOpen !== undefined) { const k = window._prslOpen; window._prslOpen = undefined; openPrsl(k); }
}

function showPrslGroup(x, out) {
    if (!x.candidates) { out.innerHTML = `<p>no list for key ${x.key} (${esc(x.left_name)} | ${esc(x.center_name)} | ${esc(x.right_name)})</p>`; return; }
    out.innerHTML = `<p><b>${esc(x.left_name)} | ${esc(x.center_name)} | ${esc(x.right_name)}</b> key ${x.key}: ${x.n_candidates} candidates${x.n_candidates > x.detail.length ? ', first ' + x.detail.length + ' shown' : ''}</p>
        <div class="table-wrap" style="max-height:44vh"><table class="sortable"><thead><tr><th data-sort="number">rank</th><th data-sort="number">uid</th><th>sound</th><th data-sort="string">recording</th><th data-sort="number">dur</th><th data-sort="number">pitch</th><th>play</th></tr></thead><tbody>` +
        x.detail.map(c => `<tr data-uid="${c.uid}"><td class="mono">${c.rank}</td><td class="mono">${uidLink(c.uid)}</td><td>${phoneChip(c.phone)}</td><td>${recLink(c.rec_name, c.uid)}</td><td class="mono">${c.dur}</td><td class="mono">${c.f0_mid}</td><td class="play-cell"></td></tr>`).join('') + '</tbody></table></div>';
    out.querySelectorAll('tr[data-uid] .play-cell').forEach(td => td.appendChild(playBtn(`/api/vdb/unit_audio/${td.parentElement.dataset.uid}.wav`)));
}

async function openPrsl(key) {
    if (!document.getElementById('prsl-out')) { window._prslOpen = key; selectChunkByTag('prsl'); return; }
    showPrslGroup(await apiJson(`/api/vin/prsl/lookup?key=${key}`), document.getElementById('prsl-out'));
}

// ---- ccos ----
async function renderCcos() {
    const info = document.getElementById('chunk-info');
    const d = await apiJson('/api/vin/ccos');
    const slots = ['2 before', '1 before', '1 after', '2 after'];
    info.innerHTML = chunkHeader(window._chunk) + `<div class="chunk-grid">${stat(d.n_labels, 'Sounds')}${stat(d.n_halfphone_classes, 'Half-phone classes')}${stat(d.n_slots, 'Context slots')}
        ${stat((d.n_halfphone_classes * d.n_slots).toLocaleString(), 'Tables')}${stat(fmtBytes(d.data_size), d.data_size === d.expected_size ? 'Data (size as expected)' : 'Data (UNEXPECTED size)')}</div>
        <p class="hint">${esc(d.description)}</p>
        <div class="inline-form"><label>Sound <select id="ccos-ph">${d.labels.map((l, i) => `<option value="${i}">${esc(l || '(empty)')}</option>`).join('')}</select></label>
            <label>Half <select id="ccos-half"><option value="0">left</option><option value="1">right</option></select></label>
            <label>Neighbour slot <select id="ccos-slot">${slots.map((s, i) => `<option value="${i}">${i}: ${s}</option>`).join('')}</select></label>
            <span class="hint">slot order is the stored order; the names are my reading of it</span></div>
        <div id="ccos-out"></div>`;
    const draw = async () => {
        const hp = +document.getElementById('ccos-ph').value + (+document.getElementById('ccos-half').value) * d.n_labels;
        const m = await apiJson(`/api/vin/ccos/matrix?hp=${hp}&slot=${document.getElementById('ccos-slot').value}`);
        const n = m.labels.length, mx = Math.max(...m.matrix.flat()) || 1, c = 13;
        let svg = `<svg width="${(n + 2) * c + 20}" height="${(n + 2) * c + 20}" class="ccos-svg">`;
        m.labels.forEach((l, i) => {
            svg += `<text x="${(i + 2) * c + c / 2}" y="${c * 1.5}" font-size="8" text-anchor="middle" class="svg-label">${esc(l)}</text>
                    <text x="${c * 1.7}" y="${(i + 2) * c + c * 0.75}" font-size="8" text-anchor="end" class="svg-label">${esc(l)}</text>`;
            m.matrix[i].forEach((v, j) => {
                svg += `<rect x="${(j + 2) * c}" y="${(i + 2) * c}" width="${c - 1}" height="${c - 1}" fill="hsl(${200 - 200 * v / mx},55%,${18 + 34 * v / mx}%)"><title>${esc(l)} vs ${esc(m.labels[j])}: ${v}</title></rect>`;
            });
        });
        document.getElementById('ccos-out').innerHTML = `<p>${esc(m.phone)} ${m.half}, slot ${m.slot}: raw values 0 to ${mx.toFixed(3)} (hover a cell)</p>` + svg + '</svg>';
    };
    ['ccos-ph', 'ccos-half', 'ccos-slot'].forEach(id => document.getElementById(id).addEventListener('change', draw));
    draw();
}

// ---- ckls: the spans themselves ----
function spanTable(items, withGroup) {
    return `<div class="table-wrap" style="max-height:50vh"><table class="sortable"><thead><tr>${withGroup ? '<th>group</th>' : ''}<th data-sort="number">#</th><th data-sort="string">text</th>
        <th data-sort="string">sounds</th><th data-sort="number">first uid</th><th data-sort="number">last uid</th><th data-sort="number">units</th>
        <th data-sort="string">recording</th><th data-sort="number">at ms</th><th data-sort="number">ms</th><th title="every unit continues the one before">whole</th><th>play</th></tr></thead><tbody>` +
        items.map(r => `<tr data-a="${r.span_start}" data-z="${r.span_end}">${withGroup ? `<td>${esc(r.group)}</td>` : ''}<td class="mono">${r.seq}</td><td><b>${esc(r.text)}</b></td><td class="mono">${esc(r.phones || '')}</td>
            <td class="mono">${uidLink(r.span_start)}</td><td class="mono">${uidLink(r.span_end)}</td><td class="mono">${r.n_units ?? ''}</td><td>${recLink(r.filename, r.span_start)}</td>
            <td class="mono">${r.start_ms ?? ''}</td><td class="mono">${r.dur_ms ?? ''}</td><td>${r.whole === undefined ? '' : (r.whole ? '\u2713' : '\u2702')}</td><td class="play-cell"></td></tr>`).join('') + '</tbody></table></div>';
}

function wireSpanPlay(root) {
    root.querySelectorAll('tr[data-a] .play-cell').forEach(td => {
        const tr = td.parentElement;
        td.appendChild(playBtn(`/api/vdb/span_audio/${tr.dataset.a}-${tr.dataset.z}.wav`));
    });
}

async function renderCkls() {
    const info = document.getElementById('chunk-info');
    const st = VIN.ckls;
    const q = document.getElementById('ckls-q')?.value || '', rec = document.getElementById('ckls-rec')?.value || '', uid = document.getElementById('ckls-uid')?.value || '';
    let url = `/api/vin/ckls?page=${st.page}&per_page=${PER}&q=${encodeURIComponent(q)}&rec=${encodeURIComponent(rec)}`;
    if (st.group) url += `&group=${encodeURIComponent(st.group)}`;
    if (uid !== '') url += `&uid=${uid}`;
    const d = await apiJson(url);
    st.group = d.group;
    let html = chunkHeader(window._chunk) + `<p class="hint">Each record is one recorded word or syllable the engine may use whole: its text, the first and last unit (inclusive), and the recording.
        <b>cklx</b> is only the index from text to these records.</p><div class="table-controls">`;
    Object.entries(d.groups).forEach(([g, n]) => { html += `<button class="${g === d.group ? 'on' : ''}" data-g="${esc(g)}">${esc(g)} (${n.toLocaleString()})</button>`; });
    html += `<input id="ckls-q" type="text" placeholder="text contains..." value="${esc(q)}" style="width:150px">
        <input id="ckls-rec" type="text" placeholder="recording: name, id:N, #N" value="${esc(rec)}" style="width:190px">
        <input id="ckls-uid" type="number" placeholder="holds uid" value="${esc(uid)}" style="width:100px"><button id="ckls-go">Filter</button></div>`;
    info.innerHTML = html + spanTable(d.items, false) + pager(st.page, d.total, PER, 'ckls');
    wireSpanPlay(info);
    info.querySelectorAll('button[data-g]').forEach(b => b.addEventListener('click', () => { st.group = b.dataset.g; st.page = 0; renderCkls(); }));
    const go = () => { st.page = 0; renderCkls(); };
    document.getElementById('ckls-go').addEventListener('click', go);
    ['ckls-q', 'ckls-rec', 'ckls-uid'].forEach(id => document.getElementById(id).addEventListener('keydown', e => { if (e.key === 'Enter') go(); }));
    wirePager('ckls', st, renderCkls, d.total, PER);
}

// ---- cklx: text -> records ----
async function renderCklx() {
    const info = document.getElementById('chunk-info');
    const st = VIN.cklx;
    const q = document.getElementById('cklx-search')?.value || '';
    let url = `/api/vin/cklx?page=${st.page}&per_page=${PER}&q=${encodeURIComponent(q)}`;
    if (st.group) url += `&group=${encodeURIComponent(st.group)}`;
    const d = await apiTry(url);
    if (d.error) { info.innerHTML = chunkHeader(window._chunk) + `<p>${esc(d.error)}</p>`; return; }
    st.group = d.group;
    let html = chunkHeader(window._chunk) + '<div class="table-controls">';
    d.groups.forEach(g => { html += `<button class="${g === d.group ? 'on' : ''}" data-g="${esc(g)}">${esc(g)} (${(d.group_counts[g] || 0).toLocaleString()})</button>`; });
    html += `<input id="cklx-search" type="text" placeholder="text contains..." value="${esc(q)}" style="width:170px;margin-left:auto"><button id="cklx-go">Search</button></div>
        <div class="table-wrap" style="max-height:56vh"><table class="sortable"><thead><tr><th data-sort="string">text</th><th data-sort="number">occurrences</th><th>where (first 40)</th></tr></thead><tbody>`;
    d.items.forEach(e => {
        html += `<tr><td><b>${esc(e.key)}</b></td><td class="mono" data-sort-key="${e.posting_count}">${e.posting_count}</td><td class="occ">` +
            e.occurrences.map(o => `<span class="occ-item" title="record ${o.seq}, units ${o.span_start}-${o.span_end}${o.whole === false ? ', has a cut inside' : ''}">${recLink(o.filename, o.span_start)}${o.whole === false ? '\u2702' : ''}</span>`).join(' ') + '</td></tr>';
    });
    info.innerHTML = html + '</tbody></table></div>' + pager(st.page, d.total, PER, 'cklx');
    info.querySelectorAll('button[data-g]').forEach(b => b.addEventListener('click', () => { st.group = b.dataset.g; st.page = 0; renderCklx(); }));
    const go = () => { st.page = 0; renderCklx(); };
    document.getElementById('cklx-go').addEventListener('click', go);
    document.getElementById('cklx-search').addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
    wirePager('cklx', st, renderCklx, d.total, PER);
}

// ---- f0tr / durt: summary here, the picture on the Trees tab ----
async function renderTreeChunk(chunk) {
    const info = document.getElementById('chunk-info');
    const d = await apiJson(`/api/vin/tree_summary/${chunk.tag}`);
    const isDur = chunk.tag === 'durt';
    let html = chunkHeader(chunk) + `<div class="chunk-grid">${stat(d.trees.length, isDur ? 'Trees (one per sound)' : 'Tree')}${stat(d.n_questions, 'Questions')}
        ${stat(d.trees.reduce((a, t) => a + t.n_leaves, 0).toLocaleString(), 'Leaves in all')}${stat(Math.max(...d.trees.map(t => t.depth)), 'Deepest path')}</div>
        <p class="hint">${isDur ? 'Each leaf is a target length for a sound in a given context' : 'Each leaf is a target pitch'}: a yes / no question at every branch, a mean and a variance at every leaf.</p>
        <h4>Trees</h4><div class="table-wrap" style="max-height:30vh"><table class="sortable"><thead><tr><th data-sort="number">#</th>${isDur ? '<th data-sort="string">sound</th>' : ''}
            <th data-sort="number">nodes</th><th data-sort="number">leaves</th><th data-sort="number">depth</th><th data-sort="number">lowest leaf</th><th data-sort="number">highest leaf</th><th>draw</th></tr></thead><tbody>`;
    d.trees.forEach(t => {
        html += `<tr><td class="mono">${t.tree_idx}</td>${isDur ? `<td>${esc(t.phone)}</td>` : ''}<td class="mono">${t.n_nodes}</td><td class="mono">${t.n_leaves}</td><td class="mono">${t.depth}</td>
            <td class="mono">${t.leaf_min ?? ''}</td><td class="mono">${t.leaf_max ?? ''}</td><td><button class="play-btn" title="Draw on the Trees tab" onclick="showTree('${chunk.tag}', '${esc(t.phone)}')">\u279C</button></td></tr>`;
    });
    html += `</tbody></table></div><h4>Questions (${d.n_questions}) and how many branches ask each</h4>
        <div class="table-controls"><input id="tq" type="text" placeholder="question contains..." style="width:220px"></div>
        <div class="table-wrap" style="max-height:34vh"><table class="sortable" id="tq-table"><thead><tr><th data-sort="number">#</th><th data-sort="string">question</th><th data-sort="number">branches</th></tr></thead><tbody>` +
        d.questions.map(q => `<tr><td class="mono">${q.idx}</td><td class="mono">${esc(q.text)}</td><td class="mono" data-sort-key="${q.uses}">${q.uses}</td></tr>`).join('') + '</tbody></table></div>';
    if (d.labels.length) html += `<h4>Value labels (${d.labels.length})</h4><p class="mono small">${d.labels.map(esc).join(' \u00b7 ')}</p>`;
    info.innerHTML = html;
    document.getElementById('tq').addEventListener('input', e => {
        const s = e.target.value.toLowerCase();
        document.querySelectorAll('#tq-table tbody tr').forEach(tr => { tr.hidden = s && !tr.children[1].textContent.toLowerCase().includes(s); });
    });
}

function showTree(tag, phone) {
    switchTab('trees');
    const btn = document.querySelector(`.tree-tab[data-tree="${tag}"]`);
    if (btn) btn.click();
    if (tag === 'durt' && phone) {
        const sel = document.getElementById('durt-phone-select');
        const pick = () => { if ([...sel.options].some(o => o.value === phone)) { sel.value = phone; sel.dispatchEvent(new Event('change')); return true; } return false; };
        if (!pick()) setTimeout(pick, 600);
    }
}
