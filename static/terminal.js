// Browser side of the terminal. Uses xterm.js (static/vendor) to draw it.
const TermPanel = (() => {
  let term, fit, socket, observer;

  const bytes = (text) => new TextEncoder().encode(text);
  function encode(text) {
    let binary = "";
    const data = bytes(text);
    for (let i = 0; i < data.length; i += 8192) binary += String.fromCharCode(...data.subarray(i, i + 8192));
    return btoa(binary);
  }
  const decode = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

  function close(message) {
    if (observer) observer.disconnect();
    if (socket) { socket.onclose = null; socket.close(); }
    if (term) term.dispose();
    term = fit = socket = observer = null;
    $("term-box").hidden = true;
    $("term-gate").hidden = false;
    $("term-password").value = "";
    set("term-message", message || "");
  }

  function open(password) {
    $("term-gate").hidden = true;
    $("term-box").hidden = false;
    set("term-title", `${$("user").value}@${data.host || "server"}`);
    term = new Terminal({ cursorBlink: true, fontSize: 14, scrollback: 5000,
      fontFamily: "ui-monospace, Consolas, Menlo, monospace",
      theme: { background: "#050c18", foreground: "#d6e4ff", cursor: "#35c8ff", selectionBackground: "#2a4a7a" } });
    fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open($("term"));
    fit.fit();
    term.focus();

    const ws = socket = new WebSocket(`wss://${location.host}/term`);
    let opened = false;
    ws.onopen = () => {
      ws.send(JSON.stringify({ user: $("user").value, password, cols: term.cols, rows: term.rows }));
    };
    ws.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.error) { close(message.error); return; }
      if (message.ok) { opened = true; return; }
      if (message.o) term.write(decode(message.o));
      if (message.exit !== undefined) close("The terminal was closed.");
    };
    ws.onclose = () => { if (ws === socket) close(opened ? "The terminal connection ended." : "Could not open the terminal."); };
    term.onData((text) => { if (ws.readyState === 1) ws.send(JSON.stringify({ i: encode(text) })); });
    term.onResize(({ cols, rows }) => { if (ws.readyState === 1) ws.send(JSON.stringify({ r: [cols, rows] })); });
    observer = new ResizeObserver(() => { if (fit) fit.fit(); });
    observer.observe($("term"));
  }

  $("term-gate").addEventListener("submit", (event) => {
    event.preventDefault();
    const password = $("term-password").value;
    $("term-password").value = "";
    set("term-message", "");
    open(password);
  });
  $("term-close").addEventListener("click", () => close());
  document.querySelector('nav [data-view="terminal"]').addEventListener("click", () => {
    set("term-user", $("user").value);
    if (term) { fit.fit(); term.focus(); } else $("term-password").focus();
  });
  return { close };
})();
