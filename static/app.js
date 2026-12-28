const $ = (id) => document.getElementById(id);
const BLUE = "#35c8ff", VIOLET = "#a98bff", GREEN = "#4ee6a8", AMBER = "#ffb84d", RED = "#ff5d6c";
const level = (v) => (v >= 90 ? RED : v >= 75 ? AMBER : BLUE);
const USUAL = { 22: "SSH", 25: "SMTP", 53: "DNS", 67: "DHCP server", 68: "DHCP client", 80: "HTTP",
  123: "NTP", 323: "Chrony (time)", 443: "HTTPS", 3306: "MySQL", 5432: "PostgreSQL", 6010: "SSH X11 forwarding",
  6379: "Redis", 8080: "HTTP alternate", 8443: "HTTPS alternate", 9090: "Cockpit / Prometheus",
  9443: "TuxDeck", 27017: "MongoDB" };

let socket, data = {}, services = [], ports = null, security = null, logs = [], serviceState = "";
let tools = null, toolState = "", toolCat = "", toolOpen = "";
let secDays = 1, ssh24 = null; // ssh24 keeps the last 24 hour reading for the Overview page
const PERIOD = { 1: "24 hours", 7: "7 days", 30: "30 days" };
const ORDER = { fail: 0, warn: 1, info: 2, pass: 3 };
const CHECK_LABEL = { fail: "Fix", warn: "Review", info: "Info", pass: "OK" };
const CHECK_KIND = { fail: "failed", warn: "warn", info: "inactive", pass: "running" };
const TITLES = { overview: "Overview", services: "Services", security: "Security", tools: "Tools and services",
  ports: "Ports", history: "History", updates: "Updates", docker: "Docker", files: "Files", procs: "Processes", alerts: "Alerts", disk: "Disk", firewall: "Firewall", servers: "Servers", schedule: "Schedule", users: "Users", logs: "Warnings and errors", terminal: "Terminal" };
const history = { cpu: [], ram: [], disk: [], in: [], out: [], load: [] };
const percent = (v) => `${Math.round(v)}%`;
const rate = (v) => `${bytes(v)}/s`;
const QUIET = 1024; // network charts never zoom in closer than 1 KB/s, so a few bytes do not look like spikes

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

// A brand logo on a light round tile. Without a logo it returns null, or a plain placeholder tile when
// `placeholder` is set so list rows stay lined up. The files are bundled with TuxDeck (static/icons),
// so nothing is fetched from another site.
function logo(toolId, placeholder = false) {
  const file = typeof TOOL_ICON === "undefined" ? "" : TOOL_ICON[toolId];
  if (!file && !placeholder) return null;
  const tile = element("span", undefined, file ? "tool-logo" : "tool-logo plain");
  const img = document.createElement("img");
  img.src = file ? `/static/icons/${file}.svg` : "/static/generic-app.svg";
  img.alt = "";
  img.width = img.height = 24;
  img.decoding = "async";
  tile.append(img);
  return tile;
}

// rows: arrays of strings or DOM nodes.
function fillTable(id, rows, empty) {
  const list = rows.length ? rows : [[element("span", empty, "muted")]];
  $(id).replaceChildren(...list.map((cells) => {
    const row = element("tr");
    for (const value of cells) {
      const cell = element("td");
      cell.append(value instanceof Node ? value : String(value));
      row.append(cell);
    }
    return row;
  }));
}

const badge = (text, kind) => element("span", text, `badge ${kind}`);
const set = (id, text) => { $(id).textContent = text; };

function bytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${units[i]}`;
}

const when = (seconds) => new Date(seconds * 1000).toLocaleString();
const kindOf = (s) => (s.active === "failed" ? "failed" : s.state === "running" ? "running"
  : s.active === "active" ? "exited" : "inactive");

function showServices() {
  const wanted = $("filter").value.toLowerCase();
  const count = { running: 0, exited: 0, inactive: 0, failed: 0 };
  services.forEach((s) => { count[kindOf(s)]++; });
  for (const key of Object.keys(count)) set(`t-${key}`, count[key]);
  for (const key of Object.keys(count)) set(`n-${key}`, count[key]);
  set("t-total", services.length);
  set("n-active", count.running + count.exited);
  set("badge-services", count.failed || "");

  const total = services.length || 1;
  [...$("ribbon").children].forEach((seg, i) => {
    const value = [count.running, count.exited, count.inactive, count.failed][i];
    seg.style.flexGrow = value;
    seg.hidden = !value;
    seg.title = `${[ "Running", "Completed", "Inactive", "Failed" ][i]}: ${value}`;
  });
  const a = 100 * count.running / total, b = a + 100 * count.exited / total, c = b + 100 * count.inactive / total;
  $("donut").style.background = `conic-gradient(${GREEN} ${a}%, ${BLUE} 0 ${b}%, #3a4d6b 0 ${c}%, ${RED} 0)`;

  const shown = services.filter((s) => (!serviceState || kindOf(s) === serviceState)
    && `${s.name} ${s.description || ""}`.toLowerCase().includes(wanted));
  const label = { running: "Running", exited: "Completed", inactive: "Inactive", failed: "Failed" };
  fillTable("services", shown.map((s) => {
    const unit = s.name.replace(/\.service$/, "");
    const name = element("b", unit, "svc");
    const mark = logo(typeof UNIT_TOOL === "undefined" ? "" : UNIT_TOOL[unit.split("@")[0]], true);
    name.prepend(element("i", "", `led ${kindOf(s)}`), mark);
    return [name, s.description || "", badge(label[kindOf(s)], kindOf(s)), serviceButtons(s)];
  }), "No matching services");
}

const TOOL_KIND = { running: "running", failed: "failed", stopped: "inactive", installed: "exited" };
const TOOL_LABEL = { running: "Running", failed: "Failed", stopped: "Stopped", installed: "Installed" };
const detail = (label, value) => (value === undefined || value === null || value === "" ? null
  : [element("b", label), value]);

