// Game view: setup, scoreboard, current turn with tap-to-correct, manual entry, demo controls.
import { api, closeModal, esc, flash, guard, onEvent, openModal, store, toast } from "./core.js";
import { boardSVG, eventToBoard, hitLabel, scorePoint } from "./board.js";

const LOW_CONF = 0.8;
let root;
let lastKey = "";

const PRESETS = [
  { id: "501", label: "501", mode: "x01", settings: { start: 501 } },
  { id: "301", label: "301", mode: "x01", settings: { start: 301 } },
  { id: "701", label: "701", mode: "x01", settings: { start: 701 } },
  { id: "cricket", label: "Cricket", mode: "cricket", settings: { variant: "standard" } },
  { id: "cutthroat", label: "Cut-Throat", mode: "cricket", settings: { variant: "cutthroat" } },
  { id: "practice", label: "Training", mode: "practice", settings: {} },
];

const setup = JSON.parse(localStorage.getItem("dv-setup") || "null") || {
  preset: "501", in: "straight", out: "double", legs: 1, players: ["Spieler 1", "Spieler 2"],
};
const saveSetup = () => localStorage.setItem("dv-setup", JSON.stringify(setup));

export function mount(el) {
  root = el;
  onEvent("detection", (msg) => {
    const loc = msg.located;
    const conf = Math.round(loc.confidence * 100);
    if (msg.result?.accepted === false && msg.result.reason === "awaiting_takeout") {
      flash(loc.hit.label, "ignoriert: erst Darts ziehen", "warn");
    } else if (msg.result?.bust) {
      flash("BUST", `${loc.hit.label} · ${conf}%`, "bad");
    } else {
      flash(loc.hit.label, `${loc.hit.score} Punkte · ${conf}% sicher`, loc.confidence < LOW_CONF ? "warn" : "");
    }
    if (navigator.vibrate) navigator.vibrate(30);
  });
  onEvent("takeout", () => toast("Darts gezogen – nächster Spieler"));
  onEvent("undetected", () => toast("Bewegung erkannt, aber kein Dart gefunden. Ggf. manuell eintragen.", "warn"));
}

export function update(state) {
  if (!root || !state) return;
  const s = state.session;
  const key = JSON.stringify([s.game, s.awaiting_takeout, s.notice, state.simulation, state.engine?.needs_reference,
    state.engine?.paused, state.cameras?.map((c) => [c.id, c.connected, c.calibrated]), store.connected]);
  if (key === lastKey) return;
  // don't rebuild the setup form while someone is typing a player name
  if (!s.game && document.activeElement?.tagName === "INPUT" && root.contains(document.activeElement)) return;
  lastKey = key;
  if (!s.game) renderSetup(state);
  else renderGame(state);
}

// =========================================================================== setup
function renderSetup(state) {
  const p = PRESETS.find((x) => x.id === setup.preset) || PRESETS[0];
  const isX01 = p.mode === "x01";
  root.innerHTML = `
    <div class="stack setup">
      ${systemBanners(state)}
      <div class="card stack">
        <h2>Neues Spiel</h2>
        <div><h3>Spielart</h3>
          <div class="seg" data-group="preset">${PRESETS.map((x) => `<button data-v="${x.id}" class="${x.id === p.id ? "on" : ""}">${x.label}</button>`).join("")}</div>
        </div>
        ${isX01 ? `
        <div class="grid two">
          <div><h3>Check-in</h3><div class="seg" data-group="in">${seg(["straight", "Single"], ["double", "Double"], ["master", "Master"], setup.in)}</div></div>
          <div><h3>Check-out</h3><div class="seg" data-group="out">${seg(["straight", "Single"], ["double", "Double"], ["master", "Master"], setup.out)}</div></div>
        </div>` : ""}
        ${p.mode !== "practice" ? `<div><h3>Legs zum Sieg</h3><div class="seg" data-group="legs">${[1, 2, 3, 4, 5].map((n) => `<button data-v="${n}" class="${n === setup.legs ? "on" : ""}">${n}</button>`).join("")}</div></div>` : ""}
        <div><h3>Spieler</h3>
          <div class="players-edit">
            ${setup.players.map((n, i) => `<div class="row"><input type="text" value="${esc(n)}" data-player="${i}" maxlength="20" aria-label="Spieler ${i + 1}">
              <button class="btn sm ghost" data-remove="${i}" ${setup.players.length < 2 ? "disabled" : ""} aria-label="Entfernen">✕</button></div>`).join("")}
          </div>
          <button class="btn sm" data-add ${setup.players.length >= 8 ? "disabled" : ""} style="margin-top:8px">+ Spieler</button>
        </div>
        <button class="btn primary big" data-start>Spiel starten</button>
      </div>
    </div>`;

  root.querySelectorAll("[data-group] button").forEach((b) => (b.onclick = () => {
    const g = b.parentElement.dataset.group;
    setup[g] = g === "legs" ? Number(b.dataset.v) : b.dataset.v;
    saveSetup(); lastKey = ""; update(store.state);
  }));
  root.querySelectorAll("[data-player]").forEach((inp) => (inp.oninput = () => { setup.players[+inp.dataset.player] = inp.value; saveSetup(); }));
  root.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = () => { setup.players.splice(+b.dataset.remove, 1); saveSetup(); lastKey = ""; update(store.state); }));
  root.querySelector("[data-add]").onclick = () => { setup.players.push(`Spieler ${setup.players.length + 1}`); saveSetup(); lastKey = ""; update(store.state); };
  root.querySelector("[data-start]").onclick = () => {
    const players = setup.players.map((n) => n.trim()).filter(Boolean);
    const settings = { ...p.settings, legs: setup.legs };
    if (isX01) Object.assign(settings, { in: setup.in, out: setup.out });
    guard(() => api("/api/game", { method: "POST", body: { mode: p.mode, players, settings } }));
  };
}

