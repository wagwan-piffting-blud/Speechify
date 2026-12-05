/* Voice tab (what the folder holds) and VCF tab (the voice's selector weights and cost matrices) */

async function loadVoiceFiles() {
    window._voiceLoaded = true;
    const box = document.getElementById('voice-files-body');
    const [o, st] = await Promise.all([voiceInfo(), fetch('/api/synth/stream/status').then(r => r.json()).catch(() => ({}))]);
    const stat = (v, l) => `<div class="chunk-stat"><span class="stat-val">${v}</span><span class="stat-label">${l}</span></div>`;
    let html = `<h3>${esc(o.lang)} / ${esc(o.name)}</h3>
        <div class="chunk-grid">${stat(o.n_units.toLocaleString(), 'Units')}${stat(o.n_recordings.toLocaleString(), 'Recordings')}${stat(o.n_labels, 'Sounds')}
            ${stat(o.n_holes.toLocaleString(), 'Cuts inside recordings')}${stat('v' + o.unit_version, 'Unit record version')}${stat(esc(o.version || '-'), 'Format version')}</div>
        <p class="hint">Sounds of this voice: <span class="mono">${o.labels.filter(x => x).map(esc).join(' ')}</span></p>
        <p class="hint">Synthesis tracing on this machine: <b>${esc(st.available ? (st.how || 'spfy') : (st.hint || 'not available'))}</b></p>
        <h4>Files in the folder</h4><table class="mini"><thead><tr><th>file</th><th>size</th><th>what it is</th></tr></thead><tbody>`;
    o.files.forEach(f => {
        html += `<tr><td class="mono">${esc(f.file)}${f.default ? ' <small>(used for the waveforms)</small>' : ''}</td><td class="mono">${fmtBytes(f.size)}</td><td>${esc(f.what || '')}</td></tr>`;
    });
    html += '</tbody></table>';
    if (o.info && o.info.fields) {
        html += '<h4>Stamped into the unit index</h4>' + Object.entries(o.info.fields).map(([k, v]) => `<div class="kv"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join('');
    }
    if (o.manifest) html += `<h4>voice.json</h4><pre class="chunk-pre">${esc(JSON.stringify(o.manifest, null, 2))}</pre>`;
    box.innerHTML = html;
}

async function loadVcf() {
    window._vcfLoaded = true;
    const box = document.getElementById('vcf-body');
    const d = await apiTry('/api/vcf');
    if (d.error) { box.innerHTML = `<p class="placeholder">${esc(d.error)}</p>`; return; }
    let html = `<h3>${esc(d.file)}</h3><p class="chunk-meta">${fmtBytes(d.size)} on disk, stored as a nibble cipher (two bytes per character); shown decoded. Read-only here: edit copies with vcf_editor.py.</p>
        <div class="table-controls"><input id="vcf-q" type="text" placeholder="parameter contains..." style="width:240px">
            <button id="vcf-raw-btn">Show decoded XML</button></div>
        <h4>Values (${d.scalars.length})</h4><div class="table-wrap" style="max-height:44vh"><table class="sortable" id="vcf-scalars"><thead><tr>
            <th data-sort="string">parameter</th><th data-sort="number">value</th></tr></thead><tbody>` +
        d.scalars.map(s => `<tr><td class="mono">${esc(s.name)}</td><td class="mono" data-sort-key="${esc(s.value)}">${esc(s.value)}</td></tr>`).join('') + '</tbody></table></div>';
    d.lists.forEach(l => {
        html += `<h4>${esc(l.name)}</h4><table class="mini"><tbody>` + l.values.map(x => `<tr><td class="mono">${esc(x.name)}</td><td class="mono">${esc(x.value)}</td></tr>`).join('') + '</tbody></table>';
    });
    html += `<h4>Cost matrices (${d.matrices.length})</h4><p class="hint">Row = what the target asks for, column = the label stored on the candidate unit (the four position bytes of the unit record index these columns). Cell = cost added.</p>`;
    d.matrices.forEach(m => {
        const nums = m.rows.flatMap(r => r.values.map(Number)).filter(x => !isNaN(x));
        const mx = Math.max(...nums, 1);
        html += `<h4 class="mono">${esc(m.name)}</h4><div class="table-wrap"><table class="matrix"><thead><tr><th></th>${m.cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>` +
            m.rows.map(r => `<tr><th>${esc(r.row)}</th>` + r.values.map(v => {
                const x = Number(v);
                const a = isNaN(x) ? 0 : Math.min(x / mx, 1);
                return `<td class="mono" style="background:color-mix(in srgb, var(--err) ${(a * 55).toFixed(1)}%, transparent)">${esc(v)}</td>`;
            }).join('') + '</tr>').join('') + '</tbody></table></div>';
    });
    html += `<pre id="vcf-raw" class="chunk-pre" hidden>${esc(d.xml)}</pre>`;
    box.innerHTML = html;
    document.getElementById('vcf-q').addEventListener('input', e => {
        const s = e.target.value.toLowerCase();
        document.querySelectorAll('#vcf-scalars tbody tr').forEach(tr => { tr.hidden = s && !tr.children[0].textContent.toLowerCase().includes(s); });
    });
    document.getElementById('vcf-raw-btn').addEventListener('click', () => {
        const el = document.getElementById('vcf-raw');
        el.hidden = !el.hidden;
        if (!el.hidden) el.scrollIntoView({ block: 'start' });
    });
}
