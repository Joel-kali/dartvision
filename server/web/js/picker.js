// "What was really hit?" dialog for test recordings: mark the dart tip in a zoomable camera image
// (exact position in board mm) or simply pick the field on the board / keypad.
import { api, esc, openModal, toast } from "./core.js";
import { boardSVG, eventToBoard, hitLabel, scorePoint } from "./board.js";

const fmt = (v, d = 1) => Number(v).toFixed(d).replace(".", ",");

/**
 * rid, eventId: the analysis whose camera images are shown (may be null: then only the field picker).
 * Resolves with {label, x?, y?} or null when cancelled.
 */
export function pickHit({ title = "Was wurde getroffen?", rid = null, eventId = null, hint = "" } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };
    const html = `
      ${hint ? `<p class="muted small" style="margin-top:0">${esc(hint)}</p>` : ""}
      <div class="seg" data-mode style="margin-bottom:12px">
        <button data-v="image" class="${eventId ? "on" : ""}" ${eventId ? "" : "disabled"}>Im Kamerabild</button>
        <button data-v="field" class="${eventId ? "" : "on"}">Feld wählen</button>
      </div>
      <div data-pane="image" ${eventId ? "" : "hidden"}>
        <div class="row" data-cams style="margin-bottom:8px"></div>
        <div class="zoomer" data-zoomer><div class="zoomer-inner"><img alt="Kamerabild" draggable="false"><svg class="zoomer-marks"></svg></div></div>
        <div class="row spread" style="margin-top:8px">
          <span class="muted small" data-zhint>Tippen = vergrößern, dann die Dartspitze antippen. Ziehen verschiebt.</span>
          <div class="row"><button class="btn sm" data-zoom="-1" aria-label="Verkleinern">−</button><button class="btn sm" data-zoom="1" aria-label="Vergrößern">+</button><button class="btn sm ghost" data-zoom="0">Ganz</button></div>
        </div>
        <div class="legend small muted"><span class="lg det"></span> erkannt <span class="lg tru"></span> Wahrheit</div>
        <div class="row spread pick-result" style="margin-top:10px">
          <div data-result class="muted">Noch keine Spitze markiert</div>
          <button class="btn primary" data-take disabled>Übernehmen</button>
        </div>
      </div>
      <div data-pane="field" ${eventId ? "hidden" : ""}>
        <div class="board-wrap" style="max-width:320px">${boardSVG({ compact: false })}</div>
        <div class="row" style="justify-content:center;margin:12px 0">
          <div class="seg" data-mult><button data-v="1" class="on">Single</button><button data-v="2">Double</button><button data-v="3">Triple</button></div>
        </div>
        <div class="keypad">
          ${Array.from({ length: 20 }, (_, i) => `<button data-n="${i + 1}">${i + 1}</button>`).join("")}
          <button data-label="25" class="wide">25</button><button data-label="Bull" class="wide">Bull</button><button data-label="Miss">Miss</button>
        </div>
      </div>`;
    const dlg = openModal(title, html, (body, close) => {
      const submit = (v) => { finish(v); close(); };
      // ------------------------------------------------ mode switch
      body.querySelectorAll("[data-mode] button").forEach((b) => (b.onclick = () => {
        body.querySelectorAll("[data-mode] button").forEach((x) => x.classList.toggle("on", x === b));
        body.querySelectorAll("[data-pane]").forEach((p) => (p.hidden = p.dataset.pane !== b.dataset.v));
      }));
      // ------------------------------------------------ field picker
      let mult = 1;
      body.querySelectorAll("[data-mult] button").forEach((b) => (b.onclick = () => {
        mult = +b.dataset.v;
        body.querySelectorAll("[data-mult] button").forEach((x) => x.classList.toggle("on", x === b));
      }));
      body.querySelectorAll("[data-n]").forEach((b) => (b.onclick = () => submit({ label: hitLabel(+b.dataset.n, mult) })));
      body.querySelectorAll("[data-label]").forEach((b) => (b.onclick = () => submit({ label: b.dataset.label })));
      const svg = body.querySelector("[data-pane=field] svg");
      svg.style.cursor = "pointer";
      svg.addEventListener("click", (ev) => {
        const p = eventToBoard(svg, ev);
        const h = scorePoint(p.x, p.y);
        submit({ label: hitLabel(h.number, h.multiplier) });     // a tap on the drawing is no exact position
      });
      // ------------------------------------------------ camera image
      if (eventId) setupImagePane(body, rid, eventId, submit);
    });
    dlg.addEventListener("close", () => finish(null), { once: true });
  });
}

