// A detailed 3D server rack drawn on a canvas, with no libraries.
// Every light and part on the front panels reflects a real reading.
const Rack = (() => {
  const canvas = document.getElementById("rack");
  const g = canvas.getContext("2d");
  let still = Calm.still();
  Calm.watch(() => { still = Calm.still(); });
  const BLUE = "#35c8ff", GREEN = "#4ee6a8", RED = "#ff5d6c", AMBER = "#ffb84d", DARK = "#06101e";
  const units = ["CPU", "MEMORY", "DISK", "SERVICES", "NETWORK", "LOGS"]
    .map((name) => ({ name, value: "-", load: 0, color: BLUE, items: [] }));
  const W2 = 122, D2 = 82, HEIGHT = 52, STEP = 58, TILT = 0.34;
  const HOME = -0.52;
  let interval = 33, cost = 0, touched = 0, drawn = false, released = 0, turn = HOME, drag = null, hover = -1, pointer = [0, 0], onScreen = true, W = 0, H = 0, scale = 1, angle = turn, spin = 0, last = 0;

  function project(x, y, z, a = angle) {
    const rx = x * Math.cos(a) - z * Math.sin(a);
    const rz = x * Math.sin(a) + z * Math.cos(a);
    const ry = y * Math.cos(TILT) + rz * Math.sin(TILT);
    const k = scale * 1000 / (1000 + rz * Math.cos(TILT) - y * Math.sin(TILT));
    return [W / 2 + rx * k, H / 2 - 18 * scale - ry * k];
  }

  function path(points, close = true) {
    g.beginPath();
    points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    if (close) g.closePath();
  }
  function shape(points, fill, stroke, width = 1) {
    path(points);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.strokeStyle = stroke; g.lineWidth = width * scale; g.stroke(); }
  }
  function line(points, stroke, width = 1) {
    path(points, false);
    g.strokeStyle = stroke; g.lineWidth = width * scale; g.stroke();
  }
  const facing = (p) =>
    (p[1][0] - p[0][0]) * (p[2][1] - p[0][1]) - (p[1][1] - p[0][1]) * (p[2][0] - p[0][0]) < 0;

  function shade(points, top, bottom) {
    const ys = points.map((p) => p[1]);
    const fill = g.createLinearGradient(0, Math.min(...ys), 0, Math.max(...ys));
    fill.addColorStop(0, top);
    fill.addColorStop(1, bottom);
    return fill;
  }

  function box(w, d, y0, y1, colors, stroke) {
    const sides = [[-w, -d, w, -d], [w, -d, w, d], [w, d, -w, d], [-w, d, -w, -d]];
    sides.forEach(([ax, az, bx, bz], i) => {
      const p = [project(ax, y0, az), project(bx, y0, bz), project(bx, y1, bz), project(ax, y1, az)];
      if (facing(p)) shape(p, i ? shade(p, colors[1], DARK) : shade(p, colors[0], colors[1]), stroke);
    });
    shape([project(-w, y1, -d), project(w, y1, -d), project(w, y1, d), project(-w, y1, d)], colors[2], stroke);
  }

  // Helpers that draw on the front face of a unit (x across, y up).
  const face = (y0) => (x, y) => project(x, y0 + y, -D2);
  const rect = (at, x, y, w, h, fill, stroke) =>
    shape([at(x, y), at(x + w, y), at(x + w, y + h), at(x, y + h)], fill, stroke, 0.8);

  function dot(at, x, y, r, color, glow) {
    const [px, py] = at(x, y);
    if (glow) { // a soft halo; much cheaper to draw than a blurred shadow
      g.globalAlpha = 0.22; g.fillStyle = color;
      g.beginPath(); g.arc(px, py, r * scale * 2.6, 0, 7); g.fill();
      g.globalAlpha = 1;
    }
    g.fillStyle = color;
    g.beginPath(); g.arc(px, py, r * scale, 0, 7); g.fill();
  }

  const tint = (hex, a) => `rgba(${parseInt(hex.slice(1, 3), 16)},${parseInt(hex.slice(3, 5), 16)},${parseInt(hex.slice(5, 7), 16)},${a})`;
  const inside = (point, quad) => { // is the point inside this four-cornered shape?
    let hit = false;
    for (let i = 0, j = quad.length - 1; i < quad.length; j = i++) {
      const [xi, yi] = quad[i], [xj, yj] = quad[j];
      if ((yi > point[1]) !== (yj > point[1]) && point[0] < (xj - xi) * (point[1] - yi) / (yj - yi) + xi) hit = !hit;
    }
    return hit;
  };

  function text(at, x, y, words, size, color, weight = 600, font = "system-ui, sans-serif") {
    const [ox, oy] = at(x, y), [ex, ey] = at(x + 20, y), [ux, uy] = at(x, y + 20);
    g.save();
    g.transform((ex - ox) / (20 * scale), (ey - oy) / (20 * scale),
      (ox - ux) / (20 * scale), (oy - uy) / (20 * scale), ox, oy);
    g.fillStyle = color;
    g.font = `${weight} ${size * scale}px ${font}`;
    g.fillText(words, 0, 0);
    g.restore();
  }

  function fan(at, cx, cy, r, color) {
    const circle = (radius) => Array.from({ length: 20 }, (_, i) =>
      at(cx + Math.cos(i / 20 * 6.283) * radius, cy + Math.sin(i / 20 * 6.283) * radius));
    shape(circle(r), DARK, "#5f87b8");
    for (let i = 0; i < 5; i++) {
      const a = spin + i * 1.2566;
      shape([at(cx, cy),
        at(cx + Math.cos(a) * r * 0.86, cy + Math.sin(a) * r * 0.86),
        at(cx + Math.cos(a + 0.75) * r * 0.82, cy + Math.sin(a + 0.75) * r * 0.82)], "#3d628f");
    }
    shape(circle(r * 0.28), color);
    line([at(cx - r, cy), at(cx + r, cy)], "rgba(160,200,255,0.25)", 0.6);
    line([at(cx, cy - r), at(cx, cy + r)], "rgba(160,200,255,0.25)", 0.6);
  }

  // What each unit shows between its label and its status lights.
  const details = [
    (at, u) => { // CPU: fans and a heat sink with a load meter
      for (const x of [-18, 22]) fan(at, x, 26, 18, u.color);
      for (let i = 0; i < 12; i++) {
        rect(at, 48 + i * 4.1, 10, 2.6, 32, i < Math.ceil(u.load / 100 * 12) ? u.color : "#2b4463");
      }
    },
    (at, u) => { // Memory: 16 modules, lit according to usage
      const used = Math.round(u.load / 100 * 16);
      for (let i = 0; i < 16; i++) {
        const x = -40 + i * 8.6;
        rect(at, x, 9, 5.4, 34, i < used ? u.color : "#1c3352", "#5f87b8");
        for (let c = 0; c < 3; c++) rect(at, x + 1, 15 + c * 9, 3.4, 5, DARK);
        rect(at, x, 6, 5.4, 3, "#c9a24a");
      }
    },
    (at, u, time) => { // Disk: 8 drive bays that fill with usage
      const filled = u.load / 100 * 8;
      for (let i = 0; i < 8; i++) {
        const x = -41 + i * 17.2;
        rect(at, x, 7, 15, 38, "#0d1c31", "#5f87b8");
        const part = Math.max(0, Math.min(1, filled - i));
        if (part) rect(at, x + 2, 15, 11, 24 * part, u.color);
        for (let v = 0; v < 3; v++) line([at(x + 3, 19 + v * 7), at(x + 12, 19 + v * 7)], "rgba(0,0,0,0.5)");
        dot(at, x + 4, 11, 1.4, part && (still || Math.sin(time / 170 + i * 5) > 0) ? GREEN : "#27425f");
      }
    },
    (at, u) => { // Services: one light each; failed ones first, in red
      for (let i = 0; i < 48; i++) {
        const state = u.items[i];
        const color = state === "failed" ? RED : state === "active" ? BLUE : state ? "#5c7191" : "#162a45";
        rect(at, -40 + (i % 16) * 8.6, 33 - Math.floor(i / 16) * 12, 5.6, 8, color);
      }
    },
    (at, u, time) => { // Network: a jack for each listening port
      for (let i = 0; i < 8; i++) {
        const x = -41 + i * 17.2, port = u.items[i];
        rect(at, x, 18, 14, 18, "#02070f", "#7fa4d4");
        rect(at, x + 4, 18, 6, 4, "#7fa4d4");
        for (let pin = 0; pin < 4; pin++) line([at(x + 3 + pin * 2.7, 36), at(x + 3 + pin * 2.7, 31)], "#c9a24a", 0.7);
        const on = port && (still || Math.sin(time / 130 + i * 9) > -0.6);
        dot(at, x + 3, 42, 1.7, on ? GREEN : "#27425f", on);
        dot(at, x + 11, 42, 1.7, port ? AMBER : "#27425f");
        if (port) text(at, x, 7, String(port), 7, "#b9d2f2", 500);
      }
    },
    (at, u) => { // Logs: a small screen with the newest entries
      rect(at, -42, 6, 136, 40, "#021208", "#5f87b8");
      const lines = u.items.length ? u.items : ["no warnings"];
      lines.slice(-4).forEach((words, i) => {
        text(at, -38, 37 - i * 9, words.slice(0, 33), 6.4, u.items.length ? "#ffd08a" : GREEN, 500, "monospace");
      });
    },
  ];

  const quads = [];
  function front(unit, index, y0, time) {
    const at = face(y0);
    quads[index] = [at(-W2, 0), at(W2, 0), at(W2, HEIGHT), at(-W2, HEIGHT)];
    for (const x of [-W2, W2 - 10]) { // rack ears with screws
      rect(at, x, 0, 10, HEIGHT, "#34557f", "#7fb2ee");
      for (const y of [9, HEIGHT - 9]) {
        dot(at, x + 5, y, 2.6, "#a9c4e6");
        line([at(x + 3, y - 2), at(x + 7, y + 2)], DARK, 0.8);
      }
    }
    rect(at, -108, 4, 64, HEIGHT - 8, "rgba(4,12,26,0.7)");
    rect(at, -108, 4, 2.5, HEIGHT - 8, unit.color);
    text(at, -102, 35, unit.name, 9.5, "#8fb4e8");
    text(at, -102, 16, unit.value, unit.value.length > 7 ? 11 : 14, "#ffffff", 700);
    details[index](at, unit, time);
    const alarm = unit.color === RED && !still && Math.sin(time / 180) < 0;
    dot(at, 103, 38, 3, alarm ? "#4a1d28" : unit.color === BLUE ? GREEN : unit.color, !alarm);
    for (let i = 0; i < 2; i++) {
      dot(at, 103, 25 - i * 11, 2.2, still || Math.sin(time / (190 + i * 70) + index * 3) > 0 ? BLUE : "#1c3a58");
    }
    line([at(-W2, HEIGHT - 1), at(W2, HEIGHT - 1)], "rgba(190,225,255,0.45)", 0.8);
  }

  // Vents and cables on whichever side of the rack is visible.
  function side(time) {
    const x = angle <= 0 ? W2 : -W2;
    units.forEach((unit, i) => {
      const y0 = 114 - i * STEP;
      for (let v = 0; v < 7; v++) {
        const z = -66 + v * 11;
        line([project(x, y0 + 10, z), project(x, y0 + 40, z + 6)], "rgba(0,0,0,0.65)", 2.6);
      }
      const out = x * 1.1;
      const cable = [project(x, y0 + 26, 30), project(out, y0 + 24, 48), project(out, y0 - 8, 62)];
      g.beginPath();
      g.moveTo(...cable[0]);
      g.quadraticCurveTo(...cable[1], ...cable[2]);
      g.strokeStyle = "#0a1424"; g.lineWidth = 4 * scale; g.stroke();
      g.setLineDash([5 * scale, 14 * scale]);
      g.lineDashOffset = -time / 40;
      g.strokeStyle = unit.color; g.lineWidth = 1.6 * scale; g.stroke();
      g.setLineDash([]);
    });
    const trunk = [project(x * 1.1, 130, 62), project(x * 1.1, -182, 62)];
    line(trunk, "#0a1424", 6);
    g.setLineDash([10 * scale, 22 * scale]);
    g.lineDashOffset = -time / 30;
    line(trunk, "rgba(53,200,255,0.8)", 2);
    g.setLineDash([]);
  }

  // Posts at the back are drawn before the units, so the units hide them.
  function posts(behind) {
    for (const [x, z] of [[-132, -94], [132, -94], [132, 94], [-132, 94]]) {
      if ((x * Math.sin(angle) + z * Math.cos(angle) > 0) !== behind) continue;
      line([project(x, -178, z), project(x, 170, z)], "rgba(100,205,255,0.16)", 6);
      line([project(x, -178, z), project(x, 170, z)], "rgba(100,205,255,0.7)", 1.6);
    }
  }

  function floor(time) {
    const ring = (radius) => Array.from({ length: 72 }, (_, i) =>
      project(Math.cos(i / 72 * 6.283) * radius, -200, Math.sin(i / 72 * 6.283) * radius, 0));
    const [cx, cy] = project(0, -200, 0, 0);
    const glow = g.createRadialGradient(cx, cy, 0, cx, cy, 270 * scale);
    glow.addColorStop(0, "rgba(53,160,255,0.35)");
    glow.addColorStop(1, "rgba(53,160,255,0)");
    shape(ring(270), glow);
    for (let i = 0; i < 24; i++) {
      const a = i / 24 * 6.283 + angle;
      line([project(Math.cos(a) * 175, -200, Math.sin(a) * 175, 0),
        project(Math.cos(a) * 255, -200, Math.sin(a) * 255, 0)], "rgba(53,200,255,0.14)");
    }
    [175, 215, 255, 295].forEach((radius, i) => {
      g.setLineDash(i % 2 ? [6 * scale, 10 * scale] : []);
      g.lineDashOffset = (i === 1 ? -1 : 1) * time / 60;
      shape(ring(radius), null, `rgba(53,200,255,${0.45 - i * 0.09})`);
    });
    g.setLineDash([]);
    for (let i = 0; i < 26 && !still; i++) { // rising data particles
      const a = i * 2.399, radius = 160 + (i % 5) * 26;
      const rise = (time / 22 + i * 47) % 260;
      const [px, py] = project(Math.cos(a) * radius, -200 + rise, Math.sin(a) * radius, 0);
      g.fillStyle = `rgba(120,215,255,${0.7 * (1 - rise / 260)})`;
      g.fillRect(px, py, 2 * scale, 5 * scale);
    }
  }

  function lid(time) {
    box(134, 96, 170, 188, ["#2a4d78", "#172c49", "#223f64"], "#35c8ff");
    const top = (x, z) => project(x, 188, z);
    for (const cx of [-58, 58]) { // exhaust fans
      const circle = (r) => Array.from({ length: 24 }, (_, i) =>
        top(cx + Math.cos(i / 24 * 6.283) * r, Math.sin(i / 24 * 6.283) * r));
      shape(circle(40), DARK, "#5fc8ff");
      for (let i = 0; i < 9 && !still; i++) { // warm air rising from the exhaust fans
        const t = ((time / 2600) + i / 9 + (cx > 0 ? 0.37 : 0)) % 1;
        const [sx, sy] = project(cx + Math.sin(i * 7.1 + time / 900) * 16, 190 + t * 120, Math.cos(i * 4.3) * 14);
        g.fillStyle = tint(units[0].color, 0.28 * (1 - t) * (0.4 + units[0].load / 100));
        g.beginPath(); g.arc(sx, sy, (2 + t * 7) * scale, 0, 7); g.fill();
      }
      for (let i = 0; i < 7; i++) {
        const a = spin + i * 0.8976;
        shape([top(cx, 0), top(cx + Math.cos(a) * 35, Math.sin(a) * 35),
          top(cx + Math.cos(a + 0.55) * 34, Math.sin(a + 0.55) * 34)], "#2f5884");
      }
      shape(circle(10), "#5fc8ff");
      shape(circle(25), null, "rgba(160,215,255,0.35)");
    }
    const at = (x, y) => project(x, 170 + y, -96);
    text(at, -122, 5, "TUXDECK", 11, "#cfe8ff", 800);
    const sweep = still ? 0 : (time / 12) % 150;
    line([at(-40, 9), at(120, 9)], "rgba(53,200,255,0.25)", 2);
    line([at(-40 + sweep, 9), at(-30 + sweep, 9)], "#9fe4ff", 2);
  }

  function draw(time) {
    requestAnimationFrame(draw);
    // Calm mode draws a few times a second, and at full speed only while you are using the rack.
    const wanted = still && !drag && time - touched > 1500 ? 250 : interval;
    if (time - last < wanted || document.hidden || (!onScreen && drawn)) return; // always draw once, so it is never blank // about 30 frames a second is enough
    const began = performance.now();
    if (canvas.clientWidth) drawn = true;
    const elapsed = Math.min(time - last, 100);
    last = time;
    W = canvas.clientWidth; H = canvas.clientHeight;
    if (!W || !H) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(W * ratio) || canvas.height !== Math.round(H * ratio)) {
      canvas.width = Math.round(W * ratio);
      canvas.height = Math.round(H * ratio);
    }
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, W, H);
    scale = Math.min(W / 520, H / 560);
    // After a few seconds, glide back so the front panels face the viewer again.
    if (!drag && time - released > 5000) turn += (HOME - turn) * 0.05;
    angle = turn + (drag || still ? 0 : Math.sin(time / 3200) * 0.09);
    if (!still) spin += elapsed * (0.003 + units[0].load * 0.00012); // fans follow CPU load
    const clock = still ? 0 : time;
    g.lineJoin = "round";
    // A glow behind the rack that turns amber or red when something needs attention.
    const worst = units.some((u) => u.color === RED) ? RED : units.some((u) => u.color === AMBER) ? AMBER : BLUE;
    const breathe = still ? 0.5 : 0.5 + 0.5 * Math.sin(time / 1800);
    const bloom = g.createRadialGradient(W / 2, H * 0.45, 0, W / 2, H * 0.45, Math.max(W, H) * 0.6);
    bloom.addColorStop(0, tint(worst, 0.1 + 0.07 * breathe)); bloom.addColorStop(1, tint(worst, 0));
    g.fillStyle = bloom; g.fillRect(0, 0, W, H);
    floor(clock);
    box(140, 102, -200, -178, ["#2a4d78", "#172c49", "#223f64"], "#35c8ff");
    for (const x of [-104, -34, 36, 106]) { // front vents in the plinth
      const at = (px, py) => project(px, -200 + py, -102);
      for (let v = 0; v < 6; v++) line([at(x - 22 + v * 8, 5), at(x - 18 + v * 8, 17)], "rgba(120,210,255,0.55)", 1.6);
    }
    posts(true);
    for (let i = units.length - 1; i >= 0; i--) {
      const y0 = 114 - i * STEP;
      box(W2, D2, y0, y0 + HEIGHT, ["#294466", "#14263f", "#32547d"], "rgba(130,200,255,0.45)");
      front(units[i], i, y0, clock);
    }
    side(clock);
    posts(false); // the nearer glass cabinet posts, over the panels
    const glass = [project(-132, -178, -94), project(-62, -178, -94), project(28, 170, -94), project(-42, 170, -94)];
    shape(glass, "rgba(170,220,255,0.045)");
    if (!still) { // a slow band of light sliding across the glass door
      const xs = glass.map((p) => p[0]), x0 = Math.min(...xs), span = Math.max(...xs) - x0;
      const at = x0 + span * (((time / 5200) % 1.6) - 0.3);
      const sheen = g.createLinearGradient(at - span * 0.12, 0, at + span * 0.12, 0);
      sheen.addColorStop(0, "rgba(200,235,255,0)"); sheen.addColorStop(0.5, "rgba(200,235,255,0.09)"); sheen.addColorStop(1, "rgba(200,235,255,0)");
      shape(glass, sheen);
    }
    lid(clock);
    hoverUnit();
    // On a slow machine, draw less often so the rest of the page stays smooth: keep this drawing
    // to about a quarter of the time, but never slower than about 10 frames a second.
    cost = cost * 0.85 + (performance.now() - began) * 0.15;
    interval = Math.max(33, Math.min(100, cost * 4));
  }

  const HINT = ["Processor load", "Memory in use", "Disk used", "Services running", "Listening ports", "Recent warnings"];
  const GO = [null, null, null, "services", "ports", "logs"];
  function hoverUnit() {
    if (drag || hover < 0 || !quads[hover]) return;
    shape(quads[hover], "rgba(120,220,255,0.07)", "#9fe4ff", 1.8);
    const u = units[hover], words = `${u.name}  ${u.value}`, sub = GO[hover] ? `${HINT[hover]} · click to open` : HINT[hover];
    g.font = "700 13px system-ui, sans-serif";
    const w = Math.max(g.measureText(words).width, (g.font = "11px system-ui, sans-serif", g.measureText(sub).width)) + 20;
    const x = Math.min(pointer[0] + 16, W - w - 6), y = Math.max(6, pointer[1] - 52);
    g.fillStyle = "rgba(6,16,32,0.94)"; g.strokeStyle = "rgba(120,190,255,0.5)"; g.lineWidth = 1;
    g.beginPath(); if (g.roundRect) g.roundRect(x, y, w, 42, 10); else g.rect(x, y, w, 42); g.fill(); g.stroke();
    g.fillStyle = "#fff"; g.font = "700 13px system-ui, sans-serif"; g.fillText(words, x + 10, y + 18);
    g.fillStyle = "#8fa6c9"; g.font = "11px system-ui, sans-serif"; g.fillText(sub, x + 10, y + 34);
  }

  // Skip all drawing while the rack is off screen.
  if ("IntersectionObserver" in window) new IntersectionObserver(([entry]) => { onScreen = entry.isIntersecting; }, { rootMargin: "240px" }).observe(canvas);

  let moved = 0;
  canvas.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, turn }; moved = 0; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener("pointermove", (e) => {
    const box = canvas.getBoundingClientRect();
    pointer = [e.clientX - box.left, e.clientY - box.top];
    touched = performance.now();
    if (drag) {
      moved = Math.max(moved, Math.abs(e.clientX - drag.x));
      turn = Math.max(-0.85, Math.min(0.85, drag.turn - (e.clientX - drag.x) / 160));
      return;
    }
    hover = quads.findIndex((quad) => quad && inside(pointer, quad));
    canvas.style.cursor = hover >= 0 && GO[hover] ? "pointer" : "";
  });
  canvas.addEventListener("pointerleave", () => { hover = -1; canvas.style.cursor = ""; touched = performance.now(); });
  canvas.addEventListener("pointerup", () => {
    const click = drag && moved < 4 && hover >= 0 && GO[hover]; // a tap, not a turn
    drag = null; released = performance.now();
    if (click) document.querySelector(`nav [data-view=${GO[hover]}]`).click();
  });
  canvas.addEventListener("pointercancel", () => { drag = null; released = performance.now(); });
  document.getElementById("reset-view").addEventListener("click", () => { turn = HOME; });
  requestAnimationFrame(draw);

  return {
    stats: () => ({ interval: Math.round(interval), cost: +cost.toFixed(1) }),
    set(index, values) {
      Object.assign(units[index], values);
      canvas.setAttribute("aria-label", `3D view of the server. ${units.map((u) => `${u.name} ${u.value}`).join(", ")}. The same figures are listed in the panels.`);
    },
  };
})();
