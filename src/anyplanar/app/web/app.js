// anyplanar app: drop a model -> see what prints smooth -> "Make it smooth" -> open in Bambu Studio.
import { Viewer } from './viewer.js';

const TOKEN = document.querySelector('meta[name="anyplanar-token"]').content;
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const isSliced = (name) => /\.gcode(\.3mf)?$/i.test(name);
const isModel = (name) => /\.(3mf|stl|obj)$/i.test(name) && !isSliced(name);

const S = {
  status: null,        // /api/status
  job: null,           // job.json of the open model
  busy: false,
  paths: null,         // toolpath data of the finished file
  scaleLock: {},       // job id -> X, Y and Z sized together (true) or each on its own
};
let viewer = null;

// ------------------------------------------------------------------------------------------
// server
// ------------------------------------------------------------------------------------------
class ApiError extends Error {
  constructor(msg, code) { super(msg); this.code = code; }
}

async function api(path, { method = 'GET', json, body, headers = {} } = {}) {
  const h = { 'X-Anyplanar-Token': TOKEN, ...headers };
  if (json !== undefined) { h['Content-Type'] = 'application/json'; body = JSON.stringify(json); }
  let res;
  try {
    res = await fetch(path, { method, headers: h, body });
  } catch (e) {
    throw new ApiError('anyplanar stopped running. Close this window and open anyplanar again.');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(data.error || `Error ${res.status}`, data.code);
  return data;
}

async function runTask(start, onProgress) {
  let t = await start;
  while (t.state === 'running') {
    onProgress && onProgress(t);
    await sleep(350);
    t = await api(`/api/tasks/${t.id}`);
  }
  onProgress && onProgress(t);
  if (t.state === 'error') throw new ApiError(t.error, t.code);
  return t.result;
}

function upload(path, file) {
  return api(path, { method: 'POST', body: file, headers: { 'X-Filename': encodeURIComponent(file.name), 'Content-Type': 'application/octet-stream' } });
}

const fileUrl = (jobId, kind) => `/api/jobs/${jobId}/download/${kind}?t=${encodeURIComponent(TOKEN)}`;

// ------------------------------------------------------------------------------------------
// small UI helpers
// ------------------------------------------------------------------------------------------
let toastTimer = null;
function toast(msg, ms = 4500) {
  const el = $('#toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), ms);
}

function showScreen(name) {
  $('#screen-start').hidden = name !== 'start';
  $('#screen-work').hidden = name !== 'work';
  $('#btn-home').hidden = name !== 'work';
  if (name === 'work' && !viewer) viewer = new Viewer($('#viewer'));
}

function viewerBusy(msg) {
  const el = $('#viewer-busy');
  el.hidden = !msg;
  if (msg) $('span', el).textContent = msg;
}

const ICON = {
  check: '<svg viewBox="0 0 24 24"><path d="M5 12.5 10 17l9-10"/></svg>',
  open: '<svg viewBox="0 0 24 24"><path d="M14 4h6v6"/><path d="M20 4 11 13"/><path d="M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/></svg>',
  folder: '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  save: '<svg viewBox="0 0 24 24"><path d="M12 4v11m0 0-4-4m4 4 4-4"/><path d="M5 19h14"/></svg>',
  wand: '<svg viewBox="0 0 24 24"><path d="m4 20 11-11"/><path d="m14 4 1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/><path d="m19 11 .7 1.3 1.3.7-1.3.7L19 15l-.7-1.3-1.3-.7 1.3-.7z"/></svg>',
  stairs: '<svg viewBox="0 0 24 24"><path d="M3 20h18"/><path d="M3 20v-3h4v-3h4v-3h4V8h4V4"/></svg>',
  lock: '<svg viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>',
  unlock: '<svg viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 7.6-1.8"/></svg>',
};

// numbers as people write them: no trailing zeros; sizes over 20 mm in whole millimetres
const fmtNum = (v, digits) => String(Number(Number(v).toFixed(digits)));
const fmtMM = (v) => (v >= 20 ? String(Math.round(v)) : fmtNum(v, 1));
const fmtSize = (a) => a.map(fmtMM).join(' × ');
const SAMPLE_ICON = {
  wave: '<svg viewBox="0 0 24 24"><path d="M2 15c3 0 3-5 6-5s3 5 6 5 3-5 6-5"/><path d="M2 20h20"/></svg>',
  dome: '<svg viewBox="0 0 24 24"><path d="M3 19c0-6 4-10 9-10s9 4 9 10"/><path d="M2 19h20"/></svg>',
  rim: '<svg viewBox="0 0 24 24"><ellipse cx="12" cy="12" rx="9" ry="6"/><ellipse cx="12" cy="12" rx="5" ry="2.8"/></svg>',
  ramp: '<svg viewBox="0 0 24 24"><path d="M3 19h18V8z"/></svg>',
  slope_steps: '<svg viewBox="0 0 24 24"><path d="M2 19h6v-2z"/><path d="M9 19h6v-5z"/><path d="M16 19h6v-9z"/></svg>',
  corrugated: '<svg viewBox="0 0 24 24"><path d="M2 14c1 0 1-3 2.5-3S6 14 7.5 14 9 11 10.5 11 12 14 13.5 14 15 11 16.5 11 18 14 19.5 14 21 11 22 11"/><path d="M2 19h20"/></svg>',
};

// ------------------------------------------------------------------------------------------
// start screen
// ------------------------------------------------------------------------------------------
async function refreshStatus() {
  S.status = await api('/api/status');
  const pill = $('#slicer-pill');
  const sl = S.status.slicer;
  pill.classList.toggle('ok', !!sl);
  pill.classList.toggle('missing', !sl);
  $('.label', pill).textContent = sl ? `${sl.label} ready` : 'Bambu Studio not found';
  pill.title = sl ? `Slicing with ${sl.path}` : 'Click to choose where Bambu Studio is installed';
  document.body.classList.toggle('desktop', !!S.status.desktop && !!window.pywebview);

  $('#sample-list').innerHTML = S.status.samples.map((s) =>
    `<button type="button" class="chip" data-sample="${esc(s.id)}" title="${esc(s.description)}">${SAMPLE_ICON[s.id] || ''}${esc(s.label)}</button>`).join('');

  const recent = S.status.recent || [];
  $('#recent').hidden = recent.length === 0;
  $('#recent-list').innerHTML = recent.map((r) => {
    const when = r.created ? new Date(r.created * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';
    const badge = r.status === 'done' ? '<span class="badge done">Ready to print</span>'
      : r.status === 'failed' ? '<span class="badge failed">Didn’t finish</span>'
        : r.smooth_percent != null ? `<span class="badge">${r.smooth_percent}% smooth</span>` : '';
    return `<button type="button" class="recent-item" data-job="${esc(r.id)}"><span class="name">${esc(r.name)}</span>${badge}<span class="meta">${esc(when)}</span></button>`;
  }).join('');
}

// ------------------------------------------------------------------------------------------
// opening models and sliced files
// ------------------------------------------------------------------------------------------
async function openFile(file) {
  if (!file || S.busy) return;
  if (isSliced(file.name)) return importSliced(file);
  if (!isModel(file.name)) {
    toast('anyplanar opens 3MF, STL and OBJ models (and sliced .gcode.3mf files made from them).');
    return;
  }
  await withJobLoading(file.name, () => upload('/api/jobs', file));
}

async function openSample(id) {
  if (S.busy) return;
  const label = (S.status.samples.find((s) => s.id === id) || {}).label || id;
  await withJobLoading(label, () => api(`/api/samples/${id}`, { method: 'POST' }));
}

async function withJobLoading(name, create) {
  S.busy = true;
  S.paths = null;
  showScreen('work');
  viewer.clearPaths();
  setViewTabs(false);
  renderBusy({ title: `Opening ${name}`, steps: null, message: 'Reading the model…', overall: 0.03 });
  viewerBusy('Reading the model…');
  try {
    S.job = await create();
    S.busy = false;
    await analyze({});
  } catch (e) {
    S.busy = false;
    viewerBusy(null);
    renderError(e, { back: true });
  }
}

async function openRecent(id) {
  if (S.busy) return;
  try {
    S.job = await api(`/api/jobs/${id}`);
  } catch (e) { toast(e.message); return; }
  showScreen('work');
  viewer.clearPaths();
  setViewTabs(false);
  if (!S.job.analysis) return analyze({});
  await loadPreview();
  if (S.job.status === 'done') { renderDone(); loadPaths(); } else renderReview();
}

async function loadPreview() {
  viewerBusy('Drawing the model…');
  try {
    const p = await api(`/api/jobs/${S.job.id}/preview`);
    viewer.showModel(p);
    $('#legend').hidden = false;
  } finally { viewerBusy(null); }
}

async function analyze(changes) {
  S.busy = true;
  const first = !S.job.analysis;
  renderBusy({ title: first ? 'Looking at your model' : 'Updating', steps: null, message: 'Checking what the print head can reach…', overall: 0.02 });
  if (first) viewerBusy('Checking what the print head can reach…');
  try {
    const r = await runTask(api(`/api/jobs/${S.job.id}/analyze`, { method: 'POST', json: changes }),
      (t) => updateBusy(t));
    S.job = r.job;
    S.busy = false;
    await loadPreview();
    renderReview();
  } catch (e) {
    S.busy = false;
    viewerBusy(null);
    renderError(e, { back: true });
  }
}

// ------------------------------------------------------------------------------------------
// panel: review
// ------------------------------------------------------------------------------------------
function ring(pct) {
  const r = 30, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, pct)) / 100 * c;
  return `<div class="ring"><svg viewBox="0 0 74 74"><circle class="track" cx="37" cy="37" r="${r}"/><circle class="val" cx="37" cy="37" r="${r}" stroke-dasharray="${v} ${c}"/></svg><b><span>${pct}%<small>smooth</small></span></b></div>`;
}

function renderReview() {
  const j = S.job, a = j.analysis, o = j.options || S.status.defaults;
  const size = fmtSize(a.model_size_mm || a.size_mm || j.size_mm || []);
  const flat = a.verdict === 'flat';
  const notes = [...(a.notes || [])];
  if (a.rotation_deg) notes.unshift(`Turned ${Math.round(a.rotation_deg)}° on the plate so the print head has more room. Bambu Studio will show it the same way.`);
  const slicer = S.status.slicer;
  const plates = S.status.plate_types.map((p) => `<option ${p === o.plate_type ? 'selected' : ''}>${esc(p)}</option>`).join('');
  const fils = S.status.filaments || [];
  const fil = fils.find((f) => f.id === o.filament) || fils[0];
  const filOptions = fils.map((f) => `<option value="${esc(f.id)}" ${fil && f.id === fil.id ? 'selected' : ''}>${esc(f.label)}</option>`).join('');

  $('#panel').innerHTML = `
    <div class="file-head"><div class="file-name" title="${esc(j.filename)}">${esc(j.name)}</div><div class="file-size">${esc(size)} mm</div></div>
    <div class="verdict ${esc(a.verdict)}">
      ${flat ? '' : ring(a.smooth_percent)}
      <div><h3>${esc(a.headline)}</h3><p>${esc(a.detail)}</p></div>
    </div>
    ${notes.length ? `<ul class="notes">${notes.map((n) => `<li class="${j.unit_warning && n === j.unit_warning ? 'warn' : ''}">${esc(n)}</li>`).join('')}</ul>` : ''}
    ${flat ? '' : `<div class="facts">
      <div class="fact"><b>${a.layers_bent}</b><span>curved layers</span></div>
      <div class="fact"><b>${a.top_relief_mm} mm</b><span>height of the curved top</span></div>
      <div class="fact"><b>${Math.round(a.max_slope_deg)}°</b><span>steepest slope</span></div>
    </div>`}
    <div class="group">
      <div class="group-title">Settings</div>
      ${sizeControl(j, o)}
      <div class="opt">
        <div class="opt-text"><b>Room around the print head</b><small>${o.safety === 'careful' ? 'Careful keeps 1 mm extra. Best until you know your printer.' : 'Standard keeps 0.5 mm extra and reaches a bit more.'}</small></div>
        <div class="seg" role="group" aria-label="Room around the print head">
          <button type="button" data-safety="careful" class="${o.safety === 'careful' ? 'on' : ''}">Careful</button>
          <button type="button" data-safety="standard" class="${o.safety === 'standard' ? 'on' : ''}">Standard</button>
        </div>
      </div>
      <div class="opt">
        <div class="opt-text"><b>Turn for the best result</b><small>Rotates the part on the plate if that lets more of the top print smooth.</small></div>
        <label class="switch"><input type="checkbox" data-opt="auto_rotate" ${o.auto_rotate ? 'checked' : ''} aria-label="Turn for the best result"><i></i></label>
      </div>
      <div class="opt">
        <div class="opt-text"><b>Polish steep edges</b><small>Fine Z tweaks that soften the steps on the orange areas.</small></div>
        <label class="switch"><input type="checkbox" data-opt="polish_edges" ${o.polish_edges ? 'checked' : ''} aria-label="Polish steep edges"><i></i></label>
      </div>
      <div class="opt">
        <div class="opt-text"><b>Iron the top</b><small>${IRONING_HELP[o.ironing] || IRONING_HELP.off}</small></div>
        <div class="seg" role="group" aria-label="Iron the top">
          ${['off', 'grip', 'smooth'].map((m) => `<button type="button" data-ironing="${m}" class="${o.ironing === m ? 'on' : ''}">${m[0].toUpperCase() + m.slice(1)}</button>`).join('')}
        </div>
      </div>
      ${fils.length ? `<div class="opt opt-wrap">
        <div class="opt-text"><b>Filament</b></div>
        <select data-opt="filament" aria-label="Filament">${filOptions}</select>
        <small class="opt-help">${esc(fil ? fil.help : '')}</small>
      </div>` : ''}
      <div class="opt">
        <div class="opt-text"><b>Plate</b></div>
        <select data-opt="plate_type" aria-label="Plate">${plates}</select>
      </div>
      <details class="more">
        <summary>More settings</summary>
        <div class="group">
          <div class="opt">
            <div class="opt-text"><b>Infill</b><small>How solid the inside is.</small></div>
            <div class="infill"><input type="range" min="0" max="100" step="5" value="${o.infill_percent}" data-opt="infill_percent" aria-label="Infill"><output>${o.infill_percent}%</output></div>
          </div>
          <div class="opt">
            <div class="opt-text"><b>Supports</b><small>For overhangs underneath the part.</small></div>
            <label class="switch"><input type="checkbox" data-opt="supports" ${o.supports ? 'checked' : ''} aria-label="Supports"><i></i></label>
          </div>
          <div class="opt">
            <div class="opt-text"><b>Top skin</b><small>How deep the top is solid, in even layers along the surface. Thinner is softer.</small></div>
            ${slider('top_skin_mm', o.top_skin_mm, 0.4, 3, 0.1, ' mm', 'Top skin')}
          </div>
          <div class="opt">
            <div class="opt-text"><b>Top lines down the slope</b><small>Experimental. Lays the top layer's lines straight down a slope (ramps, waves) instead of across it.</small></div>
            <label class="switch"><input type="checkbox" data-opt="align_top_lines" ${o.align_top_lines ? 'checked' : ''} aria-label="Top lines down the slope"><i></i></label>
          </div>
          ${o.ironing === 'smooth' ? `<div class="group-title">Smooth ironing</div>
          <div class="opt">
            <div class="opt-text"><b>Line spacing</b><small>Closer lines: smoother, slower.</small></div>
            ${slider('iron_spacing_mm', o.iron_spacing_mm, 0.05, 0.3, 0.01, ' mm', 'Line spacing')}
          </div>
          <div class="opt">
            <div class="opt-text"><b>Flow</b><small>Plastic that fills the fine gaps. Too much leaves ridges.</small></div>
            ${slider('iron_flow_percent', o.iron_flow_percent, 0, 30, 1, '%', 'Flow')}
          </div>
          <div class="opt">
            <div class="opt-text"><b>Speed</b><small>Slower melts the surface more.</small></div>
            ${slider('iron_speed_mm_s', o.iron_speed_mm_s, 5, 60, 1, ' mm/s', 'Speed')}
          </div>
          <div class="opt">
            <div class="opt-text"><b>Press</b><small>How far the nozzle edge presses into the top on slopes.</small></div>
            ${slider('iron_press_mm', o.iron_press_mm, 0, 0.15, 0.01, ' mm', 'Press')}
          </div>
          <div class="opt">
            <div class="opt-text"><b>Cool first</b><small>Waits beside the part before ironing, so the fresh top firms up. TPU ironed warm comes out rough.</small></div>
            ${slider('iron_cool_min', o.iron_cool_min, 0, 20, 1, ' min', 'Cool first')}
          </div>` : ''}
          <div class="opt-note">New models start with the settings you used last. <button type="button" class="link" data-action="reset-options">Reset to defaults</button></div>
        </div>
      </details>
    </div>
    <div class="cta">
      ${!slicer && !flat ? `<div class="warn-box">Bambu Studio wasn't found on this computer. <button type="button" class="link" data-action="settings">Choose where it is</button> or <button type="button" class="link" data-action="manual">slice it yourself</button>.</div>` : ''}
      <button type="button" class="btn btn-primary btn-big" data-action="make" ${flat || !slicer ? 'disabled' : ''}>${ICON.wand}Make it smooth</button>
      ${flat ? '<div class="cta-note">Nothing to smooth here: print it normally in Bambu Studio.</div>'
      : `<div class="cta-note">Slices with ${slicer ? esc(slicer.label) : 'Bambu Studio'} in the background, then saves a ready-to-print file.</div>
         <div class="cta-alt">
           <button type="button" class="link" data-action="project" ${!slicer || slicer.kind === 'prusa' ? 'hidden' : ''}>Change settings in Bambu Studio first</button>
           <button type="button" class="link" data-action="manual">Slice it myself</button>
         </div>`}
    </div>`;
}

// ------------------------------------------------------------------------------------------
// size: X, Y and Z in % of the file's, locked together or each on its own
// ------------------------------------------------------------------------------------------
const scaleOf = (o) => [o.scale_x_percent ?? 100, o.scale_y_percent ?? 100, o.scale_z_percent ?? 100].map(Number);

function scaleLocked(j, pct) {
  if (j.id in S.scaleLock) return S.scaleLock[j.id];
  return pct.every((p) => Math.abs(p - pct[0]) < 1e-9);  // a model sized unevenly opens unlocked
}

function sizeControl(j, o) {
  const pct = scaleOf(o);
  const file = j.size_mm || [0, 0, 0];
  const locked = scaleLocked(j, pct);
  const changed = pct.some((p) => Math.abs(p - 100) > 1e-9);
  const rows = ['X', 'Y', 'Z'].map((ax, i) => `
        <span class="axis">${ax}</span>
        <label class="num"><input type="number" inputmode="decimal" min="1" max="10000" step="any" value="${fmtNum(pct[i], 1)}" data-scale="${i}" data-unit="pct" aria-label="${ax} size in percent"><i>%</i></label>
        <label class="num"><input type="number" inputmode="decimal" min="0.01" step="any" value="${fmtNum(file[i] * pct[i] / 100, 2)}" data-scale="${i}" data-unit="mm" aria-label="${ax} size in millimetres"><i>mm</i></label>`).join('');
  return `
      <div class="opt">
        <div class="opt-text"><b>Size</b><small>${locked ? 'Locked: X, Y and Z change together.' : 'Unlocked: each changes on its own. More Z makes the slopes steeper.'}</small></div>
        <button type="button" class="lock ${locked ? 'on' : ''}" data-action="scale-lock" aria-pressed="${locked}" aria-label="${locked ? 'Unlock X, Y and Z' : 'Lock X, Y and Z together'}" title="${locked ? 'Unlock to change X, Y and Z separately' : 'Lock to change X, Y and Z together'}">${locked ? ICON.lock : ICON.unlock}</button>
      </div>
      <div class="size-grid">${rows}
      </div>
      ${changed ? `<div class="opt-note">${esc(fmtSize(file))} mm in the file. <button type="button" class="link" data-action="scale-reset">Back to 100 %</button></div>` : ''}`;
}

async function onScaleChange(input) {
  const j = S.job, cur = scaleOf(j.options || S.status.defaults), file = j.size_mm || [0, 0, 0];
  const i = Number(input.dataset.scale), v = Number(input.value);
  const want = input.dataset.unit === 'mm' ? (file[i] > 0 ? 100 * v / file[i] : NaN) : v;
  if (!Number.isFinite(want) || want <= 0) { toast('Type a size above zero.'); return rerenderReview(); }
  let next = scaleLocked(j, cur) ? cur.map((c) => c * want / cur[i]) : cur.map((c, k) => (k === i ? want : c));
  next = next.map((p) => Math.round(p * 10) / 10);
  if (next.some((p) => p < 1 || p > 10000)) { toast('Size goes from 1 % to 10000 % of the file\u2019s.'); return rerenderReview(); }
  const mm = file.map((f, k) => f * next[k] / 100);
  if (mm[0] > 256 || mm[1] > 256 || mm[2] > 250) {
    toast(`That would be ${fmtSize(mm)} mm, bigger than the P1S can print (256 × 256 × 250 mm).`, 7000);
    return rerenderReview();
  }
  if (next.every((p, k) => Math.abs(p - cur[k]) < 1e-9)) return rerenderReview();
  await analyze({ scale_x_percent: next[0], scale_y_percent: next[1], scale_z_percent: next[2] });
}

// a part too big for the plate: the largest size with the same proportions that fits, with room to turn it
function fitScale() {
  const cur = scaleOf((S.job && S.job.options) || S.status.defaults), file = (S.job && S.job.size_mm) || [1, 1, 1];
  const k = 0.95 * Math.min(256 / (file[0] * cur[0] / 100), 256 / (file[1] * cur[1] / 100), 250 / (file[2] * cur[2] / 100));
  return cur.map((c) => Math.max(1, Math.floor(c * k * 10) / 10));
}

function fitLabel() {
  const f = fitScale();
  return f.every((p) => p === f[0]) ? `${fmtNum(f[0], 1)} %` : f.map((p, k) => `${'XYZ'[k]} ${fmtNum(p, 1)} %`).join(', ');
}

// the panel again, keeping "More settings" open and the scroll where it was
function rerenderReview() {
  const open = $('#panel details.more')?.open;
  const top = $('#panel').scrollTop;
  renderReview();
  const more = $('#panel details.more');
  if (more && open) more.open = true;
  $('#panel').scrollTop = top;
}

const IRONING_HELP = {
  off: 'A slow extra pass over the curved top. Adds print time.',
  grip: 'Bambu Studio\'s ironing, bent onto the curve: flatter, with a fine grippy texture.',
  smooth: 'anyplanar\'s own ironing, up and down the slopes, bending with curved tops. Smoothest on ramps; slow on large curved tops.',
};

function slider(key, value, min, max, step, unit, label) {
  const shown = Number(value).toFixed(step < 0.1 ? 2 : step < 1 ? 1 : 0);
  return `<div class="infill"><input type="range" min="${min}" max="${max}" step="${step}" value="${value}" data-opt="${key}" data-unit="${unit}" aria-label="${label}"><output>${shown}${unit}</output></div>`;
}

async function onOptionChange(key, value) {
  if (key === 'safety' || key === 'auto_rotate' || key === 'top_skin_mm') {  // these change the layer plan
    await analyze({ [key]: value });
    return;
  }
  try {
    S.job = await api(`/api/jobs/${S.job.id}/options`, { method: 'POST', json: { [key]: value } });
    if (key === 'ironing' || key === 'filament') rerenderReview();  // help texts and settings change with them
  } catch (e) { toast(e.message); }
}

// ------------------------------------------------------------------------------------------
// panel: busy (analyse / make / import)
// ------------------------------------------------------------------------------------------
const MAKE_STEPS = [
  ['plan', 'Planning curved layers'],
  ['slice', 'Slicing in Bambu Studio'],  // label replaced with the real slicer's name
  ['finish', 'Bending the layers into curves'],
  ['check', 'Safety check with the P1S print head'],
  ['package', 'Saving the print file'],
];
const IMPORT_STEPS = MAKE_STEPS.slice(2);

function renderBusy({ title, sub, steps, message, overall }) {
  $('#panel').innerHTML = `
    <div class="busy-title">${esc(title)}</div>
    ${sub ? `<p class="busy-sub">${esc(sub)}</p>` : ''}
    <div class="progress"><i id="busy-bar" style="width:${Math.round((overall || 0) * 100)}%"></i></div>
    ${steps ? `<ol class="steps" id="busy-steps">${steps.map(([k, label]) => `<li data-step="${k}"><span class="mark"></span><span>${esc(label)}<small></small></span></li>`).join('')}</ol>`
      : `<p class="busy-sub" id="busy-msg">${esc(message || '')}</p>`}`;
}

function updateBusy(t) {
  const bar = $('#busy-bar');
  if (bar) bar.style.width = `${Math.round(Math.max(0.03, t.overall) * 100)}%`;
  const msg = $('#busy-msg');
  if (msg && t.message && t.message !== 'Done') msg.textContent = t.message;
  const steps = $('#busy-steps');
  if (!steps || !t.step) return;
  const items = [...steps.children];
  const idx = items.findIndex((li) => li.dataset.step === t.step);
  if (idx < 0) return;
  items.forEach((li, i) => {
    li.classList.toggle('done', i < idx || t.state === 'done');
    li.classList.toggle('active', i === idx && t.state === 'running');
    $('.mark', li).innerHTML = (i < idx || t.state === 'done') ? ICON.check : '';
    $('small', li).textContent = i === idx && t.state === 'running' && t.message !== 'Done' ? t.message : '';
  });
}

async function make() {
  if (S.busy) return;
  S.busy = true;
  const label = S.status.slicer ? S.status.slicer.label.replace(/ \(.*\)$/, '') : 'Bambu Studio';
  const steps = MAKE_STEPS.map(([k, v]) => [k, k === 'slice' ? `Slicing in ${label}` : v]);
  renderBusy({ title: 'Making it smooth', sub: 'This usually takes under a minute.', steps, overall: 0.02 });
  try {
    const r = await runTask(api(`/api/jobs/${S.job.id}/make`, { method: 'POST' }), updateBusy);
    S.job = r.job;
    S.busy = false;
    renderDone();
    loadPaths();
    refreshStatus().catch(() => {});
  } catch (e) {
    S.busy = false;
    renderError(e, { retry: true });
  }
}

async function importSliced(file, jobId = null) {
  if (S.busy) return;
  const target = jobId || (S.job && S.job.prepared && !$('#screen-work').hidden ? S.job.id : null);
  S.busy = true;
  closeDialogs();
  showScreen('work');
  setViewTabs(false);
  renderBusy({ title: 'Finishing your sliced file', sub: file.name, steps: IMPORT_STEPS, overall: 0.02 });
  try {
    const r = await runTask(upload(target ? `/api/jobs/${target}/import` : '/api/import', file), updateBusy);
    S.job = r.job;
    S.busy = false;
    await loadPreview();
    renderDone();
    loadPaths();
  } catch (e) {
    S.busy = false;
    if (!S.job) showScreen('start');
    renderError(e, { back: !!S.job });
    if (!S.job) toast(e.message, 9000);
  }
}

// ------------------------------------------------------------------------------------------
// panel: done
// ------------------------------------------------------------------------------------------
function renderDone() {
  const j = S.job, r = j.result || {}, chk = r.check || {};
  const slicer = S.status.slicer;
  const opener = slicer && slicer.kind !== 'prusa' ? slicer.label : 'Bambu Studio';
  const pts = chk.checked_points ? `${(chk.checked_points / 1000).toFixed(0)}k points checked` : '';
  const desktop = document.body.classList.contains('desktop');
  $('#panel').innerHTML = `
    <div class="success">
      <div class="big-check">${ICON.check}</div>
      <div><h3>Ready to print</h3><p>${esc(j.result_file || '')}</p></div>
    </div>
    <div class="facts">
      <div class="fact"><b>${esc(r.print_time || '–')}</b><span>print time</span></div>
      <div class="fact"><b>${(j.analysis && j.analysis.layers_bent) || '–'}</b><span>curved layers</span></div>
      <div class="fact"><b>Passed</b><span>head collision check${pts ? ` · ${esc(pts)}` : ''}</span></div>
      <div class="fact"><b>${(j.analysis && j.analysis.smooth_percent) ?? '–'}%</b><span>of the curved top smooth</span></div>
    </div>
    <button type="button" class="btn btn-primary btn-big" data-action="open">${ICON.open}Open in ${esc(opener)}</button>
    <div class="tip"><b>In Bambu Studio, check the curved layers in Preview, then press “Print plate”.</b>Bambu Studio opens this file on its Preview tab. Don't press Slice: that would make normal flat layers and undo the curves. If it opens on Prepare and wants to slice instead, don't: close it and make the file again with the latest anyplanar.</div>
    <div class="btn-row">
      <button type="button" class="btn" data-action="reveal">${ICON.folder}Show in folder</button>
      ${desktop ? `<button type="button" class="btn" data-action="save-copy">${ICON.save}Save a copy…</button>`
      : `<a class="btn" href="${fileUrl(j.id, 'result')}" download>${ICON.save}Download</a>`}
    </div>
    <div class="compare" id="compare">${compareHtml()}</div>
    <div class="cta">
      <div class="cta-alt">
        <button type="button" class="link" data-action="back-review">Change settings and make it again</button>
        <button type="button" class="link" data-action="home">Smooth another model</button>
      </div>
    </div>`;
}

// the flat copy to compare: the same model sliced the usual way, to print next to the smooth one
function compareHtml({ busy = null, error = null } = {}) {
  const j = S.job, f = j.flat || {};
  if (busy) {
    return `<div class="compare-head">${ICON.stairs}<div><b>Making a flat copy</b><span id="flat-msg">${esc(busy)}</span></div></div>
      <div class="progress"><i id="flat-bar" style="width:2%"></i></div>`;
  }
  if (j.flat_file && j.flat_current && !error) {
    const desktop = document.body.classList.contains('desktop');
    const download = desktop ? '' : ` · <a href="${fileUrl(j.id, 'flat')}" download>Download</a>`;
    return `<div class="compare-head">${ICON.stairs}<div><b>Flat copy to compare</b><span>${esc(j.flat_file)}${f.print_time ? ` · ${esc(f.print_time)}` : ''}${download}</span></div></div>
      <div class="btn-row">
        <button type="button" class="btn" data-action="open-flat">${ICON.open}Open</button>
        <button type="button" class="btn" data-action="reveal-flat">${ICON.folder}Show in folder</button>
      </div>`;
  }
  const what = error ? esc(error)
    : 'The same model sliced the usual way, in flat layers, with the same filament and settings. Print both to see the stair-steps this one smooths away.';
  return `<div class="compare-head">${ICON.stairs}<div><b>${error ? 'The flat copy didn’t work' : 'Compare with a normal print'}</b><span>${what}</span></div></div>
    <button type="button" class="btn" data-action="flat">${error ? 'Try again' : 'Make a flat copy'}</button>`;
}

async function makeFlat() {
  if (S.busy) return;
  S.busy = true;
  const jobId = S.job.id;
  const label = S.status.slicer ? S.status.slicer.label.replace(/ \(.*\)$/, '') : 'Bambu Studio';
  const box = () => (S.job && S.job.id === jobId ? $('#compare') : null);
  box().innerHTML = compareHtml({ busy: `Slicing in ${label}…` });
  try {
    const r = await runTask(api(`/api/jobs/${jobId}/flat`, { method: 'POST' }), (t) => {
      const bar = $('#flat-bar'), msg = $('#flat-msg');
      if (bar) bar.style.width = `${Math.max(2, Math.round(t.overall * 100))}%`;
      if (msg && t.message) msg.textContent = t.message;
    });
    S.busy = false;
    if (S.job && S.job.id === jobId) S.job = { ...S.job, flat: r.job.flat, flat_file: r.job.flat_file, flat_current: r.job.flat_current };
    if (box()) box().innerHTML = compareHtml();
  } catch (e) {
    S.busy = false;
    if (box()) box().innerHTML = compareHtml({ error: e.message });
  }
}

async function loadPaths() {
  try {
    viewerBusy('Drawing the print paths…');
    S.paths = await api(`/api/jobs/${S.job.id}/toolpaths`);
    const n = viewer.showPaths(S.paths);
    if (n) {
      setViewTabs(true, 'paths');
      const range = $('#layer-range');
      range.max = String(n - 1);
      range.value = String(n - 1);
      setLayer(n - 1);
    }
  } catch (e) {
    console.warn(e);
  } finally { viewerBusy(null); }
}

function setLayer(n) {
  viewer.setLayerLimit(n);
  $('#layer-label').textContent = `${n + 1} of ${S.paths.layer_count}`;
}

function setViewTabs(show, active = 'model') {
  $('#view-tabs').hidden = !show;
  $('#layer-slider').hidden = !show || active !== 'paths';
  $('.view-hint').hidden = show && active === 'paths';
  $('#legend').hidden = show && active === 'paths';
  for (const b of $('#view-tabs').children) b.classList.toggle('active', b.dataset.view === active);
  if (viewer) viewer.setMode(show ? active : 'model');
}

// ------------------------------------------------------------------------------------------
// panel: error
// ------------------------------------------------------------------------------------------
function renderError(e, { retry = false, back = false } = {}) {
  const code = e.code;
  const title = code === 'no_slicer' ? 'Bambu Studio is needed' : code === 'slice_failed' ? 'Bambu Studio couldn’t slice it' : 'That didn’t work';
  $('#panel').innerHTML = `
    <div class="oops"><h3>${esc(title)}</h3><p>${esc(e.message)}</p></div>
    <div class="cta">
      ${code === 'no_slicer' ? '<button type="button" class="btn btn-primary btn-big" data-action="settings">Choose Bambu Studio</button>' : ''}
      ${retry && code !== 'no_slicer' ? '<button type="button" class="btn btn-primary btn-big" data-action="make">Try again</button>' : ''}
      ${code === 'too_big' && S.job && S.job.size_mm ? `<button type="button" class="btn btn-primary btn-big" data-action="scale-fit">Make it fit (${esc(fitLabel())})</button>` : ''}
      <div class="cta-alt">
        ${S.job && S.job.analysis ? '<button type="button" class="link" data-action="back-review">Back to the model</button>' : ''}
        ${S.job && S.job.analysis ? '<button type="button" class="link" data-action="manual">Slice it myself</button>' : ''}
        ${back || !S.job ? '<button type="button" class="link" data-action="home">Open another model</button>' : ''}
      </div>
    </div>`;
}

// ------------------------------------------------------------------------------------------
// dialogs
// ------------------------------------------------------------------------------------------
function closeDialogs() {
  for (const d of document.querySelectorAll('dialog[open]')) d.close();
}

async function openSettings() {
  const s = await api('/api/settings');
  const sel = $('#set-slicer');
  sel.innerHTML = s.slicers.map((a) => `<option value="${esc(a.path)}">${esc(a.label)} — ${esc(a.path)}</option>`).join('')
    + '<option value="__other__">Another location…</option>';
  const known = s.slicers.some((a) => a.path === s.slicer_path);
  sel.value = s.slicer_path && !known ? '__other__' : (s.slicers[0] ? (known ? s.slicer_path : s.slicers[0].path) : '__other__');
  $('#set-slicer-path').value = known ? '' : s.slicer_path;
  $('#set-slicer-other-row').hidden = sel.value !== '__other__';
  $('#set-output').value = s.output_dir;
  $('#set-output').placeholder = s.effective_output_dir;
  $('#settings-error').hidden = true;
  $('#settings-dialog').showModal();
}

async function saveSettings() {
  const sel = $('#set-slicer').value;
  const slicer_path = sel === '__other__' ? $('#set-slicer-path').value : sel;
  try {
    await api('/api/settings', { method: 'POST', json: { slicer_path, output_dir: $('#set-output').value } });
    $('#settings-dialog').close();
    await refreshStatus();
    if (S.job && S.job.analysis && !S.busy && !$('#screen-work').hidden && S.job.status !== 'done') renderReview();
    toast('Settings saved.');
  } catch (e) {
    const el = $('#settings-error');
    el.textContent = e.message;
    el.hidden = false;
  }
}

function openManual() {
  $('#manual-get-status').textContent = S.job && S.job.prepared ? 'Ready.' : '';
  $('#manual-dialog').showModal();
}

async function manualGet() {
  const status = $('#manual-get-status');
  try {
    status.textContent = 'Preparing…';
    const r = await runTask(api(`/api/jobs/${S.job.id}/prepare`, { method: 'POST' }));
    S.job = r.job;
    if (document.body.classList.contains('desktop')) {
      const where = await window.pywebview.api.save_file(S.job.id, 'warped');
      status.textContent = where ? `Saved to ${where}` : '';
    } else {
      const a = document.createElement('a');
      a.href = fileUrl(S.job.id, 'warped');
      a.download = `${S.job.name}_for_slicing.3mf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      status.textContent = 'Downloaded. Now open it in Bambu Studio.';
    }
  } catch (e) {
    status.textContent = e.message;
  }
}

