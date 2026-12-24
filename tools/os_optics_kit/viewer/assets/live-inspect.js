/* OS Optics Live: Inspect inside the page (window.OSOpticsInspect).
 *
 * The inspection (audit) page of a design-tree node (/audit?node=<id>), of one attempt (/audit?stream=<key>) or of
 * what is on air opens INSIDE the Live page, as a same-origin overlay panel: an <iframe> of that /audit URL from the
 * Viewer's own origin over the Live app, with a visible "Back to Live" control and Escape. The Live document is never
 * unloaded, so its selection, camera, AUTO, open trees, example, SSE channel and the host's authentication of the
 * page (embed-bridge.js) all stay as they were, and the workbench's frame never reloads.
 *
 *   embedded    (framed by the workbench) every Inspect link (design-tree row, tree detail and its attempt links,
 *               version-tree attempt and node links) opens here: links carry no target, a click of any kind (plain,
 *               modified or middle) never asks for a new window, and links to other sites (GitHub, the website) are
 *               not shown at all. The workbench frame has no popups, so a new-tab link could only open nothing.
 *   standalone  (a browser tab) the links keep opening the audit page in a new tab; keyboard A opens the overlay.
 *
 * The overlay frame is same-origin: the page passes its resolved theme and language on to it
 * (OSOPrefs.theme.host / locale.host in the frame, the way the classic page themes its engine frames) when it loads and
 * whenever they change here, so it is never shown in another theme or language than the page around it. The audit page
 * finds this API through window.parent (viewer.js): it takes the theme and language at its start, shows its own
 * "Back to Live" control that calls close(), and makes Escape close the overlay instead of leaving the page; once it
 * has (attached()), the overlay's own bar steps aside so there is one Back control on screen. An audit page that
 * cannot start (a JSON error, a slow load) leaves the overlay's bar and its Back in place.
 *
 * The frame is sandboxed like the workbench's own (scripts and same origin, no popups, no top navigation, no forms),
 * plus downloads, so the audit page's own downloads (the 3D view's Save PNG) work in it as they do in a tab of their
 * own. Inside the workbench, whose frame has no downloads, the 3D view's Save PNG goes to this page's embed bridge
 * instead (engine-save.js), which sends it to the host (os-optics.download). It carries no secret (only the node id or attempt key
 * in its query) and is removed on close (its event stream ends). Only same-origin /audit URLs open; anything else is
 * refused.
 *
 * Escape closes the overlay wherever the keyboard is: on the Live page, in the audit page (viewer.js), in the audit
 * page's 3D view frames (viewer.js passes theirs on) and in a document that is not an audit page at all (an error
 * answer: its key presses are heard here).
 *
 * API: open(url, {opener}) -> bool, close(), isOpen(), url(), embedded(), link(a, url), owns(frameElement),
 * attached(document), escapeIn(window), prefs() -> {theme, locale}, sandbox(), state().
 */
