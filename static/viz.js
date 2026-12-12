// Charts and 3D resource towers, drawn on canvas with no libraries.
const Viz = (() => {
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Size a canvas for the screen's pixel density and clear it.
  function prepare(canvas) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return null;
    const ratio = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
    }
    const g = canvas.getContext("2d");
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, w, h);
    return { g, w, h };
  }

  // Filled line chart. series: [{values, color}], newest value at the right edge.
  function lines(canvas, series, { max, grid = false, points = 60 } = {}) {
    const c = prepare(canvas);
    if (!c) return;
    const { g, w, h } = c;
    const top = max || Math.max(1, ...series.flatMap((s) => s.values)) * 1.15;
    if (grid) {
      g.strokeStyle = "rgba(140,180,230,0.12)";
      for (let i = 0; i <= 4; i++) {
        g.beginPath(); g.moveTo(0, 1 + (h - 2) * i / 4); g.lineTo(w, 1 + (h - 2) * i / 4); g.stroke();
      }
    }
    for (const { values, color } of series) {
      if (values.length < 2) continue;
      const xy = values.map((v, i) => [w * (i + points - values.length) / (points - 1),
        h - 2 - (h - 4) * Math.min(v, top) / top]);
      g.beginPath();
      xy.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.strokeStyle = color; g.lineWidth = 2; g.stroke();
      g.lineTo(xy[xy.length - 1][0], h); g.lineTo(xy[0][0], h); g.closePath();
      const fill = g.createLinearGradient(0, 0, 0, h);
      fill.addColorStop(0, color + "55"); fill.addColorStop(1, color + "00");
      g.fillStyle = fill; g.fill();
    }
  }

  function bars(canvas, values, color, start = "24 hours ago") {
    const c = prepare(canvas);
    if (!c) return;
    const { g, w, h } = c;
    const top = Math.max(5, ...values), step = w / values.length;
    values.forEach((v, i) => {
      const height = v ? Math.max(3, (h - 22) * v / top) : 2;
      g.fillStyle = v ? color : "#1d3150";
      g.fillRect(i * step + 2, h - 16 - height, Math.max(2, step - 4), height);
    });
    g.fillStyle = "#7f93b3"; g.font = "11px system-ui, sans-serif";
    g.fillText(start, 2, h - 3);
    g.textAlign = "right"; g.fillText("now", w - 2, h - 3);
    if (Math.max(...values)) g.fillText(`peak ${Math.max(...values)}`, w - 2, 11);
    g.textAlign = "left";
  }

  // Isometric towers that glide to each new reading.
  const canvas = document.getElementById("towers");
  let towers = [];
  function setTowers(next) {
    towers = next.map((t, i) => ({ ...t, shown: towers[i] && towers[i].label === t.label ? towers[i].shown : 0 }));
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
    if (time - last < 40) return;
    last = time;
    const c = prepare(canvas);
    if (!c || !towers.length) return;
    const { g, w, h } = c;
    const step = w / towers.length;
    const size = Math.min(22, step * 0.34);
    const room = h - 34 - size * 1.5;
    towers.forEach((t, i) => {
      t.shown += still ? t.value - t.shown : (t.value - t.shown) * 0.12;
      const x = step * (i + 0.5), base = h - 20;
      g.globalAlpha = 0.18;
      prism(g, x, base, size, room, 205); // glass outline of 100%
      g.globalAlpha = 1;
      const hue = t.value >= 90 ? 355 : t.value >= 75 ? 36 : t.hue;
      prism(g, x, base, size, 3 + room * t.shown / 100, hue);
      g.textAlign = "center";
      g.fillStyle = "#8fa6c9"; g.font = "10px system-ui, sans-serif";
      if (towers.length <= 10 || i % 2 === 0) g.fillText(t.label, x, h - 5);
      g.fillStyle = "#fff"; g.font = "600 11px system-ui, sans-serif";
      if (towers.length <= 8) g.fillText(`${Math.round(t.value)}%`, x, base - 3 - room * t.shown / 100 - size * 1.2);
      g.textAlign = "left";
    });
  }
  requestAnimationFrame(drawTowers);

  return { lines, bars, setTowers, prepare };
})();
