/* Live broadcast: the theme's colours for the canvases (the activity lanes, the rate, the spot plots, the strands on
 * the stage) and for the 3D stage.
 *
 * The colours live in live.css as custom properties (the --cv-* and --gl-* sets, one per theme); this reads them from
 * the root element with getComputedStyle, keeps them until the theme changes (prefs.js: OSOPrefs.onChange), then
 * tells its listeners so their canvases and the stage are drawn again, in place.
 *
 * ink(rgb): a light's colour as the stage draws it. Its hue is kept; only its value changes, as little as it takes to
 * stand at --gl-min-contrast (WCAG contrast) against --gl-ink-bg: deepened on the light stage (the largest scale
 * <= 1 that reaches it), lifted on the dark one (toward full value, then toward white). Pure presentation: the
 * wavelength a colour stands for is the Engine's mapping (live.js wavelengthRGB).
 * Exposes window.LiveTheme.
 */
(function () {
  'use strict';
  var root = document.documentElement;
  var cache = null, listeners = [];
  var BLENDS = ['lighter', 'source-over', 'screen', 'multiply'];

  // Ratios for the instrument canvases, independent of the optical stage and of layout.
  // Valid profiles replace both themes atomically. The caller may keep editing its own object.
  var instrumentControls = {
    grid: [0.25, 2, 0.01],
    curveWidth: [0.65, 1.6, 0.01],
    curveFill: [0.25, 1.8, 0.01],
    bars: [0.45, 1.3, 0.01],
    historyWidth: [0.65, 1.6, 0.01],
    historyFill: [0.25, 1.8, 0.01],
    flow: [0.25, 1.6, 0.01]
  };
  var controlKeys = Object.keys(instrumentControls), neutral = {};
  controlKeys.forEach(function (k) { Object.freeze(instrumentControls[k]); neutral[k] = 1; });
  Object.freeze(instrumentControls);
  Object.freeze(neutral);
  var profiles = { dark: neutral, light: neutral };
  function validateInstruments(p) {
    if (!p || p.version !== 1 || Object.keys(p).length !== 3) return false;
    return ['dark', 'light'].every(function (theme) {
      var row = p[theme];
      return !!row && typeof row === 'object' && Object.keys(row).length === controlKeys.length &&
        controlKeys.every(function (k) {
          var value = row[k], limits = instrumentControls[k];
          return Number.isFinite(value) && value >= limits[0] && value <= limits[1];
        });
    });
  }
  function setInstruments(p) {
    if (!validateInstruments(p)) return false;
    var current = get(), before = current.instruments;
    profiles = { dark: Object.freeze(Object.assign({}, p.dark)), light: Object.freeze(Object.assign({}, p.light)) };
    current.instruments = profiles[current.name];
    if (controlKeys.some(function (k) { return before[k] !== current.instruments[k]; })) notify('instruments');
    return true;
  }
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
  // a 0..1 triplet (the 3D stage's display colours)
  function unit(cs, name, fallback) {
    var parts = prop(cs, name).split(',');
    if (parts.length !== 3) return fallback;
    var out = [];
    for (var i = 0; i < 3; i++) {
      var v = Number(parts[i]);
      if (!isFinite(v)) return fallback;
      out.push(Math.max(0, Math.min(1, v)));
    }
    return out;
  }
  function positive(cs, name, fallback) {
    var v = parseFloat(prop(cs, name));
    return isFinite(v) && v > 0 ? v : fallback;
  }
  // the 3D stage's colours; the defaults are the dark theme's
  function stage(cs) {
    return {
      paper: number(cs, '--gl-paper', 0) >= 0.5 ? 1 : 0,
      zenith: unit(cs, '--gl-zenith', [0.004, 0.006, 0.011]),
      horizon: unit(cs, '--gl-horizon', [0.028, 0.040, 0.056]),
      floor: unit(cs, '--gl-floor', [0.020, 0.024, 0.030]),
      metal: unit(cs, '--gl-metal', [0.240, 0.262, 0.300]),
      metalDark: unit(cs, '--gl-metal-dark', [0.140, 0.154, 0.180]),
      metalAccent: unit(cs, '--gl-metal-accent', [0.330, 0.355, 0.400]),
      metalRim: unit(cs, '--gl-metal-rim', [0.30, 0.40, 0.50]),
      glass: unit(cs, '--gl-glass', [0.10, 0.17, 0.24]),
      glassRim: unit(cs, '--gl-glass-rim', [0.55, 0.82, 1.0]),
      edge: unit(cs, '--gl-edge', [0.020, 0.026, 0.034]),
      line: unit(cs, '--gl-line', [0.62, 0.86, 1.0]),
      sensor: unit(cs, '--gl-sensor', [0.012, 0.018, 0.028]),
      sensorFrame: unit(cs, '--gl-sensor-frame', [0.25, 0.55, 0.70]),
      reticle: unit(cs, '--gl-reticle', [0.75, 0.90, 1.0]),
      dust: unit(cs, '--gl-dust', [0.55, 0.70, 0.85]),
      glow: unit(cs, '--gl-glow', [0.40, 0.70, 0.90]),
      inkBg: unit(cs, '--gl-ink-bg', [0.028, 0.040, 0.056]),
      minContrast: positive(cs, '--gl-min-contrast', 3)
    };
  }
  // WCAG relative luminance and contrast of 0..1 sRGB colours
  function lin(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
  function luminance(rgb) { return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]); }
  function contrast(a, b) {
    var la = luminance(a), lb = luminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }
  // a colour at the stage's contrast, its hue kept (see the head of this file); 0..1 in and out
  function inkOf(rgb, st) {
    var c = [clamp01(rgb[0]), clamp01(rgb[1]), clamp01(rgb[2])], bg = st.inkBg, want = st.minContrast;
    if (contrast(c, bg) >= want) return c;
    var lo, hi, i, k;
    if (st.paper) {
      // deepen: the largest scale s (0..1) with contrast(s * c) >= want (contrast falls as s grows on paper)
      lo = 0; hi = 1;
      for (i = 0; i < 24; i++) { k = (lo + hi) / 2; if (contrast(scale(c, k), bg) >= want) lo = k; else hi = k; }
      return scale(c, lo);
    }
    // lift: to full value first, then toward white, the least that reaches it
    var top = Math.max(c[0], c[1], c[2]);
    var full = top > 1e-6 ? scale(c, 1 / top) : [1, 1, 1];
    if (contrast(full, bg) >= want) {
      lo = 1; hi = top > 1e-6 ? 1 / top : 1;
      for (i = 0; i < 24; i++) { k = (lo + hi) / 2; if (contrast(scale(c, k), bg) >= want) hi = k; else lo = k; }
      return scale(c, hi);
    }
    lo = 0; hi = 1;
    for (i = 0; i < 24; i++) { k = (lo + hi) / 2; if (contrast(toward(full, k), bg) >= want) hi = k; else lo = k; }
    return toward(full, hi);
  }
  function clamp01(x) { x = Number(x); return isFinite(x) ? Math.max(0, Math.min(1, x)) : 0; }
  function scale(c, k) { return [Math.min(1, c[0] * k), Math.min(1, c[1] * k), Math.min(1, c[2] * k)]; }
  function toward(c, t) { return [c[0] + (1 - c[0]) * t, c[1] + (1 - c[1]) * t, c[2] + (1 - c[2]) * t]; }
  // the defaults are the dark theme's (the page's original colours)
  function read() {
    var cs = window.getComputedStyle(root);
    var name = root.getAttribute('data-os-optics-theme') === 'light' ? 'light' : 'dark';
    return {
      name: name,
      instruments: profiles[name],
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
      spotLift: number(cs, '--cv-spot-lift', 1) >= 0.5,
      stageBlend: blend(cs, '--cv-stage-blend', 'lighter'),
      stageCore: triplet(cs, '--cv-stage-core', [255, 255, 255]),
      stageAlpha: positive(cs, '--cv-stage-alpha', 1),
      stage: stage(cs)
    };
  }
  var inks = Object.create(null);
  function get() { if (!cache) { cache = read(); inks = Object.create(null); } return cache; }
  function ink(rgb) {
    var st = get().stage, key = rgb[0] + ',' + rgb[1] + ',' + rgb[2];
    return (inks[key] || (inks[key] = inkOf(rgb, st))).slice();
  }
  // a seat's colour mixed toward the theme's base: unchanged (the same array) where the theme keeps it whole
  function mix(rgb, k) {
    if (k >= 1) return rgb;
    var b = get().seatBase;
    return [Math.round(rgb[0] * k + b[0] * (1 - k)), Math.round(rgb[1] * k + b[1] * (1 - k)),
            Math.round(rgb[2] * k + b[2] * (1 - k))];
  }

  window.LiveTheme = {
    get: get,
    instrumentControls: instrumentControls,
    validateInstruments: validateInstruments,
    setInstruments: setInstruments,
    name: function () { return get().name; },
    // a seat's colour for a line or a band, and for a label
    seat: function (rgb) { return mix(rgb, get().seatK); },
    seatText: function (rgb) { return mix(rgb, get().seatTextK); },
    // a light's colour on the stage (0..1), and the same for a 0..255 colour (the strands)
    ink: ink,
    ink255: function (rgb) {
      var c = ink([rgb[0] / 255, rgb[1] / 255, rgb[2] / 255]);
      return [Math.round(c[0] * 255), Math.round(c[1] * 255), Math.round(c[2] * 255)];
    },
    contrast: contrast,
    onChange: function (fn) { if (typeof fn === 'function') listeners.push(fn); }
  };
  function notify(reason) {
    for (var i = 0; i < listeners.length; i++) { try { listeners[i](get().name, reason); } catch (e) { /* a listener's error */ } }
  }
  function changed() { cache = null; notify('theme'); }
  if (window.OSOPrefs) window.OSOPrefs.onChange(function (kind) { if (kind === 'theme') changed(); });
})();