(function () {
  'use strict';
  if (window.OSOpticsInspect) return;
  var STR = {
    en: {
      back: 'Back to Live', backTitle: 'Back to Live (Esc)', dialog: 'Inspect', loading: 'Loading…',
      node: 'Inspect · node {id}', stream: 'Audit · {key}', latest: 'Inspect · on air', frame: 'Inspection page'
    },
    'zh-CN': {
      back: '返回实时视图', backTitle: '返回实时视图（Esc）', dialog: '检查', loading: '正在加载…',
      node: '检查 · 节点 {id}', stream: '审核 · {key}', latest: '检查 · 直播中', frame: '检查页面'
    }
  };
  var P = window.OSOPrefs || null;
  function locale() {
    var l = P ? P.locale.resolved() : (document.documentElement.getAttribute('lang') || 'en');
    return l === 'zh-CN' ? 'zh-CN' : 'en';
  }
  function theme() {
    var t = P ? P.theme.resolved() : document.documentElement.getAttribute('data-os-optics-theme');
    return t === 'dark' ? 'dark' : 'light';
  }
  function S(key, vars) {
    var s = (STR[locale()] || STR.en)[key] || STR.en[key] || key;
    return s.replace(/\{(\w+)\}/g, function (m, k) { return vars && k in vars ? vars[k] : m; });
  }
  var embedded = false;
  try { embedded = P ? P.embedded() : window.parent !== window; } catch (e) { embedded = true; }

  (function () {   // its styles: a style sheet of the page's own (the CSP is style-src 'self', never inline)
    var link = document.createElement('link');
    link.rel = 'stylesheet'; link.href = '/assets/live-inspect.css';
    document.head.appendChild(link);
  })();

  // ------------------------------------------------------------------------------------------- the URL it opens
  // only this origin's /audit page, with its node or stream query (nothing else is ever framed)
  function auditUrl(url) {
    var u;
    try { u = new URL(String(url), location.href); } catch (e) { return null; }
    if (u.origin !== location.origin || u.pathname !== '/audit' || u.username || u.password) return null;
    var q = new URLSearchParams(u.search), out = new URLSearchParams();
    if (q.get('node')) {
      out.set('node', q.get('node'));
      // a tree node's scope key travels with it (the server refuses the page outside that scope)
      ['scope', 'design', 'session'].forEach(function (k) { if (q.get(k)) out.set(k, q.get(k)); });
      q.getAll('lineage').forEach(function (v) { out.append('lineage', v); });
    } else if (q.get('stream')) out.set('stream', q.get('stream'));
    var s = out.toString();
    return '/audit' + (s ? '?' + s : '');
  }
  function titleFor(url) {
    var q = new URLSearchParams(url.split('?')[1] || '');
    if (q.get('node')) return S('node', { id: q.get('node').slice(0, 12) });
    if (q.get('stream')) return S('stream', { key: q.get('stream') });
    return S('latest');
  }

  // ------------------------------------------------------------------------------------------- the overlay
  // the workbench frame's own flags (no popups, no top navigation, no forms) and downloads (the audit page's Save PNG)
  var SANDBOX = 'allow-scripts allow-same-origin allow-downloads';
  var ui = null, current = null, opener = null, attachedDoc = null, appEl = null, appWasInert = false;
  function build() {
    if (ui) return ui;
    var root = document.createElement('div');
    root.id = 'inspect';
    root.className = 'oso-inspect';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.hidden = true;
    var bar = document.createElement('div');
    bar.className = 'oi-bar';
    var back = document.createElement('button');
    back.type = 'button';
    back.className = 'oi-back oso-back-live';
    back.addEventListener('click', function () { close(); });
    var title = document.createElement('span');
    title.className = 'oi-title';
    title.id = 'inspect-title';
    root.setAttribute('aria-labelledby', 'inspect-title');
    var loading = document.createElement('span');
    loading.className = 'oi-loading';
    bar.appendChild(back); bar.appendChild(title); bar.appendChild(loading);
    var body = document.createElement('div');
    body.className = 'oi-body';
    root.appendChild(bar); root.appendChild(body);
    document.body.appendChild(root);
    ui = { root: root, bar: bar, back: back, title: title, loading: loading, body: body, frame: null };
    relabel();
    return ui;
  }
  function relabel() {
    if (!ui) return;
    ui.back.textContent = '← ' + S('back');
    ui.back.title = S('backTitle');
    ui.root.setAttribute('aria-label', S('dialog'));
    ui.loading.textContent = S('loading');
    if (current) ui.title.textContent = titleFor(current);
    if (ui.frame) ui.frame.title = S('frame');
  }
  // the frame's own preferences: this page's resolved theme and language, as its host (never stored there)
  function relay() {
    var w = null;
    try { w = ui && ui.frame ? ui.frame.contentWindow : null; } catch (e) { w = null; }
    if (!w) return;
    try {
      if (w.OSOPrefs) { w.OSOPrefs.theme.host(theme()); w.OSOPrefs.locale.host(locale()); }
    } catch (e) { /* the frame is between documents */ }
  }
  function frameIsAttached() {
    try { return !!(ui && ui.frame && attachedDoc && ui.frame.contentDocument === attachedDoc); } catch (e) { return false; }
  }
  function syncAttached() {
    if (!ui) return;
    var on = frameIsAttached();
    ui.root.classList.toggle('oi-attached', on);
    // the frame's own Back takes over: focus follows it there rather than staying on a control that steps aside
    if (on && document.activeElement === ui.back) {
      try {
        var b = attachedDoc.getElementById('btn-back-live');
        ui.frame.focus();
        if (b) b.focus();
      } catch (e) { /* the frame went away */ }
    }
  }
  function open(url, opts) {
    var target = auditUrl(url);
    if (!target) return false;
    build();
    var wasOpen = isOpen();
    var o = (opts && opts.opener) || document.activeElement;
    if (!wasOpen) opener = o && o !== document.body ? o : null;
    current = target;
    attachedDoc = null;
    if (ui.frame) ui.frame.remove();
    var f = document.createElement('iframe');
    f.className = 'oi-frame';
    f.setAttribute('sandbox', SANDBOX);
    f.setAttribute('referrerpolicy', 'no-referrer');
    f.title = S('frame');
    f.addEventListener('load', function () {
      if (ui.frame !== f) return;
      ui.root.classList.remove('oi-wait');
      relay();
      syncAttached();
      escapeIn(f.contentWindow);
    });
    ui.frame = f;
    ui.root.classList.add('oi-wait');
    ui.root.classList.remove('oi-attached');
    ui.body.appendChild(f);
    f.src = target;
    ui.title.textContent = titleFor(target);
    ui.root.hidden = false;
    document.documentElement.setAttribute('data-oso-inspect', 'open');
    appEl = appEl || document.getElementById('live-app');
    if (appEl && !wasOpen) { appWasInert = !!appEl.inert; appEl.inert = true; }
    ui.back.focus();
    emit('os-optics:inspect', { open: true, url: target });
    return true;
  }
  function close() {
    if (!isOpen()) return false;
    var f = ui.frame;
    ui.frame = null;
    if (f) f.remove();   // its page and event stream end with it
    ui.root.hidden = true;
    ui.root.classList.remove('oi-attached', 'oi-wait');
    current = null; attachedDoc = null;
    document.documentElement.removeAttribute('data-oso-inspect');
    if (appEl) appEl.inert = appWasInert;
    var back = opener;
    opener = null;
    // focus goes back to what opened it; a list drawn again since then has an equal link in its place
    if (back && !back.isConnected && back.getAttribute && back.getAttribute('href')) {
      var same = document.querySelectorAll('a[data-oso-inspect]');
      var twin = null;
      for (var i = 0; i < same.length && !twin; i++) {
        if (same[i].getAttribute('href') === back.getAttribute('href') && same[i].className === back.className) twin = same[i];
      }
      back = twin;
    }
    if (back && back.isConnected && typeof back.focus === 'function') { try { back.focus({ preventScroll: true }); } catch (e) { /* gone */ } }
    // nothing to return to (keyboard A): the page itself keeps the keyboard, not the window around it (the closed
    // frame had it), so its keys work again at once
    if (!back || document.activeElement !== back) { try { window.focus(); } catch (e) { /* not allowed */ } }
    emit('os-optics:inspect', { open: false });
    return true;
  }
  function isOpen() { return !!(ui && !ui.root.hidden && current); }
  // Escape in a document of the frame (or of a frame inside it) closes the overlay, unless that document used the key
  // itself (a menu of its own, full screen)
  function escapeIn(w) {
    try {
      if (!w || w.__osoInspectEscape) return;
      w.__osoInspectEscape = true;
      w.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape' || e.defaultPrevented) return;
        try { if (w.document.fullscreenElement) return; } catch (x) { /* gone */ }
        e.preventDefault();
        close();
      });
    } catch (e) { /* the frame went away */ }
  }
  function emit(name, detail) {
    try { window.dispatchEvent(new CustomEvent(name, { detail: detail })); } catch (e) { /* a listener's error */ }
  }

  // ------------------------------------------------------------------------------------------- links
  // an Inspect link: embedded, no target (it opens here); standalone, a new tab as before
  function link(a, url) {
    var target = auditUrl(url);
    if (!a || !target) return;
    a.href = target;
    a.setAttribute('data-oso-inspect', '');
    if (embedded) { a.removeAttribute('target'); a.removeAttribute('rel'); }
    else { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
  }
  function offsite(a) {
    var href = a.getAttribute('href');
    if (!href) return false;
    try { return new URL(href, location.href).origin !== location.origin; } catch (e) { return true; }
  }
  // embedded: links to other sites are not shown (the workbench frame cannot open them); a separator before one goes too
  function hideOffsite(scope) {
    if (!embedded) return;
    var list = (scope || document).querySelectorAll('a[href]');
    for (var i = 0; i < list.length; i++) {
      var a = list[i];
      if (!offsite(a)) continue;
      a.removeAttribute('href'); a.removeAttribute('target'); a.removeAttribute('rel');
      a.hidden = true; a.inert = true;
      a.setAttribute('data-oso-offsite', '');
      a.style.display = 'none';
      var dot = a.previousElementSibling;
      if (dot && /(^|\s)brand-dot(\s|$)/.test(dot.className)) dot.style.display = 'none';
    }
  }
  hideOffsite(document);
  function onActivate(e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    if (a.hasAttribute('data-oso-inspect')) {
      if (!embedded) return;   // standalone: the browser opens its new tab
      e.preventDefault();
      if (e.type === 'click' && e.button === 0) open(a.getAttribute('href'), { opener: a });
      return;
    }
    if (embedded && offsite(a)) e.preventDefault();   // never a new window from the framed page
  }
  document.addEventListener('click', onActivate);
  document.addEventListener('auxclick', onActivate);

  // ------------------------------------------------------------------------------------------- keys and pointer
  // while it is open: Escape closes it, and the Live page's own keys (A, D, H, F, Escape) and outside-click closing of the
  // open trees stay with the Live page (a press on the overlay is not "outside" a tree: the tree stays open behind it)
  window.addEventListener('keydown', function (e) {
    if (!isOpen()) return;
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    e.stopPropagation();
  }, true);
  window.addEventListener('pointerdown', function (e) {
    if (isOpen() && ui.root.contains(e.target)) e.stopPropagation();
  }, true);
  // a bundled example shown by the host takes the stage, and so does a selection of the project's own from the host
  // (a node, an attempt, a case or AUTO; the focus context alone does not): the overlay steps aside for them
  window.addEventListener('os-optics:example', function () { close(); });
  window.addEventListener('os-optics:select', function (e) {
    var d = e && e.detail;
    if (d && (d.node_id || d.attempt || d['case'] || d.auto)) close();
  });

  // the page's theme or language changed: the overlay and its frame follow in place
  if (P && P.onChange) P.onChange(function () { relabel(); relay(); });
  if (window.LT && window.LT.onChange) window.LT.onChange(function () { relabel(); });

  window.OSOpticsInspect = {
    open: open,
    close: close,
    isOpen: isOpen,
    url: function () { return current; },
    embedded: function () { return embedded; },
    link: link,
    hideOffsite: hideOffsite,
    escapeIn: escapeIn,
    owns: function (frameEl) { return !!(ui && frameEl && ui.frame === frameEl); },
    // the audit page in the frame has its own Back control now
    attached: function (doc) {
      try { if (!ui || !ui.frame || ui.frame.contentDocument !== doc) return false; } catch (e) { return false; }
      attachedDoc = doc;
      syncAttached();
      return true;
    },
    prefs: function () { return { theme: theme(), locale: locale() }; },
    sandbox: function () { return SANDBOX; },
    state: function () {
      return { open: isOpen(), url: current, attached: frameIsAttached(), embedded: embedded,
               barShown: !!(ui && !ui.root.hidden && !frameIsAttached()) };
    }
  };
})();
