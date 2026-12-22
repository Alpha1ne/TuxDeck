// A self-contained security report: one HTML file with its own styles and no scripts, safe to print or send.
const esc = (value) => String(value === undefined || value === null ? "" : value)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");

function reportTable(head, rows, empty) {
  const body = rows.length ? rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")
    : `<tr><td colspan="${head.length}"><i>${esc(empty)}</i></td></tr>`;
  return `<table><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
}

function buildHtmlReport(state) {
  const { host, security, secDays, admin, period, updates } = state;
  const ssh = security.ssh, when = (t) => new Date(t * 1000).toISOString().replace("T", " ").slice(0, 19) + " UTC";
  const sources = ssh ? ssh.sources : [];
  const sections = [
    `<h2>Summary</h2><p>${ssh ? `${esc(ssh.failed)} failed SSH attempts from ${esc(ssh.source_count)} addresses; ${esc(ssh.success_count)} successful logins.`
      : "SSH logs were not readable by this account."} ${esc(security.sessions.length)} open sessions.</p>`,
    `<h2>MITRE ATT&amp;CK techniques seen</h2>${reportTable(["Technique", "Addresses", "Failed attempts"],
      ssh ? (ssh.attack || []).map((a) => [`${a.id} ${(ATTACK[a.id] || {}).name || ""}`, a.sources, a.attempts]) : [], "None matched")}
      <p class="n">Indicators from SSH log lines only, not proof. ATT&amp;CK&reg; is a registered trademark of The MITRE Corporation.</p>`,
    `<h2>Top sources of failed logins</h2>${reportTable(["Address", "Country", "Attempts", "Usernames tried", "Last seen", "Techniques"],
      sources.slice(0, 25).map((s) => [s.ip, s.cc || "-", s.attempts, s.users.join(", "), when(s.last), (s.techniques || []).join(" ")]), "None")}`,
    `<h2>Successful logins</h2>${reportTable(["Time", "User", "Address", "Method"],
      ssh ? ssh.successes.slice(0, 50).map((s) => [when(s.time), s.user, s.ip, s.method]) : [], "None")}`,
    `<h2>Hygiene checks</h2>${reportTable(["Status", "Check", "Detail"],
      (security.checks || []).map((c) => [c.status, c.title, c.detail]), "None")}`,
    `<h2>Open sessions</h2>${reportTable(["User", "From", "Terminal"], security.sessions.map((s) => [s.user, s.from, s.tty]), "None")}`,
    `<h2>Blocked addresses</h2>${admin.can ? reportTable(["Address", "By", "Since"],
      admin.bans.map((b) => [b.ip, b.by || "-", b.since ? when(b.since) : "-"]), "None")
      : "<p class=\"n\">Not available to this account.</p>"}`,
  ];
  if (updates) {
    sections.push(`<h2>Pending updates</h2><p>${esc(updates.count)} pending, ${esc(updates.security)} of them security updates.${updates.reboot ? " A reboot is required." : ""}</p>`);
  }
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Security report - ${esc(host)}</title>
<style>body{font:14px/1.5 system-ui,sans-serif;max-width:60em;margin:2em auto;padding:0 1em;color:#111}
h1{margin-bottom:0}h2{margin-top:1.8em;border-bottom:1px solid #ccc;padding-bottom:.2em}
table{border-collapse:collapse;width:100%}th,td{text-align:left;border-bottom:1px solid #ddd;padding:.3em .5em;vertical-align:top}
th{background:#f3f5f8}.n{color:#555;font-size:.9em}@media print{h2{break-after:avoid}tr{break-inside:avoid}}</style></head><body>
<h1>Security report: ${esc(host)}</h1><p class="n">Period: last ${esc(period)}. Generated ${esc(new Date().toISOString())} by TuxDeck.</p>
${sections.join("\n")}</body></html>`;
}

function exportHtmlReport() {
  if (!security || !security.ssh) return;
  download("security-report", "html", "text/html", buildHtmlReport({
    host: data.host, security, secDays, admin, period: PERIOD[secDays], updates: data.updates_summary || null,
  }));
}