function showTools() {
  const list = tools ? tools.tools : [];
  const count = (status) => list.filter((t) => t.status === status).length;
  const portCount = new Set(list.flatMap((t) => t.ports.map((p) => p.port))).size;
  set("tl-total", tools ? list.length : "-");
  set("tl-running", tools ? count("running") : "-");
  set("tl-stopped", tools ? count("stopped") + count("failed") : "-");
  set("tl-ports", tools ? portCount : "-");
  set("badge-tools", tools && count("failed") ? count("failed") : "");
  $("tool-wait").hidden = !!tools;

  const categories = [...new Set(list.map((t) => t.category))];
  if (toolCat && !categories.includes(toolCat)) toolCat = "";
  const chipKey = categories.join("|");
  if ($("tool-cats").dataset.key !== chipKey) { // only rebuilt when the list changes, so keyboard focus stays put
    $("tool-cats").dataset.key = chipKey;
    $("tool-cats").replaceChildren(...["", ...categories].map((name) => {
      const chip = element("button", name || "Every type");
      chip.type = "button";
      chip.dataset.cat = name;
      chip.addEventListener("click", () => { toolCat = name; showTools(); });
      return chip;
    }));
  }
  $("tool-cats").querySelectorAll("button").forEach((chip) => chip.classList.toggle("on", chip.dataset.cat === toolCat));

  const text = $("tool-filter").value.trim().toLowerCase();
  const shown = list.filter((t) => (!toolState || t.status === toolState) && (!toolCat || t.category === toolCat)
    && (!text || `${t.name} ${t.description} ${t.category} ${t.package ? t.package.name : ""} ${t.snap || ""}`.toLowerCase().includes(text)));
  const focusedTool = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.tool : "";
  $("tool-grid").replaceChildren(...shown.map((t) => {
    const card = element("button", undefined, `tool-card ${t.status}${t.id === toolOpen ? " open" : ""}`);
    card.type = "button";
    card.dataset.tool = t.id;
    card.setAttribute("aria-pressed", t.id === toolOpen);
    const head = element("span", undefined, "tool-head");
    head.append(logo(t.id) || element("span", (t.name.match(/[A-Za-z0-9]/) || ["?"])[0].toUpperCase(), "avatar"), element("b", t.name), badge(TOOL_LABEL[t.status], TOOL_KIND[t.status]));
    card.append(head, element("small", t.version ? `Version ${t.version}` : "Version unknown", "tool-version"),
      element("span", t.description, "tool-about"));
    const pills = element("span", undefined, "pills");
    for (const p of t.ports) pills.append(element("i", `${p.port}/${p.protocol.toLowerCase()}`, p.scope === "network" ? "pill open" : "pill"));
    if (!t.ports.length) pills.append(element("i", t.status === "running" ? "no usual port found" : "no ports", "pill none"));
    card.append(pills);
    card.addEventListener("click", () => {
      toolOpen = toolOpen === t.id ? "" : t.id;
      showTools();
      if (toolOpen) $("tool-detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    return card;
  }));
  if (focusedTool) { // the grid is rebuilt on every scan; give keyboard focus back
    const again = [...$("tool-grid").children].find((card) => card.dataset && card.dataset.tool === focusedTool);
    if (again) again.focus({ preventScroll: true });
  }
  if (tools && !shown.length) $("tool-grid").append(element("p", list.length ? "No tools match." : "No known tools were found on this server.", "muted"));

  showToolDetail(list.find((t) => t.id === toolOpen));
  const rows = tools ? tools.added : [];
  fillTable("added", rows.map((a) => {
    const name = element("b", a.name, "svc");
    name.prepend(logo(typeof PKG_TOOL === "undefined" ? "" : PKG_TOOL[a.name], true));
    return [name, a.version || "-", a.source, a.date || "-", a.by || "-",
      element("code", a.command || "-")];
  }), tools ? "Nothing was added by hand that TuxDeck can see" : "Scanning...");
  set("tool-notes", tools && tools.notes.length ? tools.notes.join(" ") : "");
}

function showToolDetail(tool) {
  const box = $("tool-detail");
  box.hidden = !tool;
  if (!tool) return;
  const table = element("table", undefined, "kv");
  const add = (pair) => {
    if (!pair) return;
    const row = element("tr");
    const key = element("th", pair[0].textContent);
    const cell = element("td");
    cell.append(pair[1] instanceof Node ? pair[1] : String(pair[1]));
    row.append(key, cell);
    table.append(row);
  };
  add(detail("Status", badge(TOOL_LABEL[tool.status], TOOL_KIND[tool.status])));
  add(detail("Type", tool.category));
  add(detail("Version", tool.version));
  add(detail("Installed as", tool.package ? `${tools && tools.manager === "apt" ? "apt package" : tools && tools.manager ? "rpm package" : "package"} ${tool.package.name}${tool.package.version ? ` ${tool.package.version}` : ""}`
    : tool.snap ? `snap ${tool.snap}` : null));
  add(detail("Program", tool.path));
  add(detail("Starts at boot", tool.enabled ? (tool.enabled === "enabled" ? "Yes" : tool.enabled) : null));
  for (const u of tool.units) {
    const bits = [`${u.active}${u.sub ? ` (${u.sub})` : ""}`];
    if (u.since) bits.push(`since ${u.since}`);
    if (u.pid) bits.push(`pid ${u.pid}`);
    if (u.memory_mb !== null && u.memory_mb !== undefined) bits.push(`${u.memory_mb} MB memory`);
    if (u.restarts) bits.push(`restarted ${u.restarts}x`);
    add(detail(`Service ${u.name}`, bits.join(" · ")));
  }
  const ports = element("span");
  for (const p of tool.ports) {
    ports.append(element("i", `${p.port}/${p.protocol.toLowerCase()} ${p.scope === "network" ? "network" : "this server only"}`,
      p.scope === "network" ? "pill open" : "pill"), " ");
  }
  add(tool.ports.length ? detail("Listening ports", ports) : null);
  add(detail("How TuxDeck knows", tool.evidence.join("; ")));

  const heading = element("h2");
  const mark = logo(tool.id);
  heading.append(...(mark ? [mark] : []), tool.name);
  const parts = [heading, element("p", tool.description, "muted"), table];
  if (tool.ports.length) {
    parts.push(element("p", "Ports are matched by the tool's usual port numbers while it is running, so another program on the same port would look the same.", "muted"));
  }
  if (tool.containers) {
    const body = element("tbody");
    for (const c of tool.containers) {
      const row = element("tr");
      for (const value of [c.name, c.image, c.status, c.ports || "-"]) row.append(element("td", value));
      body.append(row);
    }
    const head = element("thead");
    const headRow = element("tr");
    for (const name of ["Container", "Image", "Status", "Ports"]) headRow.append(element("th", name));
    head.append(headRow);
    const containers = element("table");
    containers.append(head, body);
    parts.push(element("h3", `Containers (${tool.containers.length})`));
    parts.push(tool.containers.length ? element("div", undefined, "scroll") : element("p", "No containers.", "muted"));
    if (tool.containers.length) parts[parts.length - 1].append(containers);
  }
  if (tool.note) parts.push(element("p", tool.note, "muted"));
  box.replaceChildren(...parts);
}

function showPorts() {
  const list = ports || [];
  const network = list.filter((p) => p.scope === "network");
  set("p-total", ports ? list.length : "-");
  set("p-network", ports ? network.length : "-");
  set("p-local", ports ? list.length - network.length : "-");
  const tcp = list.filter((p) => p.protocol === "tcp").length;
  set("p-split", ports ? `${tcp} / ${list.length - tcp}` : "-");
  set("o-ports", ports ? network.length : "-");

  $("port-map").replaceChildren(...list.map((p) => {
    const tile = element("div", undefined, p.scope === "network" ? "jack open" : "jack");
    tile.append(element("b", p.port), element("span", USUAL[p.port] || "Unknown"),
      element("small", p.protocol.toUpperCase()));
    return tile;
  }));
  fillTable("ports", list.map((p) => [element("b", p.port), p.protocol.toUpperCase(), USUAL[p.port] || "-",
    p.addresses.join(", "), p.scope === "network" ? badge("Network", "exited") : badge("This server only", "inactive")]),
    ports ? "Nothing is listening" : "Port information is not available");
  checkPort();
}

function checkPort() {
  const text = $("port").value;
  const number = Number(text);
  let result = "";
  if (ports === null) {
    result = "Port information is not available.";
  } else if (text && (!Number.isInteger(number) || number < 1 || number > 65535)) {
    result = "Enter a port from 1 to 65535.";
  } else if (text) {
    const used = ports.filter((p) => p.port === number).map((p) => p.protocol.toUpperCase());
    result = used.length
      ? `Port ${number} is in use (${used.join(" and ")}).`
      : `Port ${number} is available: nothing is listening on it.`;
    if (!used.length && number < 1024) result += " Ports below 1024 usually need admin rights.";
  }
  set("port-result", result);
}

function hourly() {
  const ssh = security && security.ssh;
  if (!ssh || !ssh.bucket_seconds) { Viz.bars($("hours"), new Array(24).fill(0), RED); return; }
  const size = ssh.bucket_seconds, count = Math.round(((security.range_days || 1) * 86400) / size);
  const now = Math.floor(Date.now() / 1000 / size);
  const found = new Map((ssh.buckets || []).map(([start, n]) => [start / size, n]));
  Viz.bars($("hours"), Array.from({ length: count }, (_, i) => found.get(now - (count - 1) + i) || 0), RED,
    `${PERIOD[security.range_days || 1]} ago`);
}

function showChecks(checks) {
  const sorted = [...checks].sort((a, b) => (ORDER[a.status] ?? 4) - (ORDER[b.status] ?? 4));
  const count = (status) => checks.filter((c) => c.status === status).length;
  set("checks-summary", checks.length
    ? `${count("fail")} need action, ${count("warn")} to review, ${count("pass")} passed` : "Checking...");
  $("checks").replaceChildren(...sorted.map((c) => {
    const row = element("li");
    row.append(badge(CHECK_LABEL[c.status] || "Info", CHECK_KIND[c.status] || "inactive"),
      element("b", c.title), element("span", c.detail, "muted"));
    return row;
  }));
}

// Group the source addresses by country for the globe and its list.
function byCountry(ssh) {
  const found = new Map();
  let unlocated = 0;
  for (const s of ssh.sources) {
    const place = s.cc && GEO.countries[s.cc];
    if (!place) { unlocated += s.attempts; continue; }
    const row = found.get(s.cc) || { cc: s.cc, name: place[2], lat: place[0], lon: place[1], count: 0, addresses: 0 };
    row.count += s.attempts;
    row.addresses += 1;
    found.set(s.cc, row);
  }
  return { list: [...found.values()].sort((a, b) => b.count - a.count), unlocated };
}

function showCountries(ssh) {
  const { list, unlocated } = ssh ? byCountry(ssh) : { list: [], unlocated: 0 };
  Globe.set(list);
  const top = list[0] ? list[0].count : 1;
  const rows = list.slice(0, 8).map((p) => {
    const row = element("li");
    const bar = element("i");
    bar.style.width = `${Math.max(4, Math.round((100 * p.count) / top))}%`;
    row.append(element("b", p.name), element("span", `${p.count} ${p.count === 1 ? "attempt" : "attempts"}, ${p.addresses} ${p.addresses === 1 ? "address" : "addresses"}`, "muted"), bar);
    return row;
  });
  if (unlocated) rows.push(element("li", `${unlocated} ${unlocated === 1 ? "attempt" : "attempts"} from addresses with no country (private, IPv6 or unknown)`, "muted"));
  $("countries").replaceChildren(...rows);
  set("globe-note", ssh && !list.length && !unlocated ? "No failed attempts in this period." : ssh ? "" : "SSH logs are not available to this user.");
}

function showSecurity() {
  const ssh = security.ssh, days = security.range_days || 1;
  if (days === 1) ssh24 = ssh;
  const checks = security.checks || [];
  showChecks(checks);
  const failing = checks.filter((c) => c.status === "fail").length;
  set("badge-security", ((ssh24 && ssh24.brute_count) || 0) + failing || "");
  if (days === 1) {
    for (const [id, value] of [["o-failed", ssh && ssh.failed], ["o-success", ssh && ssh.success_count],
      ["o-sessions", security.sessions.length]]) set(id, ssh || id.endsWith("sessions") ? value : "-");
    $("o-failed").className = ssh && ssh.brute_count ? "bad" : "";
  }
  const loading = days !== secDays;
  for (const id of ["export-sources", "export-logins", "export-json", "export-html"]) $(id).disabled = loading || !ssh;
  if (loading) {
    for (const id of ["s-failed", "s-sources", "s-success"]) set(id, "...");
    set("sec-period", "");
    set("s-note", `Loading the last ${PERIOD[secDays]} of logs. Long periods can take a few seconds.`);
    return;
  }
  set("sec-period", `Last ${PERIOD[days]}`);
  set("s-failed", ssh ? ssh.failed : "-");
  set("s-sources", ssh ? ssh.source_count : "-");
  set("s-success", ssh ? ssh.success_count : "-");
  set("s-sessions", security.sessions.length);
  $("s-failed").className = ssh && ssh.brute_count ? "bad" : "";
  set("s-note", !ssh ? "This user cannot read SSH logs. Add it to the systemd-journal group, then log in again."
    : ssh.truncated ? "This period has a very large log. Only the newest entries were read, so the counts may be lower than the real totals." : "");
  fillTable("s-attackers", (ssh ? ssh.sources : []).map((s) => [element("b", s.ip),
    (s.cc && GEO.countries[s.cc] && GEO.countries[s.cc][2]) || "-", s.attempts, s.users.join(", "),
    when(s.last), techniqueChips(s.techniques), blockCell(s.ip)]),
    ssh ? `No failed attempts in the last ${PERIOD[days]}` : "Not available");
  showAttack(ssh);
  showBlocked();
  fillTable("s-logins", (ssh ? ssh.successes : []).map((s) => [when(s.time), s.user, s.ip, s.method]),
    ssh ? `No logins in the last ${PERIOD[days]}` : "Not available");
  fillTable("s-who", security.sessions.map((s) => [s.user, s.from, s.tty]), "No open sessions");
  showCountries(ssh);
  hourly();
}

// ---- ATT&CK labels and the one-click block, which goes through the admin helper on the server.
let admin = { can: false, backend: "", bans: [], error: "" };
function sendAdmin(message) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}
function techniqueChips(ids) {
  if (!ids || !ids.length) return badge("Low", "inactive");
  const box = element("span", undefined, "pills");
  for (const id of ids) {
    const info = ATTACK[id];
    const chip = element("a", id, "badge failed");
    chip.href = info ? info.url : "https://attack.mitre.org/";
    chip.target = "_blank"; chip.rel = "noopener noreferrer";
    chip.title = info ? `${info.name} (${info.tactic})` : id;
    box.append(chip);
  }
  return box;
}
function isBlocked(ip) { return admin.bans.some((b) => b.ip === ip); }
function blockCell(ip) {
  if (isBlocked(ip)) return badge("Blocked", "ok");
  if (!admin.can) return "";
  const button = element("button", "Block", "small danger");
  button.type = "button";
  button.addEventListener("click", () => openBan(ip));
  return button;
}
function showAttack(ssh) {
  const seen = ssh ? (ssh.attack || []) : [];
  const cards = seen.map((a) => {
    const info = ATTACK[a.id] || { name: a.id, tactic: "", url: "https://attack.mitre.org/", what: "", fix: [], mitigations: [] };
    const card = element("div", undefined, "attack-card");
    const head = element("h3");
    const link = element("a", `${a.id} ${info.name}`);
    link.href = info.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    head.append(link, element("span", ` ${info.tactic}`, "muted"));
    card.append(head,
      element("p", `${a.sources} ${a.sources === 1 ? "address" : "addresses"}, ${a.attempts} failed ${a.attempts === 1 ? "attempt" : "attempts"}. ${info.what}`),
      element("b", "What to do", "muted"));
    const list = element("ul");
    for (const line of info.fix) list.append(element("li", line));
    card.append(list);
    if (info.mitigations.length) card.append(element("p", `ATT&CK mitigations: ${info.mitigations.join(", ")}`, "muted fine"));
    return card;
  });
  $("attack-list").replaceChildren(...(cards.length ? cards
    : [element("p", ssh ? "No techniques matched in this period." : "Not available", "muted")]));
}
function showBlocked() {
  const note = $("blocked-note"), wrap = $("blocked-wrap");
  $("blocked-via").textContent = admin.can && admin.backend ? `via ${admin.backend}` : "";
  if (!admin.can) {
    note.textContent = admin.error || "Blocking is off for this account. It needs a member of the sudo or admin group.";
    wrap.hidden = true;
    return;
  }
  note.textContent = admin.bans.length ? "" : "No addresses are blocked.";
  wrap.hidden = !admin.bans.length;
  fillTable("blocked", admin.bans.map((b) => {
    const button = element("button", "Unblock", "small");
    button.type = "button";
    button.addEventListener("click", () => { button.disabled = true; sendAdmin({ admin: "unban", ip: b.ip }); });
    return [element("b", b.ip), b.by || "-", b.since ? when(b.since) : "-", button];
  }), "");
}
// ---- Start, stop and restart a service (through the admin helper; some services are protected there).
const PROTECTED_UI = /^(tuxdeck|ssh|sshd|dbus|systemd-|user@|getty|serial-getty|networking|network|NetworkManager|polkit|rsyslog|cloud-init)/;
function serviceButtons(s) {
  const box = element("span", undefined, "row-actions");
  const unit = s.name.replace(/\.service$/, "");
  if (!admin.can || !s.name.endsWith(".service") || PROTECTED_UI.test(unit)) return box;
  const running = kindOf(s) === "running";
  for (const action of running ? ["restart", "stop"] : ["start"]) {
    const button = element("button", action[0].toUpperCase() + action.slice(1), `small${action === "stop" ? " danger" : ""}`);
    button.type = "button";
    button.addEventListener("click", () => openService(action, s.name));
    box.append(button);
  }
  return box;
}
let serviceAsked = null;
function openService(action, unit) {
  serviceAsked = { action, unit };
  set("svc-action", action[0].toUpperCase() + action.slice(1));
  set("svc-unit", unit.replace(/\.service$/, ""));
  set("svc-text", action === "stop" ? "It will stop until someone starts it again, and anything that depends on it stops working."
    : action === "restart" ? "It will be down for a moment while it restarts." : "It will be started now.");
  set("svc-error", "");
  $("svc-confirm").disabled = false;
  $("svc-dialog").showModal();
}
$("svc-cancel").addEventListener("click", () => $("svc-dialog").close());
$("svc-confirm").addEventListener("click", () => {
  if (!serviceAsked) return;
  $("svc-confirm").disabled = true;
  sendAdmin({ admin: serviceAsked.action, unit: serviceAsked.unit });
});
function serviceReply(reply) {
  $("svc-confirm").disabled = false;
  if (reply.ok) { $("svc-dialog").close(); return; }
  set("svc-error", reply.error || "That did not work.");
}

// ---- Docker, Schedule and Users pages: read-only lists sent by the bridge.
function showDocker(d) {
  const ok = d && d.state === "ok";
  const boxes = ok ? d.containers : [];
  const running = boxes.filter((c) => c.state === "running").length;
  set("d-running", ok ? running : "-");
  set("d-stopped", ok ? boxes.length - running : "-");
  set("d-images", ok ? d.images.length : "-");
  set("d-note", { missing: "Docker is not installed on this server.", denied: "Docker is installed, but this account may not use it. Add it to the docker group: sudo usermod -aG docker <user>, then log in again.",
    down: "Docker did not answer. Is the service running (systemctl status docker)?", ok: "" }[d ? d.state : "down"] || "");
  fillTable("d-containers", boxes.map((c) => [element("b", c.name), c.image,
    badge(c.state, c.state === "running" ? "running" : c.state === "exited" ? "exited" : "inactive"), c.status, c.ports || "-"]),
    ok ? "No containers" : "Not available");
  fillTable("d-imagelist", ok ? d.images.map((i) => [element("b", i.name), i.size, i.created]) : [], ok ? "No images" : "Not available");
}
function showSchedule(c) {
  set("c-timers", c.timers.length);
  set("c-cron", c.cron.length);
  fillTable("c-timerlist", c.timers.map((t) => [element("b", t.timer), t.runs, t.text]), "No timers");
  fillTable("c-cronlist", c.cron.map((j) => [element("code", j.when), j.command, j.source]), "No cron jobs found");
}
function showUsers(a) {
  const list = a.users;
  set("a-total", list.length);
  set("a-admin", list.filter((u) => u.admin).length);
  set("a-login", list.filter((u) => u.login).length);
  fillTable("a-list", list.map((u) => [element("b", u.user), u.admin ? badge("Admin", "failed") : badge("No", "inactive"),
    u.login ? u.shell : badge("No login", "inactive"), u.groups.join(", ") || "-", u.last || "never"]), "No accounts found");
}

// ---- Firewall page: ufw rules, read through the admin helper.
function showFirewall(reply) {
  const fw = reply.firewall;
  const can = reply.can !== false && reply.ok !== false;
  set("f-state", fw && fw.tool ? (fw.active ? "On" : "Off") : "-");
  set("f-rules", fw ? fw.rules.length : "-");
  set("f-bans", fw ? fw.rules.filter((r) => r.note === "tuxdeck-ban").length : "-");
  set("f-note", !can ? (reply.error || "Needs an account in the sudo or admin group.")
    : !fw ? "" : !fw.tool ? "ufw is not installed on this server, so there are no ufw rules to show."
    : !fw.active ? "ufw is installed but switched off, so these rules are not being applied." : "");
  fillTable("f-list", fw ? fw.rules.map((r) => [r.n, element("b", r.to),
    badge(r.action, /ALLOW/.test(r.action) ? "running" : /LIMIT/.test(r.action) ? "exited" : "failed"), r.from,
    r.note === "tuxdeck-ban" ? badge("TuxDeck block", "failed") : r.note || ""]) : [], can ? "No rules" : "Not available");
}

// ---- Servers page: a list kept in this browser, checked from this server by the bridge.
let servers = [], serverResults = {};
try { servers = JSON.parse(localStorage.getItem("tuxdeck-servers") || "[]").filter((x) => x && typeof x.host === "string").slice(0, 20); } catch (e) { servers = []; }
function saveServers() { try { localStorage.setItem("tuxdeck-servers", JSON.stringify(servers)); } catch (e) { /* private mode: keep it in memory */ } }
const keyOf = (x) => `${x.host}:${x.port}`;
let badToken = {}, lastCheck = 0;  // servers whose token was refused: not sent again until it is edited
function checkServers() {
  lastCheck = Date.now();
  if (servers.length) sendAdmin({ probe: servers.map((x) => ({ host: x.host, port: x.port, ...(x.token && !badToken[keyOf(x)] ? { token: x.token, pin: x.pin || "" } : {}) })) });
  showServers();
}
const METRIC_PROBLEMS = { token: "Token refused", off: "Live data is off there", limited: "Too many tries there", certificate: "Certificate not trusted", failed: "No answer" };
function meter(value) {
  if (typeof value !== "number") return "-";
  const box = element("span", undefined, "nowrap"), bar = element("span", undefined, value >= 90 ? "cellbar bad" : value >= 75 ? "cellbar warn" : "cellbar");
  const fill = element("i"); fill.style.width = `${Math.max(0, Math.min(100, value))}%`; bar.append(fill);
  box.append(bar, `${Math.round(value)}%`); return box;
}
function openLive(x) {
  const r = serverResults[keyOf(x)];
  $("srv-d-name").textContent = x.name || x.host; $("srv-d-token").value = x.token || ""; $("srv-d-error").textContent = "";
  const needPin = !!(r && r.up && !r.trusted && r.fingerprint);
  $("srv-d-pin").hidden = !needPin;
  if (needPin) { $("srv-d-fp").textContent = r.fingerprint.match(/.{2}/g).join(":"); $("srv-d-trust").checked = !!x.pin && x.pin === r.fingerprint; }
  $("srv-d-remove").hidden = !x.token;
  $("srv-dialog").dataset.key = keyOf(x);
  $("srv-dialog").showModal();
}
$("srv-d-cancel").addEventListener("click", () => $("srv-dialog").close());
$("srv-d-remove").addEventListener("click", () => {
  const x = servers.find((y) => keyOf(y) === $("srv-dialog").dataset.key);
  if (x) { delete x.token; delete x.pin; delete badToken[keyOf(x)]; saveServers(); }
  $("srv-dialog").close(); showServers();
});
$("srv-d-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const x = servers.find((y) => keyOf(y) === $("srv-dialog").dataset.key), token = $("srv-d-token").value.trim(), r = x && serverResults[keyOf(x)];
  if (!x) return;
  if (!/^[A-Za-z0-9._~+\/=-]{24,200}$/.test(token)) { $("srv-d-error").textContent = "That does not look like a TuxDeck metrics token (24 or more letters and digits)."; return; }
  if (!$("srv-d-pin").hidden && !$("srv-d-trust").checked) { $("srv-d-error").textContent = "Tick the box to trust this certificate, or the token cannot be sent safely."; return; }
  x.token = token;
  if (!$("srv-d-pin").hidden && r) x.pin = r.fingerprint; else delete x.pin;
  delete badToken[keyOf(x)]; saveServers(); $("srv-dialog").close(); checkServers();
});
function showServers(results) {
  if (results) { serverResults = {}; for (const r of results) serverResults[keyOf(r)] = r; }
  set("srv-note", servers.length ? "" : "No servers yet. Add the address of another TuxDeck server above (default port 9443).");
  fillTable("srv-list", servers.map((x) => {
    const r = serverResults[keyOf(x)], m = r && r.metrics;
    if (r && r.metrics_error === "token") badToken[keyOf(x)] = true;
    const open = element("a", "Open", "badge running");
    open.href = `https://${x.host.includes(":") ? `[${x.host}]` : x.host}:${x.port}/`;
    open.target = "_blank"; open.rel = "noopener noreferrer";
    const live = element("button", x.token ? "Live data" : "Add live data", "small");
    live.type = "button"; live.addEventListener("click", () => openLive(x));
    const remove = element("button", "Remove", "small");
    remove.type = "button";
    remove.addEventListener("click", () => { servers = servers.filter((y) => keyOf(y) !== keyOf(x)); saveServers(); showServers(); });
    const cert = r && r.up ? badge(r.trusted ? "Trusted" : "Self-signed", r.trusted ? "running" : "exited") : "-";
    if (r && r.fingerprint) cert.title = `SHA-256 ${r.fingerprint.match(/.{2}/g).join(":")}`;
    const status = !r ? badge("Checking...", "inactive") : r.up ? (r.tuxdeck ? badge("Online", "running") : badge("Online, not TuxDeck", "exited"))
      : badge(r.error ? `Offline (${r.error})` : "Offline", "failed");
    const problem = r && r.metrics_error ? element("span", METRIC_PROBLEMS[r.metrics_error] || "No live data", "muted") : "-";
    const cells = m ? [meter(m.cpu), meter(m.ram), meter(m.disk), typeof m.load === "number" ? String(m.load) : "-"] : [problem, "-", "-", "-"];
    if (m) status.title = `${m.hostname || ""} up ${Math.floor((m.uptime || 0) / 86400)} d, network ${bytes(m.net_in || 0)}/s in, ${bytes(m.net_out || 0)}/s out`;
    const box = element("span", undefined, "row-actions"); box.append(...(r && r.up && r.tuxdeck ? [live] : []), open, remove);
    return [element("b", x.name || x.host), `${x.host}:${x.port}`, status, ...cells, r && r.up ? `${r.ms} ms` : "-", cert, box];
  }), "No servers yet");
}
$("srv-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const host = $("srv-host").value.trim().replace(/^https?:\/\//, "").replace(/\/.*$/, ""), port = Number($("srv-port").value);
  if (!/^[A-Za-z0-9][A-Za-z0-9.:-]{0,252}$/.test(host) || !(port >= 1 && port <= 65535)) { set("srv-note", "That address or port does not look right."); return; }
  if (servers.length >= 20) { set("srv-note", "20 servers is the most."); return; }
  if (!servers.some((x) => keyOf(x) === `${host}:${port}`)) servers.push({ name: $("srv-name").value.trim(), host, port });
  saveServers();
  $("srv-name").value = ""; $("srv-host").value = "";
  checkServers();
});
$("srv-refresh").addEventListener("click", checkServers);
setInterval(() => {  // every 10 seconds when live numbers are on for a server, otherwise every minute
  if ($("view-servers").hidden || $("dash").hidden) return;
  if (Date.now() - lastCheck >= (servers.some((x) => x.token && !badToken[keyOf(x)]) ? 10000 : 60000) - 500) checkServers();
}, 5000);

