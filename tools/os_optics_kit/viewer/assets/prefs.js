/* OS Optics Viewer: appearance and language preferences, shared by the classic and the Live page.
 *
 * Loaded first in the head, as a blocking script, so the page's first paint already has its theme and language
 * (no flash of the wrong theme). Two sources decide them:
 *
 *   standalone  the user's choice in this browser (localStorage, kept across restarts), "system" by default:
 *               the theme then follows prefers-color-scheme and the language navigator.languages, live.
 *   embedded    the host (the OS Optics workbench) is the authority: what it sends over the authenticated bridge
 *               (os-optics.theme, os-optics.locale; see embed-bridge.js) wins and is never stored, so the
 *               standalone choice in the same browser stays the user's own. Until the host speaks, the page
 *               follows the system, which is what the host follows by default too.
 *
 * A ?lang=en|zh query (the classic page's documented override) wins over the stored choice until the user picks a
 * language on the page; the host's value wins over both.
 *
 * The page reads OSOPrefs.theme.resolved() ("light" | "dark") and OSOPrefs.locale.resolved() ("en" | "zh-CN"),
 * and hears changes as the DOM events "os-optics:prefs" ({kind, value}). <html> carries data-os-optics-theme,
 * the color-scheme and lang. Light and Dark each theme the whole page (the classic page passes the theme on to its
 * engine frames), so the color-scheme always follows the resolved theme.
 *
 * Embedded, <html> also carries data-host-pending="1" from the start until the host's first theme arrives (at most
 * HOST_WAIT_MS): a page can hold its first paint on it, so a host set to another theme than the system's does not
 * show the system's theme for a moment after every load (the host speaks only after the authenticated handshake).
 *
 * The layout (the Live page's, read by live.css / live-workspace.css / live.js) is decided here too, before the first
 * paint: <html data-os-optics-layout="workspace|presentation">. Standalone, the page is the presentation (the
 * broadcast look). Embedded, the host chooses; until it does, the page is the engineering workspace (the optical
 * model and the design controls first, diagnostics on demand). The host names the layout over the authenticated
 * bridge (os-optics.layout, which embed-bridge.js turns into the DOM event "os-optics:layout" {layout}); like the
 * theme it is the host's and never stored. Embedded, <html> also carries data-os-optics-embedded="1" (the page
 * renders no links that leave the workbench). A page that takes the host's layout (<html data-os-optics-layouts>, the
 * Live page) keeps data-host-pending until the host's layout too has arrived (the workbench sends it right after the
 * theme), a short grace at most after the theme: a host that chose the presentation shows no workspace first.
 */
