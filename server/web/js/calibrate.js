// Calibration wizard: click known board points in each camera image -> homography (computed on the server).
import { api, esc, guard, store, toast } from "./core.js";
import { boardSVG, calibrationPoint, ORDER, SPEC } from "./board.js";

const DEFAULT_SEQ = ["D20|1", "D6|10", "D3|19", "D11|14"];
const EXTRA_SUGGEST = ["Bull", "D15|2", "D9|12", "D17|3", "D5|20"];
const HIT_RADIUS = 22;      // screen px to grab an existing point
const LOUPE_ZOOM = 4;

let root;
let catalog = null;          // {points: {name: [x, y]}}
const st = {
  cam: null, img: null, size: null, points: {}, order: [...DEFAULT_SEQ, ...EXTRA_SUGGEST.slice(0, 2)],
  active: DEFAULT_SEQ[0], preview: null, saved: null, drag: null, loading: false, refine: true,
};
let canvas, ctx, loupe, loupeCtx;
let built = false;

export function mount(el) { root = el; }

export async function onShow() {
  if (!catalog) catalog = await guard(() => api("/api/calibration/points"));
  build();
}

export function update() {
  if (!root || !built) return;
  renderCamPicker();
  // the camera list may arrive after the view was opened (direct link to #calibrate)
  if (!st.cam && cams().length) selectCam(cams()[0].id);
}

function cams() { return (store.state?.cameras || []).filter((c) => c.enabled !== false); }

function build() {
  built = true;
  root.innerHTML = `
    <div class="stack">
      <div class="card">
        <h2>Kalibrierung</h2>
        <p class="muted small" style="margin-top:0">Für jede Kamera mindestens 4 Punkte auf der Scheibe anklicken. Am genauesten sind
          die <strong>äußeren Ecken des Doppelrings</strong> an den Drähten. 6 oder mehr Punkte erhöhen die Genauigkeit
          und zeigen, ob ein Punkt danebenliegt. Beim Speichern richtet DartVision das Board-Modell zusätzlich automatisch
          an hunderten Ring- und Segmentkanten aus – dabei wird auch die Linsenverzeichnung bestimmt. Board dafür leer lassen.</p>
        <div id="cal-cams" class="seg"></div>
      </div>
      <div id="cal-main"></div>
    </div>`;
  renderCamPicker();
  const list = cams();
  if (!st.cam && list.length) selectCam(list[0].id);
  else if (st.cam) renderMain();
}

function renderCamPicker() {
  const box = root.querySelector("#cal-cams");
  if (!box) return;
  const list = cams();
  if (!list.length) {
    box.className = "banner info";
    box.dataset.html = "";
    box.innerHTML = `Keine Kamera eingerichtet. <a class="btn sm" href="#cameras">Kameras</a>`;
    return;
  }
  box.className = "seg";
  const html = list.map((c) => `<button data-cam="${esc(c.id)}" class="${c.id === st.cam ? "on" : ""}">
      ${esc(c.name)} ${c.calibrated ? `<span class="badge ok">${c.calibration_rms_px ?? ""} px</span>` : `<span class="badge warn">offen</span>`}
      ${c.connected ? "" : `<span class="badge err">offline</span>`}</button>`).join("");
  if (box.dataset.html !== html) {
    box.dataset.html = html;
    box.innerHTML = html;
    box.querySelectorAll("[data-cam]").forEach((b) => (b.onclick = () => selectCam(b.dataset.cam)));
  }
}

async function selectCam(id) {
  st.cam = id;
  st.points = {};
  st.preview = null;
  st.img = null;
  const existing = await guard(() => api("/api/calibration"));
  const cal = existing?.[id];
  if (cal) {
    for (const p of cal.points) st.points[p.name] = [p.x, p.y];
    st.preview = cal;
    st.order = [...new Set([...DEFAULT_SEQ, ...cal.points.map((p) => p.name), ...EXTRA_SUGGEST.slice(0, 2)])];
  } else {
    st.order = [...DEFAULT_SEQ, ...EXTRA_SUGGEST.slice(0, 2)];
  }
  st.active = st.order.find((n) => !st.points[n]) || null;
  st.loading = true;
  renderCamPicker();
  renderMain();
  await loadImage();
}