// ---- Files and Disk pages. Everything goes through the bridge, so it all happens as the logged-in user.
const fsMessage = (op, fields) => sendAdmin({ fs: { op, ...fields } });
let fsPath = "", duPath = "", fsHome = "", transfers = {}, uploadQueue = [], fsAsk = null;
const joinPath = (dir, name) => (dir === "/" ? "" : dir) + "/" + name;
const parentOf = (path) => path.replace(/\/[^/]*$/, "") || "/";

function crumbs(box, path, go) {
  const parts = path.split("/").filter(Boolean);
  const items = [["/", "/"]].concat(parts.map((p, i) => [p, "/" + parts.slice(0, i + 1).join("/")]));
  box.replaceChildren(...items.flatMap(([label, target], i) => {
    const link = element("button", label, "crumb");
    link.type = "button";
    link.addEventListener("click", () => go(target));
    return i ? [element("span", "›", "muted"), link] : [link];
  }));
}

let fsHomeAsk = false;
function goFiles(path) { fsHomeAsk = !path; set("fs-note", ""); fsMessage("list", path ? { path } : {}); }
function showFiles(reply) {
  fsPath = reply.path;
  if (fsHomeAsk) { fsHome = reply.path; fsHomeAsk = false; }
  crumbs($("fs-crumbs"), fsPath, goFiles);
  set("fs-note", reply.truncated ? "Only the first 2000 items are shown." : "");
  fillTable("fs-list", reply.entries.map((e) => {
    const full = joinPath(fsPath, e.name);
    let name;
    if (e.type === "dir") {
      name = element("button", `${e.name}/`, "link-button");
      name.type = "button";
      name.addEventListener("click", () => goFiles(full));
    } else name = element("span", e.name + (e.link ? " (link)" : ""));
    const box = element("span", undefined, "row-actions");
    if (e.type === "file" || (e.type === "link")) {
      const get = element("button", "Download", "small");
      get.type = "button";
      get.addEventListener("click", () => startDownload(full));
      box.append(get);
    }
    const rename = element("button", "Rename", "small");
    rename.type = "button";
    rename.addEventListener("click", () => askFs("rename", full, e.name));
    const remove = element("button", "Delete", "small danger");
    remove.type = "button";
    remove.addEventListener("click", () => askFs("delete", full, e.name));
    box.append(rename, remove);
    return [name, e.type === "dir" ? "-" : bytes(e.size), when(e.time), e.owner, e.mode, box];
  }), "This folder is empty");
}