(function () {
  'use strict';
  if (window.OSOPrefs) return;
  var root = document.documentElement;
  var KEYS = {theme: 'os-optics.viewer.theme', locale: 'os-optics.viewer.locale'};
  var CHOICES = {theme: ['system', 'light', 'dark'], locale: ['system', 'en', 'zh-CN']};
  var embedded = false;
  try { embedded = window.parent !== window; } catch (e) { embedded = true; }
  var host = {theme: null, locale: null};
  // embedded: how long a page may hold its first paint for the host's theme (a host that never sends one, or a
  // handshake that fails, costs at most this once per load)
  var HOST_WAIT_MS = 1500;
  // a page that takes the host's layout (the Live page: <html data-os-optics-layouts>) holds for it too, so a host that
  // chose the presentation for this workspace does not show the workspace for a moment on every load. The workbench
  // sends the layout right after the theme, after the same proof; a host that sends no layout (an older workbench)
  // costs LAYOUT_GRACE_MS once the theme is in, never more than HOST_WAIT_MS in all.
  var LAYOUT_GRACE_MS = 250;
  var wantsLayout = embedded && root.hasAttribute('data-os-optics-layouts');
  var heard = {theme: false, layout: !wantsLayout}, graceAt = 0;
  function release() { root.removeAttribute('data-host-pending'); }
  function heardFromHost(kind) {
    heard[kind] = true;
    if (heard.theme && heard.layout) { release(); return; }
    if (heard.theme && !graceAt) graceAt = window.setTimeout(release, LAYOUT_GRACE_MS);
  }
  if (embedded) {
    root.setAttribute('data-host-pending', '1');
    window.setTimeout(release, HOST_WAIT_MS);
  }
  // the page hides its own preference controls while a host decides (no second settings panel)
  var listeners = [];

  function read(kind) {
    if (embedded) return 'system';
    try {
      var v = window.localStorage.getItem(KEYS[kind]);
      return CHOICES[kind].indexOf(v) >= 0 ? v : 'system';
    } catch (e) { return 'system'; }
  }
  var pref = {theme: read('theme'), locale: read('locale')};

  var dark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function systemTheme() { return dark && dark.matches ? 'dark' : 'light'; }
  function systemLocale() {
    var langs = (navigator.languages && navigator.languages.length) ? navigator.languages : [navigator.language || 'en'];
    for (var i = 0; i < langs.length; i++) {
      var l = String(langs[i] || '').toLowerCase();
      if (l.indexOf('zh') === 0) return 'zh-CN';
      if (l.indexOf('en') === 0) return 'en';
    }
    return 'en';
  }
  var queryLocale = null;
  try {
    var q = new URLSearchParams(window.location.search).get('lang');
    queryLocale = q === 'zh' || q === 'zh-CN' ? 'zh-CN' : q === 'en' ? 'en' : null;
  } catch (e) { /* no URLSearchParams */ }

  function resolved(kind) {
    if (host[kind]) return host[kind];
    if (kind === 'locale' && queryLocale) return queryLocale;
    var p = pref[kind];
    if (p !== 'system') return p;
    return kind === 'theme' ? systemTheme() : systemLocale();
  }

  var applied = {theme: null, locale: null};
  function apply(kind) {
    var v = resolved(kind);
    if (kind === 'theme') {
      root.setAttribute('data-os-optics-theme', v);
      root.style.colorScheme = v;
    } else {
      root.setAttribute('lang', v);
    }
    if (applied[kind] === v) return;
    var first = applied[kind] === null;
    applied[kind] = v;
    if (first) return;
    for (var i = 0; i < listeners.length; i++) { try { listeners[i](kind, v); } catch (e) { /* a listener's error */ } }
    try { window.dispatchEvent(new CustomEvent('os-optics:prefs', {detail: {kind: kind, value: v}})); } catch (e) { /* old */ }
  }

  function api(kind) {
    return {
      resolved: function () { return resolved(kind); },
      pref: function () { return pref[kind]; },
      choices: function () { return CHOICES[kind].slice(); },
      // the standalone user's choice: stored, and ignored while the host decides
      set: function (v) {
        if (CHOICES[kind].indexOf(v) < 0) return false;
        pref[kind] = v;
        if (kind === 'locale') queryLocale = null;   // the user's own choice outlives the page's ?lang=
        if (!embedded) { try { window.localStorage.setItem(KEYS[kind], v); } catch (e) { /* private mode */ } }
        apply(kind);
        return true;
      },
      // the host's value (the authenticated bridge only): never stored
      host: function (v) {
        if (kind === 'theme' && v !== 'light' && v !== 'dark') return false;
        if (kind === 'locale' && v !== 'en' && v !== 'zh-CN') return false;
        host[kind] = v;
        root.setAttribute('data-host-prefs', '1');   // the host decides: the page's own controls step aside
        apply(kind);
        if (kind === 'theme') heardFromHost('theme');
        return true;
      },
      hostValue: function () { return host[kind]; },
      hostControlled: function () { return host[kind] !== null || embedded; }
    };
  }

  // the layout: embedded opens as the workspace, standalone as the presentation; the host's choice (the bridge's
  // os-optics:layout event) wins while it embeds the page
  var LAYOUTS = ['workspace', 'presentation'];
  var layout = embedded ? 'workspace' : 'presentation';
  if (embedded) root.setAttribute('data-os-optics-embedded', '1');
  root.setAttribute('data-os-optics-layout', layout);
  function setLayout(v) {
    if (LAYOUTS.indexOf(v) < 0) return false;
    if (v === layout) return true;
    layout = v;
    root.setAttribute('data-os-optics-layout', v);
    for (var i = 0; i < listeners.length; i++) { try { listeners[i]('layout', v); } catch (e) { /* a listener's error */ } }
    try { window.dispatchEvent(new CustomEvent('os-optics:prefs', {detail: {kind: 'layout', value: v}})); } catch (e) { /* old */ }
    return true;
  }
  window.addEventListener('os-optics:layout', function (e) {
    var d = e && e.detail;
    if (embedded && d && typeof d === 'object' && setLayout(d.layout)) heardFromHost('layout');
  });

  window.OSOPrefs = {
    theme: api('theme'),
    locale: api('locale'),
    layout: {
      resolved: function () { return layout; },
      choices: function () { return LAYOUTS.slice(); },
      // the host's choice (embedded only; the bridge's os-optics:layout event calls this too): never stored
      host: function (v) {
        if (!embedded || !setLayout(v)) return false;
        heardFromHost('layout');
        return true;
      }
    },
    embedded: function () { return embedded; },
    onChange: function (fn) { if (typeof fn === 'function') listeners.push(fn); }
  };

  if (dark) {
    var onSystem = function () { apply('theme'); };
    if (dark.addEventListener) dark.addEventListener('change', onSystem); else if (dark.addListener) dark.addListener(onSystem);
  }
  window.addEventListener('languagechange', function () { apply('locale'); });
  // another tab of the standalone Viewer changed the stored choice
  window.addEventListener('storage', function (e) {
    if (embedded) return;
    if (e.key === KEYS.theme) { pref.theme = read('theme'); apply('theme'); }
    if (e.key === KEYS.locale) { pref.locale = read('locale'); apply('locale'); }
  });
  apply('theme');
  apply('locale');
})();