const seg = (...args) => {
  const cur = args.pop();
  return args.map(([v, l]) => `<button data-v="${v}" class="${v === cur ? "on" : ""}">${l}</button>`).join("");
};

// =========================================================================== banners
function systemBanners(state) {
  const out = [];
  if (!store.connected) out.push(`<div class="banner err">Keine Verbindung zum Server – verbinde neu…</div>`);
  const cams = state.cameras || [];
  const ready = cams.filter((c) => c.connected && c.calibrated);
  if (!cams.length) {
    out.push(`<div class="banner info">Noch keine Kameras eingerichtet. <a class="btn sm" href="#cameras">Kameras einrichten</a></div>`);
  } else if (!ready.length) {
    const uncal = cams.filter((c) => c.connected && !c.calibrated);
    out.push(uncal.length
      ? `<div class="banner warn">Kamera verbunden, aber nicht kalibriert. Darts nur manuell. <a class="btn sm" href="#calibrate">Kalibrieren</a></div>`
      : `<div class="banner warn">Keine Kamera erreichbar – Darts bitte manuell eintragen.</div>`);
  } else if (ready.length < cams.filter((c) => c.enabled !== false).length) {
    out.push(`<div class="banner warn">Nur ${ready.length} von ${cams.length} Kameras aktiv – Erkennung ungenauer.</div>`);
  }
  if (state.engine?.paused) out.push(`<div class="banner info">Erkennung pausiert. <button class="btn sm" data-resume>Fortsetzen</button></div>`);
  if (state.engine?.needs_reference && ready.length) {
    out.push(`<div class="banner warn">Board leeren und Referenzbild aufnehmen. <button class="btn sm" data-reference>Board ist leer</button></div>`);
  }
  return out.join("");
}

function bindBanners() {
  root.querySelector("[data-reference]")?.addEventListener("click", () => guard(() => api("/api/engine/reference", { method: "POST" }), "Referenz wird aufgenommen"));
  root.querySelector("[data-resume]")?.addEventListener("click", () => guard(() => api("/api/engine/pause", { method: "POST", body: { on: false } })));
}