async function loadImage() {
  st.loading = true;
  const img = new Image();
  img.onload = () => {
    st.img = img;
    st.size = [img.naturalWidth, img.naturalHeight];
    st.loading = false;
    if (st.preview && (st.preview.image_size[0] !== st.size[0] || st.preview.image_size[1] !== st.size[1])) {
      // the stream resolution changed: scale stored points
      const sx = st.size[0] / st.preview.image_size[0], sy = st.size[1] / st.preview.image_size[1];
      for (const k of Object.keys(st.points)) st.points[k] = [st.points[k][0] * sx, st.points[k][1] * sy];
      st.preview = null;
      refreshPreview();
    }
    renderMain();
  };
  img.onerror = () => { st.loading = false; toast("Kein Bild von der Kamera", "err"); renderMain(); };
  img.src = `api/cameras/${encodeURIComponent(st.cam)}/snapshot.jpg?average=4&t=${Date.now()}`;
}

function renderMain() {
  const main = root.querySelector("#cal-main");
  const nSet = Object.keys(st.points).length;
  const pv = st.preview;
  const resid = pv?.residuals || {};
  const chips = st.order.map((n) => {
    const r = resid[n];
    const cls = ["point-chip", st.points[n] ? "set" : "", n === st.active ? "active" : "", r !== undefined && r > 4 ? "bad" : ""].join(" ");
    return `<button class="${cls}" data-pt="${esc(n)}">${esc(n)}${r !== undefined ? ` · ${r.toFixed(1)}` : ""}</button>`;
  }).join("");
  const others = Object.keys(catalog?.points || {}).filter((n) => !st.order.includes(n));
  const activeXY = st.active ? calibrationPoint(st.active) : null;
  main.innerHTML = `
    <div class="grid" style="grid-template-columns: minmax(0, 1fr)">
      <div class="card tight">
        <div class="row spread" style="margin-bottom:10px">
          <div class="row guide">
            <div style="width:110px">${boardSVG({ highlightPoint: activeXY, compact: true })}</div>
            <div>${st.active ? `<div class="muted small">Jetzt antippen:</div><div style="font-size:22px;font-weight:800">${esc(describe(st.active))}</div>`
              : `<div style="font-weight:700">Alle gewählten Punkte gesetzt.</div><div class="muted small">Weitere Punkte unten hinzufügen oder speichern.</div>`}</div>
          </div>
          <div class="row">
            <button class="btn sm" data-reload>↻ Neues Bild</button>
            ${store.state?.simulation ? `<button class="btn sm" data-auto>Auto (Demo)</button>` : ""}
          </div>
        </div>
        <div class="calib-stage" id="stage">
          ${st.img || st.loading ? `<canvas id="cal-canvas"></canvas><div class="loupe" hidden><canvas width="150" height="150"></canvas></div>`
            : `<div style="padding:40px;text-align:center" class="muted">Kein Bild</div>`}
        </div>
        <div class="point-list" style="margin-top:12px">${chips}
          ${others.length ? `<select data-more style="width:auto;min-height:34px"><option value="">+ weiterer Punkt…</option>${others.map((n) => `<option>${esc(n)}</option>`).join("")}</select>` : ""}
        </div>
      </div>
      <div class="card">
        <div class="row spread">
          <div>
            <div><strong>${nSet}</strong> Punkte gesetzt ${pv ? `· mittlere Abweichung <strong>${pv.rms_px.toFixed(2)} px</strong>` : ""}</div>
            ${pv?.camera_height_mm !== undefined ? `<div class="muted small">Kamera geschätzt ${Math.round(pv.camera_height_mm / 10)} cm vor der Scheibe, Brennweite ${Math.round(pv.focal_px)} px</div>` : ""}
            ${pv?.refine?.accepted ? `<div class="small" style="color:var(--accent-2)">✓ Auto-Feinjustierung: ${esc(pv.refine.message)}</div>` : ""}
          </div>
          <div class="row">
            <button class="btn sm danger" data-clear ${nSet ? "" : "disabled"}>Punkte löschen</button>
            ${cams().find((c) => c.id === st.cam)?.calibrated ? `<button class="btn sm" data-refine title="Board leer lassen">Feinjustieren</button>` : ""}
            <button class="btn primary" data-save ${nSet >= 4 && pv ? "" : "disabled"}>Speichern</button>
          </div>
        </div>
        <label class="row small muted" style="margin-top:10px"><span class="switch"><input type="checkbox" data-autoref ${st.refine ? "checked" : ""}><span></span></span>
          Beim Speichern automatisch an den Board-Kanten feinjustieren (korrigiert Klick-Ungenauigkeit und Linsenverzeichnung)</label>
        ${(pv?.warnings || []).map((w) => `<div class="banner warn small" style="margin-top:10px">${esc(w)}</div>`).join("")}
      </div>
    </div>`;

  main.querySelectorAll("[data-pt]").forEach((b) => (b.onclick = () => { st.active = b.dataset.pt; renderMain(); setupCanvas(); draw(); }));
  main.querySelector("[data-more]")?.addEventListener("change", (e) => {
    const v = e.target.value;
    if (v) { st.order.push(v); st.active = v; renderMain(); setupCanvas(); draw(); }
  });
  main.querySelector("[data-reload]").onclick = loadImage;
  main.querySelector("[data-clear]").onclick = () => { st.points = {}; st.preview = null; st.active = st.order[0]; renderMain(); setupCanvas(); draw(); };
  main.querySelector("[data-save]").onclick = save;
  main.querySelector("[data-autoref]").onchange = (e) => { st.refine = e.target.checked; };
  main.querySelector("[data-refine]")?.addEventListener("click", refineNow);
  main.querySelector("[data-auto]")?.addEventListener("click", async () => {
    const r = await guard(() => api(`/api/sim/calibration/${encodeURIComponent(st.cam)}`));
    if (!r) return;
    const sx = (st.size?.[0] || r.image_size[0]) / r.image_size[0], sy = (st.size?.[1] || r.image_size[1]) / r.image_size[1];
    st.points = {};
    for (const p of r.points) if (st.order.includes(p.name)) st.points[p.name] = [p.x * sx, p.y * sy];
    st.active = null;
    await refreshPreview();
  });
  setupCanvas();
  draw();
}