function askFs(kind, path, name) {
  fsAsk = { kind, path, name };
  set("fs-title", kind === "mkdir" ? "New folder" : kind === "rename" ? `Rename ${name}` : `Delete ${name}?`);
  set("fs-text", kind === "delete" ? "It will be removed for good. Only files and empty folders can be deleted here." : kind === "mkdir" ? `Inside ${fsPath}` : "");
  const input = $("fs-input");
  input.hidden = kind === "delete";
  input.value = kind === "rename" ? name : "";
  set("fs-error", "");
  $("fs-confirm").className = kind === "delete" ? "danger" : "";
  $("fs-confirm").textContent = kind === "delete" ? "Delete" : "OK";
  $("fs-dialog").showModal();
  if (!input.hidden) input.focus();
}
$("fs-cancel").addEventListener("click", () => $("fs-dialog").close());
$("fs-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!fsAsk) return;
  const { kind, path } = fsAsk, name = $("fs-input").value.trim();
  if (kind !== "delete" && (!name || name.includes("/"))) { set("fs-error", "Use a name without slashes."); return; }
  if (kind === "mkdir") fsMessage("mkdir", { path: fsPath, name });
  else if (kind === "rename") fsMessage("rename", { path, name });
  else fsMessage("delete", { path });
});

function startDownload(path) {
  const id = "d" + Math.random().toString(36).slice(2, 8);
  transfers[id] = { parts: [], name: path.split("/").pop() };
  set("fs-note", `Downloading ${transfers[id].name}...`);
  fsMessage("get", { path, id });
}
function onChunk(c) {
  const t = transfers[c.id];
  if (!t) return;
  const raw = atob(c.data), bin = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bin[i] = raw.charCodeAt(i);
  t.parts.push(bin);
  if (c.size) set("fs-note", `Downloading ${t.name}: ${Math.min(100, Math.round(t.parts.reduce((a, p) => a + p.length, 0) / c.size * 100))}%`);
  if (!c.last) return;
  const link = element("a");
  link.href = URL.createObjectURL(new Blob(t.parts, { type: "application/octet-stream" }));
  link.download = t.name;
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  delete transfers[c.id];
  set("fs-note", `Downloaded ${t.name}.`);
}

const PIECE = 36 * 1024;
function startUpload(file) {
  if (file.size > 25 * 1024 * 1024) { set("fs-note", `${file.name} is over 25 MB, which is the most that can be uploaded here.`); return; }
  const id = "u" + Math.random().toString(36).slice(2, 8);
  transfers[id] = { up: true, file, dir: fsPath, next: 0, acked: 0, pieces: Math.max(1, Math.ceil(file.size / PIECE)) };
  sendPieces(id);
}
async function sendPieces(id) {
  const t = transfers[id];
  if (!t || t.busy) return;
  t.busy = true;
  while (transfers[id] && t.next < t.pieces && t.next - t.acked < 4) {
    const seq = t.next++;
    const buffer = new Uint8Array(await t.file.slice(seq * PIECE, (seq + 1) * PIECE).arrayBuffer());
    let text = "";
    for (let i = 0; i < buffer.length; i += 8192) text += String.fromCharCode(...buffer.subarray(i, i + 8192));
    fsMessage("put", { id, dir: t.dir, name: t.file.name, seq, last: seq === t.pieces - 1, data: btoa(text), overwrite: !!t.overwrite });
  }
  t.busy = false;
}
function onAck(a) {
  const t = transfers[a.id];
  if (!t) return;
  t.acked = a.seq + 1;
  set("fs-note", `Uploading ${t.file.name}: ${Math.round(t.acked / t.pieces * 100)}%`);
  if (a.done) { delete transfers[a.id]; set("fs-note", `Uploaded ${t.file.name}.`); if (fsPath === a.path) goFiles(fsPath); return; }
  sendPieces(a.id);
}

function onFiles(r) {
  if (r.error) {
    delete transfers[r.id];
    if ($("fs-dialog").open) set("fs-error", r.error); else set("fs-note", r.error);
    set("du-note", r.op === "du" ? r.error : $("du-note").textContent);
    return;
  }
  if (r.op === "list") showFiles(r);
  else if (r.op === "du") showDisk(r);
  else if (r.op === "chunk") onChunk(r);
  else if (r.op === "put") onAck(r);
  else if (r.op === "changed") { if ($("fs-dialog").open) $("fs-dialog").close(); goFiles(r.path); }
}
$("fs-up").addEventListener("click", () => goFiles(parentOf(fsPath)));
$("fs-home").addEventListener("click", () => goFiles(fsHome));
$("fs-refresh").addEventListener("click", () => goFiles(fsPath));
$("fs-mkdir").addEventListener("click", () => askFs("mkdir", fsPath, ""));
$("fs-upload").addEventListener("click", () => $("fs-pick").click());
$("fs-pick").addEventListener("change", (event) => { for (const f of event.target.files) startUpload(f); event.target.value = ""; });

function goDisk(path) { set("du-note", "Measuring... large folders can take up to 10 seconds."); duPath = path; fsMessage("du", { path }); }
function showDisk(r) {
  duPath = r.path;
  crumbs($("du-crumbs"), duPath, goDisk);
  set("du-size", bytes(r.disk.total));
  set("du-free", bytes(r.disk.free));
  set("du-total", bytes(r.total));
  set("du-note", r.partial ? "Measuring took too long, so the biggest folders may be larger than shown (marked with ~)." : "");
  const top = Math.max(1, ...r.entries.map((e) => e.size));
  $("du-list").replaceChildren(...(r.entries.length ? r.entries.map((e) => {
    const row = element("div", undefined, "bar-row");
    const label = e.type === "dir" ? element("button", `${e.name}/`, "link-button") : element("span", e.type === "mount" ? `${e.name}/ (other disk)` : e.name);
    if (e.type === "dir") { label.type = "button"; label.addEventListener("click", () => goDisk(joinPath(duPath, e.name))); }
    const bar = element("span", undefined, "bar"), fill = element("span");
    fill.style.width = `${Math.max(1, e.size / top * 100)}%`;
    bar.append(fill);
    const share = r.total ? `${Math.round(e.size / r.total * 100)}%` : "";
    row.append(label, bar, element("span", `${e.partial ? "~" : ""}${bytes(e.size)}`, "num"), element("span", share, "muted num"));
    return row;
  }) : [element("p", "Nothing here.", "muted")]));
}
$("du-up").addEventListener("click", () => goDisk(parentOf(duPath)));
$("du-root").addEventListener("click", () => goDisk("/"));
$("du-home").addEventListener("click", () => goDisk(fsHome || "/"));
$("du-refresh").addEventListener("click", () => goDisk(duPath));

