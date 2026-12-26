// A small QR code maker (byte mode, error correction level M, versions 1 to 10: up to 213 characters),
// so the two-factor setup can show a code to scan without loading anything from another site.
const QR = (() => {
  // [errorCodewordsPerBlock, blocksInGroup1, dataPerBlockGroup1, blocksInGroup2, dataPerBlockGroup2] for level M
  const BLOCKS = [null, [10, 1, 16, 0, 0], [16, 1, 28, 0, 0], [26, 1, 44, 0, 0], [18, 2, 32, 0, 0], [24, 2, 43, 0, 0],
    [16, 4, 27, 0, 0], [18, 4, 31, 0, 0], [22, 2, 38, 2, 39], [22, 3, 36, 2, 37], [26, 4, 43, 1, 44]];
  const ALIGN = [null, [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];

  const EXP = new Array(512), LOG = new Array(256);
  for (let i = 0, x = 1; i < 255; i++) { EXP[i] = x; LOG[x] = i; x <<= 1; if (x & 256) x ^= 0x11d; }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
  const mul = (a, b) => (a && b ? EXP[LOG[a] + LOG[b]] : 0);

  function reedSolomon(data, count) {
    let generator = [1];
    for (let i = 0; i < count; i++) {
      const next = new Array(generator.length + 1).fill(0);
      generator.forEach((c, j) => { next[j] ^= c; next[j + 1] ^= mul(c, EXP[i]); });
      generator = next;
    }
    const rest = new Array(count).fill(0);
    for (const byte of data) {
      const factor = byte ^ rest.shift();
      rest.push(0);
      generator.slice(1).forEach((c, j) => { rest[j] ^= mul(c, factor); });
    }
    return rest;
  }

  function bch(value, generator, bits) {
    let result = value << bits;
    const top = (n) => 31 - Math.clz32(n);
    while (result && top(result) >= top(generator)) result ^= generator << (top(result) - top(generator));
    return (value << bits) | result;
  }

  function codewords(text, version) {
    const bytes = Array.from(new TextEncoder().encode(text));
    const [ec, n1, d1, n2, d2] = BLOCKS[version];
    const capacity = n1 * d1 + n2 * d2;
    const bits = [];
    const push = (value, length) => { for (let i = length - 1; i >= 0; i--) bits.push((value >> i) & 1); };
    push(4, 4);
    push(bytes.length, version < 10 ? 8 : 16);
    bytes.forEach((b) => push(b, 8));
    push(0, Math.min(4, capacity * 8 - bits.length));
    while (bits.length % 8) bits.push(0);
    const data = [];
    for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(""), 2));
    for (let pad = 0xec; data.length < capacity; pad ^= 0xec ^ 0x11) data.push(pad);
    const blocks = [];
    let at = 0;
    for (let i = 0; i < n1 + n2; i++) {
      const size = i < n1 ? d1 : d2;
      const chunk = data.slice(at, at + size);
      at += size;
      blocks.push({ data: chunk, ec: reedSolomon(chunk, ec) });
    }
    const out = [];
    for (let i = 0; i < Math.max(d1, d2); i++) blocks.forEach((b) => { if (i < b.data.length) out.push(b.data[i]); });
    for (let i = 0; i < ec; i++) blocks.forEach((b) => out.push(b.ec[i]));
    return out;
  }

  function make(text) {
    const length = new TextEncoder().encode(text).length;
    let version = 1;
    while (version <= 10 && BLOCKS[version][1] * BLOCKS[version][2] + BLOCKS[version][3] * BLOCKS[version][4] < length + (version < 10 ? 2 : 3)) version++;
    if (version > 10) throw new Error("Text is too long for this QR code maker");
    const size = 17 + 4 * version;
    const cells = Array.from({ length: size }, () => new Array(size).fill(null)); // null = free for data
    const set = (r, c, v) => { if (r >= 0 && c >= 0 && r < size && c < size) cells[r][c] = v; };

    const finder = (r, c) => {
      for (let i = -1; i <= 7; i++) for (let j = -1; j <= 7; j++) {
        const on = i >= 0 && i <= 6 && j >= 0 && j <= 6 && (i === 0 || i === 6 || j === 0 || j === 6 || (i >= 2 && i <= 4 && j >= 2 && j <= 4));
        set(r + i, c + j, on);
      }
    };
    finder(0, 0); finder(0, size - 7); finder(size - 7, 0);
    const centers = ALIGN[version];
    for (const r of centers) for (const c of centers) {
      if (cells[r][c] !== null) continue; // overlaps a finder
      for (let i = -2; i <= 2; i++) for (let j = -2; j <= 2; j++) set(r + i, c + j, Math.max(Math.abs(i), Math.abs(j)) !== 1);
    }
    for (let i = 8; i < size - 8; i++) { // timing lines, drawn after the alignment patterns so those are not skipped
      if (cells[6][i] === null) set(6, i, i % 2 === 0);
      if (cells[i][6] === null) set(i, 6, i % 2 === 0);
    }
    set(size - 8, 8, true); // the always-dark module
    const reserved = cells.map((row) => row.map((v) => v !== null));
    for (let i = 0; i < 9; i++) { reserved[8][i] = reserved[i][8] = true; }
    for (let i = 0; i < 8; i++) { reserved[8][size - 1 - i] = true; reserved[size - 1 - i][8] = true; }
    if (version >= 7) for (let i = 0; i < 6; i++) for (let j = 0; j < 3; j++) { reserved[i][size - 11 + j] = true; reserved[size - 11 + j][i] = true; }

    // data bits in the zigzag order
    const stream = [];
    codewords(text, version).forEach((byte) => { for (let i = 7; i >= 0; i--) stream.push((byte >> i) & 1); });
    const order = [];
    for (let right = size - 1, up = true; right > 0; right -= 2, up = !up) {
      if (right === 6) right--;
      for (let n = 0; n < size; n++) {
        const r = up ? size - 1 - n : n;
        for (const c of [right, right - 1]) if (!reserved[r][c]) order.push([r, c]);
      }
    }
    const masks = [(r, c) => (r + c) % 2 === 0, (r) => r % 2 === 0, (r, c) => c % 3 === 0, (r, c) => (r + c) % 3 === 0,
      (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0, (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
      (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0, (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0];

    function build(mask) {
      const grid = cells.map((row) => row.slice());
      order.forEach(([r, c], i) => { grid[r][c] = (stream[i] === 1) !== masks[mask](r, c); }); // spare cells stay light
      const format = bch(mask, 0x537, 10) ^ 0x5412; // level M is 00, then the mask number
      for (let i = 0; i < 15; i++) {
        const bit = ((format >> i) & 1) === 1;
        const a = i < 6 ? [i, 8] : i < 8 ? [i + 1, 8] : [8, i === 8 ? 7 : 14 - i], b = i < 8 ? [8, size - 1 - i] : [size - 15 + i, 8];
        grid[a[0]][a[1]] = bit;
        grid[b[0]][b[1]] = bit;
      }
      if (version >= 7) {
        const info = bch(version, 0x1f25, 12);
        for (let i = 0; i < 18; i++) {
          const bit = ((info >> i) & 1) === 1, a = Math.floor(i / 3), b = (i % 3) + size - 11;
          grid[a][b] = bit; grid[b][a] = bit;
        }
      }
      return grid.map((row) => row.map((v) => v === true));
    }

    function penalty(g) {
      let score = 0;
      const lines = [];
      for (let i = 0; i < size; i++) { lines.push(g[i]); lines.push(g.map((row) => row[i])); }
      for (const line of lines) {
        let run = 1;
        for (let i = 1; i <= size; i++) {
          if (i < size && line[i] === line[i - 1]) run++;
          else { if (run >= 5) score += run - 2; run = 1; }
        }
        const text = line.map((v) => (v ? 1 : 0)).join("");
        for (const pattern of ["10111010000", "00001011101"]) {
          for (let i = text.indexOf(pattern); i >= 0; i = text.indexOf(pattern, i + 1)) score += 40;
        }
      }
      for (let r = 0; r < size - 1; r++) for (let c = 0; c < size - 1; c++) {
        if (g[r][c] === g[r][c + 1] && g[r][c] === g[r + 1][c] && g[r][c] === g[r + 1][c + 1]) score += 3;
      }
      const dark = g.flat().filter(Boolean).length;
      return score + Math.floor(Math.abs(dark * 100 / (size * size) - 50) / 5) * 10;
    }

    let best = null, bestScore = Infinity;
    for (let mask = 0; mask < 8; mask++) {
      const grid = build(mask), score = penalty(grid);
      if (score < bestScore) { best = grid; bestScore = score; }
    }
    return best;
  }

  // Draw on a canvas with a white quiet zone, always black on white so every phone camera can read it.
  function draw(canvas, text, pixels = 220) {
    const grid = make(text), quiet = 4, modules = grid.length + quiet * 2;
    const scale = Math.max(1, Math.floor(pixels / modules));
    canvas.width = canvas.height = modules * scale;
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = "#000";
    grid.forEach((row, r) => row.forEach((on, c) => { if (on) context.fillRect((c + quiet) * scale, (r + quiet) * scale, scale, scale); }));
  }
  return { make, draw };
})();
if (typeof module !== "undefined") module.exports = QR;