async function setupImagePane(body, rid, eventId, submit) {
  let detail;
  try {
    detail = await api(`/api/recordings/${encodeURIComponent(rid)}/events/${encodeURIComponent(eventId)}`);
  } catch (e) {
    toast(e.message, "err");
    return;
  }
  const cams = Object.entries(detail.camera || {});
  if (!cams.length) return;
  const zoomer = body.querySelector("[data-zoomer]");
  const inner = zoomer.querySelector(".zoomer-inner");
  const img = inner.querySelector("img");
  const marks = inner.querySelector("svg");
  const resultEl = body.querySelector("[data-result]");
  const takeBtn = body.querySelector("[data-take]");
  let cam = null, size = [1280, 720];
  let s = 1, tx = 0, ty = 0;
  let pick = null;            // {cam, px, py, x, y, label}

  const camBar = body.querySelector("[data-cams]");
  camBar.innerHTML = `<div class="seg">${cams.map(([cid], i) => `<button data-cam="${esc(cid)}" class="${i ? "" : "on"}">${esc(cid.toUpperCase())}</button>`).join("")}</div>`;
  camBar.querySelectorAll("[data-cam]").forEach((b) => (b.onclick = () => {
    camBar.querySelectorAll("[data-cam]").forEach((x) => x.classList.toggle("on", x === b));
    show(b.dataset.cam);
  }));

  const base = () => zoomer.clientWidth / size[0];          // css px per image px at zoom 1
  function clamp() {
    const w = zoomer.clientWidth, h = zoomer.clientHeight;
    tx = Math.min(0, Math.max(w - w * s, tx));
    ty = Math.min(0, Math.max(h - h * s, ty));
  }
  function apply() {
    clamp();
    inner.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
    drawMarks();
  }
  function zoomAt(ns, cx, cy) {
    ns = Math.max(1, Math.min(12, ns));
    tx = cx - ((cx - tx) / s) * ns;
    ty = cy - ((cy - ty) / s) * ns;
    s = ns;
    apply();
  }
  const toImage = (cx, cy) => [((cx - tx) / s) / base(), ((cy - ty) / s) / base()];

  function drawMarks() {
    const r = 9 / s / base();          // constant size on screen
    const sw = 2 / s / base();
    const pts = cams.find(([c]) => c === cam)?.[1]?.points || {};
    let out = "";
    if (pts.detected) out += `<circle cx="${pts.detected[0]}" cy="${pts.detected[1]}" r="${r}" fill="none" stroke="#4cc9f0" stroke-width="${sw}"/>`;
    const tru = pick && pick.cam === cam ? [pick.px, pick.py] : pts.truth;
    if (tru) {
      out += `<path d="M${tru[0] - r * 1.4} ${tru[1]}H${tru[0] - r * 0.35}M${tru[0] + r * 0.35} ${tru[1]}H${tru[0] + r * 1.4}` +
        `M${tru[0]} ${tru[1] - r * 1.4}V${tru[1] - r * 0.35}M${tru[0]} ${tru[1] + r * 0.35}V${tru[1] + r * 1.4}" stroke="#3dd68c" stroke-width="${sw * 1.2}"/>`;
    }
    marks.innerHTML = out;
  }
  function show(cid) {
    cam = cid;
    const info = detail.camera[cid];
    size = info.size || size;
    zoomer.style.aspectRatio = `${size[0]} / ${size[1]}`;
    marks.setAttribute("viewBox", `0 0 ${size[0]} ${size[1]}`);
    img.src = `/api/recordings/${encodeURIComponent(rid)}/frames/${encodeURIComponent(info.image)}`;
    s = 1; tx = 0; ty = 0;
    requestAnimationFrame(apply);
  }

  async function mark(cx, cy) {
    const [px, py] = toImage(cx, cy);
    if (px < 0 || py < 0 || px > size[0] || py > size[1]) return;
    pick = { cam, px, py };
    drawMarks();
    resultEl.textContent = "Berechne…";
    try {
      const r = await api(`/api/recordings/${encodeURIComponent(rid)}/locate`, {
        method: "POST", body: { event_id: eventId, cam, x: px, y: py } });
      pick = { ...pick, ...r };
      const det = detail.kind === "dart" && detail.x != null ? Math.hypot(detail.x - r.x, detail.y - r.y) : null;
      resultEl.innerHTML = `<strong class="pick-label">${esc(r.label)}</strong> <span class="muted small">r ${fmt(r.r)} mm` +
        `${det != null ? ` · ${fmt(det)} mm neben der Erkennung` : ""}</span>`;
      takeBtn.disabled = false;
    } catch (e) {
      resultEl.textContent = e.message;
    }
  }
  takeBtn.onclick = () => pick?.label && submit({ label: pick.label, x: pick.x, y: pick.y });

  body.querySelectorAll("[data-zoom]").forEach((b) => (b.onclick = () => {
    const d = +b.dataset.zoom;
    const w = zoomer.clientWidth, h = zoomer.clientHeight;
    if (d === 0) { s = 1; tx = 0; ty = 0; apply(); } else zoomAt(d > 0 ? s * 2 : s / 2, w / 2, h / 2);
  }));

  // pointer handling: tap = zoom in / mark, drag = pan, two fingers = pinch, wheel = zoom
  const pointers = new Map();
  let start = null, panned = false, pinch = null;
  const local = (ev) => { const r = zoomer.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
  zoomer.addEventListener("pointerdown", (ev) => {
    zoomer.setPointerCapture(ev.pointerId);
    pointers.set(ev.pointerId, local(ev));
    if (pointers.size === 1) { start = { p: local(ev), tx, ty }; panned = false; }
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), s };
      panned = true;
    }
  });
  zoomer.addEventListener("pointermove", (ev) => {
    if (!pointers.has(ev.pointerId)) return;
    pointers.set(ev.pointerId, local(ev));
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      zoomAt(pinch.s * (d / Math.max(1, pinch.d)), (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
      return;
    }
    if (!start) return;
    const [x, y] = local(ev);
    if (!panned && Math.hypot(x - start.p[0], y - start.p[1]) > 6) panned = true;
    if (panned && s > 1) { tx = start.tx + x - start.p[0]; ty = start.ty + y - start.p[1]; apply(); }
  });
  const up = (ev) => {
    if (!pointers.has(ev.pointerId)) return;
    pointers.delete(ev.pointerId);
    if (pointers.size < 2) pinch = null;
    if (pointers.size === 0) {
      if (start && !panned) {
        const [x, y] = local(ev);
        if (s < 2.5) zoomAt(5, x, y); else mark(x, y);
      }
      start = null;
    }
  };
  zoomer.addEventListener("pointerup", up);
  zoomer.addEventListener("pointercancel", (ev) => { pointers.delete(ev.pointerId); start = null; pinch = null; });
  zoomer.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    const [x, y] = local(ev);
    zoomAt(s * (ev.deltaY < 0 ? 1.25 : 0.8), x, y);
  }, { passive: false });

  show(cams[0][0]);
}