// ------------------------------------------------------------------------------------------
// actions on the finished file
// ------------------------------------------------------------------------------------------
async function action(name) {
  const j = S.job;
  if (S.busy && ['make', 'flat', 'home', 'back-review', 'reset-options', 'scale-reset', 'scale-fit'].includes(name)) {
    return toast('anyplanar is still slicing. This takes under a minute.');
  }
  try {
    switch (name) {
      case 'make': return make();
      case 'flat': return makeFlat();
      case 'manual': return openManual();
      case 'settings': return openSettings();
      case 'reset-options': {  // back to the defaults for this filament (keeps it, and this model's rotation and size)
        const { rotation_deg, scale_x_percent, scale_y_percent, scale_z_percent, ...d } = S.status.defaults;
        const fid = (S.job.options || {}).filament || d.filament;
        const f = (S.status.filaments || []).find((x) => x.id === fid);
        return analyze({ ...d, filament: fid, ...(f ? f.defaults : {}) });
      }
      case 'scale-lock': {
        S.scaleLock[j.id] = !scaleLocked(j, scaleOf(j.options || S.status.defaults));
        return rerenderReview();
      }
      case 'scale-reset': return analyze({ scale_x_percent: 100, scale_y_percent: 100, scale_z_percent: 100 });
      case 'scale-fit': {
        const [x, y, z] = fitScale();
        return analyze({ scale_x_percent: x, scale_y_percent: y, scale_z_percent: z });
      }
      case 'home': S.job = null; S.paths = null; showScreen('start'); refreshStatus().catch(() => {}); return;
      case 'back-review':
        if (S.paths) setViewTabs(false);
        viewer.clearPaths();
        S.paths = null;
        return renderReview();
      case 'open': {
        const r = await api(`/api/jobs/${j.id}/open`, { method: 'POST', json: { what: 'result' } });
        return toast(`Opening in ${r.with}. Check the curved layers in Preview, then press “Print plate”.`, 7000);
      }
      case 'project': {
        toast('Making an editable Bambu Studio project…');
        const r = await api(`/api/jobs/${j.id}/open`, { method: 'POST', json: { what: 'project' } });
        return toast(`Opened in ${r.with}. Change any settings, then press Slice: anyplanar bends the layers automatically. Don't move, turn or scale the part.`, 12000);
      }
      case 'reveal': return api(`/api/jobs/${j.id}/reveal`, { method: 'POST' });
      case 'open-flat': {
        const r = await api(`/api/jobs/${j.id}/open`, { method: 'POST', json: { what: 'flat' } });
        return toast(`Opening the flat copy in ${r.with}. It's a normal print: press “Print plate”, then compare it with the smooth one.`, 8000);
      }
      case 'reveal-flat': return api(`/api/jobs/${j.id}/reveal`, { method: 'POST', json: { what: 'flat' } });
      case 'save-copy': {
        const where = await window.pywebview.api.save_file(j.id, 'result');
        if (where) toast(`Saved to ${where}`);
        return;
      }
    }
  } catch (e) { toast(e.message, 8000); }
}

