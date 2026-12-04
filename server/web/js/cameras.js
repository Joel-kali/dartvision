// Cameras: connection list with live previews, editing addresses, and sensor settings of the ESP32 firmware.
import { api, esc, guard, openModal, store, toast } from "./core.js";

let root;
let visible = false;
let editing = null;       // array of camera configs while the edit form is open
let lastKey = "";

export function mount(el) { root = el; }

export function onShow() { visible = true; lastKey = ""; update(store.state); }

export function onHide() {
  visible = false;
  // stop the MJPEG previews (they cost WLAN bandwidth on the cameras)
  root?.querySelectorAll("img.live").forEach((img) => { img.src = ""; });
  lastKey = "";
}

export function update(state) {
  if (!root || !visible || !state) return;
  if (editing) return;
  const key = JSON.stringify([state.simulation, state.cameras?.map((c) => [c.id, c.name, c.url, c.connected, c.calibrated])]);
  if (key !== lastKey) { lastKey = key; render(state); }
  else updateStats(state);
}

function render(state) {
  const cams = state.cameras || [];
  root.innerHTML = `
    <div class="stack">
      <div class="card">
        <div class="row spread">
          <h2 style="margin:0">Kameras</h2>
          ${state.simulation ? `<span class="badge warn">Demo-Modus</span>` : `<button class="btn sm" data-edit>Bearbeiten</button>`}
        </div>
        ${state.simulation
          ? `<p class="muted small">Es laufen zwei simulierte Kameras. Echte Kameras nutzt du nach dem Ausschalten des Demo-Modus in den Einstellungen.</p>`
          : `<p class="muted small">Jede ESP32-Kamera bekommt eine feste IP (DHCP-Reservierung im Router). Der Server holt den Bildstrom
              selbst ab (<code>http://IP:81/stream</code>), auf der Kamera muss also nichts eingetragen werden.</p>`}
      </div>
      ${!cams.length ? `<div class="card"><p>Noch keine Kamera eingetragen.</p><button class="btn primary" data-edit>Kamera hinzufügen</button></div>` : ""}
      <div class="grid two">
        ${cams.map((c) => `
          <div class="card cam-card stack" data-cam="${esc(c.id)}">
            <div class="row spread">
              <strong>${esc(c.name)} <span class="muted small">(${esc(c.id)})</span></strong>
              <span class="row">
                ${c.connected ? `<span class="badge ok">online</span>` : `<span class="badge err">offline</span>`}
                ${c.calibrated ? `<span class="badge ok">kalibriert</span>` : `<a class="badge warn" href="#calibrate">nicht kalibriert</a>`}
              </span>
            </div>
            <img class="live" alt="Livebild ${esc(c.name)}" src="${c.connected ? `api/cameras/${encodeURIComponent(c.id)}/live?width=640&fps=4` : ""}">
            <dl class="kv" data-stats></dl>
            ${state.simulation ? "" : `<div class="row">
              <button class="btn sm" data-settings="${esc(c.id)}" ${c.connected ? "" : "disabled"}>Bildeinstellungen</button>
              <a class="btn sm ghost" href="${esc(c.url.startsWith("http") ? c.url : "http://" + c.url)}" target="_blank" rel="noopener">Kamera-Seite ↗</a></div>`}
          </div>`).join("")}
      </div>
    </div>`;
  root.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => startEdit(state)));
  root.querySelectorAll("[data-settings]").forEach((b) => (b.onclick = () => settingsDialog(b.dataset.settings)));
  updateStats(state);
}

function updateStats(state) {
  for (const c of state.cameras || []) {
    const dl = root.querySelector(`[data-cam="${CSS.escape(c.id)}"] [data-stats]`);
    if (!dl) continue;
    const motion = state.engine?.cameras?.[c.id]?.motion;
    const h = c.health || {};
    const num = (v, d = 1) => (v === null || v === undefined ? "–" : Number(v).toFixed(d).replace(".", ","));
    const calib = !c.calibrated ? "–"
      : c.auto_refined ? `auto-feinjustiert · ${num(c.edge_rms_px, 2)} px${c.distortion_k1 ? ` · Verzeichnung k1 ${num(c.distortion_k1, 3)}` : ""}`
      : `${num(c.calibration_rms_px, 2)} px (nur Klickpunkte)`;
    const warns = [...(h.warnings || []), ...(c.calibration_warning ? [`Kalibrierung prüfen: ${c.calibration_warning}`] : [])];
    dl.innerHTML = `
      <dt>Adresse</dt><dd>${esc(c.url)}</dd>
      <dt>Auflösung</dt><dd>${c.resolution ? c.resolution.join(" × ") : "–"}</dd>
      <dt>Bildrate</dt><dd>${c.fps ?? 0} fps ${c.kbps ? `· ${Math.round(c.kbps)} kB/s` : ""}</dd>
      <dt>Bewegung</dt><dd>${motion !== undefined ? (motion * 100).toFixed(2) + " %" : "–"}</dd>
      <dt>Kalibrierung</dt><dd>${calib}</dd>
      ${c.tracking ? `<dt>Nachgeführt</dt><dd>${c.tracking.count}× · zuletzt ${num(c.tracking.shift_px)} px</dd>` : ""}
      ${h.brightness !== undefined ? `<dt>Bildqualität</dt><dd>Helligkeit ${Math.round(h.brightness)} · Schärfe ${Math.round(h.sharpness)}${h.edge_points ? ` · ${h.edge_points} Board-Kanten` : ""}</dd>` : ""}
      ${warns.map((w) => `<dt></dt><dd class="small" style="color:var(--amber)">⚠ ${esc(w)}</dd>`).join("")}
      ${c.last_error ? `<dt>Fehler</dt><dd style="color:var(--red)">${esc(c.last_error)}</dd>` : ""}`;
  }
}

// --------------------------------------------------------------------------- edit list
function startEdit(state) {
  editing = (state.cameras || []).map((c) => ({ id: c.id, name: c.name, url: c.url, stream_url: c.stream_url || "", enabled: c.enabled !== false }));
  if (!editing.length) editing.push({ id: "a", name: "Kamera A", url: "", stream_url: "", enabled: true });
  renderEdit();
}

function renderEdit() {
  root.innerHTML = `
    <div class="card stack">
      <h2>Kameras bearbeiten</h2>
      ${editing.map((c, i) => `
        <div class="card tight stack" style="background:var(--bg-2)">
          <div class="grid" style="grid-template-columns: 90px 1fr">
            <label class="field">ID<input type="text" data-f="id" data-i="${i}" value="${esc(c.id)}" maxlength="24"></label>
            <label class="field">Name<input type="text" data-f="name" data-i="${i}" value="${esc(c.name)}" maxlength="30"></label>
          </div>
          <label class="field">IP-Adresse oder URL<input type="text" data-f="url" data-i="${i}" value="${esc(c.url)}" placeholder="192.168.178.50"></label>
          <details><summary class="muted small">Erweitert</summary>
            <label class="field" style="margin-top:8px">Stream-URL (leer = http://IP:81/stream)<input type="text" data-f="stream_url" data-i="${i}" value="${esc(c.stream_url)}"></label>
          </details>
          <div class="row spread">
            <label class="row small"><span class="switch"><input type="checkbox" data-f="enabled" data-i="${i}" ${c.enabled ? "checked" : ""}><span></span></span> aktiv</label>
            <button class="btn sm danger" data-del="${i}">Entfernen</button>
          </div>
        </div>`).join("")}
      <div class="row">
        <button class="btn" data-add ${editing.length >= 4 ? "disabled" : ""}>+ Kamera</button>
        <span style="flex:1"></span>
        <button class="btn ghost" data-cancel>Abbrechen</button>
        <button class="btn primary" data-save>Speichern</button>
      </div>
    </div>`;
  root.querySelectorAll("[data-f]").forEach((inp) => {
    inp.oninput = inp.onchange = () => {
      const c = editing[+inp.dataset.i];
      c[inp.dataset.f] = inp.type === "checkbox" ? inp.checked : inp.value;
    };
  });
  root.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { editing.splice(+b.dataset.del, 1); renderEdit(); }));
  root.querySelector("[data-add]").onclick = () => {
    const used = new Set(editing.map((c) => c.id));
    const id = "abcd".split("").find((x) => !used.has(x)) || `cam${editing.length + 1}`;
    editing.push({ id, name: `Kamera ${id.toUpperCase()}`, url: "", stream_url: "", enabled: true });
    renderEdit();
  };
  root.querySelector("[data-cancel]").onclick = () => { editing = null; lastKey = ""; update(store.state); };
  root.querySelector("[data-save]").onclick = async () => {
    const r = await guard(() => api("/api/cameras", { method: "PUT", body: editing }), "Kameras gespeichert");
    if (r) { editing = null; lastKey = ""; update(r); }
  };
}