function showAdmin(reply) {
  if (reply.action === "rules") { showFirewall(reply); return; }
  if (reply.action === "proc_signal" || reply.action === "proc_nice") { procReply(reply); return; }
  if (typeof reply.action === "string" && reply.action.startsWith("alerts")) { showAlerts(reply); return; }
  if (reply.action === "integrity_scan" || reply.action === "integrity_accept") { integrityReply(reply); return; }
  if (["start", "stop", "restart"].includes(reply.action)) { serviceReply(reply); return; }
  admin = {
    can: !!reply.can, backend: reply.backend || "", bans: Array.isArray(reply.bans) ? reply.bans : [],
    error: reply.can ? "" : (reply.error || ""),
  };
  const dialog = $("ban-dialog");
  if (dialog.open) {
    if (reply.error && reply.can) $("ban-error").textContent = reply.error;
    else dialog.close();
  }
  $("ban-confirm").disabled = false;
  if (security) showSecurity();
  showServices();
  showIntegrity();  // its buttons depend on whether this account may use the helper
  if (procResult) showProcs(procResult, true);
}
function openBan(ip) {
  $("ban-ip").textContent = ip;
  $("ban-where").textContent = admin.backend === "ufw" ? "ufw" : "a TuxDeck nftables table";
  $("ban-error").textContent = "";
  $("ban-confirm").disabled = false;
  $("ban-dialog").showModal();
}
$("ban-cancel").addEventListener("click", () => $("ban-dialog").close());
$("ban-confirm").addEventListener("click", () => {
  $("ban-confirm").disabled = true;
  sendAdmin({ admin: "ban", ip: $("ban-ip").textContent });
});

// ---- Updates page (apt): a read-only list; the bridge refreshes it every 10 minutes.
let updates = null;
function showUpdates() {
  const u = updates;
  const waiting = u && u.supported;
  set("u-count", waiting ? u.count : "-");
  set("u-security", waiting ? u.security : "-");
  set("u-reboot", waiting ? (u.reboot ? "Yes" : "No") : "-");
  set("u-checked", waiting && u.list_age_days !== null ? (u.list_age_days < 1 ? "Today" : `${Math.round(u.list_age_days)} days ago`) : "-");
  set("u-auto", waiting ? (u.auto === null ? "Not set up" : u.auto ? "On" : "Off") : "-");
  $("u-security").className = waiting && u.security ? "bad" : "";
  $("u-reboot").className = waiting && u.reboot ? "bad" : "";
  set("badge-updates", waiting ? (u.security || u.reboot ? "!" : u.count || "") : "");
  set("u-note", !u ? "Checking for updates..." : !u.supported ? "Updates are only shown for apt-based systems (Debian, Ubuntu)."
    : u.reboot ? `A restart is needed to finish earlier updates${u.reboot_for.length ? ` (${u.reboot_for.join(", ")})` : ""}.`
    : u.list_age_days !== null && u.list_age_days > 7 ? "The package list has not been refreshed for over a week, so new updates may not show yet." : "");
  fillTable("u-packages", waiting ? u.packages.map((p) => [element("b", p.name), p.old || "-", p.new,
    p.security ? badge("Security", "failed") : badge("Normal", "inactive")]) : [], waiting ? "Everything is up to date" : "Not available");
  fillTable("u-runs", waiting ? u.runs.map((r) => [r.time, r.command, r.upgraded, r.installed]) : [], "No history found");
}

function setRange(days) {
  secDays = days;
  document.querySelectorAll("#sec-range button").forEach((b) => b.classList.toggle("on", Number(b.dataset.days) === days));
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ range: days }));
  if (security) showSecurity();
}

// ---- History page: the readings kept by the history service, asked for over the same connection.
let trend = null, trendHours = 24;
const HISTORY_NOTES = {
  missing: "No history yet. The history service saves its first reading about a minute after it starts (systemctl status tuxdeck-history).",
  unreadable: "The history could not be read just now. It tries again every 30 seconds.",
};

function askHistory() {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ history: trendHours }));
}

function showHistory(reply) {
  trend = reply;
  if (reply.hours && reply.hours !== trendHours) return; // an answer to an older choice
  if (reply.error) {
    set("hist-note", HISTORY_NOTES[reply.error] || "No history available.");
    for (const id of ["h-cpu", "h-cpu-peak", "h-ram", "h-in", "h-out"]) set(id, "-");
  } else {
    const have = reply.points.filter(Boolean);
    const covered = reply.first ? Math.min(reply.hours, Math.round((reply.now - reply.first) / 360) / 10) : 0;
    set("hist-note", !have.length ? "Nothing recorded in this range yet."
      : covered < reply.hours ? `Only ${covered} of ${reply.hours} hours recorded so far.`
      : `One point every ${reply.bucket >= 3600 ? `${Math.round(reply.bucket / 360) / 10} h` : reply.bucket >= 60 ? `${Math.round(reply.bucket / 60)} min` : `${reply.bucket} s`}.`);
    const s = reply.summary;
    set("h-cpu", s.cpu ? percent(s.cpu.avg) : "-");
    set("h-cpu-peak", s.cpu ? percent(s.cpu.max) : "-");
    set("h-ram", s.ram ? percent(s.ram.avg) : "-");
    set("h-in", s.net_in ? rate(s.net_in.max) : "-");
    set("h-out", s.net_out ? rate(s.net_out.max) : "-");
  }
  drawTrend();
}

function drawTrend() {
  if (!trend || $("view-history").hidden) return;
  const points = trend.error ? [] : trend.points;
  const col = (i) => points.map((p) => (p ? [p[0], p[i]] : null));
  const range = { from: (trend.now || Math.floor(Date.now() / 1000)) - trendHours * 3600, to: trend.now || Math.floor(Date.now() / 1000) };
  Viz.timeline($("h-cpu-chart"), [{ points: col(7), color: BLUE, line: true, name: "Peak" }, { points: col(1), color: BLUE, name: "Average" }], { ...range, max: 100, format: percent });
  Viz.timeline($("h-ram-chart"), [{ points: col(2), color: VIOLET, name: "Memory" }], { ...range, max: 100, format: percent });
  Viz.timeline($("h-net-chart"), [{ points: col(5), color: GREEN, name: "In" }, { points: col(6), color: AMBER, name: "Out" }], { ...range, min: QUIET, format: rate });
  Viz.timeline($("h-disk-chart"), [{ points: col(3), color: BLUE, name: "Disk used" }], { ...range, max: 100, format: percent });
}

document.querySelectorAll("#hist-range button").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.querySelectorAll("#hist-range button").forEach((c) => c.classList.toggle("on", c === chip));
    trendHours = Number(chip.dataset.hours);
    askHistory();
  });
});
setInterval(() => { if (!$("view-history").hidden && !document.hidden) askHistory(); }, 30000);
window.addEventListener("resize", drawTrend);

