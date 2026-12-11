const $ = (id) => document.getElementById(id);
let socket, services = [], ports = null, logLines = 0, recent = [];
const history = { cpu: [], ram: [] };
const BLUE = "#35c8ff", AMBER = "#ffb84d", RED = "#ff5d6c";
const level = (v) => (v >= 90 ? RED : v >= 75 ? AMBER : BLUE);

function showServices() {
  const wanted = $("filter").value.toLowerCase();
  $("services").replaceChildren(...services
    .filter((s) => s.name.toLowerCase().includes(wanted))
    .map((s) => {
      const row = document.createElement("tr");
      for (const text of [s.name, s.active, s.state]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        row.append(cell);
      }
      row.className = s.active;
      return row;
    }));
}

function showPorts() {
  $("ports").replaceChildren(...(ports || []).map((p) => {
    const row = document.createElement("tr");
    for (const text of [p.port, p.protocol.toUpperCase(), p.addresses.join(", "), p.scope]) {
      const cell = document.createElement("td");
      cell.textContent = text;
      row.append(cell);
    }
    return row;
  }));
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
  $("port-result").textContent = result;
}

function drawChart() {
  const canvas = $("chart"), g = canvas.getContext("2d");
  const ratio = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w) return;
  canvas.width = w * ratio; canvas.height = h * ratio;
  g.scale(ratio, ratio);
  g.strokeStyle = "rgba(140,180,230,0.15)";
  for (let i = 0; i <= 4; i++) {
    const y = 2 + (h - 4) * i / 4;
    g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke();
  }
  for (const [name, color] of [["cpu", BLUE], ["ram", "#a98bff"]]) {
    g.beginPath();
    history[name].forEach((v, i) => {
      const x = w * (i + 60 - history[name].length) / 59, y = h - 2 - (h - 4) * v / 100;
      if (i) g.lineTo(x, y); else g.moveTo(x, y);
    });
    g.strokeStyle = color; g.lineWidth = 2; g.stroke();
  }
}

function summarise(data) {
  const failed = services.filter((s) => s.active === "failed");
  const active = services.filter((s) => s.active === "active").length;
  const open = (ports || []).filter((p) => p.scope === "network").length;
  $("n-active").textContent = services.length ? active : "-";
  $("n-failed").textContent = services.length ? failed.length : "-";
  $("n-ports").textContent = ports ? ports.length : "-";
  $("n-open").textContent = ports ? open : "-";
  $("n-failed").className = failed.length ? "bad" : "";

  const alerts = failed.map((s) => `${s.name} has failed`);
  for (const [key, label] of [["cpu", "CPU"], ["ram", "RAM"], ["disk", "Disk"]]) {
    if (data[`${key}_percent`] >= 90) alerts.push(`${label} usage is very high`);
  }
  $("alerts").replaceChildren(...(alerts.length ? alerts : ["Nothing flagged"]).slice(0, 6).map((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    item.className = alerts.length ? "bad" : "good";
    return item;
  }));
  $("health").textContent = alerts.length ? `${alerts.length} to check` : "Operational";
  $("health").className = alerts.length ? "pill bad" : "pill good";

  Rack.set(3, { value: !services.length ? "-" : failed.length ? `${failed.length} failed` : `${active} up`,
    items: services.map((s) => s.active), color: failed.length ? RED : BLUE });
  Rack.set(4, { value: ports ? `${ports.length} ports` : "-",
    items: [...new Set((ports || []).map((p) => p.port))] });
  Rack.set(5, { value: `${logLines} ${logLines === 1 ? "entry" : "entries"}`, items: recent, color: logLines ? AMBER : BLUE });
}

function update(data) {
  $("login").hidden = true;
  $("dash").hidden = false;
  $("host").textContent = data.host;
  const s = data.uptime_seconds;
  $("uptime").textContent = `Up ${Math.floor(s / 86400)}d ${Math.floor(s / 3600) % 24}h ${Math.floor(s / 60) % 60}m`;
  ["cpu", "ram", "disk"].forEach((name, i) => {
    const value = data[`${name}_percent`];
    $(name).textContent = Math.round(value) + "%";
    $(`g-${name}`).style.setProperty("--value", value);
    $(`g-${name}`).style.setProperty("--color", level(value));
    Rack.set(i, { value: value + "%", load: value, color: level(value) });
  });
  for (const name of ["cpu", "ram"]) {
    history[name].push(data[`${name}_percent`]);
    if (history[name].length > 60) history[name].shift();
  }
  drawChart();
  if (data.services) { services = data.services; showServices(); }
  if (data.ports !== undefined) { ports = data.ports; showPorts(); }
  if (data.logs) {
    $("logs").textContent = data.logs.join("\n");
    const entries = data.logs.filter((line) => !line.startsWith("--"));
    logLines = entries.length;
    // Drop the date and host name so the message fits on the rack screen.
    recent = entries.slice(-4).map((line) => line.replace(/^\S+ +\S+ +\S+ +\S+ +/, ""));
  }
  summarise(data);
}

document.querySelectorAll("nav [data-view]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("nav [data-view]").forEach((b) => b.classList.toggle("on", b === button));
    document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== `view-${button.dataset.view}`; });
    drawChart();
  });
});

$("login").addEventListener("submit", (event) => {
  event.preventDefault();
  if (socket) socket.close();
  let failed = false;
  $("message").textContent = "Logging in...";
  const ws = socket = new WebSocket(`wss://${location.host}/ws`);
  ws.onopen = () => {
    ws.send(JSON.stringify({ user: $("user").value, password: $("password").value }));
    $("password").value = "";
  };
  ws.onmessage = (message) => {
    const data = JSON.parse(message.data);
    if (data.error) { failed = true; $("message").textContent = data.error; return; }
    update(data);
  };
  ws.onclose = () => {
    if (ws !== socket || failed) return;
    $("dash").hidden = true;
    $("login").hidden = false;
    $("message").textContent = "Disconnected. Log in again.";
  };
});
$("filter").addEventListener("input", showServices);
$("port").addEventListener("input", checkPort);
$("logout").addEventListener("click", () => location.reload());
