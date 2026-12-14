// A dotted 3D globe that marks the countries failed SSH logins come from.
// Drag (or use the arrow keys) to turn it; it spins slowly on its own unless motion is reduced.
const Globe = (() => {
  const canvas = document.getElementById("globe");
  if (!canvas || typeof GEO === "undefined") return { set() {} };
  let still = Calm.still();
  Calm.watch(() => { still = Calm.still(); });
  const RAD = Math.PI / 180, RED = "#ff5d6c";

  // Land dots, stored once as longitude and latitude values.
  const lon = [], sinLon = [], cosLon = [], sinLat = [], cosLat = [];
  GEO.land.forEach((row, i) => {
    const lat = (90 - GEO.step / 2 - i * GEO.step) * RAD;
    // Dots crowd together near the poles, so keep fewer of them there to space them evenly.
    const every = Math.max(1, Math.round(1 / Math.cos(lat)));
    for (let j = 0; j < row.length; j++) {
      if (row[j] !== "1" || (j + i) % every) continue;
      const l = (-180 + GEO.step / 2 + j * GEO.step) * RAD;
      lon.push(l); sinLon.push(Math.sin(l)); cosLon.push(Math.cos(l));
      sinLat.push(Math.sin(lat)); cosLat.push(Math.cos(lat));
    }
  });
  const dots = lon.length;
  const screen = new Float32Array(dots * 3); // x, y, depth for every dot

  let spin = 20 * RAD, tilt = 22 * RAD, pins = [], focus = null, dirty = true;
  let drag = null, pausedUntil = 0, focused = false;

  // Turn a longitude and latitude (radians) into screen position and depth for the current view.
  function place(l, phi) {
    const cl = Math.cos(l - spin), sl = Math.sin(l - spin), cp = Math.cos(phi), sp = Math.sin(phi);
    return [cp * sl, Math.cos(tilt) * sp - Math.sin(tilt) * cp * cl, Math.sin(tilt) * sp + Math.cos(tilt) * cp * cl];
  }

  function set(list) {
    pins = list.map((p) => ({ ...p, l: p.lon * RAD, phi: p.lat * RAD }));
    const top = pins[0];
    canvas.setAttribute("aria-label", top
      ? `Globe marking ${pins.length} ${pins.length === 1 ? "country" : "countries"}; most attempts from ${top.name}`
      : "Globe with no attack sources to show");
    if (top && !focused && !drag) {
      focused = true;
      focus = { l: top.l, phi: Math.max(-50, Math.min(50, top.lat)) * RAD };
      if (still) { spin = focus.l; tilt = focus.phi; focus = null; }
    }
    dirty = true;
  }

  function draw(time) {
    const c = Viz.prepare(canvas);
    if (!c) return;
    const { g, w, h } = c;
    const cx = w / 2, cy = h / 2, R = Math.max(40, Math.min(w, h) / 2 - 10);

    // Sphere, with a soft glow around it.
    const glow = g.createRadialGradient(cx, cy, R * 0.92, cx, cy, R * 1.18);
    glow.addColorStop(0, "rgba(53,200,255,0.28)"); glow.addColorStop(1, "rgba(53,200,255,0)");
    g.fillStyle = glow; g.beginPath(); g.arc(cx, cy, R * 1.18, 0, 7); g.fill();
    const body = g.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.1, cx, cy, R);
    body.addColorStop(0, "#12315f"); body.addColorStop(1, "#050d1d");
    g.fillStyle = body; g.beginPath(); g.arc(cx, cy, R, 0, 7); g.fill();
    g.strokeStyle = "rgba(90,180,255,0.4)"; g.lineWidth = 1; g.stroke();

    // Land dots, brighter toward the middle of the globe.
    const ct = Math.cos(tilt), st = Math.sin(tilt);
    for (let i = 0; i < dots; i++) {
      const cl = cosLon[i] * Math.cos(spin) + sinLon[i] * Math.sin(spin);
      const sl = sinLon[i] * Math.cos(spin) - cosLon[i] * Math.sin(spin);
      screen[i * 3] = cosLat[i] * sl;
      screen[i * 3 + 1] = ct * sinLat[i] - st * cosLat[i] * cl;
      screen[i * 3 + 2] = st * sinLat[i] + ct * cosLat[i] * cl;
    }
    const size = Math.max(1.3, R / 95);
    for (const [low, high, alpha] of [[0, 0.3, 0.22], [0.3, 0.62, 0.5], [0.62, 2, 0.9]]) {
      g.fillStyle = `rgba(80,190,255,${alpha})`;
      g.beginPath();
      for (let i = 0; i < dots; i++) {
        const z = screen[i * 3 + 2];
        if (z > low && z <= high) g.rect(cx + screen[i * 3] * R - size / 2, cy - screen[i * 3 + 1] * R - size / 2, size, size);
      }
      g.fill();
    }

    // Pulsing markers, sized by how many attempts came from each country.
    const biggest = Math.max(1, ...pins.map((p) => p.count));
    const beat = still ? 0.5 : (time / 1600) % 1;
    pins.forEach((p, index) => {
      const [x, y, z] = place(p.l, p.phi);
      if (z < 0.05) return;
      const px = cx + x * R, py = cy - y * R, r = 3 + 5 * Math.sqrt(p.count / biggest);
      g.globalAlpha = Math.min(1, z * 1.6);
      g.strokeStyle = RED; g.lineWidth = 1.5;
      g.beginPath(); g.arc(px, py, r + beat * 14, 0, 7);
      g.globalAlpha *= 1 - beat; g.stroke();
      g.globalAlpha = Math.min(1, z * 1.6);
      g.fillStyle = RED; g.shadowColor = RED; g.shadowBlur = 12;
      g.beginPath(); g.arc(px, py, r, 0, 7); g.fill();
      g.shadowBlur = 0;
      if (index < 3) {
        g.fillStyle = "#e6f0ff"; g.font = "600 11px system-ui, sans-serif";
        g.textAlign = px > cx ? "left" : "right";
        g.fillText(p.name, px + (px > cx ? r + 6 : -r - 6), py + 4);
        g.textAlign = "left";
      }
      g.globalAlpha = 1;
    });
    dirty = false;
  }

  let last = 0;
  function frame(time) {
    requestAnimationFrame(frame);
    if (document.hidden || !canvas.offsetParent || time - last < 32) return;
    const dt = Math.min(0.1, (time - last) / 1000);
    last = time;
    if (!drag && !still) {
      if (focus) {
        const gap = Math.atan2(Math.sin(focus.l - spin), Math.cos(focus.l - spin));
        spin += gap * 0.07; tilt += (focus.phi - tilt) * 0.07;
        if (Math.abs(gap) < 0.01) focus = null;
      } else if (time > pausedUntil) {
        spin += 0.12 * dt;
      }
    }
    if (!still || dirty) draw(time);
  }
  requestAnimationFrame(frame);

  canvas.addEventListener("pointerdown", (event) => {
    drag = { x: event.clientX, y: event.clientY, spin, tilt };
    focus = null;
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const R = Math.max(40, Math.min(canvas.clientWidth, canvas.clientHeight) / 2 - 10);
    spin = drag.spin - (event.clientX - drag.x) / R;
    tilt = Math.max(-1.1, Math.min(1.1, drag.tilt + (event.clientY - drag.y) / R));
    dirty = true;
  });
  const release = () => { drag = null; pausedUntil = performance.now() + 4000; };
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);
  canvas.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: [-0.2, 0], ArrowRight: [0.2, 0], ArrowUp: [0, 0.15], ArrowDown: [0, -0.15] }[event.key];
    if (!step) return;
    event.preventDefault();
    spin += step[0]; tilt = Math.max(-1.1, Math.min(1.1, tilt + step[1]));
    focus = null; pausedUntil = performance.now() + 4000; dirty = true;
  });
  window.addEventListener("resize", () => { dirty = true; });

  return { set };
})();
