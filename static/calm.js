// One switch for all motion: the system "reduce motion" setting, or the Motion button in the header.
const Calm = (() => {
  const query = matchMedia("(prefers-reduced-motion: reduce)");
  const listeners = [];
  let manual = null;
  try { manual = localStorage.getItem("tuxdeck-motion"); } catch { /* storage can be blocked */ }
  const still = () => (manual === "off" ? true : manual === "on" ? false : query.matches);
  const apply = () => {
    document.documentElement.classList.toggle("calm", still());
    listeners.forEach((listener) => listener());
  };
  query.addEventListener("change", apply);
  return {
    still,
    apply,
    watch: (listener) => listeners.push(listener),
    toggle() {
      manual = still() ? "on" : "off";
      try { localStorage.setItem("tuxdeck-motion", manual); } catch { /* ignore */ }
      apply();
    },
  };
})();
