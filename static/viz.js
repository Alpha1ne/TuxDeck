// Charts and 3D resource towers, drawn on canvas with no libraries.
const Viz = (() => {
  const DARK = { grid: "rgba(140,180,230,0.12)", text: "#7f93b3", cursor: "rgba(200,225,255,0.4)", tip: "rgba(6,14,28,0.92)", tipLine: "rgba(120,180,255,0.4)", tipInk: "#e6efff", off: "#1d3150" };
  const LIGHT = { grid: "rgba(40,70,120,0.14)", text: "#586b89", cursor: "rgba(30,50,90,0.45)", tip: "rgba(255,255,255,0.97)", tipLine: "rgba(40,90,170,0.35)", tipInk: "#14213a", off: "#d3deee" };
  const P = () => (document.documentElement.classList.contains("light") ? LIGHT : DARK);
  let still = Calm.still();
  Calm.watch(() => { still = Calm.still(); });

  // Size a canvas for the screen's pixel density and clear it.
  function prepare(canvas) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return null;
    const ratio = Math.min(window.devicePixelRatio || 1, 2); // sharper than 2x is wasted work
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
    }
    const g = canvas.getContext("2d");
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, w, h);
    return { g, w, h };
  }

  // Filled line chart. series: [{values, color, name}], newest value at the right edge.
  // Options: max (fixed top), min (smallest top, so tiny noise is not stretched into spikes),
  // grid (axes, labels and a hover read-out), format (turns a number into text), points, step (seconds per sample).
  function lines(canvas, series, options = {}) {
    canvas._plot = { series, options };
    render(canvas);
    if (options.grid && !canvas._wired) {
      canvas._wired = true;
      const point = (event) => {
        const { options: o, series: list } = canvas._plot;
        const box = canvas.getBoundingClientRect();
        const n = Math.max(0, ...list.map((s) => s.values.length));
        const left = canvas._left || 0, points = o.points || 60;
        const x = (event.clientX - box.left - left) / Math.max(1, box.width - left);
        const index = Math.round(x * (points - 1)) - (points - n);
        canvas._hover = n && index >= 0 && index < n ? index : null;
        render(canvas);
      };
      canvas.addEventListener("pointermove", point);
      canvas.addEventListener("pointerleave", () => { canvas._hover = null; render(canvas); });
    }
  }

  function render(canvas) {
    const c = prepare(canvas);
    if (!c || !canvas._plot) return;
    const { g, w, h } = c;
    const { series, options } = canvas._plot;
    const { max, min = 0, grid = false, points = 60, step = 2, format = (v) => String(Math.round(v)) } = options;
    const top = max || Math.max(min || 1, 1.15 * Math.max(0, ...series.flatMap((s) => s.values)));
    g.font = "11px system-ui, sans-serif";
    const left = grid ? Math.ceil(g.measureText(format(top)).width) + 10 : 0;
    const x0 = left, y0 = grid ? 6 : 2, y1 = grid ? h - 16 : h - 2;
    canvas._left = left;
    if (grid) {
      g.strokeStyle = P().grid; g.fillStyle = P().text; g.textAlign = "right"; g.lineWidth = 1;
      [[0, top], [0.5, top / 2], [1, 0]].forEach(([f, value]) => {
        const y = Math.round(y0 + (y1 - y0) * f) + 0.5;
        g.beginPath(); g.moveTo(x0, y); g.lineTo(w, y); g.stroke();
        g.fillText(format(value), left - 6, Math.min(Math.max(y + 4, 12), h - 18));
      });
      g.textAlign = "left"; g.fillText(`${Math.round(points * step / 60)} min ago`, x0, h - 3);
      g.textAlign = "right"; g.fillText("now", w - 1, h - 3); g.textAlign = "left";
    }
    const xy = (values, i) => [x0 + (w - x0) * (i + points - values.length) / (points - 1),
      y1 - (y1 - y0) * Math.min(values[i], top) / top];
    for (const { values, color } of series) {
      if (values.length < 2) continue;
      const pts = values.map((_, i) => xy(values, i));
      g.beginPath();
      pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.strokeStyle = color; g.lineWidth = 2; g.stroke();
      g.lineTo(pts[pts.length - 1][0], y1); g.lineTo(pts[0][0], y1); g.closePath();
      const fill = g.createLinearGradient(0, y0, 0, y1);
      fill.addColorStop(0, color + "55"); fill.addColorStop(1, color + "00");
      g.fillStyle = fill; g.fill();
    }
    const hover = canvas._hover;
    if (grid && hover !== null && hover !== undefined) {
      const longest = series.reduce((a, s) => (s.values.length > a.values.length ? s : a), series[0]);
      const x = xy(longest.values, hover)[0];
      g.strokeStyle = P().cursor; g.beginPath(); g.moveTo(x, y0); g.lineTo(x, y1); g.stroke();
      const age = (longest.values.length - 1 - hover) * step;
      const rows = [age ? `${age} s ago` : "now"];
      for (const { values, color, name } of series) {
        const i = hover - (longest.values.length - values.length);
        if (i < 0 || i >= values.length) continue;
        const [px, py] = xy(values, i);
        g.fillStyle = color; g.beginPath(); g.arc(px, py, 3.5, 0, 7); g.fill();
        rows.push(`${name ? name + " " : ""}${format(values[i])}`);
      }
      g.font = "600 11px system-ui, sans-serif";
      const bw = Math.max(...rows.map((r) => g.measureText(r).width)) + 14, bh = rows.length * 15 + 6;
      const bx = x + 10 + bw > w ? x - 10 - bw : x + 10;
      g.fillStyle = P().tip; g.strokeStyle = P().tipLine;
      g.beginPath(); g.roundRect(bx, y0 + 2, bw, bh, 6); g.fill(); g.stroke();
      g.fillStyle = P().tipInk;
      rows.forEach((r, i) => g.fillText(r, bx + 7, y0 + 2 + 15 * (i + 1)));
    }
  }

  // Chart over real time, for the History page. series: [{points: [[time, value] or null], color, name, line}].
  // A null point is a gap (nothing was recorded), so the line breaks there. `line: true` draws a thin line
  // without the filled area (used for peaks). Options: from, to (seconds), max, min, format.
  function timeline(canvas, series, options = {}) {
    canvas._tl = { series, options };
    drawTimeline(canvas);
    if (!canvas._tlWired) {
      canvas._tlWired = true;
      canvas.addEventListener("pointermove", (event) => {
        const box = canvas.getBoundingClientRect();
        canvas._tlHover = event.clientX - box.left;
        drawTimeline(canvas);
      });
      canvas.addEventListener("pointerleave", () => { canvas._tlHover = null; drawTimeline(canvas); });
    }
  }

  function drawTimeline(canvas) {
    const c = prepare(canvas);
    if (!c || !canvas._tl) return;
    const { g, w, h } = c;
    const { series, options } = canvas._tl;
    const { from, to, max, min = 0, format = (v) => String(Math.round(v)) } = options;
    const all = series.flatMap((s) => s.points.filter(Boolean).map((p) => p[1]));
    const top = max || Math.max(min || 1, 1.15 * Math.max(0, ...all));
    g.font = "11px system-ui, sans-serif";
    const x0 = Math.ceil(g.measureText(format(top)).width) + 10, y0 = 6, y1 = h - 18;
    const span = Math.max(1, to - from);
    const x = (t) => x0 + (w - x0 - 4) * (t - from) / span;
    const y = (v) => y1 - (y1 - y0) * Math.min(v, top) / top;
    g.strokeStyle = P().grid; g.fillStyle = P().text; g.textAlign = "right"; g.lineWidth = 1;
    [[0, top], [0.5, top / 2], [1, 0]].forEach(([f, value]) => {
      const gy = Math.round(y0 + (y1 - y0) * f) + 0.5;
      g.beginPath(); g.moveTo(x0, gy); g.lineTo(w, gy); g.stroke();
      g.fillText(format(value), x0 - 6, Math.min(Math.max(gy + 4, 12), h - 20));
    });
    const long = span > 36 * 3600;
    const label = (t) => new Date(t * 1000).toLocaleString([], long
      ? { month: "short", day: "numeric" } : { hour: "2-digit", minute: "2-digit" });
    g.textAlign = "center";
    for (let i = 0; i <= 4; i++) {
      const t = from + span * i / 4, tx = Math.min(Math.max(x(t), x0 + 20), w - 24);
      g.fillText(i === 4 ? "now" : label(t), tx, h - 4);
    }
    for (const s of series) {
      const parts = [[]];
      for (const p of s.points) { if (p) parts[parts.length - 1].push(p); else if (parts[parts.length - 1].length) parts.push([]); }
      for (const part of parts) {
        if (!part.length) continue;
        g.beginPath();
        part.forEach((p, i) => (i ? g.lineTo(x(p[0]), y(p[1])) : g.moveTo(x(p[0]), y(p[1]))));
        if (part.length === 1) { g.fillStyle = s.color; g.beginPath(); g.arc(x(part[0][0]), y(part[0][1]), 2, 0, 7); g.fill(); continue; }
        g.strokeStyle = s.line ? s.color + "99" : s.color; g.lineWidth = s.line ? 1 : 2; g.lineJoin = "round";
        g.setLineDash(s.line ? [4, 3] : []); g.stroke(); g.setLineDash([]);
        if (s.line) continue;
        g.lineTo(x(part[part.length - 1][0]), y1); g.lineTo(x(part[0][0]), y1); g.closePath();
        const fill = g.createLinearGradient(0, y0, 0, y1);
        fill.addColorStop(0, s.color + "55"); fill.addColorStop(1, s.color + "00");
        g.fillStyle = fill; g.fill();
      }
    }
    const hover = canvas._tlHover;
    if (hover === null || hover === undefined || hover < x0) return;
    const wanted = from + span * (hover - x0) / Math.max(1, w - x0 - 4);
    const first = series.find((s) => s.points.some(Boolean));
    if (!first) return;
    let best = null;
    for (const p of first.points) if (p && (!best || Math.abs(p[0] - wanted) < Math.abs(best[0] - wanted))) best = p;
    if (!best || Math.abs(best[0] - wanted) > span / 20) return;
    const hx = x(best[0]);
    g.strokeStyle = P().cursor; g.beginPath(); g.moveTo(hx, y0); g.lineTo(hx, y1); g.stroke();
    const rows = [new Date(best[0] * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })];
    for (const s of series) {
      const p = s.points.find((q) => q && q[0] === best[0]);
      if (!p) continue;
      if (!s.line) { g.fillStyle = s.color; g.beginPath(); g.arc(hx, y(p[1]), 3.5, 0, 7); g.fill(); }
      rows.push(`${s.name ? s.name + " " : ""}${format(p[1])}`);
    }
    g.font = "600 11px system-ui, sans-serif"; g.textAlign = "left";
    const bw = Math.max(...rows.map((r) => g.measureText(r).width)) + 14, bh = rows.length * 15 + 6;
    const bx = hx + 10 + bw > w ? hx - 10 - bw : hx + 10;
    g.fillStyle = P().tip; g.strokeStyle = P().tipLine;
    g.beginPath(); g.roundRect(bx, y0 + 2, bw, bh, 6); g.fill(); g.stroke();
    g.fillStyle = P().tipInk;
    rows.forEach((r, i) => g.fillText(r, bx + 7, y0 + 2 + 15 * (i + 1)));
  }

  function bars(canvas, values, color, start = "24 hours ago") {
    const c = prepare(canvas);
    if (!c) return;
    const { g, w, h } = c;
    const top = Math.max(5, ...values), step = w / values.length;
    values.forEach((v, i) => {
      const height = v ? Math.max(3, (h - 22) * v / top) : 2;
      g.fillStyle = v ? color : P().off;
      g.beginPath(); g.roundRect(i * step + 2, h - 16 - height, Math.max(2, step - 4), height, Math.min(5, step / 2 - 2, height / 2)); g.fill();
    });
    g.fillStyle = P().text; g.font = "11px system-ui, sans-serif";
    g.fillText(start, 2, h - 3);
    g.textAlign = "right"; g.fillText("now", w - 2, h - 3);
    if (Math.max(...values)) g.fillText(`peak ${Math.max(...values)}`, w - 2, 11);
    g.textAlign = "left";
  }

  // Isometric towers that glide to each new reading.
  const canvas = document.getElementById("towers");
  let towers = [], dirty = true, seen = "";
  function setTowers(next) {
    towers = next.map((t, i) => ({ ...t, shown: towers[i] && towers[i].label === t.label ? towers[i].shown : 0 }));
    dirty = true;
  }

  function face(g, points, color) {
    g.beginPath();
    points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    g.closePath();
    g.fillStyle = color; g.fill();
    g.strokeStyle = "rgba(190,225,255,0.3)"; g.lineWidth = 0.7; g.stroke();
  }

  function prism(g, x, base, size, height, hue) {
    const dx = size, dy = size * 0.5, y = base - height;
    face(g, [[x - dx, base - dy], [x, base], [x, y], [x - dx, y - dy]], `hsl(${hue} 80% 40%)`);
    face(g, [[x + dx, base - dy], [x, base], [x, y], [x + dx, y - dy]], `hsl(${hue} 80% 28%)`);
    face(g, [[x, y], [x - dx, y - dy], [x, y - dy * 2], [x + dx, y - dy]], `hsl(${hue} 90% 66%)`);
  }

  let last = 0;
  function drawTowers(time) {
    requestAnimationFrame(drawTowers);
    if (time - last < 40 || document.hidden) return;
    // Only redraw while a tower is still gliding, or when the numbers or the canvas size changed.
    const dims = `${canvas.clientWidth}x${canvas.clientHeight}`;
    const moving = towers.some((t) => Math.abs(t.value - t.shown) > 0.05);
    if (!moving && !dirty && dims === seen) return;
    dirty = false; seen = dims; last = time;
    const c = prepare(canvas);
    if (!c || !towers.length) return;
    const { g, w, h } = c;
    const step = w / towers.length;
    const size = Math.min(22, step * 0.34);
    const room = h - 34 - size * 1.5;
    // A glowing floor under the towers, with a faint ring of light around each one.
    const floor = g.createLinearGradient(0, h - 42, 0, h - 8);
    floor.addColorStop(0, "rgba(53,160,255,0)"); floor.addColorStop(1, "rgba(53,160,255,0.16)");
    g.fillStyle = floor; g.fillRect(0, h - 42, w, 34);
    towers.forEach((t, i) => {
      t.shown += still ? t.value - t.shown : (t.value - t.shown) * 0.12;
      if (Math.abs(t.value - t.shown) < 0.05) t.shown = t.value;
      const x = step * (i + 0.5), base = h - 20;
      const hue = t.value >= 90 ? 355 : t.value >= 75 ? 36 : t.hue;
      g.save(); // soft light pool on the floor
      g.translate(x, base); g.scale(1, 0.42);
      const pool = g.createRadialGradient(0, 0, 0, 0, 0, size * 2.3);
      pool.addColorStop(0, `hsla(${hue} 90% 60% / 0.38)`); pool.addColorStop(1, `hsla(${hue} 90% 60% / 0)`);
      g.fillStyle = pool; g.beginPath(); g.arc(0, 0, size * 2.3, 0, 7); g.fill();
      g.restore();
      g.globalAlpha = P() === LIGHT ? 0.32 : 0.18;
      prism(g, x, base, size, room, 205); // glass outline of 100%
      g.globalAlpha = 1;
      const tall = 3 + room * t.shown / 100;
      g.save(); // a faint reflection in the floor
      g.globalAlpha = 0.14; g.translate(0, base * 2); g.scale(1, -1);
      prism(g, x, base, size, Math.min(tall, 26), hue);
      g.restore();
      prism(g, x, base, size, tall, hue);
      g.textAlign = "center";
      g.fillStyle = P().text; g.font = "10px system-ui, sans-serif";
      if (towers.length <= 10 || i % 2 === 0) g.fillText(t.label, x, h - 5);
      g.fillStyle = P().tipInk; g.font = "600 11px system-ui, sans-serif";
      if (towers.length <= 8) g.fillText(`${Math.round(t.value)}%`, x, base - 3 - room * t.shown / 100 - size * 1.2);
      if (t.value >= 75) { // a warning halo on the top of a tower that is getting full
        g.strokeStyle = `hsla(${hue} 100% 65% / 0.55)`; g.lineWidth = 1.5;
        g.beginPath(); g.ellipse(x, base - tall - size, size * 1.15, size * 0.58, 0, 0, 7); g.stroke();
      }
      g.textAlign = "left";
    });
  }
  requestAnimationFrame(drawTowers);

  return { lines, timeline, bars, setTowers, prepare };
})();
