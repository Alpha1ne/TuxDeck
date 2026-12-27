// Dark, light or follow the device. Loaded in <head> before the page paints, so there is no flash of the wrong theme.
const Theme = (() => {
  const KEY = "tuxdeck-theme", MODES = ["auto", "light", "dark"];
  const query = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;
  let mode = "auto";
  try { const saved = localStorage.getItem(KEY); if (MODES.includes(saved)) mode = saved; } catch (e) { /* private mode: stay on auto */ }
  const isLight = () => mode === "light" || (mode === "auto" && !!query && query.matches);
  function apply() {
    const light = isLight(), root = document.documentElement;
    root.classList.toggle("light", light);
    root.style.colorScheme = light ? "light" : "dark";
    const tag = document.querySelector('meta[name="theme-color"]');
    if (tag) tag.setAttribute("content", light ? "#eef3fa" : "#050d1c");
    document.dispatchEvent(new CustomEvent("themechange", { detail: { light, mode } }));
  }
  function set(next) {
    if (!MODES.includes(next)) return;
    mode = next;
    try { localStorage.setItem(KEY, mode); } catch (e) { /* not saved: still applies for this visit */ }
    apply();
  }
  if (query && query.addEventListener) query.addEventListener("change", () => { if (mode === "auto") apply(); });
  apply();
  return { get mode() { return mode; }, get light() { return isLight(); }, set, cycle() { set(MODES[(MODES.indexOf(mode) + 1) % MODES.length]); } };
})();
