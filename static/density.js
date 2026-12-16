// Compact or comfortable sizes. Compact is the default; the choice is remembered in this browser.
const Density = (() => {
  let choice = "compact";
  try { if (localStorage.getItem("tuxdeck-density") === "comfortable") choice = "comfortable"; } catch { /* storage can be blocked */ }
  const apply = () => {
    document.documentElement.classList.toggle("comfy", choice === "comfortable");
    const button = document.getElementById("density");
    if (button) {
      button.textContent = choice === "comfortable" ? "Comfortable" : "Compact";
      button.setAttribute("aria-pressed", choice === "comfortable");
    }
    window.dispatchEvent(new Event("resize")); // charts and the 3D views measure themselves again
  };
  document.documentElement.classList.toggle("comfy", choice === "comfortable");
  return {
    apply,
    toggle() {
      choice = choice === "comfortable" ? "compact" : "comfortable";
      try { localStorage.setItem("tuxdeck-density", choice); } catch { /* ignore */ }
      apply();
    },
  };
})();
