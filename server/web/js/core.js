// Shared helpers: API calls, live state, toasts, modal, escaping.

export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (!res.ok) {
    let msg = data?.detail ?? `${res.status} ${res.statusText}`;
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join(", ");
    throw new Error(msg);
  }
  return data;
}

// --------------------------------------------------------------------------- live state store
const listeners = new Set();
export const store = { state: null, connected: false };

export function onState(fn) { listeners.add(fn); return () => listeners.delete(fn); }
function notify() { for (const fn of listeners) { try { fn(store.state); } catch (e) { console.error(e); } } }

export function setState(full) { store.state = full; notify(); }

const eventHandlers = new Map();
export function onEvent(type, fn) {
  if (!eventHandlers.has(type)) eventHandlers.set(type, new Set());
  eventHandlers.get(type).add(fn);
}

export function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const base = location.pathname.replace(/[^/]*$/, "");
  let ws;
  let pingTimer;
  const open = () => {
    ws = new WebSocket(`${proto}://${location.host}${base}ws`);
    ws.onopen = () => {
      store.connected = true;
      notify();
      pingTimer = setInterval(() => ws.readyState === 1 && ws.send("ping"), 15000);
    };
    ws.onmessage = (m) => {
      const msg = JSON.parse(m.data);
      if (msg.type === "state") {
        const { type, ...full } = msg;
        setState(full);
      } else if (msg.type === "engine" && store.state) {
        store.state.engine = msg.engine;
        if (msg.cameras) store.state.cameras = msg.cameras;
        if ("recording" in msg) store.state.recording = msg.recording;
        notify();
      } else if (msg.type === "recording" && store.state) {
        store.state.recording = msg.recording;
        notify();
      }
      for (const fn of eventHandlers.get(msg.type) ?? []) fn(msg);
    };
    ws.onclose = () => {
      store.connected = false;
      clearInterval(pingTimer);
      notify();
      setTimeout(open, 1500);
    };
    ws.onerror = () => ws.close();
  };
  open();
}

// --------------------------------------------------------------------------- UI feedback
export function toast(text, kind = "") {
  const box = document.getElementById("toasts");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = text;
  box.appendChild(el);
  setTimeout(() => el.remove(), kind === "err" ? 6000 : 3200);
}

let flashTimer;
export function flash(main, sub = "", kind = "") {
  const el = document.getElementById("flash");
  el.className = `flash ${kind}`;
  el.innerHTML = `${esc(main)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}`;
  el.hidden = false;
  requestAnimationFrame(() => el.classList.add("show"));
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { el.classList.remove("show"); setTimeout(() => (el.hidden = true), 200); }, 1300);
}

export async function guard(fn, okText) {
  try {
    const r = await fn();
    if (okText) toast(okText);
    return r;
  } catch (e) {
    toast(e.message || String(e), "err");
    return undefined;
  }
}

// --------------------------------------------------------------------------- modal
export function openModal(title, bodyHtml, onMount) {
  const dlg = document.getElementById("modal");
  dlg.innerHTML = `<div class="modal-head"><strong>${esc(title)}</strong>
    <button class="btn sm ghost" data-close aria-label="Schließen">✕</button></div>
    <div class="modal-body">${bodyHtml}</div>`;
  dlg.querySelector("[data-close]").onclick = () => dlg.close();
  dlg.onclick = (e) => { if (e.target === dlg) dlg.close(); };
  if (!dlg.open) dlg.showModal();
  onMount?.(dlg.querySelector(".modal-body"), () => dlg.close());
  return dlg;
}

export function closeModal() { const d = document.getElementById("modal"); if (d.open) d.close(); }

export const fmtTime = (ts) => new Date(ts * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" });