function describe(name) {
  if (name === "Bull") return "Mitte des Bullseye";
  const m = /^([DT])(\d+)\|(\d+)$/.exec(name);
  if (!m) return name;
  return `${m[1] === "D" ? "Außenkante Doppelring" : "Außenkante Triplering"}, Draht ${m[2]} | ${m[3]}`;
}

// --------------------------------------------------------------------------- canvas + interaction
function setupCanvas() {
  canvas = root.querySelector("#cal-canvas");
  if (!canvas || !st.img) return;
  canvas.width = st.size[0];
  canvas.height = st.size[1];
  ctx = canvas.getContext("2d");
  const l = root.querySelector(".loupe");
  loupe = l;
  loupeCtx = l.querySelector("canvas").getContext("2d");
  canvas.onpointerdown = onDown;
  canvas.onpointermove = onMove;
  canvas.onpointerup = onUp;
  canvas.onpointercancel = () => { st.drag = null; loupe.hidden = true; draw(); };
}

function toImage(ev) {
  const r = canvas.getBoundingClientRect();
  return [((ev.clientX - r.left) / r.width) * canvas.width, ((ev.clientY - r.top) / r.height) * canvas.height];
}

function screenScale() { const r = canvas.getBoundingClientRect(); return canvas.width / r.width; }

function onDown(ev) {
  if (!st.img) return;
  canvas.setPointerCapture(ev.pointerId);
  const p = toImage(ev);
  const grab = HIT_RADIUS * screenScale();
  let best = null, bd = Infinity;
  for (const [name, q] of Object.entries(st.points)) {
    const d = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (d < grab && d < bd) { best = name; bd = d; }
  }
  if (best) {
    st.drag = { name: best, offset: [st.points[best][0] - p[0], st.points[best][1] - p[1]] };
  } else if (st.active) {
    st.drag = { name: st.active, offset: [0, 0] };
    st.points[st.active] = p;
  } else {
    toast("Erst unten einen Punkt auswählen", "warn");
    return;
  }
  // touch: the finger hides the point, so drag with an upward offset after the initial tap
  st.drag.touch = ev.pointerType === "touch";
  st.drag.start = [ev.clientX, ev.clientY];
  showLoupe(ev);
  draw();
}