// ---- Export. Usernames come from attackers, so spreadsheet formulas are defused.
function csvCell(value) {
  let text = value === undefined || value === null ? "" : String(value);
  if (typeof value !== "number" && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}
const csv = (header, rows) => `${[header, ...rows].map((row) => row.map(csvCell).join(",")).join("\r\n")}\r\n`;
const iso = (seconds) => new Date(seconds * 1000).toISOString();

function download(kind, extension, type, text) {
  const host = String(data.host || "server").replace(/[^\w.-]/g, "_");
  const name = `tuxdeck-${host}-${kind}-${secDays}d-${new Date().toISOString().slice(0, 10)}.${extension}`;
  const link = element("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function exportSources() {
  const ssh = security && security.ssh;
  if (!ssh) return;
  download("ssh-sources", "csv", "text/csv", csv(
    ["address", "country", "failed_attempts", "usernames_tried", "last_seen_utc", "brute_force_t1110", "login_after_failures_t1078", "attack_techniques"],
    ssh.sources.map((s) => [s.ip, s.cc || "", s.attempts, s.users.join(" "), iso(s.last), s.brute ? "yes" : "no", s.then_success ? "yes" : "no", (s.techniques || []).join(" ")])));
}

function exportLogins() {
  const ssh = security && security.ssh;
  if (!ssh) return;
  download("ssh-logins", "csv", "text/csv", csv(["time_utc", "user", "address", "country", "method"],
    ssh.successes.map((s) => [iso(s.time), s.user, s.ip, s.cc || "", s.method])));
}

function exportReport() {
  if (!security || !security.ssh) return;
  download("security-report", "json", "application/json", JSON.stringify({
    generated_utc: new Date().toISOString(), host: data.host, period_days: secDays,
    ssh: security.ssh, sessions: security.sessions, checks: security.checks || [],
  }, null, 2));
}

function showLogs() {
  const wanted = $("log-filter").value.toLowerCase();
  const shown = logs.filter((line) => line.toLowerCase().includes(wanted)).reverse();
  set("log-count", `${shown.length} of ${logs.length} entries, newest first`);
  $("logs").replaceChildren(...(shown.length ? shown : ["No matching warnings or errors"]).map((line) =>
    element("div", line, /error|fail|denied|critical/i.test(line) ? "line error" : /warn/i.test(line) ? "line warn" : "line")));
}

// ---- Logs page: search the whole journal (the live list above stays as it was)
const LEVEL_NAMES = ["emerg", "alert", "crit", "error", "warning", "notice", "info", "debug"];
let lastSearch = [], searchId = 0, searchWaiting = 0;
function fillUnits() {
  const list = $("lq-units");
  if (list.childElementCount || !services.length) return;
  list.replaceChildren(...services.slice(0, 400).map((x) => { const o = element("option"); o.value = x.name.replace(/\.service$/, ""); return o; }));
}
function showSearch(result) {
  if (!result || result.id !== searchId) return;  // an answer to an older search
  clearTimeout(searchWaiting); $("lq-go").disabled = false;
  if (result.error) { set("lq-note", result.error); $("lq-results").hidden = true; $("lq-csv").hidden = true; return; }
  lastSearch = result.entries;
  const words = $("lq-text").value.toLowerCase().split(/\s+/).filter((w) => w && !w.startsWith("-")).slice(0, 8);
  set("lq-note", `${result.entries.length} match${result.entries.length === 1 ? "" : "es"}, newest first (looked through ${result.scanned}).`
    + (result.truncated ? " More exist: narrow the words, service or time." : ""));
  $("lq-csv").hidden = !result.entries.length;
  const box = $("lq-results");
  box.hidden = false;
  box.replaceChildren(...(result.entries.length ? result.entries : [null]).map((row) => {
    if (!row) return element("div", "Nothing matched.", "muted");
    const line = element("div", undefined, row.p <= 3 ? "line error" : row.p === 4 ? "line warn" : "line");
    line.append(element("span", new Date(row.t * 1000).toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" }), "when"),
      element("span", LEVEL_NAMES[row.p], "lvl"), element("span", row.u.replace(/\.service$/, ""), "unit"), highlight(row.m, words));
    line.lastChild.title = row.m;
    return line;
  }));
}
function highlight(text, words) {
  const span = element("span");
  const found = words.filter((w) => w.length > 0).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!found.length) { span.textContent = text; return span; }
  const pattern = new RegExp(`(${found.join("|")})`, "gi");
  text.split(pattern).forEach((part, i) => { if (i % 2) span.append(element("mark", part)); else if (part) span.append(part); });
  return span;
}
$("lq-form").addEventListener("submit", (event) => {
  event.preventDefault();
  searchId += 1;
  set("lq-note", "Searching... a long range can take several seconds.");
  $("lq-go").disabled = true;
  clearTimeout(searchWaiting); searchWaiting = setTimeout(() => { $("lq-go").disabled = false; set("lq-note", "No answer yet. Try a shorter time range."); }, 30000);
  sendAdmin({ logq: { id: searchId, text: $("lq-text").value.trim(), level: $("lq-level").value, unit: $("lq-unit").value.trim(), since: $("lq-since").value } });
});
$("lq-csv").addEventListener("click", () => {
  const cell = (v) => `"${String(v).replace(/"/g, '""').replace(/^([=+\-@])/, "'$1")}"`;  // a leading = + - @ would run as a formula in a spreadsheet
  const text = ["time_utc,level,unit,message", ...lastSearch.map((r) => [new Date(r.t * 1000).toISOString(), LEVEL_NAMES[r.p], r.u, r.m].map(cell).join(","))].join("\n");
  const link = element("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  link.download = `tuxdeck-${String(data.host || "server").replace(/[^\w.-]/g, "_")}-logs-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.append(link); link.click(); link.remove();
});

// ---- Processes page: the bridge lists them (as you), the root helper ends or renices them (administrators only)
let procSort = "cpu", procDesc = true, procAsked = 0, procShown = 0, procPaused = false, procTarget = null, procLast = 0, procUsers = "", procTimer = 0;
function askProcs() {
  if ($("view-procs").hidden || $("dash").hidden || procPaused || document.hidden) return;
  procAsked += 1; procLast = Date.now();
  sendAdmin({ procs: { id: procAsked, sort: procSort, desc: procDesc, q: $("pr-q").value.trim(), user: $("pr-user").value, kernel: $("pr-kernel").checked, limit: 150 } });
}
function age(seconds) {
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h`;
  return `${Math.round(seconds / 86400)} d`;
}
let procResult = null;
function showProcs(result, again) {
  if (!result || (!again && result.id < procShown)) return;
  procShown = Math.max(procShown, result.id); procResult = result;
  const users = result.users.join(",");
  if (users !== procUsers) {  // keep the chosen user while the list of users changes
    procUsers = users; const keep = $("pr-user").value;
    $("pr-user").replaceChildren(...["", ...result.users].map((u) => { const o = element("option", u || "All users"); o.value = u; return o; }));
    $("pr-user").value = result.users.includes(keep) ? keep : "";
  }
  set("pr-count", `${result.rows.length} of ${result.shown} shown (${result.total} running)`);
  fillTable("pr-list", result.rows.map((r) => {
    const name = element("span", r.name);
    if (r.state === "T") name.append(" ", badge("paused", "exited"));
    if (r.state === "Z") name.append(" ", badge("zombie", "failed"));
    const manage = element("button", "Manage", "small");
    manage.type = "button"; manage.disabled = !admin.can || r.kernel;
    manage.title = r.kernel ? "Kernel threads cannot be changed." : admin.can ? "" : "Needs an account in the sudo group that may log in to TuxDeck.";
    manage.addEventListener("click", () => openProc(r));
    return [name, String(r.pid), r.user, procCpu(r.cpu), `${bytes(r.rss)} (${r.mem}%)`,
      String(r.nice), String(r.threads), age(result.time - r.since), manage];
  }), "No matching processes");
}
function procCpu(cpu) {
  const box = element("span", undefined, "nowrap"), bar = element("span", undefined, cpu >= 90 ? "cellbar bad" : cpu >= 60 ? "cellbar warn" : "cellbar");
  const fill = element("i"); fill.style.width = `${Math.min(100, cpu)}%`; bar.append(fill);
  box.append(bar, `${cpu.toFixed(1)}%`); return box;
}
function openProc(r) {
  procTarget = r;
  $("pr-d-title").textContent = r.name;
  $("pr-d-info").textContent = `Process ${r.pid}, run by ${r.user}, priority ${r.nice}, ${r.threads} thread${r.threads === 1 ? "" : "s"}.`;
  $("pr-d-nice").value = r.nice; $("pr-d-error").textContent = "";
  for (const b of $("pr-dialog").querySelectorAll("button[data-signal], #pr-d-setnice")) b.disabled = false;
  $("pr-dialog").showModal();
}
function sendProc(action, extra) {
  const r = procTarget;
  if (!r) return;
  for (const b of $("pr-dialog").querySelectorAll("button[data-signal], #pr-d-setnice")) b.disabled = true;
  $("pr-d-error").textContent = "";
  sendAdmin({ admin: action, target: { pid: r.pid, start: r.start, name: r.name, ...extra } });
}
function procReply(reply) {
  for (const b of $("pr-dialog").querySelectorAll("button[data-signal], #pr-d-setnice")) b.disabled = false;
  if (!reply.ok || reply.error) { $("pr-d-error").textContent = reply.error || "That did not work."; return; }
  const p = reply.proc || {}, name = procTarget ? procTarget.name : "the process";
  $("pr-dialog").close();
  set("pr-note", p.action === "nice" ? `Priority of ${name} is now ${p.nice}.`
    : `${{ TERM: "Asked to end", KILL: "Force-killed", STOP: "Paused", CONT: "Continued" }[p.signal] || "Signalled"} ${name} (process ${p.pid}).`);
  setTimeout(askProcs, 600);
}
for (const b of document.querySelectorAll("#pr-dialog button[data-signal]")) b.addEventListener("click", () => sendProc("proc_signal", { signal: b.dataset.signal }));
$("pr-d-setnice").addEventListener("click", () => {
  const nice = Number($("pr-d-nice").value);
  if (!Number.isInteger(nice) || nice < -20 || nice > 19) { $("pr-d-error").textContent = "Use a whole number from -20 to 19."; return; }
  sendProc("proc_nice", { nice });
});
$("pr-d-close").addEventListener("click", () => $("pr-dialog").close());
for (const b of document.querySelectorAll("#pr-table .sort")) b.addEventListener("click", () => {
  if (procSort === b.dataset.sort) procDesc = !procDesc; else { procSort = b.dataset.sort; procDesc = ["cpu", "mem"].includes(procSort); }
  for (const x of document.querySelectorAll("#pr-table .sort")) { x.classList.toggle("on", x === b); x.classList.toggle("up", x === b && !procDesc); }
  askProcs();
});
$("pr-form").addEventListener("submit", (event) => { event.preventDefault(); askProcs(); });
$("pr-q").addEventListener("input", () => { clearTimeout(procTimer); procTimer = setTimeout(askProcs, 250); });
$("pr-user").addEventListener("change", askProcs);
$("pr-kernel").addEventListener("change", askProcs);
$("pr-pause").addEventListener("click", () => {
  procPaused = !procPaused; $("pr-pause").setAttribute("aria-pressed", String(procPaused)); $("pr-pause").textContent = procPaused ? "Resume" : "Pause";
  if (!procPaused) askProcs();
});
setInterval(() => { if (Date.now() - procLast >= 2800) askProcs(); }, 1000);

// ---- Security page: file integrity watch (the root scan writes a report; the page shows it)
let integrity, acceptArmed = 0;
function when2(t) { return new Date(t * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); }
function showIntegrity() {
  const r = integrity, changes = r ? r.changes : [];
  const state = $("fi-state");
  if (!r) {
    state.textContent = "Not run yet"; state.className = "badge inactive";
    set("fi-text", "The first check runs a few minutes after boot, then every hour. You can also press Scan now.");
  } else if (changes.length) {
    state.textContent = `${changes.length}${r.more ? "+" : ""} changed`; state.className = "badge failed";
    set("fi-text", `Checked ${when2(r.time)}. These watched files differ from the saved baseline (${when2(r.baseline_time)}) and do not match their package's checksums. If you made the change, press Accept changes. If not, find out who did.`
      + (r.verified ? ` ${r.verified} other file(s) changed in a software update and were accepted automatically.` : ""));
  } else {
    state.textContent = "Unchanged"; state.className = "badge running";
    set("fi-text", r.first ? `Baseline saved ${when2(r.time)}: ${r.checked} files. From now on any change is reported here.`
      : `${r.checked} important files match the baseline from ${when2(r.baseline_time)}. Last checked ${when2(r.time)}.`
        + (r.verified ? ` ${r.verified} file(s) changed in a software update and match their package's own checksums, so they were accepted automatically.` : ""));
  }
  $("fi-table").hidden = !changes.length;
  fillTable("fi-list", changes.map((c) => {
    const what = c.what.join(", ") + (c.update ? " (probably a software update)" : "");
    return [c.path, badge(c.state === "new" ? "New" : c.state === "removed" ? "Removed" : "Changed", c.state === "changed" ? "exited" : "failed"), what];
  }), "");
  $("fi-accept").hidden = !changes.length;
  for (const id of ["fi-scan", "fi-accept"]) { $(id).disabled = !admin.can; $(id).title = admin.can ? "" : "Needs an account in the sudo group that may log in to TuxDeck."; }
}
function integrityReply(reply) {
  $("fi-scan").disabled = !admin.can; $("fi-accept").disabled = !admin.can;
  if (!reply.ok || reply.error) { set("fi-msg", reply.error || "That did not work."); return; }
  set("fi-msg", reply.action === "integrity_scan" ? "Scan started. The result appears here within about ten seconds." : "Accepted. The baseline now matches the files as they are.");
}
$("fi-scan").addEventListener("click", () => { $("fi-scan").disabled = true; set("fi-msg", "Starting the scan..."); sendAdmin({ admin: "integrity_scan" }); });
$("fi-accept").addEventListener("click", () => {
  if (Date.now() - acceptArmed > 6000) {  // the first click only asks "are you sure"
    acceptArmed = Date.now(); $("fi-accept").textContent = "Click again to accept"; set("fi-msg", "This tells TuxDeck the changes above are fine. Click again within a few seconds to confirm.");
    setTimeout(() => { $("fi-accept").textContent = "Accept changes"; }, 6000); return;
  }
  acceptArmed = 0; $("fi-accept").textContent = "Accept changes"; $("fi-accept").disabled = true; sendAdmin({ admin: "integrity_accept" });
});

// ---- Alerts page: view and edit what the alert check watches (secrets stay on the server)
const ALERT_KINDS = [["brute_force", "Repeated failed SSH logins from one address"], ["login_after_failures", "An SSH login that worked after many failures (possible break-in)"],
  ["new_port", "A new listening port"], ["failed_sudo", "Failed sudo attempts"], ["file_changes", "Changes to important files (see File integrity on the Security page)"]];
let alertDraft = null;
function drawAlerts() {
  const d = alertDraft;
  $("al-kinds").replaceChildren(...ALERT_KINDS.map(([key, label]) => {
    const box = element("input"); box.type = "checkbox"; box.checked = !!d.kinds[key];
    box.addEventListener("change", () => { d.kinds[key] = box.checked; });
    const row = element("label"); row.append(box, label); return row;
  }));
  $("al-services").replaceChildren(...(d.services.length ? d.services : [null]).map((name) => {
    if (!name) return element("span", "None yet.", "muted");
    const remove = element("button", "x", "small"); remove.type = "button"; remove.title = `Stop watching ${name}`;
    remove.addEventListener("click", () => { d.services = d.services.filter((x) => x !== name); drawAlerts(); });
    const tag = element("span", undefined, "tag"); tag.append(name, remove); return tag;
  }));
  $("al-disk").value = d.disk;
}
function showAlerts(reply) {
  for (const id of ["al-save", "al-test", "al-check"]) $(id).disabled = false;
  if (reply.error && !reply.alerts) {
    set("al-msg", reply.error);
    if (!alertDraft) { set("al-state", "Unavailable"); $("al-state").className = "badge failed"; set("al-note", reply.error); }
    return;
  }
  const a = reply.alerts;
  if (!a) return;
  if (!a.configured) {
    set("al-state", "Not set up"); $("al-state").className = "badge inactive"; $("al-body").hidden = true;
    set("al-note", "Alerts are not set up on this server yet. On the server run: sudo tuxdeck-alerts setup. It asks where to send messages (Telegram or email) and tests them."); return;
  }
  set("al-state", "On"); $("al-state").className = "badge running"; set("al-note", "");
  $("al-body").hidden = false;
  set("al-channels", a.channels.length ? a.channels.map((c) => (c === "telegram" ? "Telegram" : "Email")).join(" and ") : "No channel is set up.");
  if (!alertDraft || reply.action === "alerts" || reply.action === "alerts_set") alertDraft = { services: [...a.watch.services], disk: a.watch.disk, kinds: { ...a.kinds }, max: a.max_services };
  drawAlerts();
  if (reply.action === "alerts_set") set("al-msg", "Saved. The next check (within a minute) uses these settings.");
  else if (reply.action === "alerts_test") set("al-msg", Object.entries(reply.results || {}).map(([k, v]) => `${k === "telegram" ? "Telegram" : "Email"}: ${v}`).join(" | ") || "No channel to test.");
  else if (reply.action === "alerts_check") set("al-msg", "Check started. Any alert arrives within a few seconds.");
  else if (reply.error) set("al-msg", reply.error);
}
$("al-add").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!alertDraft) return;
  const name = $("al-svc").value.trim().replace(/\.service$/, "");
  if (!/^[A-Za-z0-9:_.@-]{1,80}$/.test(name) || name.startsWith("-")) { set("al-msg", "A service name uses letters, digits and . _ - @ only."); return; }
  if (alertDraft.services.length >= alertDraft.max) { set("al-msg", `${alertDraft.max} services is the most.`); return; }
  if (!alertDraft.services.includes(name)) alertDraft.services.push(name);
  $("al-svc").value = ""; set("al-msg", "Not saved yet: press Save changes."); drawAlerts();
});
$("al-save").addEventListener("click", () => {
  const disk = Number($("al-disk").value);
  if (!Number.isInteger(disk) || disk < 0 || disk > 99) { set("al-msg", "The disk limit is a whole number from 1 to 99, or 0 for off."); return; }
  $("al-save").disabled = true; set("al-msg", "Saving...");
  sendAdmin({ admin: "alerts_set", rules: { services: alertDraft.services, disk, kinds: alertDraft.kinds } });
});
$("al-test").addEventListener("click", () => { $("al-test").disabled = true; set("al-msg", "Sending..."); sendAdmin({ admin: "alerts_test" }); });
$("al-check").addEventListener("click", () => { $("al-check").disabled = true; sendAdmin({ admin: "alerts_check" }); });

