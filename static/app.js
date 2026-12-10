const $ = (id) => document.getElementById(id);
let socket, services = [];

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
$("logout").addEventListener("click", () => location.reload());