// ------------------------------------------------------------------------------------------
// wiring
// ------------------------------------------------------------------------------------------
function wire() {
  $('#file-input').addEventListener('change', (e) => { openFile(e.target.files[0]); e.target.value = ''; });
  $('#manual-file').addEventListener('change', (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) importSliced(f, S.job && S.job.id); });
  $('#sample-list').addEventListener('click', (e) => { const b = e.target.closest('[data-sample]'); if (b) openSample(b.dataset.sample); });
  $('#recent-list').addEventListener('click', (e) => { const b = e.target.closest('[data-job]'); if (b) openRecent(b.dataset.job); });
  $('#btn-settings').addEventListener('click', openSettings);
  $('#slicer-pill').addEventListener('click', openSettings);
  $('#btn-home').addEventListener('click', () => { if (!S.busy) action('home'); });
  $('#btn-save-settings').addEventListener('click', saveSettings);
  $('#set-slicer').addEventListener('change', (e) => { $('#set-slicer-other-row').hidden = e.target.value !== '__other__'; });
  $('#btn-open-output').addEventListener('click', () => api('/api/open-output', { method: 'POST' }).catch(() => {}));
  $('#btn-pick-slicer').addEventListener('click', async () => {
    const p = await window.pywebview.api.pick_slicer();
    if (p) { $('#set-slicer').value = '__other__'; $('#set-slicer-other-row').hidden = false; $('#set-slicer-path').value = p; }
  });
  $('#btn-pick-output').addEventListener('click', async () => {
    const p = await window.pywebview.api.pick_folder();
    if (p) $('#set-output').value = p;
  });
  $('#btn-manual-get').addEventListener('click', manualGet);
  $('#btn-reset-view').addEventListener('click', () => viewer && viewer.frame());
  $('#view-tabs').addEventListener('click', (e) => {
    const b = e.target.closest('[data-view]');
    if (b) setViewTabs(true, b.dataset.view);
  });
  $('#layer-range').addEventListener('input', (e) => setLayer(Number(e.target.value)));

  const panel = $('#panel');
  panel.addEventListener('click', (e) => {
    const a = e.target.closest('[data-action]');
    if (a && !a.disabled) { e.preventDefault(); action(a.dataset.action); return; }
    const s = e.target.closest('[data-safety]');
    if (s && !s.classList.contains('on')) onOptionChange('safety', s.dataset.safety);
    const ir = e.target.closest('[data-ironing]');
    if (ir && !ir.classList.contains('on')) onOptionChange('ironing', ir.dataset.ironing);
  });
  panel.addEventListener('change', (e) => {
    if (e.target.dataset.scale !== undefined) { if (!S.busy) onScaleChange(e.target); return; }
    const k = e.target.dataset.opt;
    if (!k) return;
    const v = e.target.type === 'checkbox' ? e.target.checked : e.target.type === 'range' ? Number(e.target.value) : e.target.value;
    onOptionChange(k, v);
  });
  panel.addEventListener('input', (e) => {
    if (e.target.dataset.opt === 'infill_percent') e.target.nextElementSibling.textContent = `${e.target.value}%`;
    else if (e.target.type === 'range' && e.target.dataset.unit !== undefined) {
      const st = Number(e.target.step);
      e.target.nextElementSibling.textContent = `${Number(e.target.value).toFixed(st < 0.1 ? 2 : st < 1 ? 1 : 0)}${e.target.dataset.unit}`;
    }
  });

  // drag & drop anywhere in the window
  let depth = 0;
  const veil = $('#drop-veil');
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  window.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; depth++; veil.hidden = false; $('#dropzone').classList.add('over'); });
  window.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) { veil.hidden = true; $('#dropzone').classList.remove('over'); } });
  window.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    veil.hidden = true;
    $('#dropzone').classList.remove('over');
    const f = e.dataTransfer.files[0];
    if (!f) return;
    if ($('#manual-dialog').open && isSliced(f.name)) return importSliced(f, S.job && S.job.id);
    closeDialogs();
    openFile(f);
  });

  // keep the app alive while this window is open (the server stops when it closes)
  setInterval(() => api('/api/heartbeat', { method: 'POST' }).catch(() => {}), 5000);
}

wire();
window.addEventListener('pywebviewready', () => refreshStatus().catch(() => {}));
// a model passed on the command line / dropped on the app icon arrives as #job=<id>, also while
// the app is already open (a second launch hands its model over to this window)
function openFromHash() {
  const m = location.hash.match(/job=([\w-]+)/);
  if (!m) return;
  history.replaceState(null, '', location.pathname + location.search);
  if (S.busy) { toast('anyplanar is still working on this model. Open the other one when it\u2019s done.', 8000); return; }
  openRecent(m[1]);
}
window.addEventListener('hashchange', openFromHash);
refreshStatus().then(openFromHash).catch((e) => toast(e.message, 10000));
