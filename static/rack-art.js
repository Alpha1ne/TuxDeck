// Front-panel artwork for the 3D rack.
// Each unit is painted flat, in "drawing units" (244 wide, 52 tall, y down), and rack.js stretches
// the picture onto the 3D box. The still parts are painted once per size; the live parts (values,
// lights, fans, meters) are painted again on every frame.
// Fill levels, colours and counts come from real readings. Blinking lights are decoration.
const RackArt = (() => {
  const FW = 244, FH = 52;          // front of a unit
  const SW = 164;                   // side of a unit (its depth)
  const PW = 268, PH = 18;          // name plate on the roof edge
  const RW = 18, RH = 348;          // mounting rail
  const BLUE = "#35c8ff", GREEN = "#4ee6a8", RED = "#ff5d6c", AMBER = "#ffb84d";
  const SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
  const MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace";

  let seed = 11;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const make = (w, h) => {
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(w));
    canvas.height = Math.max(1, Math.round(h));
    return canvas;
  };
  const tint = (hex, a) => `rgba(${parseInt(hex.slice(1, 3), 16)},${parseInt(hex.slice(3, 5), 16)},${parseInt(hex.slice(5, 7), 16)},${a})`;
  const spaced = (c, px) => { if ("letterSpacing" in c) c.letterSpacing = px; };
  function round(c, x, y, w, h, r) {
    c.beginPath();
    if (c.roundRect) c.roundRect(x, y, w, h, r); else c.rect(x, y, w, h);
  }
  function ellipsize(c, words, width) {
    if (c.measureText(words).width <= width) return words;
    let s = words;
    while (s.length > 1 && c.measureText(`${s}…`).width > width) s = s.slice(0, -1);
    return `${s}…`;
  }

  // ---- lights -----------------------------------------------------------------------------
  const sprites = new Map();
  function sprite(color) { // a soft round glow, painted once per colour
    let s = sprites.get(color);
    if (!s) {
      s = make(48, 48);
      const c = s.getContext("2d");
      const g = c.createRadialGradient(24, 24, 0, 24, 24, 24);
      g.addColorStop(0, tint(color, 0.95));
      g.addColorStop(0.28, tint(color, 0.42));
      g.addColorStop(1, tint(color, 0));
      c.fillStyle = g;
      c.fillRect(0, 0, 48, 48);
      sprites.set(color, s);
    }
    return s;
  }
  function glow(c, x, y, r, color, alpha = 1) {
    c.globalCompositeOperation = "lighter";
    c.globalAlpha = alpha;
    c.drawImage(sprite(color), x - r, y - r, r * 2, r * 2);
    c.globalAlpha = 1;
    c.globalCompositeOperation = "source-over";
  }
  function led(c, x, y, r, color, on, strength = 1) {
    if (on && r > 1.4) glow(c, x, y, r * 4.4, color, 0.85 * strength);
    c.fillStyle = on ? color : "#13202e";
    c.beginPath(); c.arc(x, y, r, 0, 7); c.fill();
    c.fillStyle = on ? "rgba(255,255,255,0.8)" : "rgba(255,255,255,0.07)";
    c.beginPath(); c.arc(x - r * 0.32, y - r * 0.32, r * 0.36, 0, 7); c.fill();
  }

  // ---- still parts --------------------------------------------------------------------------
  function screw(c, x, y, r) {
    const g = c.createRadialGradient(x - r * 0.35, y - r * 0.35, 0, x, y, r);
    g.addColorStop(0, "#f4f8fc"); g.addColorStop(0.55, "#97a4b4"); g.addColorStop(1, "#46515e");
    c.fillStyle = g;
    c.beginPath(); c.arc(x, y, r, 0, 7); c.fill();
    c.strokeStyle = "rgba(0,0,0,0.5)"; c.lineWidth = 0.35; c.stroke();
    const a = rnd() * 3;
    c.strokeStyle = "#232d38"; c.lineWidth = 0.55;
    c.beginPath();
    c.moveTo(x + Math.cos(a) * r * 0.7, y + Math.sin(a) * r * 0.7); c.lineTo(x - Math.cos(a) * r * 0.7, y - Math.sin(a) * r * 0.7);
    c.moveTo(x - Math.sin(a) * r * 0.7, y + Math.cos(a) * r * 0.7); c.lineTo(x + Math.sin(a) * r * 0.7, y - Math.cos(a) * r * 0.7);
    c.stroke();
  }

  function brushed(c, x, y, w, h, strength = 0.07) { // fine grain, like brushed metal
    c.globalAlpha = strength;
    for (let yy = y; yy < y + h; yy += 0.45) {
      c.fillStyle = rnd() > 0.5 ? "#ffffff" : "#000000";
      c.fillRect(x, yy, w, 0.25 + rnd() * 0.35);
    }
    c.globalAlpha = 1;
  }

  const meshTiles = new Map();
  function mesh(c, s, x, y, w, h) { // a plate of staggered round holes
    const pitch = Math.max(4, Math.round(3.1 * s));
    let tile = meshTiles.get(pitch);
    if (!tile) {
      tile = make(pitch, pitch);
      const t = tile.getContext("2d");
      for (const [px, py] of [[0.25, 0.25], [0.75, 0.75]]) {
        t.fillStyle = "#02050a";
        t.beginPath(); t.arc(pitch * px, pitch * py, pitch * 0.2, 0, 7); t.fill();
        t.fillStyle = "rgba(150,195,255,0.22)";
        t.beginPath(); t.arc(pitch * px + 0.4, pitch * py + pitch * 0.17, pitch * 0.09, 0, 7); t.fill();
      }
      meshTiles.set(pitch, tile);
    }
    const g = c.createLinearGradient(0, y, 0, y + h);
    g.addColorStop(0, "#222f3d"); g.addColorStop(1, "#111a24");
    c.fillStyle = g; c.fillRect(x, y, w, h);
    c.save();
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.fillStyle = c.createPattern(tile, "repeat");
    c.fillRect(Math.round(x * s), Math.round(y * s), Math.round(w * s), Math.round(h * s));
    c.restore();
  }

  function glass(c, x, y, w, h, r = 2.2) { // a dark glass window with a soft sheen
    round(c, x, y, w, h, r);
    c.fillStyle = "#03080e"; c.fill();
    const g = c.createLinearGradient(0, y, 0, y + h);
    g.addColorStop(0, "rgba(120,180,255,0.13)"); g.addColorStop(0.4, "rgba(120,180,255,0.03)"); g.addColorStop(1, "rgba(0,0,0,0)");
    c.fillStyle = g; c.fill();
    c.strokeStyle = "rgba(125,190,255,0.34)"; c.lineWidth = 0.6; c.stroke();
    c.save();
    round(c, x, y, w, h, r); c.clip();
    c.fillStyle = "rgba(255,255,255,0.05)";
    c.beginPath(); c.moveTo(x, y); c.lineTo(x + w * 0.58, y); c.lineTo(x, y + h * 0.9); c.fill();
    c.restore();
  }

  function chassis(c) {
    const g = c.createLinearGradient(0, 0, 0, FH);
    g.addColorStop(0, "#2c3947"); g.addColorStop(0.1, "#212d3a"); g.addColorStop(0.6, "#151d28"); g.addColorStop(1, "#0b1118");
    c.fillStyle = g; c.fillRect(0, 0, FW, FH);
    brushed(c, 0, 0, FW, FH);
    c.fillStyle = "rgba(200,230,255,0.4)"; c.fillRect(0, 0, FW, 0.8);
    c.fillStyle = "rgba(0,0,0,0.65)"; c.fillRect(0, FH - 1, FW, 1);
    c.fillStyle = "rgba(255,255,255,0.05)"; c.fillRect(0, FH - 2, FW, 0.6);
  }

  function ear(c, x, left) {
    const w = 10;
    const g = c.createLinearGradient(x, 0, x + w, 0);
    g.addColorStop(0, "#e2e9f1"); g.addColorStop(0.35, "#aab6c4"); g.addColorStop(0.72, "#7a8696"); g.addColorStop(1, "#59636f");
    c.fillStyle = g; c.fillRect(x, 0, w, FH);
    brushed(c, x, 0, w, FH, 0.05);
    c.fillStyle = "rgba(255,255,255,0.55)"; c.fillRect(x, 0, w, 0.7);
    c.fillStyle = "rgba(0,0,0,0.5)"; c.fillRect(x, FH - 0.9, w, 0.9);
    c.fillStyle = "rgba(0,0,0,0.55)"; c.fillRect(left ? x + w - 1.1 : x, 0, 1.1, FH);
    c.fillStyle = "rgba(255,255,255,0.18)"; c.fillRect(left ? x + w - 2.1 : x + 1.1, 0, 0.5, FH);
    screw(c, x + 5, 8.5, 2.6);
    screw(c, x + 5, FH - 8.5, 2.6);
    round(c, x + 3, FH / 2 - 5, 4, 10, 2); // a slot for the latch
    c.fillStyle = "#18202a"; c.fill();
    c.strokeStyle = "rgba(255,255,255,0.22)"; c.lineWidth = 0.4; c.stroke();
  }

  function frame(c, name) { // the parts every unit has
    chassis(c);
    ear(c, 0, true);
    ear(c, FW - 10, false);
    glass(c, 14, 5, 66, 42);
    c.fillStyle = "#9db6d8"; c.font = `800 6.5px ${SANS}`; spaced(c, "1px");
    c.fillText(name, 20, 13); spaced(c, "0px");
    c.fillStyle = "rgba(160,190,225,0.35)"; c.font = `800 3.6px ${SANS}`; spaced(c, "1.4px");
    c.textAlign = "right"; c.fillText("TUXDECK", 224, 50); c.textAlign = "left"; spaced(c, "0px");
    // three small lamp housings on the right edge
    for (const y of [13, 26, 39]) {
      round(c, 224.6, y - 4.4, 7, 8.8, 3.5); c.fillStyle = "#070c12"; c.fill();
      c.strokeStyle = "rgba(255,255,255,0.14)"; c.lineWidth = 0.4; c.stroke();
    }
  }

  const bodies = [
    (c, s) => { // CPU: two fans behind a perforated plate, and a well for the core meters
      mesh(c, s, 83, 5, 71, 42);
      for (const cx of [100.5, 135.5]) {
        round(c, cx - 16.4, 26 - 16.4, 32.8, 32.8, 3.2);
        const g = c.createLinearGradient(0, 9, 0, 43);
        g.addColorStop(0, "#1a2531"); g.addColorStop(1, "#0b121a");
        c.fillStyle = g; c.fill();
        c.strokeStyle = "rgba(160,205,255,0.35)"; c.lineWidth = 0.5; c.stroke();
        for (const [dx, dy] of [[-13.8, -13.8], [13.8, -13.8], [-13.8, 13.8], [13.8, 13.8]]) screw(c, cx + dx, 26 + dy, 1.2);
        c.fillStyle = "#02060b"; c.beginPath(); c.arc(cx, 26, 15.4, 0, 7); c.fill();
        c.strokeStyle = "rgba(190,220,255,0.55)"; c.lineWidth = 0.7; c.stroke();
      }
      glass(c, 158, 5, 64, 42);
      c.fillStyle = "rgba(150,185,230,0.5)"; c.font = `700 3.6px ${SANS}`; spaced(c, "0.9px");
      c.fillText("CORE LOAD", 162, 11); spaced(c, "0px");
    },
    (c) => { // MEMORY: a bank of sixteen modules
      glass(c, 83, 5, 141, 42, 2.4);
      for (let k = 0; k < 16; k++) {
        const x = 86.2 + k * 8.62;
        round(c, x, 8, 7.2, 37, 1.2);
        const g = c.createLinearGradient(x, 0, x + 7.2, 0);
        g.addColorStop(0, "#324559"); g.addColorStop(0.45, "#1f2e40"); g.addColorStop(1, "#0f1925");
        c.fillStyle = g; c.fill();
        c.strokeStyle = "rgba(170,210,255,0.28)"; c.lineWidth = 0.35; c.stroke();
        c.fillStyle = "#070d14";
        for (let r = 0; r < 3; r++) c.fillRect(x + 1.3, 15 + r * 8.2, 4.6, 5.2); // memory chips
        c.fillStyle = "rgba(255,255,255,0.11)";
        c.fillRect(x + 0.7, 8.8, 0.7, 35);
        c.fillStyle = "#b9953f"; // gold contacts
        for (let t = 0; t < 4; t++) c.fillRect(x + 0.9 + t * 1.5, 43.2, 0.9, 1.8);
      }
    },
    (c) => { // DISK: eight hot-swap drive carriers
      glass(c, 83, 5, 143, 42, 2.4);
      for (let k = 0; k < 8; k++) {
        const x = 85.5 + k * 17.6;
        round(c, x, 7, 15.6, 38, 1.6);
        const g = c.createLinearGradient(0, 7, 0, 45);
        g.addColorStop(0, "#2a3a4d"); g.addColorStop(0.5, "#182331"); g.addColorStop(1, "#0d1620");
        c.fillStyle = g; c.fill();
        c.strokeStyle = "rgba(170,210,255,0.3)"; c.lineWidth = 0.4; c.stroke();
        c.fillStyle = "#050a10";
        for (let v = 0; v < 3; v++) c.fillRect(x + 3, 12 + v * 5, 9.6, 2.2); // vents
        round(c, x + 2.6, 39, 10.4, 3.8, 1.2); // release latch
        c.fillStyle = "#6d7b8c"; c.fill();
        c.fillStyle = "rgba(255,255,255,0.35)"; c.fillRect(x + 3.4, 39.4, 8.8, 0.6);
        c.fillStyle = "#0a1119"; c.fillRect(x + 3, 33.3, 9.6, 1.5); // capacity bar slot
      }
    },
    (c) => { // SERVICES: sixty-four lamp cells
      glass(c, 83, 5, 141, 42, 2.4);
      c.fillStyle = "#0a131e";
      for (let i = 0; i < 64; i++) {
        round(c, 85.5 + (i % 16) * 8.65, 8.5 + Math.floor(i / 16) * 9.1, 6.4, 6.4, 1.3); c.fill();
      }
    },
    (c) => { // NETWORK: six network sockets and two fibre cages
      glass(c, 83, 5, 141, 42, 2.4);
      for (let k = 0; k < 6; k++) {
        const x = 88 + k * 16.6;
        round(c, x, 13, 13, 16, 1.4);
        const g = c.createLinearGradient(x, 0, x + 13, 0);
        g.addColorStop(0, "#b9c4d1"); g.addColorStop(0.5, "#7d8998"); g.addColorStop(1, "#4d5764");
        c.fillStyle = g; c.fill();
        c.fillStyle = "#010305"; c.fillRect(x + 1.8, 15.4, 9.4, 10.2); // opening
        c.fillStyle = "#1a222c"; c.fillRect(x + 4.6, 25.2, 3.8, 1.6); // latch notch
        c.fillStyle = "#c19a42";
        for (let p = 0; p < 8; p++) c.fillRect(x + 2.6 + p * 1.1, 16.2, 0.55, 4.4); // contacts
        for (const lx of [x + 1.2, x + 8.2]) { c.fillStyle = "#06090e"; c.fillRect(lx, 7.2, 3.6, 3.2); }
      }
      for (let k = 0; k < 2; k++) {
        const x = 189.5 + k * 18;
        round(c, x, 13, 15, 12, 1.2);
        const g = c.createLinearGradient(x, 0, x + 15, 0);
        g.addColorStop(0, "#aeb9c6"); g.addColorStop(1, "#5c6773");
        c.fillStyle = g; c.fill();
        c.fillStyle = "#010305"; c.fillRect(x + 1.6, 15, 11.8, 7.2);
        round(c, x + 3, 17, 9, 4, 0.8); c.fillStyle = "#2f6fb8"; c.fill(); // blue pull tab
        c.fillStyle = "rgba(255,255,255,0.4)"; c.fillRect(x + 3.6, 17.4, 7.8, 0.5);
        c.fillStyle = "rgba(150,185,230,0.5)"; c.font = `700 3.4px ${SANS}`; c.textAlign = "center";
        c.fillText(`SFP${k + 1}`, x + 7.5, 31); c.textAlign = "left";
      }
    },
    (c) => { // LOGS: a small console screen with buttons
      round(c, 83, 5, 130, 42, 2.6);
      c.fillStyle = "#0b131c"; c.fill();
      c.strokeStyle = "rgba(170,210,255,0.4)"; c.lineWidth = 0.6; c.stroke();
      round(c, 86, 8, 124, 36, 1.6);
      c.fillStyle = "#020a06"; c.fill();
      c.strokeStyle = "rgba(0,0,0,0.9)"; c.lineWidth = 1; c.stroke();
      for (let i = 0; i < 4; i++) { // control buttons
        round(c, 217 + (i % 2) * 5.2, 7 + Math.floor(i / 2) * 5, 4.2, 3.4, 1);
        c.fillStyle = "#34465b"; c.fill();
        c.fillStyle = "rgba(255,255,255,0.25)"; c.fillRect(217 + (i % 2) * 5.2 + 0.5, 7.4 + Math.floor(i / 2) * 5, 3.2, 0.5);
      }
      round(c, 216.6, 30, 9.4, 4, 0.8); c.fillStyle = "#04080d"; c.fill(); // a service port
      c.fillStyle = "#2f6fb8"; c.fillRect(217.6, 31.4, 7.4, 1.2);
      c.fillStyle = "rgba(150,185,230,0.45)"; c.font = `700 3.4px ${SANS}`; c.fillText("CONSOLE", 215.5, 41);
    },
  ];

  function side(c, s) { // the side of a unit: slotted vents and a slide rail
    c.fillStyle = "#141c26"; c.fillRect(0, 0, SW, FH);
    const g = c.createLinearGradient(0, 0, 0, FH);
    g.addColorStop(0, "#26323f"); g.addColorStop(0.5, "#161f2a"); g.addColorStop(1, "#0b1219");
    c.fillStyle = g; c.fillRect(0, 0, SW, FH);
    brushed(c, 0, 0, SW, FH, 0.06);
    c.fillStyle = "rgba(200,230,255,0.35)"; c.fillRect(0, 0, SW, 0.8);
    c.fillStyle = "rgba(0,0,0,0.6)"; c.fillRect(0, FH - 1, SW, 1);
    for (const y of [4, FH - 6]) { // slide rails
      c.fillStyle = "#566373"; c.fillRect(0, y, SW, 2);
      c.fillStyle = "rgba(255,255,255,0.4)"; c.fillRect(0, y, SW, 0.5);
    }
    for (let v = 0; v < 15; v++) { // vent slots
      const x = 26 + v * 8.6;
      round(c, x, 13, 3.6, 26, 1.8);
      c.fillStyle = "#02050a"; c.fill();
      c.fillStyle = "rgba(120,190,255,0.22)"; c.fillRect(x + 0.3, 37.4, 3, 0.7);
    }
    round(c, 8, 16, 11, 20, 1.4); c.fillStyle = "#c8d2de"; c.fill(); // label
    c.fillStyle = "#394553";
    for (let l = 0; l < 4; l++) c.fillRect(9.6, 19 + l * 4, 7.8 - (l % 2) * 2, 1);
    for (const [x, y] of [[SW - 6, 9], [SW - 6, FH - 11], [3.5, 9], [3.5, FH - 11]]) screw(c, x, y, 1.7);
  }

  function rail(c, s) { // a mounting rail with square holes
    const g = c.createLinearGradient(0, 0, RW, 0);
    g.addColorStop(0, "#0e151d"); g.addColorStop(0.5, "#1c2733"); g.addColorStop(1, "#0b1118");
    c.fillStyle = g; c.fillRect(0, 0, RW, RH);
    brushed(c, 0, 0, RW, RH, 0.05);
    c.fillStyle = "rgba(160,205,255,0.3)"; c.fillRect(0, 0, 0.7, RH); c.fillRect(RW - 0.7, 0, 0.7, RH);
    for (let i = 0; i < 72; i++) {
      const y = 3 + i * 4.83;
      c.fillStyle = "#010305"; c.fillRect(RW / 2 - 1.5, y, 3, 2.8);
      c.fillStyle = "rgba(150,195,255,0.22)"; c.fillRect(RW / 2 - 1.5, y + 2.8, 3, 0.4);
      if (i % 3 === 0) { c.fillStyle = "rgba(53,200,255,0.55)"; c.fillRect(1.6, y - 1.4, 3, 0.55); }
    }
  }

  function plate(c, host) { // the name plate on the roof edge
    const g = c.createLinearGradient(0, 0, 0, PH);
    g.addColorStop(0, "#2d3b4a"); g.addColorStop(0.5, "#1b2531"); g.addColorStop(1, "#0d141c");
    c.fillStyle = g; c.fillRect(0, 0, PW, PH);
    brushed(c, 0, 0, PW, PH, 0.06);
    c.fillStyle = "rgba(200,230,255,0.45)"; c.fillRect(0, 0, PW, 0.8);
    c.fillStyle = "rgba(0,0,0,0.6)"; c.fillRect(0, PH - 1, PW, 1);
    c.fillStyle = "#e6f1ff"; c.font = `800 9.4px ${SANS}`; spaced(c, "2.6px");
    c.textBaseline = "middle"; c.fillText("TUXDECK", 14, PH / 2 + 0.4); spaced(c, "0px");
    round(c, 86, 5.4, 1.2, 7.2, 0.6); c.fillStyle = "rgba(53,200,255,0.7)"; c.fill();
    if (host) {
      c.fillStyle = "#8fb0d8"; c.font = `600 6.6px ${MONO}`; c.textAlign = "right";
      c.fillText(ellipsize(c, host, 150), PW - 14, PH / 2 + 0.4); c.textAlign = "left";
    }
    c.textBaseline = "alphabetic";
    for (const x of [4.5, PW - 4.5]) screw(c, x, PH / 2, 1.8);
  }

  // Everything still, painted for a given number of pixels per drawing unit.
  function build(s, host) {
    seed = 11;
    const paint = (w, h, fn) => {
      const canvas = make(w * s, h * s), c = canvas.getContext("2d");
      c.setTransform(s, 0, 0, s, 0, 0);
      c.textBaseline = "alphabetic";
      fn(c);
      return canvas;
    };
    return {
      s,
      faces: ["CPU", "MEMORY", "DISK", "SERVICES", "NETWORK", "LOGS"].map((name, i) =>
        paint(FW, FH, (c) => { frame(c, name); bodies[i](c, s); })),
      side: paint(SW, FH, (c) => side(c, s)),
      rail: paint(RW, RH, (c) => rail(c, s)),
      plate: plate_(s, host, paint),
    };
  }
  const plate_ = (s, host, paint) => paint(PW, PH, (c) => plate(c, host));

  // ---- live parts ---------------------------------------------------------------------------
  function fan(c, cx, cy, r, spin, color, fast) {
    for (let k = 0; k < 7; k++) { // curved blades
      const a = spin + k * 0.8976;
      const px = (angle, radius) => [cx + Math.cos(angle) * radius, cy + Math.sin(angle) * radius];
      c.beginPath();
      c.moveTo(...px(a, 4.4));
      c.quadraticCurveTo(...px(a + 0.62, r * 0.62), ...px(a + 1.02, r * 0.94));
      c.quadraticCurveTo(...px(a + 0.45, r * 0.78), ...px(a + 0.52, 4.4));
      c.closePath();
      c.fillStyle = k % 2 ? "#3b5a80" : "#33506f";
      c.fill();
      c.strokeStyle = "rgba(170,220,255,0.42)"; c.lineWidth = 0.3; c.stroke();
    }
    if (fast) { // a faint disc when the blades spin fast
      c.fillStyle = tint(color, 0.09 + fast * 0.1);
      c.beginPath(); c.arc(cx, cy, r * 0.94, 0, 7); c.fill();
    }
    const g = c.createRadialGradient(cx - 1, cy - 1, 0, cx, cy, 4.6);
    g.addColorStop(0, "#5b7899"); g.addColorStop(1, "#101a26");
    c.fillStyle = g; c.beginPath(); c.arc(cx, cy, 4.5, 0, 7); c.fill();
    c.strokeStyle = tint(color, 0.9); c.lineWidth = 0.6;
    c.beginPath(); c.arc(cx, cy, 2.6, 0, 7); c.stroke();
    c.strokeStyle = "rgba(190,220,255,0.3)"; c.lineWidth = 0.45; // protective grille
    for (const rr of [6.6, 10.4, 14.4]) { c.beginPath(); c.arc(cx, cy, rr, 0, 7); c.stroke(); }
    c.beginPath();
    for (let k = 0; k < 8; k++) {
      c.moveTo(cx + Math.cos(k * 0.7854) * 4.6, cy + Math.sin(k * 0.7854) * 4.6);
      c.lineTo(cx + Math.cos(k * 0.7854) * r, cy + Math.sin(k * 0.7854) * r);
    }
    c.stroke();
  }

  function info(c, u) {
    c.fillStyle = u.color; c.fillRect(14.4, 8, 1.4, 36);
    glow(c, 15, 26, 17, u.color, 0.32);
    let size = 17;
    c.font = `800 ${size}px ${SANS}`;
    while (c.measureText(u.value).width > 55 && size > 8) { size -= 0.5; c.font = `800 ${size}px ${SANS}`; }
    c.fillStyle = "#ffffff"; c.fillText(u.value, 20, 32);
    c.font = `600 5.7px ${SANS}`; c.fillStyle = "#86a0c4";
    c.fillText(ellipsize(c, u.sub || "", 57), 20, 42);
  }

  function lights(c, u, i, t, still) {
    const alarm = u.color === RED && !still && Math.sin(t / 180) < 0;
    led(c, 228.1, 13, 1.9, "#d6ebff", true, 0.7);
    led(c, 228.1, 26, 1.9, u.color === BLUE ? GREEN : u.color, !alarm);
    led(c, 228.1, 39, 1.9, BLUE, still || Math.sin(t / (190 + i * 70) + i * 3) > 0);
  }

  const live = [
    (c, u, t, still, spin) => { // CPU
      const fast = clamp(u.load / 100);
      fan(c, 100.5, 26, 15.4, spin, u.color, fast);
      fan(c, 135.5, 26, 15.4, spin * 0.93 + 0.7, u.color, fast);
      const cores = u.items.length ? u.items : Array(8).fill(u.load);
      const n = Math.min(16, cores.length), pitch = Math.min(5.4, 56 / n), width = pitch - 1.3;
      const x0 = 161 + (58 - pitch * n) / 2;
      for (let k = 0; k < n; k++) {
        const lit = Math.round(clamp(cores[k] / 100) * 9);
        for (let j = 0; j < 9; j++) {
          const on = j < lit;
          c.fillStyle = on ? (j < 6 ? BLUE : j < 8 ? AMBER : RED) : "rgba(75,105,145,0.24)";
          c.fillRect(x0 + k * pitch, 42 - j * 3.45, width, 2.7);
        }
      }
    },
    (c, u, t, still) => { // MEMORY
      const used = clamp(u.load / 100) * 16;
      for (let k = 0; k < 16; k++) {
        const x = 86.2 + k * 8.62, lit = clamp(used - k);
        const pulse = still ? 1 : 0.82 + 0.18 * Math.sin(t / 700 + k * 0.7);
        c.fillStyle = lit > 0 ? tint(u.color, (0.3 + 0.7 * lit) * pulse) : "#10202f";
        round(c, x + 0.5, 8.6, 6.2, 3, 1); c.fill();
        if (lit > 0) { c.fillStyle = tint(u.color, 0.1 * lit); c.fillRect(x + 1, 12.6, 5.2, 30); } // a gentle wash down the module
      }
    },
    (c, u, t, still) => { // DISK
      const filled = clamp(u.load / 100) * 8;
      for (let k = 0; k < 8; k++) {
        const x = 85.5 + k * 17.6, part = clamp(filled - k);
        for (let v = 0; v < 3; v++) {
          c.fillStyle = part > 0 ? tint(u.color, 0.3 + 0.62 * part) : "#09111a";
          c.fillRect(x + 3, 12 + v * 5, 9.6, 2.2);
        }
        c.fillStyle = u.color; c.fillRect(x + 3, 33.3, 9.6 * part, 1.5); // capacity bar
        led(c, x + 3.2, 9.4, 1.1, GREEN, part > 0 && (still || Math.sin(t / 170 + k * 5) > 0));
        led(c, x + 6.8, 9.4, 1.1, AMBER, u.load >= 95 && k === 7 && (still || Math.sin(t / 250) > 0));
      }
    },
    (c, u, t, still) => { // SERVICES
      const scan = still ? -99 : (t / 80) % 90;
      for (let i = 0; i < 64; i++) {
        const state = u.cells[i];
        if (!state) continue;
        const x = 85.5 + (i % 16) * 8.65, y = 8.5 + Math.floor(i / 16) * 9.1;
        const color = state === 3 ? RED : state === 2 ? u.color : "#60738f";
        let alpha = state === 1 ? 0.8 : 0.9;
        if (state === 3 && !still) alpha = 0.6 + 0.4 * Math.sin(t / 260);
        const near = Math.max(0, 1 - Math.abs(i - scan) / 5);
        c.fillStyle = tint(color, Math.min(1, alpha));
        round(c, x, y, 6.4, 6.4, 1.3); c.fill();
        c.fillStyle = `rgba(255,255,255,${0.22 + near * 0.55})`;
        c.fillRect(x + 0.9, y + 0.7, 4.6, 0.9);
        if (state === 3) glow(c, x + 3.2, y + 3.2, 8, RED, 0.7 * alpha);
        else if (near > 0.3) glow(c, x + 3.2, y + 3.2, 6, color, near * 0.5);
      }
    },
    (c, u, t, still) => { // NETWORK
      const act = clamp(u.act);
      for (let k = 0; k < 6; k++) {
        const x = 88 + k * 16.6, port = u.items[k];
        led(c, x + 3, 8.8, 0.95, GREEN, !!port);
        const blink = port && (still || Math.sin(t / (80 + k * 37) + k * 9) > 0.55 - act * 1.5);
        led(c, x + 10, 8.8, 0.95, AMBER, !!blink);
        c.fillStyle = port ? "#c3d8f2" : "#34465d"; c.font = `600 5.2px ${SANS}`; c.textAlign = "center";
        c.fillText(port ? String(port) : "-", x + 6.5, 37.5); c.textAlign = "left";
      }
      for (let k = 0; k < 2; k++) {
        const x = 189.5 + k * 18, on = k === 0 && u.items.length > 0;
        led(c, x + 7.5, 10, 0.95, BLUE, on && (still || Math.sin(t / 200 + k) > -0.3));
      }
      const bars = Math.round(act * 8); // a small traffic meter under the fibre cages
      for (let j = 0; j < 8; j++) {
        c.fillStyle = j < bars ? (j < 6 ? GREEN : AMBER) : "rgba(75,105,145,0.25)";
        c.fillRect(190 + j * 4.7, 41, 3.5, 2.8);
      }
    },
    (c, u, t, still) => { // LOGS
      const lines = u.items.length ? u.items.slice(-5) : ["all quiet", "no warnings or errors"];
      c.font = `500 5.5px ${MONO}`;
      lines.forEach((words, i) => {
        const bad = /error|fail|denied|critical/i.test(words), warn = /warn/i.test(words);
        const color = !u.items.length ? GREEN : bad ? "#ff8b96" : warn ? "#ffd08a" : "#9fe6b8";
        c.fillStyle = color;
        c.fillText(`${u.items.length ? (bad ? "!" : warn ? "~" : ">") : ">"} ${ellipsize(c, words, 112)}`, 89, 14.6 + i * 6.7);
      });
      if (still || Math.sin(t / 380) > 0) { // a blinking cursor
        c.fillStyle = "#9fe6b8"; c.fillRect(89, 14.6 + lines.length * 6.7 - 4.4, 2.6, 4.6);
      }
      c.fillStyle = "rgba(0,0,0,0.2)"; // scan lines
      for (let y = 8; y < 44; y += 1.5) c.fillRect(86, y, 124, 0.5);
      glow(c, 148, 26, 66, "#4ee6a8", 0.07);
    },
  ];

  function paint(i, c, u, t, still, spin) {
    info(c, u);
    live[i](c, u, t, still, spin);
    lights(c, u, i, t, still);
  }

  return { FW, FH, SW, PW, PH, RW, RH, colors: { BLUE, GREEN, RED, AMBER }, build, paint, tint, glow, sprite, make, round, clamp };
})();
