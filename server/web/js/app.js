// Entry point: routing between views and the global status pill.
import { api, connect, onEvent, onState, store, toast } from "./core.js";
import { setSpec } from "./board.js";
import * as game from "./game.js";
import * as calibrate from "./calibrate.js";
import * as cameras from "./cameras.js";
import * as history from "./history.js";
import * as record from "./record.js";
import * as settings from "./settings.js";

const VIEWS = { game, calibrate, cameras, history, record, settings };
let current = null;

for (const [name, mod] of Object.entries(VIEWS)) mod.mount(document.getElementById(`view-${name}`));

function route() {
  const name = (location.hash || "#game").slice(1);
  const next = VIEWS[name] ? name : "game";
  if (next === current) return;
  if (current) VIEWS[current].onHide?.();
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== `view-${next}`));
  document.querySelectorAll(".tabbar a").forEach((a) => a.classList.toggle("active", a.dataset.view === next));
  current = next;
  VIEWS[next].onShow?.();
  VIEWS[next].update?.(store.state);
}

const STATE_TEXT = { waiting: "Bereit", motion: "Bewegung…", analysing: "Analysiere…", paused: "Pausiert" };

function updatePill(state) {
  const pill = document.getElementById("status-pill");
  const txt = pill.querySelector(".txt");
  pill.className = "pill";
  if (!store.connected) { pill.classList.add("err"); txt.textContent = "Offline"; return; }
  const cams = state?.cameras || [];
  const ready = cams.filter((c) => c.connected && c.calibrated).length;
  const eng = state?.engine;
  if (!ready) { pill.classList.add("err"); txt.textContent = cams.length ? "Keine Kamera bereit" : "Keine Kameras"; return; }
  const s = eng?.state || "waiting";
  pill.classList.add(s === "waiting" ? "ok" : "busy");
  txt.textContent = `${STATE_TEXT[s] || s} · ${ready}/${cams.length} Kam.${eng?.darts_on_board ? ` · ${eng.darts_on_board} im Board` : ""}`;
}

function updateRecPill(state) {
  const pill = document.getElementById("rec-pill");
  const r = state?.recording;
  pill.hidden = !r?.active;
  if (r?.active) {
    const s = r.summary || {};
    pill.querySelector(".txt").textContent = `REC${s.unconfirmed ? ` · ${s.unconfirmed} offen` : ""}`;
  }
}

onState((state) => {
  updatePill(state);
  updateRecPill(state);
  if (current) VIEWS[current].update?.(state);
});

onEvent("reference", () => toast("Referenzbild des leeren Boards aufgenommen"));
onEvent("removal", () => toast("Dart entfernt"));
onEvent("tracking", (msg) => {
  for (const [cid, info] of Object.entries(msg.cameras || {})) {
    if (info.max_shift_px < 1.5) continue;     // sub-pixel corrections happen silently
    const name = store.state?.cameras?.find((c) => c.id === cid)?.name || cid;
    toast(`${name} hat sich um ${String(info.shift_px).replace(".", ",")} px bewegt – Kalibrierung automatisch nachgeführt`, "warn");
  }
});

window.addEventListener("hashchange", route);
api("/api/settings").then((s) => setSpec(s.board)).catch(() => {});
connect();
route();