function showSystem(info) {
  const rows = [["OS", info.os], ["Kernel", info.kernel], ["Architecture", info.arch],
    ["Processor", info.cpu_model || "-"], ["Private IP", info.address || "-"]];
  $("system").replaceChildren(...rows.flatMap(([k, v]) => [element("dt", k), element("dd", v)]));
}

function drawCharts() {
  Viz.lines($("sp-cpu"), [{ values: history.cpu, color: BLUE }], { max: 100 });
  Viz.lines($("sp-ram"), [{ values: history.ram, color: VIOLET }], { max: 100 });
  Viz.lines($("sp-disk"), [{ values: history.disk, color: BLUE }], { max: 100 });
  Viz.lines($("sp-in"), [{ values: history.in, color: GREEN }], { min: QUIET });
  Viz.lines($("sp-out"), [{ values: history.out, color: AMBER }], { min: QUIET });
  Viz.lines($("sp-load"), [{ values: history.load, color: BLUE }], { min: 1 });
  Viz.lines($("net-chart"), [{ values: history.in, color: GREEN, name: "In" }, { values: history.out, color: AMBER, name: "Out" }],
    { grid: true, min: QUIET, format: rate });
  Viz.lines($("chart"), [{ values: history.cpu, color: BLUE, name: "CPU" }, { values: history.ram, color: VIOLET, name: "RAM" }],
    { max: 100, grid: true, format: percent });
  if (security) hourly();
}

let healthTarget = ""; // the page the top-right chip opens: where the most urgent problem is
const VIEW_NAMES = { services: "Services", security: "Security", procs: "Processes", disk: "Disk" };
function openView(name) {
  const button = document.querySelector(`nav [data-view="${name}"]`);
  if (button) button.click();
}

function summarise() {
  const failed = services.filter((s) => s.active === "failed");
  const active = services.filter((s) => s.active === "active").length;
  // every item says where to look: {text, view}
  const alerts = failed.map((s) => ({ text: `${s.name} has failed`, view: "services" }));
  const ssh = ssh24;
  if (ssh && ssh.compromise_count) alerts.unshift({ text: "SSH login succeeded after repeated failures", view: "security" });
  if (integrity && integrity.changes.length) alerts.unshift({ text: `${integrity.changes.length} important file(s) changed`, view: "security" });
  if (ssh && ssh.brute_count) alerts.push({ text: `Brute-force pattern from ${ssh.brute_count} address(es)`, view: "security" });
  for (const check of (security && security.checks) || []) {
    if (check.status === "fail") alerts.push({ text: `Security check: ${check.title}`, view: "security" });
  }
  for (const [key, label, view] of [["cpu", "CPU", "procs"], ["ram", "Memory", "procs"], ["disk", "Disk", "disk"]]) {
    if (data[`${key}_percent`] >= 90) alerts.push({ text: `${label} usage is very high`, view });
  }
  const items = alerts.slice(0, 6).map((alert) => {
    const item = element("li", alert.text, "bad");
    item.classList.add("go");
    item.tabIndex = 0;
    item.setAttribute("role", "link");
    item.title = `Open ${VIEW_NAMES[alert.view] || "the page"}`;
    item.addEventListener("click", () => openView(alert.view));
    item.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); openView(alert.view); } });
    return item;
  });
  if (!items.length) {
    items.push(element("li", "No failed services", "good"), element("li", "CPU, memory and disk below 90%", "good"));
    if (ssh) items.push(element("li", "No SSH brute-force pattern", "good"));
  }
  $("alerts").replaceChildren(...items);
  set("health", alerts.length ? `${alerts.length} to check` : "Operational");
  $("health").className = alerts.length ? "chip bad" : "chip good";
  healthTarget = alerts.length ? alerts[0].view : "";
  $("health").title = healthTarget ? `Open ${VIEW_NAMES[healthTarget] || "the page"} to see the most urgent item` : "Everything looks fine";

  Rack.set(3, { value: !services.length ? "-" : failed.length ? `${failed.length} failed` : `${active} up`,
    sub: services.length ? `of ${services.length} services` : "", items: services.map((s) => s.active), color: failed.length ? RED : BLUE });
  Rack.set(4, { value: ports ? `${ports.length} ports` : "-",
    items: [...new Set((ports || []).map((p) => p.port))] });
  const recent = logs.slice(-4).map((line) => line.replace(/^\S+ +\S+ +\S+ +\S+ +/, ""));
  Rack.set(5, { value: `${logs.length} ${logs.length === 1 ? "entry" : "entries"}`, sub: logs.length ? "newest at the bottom" : "all quiet", items: recent,
    color: logs.length ? AMBER : BLUE });
}

function update(next) {
  data = next;
  $("login").hidden = true;
  $("dash").hidden = false;
  set("host", data.host);
  const s = data.uptime_seconds;
  const d = Math.floor(s / 86400), hr = Math.floor(s / 3600) % 24, m = Math.floor(s / 60) % 60;
  set("subtitle", `Up ${d ? `${d} d ${hr} h` : hr ? `${hr} h ${m} min` : `${m} min`}`);
  set("updated", new Date().toLocaleTimeString());

  const cores = data.cores || [];
  set("k-cpu", `${Math.round(data.cpu_percent)}%`);
  set("k-cpu-sub", `${cores.length} ${cores.length === 1 ? "core" : "cores"}`);
  set("k-ram", `${Math.round(data.ram_percent)}%`);
  set("k-ram-sub", `${bytes(data.ram_used)} of ${bytes(data.ram_total)}`);
  set("k-disk", `${Math.round(data.disk_percent)}%`);
  set("k-disk-sub", `${bytes(data.disk_used)} of ${bytes(data.disk_total)}`);
  set("k-in", bytes(data.net_in));
  set("k-out", bytes(data.net_out));
  set("k-load", data.load[0].toFixed(2));
  set("k-load-sub", `5 min ${data.load[1]} · 15 min ${data.load[2]}`);

  for (const [key, value] of [["cpu", data.cpu_percent], ["ram", data.ram_percent], ["disk", data.disk_percent], ["in", data.net_in],
    ["out", data.net_out], ["load", data.load[0]]]) {
    history[key].push(value);
    if (history[key].length > 60) history[key].shift();
  }

  // Network rings compare with the busiest moment on screen; load compares with the core count.
  const share = (key) => 100 * history[key][history[key].length - 1] / Math.max(1, ...history[key]);
  for (const [key, value, color] of [["cpu", data.cpu_percent, level(data.cpu_percent)],
    ["ram", data.ram_percent, data.ram_percent >= 75 ? level(data.ram_percent) : VIOLET],
    ["disk", data.disk_percent, level(data.disk_percent)], ["in", share("in"), GREEN], ["out", share("out"), AMBER],
    ["load", Math.min(100, 100 * data.load[0] / (cores.length || 1)), BLUE]]) {
    $(`r-${key}`).style.setProperty("--p", value);
    $(`r-${key}`).style.setProperty("--c", color);
  }

  const shownCores = cores.slice(0, 8).map((v, i) => ({ label: `Core ${i}`, value: v, hue: 197 }));
  const swap = data.swap_total ? 100 * data.swap_used / data.swap_total : 0;
  Viz.setTowers([...shownCores, { label: "RAM", value: data.ram_percent, hue: 258 },
    { label: "Swap", value: swap, hue: 175 }, { label: "Disk", value: data.disk_percent, hue: 220 }]);
  const subs = [`${cores.length} ${cores.length === 1 ? "core" : "cores"} · load ${data.load[0].toFixed(2)}`,
    `${bytes(data.ram_used)} of ${bytes(data.ram_total)}`, `${bytes(data.disk_used)} of ${bytes(data.disk_total)}`];
  ["cpu", "ram", "disk"].forEach((name, i) => {
    const value = data[`${name}_percent`];
    Rack.set(i, { value: `${Math.round(value)}%`, load: value, color: level(value), sub: subs[i], ...(i === 0 ? { items: cores } : {}) });
  });
  Rack.set(4, { sub: `↓ ${rate(data.net_in)}  ↑ ${rate(data.net_out)}`, act: Math.max(share("in"), share("out")) / 100 });
  Rack.host(data.host);

  if (data.system) showSystem(data.system);
  if (data.processes) {
    fillTable("processes", data.processes.slice(0, 5).map((p) => [element("b", p.name), p.user,
      `${p.cpu.toFixed(1)}%`, `${p.mem.toFixed(1)}%`]), "No process information");
  }
  if (data.services) { services = data.services; showServices(); }
  if (data.ports !== undefined) { ports = data.ports; showPorts(); }
  if (data.tools) { tools = data.tools; showTools(); }
  if (data.docker) showDocker(data.docker);
  if (data.schedule) showSchedule(data.schedule);
  if (data.accounts) showUsers(data.accounts);
  if (data.updates) { updates = data.updates; showUpdates(); if (security) showSecurity(); }
  if (data.security) { security = data.security; showSecurity(); }
  if (data.logs) { logs = data.logs.filter((line) => !line.startsWith("--")); showLogs(); }
  if (data.integrity !== undefined) { integrity = data.integrity; showIntegrity(); }
  fillUnits();
  drawCharts();
  summarise();
}

