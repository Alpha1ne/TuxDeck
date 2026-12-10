const $ = (id) => document.getElementById(id);
let socket, services = [], ports = null;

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

function update(data) {
  $("login").hidden = true;
  $("dash").hidden = false;
  $("host").textContent = data.host;
  const s = data.uptime_seconds;
  $("uptime").textContent = `up ${Math.floor(s / 86400)}d ${Math.floor(s / 3600) % 24}h ${Math.floor(s / 60) % 60}m`;
  for (const name of ["cpu", "ram", "disk"]) {
    $(name).textContent = data[`${name}_percent`] + "%";
    $(`${name}-m`).value = data[`${name}_percent`];
  }
  if (data.services) { services = data.services; showServices(); }
  if (data.ports !== undefined) { ports = data.ports; showPorts(); }
  if (data.logs) $("logs").textContent = data.logs.join("\n");
}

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
