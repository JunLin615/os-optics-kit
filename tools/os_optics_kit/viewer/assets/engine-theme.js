/* Loaded in the head of every /engine-view/<snapshot_id>/ page, before the engine's stylesheet: the engine frame of the
 * classic (audit) page starts in the page's resolved theme, so its first paint is never the other theme.
 *
 * Contract Kit -> engine frame: <html data-os-optics-theme="light|dark">, set here before the first paint and by the
 * classic page (viewer.js) on every theme change, in place. An engine that themes itself observes the attribute,
 * declares window.__opensciViewer.themeSupport === 1 and marks <html data-os-optics-theme-applied> once its 3D scene
 * follows it. With an engine that does not, engine-theme.css themes the engine's panels and the 3D scene keeps the
 * scene document's own backdrop. Exported figures (the engine's Save PNG) never follow the theme.
 *
 * The theme comes from the hosting Kit page (same origin; prefs.js decides it there: the host workbench, the stored
 * choice or the system). An engine page opened on its own follows the standalone Viewer's stored choice, else the
 * system, live; framed by a page of another origin, the system (a host's theme reaches the Kit page only).
 */
(function () {
  "use strict";
  var KEY = "os-optics.viewer.theme";
  var root = document.documentElement;
  var media = null;
  try { media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null; } catch (e) { media = null; }
  var framed = true;
  try { framed = window.parent !== window; } catch (e) { framed = true; }

  function valid(v) {
    return v === "light" || v === "dark" ? v : null;
  }

  function system() {
    return media && media.matches ? "dark" : "light";
  }

  function resolve() {
    if (framed) {
      try {
        var prefs = window.parent.OSOPrefs;
        var page = prefs && prefs.theme && valid(prefs.theme.resolved());
        if (page) return page;
      } catch (e) { /* a parent on another origin */ }
      return system();
    }
    try {
      var stored = valid(window.localStorage.getItem(KEY));
      if (stored) return stored;
    } catch (e) { /* storage blocked */ }
    return system();
  }

  function apply() {
    var v = resolve();
    if (root.getAttribute("data-os-optics-theme") !== v) root.setAttribute("data-os-optics-theme", v);
  }

  apply();
  if (!framed) {
    // on its own: the system and the standalone Viewer's other tabs change it; framed, the Kit page sets it
    if (media) {
      if (media.addEventListener) media.addEventListener("change", apply);
      else if (media.addListener) media.addListener(apply);
    }
    window.addEventListener("storage", function (e) { if (e.key === KEY) apply(); });
  }
})();
