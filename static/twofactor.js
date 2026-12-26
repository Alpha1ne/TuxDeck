// Two-factor login settings: turn it on (QR code, confirm a code, save backup codes) or off.
// It is optional but recommended: a banner and the Security page card suggest it. The secret and the
// checking live in the root login helper; this page only asks for it, always with the password.
(() => {
  const LATER = "tuxdeck-2fa-later", LATER_DAYS = 14;
  let on = null;        // what we know after changing it in this session (null: go by the server's reading)
  let held = "";        // the password, kept only while the setup dialog is open
  let mode = "";        // "on" or "off"
  let codes = [];

  const current = () => (on !== null ? on : !!(window.data && data.two_factor));
  const dialog = () => $("tf-dialog");

  function later() { try { return Number(localStorage.getItem(LATER)) || 0; } catch (e) { return 0; } }
  function render() {
    const enabled = current();
    $("tf-state").textContent = enabled ? "On" : "Off";
    $("tf-state").className = `badge ${enabled ? "running" : "inactive"}`;
    $("tf-text").textContent = enabled
      ? "Logging in to the dashboard and the terminal needs a code from your authenticator app as well as your password."
      : "Recommended. Adds a 6-digit code from an app on your phone to your login, so a stolen or guessed password is not enough. Optional, and only for your account.";
    $("tf-on").hidden = enabled;
    $("tf-off").hidden = !enabled;
    const show = !$("dash").hidden && !enabled && Date.now() - later() > LATER_DAYS * 86400000;
    $("tf-banner").hidden = !show;
  }

  // One request on its own socket: the answer is a single message.
  function ask(op, password, code) {
    return new Promise((resolve) => {
      const ws = new WebSocket(`wss://${location.host}/2fa`);
      let done = false;
      const finish = (value) => { if (!done) { done = true; resolve(value); } try { ws.close(); } catch (e) { /* closed */ } };
      ws.onopen = () => ws.send(JSON.stringify({ user: $("user").value, password, op, code: code || "" }));
      ws.onmessage = (event) => finish(JSON.parse(event.data));
      ws.onclose = () => finish({ error: "Could not reach the server. Try again." });
    });
  }

  function step(name) {
    for (const id of ["tf-pw", "tf-scan", "tf-codes"]) $(id).hidden = id !== name;
    $("tf-error").textContent = "";
    const labels = { "tf-pw": mode === "off" ? "Turn off" : "Continue", "tf-scan": "Turn on", "tf-codes": "Done" };
    $("tf-go").textContent = labels[name];
    $("tf-go").className = name === "tf-pw" && mode === "off" ? "danger" : "";
    $("tf-go").disabled = name === "tf-codes";
    $("tf-cancel").hidden = name === "tf-codes";
  }

  function open(kind) {
    mode = kind; held = ""; codes = [];
    $("tf-title").textContent = kind === "on" ? "Turn on two-factor login" : "Turn off two-factor login";
    $("tf-pw-text").textContent = kind === "on" ? "Confirm your password to continue." : "Confirm your password and type a current code (or a backup code).";
    $("tf-password").value = ""; $("tf-off-code").value = ""; $("tf-confirm-code").value = ""; $("tf-saved").checked = false;
    $("tf-off-code").hidden = kind !== "off";
    step("tf-pw");
    dialog().showModal();
    $("tf-password").focus();
  }

  function close() {
    held = ""; codes = []; $("tf-password").value = ""; $("tf-backup").textContent = "";
    if (dialog().open) dialog().close();
    render();
  }

  async function submit(event) {
    event.preventDefault();
    const busy = (flag) => { $("tf-go").disabled = flag; };
    if (!$("tf-codes").hidden) { close(); return; }
    busy(true);
    $("tf-error").textContent = "";
    if (!$("tf-pw").hidden) {
      const password = $("tf-password").value;
      if (!password) { $("tf-error").textContent = "Type your password."; busy(false); return; }
      if (mode === "off") {
        const reply = await ask("disable", password, $("tf-off-code").value.trim());
        if (reply.error) { $("tf-error").textContent = reply.error; busy(false); return; }
        on = false; close(); return;
      }
      const reply = await ask("begin", password);
      if (reply.error) { $("tf-error").textContent = reply.error; busy(false); return; }
      held = password;
      QR.draw($("tf-qr"), reply.uri, 220);
      $("tf-secret").textContent = reply.secret.match(/.{1,4}/g).join(" ");
      step("tf-scan");
      $("tf-confirm-code").focus();
      return;
    }
    const reply = await ask("confirm", held, $("tf-confirm-code").value.trim());
    if (reply.error) { $("tf-error").textContent = reply.error; busy(false); return; }
    held = ""; on = true; codes = reply.backup_codes;
    $("tf-backup").textContent = codes.join("\n");
    step("tf-codes");
  }

  $("tf-form").addEventListener("submit", submit);
  $("tf-cancel").addEventListener("click", close);
  $("tf-saved").addEventListener("change", () => { $("tf-go").disabled = !$("tf-saved").checked; });
  $("tf-copy").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(codes.join("\n")); $("tf-copy").textContent = "Copied"; } catch (e) { $("tf-copy").textContent = "Select and copy by hand"; }
  });
  $("tf-save").addEventListener("click", () => {
    const link = element("a");
    link.href = URL.createObjectURL(new Blob([`TuxDeck backup codes for ${$("user").value}. Each works once.\n\n${codes.join("\n")}\n`], { type: "text/plain" }));
    link.download = "tuxdeck-backup-codes.txt";
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  });
  dialog().addEventListener("cancel", (event) => { if (!$("tf-codes").hidden) event.preventDefault(); else close(); });
  $("tf-on").addEventListener("click", () => open("on"));
  $("tf-off").addEventListener("click", () => open("off"));
  $("tf-banner-setup").addEventListener("click", () => open("on"));
  $("tf-banner-later").addEventListener("click", () => {
    try { localStorage.setItem(LATER, String(Date.now())); } catch (e) { /* keep it hidden for this visit only */ }
    $("tf-banner").hidden = true;
  });
  $("login").addEventListener("submit", () => { on = null; });
  setInterval(render, 2000);
  render();
})();
