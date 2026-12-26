// Runs synchronously in <head>. Reads the tokens the app resolved last time and applies them before first paint.
(function () {
  try {
    var raw = localStorage.getItem("ledger.boot");
    if (!raw) return;
    var boot = JSON.parse(raw);
    var dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    var set = boot.mode === "system" ? (dark ? boot.dark : boot.light) : boot.mode === "dark" ? boot.dark : boot.light;
    var root = document.documentElement;
    for (var k in set.vars) if (/^--[a-z0-9-]+$/.test(k)) root.style.setProperty(k, String(set.vars[k]));
    for (var a in boot.attrs) if (/^data-[a-z-]+$/.test(a)) root.setAttribute(a, String(boot.attrs[a]));
    root.setAttribute("data-scheme", set.scheme);
    root.style.colorScheme = set.scheme;
  } catch (e) { /* fall back to CSS defaults */ }
})();
