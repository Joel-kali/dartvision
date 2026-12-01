// Statistics: detection accuracy, recent games and debug captures of the last analyses.
import { api, esc, fmtTime, guard } from "./core.js";

let root;

export function mount(el) { root = el; }
export function update() { /* refreshed on demand only */ }

const KIND = { dart: "Dart", takeout: "Gezogen", removal: "Dart entfernt", disturbance: "Störung", undetected: "Nicht erkannt" };

export async function onShow() {
  root.innerHTML = `<div class="card muted">Lade…</div>`;
  const [stats, games, caps] = await Promise.all([
    guard(() => api("/api/stats")), guard(() => api("/api/games")), guard(() => api("/api/captures")),
  ]);
  const d = stats?.detections || {};
  root.innerHTML = `
    <div class="stack">
      <div class="row spread"><h2 style="margin:0">Statistik</h2><button class="btn sm" data-refresh>↻ Aktualisieren</button></div>
      <div class="stat-tiles">
        <div class="tile"><div class="v">${d.total ?? 0}</div><div class="l">automatisch erkannt</div></div>
        <div class="tile"><div class="v">${d.corrected ?? 0}</div><div class="l">davon korrigiert</div></div>
        <div class="tile"><div class="v">${d.accuracy != null ? (d.accuracy * 100).toFixed(1) + " %" : "–"}</div><div class="l">Trefferquote</div></div>
        <div class="tile"><div class="v">${stats?.engine?.last_analysis_ms ?? "–"}</div><div class="l">ms letzte Analyse</div></div>
      </div>
      <div class="card">
        <h3>Letzte Spiele</h3>
        ${games?.length ? `<table class="list"><thead><tr><th>Datum</th><th>Spiel</th><th>Spieler</th><th>Sieger</th></tr></thead><tbody>
          ${games.map((g) => `<tr><td>${fmtTime(g.created)}</td><td>${esc(g.title)}</td><td>${g.players.map(esc).join(", ")}</td>
            <td>${g.winner ? `🏆 ${esc(g.winner)}` : g.finished ? "–" : `<span class="badge">läuft</span>`}</td></tr>`).join("")}
        </tbody></table>` : `<p class="muted">Noch keine Spiele.</p>`}
      </div>
      <div class="card">
        <h3>Letzte Analysen (Debug)</h3>
        <p class="muted small" style="margin-top:0">Magenta = erkannte Veränderung, gelb = Dartachse, Kreuz = erkannte Spitze, grün = kalibriertes Board.
          Hilfreich, um Fehlerkennungen zu verstehen.</p>
        ${caps?.length ? `<div class="stack">${caps.slice(0, 15).map((c) => `
          <div>
            <div class="row" style="margin-bottom:6px"><strong>${KIND[c.kind] || esc(c.kind)}</strong>
              ${c.located ? `<span class="badge">${esc(c.located.hit.label)}</span><span class="muted small">${Math.round(c.located.confidence * 100)}% · ±${c.located.uncertainty_mm} mm · ${esc(c.located.method)}</span>` : ""}
              <span class="muted small">${fmtTime(c.ts)}</span></div>
            <div class="captures">${c.images.map((f) => `<a href="captures/${encodeURIComponent(f)}" target="_blank"><img loading="lazy" src="captures/${encodeURIComponent(f)}" alt="${esc(f)}"></a>`).join("")}</div>
          </div>`).join("")}</div>` : `<p class="muted">Noch keine Analysen seit dem Start.</p>`}
      </div>
    </div>`;
  root.querySelector("[data-refresh]").onclick = onShow;
}