// --------------------------------------------------------------------------- sensor settings (firmware API)
const SLIDERS = [
  ["brightness", "Helligkeit", -2, 2], ["contrast", "Kontrast", -2, 2], ["saturation", "Sättigung", -2, 2],
  ["sharpness", "Schärfe", -2, 2], ["quality", "JPEG-Qualität (klein = besser)", 4, 40],
  ["ae_level", "Belichtungskorrektur", -2, 2], ["aec_value", "Belichtungszeit (manuell)", 0, 1200],
  ["agc_gain", "Verstärkung (manuell)", 0, 30],
];
const SWITCHES = [["aec", "Automatische Belichtung"], ["agc", "Automatische Verstärkung"], ["awb", "Automatischer Weißabgleich"],
  ["hmirror", "Horizontal spiegeln"], ["vflip", "Vertikal spiegeln"]];

async function settingsDialog(cid) {
  const s = await guard(() => api(`/api/cameras/${encodeURIComponent(cid)}/settings`));
  if (!s) return;
  const sizes = s.framesizes || ["VGA", "SVGA", "HD", "SXGA", "UXGA", "FHD"];
  const html = `
    <div class="banner info small" style="margin-bottom:12px">Für eine zuverlässige Erkennung muss sich das Bild zwischen zwei Würfen
      nicht verändern. Licht einschalten, kurz warten, dann <strong>Belichtung fixieren</strong>.</div>
    <div class="row" style="margin-bottom:12px">
      <button class="btn ${s.locked ? "" : "primary"}" data-lock="${s.locked ? 0 : 1}">${s.locked ? "🔓 Fixierung lösen" : "🔒 Belichtung & Weißabgleich fixieren"}</button>
      ${s.locked ? `<span class="badge ok">fixiert</span>` : `<span class="badge warn">automatisch</span>`}
    </div>
    <div class="settings-list">
      <div class="item"><div>Auflösung<div class="desc">HD (1280×720) ist ein guter Kompromiss aus Schärfe und Bildrate.</div></div>
        <select data-k="framesize" style="width:auto">${sizes.map((f) => `<option ${f === s.framesize ? "selected" : ""}>${f}</option>`).join("")}</select></div>
      ${SWITCHES.map(([k, l]) => `<div class="item"><div>${l}</div><label class="switch"><input type="checkbox" data-k="${k}" ${s[k] ? "checked" : ""}><span></span></label></div>`).join("")}
      ${SLIDERS.map(([k, l, min, max]) => s[k] === undefined ? "" : `<div class="item" style="flex-wrap:wrap"><div style="flex:1 1 160px">${l} <span class="muted" data-out="${k}">${s[k]}</span></div>
        <input type="range" min="${min}" max="${max}" step="1" value="${s[k]}" data-k="${k}" style="flex:1 1 200px"></div>`).join("")}
    </div>
    <p class="muted small">Änderungen werden sofort übernommen und auf der Kamera gespeichert. Nach Änderungen die Kalibrierung prüfen.</p>`;
  openModal("Bildeinstellungen", html, (body, close) => {
    let timer;
    const send = (k, v) => {
      clearTimeout(timer);
      timer = setTimeout(() => guard(() => api(`/api/cameras/${encodeURIComponent(cid)}/settings`, { method: "POST", body: { [k]: v } })), 250);
    };
    body.querySelectorAll("[data-k]").forEach((inp) => {
      inp.oninput = () => {
        const k = inp.dataset.k;
        const v = inp.type === "checkbox" ? inp.checked : inp.type === "range" ? Number(inp.value) : inp.value;
        const out = body.querySelector(`[data-out="${k}"]`);
        if (out) out.textContent = v;
        send(k, v);
      };
    });
    body.querySelector("[data-lock]").onclick = async (e) => {
      const on = e.target.dataset.lock === "1";
      const r = await guard(() => api(`/api/cameras/${encodeURIComponent(cid)}/lock`, { method: "POST", body: { on } }));
      if (r) { toast(on ? "Belichtung fixiert" : "Automatik aktiv"); close(); settingsDialog(cid); }
    };
  });
}