// =========================================================================== game
function renderGame(state) {
  const s = state.session;
  const g = s.game;
  const cur = g.current_turn;
  const shown = cur || (s.awaiting_takeout || g.winner !== null ? g.last_turn : null);
  const darts = shown ? shown.darts : [];
  const curPlayer = g.current_player;
  const turnOwner = shown ? shown.player : curPlayer;

  const slots = [0, 1, 2].map((i) => {
    const d = darts[i];
    if (!d) return `<div class="dart-slot" data-add-dart title="Dart manuell eintragen">+</div>`;
    const low = d.source === "auto" && d.confidence !== undefined && d.confidence < LOW_CONF;
    const cls = ["dart-slot", "filled", low ? "low" : "", d.corrected ? "corrected" : "", shown.bust ? "bust" : ""].join(" ");
    const sub = d.corrected ? "korrigiert" : d.source === "manual" ? "manuell" : d.confidence !== undefined ? `${Math.round(d.confidence * 100)}%` : "";
    return `<div class="${cls}" data-event="${d.event}" title="Tippen zum Korrigieren">${esc(d.label)}<span class="sub">${esc(sub)}</span></div>`;
  }).join("");

  const markers = darts.filter((d) => d.x !== undefined).map((d, i) => ({ x: d.x, y: d.y, n: i + 1, kind: d.confidence < LOW_CONF ? "low" : "" }));
  const turnSum = shown ? (shown.bust ? "Bust – 0 Punkte" : `${shown.points} Punkte`) : "";
  const winner = g.winner !== null ? g.players[g.winner].name : null;

  root.innerHTML = `
    <div class="stack">
      ${systemBanners(state)}
      <div class="game-head">
        <div class="game-title">${esc(g.title)}${g.legs_to_win > 1 ? ` · Leg ${g.leg} · First to ${g.legs_to_win}` : ""}</div>
        <div class="row"><button class="btn sm ghost" data-menu>Spiel ▾</button></div>
      </div>
      ${winner ? `<div class="card" style="border-color:var(--amber);text-align:center">
          <div style="font-size:42px">🏆</div><h2>${esc(winner)} gewinnt!</h2>
          <div class="row" style="justify-content:center"><button class="btn primary" data-rematch>Revanche</button><button class="btn" data-newgame>Neues Spiel</button></div>
        </div>` : ""}
      <div class="game-layout">
        <div class="stack">
          ${g.mode === "cricket" ? cricketTable(g) : playerCards(g)}
          ${s.notice ? `<div class="banner ${s.notice === "Bust!" ? "err" : "info"}"><strong>${esc(s.notice)}</strong>
              ${s.awaiting_takeout ? `<button class="btn sm" data-next>Weiter ▸</button>` : ""}</div>` : ""}
          <div class="card tight">
            <div class="row spread" style="margin-bottom:8px">
              <strong>${turnOwner !== null && turnOwner !== undefined ? esc(g.players[turnOwner].name) : ""}</strong>
              ${g.checkout && !s.awaiting_takeout ? `<div class="checkout"><span class="muted small">Checkout</span>${g.checkout.map((c) => `<span class="badge">${esc(c)}</span>`).join("")}</div>` : ""}
            </div>
            <div class="turn">${slots}</div>
            <div class="turn-sum">${turnSum}</div>
          </div>
          <div class="actions">
            <button class="btn big" data-undo ${g.event_count ? "" : "disabled"}>↶ Zurück</button>
            <button class="btn big" data-manual ${winner ? "disabled" : ""}>✎ Manuell</button>
            <button class="btn big primary" data-next ${winner ? "disabled" : ""}>Weiter ▸</button>
          </div>
          ${state.simulation ? demoPanel() : ""}
        </div>
        <div class="card tight board-wrap">${boardSVG({ markers })}</div>
      </div>
    </div>`;

  bindBanners();
  root.querySelectorAll("[data-event]").forEach((el) => (el.onclick = () => dartDialog({ event: +el.dataset.event, current: el.firstChild.textContent })));
  root.querySelectorAll("[data-add-dart], [data-manual]").forEach((el) => (el.onclick = () => dartDialog({})));
  root.querySelectorAll("[data-next]").forEach((el) => (el.onclick = () => guard(() => api("/api/game/next", { method: "POST" }))));
  root.querySelector("[data-undo]").onclick = () => guard(() => api("/api/game/undo", { method: "POST" }));
  root.querySelector("[data-menu]").onclick = gameMenu;
  root.querySelector("[data-rematch]")?.addEventListener("click", () => guard(() => api("/api/game/rematch", { method: "POST" })));
  root.querySelector("[data-newgame]")?.addEventListener("click", () => guard(() => api("/api/game", { method: "DELETE" })));
  root.querySelectorAll("[data-sim]").forEach((b) => (b.onclick = () => {
    const v = b.dataset.sim;
    if (v === "takeout") guard(() => api("/api/sim/takeout", { method: "POST" }));
    else guard(() => api("/api/sim/throw", { method: "POST", body: v === "random" ? {} : { label: v } }));
  }));
}

function playerCards(g) {
  return `<div class="players">${g.players.map((p, i) => {
    const st = p.stats || {};
    const meta = g.mode === "x01"
      ? [`Ø ${st.average?.toFixed(1) ?? "0.0"}`, `${st.darts ?? 0} Darts`, g.legs_to_win > 1 ? `Legs ${p.legs}` : ""]
      : [`${st.darts ?? 0} Darts`];
    return `<div class="player ${i === g.current_player ? "current" : ""} ${i === g.winner ? "winner" : ""}">
      <div class="name"><span>${esc(p.name)}</span>${g.mode === "x01" && p.opened === false ? `<span class="badge warn">Double-In</span>` : ""}</div>
      <div class="score">${p.score}</div>
      <div class="meta">${meta.filter(Boolean).map((m) => `<span>${m}</span>`).join("")}</div>
    </div>`;
  }).join("")}</div>`;
}

const MARK = ["", "╱", "✕", "Ⓧ"];

