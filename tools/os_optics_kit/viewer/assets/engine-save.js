/* Loaded by every /engine-view/<snapshot_id>/ page, after engine-boot.js: a download the engine's page starts (its
 * Save PNG: a link with a `download` name, clicked) goes to the host when the Viewer is embedded. The workbench frames
 * the Viewer without downloads, so the page's own download would save nothing there; the nearest page of this origin
 * that runs the embed bridge (the audit page or the Live page around the Inspect overlay: embed-bridge.js) sends it to
 * the host, which saves it (os-optics.download). When no such page is there (standalone, a tab of its own) or it does
 * not take the file (also when it finds so only after reading a blob: URL), the page's own download runs as before. It
 * changes nothing else.
 */
(function () {
  "use strict";
  // the embed bridge of the nearest window of this origin up the frames (none past another origin)
  function bridge() {
    var w = window;
    for (var i = 0; i < 8; i++) {
      try {
        var b = w.__osOpticsEmbed;
        if (b && typeof b.download === "function") return b;
        if (w.parent === w) return null;
        void w.parent.location.href;   // another origin up there: its windows are not this Viewer's
      } catch (e) {
        return null;
      }
      w = w.parent;
    }
    return null;
  }
  var click = HTMLAnchorElement.prototype.click;
  // links whose own download runs now (the bridge took a blob: URL, then found the file was not one the host takes)
  var native = typeof WeakSet === "function" ? new WeakSet() : null;
  function ownDownload(a) {
    if (!native) return;
    native.add(a);
    try { click.call(a); } finally { native.delete(a); }
  }
  function handOff(a) {
    var name = a.getAttribute("download"), href = a.getAttribute("href");
    if (name === null || !href || (native && native.has(a))) return false;
    var b = bridge();
    if (!b) return false;
    try {
      return b.download({ filename: name || href.split(/[?#]/)[0].split("/").pop(), url: a.href,
                          fallback: function () { ownDownload(a); } }) === true;
    } catch (e) {
      return false;
    }
  }
  // a link clicked from script (the engine's Save PNG makes one and clicks it, never adding it to the page)
  HTMLAnchorElement.prototype.click = function () {
    if (this.hasAttribute("download") && handOff(this)) return undefined;
    return click.apply(this, arguments);
  };
  // a link of the page, clicked by the user
  document.addEventListener("click", function (event) {
    var t = event.target, a = t && t.closest ? t.closest("a[download]") : null;
    if (a && !event.defaultPrevented && handOff(a)) event.preventDefault();
  }, true);
})();