document.querySelectorAll("nav [data-view]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("nav [data-view]").forEach((b) => {
      b.classList.toggle("on", b === button);
      if (b === button) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== `view-${button.dataset.view}`; });
    set("page-title", TITLES[button.dataset.view] || "TuxDeck");
    if (button.dataset.view === "history") askHistory();
    if (button.dataset.view === "security" || button.dataset.view === "services") sendAdmin({ admin: "status" });
    if (button.dataset.view === "firewall") sendAdmin({ admin: "rules" });
    if (button.dataset.view === "alerts") sendAdmin({ admin: "alerts" });
    if (button.dataset.view === "procs") { procShown = 0; procAsked = Math.max(procAsked, 0); setTimeout(askProcs, 0); sendAdmin({ admin: "status" }); }
    if (button.dataset.view === "servers") checkServers();
    if (button.dataset.view === "files" && !fsPath) goFiles("");
    if (button.dataset.view === "disk" && !duPath) goDisk(fsHome || "/");
    $("views").scrollTop = 0;
    if (button.dataset.view !== "security" && secDays !== 1) setRange(1);
    drawCharts();
  });
});
document.querySelectorAll("#sec-range button").forEach((chip) => {
  chip.addEventListener("click", () => setRange(Number(chip.dataset.days)));
});
$("export-sources").addEventListener("click", exportSources);
$("export-logins").addEventListener("click", exportLogins);
$("export-json").addEventListener("click", exportReport);
$("export-html").addEventListener("click", () => exportHtmlReport());
$("tool-filter").addEventListener("input", showTools);
document.querySelectorAll("#tool-states button").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.querySelectorAll("#tool-states button").forEach((c) => c.classList.toggle("on", c === chip));
    toolState = chip.dataset.state;
    showTools();
  });
});
document.querySelectorAll("#chips button").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.querySelectorAll("#chips button").forEach((c) => c.classList.toggle("on", c === chip));
    serviceState = chip.dataset.state;
    showServices();
  });
});

let heldPassword = "";
$("user").addEventListener("input", () => { heldPassword = ""; $("code-row").hidden = true; });  // a different account: start again
$("login").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("go").disabled) return; // one attempt at a time
  if ($("code-row").hidden && !$("password").value) { set("message", "Type your password."); return; }
  if (!$("code-row").hidden && !$("code").value.trim()) { set("message", "Type the code from your authenticator app."); return; }
  $("go").disabled = true; $("go").textContent = "Logging in...";
  const ready = () => { $("go").disabled = false; $("go").textContent = "Log in"; };
  if (socket) socket.close();
  let failed = false, idled = false;
  idleLimit = 0; lastInput = Date.now(); lastPing = 0;
  secDays = 1; ssh24 = null; security = null;
  document.querySelectorAll("#sec-range button").forEach((b) => b.classList.toggle("on", b.dataset.days === "1"));
  set("message", "Logging in...");
  const ws = socket = new WebSocket(`wss://${location.host}/ws`);
  const stepTwo = !$("code-row").hidden;  // the password was right and the code is being asked for
  const password = stepTwo ? heldPassword : $("password").value;
  ws.onopen = () => {
    ws.send(JSON.stringify({ user: $("user").value, password, code: stepTwo ? $("code").value.trim() : "" }));
    $("password").value = "";
  };
  ws.onmessage = (message) => {
    const reading = JSON.parse(message.data);
    if (reading.need_code) {  // two-factor is on for this account: keep the password only until the code is typed
      failed = true; heldPassword = password;
      $("code-row").hidden = false; $("code").value = ""; $("code").focus();
      set("message", "Enter the 6-digit code from your authenticator app, or a backup code.");
      ready(); return;
    }
    if (reading.error) {
      failed = true; set("message", reading.error); ready();
      if (!/code/i.test(reading.error)) { heldPassword = ""; $("code-row").hidden = true; }  // not a code problem: start again
      else { $("code").value = ""; $("code").focus(); }
      return;
    }
    if (reading.idle_limit !== undefined) {
      heldPassword = ""; $("code-row").hidden = true; $("code").value = "";
      idleLimit = reading.idle_limit; lastInput = Date.now();
      admin = { can: false, backend: "", bans: [], error: "" };
      sendAdmin({ admin: "status" });
      return;
    }
    if (reading.admin) { showAdmin(reading.admin); return; }
    if (reading.probe) { showServers(reading.probe); return; }
    if (reading.logq) { showSearch(reading.logq); return; }
    if (reading.proclist) { showProcs(reading.proclist); return; }
    if (reading.files) { onFiles(reading.files); return; }
    if (reading.idle) { idled = true; return; }
    if (reading.history) { showHistory(reading.history); return; }
    update(reading);
  };
  ws.onclose = () => {
    if (ws === socket) ready();
    if (ws !== socket || failed) return;
    TermPanel.close();
    $("dash").hidden = true;
    $("login").hidden = false;
    $("idle-banner").hidden = true;
    set("message", idled ? "You were logged out because the dashboard was not used for a while. Log in again."
      : "Disconnected. Log in again.");
  };
});
// ---- Idle logout. The server decides; the page tells it while someone is using the dashboard.
let idleLimit = 0, lastInput = Date.now(), lastPing = 0;
function sendPing() {
  lastPing = Date.now();
  if (socket && socket.readyState === WebSocket.OPEN) socket.send('{"ping":1}');
}
function userActive() {
  lastInput = Date.now();
  const warned = !$("idle-banner").hidden;
  $("idle-banner").hidden = true;
  if (warned || lastInput - lastPing > 15000) sendPing();
}
for (const name of ["pointerdown", "pointermove", "keydown", "wheel", "touchstart"]) {
  document.addEventListener(name, userActive, { capture: true, passive: true });
}
setInterval(() => {
  if (!idleLimit || $("dash").hidden) return;
  const left = idleLimit - (Date.now() - lastInput) / 1000;
  const banner = $("idle-banner");
  if (left > Math.min(60, idleLimit / 2)) { banner.hidden = true; return; }
  banner.hidden = false;
  banner.textContent = `Logging out in ${Math.max(0, Math.ceil(left))} seconds because the dashboard is not being used. Press any key to stay logged in.`;
}, 1000);
$("filter").addEventListener("input", showServices);
$("log-filter").addEventListener("input", showLogs);
$("port").addEventListener("input", checkPort);
$("logout").addEventListener("click", () => location.reload());
window.addEventListener("resize", () => { if (!$("dash").hidden) drawCharts(); });

// Cards lean towards the pointer. Only with a mouse, and never if motion is reduced.
if (matchMedia("(hover: hover)").matches) {
  let current = null, queued = null;
  const rest = () => { if (current) { for (const v of ["--rx", "--ry"]) current.style.removeProperty(v); current = null; } };
  document.addEventListener("pointermove", (event) => {
    if (Calm.still()) return;
    if (queued) { queued = event; return; }
    queued = event;
    requestAnimationFrame(() => {
      const e = queued; queued = null;
      const card = e.target.closest && e.target.closest(".kpi, .tool-card, #login .card");
      if (card !== current) rest();
      if (!card) return;
      current = card;
      const box = card.getBoundingClientRect(), x = (e.clientX - box.left) / box.width, y = (e.clientY - box.top) / box.height;
      card.style.setProperty("--ry", `${((x - 0.5) * 6).toFixed(2)}deg`);
      card.style.setProperty("--rx", `${((0.5 - y) * 5).toFixed(2)}deg`);
      card.style.setProperty("--mx", `${(x * 100).toFixed(0)}%`);
      card.style.setProperty("--my", `${(y * 100).toFixed(0)}%`);
    });
  });
  document.documentElement.addEventListener("mouseleave", rest);
}

// The Compact / Comfortable button in the header.
(() => {
  $("density").addEventListener("click", () => Density.toggle());
  Density.apply();
})();

// The Motion button in the header.
(() => {
  const button = $("calm");
  const show = () => {
    button.setAttribute("aria-pressed", Calm.still());
    button.textContent = Calm.still() ? "Motion off" : "Motion on";
  };
  button.addEventListener("click", () => Calm.toggle());
  Calm.watch(show);
  Calm.apply();
})();

// Login form helpers: show or hide the password, and warn when Caps Lock is on.
(() => {
  const password = $("password"), peek = $("peek");
  peek.addEventListener("click", () => {
    const hidden = password.type === "password";
    password.type = hidden ? "text" : "password";
    peek.textContent = hidden ? "Hide" : "Show";
    peek.setAttribute("aria-pressed", hidden);
    peek.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
    password.focus();
  });
  const caps = (event) => { $("caps").hidden = !(event.getModifierState && event.getModifierState("CapsLock")); };
  password.addEventListener("keydown", caps);
  password.addEventListener("keyup", caps);
  password.addEventListener("blur", () => { $("caps").hidden = true; });
  $("login").addEventListener("submit", () => { password.type = "password"; peek.textContent = "Show"; });
  $("user").focus();
})();

// ---- Theme: Auto (follow the device), Light or Dark
function showTheme() { $("theme-btn").textContent = `Theme: ${Theme.mode[0].toUpperCase()}${Theme.mode.slice(1)}`; }
$("theme-btn").addEventListener("click", () => Theme.cycle());
document.addEventListener("themechange", () => { showTheme(); if (typeof drawCharts === "function") drawCharts(); });
showTheme();

$("health").addEventListener("click", () => { if (healthTarget) openView(healthTarget); });