function cricketTable(g) {
  const targets = g.targets || [20, 19, 18, 17, 16, 15, 25];
  const head = g.players.map((p, i) => `<th class="${i === g.current_player ? "cur" : ""}">${esc(p.name)}</th>`).join("");
  const rows = targets.map((t) => {
    const allClosed = g.players.every((p) => p.marks[String(t)] >= 3);
    return `<tr class="${allClosed ? "closed" : ""}"><th class="num">${t === 25 ? "Bull" : t}</th>${g.players.map((p, i) =>
      `<td class="marks ${i === g.current_player ? "cur" : ""}">${MARK[Math.min(p.marks[String(t)], 3)]}</td>`).join("")}</tr>`;
  }).join("");
  const pts = g.players.map((p, i) => `<td class="pts ${i === g.current_player ? "cur" : ""}">${p.score}</td>`).join("");
  const mpr = g.players.map((p) => `<td class="muted small">MPR ${p.stats?.mpr ?? 0}</td>`).join("");
  return `<div class="card tight"><table class="cricket"><thead><tr><th></th>${head}</tr></thead>
    <tbody>${rows}<tr><th>Punkte</th>${pts}</tr><tr><th></th>${mpr}</tr></tbody></table></div>`;
}

function demoPanel() {
  return `<div class="card tight">
    <div class="row spread"><strong>Demo-Modus</strong><span class="muted small">simulierte Kameras</span></div>
    <div class="row" style="margin-top:10px">
      <button class="btn sm" data-sim="random">🎯 Zufallswurf</button>
      <button class="btn sm" data-sim="T20">T20</button>
      <button class="btn sm" data-sim="D16">D16</button>
      <button class="btn sm" data-sim="Bull">Bull</button>
      <button class="btn sm" data-sim="takeout">✋ Darts ziehen</button>
    </div></div>`;
}

function gameMenu() {
  openModal("Spiel", `<div class="stack">
      <button class="btn big" data-m="rematch" style="width:100%">Revanche (gleiche Einstellungen)</button>
      <button class="btn big" data-m="reference" style="width:100%">Board ist leer – Referenz neu</button>
      <button class="btn big danger" data-m="end" style="width:100%">Spiel beenden</button>
    </div>`, (body, close) => {
    body.querySelectorAll("[data-m]").forEach((b) => (b.onclick = async () => {
      close();
      const m = b.dataset.m;
      if (m === "rematch") await guard(() => api("/api/game/rematch", { method: "POST" }));
      if (m === "reference") await guard(() => api("/api/engine/reference", { method: "POST" }), "Referenz wird aufgenommen");
      if (m === "end" && confirm("Spiel wirklich beenden?")) await guard(() => api("/api/game", { method: "DELETE" }));
    }));
  });
}

// =========================================================================== dart entry / correction dialog
function dartDialog({ event = null, current = "" }) {
  let mult = 1;
  const title = event === null ? "Dart eintragen" : `Korrigieren (${current})`;
  const html = `
    <p class="muted small" style="margin-top:0">Feld auf der Scheibe antippen oder unten wählen.</p>
    <div class="board-wrap" style="max-width:340px">${boardSVG({ compact: false })}</div>
    <div class="row" style="justify-content:center;margin:12px 0">
      <div class="seg" data-mult><button data-v="1" class="on">Single</button><button data-v="2">Double</button><button data-v="3">Triple</button></div>
    </div>
    <div class="keypad">
      ${Array.from({ length: 20 }, (_, i) => `<button data-n="${i + 1}">${i + 1}</button>`).join("")}
      <button data-label="25" class="wide">25</button><button data-label="Bull" class="wide">Bull</button><button data-label="Miss">Miss</button>
    </div>`;
  openModal(title, html, (body, close) => {
    const submit = async (label) => {
      close();
      if (event === null) await guard(() => api("/api/game/dart", { method: "POST", body: { label } }));
      else await guard(() => api(`/api/game/dart/${event}`, { method: "PUT", body: { label } }));
    };
    body.querySelectorAll("[data-mult] button").forEach((b) => (b.onclick = () => {
      mult = +b.dataset.v;
      body.querySelectorAll("[data-mult] button").forEach((x) => x.classList.toggle("on", x === b));
    }));
    body.querySelectorAll("[data-n]").forEach((b) => (b.onclick = () => submit(hitLabel(+b.dataset.n, mult))));
    body.querySelectorAll("[data-label]").forEach((b) => (b.onclick = () => submit(b.dataset.label)));
    const svg = body.querySelector("svg");
    svg.style.cursor = "pointer";
    svg.addEventListener("click", (ev) => {
      const p = eventToBoard(svg, ev);
      const h = scorePoint(p.x, p.y);
      submit(hitLabel(h.number, h.multiplier));
    });
  });
}

export function onShow() { lastKey = ""; update(store.state); }
export function closeDialogs() { closeModal(); }