function onMove(ev) {
  if (!st.drag) return;
  const p = toImage(ev);
  st.points[st.drag.name] = [p[0] + st.drag.offset[0], p[1] + st.drag.offset[1]];
  showLoupe(ev);
  draw();
}

function onUp() {
  if (!st.drag) return;
  const name = st.drag.name;
  st.drag = null;
  loupe.hidden = true;
  if (name === st.active) st.active = st.order.find((n) => !st.points[n]) || null;
  refreshPreview();
}

function showLoupe(ev) {
  const p = st.points[st.drag.name];
  const stage = root.querySelector("#stage").getBoundingClientRect();
  loupe.hidden = false;
  const lx = ev.clientX - stage.left - 75;
  let ly = ev.clientY - stage.top - 190;
  if (ly < 0) ly = ev.clientY - stage.top + 40;
  loupe.style.left = `${Math.max(0, Math.min(stage.width - 150, lx))}px`;
  loupe.style.top = `${ly}px`;
  const src = 150 / LOUPE_ZOOM;
  loupeCtx.imageSmoothingEnabled = false;
  loupeCtx.fillStyle = "#000";
  loupeCtx.fillRect(0, 0, 150, 150);
  loupeCtx.drawImage(st.img, p[0] - src / 2, p[1] - src / 2, src, src, 0, 0, 150, 150);
  drawOverlay(loupeCtx, (x, y) => [((x - (p[0] - src / 2)) / src) * 150, ((y - (p[1] - src / 2)) / src) * 150], 1);
  loupeCtx.strokeStyle = "#f5b30a";
  loupeCtx.lineWidth = 1.5;
  loupeCtx.beginPath();
  loupeCtx.moveTo(75, 55); loupeCtx.lineTo(75, 95); loupeCtx.moveTo(55, 75); loupeCtx.lineTo(95, 75);
  loupeCtx.stroke();
}

function applyH(H, x, y) {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  if (w <= 1e-9) return null;
  return [(H[0][0] * x + H[0][1] * y + H[0][2]) / w, (H[1][0] * x + H[1][1] * y + H[1][2]) / w];
}

// radial lens distortion (same model as the server: x_d = x * (1 + k1 r^2 + k2 r^4))
function distort(p, K, dist) {
  const x = (p[0] - K[0][2]) / K[0][0], y = (p[1] - K[1][2]) / K[1][1];
  const r2 = x * x + y * y, f = 1 + dist[0] * r2 + dist[1] * r2 * r2;
  return [x * f * K[0][0] + K[0][2], y * f * K[1][1] + K[1][2]];
}

function drawOverlay(c, map, lw) {
  const H = st.preview?.H;
  if (!H) return;
  const sx = st.size[0] / st.preview.image_size[0], sy = st.size[1] / st.preview.image_size[1];
  const K = st.preview.pose?.K, dist = st.preview.dist || [0, 0];
  const proj = (x, y) => {
    let p = applyH(H, x, y);
    if (!p) return null;
    if (K && (dist[0] || dist[1])) p = distort(p, K, dist);
    return map(p[0] * sx, p[1] * sy);
  };
  c.lineWidth = 1.5 * lw;
  c.strokeStyle = "rgba(61, 214, 140, .9)";
  for (const r of [SPEC.bull_inner, SPEC.bull_outer, SPEC.triple_inner, SPEC.triple_outer, SPEC.double_inner, SPEC.double_outer]) {
    c.beginPath();
    let started = false;
    for (let k = 0; k <= 120; k++) {
      const a = (k / 120) * 2 * Math.PI;
      const p = proj(r * Math.cos(a), r * Math.sin(a));
      if (!p) { started = false; continue; }
      if (!started) { c.moveTo(p[0], p[1]); started = true; } else c.lineTo(p[0], p[1]);
    }
    c.stroke();
  }
  for (let i = 0; i < 20; i++) {
    const a = ((90 - 9 - i * 18) * Math.PI) / 180;
    const p0 = proj(SPEC.bull_outer * Math.cos(a), SPEC.bull_outer * Math.sin(a));
    const p1 = proj(SPEC.double_outer * Math.cos(a), SPEC.double_outer * Math.sin(a));
    if (p0 && p1) { c.beginPath(); c.moveTo(p0[0], p0[1]); c.lineTo(p1[0], p1[1]); c.stroke(); }
  }
  c.fillStyle = "rgba(255,255,255,.85)";
  c.font = `${Math.round(16 * lw)}px system-ui`;
  c.textAlign = "center";
  ORDER.forEach((n, i) => {
    const a = ((90 - i * 18) * Math.PI) / 180;
    const p = proj(188 * Math.cos(a), 188 * Math.sin(a));
    if (p) c.fillText(String(n), p[0], p[1]);
  });
}

