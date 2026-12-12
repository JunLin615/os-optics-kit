/* Live broadcast: the theme's colours for the canvases (the activity lanes, the rate, the spot plots).
 *
 * The colours live in live.css as custom properties (the --cv-* set, one per theme); this reads them from the root
 * element with getComputedStyle, keeps them until the theme changes (prefs.js: OSOPrefs.onChange), then tells its
 * listeners so their canvases are drawn again. The stage's strands (live-flows.js) and the 3D bench draw light on the
 * dark stage, which is dark in both themes: they keep their own colours.
 * Exposes window.LiveTheme.
 */
(function () {
  'use strict';
  var root = document.documentElement;
  var cache = null, listeners = [];
  var BLENDS = ['lighter', 'source-over', 'screen', 'multiply'];

  function prop(cs, name) { return String(cs.getPropertyValue(name) || '').trim(); }
  function triplet(cs, name, fallback) {
    var parts = prop(cs, name).split(',');
    if (parts.length !== 3) return fallback;
    var out = [];
    for (var i = 0; i < 3; i++) {
      var v = Number(parts[i]);
      if (!isFinite(v)) return fallback;
      out.push(Math.max(0, Math.min(255, Math.round(v))));
    }
    return out;
  }
  function number(cs, name, fallback) {
    var v = parseFloat(prop(cs, name));
    return isFinite(v) ? Math.max(0, Math.min(1, v)) : fallback;
  }
  function blend(cs, name, fallback) {
    var v = prop(cs, name);
    return BLENDS.indexOf(v) >= 0 ? v : fallback;
  }
  // the defaults are the dark theme's (the page's original colours)
  function read() {
    var cs = window.getComputedStyle(root);
    return {
      name: root.getAttribute('data-os-optics-theme') === 'light' ? 'light' : 'dark',
      blend: blend(cs, '--cv-blend', 'lighter'),
      grid: triplet(cs, '--cv-grid', [150, 190, 220]),
      ink: triplet(cs, '--cv-ink', [230, 240, 248]),
      hot: triplet(cs, '--cv-hot', [255, 255, 255]),
      slot: triplet(cs, '--cv-slot', [150, 200, 235]),
      scale: triplet(cs, '--cv-scale', [170, 205, 230]),
      seatK: number(cs, '--cv-seat', 1),
      seatTextK: number(cs, '--cv-seat-text', 1),
      seatBase: triplet(cs, '--cv-seat-base', [0, 0, 0]),
      spotBlend: blend(cs, '--cv-spot-blend', 'screen'),
      spotRing: triplet(cs, '--cv-spot-ring', [150, 200, 235]),
      spotRms: triplet(cs, '--cv-spot-rms', [220, 235, 250]),
      spotLift: number(cs, '--cv-spot-lift', 1) >= 0.5
    };
  }
  function get() { return cache || (cache = read()); }
  // a seat's colour mixed toward the theme's base: unchanged (the same array) where the theme keeps it whole
  function mix(rgb, k) {
    if (k >= 1) return rgb;
    var b = get().seatBase;
    return [Math.round(rgb[0] * k + b[0] * (1 - k)), Math.round(rgb[1] * k + b[1] * (1 - k)),
            Math.round(rgb[2] * k + b[2] * (1 - k))];
  }

  window.LiveTheme = {
    get: get,
    name: function () { return get().name; },
    // a seat's colour for a line or a band, and for a label
    seat: function (rgb) { return mix(rgb, get().seatK); },
    seatText: function (rgb) { return mix(rgb, get().seatTextK); },
    onChange: function (fn) { if (typeof fn === 'function') listeners.push(fn); }
  };
  function changed() {
    cache = null;
    for (var i = 0; i < listeners.length; i++) { try { listeners[i](get().name); } catch (e) { /* a listener's error */ } }
  }
  if (window.OSOPrefs) window.OSOPrefs.onChange(function (kind) { if (kind === 'theme') changed(); });
})();
