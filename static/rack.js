// A 3D server cabinet drawn on a canvas, with no libraries.
// The front panels come from rack-art.js; this file builds the cabinet around them, lights it,
// and turns it. Fill levels, colours and counts come from real readings. Blinking is decoration.
const Rack = (() => {
  const canvas = document.getElementById("rack");
  const screen = canvas.getContext("2d");
  let g = screen;
  let still = Calm.still();
  Calm.watch(() => { still = Calm.still(); });

  const { BLUE, GREEN, RED, AMBER } = RackArt.colors;
  const { FH, tint, clamp } = RackArt;
  const NAMES = ["CPU", "MEMORY", "DISK", "SERVICES", "NETWORK", "LOGS"];
  const units = NAMES.map((name) => ({ name, value: "-", sub: "", load: 0, color: BLUE, items: [], cells: [], act: 0 }));
  const W2 = 122, D2 = 82, STEP = 58, TOP = 114;       // a unit's half width, half depth, pitch, top row
  const PX = 132, PZ = 94, FLOOR = -208;               // cabinet posts and the floor
  const TILT = 0.34, COS_T = Math.cos(TILT), SIN_T = Math.sin(TILT), HOME = -0.52;
  const pull = units.map(() => 0);                       // a hovered unit slides out a little

  let interval = 40, cost = 0, touched = 0, drawn = false, released = 0, turn = HOME, drag = null, hover = -1;
  let flip = false; // true while drawing the reflection in the floor
  // On the light theme the floor is pale: shadows and tile lines turn dark-blue and glows are drawn normally, because "lighter" adds nothing to white.
  let light = typeof Theme !== "undefined" && Theme.light;
  window.addEventListener("themechange", () => { light = Theme.light; });
  const GLOW = () => (light ? "source-over" : "lighter");
  let pointer = [0, 0], onScreen = true, W = 0, H = 0, ratio = 1, scale = 1, angle = turn, spin = 0, last = 0;
  let art = null, comps = [], composed = [], frame = 0, hostName = "", plateHost = null;
  const quads = [];

  // ---- geometry ---------------------------------------------------------------------------------
  function project(x, y, z, a = angle) {
    if (flip) y = 2 * FLOOR - y;
    const rx = x * Math.cos(a) - z * Math.sin(a);
    const rz = x * Math.sin(a) + z * Math.cos(a);
    const ry = y * COS_T + rz * SIN_T;
    const k = scale * 1000 / (1000 + rz * COS_T - y * SIN_T);
    return [W / 2 + rx * k, H / 2 - 6 * scale - ry * k, k];
  }
  function path(points, close = true) {
    g.beginPath();
    points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    if (close) g.closePath();
  }
  function poly(points, fill, stroke, width = 1) {
    path(points);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.strokeStyle = stroke; g.lineWidth = width * scale; g.stroke(); }
  }
  function line(points, stroke, width = 1) {
    path(points, false);
    g.strokeStyle = stroke; g.lineWidth = width * scale; g.stroke();
  }
  const facing = (p) => ((p[1][0] - p[0][0]) * (p[2][1] - p[0][1]) - (p[1][1] - p[0][1]) * (p[2][0] - p[0][0]) < 0) !== flip;
  function shade(points, top, bottom) {
    const ys = points.map((p) => p[1]);
    const fill = g.createLinearGradient(0, Math.min(...ys), 0, Math.max(...ys));
    fill.addColorStop(0, top); fill.addColorStop(1, bottom);
    return fill;
  }
  const hex = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  function mix(a, b, t) {
    const A = hex(a), B = hex(b);
    return `rgb(${A.map((v, i) => Math.round(v + (B[i] - v) * t)).join(",")})`;
  }
  const inside = (point, quad) => {
    let hit = false;
    for (let i = 0, j = quad.length - 1; i < quad.length; j = i++) {
      const [xi, yi] = quad[i], [xj, yj] = quad[j];
      if ((yi > point[1]) !== (yj > point[1]) && point[0] < (xj - xi) * (point[1] - yi) / (yj - yi) + xi) hit = !hit;
    }
    return hit;
  };

  // The light comes from the upper left, in front. How bright is a wall that faces (nx, nz)?
  const LIGHT = (() => { const v = [-0.5, 0.35, -0.8], m = Math.hypot(...v); return v.map((x) => x / m); })();
  function lit(nx, nz) {
    const rx = nx * Math.cos(angle) - nz * Math.sin(angle), rz = nx * Math.sin(angle) + nz * Math.cos(angle);
    return clamp(rx * LIGHT[0] + rz * LIGHT[2]);
  }

  // Stretch a flat picture over a 3D surface. f(u, v) says where each point of the picture lands;
  // the picture is cut into strips so the far end still shrinks with distance.
  function blit(tex, f, strips = 8, overlap = 0.8) {
    const tw = tex.width, th = tex.height;
    for (let j = 0; j < strips; j++) {
      const u0 = j / strips, u1 = (j + 1) / strips;
      const p0 = f(u0, 0), p1 = f(u1, 0), p2 = f(u0, 1);
      const sw = (u1 - u0) * tw, sx = u0 * tw, take = Math.min(tw - sx, sw + overlap);
      g.setTransform(ratio * (p1[0] - p0[0]) / sw, ratio * (p1[1] - p0[1]) / sw,
        ratio * (p2[0] - p0[0]) / th, ratio * (p2[1] - p0[1]) / th, ratio * p0[0], ratio * p0[1]);
      g.drawImage(tex, sx, 0, take, th, 0, 0, take, th);
    }
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  // A box with lit walls. Used for the base and the roof.
  function slab(w, d, y0, y1, dark, bright, skipFront) {
    const walls = [[-w, -d, w, -d, 0, -1], [w, -d, w, d, 1, 0], [w, d, -w, d, 0, 1], [-w, d, -w, -d, -1, 0]];
    walls.forEach(([ax, az, bx, bz, nx, nz], i) => {
      const quad = [project(ax, y0, az), project(bx, y0, bz), project(bx, y1, bz), project(ax, y1, az)];
      if (!facing(quad) || (skipFront && i === 0)) return;
      poly(quad, shade(quad, mix(dark, bright, 0.08 + 0.85 * lit(nx, nz)), mix(dark, "#04080d", 0.35)), "rgba(150,210,255,0.32)", 0.7);
    });
    if (flip) return; // the roof of a mirrored box faces down, away from you
    const top = [project(-w, y1, -d), project(w, y1, -d), project(w, y1, d), project(-w, y1, d)];
    poly(top, shade(top, mix(dark, bright, 0.42), mix(dark, bright, 0.16)), "rgba(170,225,255,0.45)", 0.8);
  }

  // ---- textures ---------------------------------------------------------------------------------
  function ensureArt() {
    const s = Math.max(1, scale * ratio);
    if (art && s <= art.s * 1.1 && s >= art.s / 1.3 && plateHost === hostName) return;
    art = RackArt.build(s, hostName);
    plateHost = hostName;
    composed = [];
    comps = art.faces.map((face) => {
      const c = RackArt.make(face.width, face.height), ctx = c.getContext("2d");
      ctx.textBaseline = "alphabetic";
      return { canvas: c, ctx };
    });
  }
  function compose(i, time) { // the still picture of a unit plus its live lights, fans and figures
    if (i && composed[i] && frame % 2) return; // everything but the fans can update at half speed
    composed[i] = true;
    const { canvas: c, ctx } = comps[i];
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, c.width, c.height);
    ctx.drawImage(art.faces[i], 0, 0);
    ctx.setTransform(art.s, 0, 0, art.s, 0, 0);
    RackArt.paint(i, ctx, units[i], time, still, spin);
  }

  // ---- scenery ----------------------------------------------------------------------------------
  function floor(time, worst) {
    const [cx, cy] = project(0, FLOOR, 0, 0);
    g.save();
    g.translate(cx, cy); g.scale(1, 0.42);
    const pool = g.createRadialGradient(0, 0, 0, 0, 0, 330 * scale);
    pool.addColorStop(0, tint(worst, 0.32)); pool.addColorStop(0.5, tint(worst, 0.09)); pool.addColorStop(1, tint(worst, 0));
    g.fillStyle = pool; g.beginPath(); g.arc(0, 0, 330 * scale, 0, 7); g.fill();
    const shadow = g.createRadialGradient(0, 0, 0, 0, 0, 205 * scale);
    const dk = light ? "20,40,90" : "0,0,0", k = light ? 0.55 : 1;
    shadow.addColorStop(0, `rgba(${dk},${0.6 * k})`); shadow.addColorStop(0.7, `rgba(${dk},${0.3 * k})`); shadow.addColorStop(1, `rgba(${dk},0)`);
    g.fillStyle = shadow; g.beginPath(); g.arc(0, 0, 205 * scale, 0, 7); g.fill();
    g.restore();

    // floor tiles that fade into the dark
    const buckets = [new Path2D(), new Path2D(), new Path2D(), new Path2D()];
    const span = 360, step = 60, pieces = 12, len = 2 * span / pieces;
    for (let at = -span; at <= span; at += step) {
      for (let dir = 0; dir < 2; dir++) {
        for (let k = 0; k < pieces; k++) {
          const t0 = -span + k * len, t1 = t0 + len;
          const a = dir ? [t0, at] : [at, t0], b = dir ? [t1, at] : [at, t1];
          const far = Math.hypot((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) / span * 1.25;
          if (far >= 1) continue;
          const pa = project(a[0], FLOOR, a[1]), pb = project(b[0], FLOOR, b[1]);
          const bucket = buckets[Math.floor(far * 4)];
          bucket.moveTo(pa[0], pa[1]); bucket.lineTo(pb[0], pb[1]);
        }
      }
    }
    [0.34, 0.22, 0.12, 0.05].forEach((alpha, i) => {
      g.strokeStyle = light ? `rgba(50,100,170,${alpha * 1.25})` : `rgba(110,190,255,${alpha})`; g.lineWidth = scale; g.stroke(buckets[i]);
    });

    // a vented tile in front of the cabinet, where cool air comes up
    const tile = [[-214, -70], [-154, -70], [-154, -130], [-214, -130]].map(([x, z]) => project(x, FLOOR, z));
    poly(tile, light ? "rgba(205,220,240,0.95)" : "rgba(8,18,30,0.8)", tint(worst, 0.45), 0.9);
    g.globalCompositeOperation = GLOW();
    for (let r = 0; r < 5; r++) {
      for (let c = 0; c < 5; c++) {
        const [px, py, k] = project(-208 + c * 12, FLOOR, -76 - r * 12);
        g.fillStyle = tint(worst, 0.5);
        g.beginPath(); g.ellipse(px, py, 2.1 * k, 0.9 * k, 0, 0, 7); g.fill();
      }
    }
    for (let i = 0; i < 16 && !still; i++) { // cool air rising
      const t = ((time / 2400) + i / 16) % 1;
      const [px, py] = project(-208 + ((i * 37) % 48), FLOOR + t * 110, -76 - ((i * 53) % 48));
      g.fillStyle = tint(worst, 0.5 * (1 - t));
      g.beginPath(); g.arc(px, py, (1.1 + t * 1.8) * scale, 0, 7); g.fill();
    }
    g.globalCompositeOperation = "source-over";
  }

  function backWall() {
    const q = [project(-PX, -178, PZ), project(PX, -178, PZ), project(PX, 170, PZ), project(-PX, 170, PZ)];
    poly(q, shade(q, "#0b1520", "#05090f"), "rgba(120,190,255,0.2)", 0.8);
    for (let x = -112; x <= 112; x += 28) line([project(x, -178, PZ), project(x, 170, PZ)], "rgba(120,190,255,0.05)", 1);
  }

  function posts(behind, worst) {
    for (const [x, z] of [[-PX, -PZ], [PX, -PZ], [PX, PZ], [-PX, PZ]]) {
      if ((x * Math.sin(angle) + z * Math.cos(angle) > 0) !== behind) continue;
      const a = project(x, -178, z), b = project(x, 170, z);
      line([a, b], "#070c13", 7.5);
      line([[a[0] - scale * 1.6, a[1]], [b[0] - scale * 1.6, b[1]]], "rgba(150,200,255,0.2)", 1);
      if (z < 0) { // the front posts carry a light strip that follows the cabinet's status
        g.globalCompositeOperation = GLOW();
        line([a, b], tint(worst, 0.16), 8);
        g.globalCompositeOperation = "source-over";
        line([a, b], tint(worst, 0.9), 1.3);
      }
    }
  }

  function rails() { // the mounting rails the units are bolted to
    for (const [xa, xb] of [[-130, -112], [112, 130]]) {
      blit(art.rail, (u, v) => project(xa + (xb - xa) * u, 170 - 348 * v, -D2 - 0.6), 1);
    }
  }

  function plinth(worst) {
    for (const [x, z] of [[-124, -88], [124, -88], [124, 88], [-124, 88]]) { // adjustable feet
      line([project(x, -200, z), project(x, FLOOR, z)], "#080d14", 7);
      line([project(x, -207, z), project(x, FLOOR, z)], "rgba(190,215,240,0.45)", 3);
    }
    slab(140, 102, -200, -178, "#0b121a", "#34485f");
    for (const x of [-104, -34, 36, 106]) { // air slots in the front
      for (let v = 0; v < 6; v++) {
        const a = project(x - 22 + v * 8, -196, -103), b = project(x - 19 + v * 8, -182, -103);
        line([a, b], "#02050a", 2.2);
        line([[a[0] + scale, a[1]], [b[0] + scale, b[1]]], "rgba(130,200,255,0.3)", 0.6);
      }
    }
    g.globalCompositeOperation = GLOW(); // under-glow along the bottom edge
    line([project(-136, -199, -103), project(136, -199, -103)], tint(worst, 0.28), 7);
    g.globalCompositeOperation = "source-over";
    line([project(-136, -199, -103), project(136, -199, -103)], tint(worst, 0.95), 1.5);
  }

  function unit(i, time) {
    const y0 = TOP - i * STEP, dz = -pull[i], u = units[i];
    const sx = angle <= 0 ? 1 : -1, X = sx * W2;
    const sideZ = (t) => (sx > 0 ? -D2 + 2 * D2 * t : D2 - 2 * D2 * t) + dz;
    const topFace = [project(-W2, y0 + FH, -D2 + dz), project(W2, y0 + FH, -D2 + dz), project(W2, y0 + FH, D2 + dz), project(-W2, y0 + FH, D2 + dz)];
    poly(topFace, shade(topFace, "#2a3a4c", "#141d28"), "rgba(170,225,255,0.4)", 0.8);
    blit(art.side, (t, v) => project(X, y0 + FH * (1 - v), sideZ(t)), 4);
    compose(i, time);
    const at = (t, v) => project(-W2 + 2 * W2 * t, y0 + FH * (1 - v), -D2 + dz);
    blit(comps[i].canvas, at, 8);
    quads[i] = [at(0, 0), at(1, 0), at(1, 1), at(0, 1)];
    path(quads[i]);
    g.strokeStyle = u.color === RED ? tint(RED, 0.8) : u.color === AMBER ? tint(AMBER, 0.6) : "rgba(170,225,255,0.3)";
    g.lineWidth = scale * 0.8; g.stroke();
  }

  function sideGear(time) { // power strip and cables on the side that faces you
    const sx = angle <= 0 ? 1 : -1, X = sx * (W2 + 6);
    const bar = [project(X, 162, 44), project(X, 162, 62), project(X, -174, 62), project(X, -174, 44)];
    poly(bar, shade(bar, "#17212d", "#080d14"), "rgba(150,210,255,0.4)", 0.8);
    for (let i = 0; i < 12; i++) { // sockets
      const y = 144 - i * 26;
      poly([project(X, y, 48), project(X, y, 58), project(X, y - 12, 58), project(X, y - 12, 48)], "#02050a", "rgba(255,255,255,0.2)", 0.6);
      const [px, py, k] = project(X, y - 6, 45.4);
      g.fillStyle = GREEN; g.beginPath(); g.arc(px, py, 0.9 * k, 0, 7); g.fill();
    }
    const TX = sx * (W2 + 16), act = units[4].act;
    units.forEach((u, i) => { // one cable from each unit down a shared bundle
      const y0 = TOP - i * STEP;
      const a = project(sx * W2, y0 + 26, 30), c = project(sx * (W2 + 22), y0 + 28, 54), b = project(TX, y0 + 20, 72);
      g.beginPath(); g.moveTo(a[0], a[1]); g.quadraticCurveTo(c[0], c[1], b[0], b[1]);
      g.strokeStyle = "#060a10"; g.lineWidth = 4.2 * scale; g.stroke();
      g.setLineDash([5 * scale, 13 * scale]); g.lineDashOffset = -time / (46 - 24 * act);
      g.strokeStyle = u.color; g.lineWidth = 1.5 * scale; g.stroke();
      g.setLineDash([]);
    });
    const top = project(TX, 150, 72), bottom = project(TX, -196, 72), out = project(sx * (W2 + 70), FLOOR + 2, 150);
    line([top, bottom], "#060a10", 8);
    g.setLineDash([10 * scale, 20 * scale]); g.lineDashOffset = -time / (34 - 16 * act);
    line([top, bottom], tint(BLUE, 0.85), 2); g.setLineDash([]);
    for (let y = 130; y > -190; y -= 38) { // cable ties
      const [px, py, k] = project(TX, y, 72);
      line([[px - 4.6 * k, py], [px + 4.6 * k, py]], "#2b3a4c", 2.2);
    }
    g.beginPath(); g.moveTo(bottom[0], bottom[1]);
    g.quadraticCurveTo(...project(TX, FLOOR + 2, 110).slice(0, 2), out[0], out[1]);
    g.strokeStyle = "#060a10"; g.lineWidth = 6 * scale; g.stroke();
    g.strokeStyle = "rgba(110,170,230,0.3)"; g.lineWidth = 1 * scale; g.stroke();
  }

  function door(time) { // a smoked glass door with reflections and a handle
    const f = (u, v) => project(-PX + 2 * PX * u, 170 - 348 * v, -PZ);
    const glassQuad = [f(0, 0), f(1, 0), f(1, 1), f(0, 1)];
    poly(glassQuad, "rgba(150,205,255,0.03)", "rgba(150,210,255,0.3)", 1);
    poly([f(0.1, 0), f(0.19, 0), f(0.52, 1), f(0.43, 1)], "rgba(255,255,255,0.03)");
    poly([f(0.22, 0), f(0.25, 0), f(0.58, 1), f(0.55, 1)], "rgba(255,255,255,0.025)");
    if (!still) {
      const xs = glassQuad.map((p) => p[0]), x0 = Math.min(...xs), span = Math.max(...xs) - x0;
      const at = x0 + span * (((time / 5600) % 1.7) - 0.35);
      const sheen = g.createLinearGradient(at - span * 0.12, 0, at + span * 0.12, 0);
      sheen.addColorStop(0, "rgba(200,235,255,0)"); sheen.addColorStop(0.5, "rgba(200,235,255,0.085)"); sheen.addColorStop(1, "rgba(200,235,255,0)");
      poly(glassQuad, sheen);
    }
    const a = f(0.972, 0.34), b = f(0.972, 0.66);
    line([a, b], "#05080d", 5.4);
    line([[a[0] - scale, a[1]], [b[0] - scale, b[1]]], "rgba(210,230,250,0.6)", 1.2);
    const [lx, ly, k] = f(0.972, 0.5);
    g.fillStyle = "#cdd7e2"; g.beginPath(); g.arc(lx + 3 * k, ly, 2.6 * k, 0, 7); g.fill();
    g.fillStyle = "#1a222c"; g.fillRect(lx + 2.5 * k, ly - 1.7 * k, 1 * k, 3.4 * k);
  }

  function roofFan(cx, worst, time) {
    const top = (x, z) => project(x, 188, z);
    const ring = (x, z, r) => Array.from({ length: 28 }, (_, i) => top(x + Math.cos(i / 28 * 6.2832) * r, z + Math.sin(i / 28 * 6.2832) * r));
    poly(ring(cx, 0, 42), "#1a2531", "rgba(170,225,255,0.5)", 1);
    poly(ring(cx, 0, 38), "#02060b", "rgba(0,0,0,0.9)", 1);
    for (let i = 0; i < 9 && !still; i++) { // warm air rising
      const t = ((time / 2600) + i / 9 + (cx > 0 ? 0.37 : 0)) % 1;
      const [sx, sy] = project(cx + Math.sin(i * 7.1 + time / 900) * 16, 190 + t * 120, Math.cos(i * 4.3) * 14);
      g.fillStyle = tint(units[0].color, 0.2 * (1 - t) * (0.4 + units[0].load / 100));
      g.beginPath(); g.arc(sx, sy, (1.2 + t * 3.6) * scale, 0, 7); g.fill();
    }
    for (let i = 0; i < 9; i++) {
      const a = spin + i * 0.6981;
      poly([top(cx, 0), top(cx + Math.cos(a) * 36, Math.sin(a) * 36), top(cx + Math.cos(a + 0.5) * 35, Math.sin(a + 0.5) * 35)], i % 2 ? "#36597f" : "#2d4d71");
    }
    for (const r of [14, 24, 34]) poly(ring(cx, 0, r), null, "rgba(180,215,250,0.3)", 0.7);
    for (let i = 0; i < 8; i++) line([top(cx, 0), top(cx + Math.cos(i * 0.7854) * 38, Math.sin(i * 0.7854) * 38)], "rgba(180,215,250,0.22)", 0.7);
    poly(ring(cx, 0, 9), "#0b1520", tint(worst, 0.95), 1.4);
  }

  function beacon(worst) { // a three-colour signal light that says how the server is doing
    const state = worst === RED ? 2 : worst === AMBER ? 1 : 0, colors = [GREEN, AMBER, RED];
    const bx = 104, bz = 46;
    const base = project(bx, 188, bz);
    g.fillStyle = "#0b121a"; g.beginPath(); g.ellipse(base[0], base[1], 9.5 * base[2], 4 * base[2], 0, 0, 7); g.fill();
    for (let j = 0; j < 3; j++) {
      const a = project(bx, 190 + j * 10, bz), b = project(bx, 200 + j * 10, bz), w = 7.2 * a[2];
      const on = j === state, color = colors[j];
      const body = g.createLinearGradient(a[0] - w, 0, a[0] + w, 0);
      body.addColorStop(0, tint(color, on ? 0.55 : 0.16)); body.addColorStop(0.35, tint(color, on ? 1 : 0.34));
      body.addColorStop(1, tint(color, on ? 0.5 : 0.1));
      g.fillStyle = body;
      g.beginPath(); if (g.roundRect) g.roundRect(a[0] - w, b[1], w * 2, a[1] - b[1], 2 * scale); else g.rect(a[0] - w, b[1], w * 2, a[1] - b[1]);
      g.fill();
      g.strokeStyle = "rgba(255,255,255,0.18)"; g.lineWidth = 0.6 * scale; g.stroke();
      if (on) {
        const pulse = still ? 1 : 0.75 + 0.25 * Math.sin(last / 260);
        g.globalCompositeOperation = GLOW();
        g.drawImage(RackArt.sprite(color), a[0] - w * 4, (a[1] + b[1]) / 2 - w * 4, w * 8, w * 8);
        g.globalAlpha = 0.5 * pulse; g.drawImage(RackArt.sprite(color), a[0] - w * 6, (a[1] + b[1]) / 2 - w * 6, w * 12, w * 12);
        g.globalAlpha = 1; g.globalCompositeOperation = "source-over";
      }
    }
    const cap = project(bx, 220, bz);
    g.fillStyle = "#0b121a"; g.beginPath(); g.ellipse(cap[0], cap[1], 7.4 * cap[2], 3 * cap[2], 0, 0, 7); g.fill();
  }

  function lid(time, worst) {
    slab(134, 96, 170, 188, "#0e161f", "#3a4f66", true);
    blit(art.plate, (u, v) => project(-134 + 268 * u, 188 - 18 * v, -96), 4);
    roofFan(-52, worst, time); roofFan(46, worst, time);
    beacon(worst);
    const sweep = still ? 0 : (time / 14) % 150; // a light that runs along the plate
    line([project(-134 + 90 + sweep, 179, -96.4), project(-134 + 104 + sweep, 179, -96.4)], "rgba(159,228,255,0.8)", 1.6);
  }

  function cabinet(time, worst) {
    g.lineJoin = "round"; g.lineCap = "round";
    backWall();
    posts(true, worst);
    rails();
    plinth(worst);
    for (let i = units.length - 1; i >= 0; i--) unit(i, time);
    sideGear(time);
    posts(false, worst);
    door(time);
    lid(time, worst);
  }

  // A faint reflection of the base, the lowest units and the light strips in the floor. The scene is
  // mirrored about the floor plane, so it joins the real cabinet at its feet from any angle.
  function reflection(worst) {
    flip = true;
    g.globalAlpha = 0.2;
    slab(140, 102, -200, -178, "#0b121a", "#34485f");
    g.globalAlpha = 1;
    for (const [i, alpha] of [[5, 0.16], [4, 0.07]]) {
      g.globalAlpha = alpha;
      const y0 = TOP - i * STEP, sx = angle <= 0 ? 1 : -1;
      blit(art.side, (t, v) => project(sx * W2, y0 + FH * (1 - v), sx > 0 ? -D2 + 2 * D2 * t : D2 - 2 * D2 * t), 3);
      blit(comps[i].canvas, (t, v) => project(-W2 + 2 * W2 * t, y0 + FH * (1 - v), -D2), 4);
    }
    g.globalAlpha = 1;
    for (const x of [-PX, PX]) { // the front posts' light strips, fading downwards
      const a = project(x, -178, -PZ), b = project(x, -40, -PZ);
      const fade = g.createLinearGradient(0, a[1], 0, b[1]);
      fade.addColorStop(0, tint(worst, 0.5)); fade.addColorStop(1, tint(worst, 0));
      line([a, b], fade, 1.4);
    }
    g.globalCompositeOperation = GLOW();
    line([project(-136, -199, -103), project(136, -199, -103)], tint(worst, 0.16), 6);
    g.globalCompositeOperation = "source-over";
    flip = false;
  }

  function draw(time) {
    requestAnimationFrame(draw);
    // Calm mode draws a few times a second, and at full speed only while you are using the rack.
    const wanted = still && !drag && time - touched > 1500 ? 250 : interval;
    if (time - last < wanted || document.hidden || (!onScreen && drawn)) return; // always draw once, so it is never blank
    const began = performance.now();
    if (canvas.clientWidth) drawn = true;
    const elapsed = Math.min(time - last, 100);
    last = time;
    W = canvas.clientWidth; H = canvas.clientHeight;
    if (!W || !H) return;
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    const dw = Math.round(W * ratio), dh = Math.round(H * ratio);
    if (canvas.width !== dw || canvas.height !== dh) { canvas.width = dw; canvas.height = dh; }
    scale = Math.min(W / 540, H / 548);
    ensureArt();
    frame++;
    if (!drag && time - released > 5000) turn += (HOME - turn) * 0.05; // glide back to the front
    angle = turn + (drag || still ? 0 : Math.sin(time / 3200) * 0.09);
    if (!still) spin += elapsed * (0.003 + units[0].load * 0.00012); // fans follow the processor load
    const clock = still ? 0 : time;
    pull.forEach((p, i) => { pull[i] += ((hover === i && !drag ? 9 : 0) - p) * (still ? 1 : 0.22); });

    const worst = units.some((u) => u.color === RED) ? RED : units.some((u) => u.color === AMBER) ? AMBER : BLUE;
    g = screen;
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.imageSmoothingQuality = "high";
    g.clearRect(0, 0, W, H);
    const breathe = still ? 0.5 : 0.5 + 0.5 * Math.sin(time / 1800); // a glow behind that follows the status
    const bloom = g.createRadialGradient(W / 2, H * 0.45, 0, W / 2, H * 0.45, Math.max(W, H) * 0.6);
    bloom.addColorStop(0, tint(worst, 0.1 + 0.07 * breathe)); bloom.addColorStop(1, tint(worst, 0));
    g.fillStyle = bloom; g.fillRect(0, 0, W, H);
    floor(clock, worst);
    reflection(worst); // under the cabinet, over the floor
    cabinet(clock, worst);
    hoverUnit();
    // On a slow machine, draw less often so the rest of the page stays smooth: keep this drawing
    // to about a quarter of the time, but never slower than about 10 frames a second.
    cost = cost * 0.85 + (performance.now() - began) * 0.15;
    interval = Math.max(40, Math.min(100, cost * 4));
  }

  const HINT = ["Processor load", "Memory in use", "Disk used", "Services running", "Listening ports", "Recent warnings"];
  const GO = [null, null, null, "services", "ports", "logs"];
  function hoverUnit() {
    if (drag || hover < 0 || !quads[hover]) return;
    const u = units[hover];
    poly(quads[hover], "rgba(120,220,255,0.06)", "#9fe4ff", 1.8);
    const words = `${u.name}  ${u.value}`, sub = u.sub || "", hint = GO[hover] ? `${HINT[hover]} · click to open` : HINT[hover];
    g.font = "700 13px system-ui, sans-serif";
    const w1 = g.measureText(words).width;
    g.font = "11px system-ui, sans-serif";
    const w = Math.max(w1, g.measureText(hint).width, g.measureText(sub).width) + 24, h = sub ? 56 : 42;
    const x = Math.min(pointer[0] + 16, W - w - 6), y = Math.max(6, pointer[1] - h - 8);
    g.fillStyle = "rgba(6,14,28,0.95)"; g.strokeStyle = "rgba(120,190,255,0.5)"; g.lineWidth = 1;
    g.beginPath(); if (g.roundRect) g.roundRect(x, y, w, h, 10); else g.rect(x, y, w, h); g.fill(); g.stroke();
    g.fillStyle = u.color; g.fillRect(x + 1, y + 9, 2.4, h - 18);
    g.fillStyle = "#fff"; g.font = "700 13px system-ui, sans-serif"; g.fillText(words, x + 12, y + 18);
    g.fillStyle = "#b5c8e6"; g.font = "11px system-ui, sans-serif";
    if (sub) g.fillText(sub, x + 12, y + 33);
    g.fillStyle = "#7f97ba"; g.fillText(hint, x + 12, y + h - 9);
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
  const expand = document.getElementById("expand-rack"), row = document.querySelector(".stage-row");
  function expanded(on) { // show the rack across the whole row, so every label and lamp can be read
    row.classList.toggle("focus", on);
    expand.setAttribute("aria-pressed", String(on));
    expand.textContent = on ? "Collapse" : "Expand";
    if (on) row.scrollIntoView({ block: "start" });
  }
  expand.addEventListener("click", () => expanded(!row.classList.contains("focus")));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && row.classList.contains("focus")) expanded(false); });
  requestAnimationFrame(draw);

  return {
    stats: () => ({ interval: Math.round(interval), cost: +cost.toFixed(1) }),
    host(name) { hostName = String(name || "").slice(0, 40); },
    set(index, values) {
      Object.assign(units[index], values);
      if (index === 3 && values.items) { // failed services first, then running ones, then the rest
        units[3].cells = values.items.map((s) => (s === "failed" ? 3 : s === "active" ? 2 : 1)).sort((a, b) => b - a).slice(0, 64);
      }
      canvas.setAttribute("aria-label", `3D view of the server. ${units.map((u) => `${u.name} ${u.value}`).join(", ")}. The same figures are listed in the panels.`);
    },
  };
})();