function draw() {
  if (!ctx || !st.img) return;
  const lw = Math.max(1, st.size[0] / 1000);
  ctx.drawImage(st.img, 0, 0);
  drawOverlay(ctx, (x, y) => [x, y], lw);
  for (const [name, p] of Object.entries(st.points)) {
    const res = st.preview?.residuals?.[name];
    const bad = res !== undefined && res > 4;
    ctx.strokeStyle = bad ? "#e5484d" : name === st.drag?.name ? "#f5b30a" : "#f5d90a";
    ctx.lineWidth = 2 * lw;
    ctx.beginPath(); ctx.arc(p[0], p[1], 9 * lw, 0, 2 * Math.PI); ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(p[0] - 14 * lw, p[1]); ctx.lineTo(p[0] - 4 * lw, p[1]);
    ctx.moveTo(p[0] + 4 * lw, p[1]); ctx.lineTo(p[0] + 14 * lw, p[1]);
    ctx.moveTo(p[0], p[1] - 14 * lw); ctx.lineTo(p[0], p[1] - 4 * lw);
    ctx.moveTo(p[0], p[1] + 4 * lw); ctx.lineTo(p[0], p[1] + 14 * lw);
    ctx.stroke();
    ctx.font = `bold ${Math.round(15 * lw)}px system-ui`;
    ctx.lineWidth = 4 * lw;
    ctx.strokeStyle = "#000";
    ctx.strokeText(name, p[0] + 12 * lw, p[1] - 12 * lw);
    ctx.fillStyle = bad ? "#ff9b9e" : "#fff";
    ctx.fillText(name, p[0] + 12 * lw, p[1] - 12 * lw);
  }
}

// --------------------------------------------------------------------------- server round trips
function payload() {
  return { image_size: st.size, points: Object.entries(st.points).map(([name, [x, y]]) => ({ name, x, y })), refine: st.refine };
}

let previewSeq = 0;
async function refreshPreview() {
  if (Object.keys(st.points).length < 4 || !st.size) { st.preview = null; renderMain(); return; }
  const seq = ++previewSeq;
  try {
    const r = await api(`/api/calibration/${encodeURIComponent(st.cam)}/preview`, { method: "POST", body: payload() });
    if (seq !== previewSeq) return;
    st.preview = r;
  } catch (e) {
    if (seq !== previewSeq) return;
    st.preview = null;
    toast(e.message, "warn");
  }
  renderMain();
}

async function save() {
  const r = await guard(() => api(`/api/calibration/${encodeURIComponent(st.cam)}`, { method: "PUT", body: payload() }));
  if (r) {
    st.preview = r;
    const rr = r.refine_result;
    if (rr && !rr.accepted) toast(`Auto-Feinjustierung nicht übernommen: ${rr.message}`, "warn");
    toast(`Kalibrierung gespeichert${rr?.accepted ? ` und feinjustiert (${rr.edge_points} Kantenpunkte)` : ` (${r.rms_px.toFixed(2)} px)`}. Board leer lassen – Referenz wird aufgenommen.`);
    renderMain();
    const next = cams().find((c) => !c.calibrated && c.id !== st.cam);
    if (next) setTimeout(() => selectCam(next.id), 600);
  }
}

async function refineNow() {
  const r = await guard(() => api(`/api/calibration/${encodeURIComponent(st.cam)}/refine`, { method: "POST" }));
  if (!r) return;
  const rr = r.refine_result;
  if (rr?.accepted) {
    st.preview = r;
    toast(`Feinjustiert: ${rr.message}`);
    await loadImage();
  } else {
    toast(`Feinjustierung nicht möglich: ${rr?.message || "unbekannter Fehler"}`, "warn");
  }
  renderMain();
}

export function onHide() { st.drag = null; }
