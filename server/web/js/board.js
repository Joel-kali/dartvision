// SVG dartboard: drawing, hit markers and tap-to-select (same geometry and scoring as the server).

export const ORDER = [20, 1, 18, 4, 13, 6, 10, 15, 2, 17, 3, 19, 7, 16, 8, 11, 14, 9, 12, 5];
export const SPEC = { bull_inner: 6.35, bull_outer: 15.9, triple_inner: 99, triple_outer: 107, double_inner: 162, double_outer: 170 };

export function setSpec(spec) { if (spec) Object.assign(SPEC, spec); }

export function hitLabel(number, multiplier) {
  if (!number || !multiplier) return "Miss";
  if (number === 25) return multiplier === 2 ? "Bull" : "25";
  return `${"SDT"[multiplier - 1]}${number}`;
}

export function scorePoint(x, y, spec = SPEC) {
  const r = Math.hypot(x, y);
  if (r <= spec.bull_inner) return { number: 25, multiplier: 2 };
  if (r <= spec.bull_outer) return { number: 25, multiplier: 1 };
  if (r > spec.double_outer) return { number: 0, multiplier: 0 };
  const ang = ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
  const idx = Math.floor((((90 - ang + 9) % 360) + 360) % 360 / 18) % 20;
  const number = ORDER[idx];
  if (r >= spec.triple_inner && r <= spec.triple_outer) return { number, multiplier: 3 };
  if (r >= spec.double_inner) return { number, multiplier: 2 };
  return { number, multiplier: 1 };
}

const pol = (r, deg) => [r * Math.cos((deg * Math.PI) / 180), -r * Math.sin((deg * Math.PI) / 180)];

function sector(r0, r1, a0, a1) {
  const [x0, y0] = pol(r1, a0), [x1, y1] = pol(r1, a1), [x2, y2] = pol(r0, a1), [x3, y3] = pol(r0, a0);
  return `M${x0} ${y0} A${r1} ${r1} 0 0 1 ${x1} ${y1} L${x2} ${y2} A${r0} ${r0} 0 0 0 ${x3} ${y3}Z`;
}

const C = { black: "#1c1c1c", cream: "#ecdcb8", red: "#d33b3f", green: "#2b8a4b", wire: "#9aa3ab" };

/** Returns an SVG string. markers: [{x, y, label, kind}] in board mm. highlight: calibration point name. */
export function boardSVG({ markers = [], highlight = null, highlightPoint = null, compact = false } = {}) {
  const s = SPEC;
  let out = `<svg viewBox="-230 -230 460 460" xmlns="http://www.w3.org/2000/svg" class="dartboard">`;
  out += `<circle r="228" fill="#111"/>`;
  ORDER.forEach((n, i) => {
    const a0 = 90 + 9 - i * 18, a1 = a0 - 18;
    const dark = i % 2 === 0;
    const single = dark ? C.black : C.cream, ring = dark ? C.red : C.green;
    out += `<path d="${sector(s.double_inner, s.double_outer, a0, a1)}" fill="${ring}"/>`;
    out += `<path d="${sector(s.triple_outer, s.double_inner, a0, a1)}" fill="${single}"/>`;
    out += `<path d="${sector(s.triple_inner, s.triple_outer, a0, a1)}" fill="${ring}"/>`;
    out += `<path d="${sector(s.bull_outer, s.triple_inner, a0, a1)}" fill="${single}"/>`;
    if (!compact) {
      const [tx, ty] = pol(196, 90 - i * 18);
      out += `<text x="${tx}" y="${ty}" fill="#f1f1f1" font-size="22" font-weight="700" text-anchor="middle" dominant-baseline="central" font-family="system-ui">${n}</text>`;
    }
  });
  out += `<circle r="${s.bull_outer}" fill="${C.green}"/><circle r="${s.bull_inner}" fill="${C.red}"/>`;
  for (const r of [s.double_outer, s.double_inner, s.triple_outer, s.triple_inner, s.bull_outer]) {
    out += `<circle r="${r}" fill="none" stroke="${C.wire}" stroke-width="0.8"/>`;
  }
  for (let i = 0; i < 20; i++) {
    const a = 90 - 9 - i * 18;
    const [x0, y0] = pol(s.bull_outer, a), [x1, y1] = pol(s.double_outer, a);
    out += `<line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}" stroke="${C.wire}" stroke-width="0.8"/>`;
  }
  if (highlightPoint) {
    const [hx, hy] = [highlightPoint[0], -highlightPoint[1]];
    out += `<circle cx="${hx}" cy="${hy}" r="13" fill="none" stroke="#f5b30a" stroke-width="5"><animate attributeName="r" values="9;17;9" dur="1.2s" repeatCount="indefinite"/></circle>`;
    out += `<circle cx="${hx}" cy="${hy}" r="4" fill="#f5b30a"/>`;
  }
  markers.forEach((m, i) => {
    const col = m.kind === "last" ? "#f5d90a" : m.kind === "low" ? "#f5b30a" : "#4cc9f0";
    out += `<g><circle cx="${m.x}" cy="${-m.y}" r="7" fill="${col}" stroke="#000" stroke-width="2"/>`;
    if (m.n) out += `<text x="${m.x}" y="${-m.y}" font-size="9" font-weight="800" text-anchor="middle" dominant-baseline="central" fill="#000">${m.n}</text>`;
    out += `</g>`;
  });
  out += `</svg>`;
  return out;
}

/** Convert a pointer event on the board SVG into board mm. */
export function eventToBoard(svg, ev) {
  const pt = svg.createSVGPoint();
  pt.x = ev.clientX; pt.y = ev.clientY;
  const p = pt.matrixTransform(svg.getScreenCTM().inverse());
  return { x: p.x, y: -p.y };
}

/** Named calibration points (same naming as the server). */
export function calibrationPoint(name, spec = SPEC) {
  if (name === "Bull") return [0, 0];
  const m = /^([DT])(\d+)\|(\d+)$/.exec(name);
  if (!m) return null;
  const i = ORDER.indexOf(Number(m[2]));
  const a = 90 - 9 - i * 18;
  const r = m[1] === "D" ? spec.double_outer : spec.triple_outer;
  return [r * Math.cos((a * Math.PI) / 180), r * Math.sin((a * Math.PI) / 180)];
}
