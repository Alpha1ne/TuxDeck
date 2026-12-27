// Registers the service worker so TuxDeck can be installed as an app.
// Browsers only allow this on a trusted HTTPS address (or localhost); on a
// self-signed certificate the call simply fails and the dashboard works as before.
(function () {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return;
  window.addEventListener("load", function () {
    navigator.serviceWorker.register("/sw.js", {scope: "/"}).catch(function () {});
  });
})();
