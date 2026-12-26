/* OS Optics Viewer: the parent-window bridge of an embedded Viewer (`view --embed`, protocol v1).
 *
 * Served only in embedded mode, at the end of the head of the Viewer's own pages (after prefs.js), and inert when the
 * page is not framed.
 * Every message is accepted only from window.parent, from an origin that matches an approved parent origin of
 * /api/embed/config (and, where the browser reports it, the frame's actual ancestor origin); an opaque "null"
 * origin and the Viewer's own origin never are.
 *
 *   parent -> viewer  os-optics.auth.challenge {v: 1, nonce, instance_id, downloads?, actions?}
 *   viewer -> parent  os-optics.auth.proof     {v: 1, nonce, instance_id, proof}   to that exact origin
 *   viewer -> parent  os-optics.ready          {v: 1, instance_id, page, capabilities?}   after the proof
 *   parent -> viewer  os-optics.select | os-optics.insets | os-optics.theme        only once authenticated
 *                     (select: {node_id?, branch?, context?, case?, attempt?, auto?, session?, lineage?, design?,
 *                      scope?, user_choice?})
 *   parent -> viewer  os-optics.context        {v: 1, context_id, ...}             only once authenticated
 *   parent -> viewer  os-optics.locale         {v: 1, instance_id, locale}         only once authenticated
 *   parent -> viewer  os-optics.example.show   {v: 1, case?}                       only once authenticated
 *   parent -> viewer  os-optics.layout         {v: 1, layout}                      only once authenticated
 *   viewer -> parent  os-optics.selection      {v: 1, instance_id, page, ..., context_id?}   only once authenticated
 *   viewer -> parent  os-optics.download       {v: 1, instance_id, filename, mime, data}   only once authenticated
 *   viewer -> parent  os-optics.recompute      {v: 1, instance_id, request_id, attempt, case, argv, command, run_dir}
 *                                                                                  only once authenticated
 *   parent -> viewer  os-optics.recompute.status {v: 1, instance_id?, request_id, state, reason?, message?}
 *                                                                                  only once authenticated
 *
 * Every page announces "context": a host that shares one Viewer between several focused conversations sends
 * os-optics.context {context_id} (a string of 1 to 128 printable ASCII characters, no spaces; anything else in the
 * message is the host's and not read) whenever its focus changes, and every os-optics.selection after it carries that
 * `context_id`, so the host can refuse a selection made for an earlier focus. The id stays across a new challenge by
 * the same origin (a host re-challenges as its proofs age, with no focus change); a proof by another origin, or a lost
 * instance, forgets it. A host that never sends os-optics.context gets selections without `context_id`, as before.
 *
 * Capabilities: the Live page announces "examples" in `capabilities` in its ready (sent once the page's scripts have
 * run): it then shows a bundled, catalog-free example design on os-optics.example.show (`case`: a bundled case name;
 * none: the Viewer's default), read-only, labelled as an example and with a way back to the project, computed by the
 * Viewer server without a model and without writing to the workspace (examples.py). A page without it (the audit
 * and classic pages) does not list it. A message whose `case` is not a case name, or whose `instance_id` (optional)
 * names another instance, is ignored.
 * The Live page also announces "layout": it then takes os-optics.layout {layout: "workspace" | "presentation"} (the
 * host's choice between the embedded engineering workspace and the presentation look; never stored), sets
 * <html data-os-optics-layout> and dispatches the window event "os-optics:layout" {detail: {layout}} for the page's
 * layout code (prefs.js, live.js). Its ready names the layout in force (`layout`). Another value is ignored, and so is
 * the message on a page without the capability.
 *
 * The Live page also announces "scope": os-optics.select may then name the focused conversation, `session` (a string of
 * at most 300 characters) with `lineage` (at most 8 such strings: the conversations it was rewound from). The page then
 * shows that conversation's work: its own cases (the runs that recorded one of those sessions, live.js "scope"),
 * a waiting card while it has none, and every other conversation's result labelled as a reference; a select without
 * `session` leaves the page as it is (an older host: every case of the workspace, as before). Its selection echoes the
 * state as `scope`: "off" (no conversation named), "waiting", "own" or "reference". A context-only select (branch,
 * working directory, session) does not end an example.
 * The Live page also announces "design-scope": os-optics.select may then also name the conversation's requirement,
 * `design` (a requirement id [a-z0-9][a-z0-9._-]{0,62}, or null: none), and the scope mode, `scope`: "design" (that
 * requirement's results, whatever conversation of it published them, and its own design tree), "conversation" (the
 * conversation's own, as above) or "workspace" (read-only browsing of every requirement's results and trees, plus the
 * workspace's unscoped history); default "design" when a requirement is named, else "conversation". Any change of
 * session, requirement (`design`) or scope
 * resets the page's scoped state (live.js scopeTo, live-tree.js scope); its selection echoes "workspace" as the state
 * of the workspace scope. A select naming none of `session`, `design` and `scope` leaves the scope as it is.
 * The page shows the viewer two scopes, the current requirement (the protocol's `design`) and the whole workspace, and
 * a filter "This conversation only": `scope: "conversation"` with a `design` named is that requirement's scope with the
 * filter on; without one it is the conversation's own runs, as before. The workspace scope shows one card per
 * requirement (a workspace without requirements: every case, as before).
 * The viewer may choose the other scope, the filter and a requirement of the workspace's cards on the page itself
 * (live.js chooseScope, setOnly, openRequirement): those choices stay while the host's selects name the conversation,
 * design and scope they named before, and end when one of them changes; the echoed `scope` state follows what the page
 * shows ("workspace" for the workspace scope and for a requirement opened from its cards).
 * The Live page also announces "scope-choice": a select that names the scope (any of `session`, `design`, `scope`) with
 * `user_choice: true` says that the viewer chose it in the host just now (the workbench header's own scope menu), so it
 * replaces the page's own choices even when it names the same conversation, design and scope as before. Without it (or
 * with any other value) the page keeps its own choices as above.
 * The Live page's ready also names the example os-optics.example.show without a `case` opens:
 * `example: {name, title, title_zh}` (the Viewer's default of /api/examples; omitted when it has none), so the host can
 * describe the very example it offers.
 * Every page of an embedded Viewer announces "download": the workbench frames it without downloads, so a download a
 * page of the Viewer starts (the 3D view's Save PNG, in the audit page or the Live page's Inspect overlay: engine-save.js
 * hands it to the nearest page of this origin that runs the bridge) is sent to the host instead, which saves it:
 * os-optics.download {filename, mime, data}. `filename` is the file's own name made safe ([A-Za-z0-9._ ()-], at most
 * 120 characters) with one of the extensions .png .csv .json .txt .zip, `mime` the type that extension stands for, and `data`
 * the file's bytes in base64 (at most DOWNLOAD_MAX bytes decoded). Anything else is not sent (the page's own download
 * is tried instead, which the workbench's frame may refuse); a blob: URL, readable only after the click, that turns
 * out not to be such a file calls the caller's `fallback` (engine-save.js: the page's own download). Standalone pages
 * keep their direct download. A .zip is sent only to a host whose challenge says it saves one (`downloads: ["zip"]`):
 * an older host drops the message without an answer, so the caller is told at once and can send the files one by one.
 *
 * Origins: an approved parent origin is a scheme source (`dsh-app:`, every page of that scheme: kept for older
 * launchers), an exact origin (`dsh-app://app`, `http://127.0.0.1:5173`: equal strings only, as browsers serialize
 * event.origin in lowercase) or an http(s) host with a `:*` port. embed.py validates them and applies the same rule.
 *
 * The Live page also announces "recompute": a finished attempt whose result is not current can be run again as a new
 * attempt (live-panels.js). A host that runs such a recomputation with its own Kit says so in its challenge
 * (`actions: ["recompute"]`); the page then offers it beside the copyable command, and on the viewer's press only
 * (never by itself) sends os-optics.recompute: `request_id` (this request's own id, [A-Za-z0-9_-]{8,64}), `attempt`
 * (the attempt key "<case>/<n>"), `case`, `argv` (the arguments of `os-optics-kit`, always "live", "run", ...: the
 * host runs them with its own Kit, as a list and never through a shell), `command` (the same as one line, for the
 * host's log) and `run_dir` (the new attempt's run directory). The bridge reads argv from its own server's recompute
 * route (/api/live/cases/<case>/attempts/<n>/recompute), never from the page. The host answers with
 * os-optics.recompute.status naming that `request_id`: `state` "started" (the run began), "refused" (it did not
 * start it), "failed" (it began and did not finish) or "finished", and before any of them, optionally, "confirming"
 * (the host asks the viewer to confirm first: the page waits for it instead of saying after 10 s that the app did not
 * answer; an older page ignores it); an optional `reason` code ([A-Z][A-Z0-9_]{0,63}:
 * WORKSPACE_READ_ONLY, BUSY, DECLINED, KIT_UNAVAILABLE or another) and `message` (at most 300 characters, shown as
 * text). A status for an id this page did not send (or after its final state) is ignored, and so is one with another
 * state. The requests stay across a new challenge and a passing end of the authentication (a timed-out config check):
 * once the same origin proves itself again, its statuses for them are taken (none is taken in between, while the page
 * is not authenticated: a host should send them after the proof). They are forgotten only when the instance changes or
 * another origin proves itself: the window event "os-optics:recompute-reset"; the card then says the app may still be
 * recomputing and keeps its button, live-panels.js resetAsks. The page hears the rest as the window event
 * "os-optics:recompute-status" {detail: {request_id, attempt, state, reason, message}}. Without the host action (an
 * older host, a standalone page) the page offers the copyable command only, as before.
 *
 * Inside the Live page's own Inspect overlay (live-inspect.js: a same-origin frame of /audit) the bridge stays inert:
 * that frame's parent is the Live page, not the workbench, and the workbench never addresses it.
 *
 * The proof is computed by the Viewer server (/api/embed/proof, same-origin only): the per-instance secret never
 * reaches this page, a URL or a message. A new challenge withdraws the earlier authentication until it is answered;
 * a Viewer instance change (the server restarted behind the page) ends it. Every message to the parent after the
 * proof first re-reads /api/embed/config and is sent only while it still names the authenticated instance, so a
 * restart on the same port never lets this page speak for the new instance; a poll also drops the authentication
 * within CONFIG_POLL_MS when nothing is being sent (one config request at a time; CONFIG_TIMEOUT_MS bounds it).
 */
(function () {
  'use strict';
  if (window.parent === window || window.__osOpticsEmbed) return;
  // a frame of the Viewer's own page (the Live page's Inspect overlay): not the workbench's, nothing to answer
  try { if (window.parent.location.origin === location.origin) return; } catch (e) { /* cross-origin: the workbench */ }
  var V = 1, NONCE = /^[A-Za-z0-9_-]{43,342}$/, MAX_QUEUE = 16, SELECTION_POLL_MS = 400, CONFIG_POLL_MS = 1000, CONFIG_TIMEOUT_MS = 10000;
  var cfg = null, queue = [], parentOrigin = null, authed = false, hostZip = false, hostRecompute = false, challengeSeq = 0,
    lastSelection = '', contextId = null, contextOrigin = null, asksOrigin = null;
  var outbox = Promise.resolve();
  function pageKind() { return window.__live ? 'live' : (location.pathname === '/audit' ? 'audit' : 'classic'); }

  function escapeRe(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  function matches(origin, pattern) {
    if (/^[a-z][a-z0-9+.-]*:$/.test(pattern)) return new RegExp('^' + escapeRe(pattern) + '//[^/?#\\s]+$').test(origin);
    if (/:\*$/.test(pattern)) return new RegExp('^' + escapeRe(pattern.slice(0, -2)) + '(:[0-9]{1,5})?$').test(origin);
    return origin === pattern;
  }
  function approved(origin) {
    if (!cfg || typeof origin !== 'string' || !origin || origin === 'null' || origin === location.origin) return false;
    var ancestors = location.ancestorOrigins;
    if (ancestors && ancestors.length && ancestors[0] !== origin) return false;
    for (var i = 0; i < cfg.parent_origins.length; i++) if (matches(origin, cfg.parent_origins[i])) return true;
    return false;
  }
  // `lost`: the instance that proved itself is gone (a restart behind the page): its recompute requests are answered
  // no more. Any other end (a failed or timed-out config check) keeps them for the next authentication by the same
  // origin (onChallenge)
  function deauth(lost) {
    authed = false; parentOrigin = null; challengeSeq++; lastSelection = '';
    if (lost) { dropAsks(); contextId = null; contextOrigin = null; }
  }
  // the authentication of this page holds only while its server is still the instance that proved itself
  // `fresh`: only an answer to a request started after this call counts (a message re-checks the instance after it
  // was queued, never on an answer that was already on its way). A config that names another instance always ends
  // the authentication; a failed or timed-out request ends only the authentication it was started under.
  function stillSameInstance(fresh) {
    var seq = challengeSeq;
    var check = fresh ? freshConfig() : loadConfig();
    return check.then(function (c) {
      if (!c) { if (seq === challengeSeq) deauth(); return false; }  // a busy server's error answer is a failure
      if (c.instance_id !== cfg.instance_id) { deauth(true); return false; }
      return true;
    }, function () { if (seq === challengeSeq) deauth(); return false; });
  }
  function post(type, body) {
    if (!authed || !parentOrigin) return;
    var seq = challengeSeq, origin = parentOrigin;
    var msg = {type: type, v: V, instance_id: cfg.instance_id};
    for (var k in body) if (Object.prototype.hasOwnProperty.call(body, k)) msg[k] = body[k];
    // in order, and each only after the instance is re-checked (and only for the authentication it was meant for)
    outbox = outbox.then(function () {
      // a message queued behind an ended authentication is dropped without asking the server again
      return authed && seq === challengeSeq && parentOrigin === origin ? stillSameInstance(true) : false;
    }).then(function (same) {
      if (same && authed && seq === challengeSeq && parentOrigin === origin) window.parent.postMessage(msg, origin);
    }).catch(function () { /* a closed page */ });
  }
  function emit(name, detail) {
    try { window.dispatchEvent(new CustomEvent(name, {detail: detail})); } catch (e) { /* a listener's error */ }
  }
  function str(x) { return typeof x === 'string' && x.length > 0 && x.length <= 300 ? x : null; }
  var EXAMPLE_CASE = /^[a-z0-9][a-z0-9-]{0,63}$/;
  var DESIGN_ID = /^[a-z0-9][a-z0-9._-]{0,62}$/, SCOPES = ['design', 'conversation', 'workspace'];
  function exampleApi() { var L = window.__live; return L && L.example && typeof L.example.show === 'function' ? L.example : null; }
  // what this page can do beyond protocol v1 (asked when ready is sent: after the page's own scripts have run)
  function capabilities() {
    var caps = exampleApi() ? ['examples'] : [];
    if (window.__live) caps.push('layout');
    if (window.__live && typeof window.__live.scopeTo === 'function') caps.push('scope', 'design-scope', 'scope-choice');
    if (window.__live) caps.push('recompute');
    caps.push('download', 'context');
    return caps;
  }
  // the example os-optics.example.show without a case opens (the Viewer's default): {name, title, title_zh} or null
  var EXAMPLE_TIMEOUT_MS = 5000, defaultExample = null;
  function exampleInfo() {
    if (defaultExample) return defaultExample;
    var ctl = typeof AbortController === 'function' ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, EXAMPLE_TIMEOUT_MS) : null;
    var opts = {credentials: 'same-origin', cache: 'no-store', redirect: 'error'};
    if (ctl) opts.signal = ctl.signal;
    defaultExample = fetch('/api/examples', opts).then(function (r) { return r.ok ? r.json() : null; }).then(function (l) {
      if (timer) clearTimeout(timer);
      var name = l && l['default'], list = l && Array.isArray(l.examples) ? l.examples : [];
      for (var i = 0; i < list.length; i++) {
        var x = list[i];
        if (x && x.name === name && EXAMPLE_CASE.test(name) && str(x.title)) {
          return {name: name, title: x.title, title_zh: str(x.title_zh) || x.title};
        }
      }
      return null;
    }, function () { if (timer) clearTimeout(timer); defaultExample = null; return null; });
    return defaultExample;
  }
  var LAYOUTS = ['workspace', 'presentation'];
  function currentLayout() {
    var v = document.documentElement.getAttribute('data-os-optics-layout');
    return LAYOUTS.indexOf(v) >= 0 ? v : null;
  }
  function whenLoaded(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn, {once: true});
    else fn();
  }

  // ------------------------------------------------------------------------------------------- authentication
  function onChallenge(e, d) {
    if (d.v !== V || typeof d.nonce !== 'string' || !NONCE.test(d.nonce) || d.instance_id !== cfg.instance_id) return;
    // a new authentication: until its proof nothing is taken. The recompute requests sent in an earlier one stay while
    // the same origin proves itself again (the instance is this page's own: a challenge naming another is ignored above).
    // So does the focus context: a host re-challenges without a focus change (its proofs age) and sends no new one
    authed = false; parentOrigin = null;
    var seq = ++challengeSeq, origin = e.origin, nonce = d.nonce;
    var zip = Array.isArray(d.downloads) && d.downloads.indexOf('zip') >= 0;
    var rerun = Array.isArray(d.actions) && d.actions.indexOf('recompute') >= 0;
    fetch('/api/embed/proof?nonce=' + encodeURIComponent(nonce) + '&instance_id=' + encodeURIComponent(cfg.instance_id),
          {credentials: 'same-origin', cache: 'no-store', redirect: 'error'})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (p) {
        if (!p || seq !== challengeSeq || p.nonce !== nonce || p.instance_id !== cfg.instance_id) return;
        if (asksOrigin !== null && asksOrigin !== origin) dropAsks();   // another host: it never had them
        if (contextOrigin !== origin) { contextId = null; contextOrigin = null; }
        window.parent.postMessage({type: 'os-optics.auth.proof', v: V, nonce: nonce, instance_id: p.instance_id,
                                   proof: p.proof}, origin);
        parentOrigin = origin; authed = true; hostZip = zip; hostRecompute = rerun; lastSelection = '';  // after the proof: this seq's authentication
        // ready names the page and what it can do: both known once its scripts have run
        whenLoaded(function () {
          if (seq !== challengeSeq) return;
          var caps = capabilities(), ready = {page: pageKind()};
          if (caps.length) ready.capabilities = caps;
          // the Live page names its default example (a short read of the example list: never a computation)
          (caps.indexOf('examples') >= 0 ? exampleInfo() : Promise.resolve(null)).then(function (ex) {
            if (seq !== challengeSeq) return;
            if (ex) ready.example = ex;
            // read now: the host may have set the layout while the example list was read
            if (caps.indexOf('layout') >= 0 && currentLayout()) ready.layout = currentLayout();
            post('os-optics.ready', ready);
            emit('os-optics:authenticated', {origin: origin});
            pollSelection();
          });
        });
      })
      .catch(function () { /* no proof: the parent's challenge times out */ });
  }

  // ------------------------------------------------------------------------------------------- application messages
  function onSelect(d) {
    var lineage = [];
    if (Array.isArray(d.lineage)) {
      for (var i = 0; i < d.lineage.length && lineage.length < 8; i++) if (str(d.lineage[i])) lineage.push(d.lineage[i]);
    }
    var detail = {node_id: str(d.node_id), branch: str(d.branch), case: str(d['case']), attempt: str(d.attempt),
                  auto: d.auto === true, context: str(d.context), session: str(d.session), lineage: lineage};
    // the design-scope keys, only when the message names them (an older host's select leaves the design as it is)
    var has = function (k) { return Object.prototype.hasOwnProperty.call(d, k); };
    if (has('design')) detail.design = typeof d.design === 'string' && DESIGN_ID.test(d.design) ? d.design : null;
    if (has('scope')) detail.scope = SCOPES.indexOf(d.scope) >= 0 ? d.scope : null;
    var L = window.__live;
    // the focused conversation first, so a case or attempt the same message names is judged in it
    var selectsScope = L && typeof L.scopeTo === 'function' && (detail.session || has('design') || has('scope'));
    if (selectsScope) {
      var info = {session: detail.session, lineage: lineage};
      if (has('design')) info.design = detail.design;
      if (has('scope') && detail.scope) info.scope = detail.scope;
      // the viewer chose this scope in the host just now (capability "scope-choice"): it replaces the page's own choice
      if (d.user_choice === true) info.userChoice = true;
      L.scopeTo(info);
    }
    // a selection of the project's own (a node, an attempt, a case or AUTO) ends an example on show; the focus context
    // alone (branch, working directory) does not
    if (exampleApi() && (detail.node_id || detail.attempt || detail['case'] || detail.auto)) exampleApi().back();
    if (L) {
      if (detail.auto && L.auto) L.auto();
      else if (detail.attempt && L.pin) L.pin(detail.attempt);
      else if (detail['case'] && L.hold) L.hold(detail['case']);
    }
    emit('os-optics:select', detail);
    // A conversation can switch to an empty stage. Echo that selection now
    // even if the frame's fallback timer is throttled. post() still checks
    // the authenticated instance, and sendSelection() drops duplicates.
    if (selectsScope) pollSelection();
  }
  function onInsets(d) {
    var root = document.documentElement, out = {};
    var sides = ['top', 'right', 'bottom', 'left'];
    for (var i = 0; i < sides.length; i++) {
      var v = d[sides[i]];
      if (v === undefined) v = 0;
      if (typeof v !== 'number' || !isFinite(v) || v < 0 || v > 10000) return;
      out[sides[i]] = v;
    }
    for (var j = 0; j < sides.length; j++) root.style.setProperty('--os-optics-inset-' + sides[j], out[sides[j]] + 'px');
    emit('os-optics:insets', out);
  }
  // the host is the authority for appearance and language while it embeds the page (prefs.js; never stored)
  function onTheme(d) {
    if (d.theme !== 'light' && d.theme !== 'dark') return;
    if (window.OSOPrefs) window.OSOPrefs.theme.host(d.theme);
    else {
      document.documentElement.setAttribute('data-os-optics-theme', d.theme);
      document.documentElement.style.colorScheme = d.theme;
    }
    emit('os-optics:theme', {theme: d.theme});
  }
  // a bundled example (Live page only): {case?} names one, none is the Viewer's default
  function onExample(d) {
    var api = exampleApi(), name = d['case'];
    if (!api) return;
    if (name !== undefined && name !== null && (typeof name !== 'string' || !EXAMPLE_CASE.test(name))) return;
    if (d.instance_id !== undefined && d.instance_id !== cfg.instance_id) return;
    if (api.show(name || null)) emit('os-optics:example', {case: name || null});
  }
  // the host's layout for the Live page: the page's layout code hears the event (prefs.js keeps it as the host's)
  function onLayout(d) {
    if (capabilities().indexOf('layout') < 0 || LAYOUTS.indexOf(d.layout) < 0) return;
    if (d.instance_id !== undefined && d.instance_id !== cfg.instance_id) return;
    emit('os-optics:layout', {layout: d.layout});
    document.documentElement.setAttribute('data-os-optics-layout', d.layout);
  }
  // the host's focus context (capability "context"): its id is echoed in every selection from now on, so the host can tell
  // a selection made for an earlier focus from one made for this one. Only the id is kept; the rest is the host's
  var CONTEXT_ID = /^[\x21-\x7e]{1,128}$/;
  function onContext(d) {
    if (typeof d.context_id !== 'string' || !CONTEXT_ID.test(d.context_id)) return;
    if (d.instance_id !== undefined && d.instance_id !== cfg.instance_id) return;
    contextId = d.context_id; contextOrigin = parentOrigin;   // only an authenticated host reaches here
    emit('os-optics:context', {context_id: contextId});
    pollSelection();   // the current selection, for this context, at once
  }
  function onLocale(d) {
    if (d.locale !== 'en' && d.locale !== 'zh-CN') return;
    if (window.OSOPrefs) window.OSOPrefs.locale.host(d.locale);
    else document.documentElement.setAttribute('lang', d.locale);
    emit('os-optics:locale', {locale: d.locale});
  }

  // ------------------------------------------------------------------------------------------- selection out
  function currentSelection() {
    var L = window.__live;
    if (L && L.selector && L.show) {
      var sel = {page: 'live', auto: !!L.selector.auto, case: L.selector.featured || null,
                 attempt: L.show.attemptKey || null};
      if (typeof L.scope === 'function') sel.scope = L.scope().state;
      // a requirement the viewer opened from the workspace's cards is still the workspace scope to the host
      if (typeof L.listing === 'function' && L.listing().browsing) sel.scope = 'workspace';
      return sel;
    }
    var m = /[?&]stream=([^&]*)/.exec(location.search), n = /[?&]node=([^&]*)/.exec(location.search);
    return {page: pageKind(), stream: m ? decodeURIComponent(m[1]) : null, node_id: n ? decodeURIComponent(n[1]) : null};
  }
  function sendSelection(sel) {
    // the host's latest focus context, never a page part's own
    delete sel.context_id;
    if (contextId !== null) sel.context_id = contextId;
    var key = JSON.stringify(sel);
    if (key === lastSelection) return;
    lastSelection = key;
    post('os-optics.selection', sel);
  }
  function pollSelection() { if (authed) { try { sendSelection(currentSelection()); } catch (e) { /* page starting */ } } }
  // a page part (the design tree) reports its own selection with this event
  window.addEventListener('os-optics:selection-changed', function (e) {
    if (authed && e.detail && typeof e.detail === 'object') {
      var sel = {page: pageKind()};
      for (var k in e.detail) if (Object.prototype.hasOwnProperty.call(e.detail, k) && k !== 'type' && k !== 'v') sel[k] = e.detail[k];
      sendSelection(sel);
    }
  });

  // ------------------------------------------------------------------------------------------- downloads, to the host
  // a download a page of this Viewer starts goes to the host, which saves it (the workbench's frame has no downloads)
  var DOWNLOAD_TYPES = {png: 'image/png', csv: 'text/csv', json: 'application/json', txt: 'text/plain', zip: 'application/zip'};
  var DOWNLOAD_MAX = 25 * 1024 * 1024, DOWNLOAD_NAME = /^[A-Za-z0-9._ ()-]{1,120}$/, B64 = /^[A-Za-z0-9+\/]*={0,2}$/;
  // the file's own name made safe: its last path part, other characters as "_", at most 120 characters with its
  // extension kept; null without an extension the host saves
  function downloadName(name) {
    var s = String(name == null ? '' : name).split(/[\\/]/).pop().replace(/[^A-Za-z0-9._ ()-]+/g, '_');
    s = s.replace(/^[\s.]+/, '').replace(/\s+$/, '');
    var m = /\.([A-Za-z0-9]{1,8})$/.exec(s), ext = m ? m[1].toLowerCase() : '';
    if (!DOWNLOAD_TYPES[ext]) return null;
    var stem = s.slice(0, s.length - ext.length - 1).replace(/[\s.]+$/, '') || 'download';
    s = stem.slice(0, 120 - ext.length - 1) + '.' + ext;
    return DOWNLOAD_NAME.test(s) ? s : null;
  }
  function bytesB64(bytes) {
    var out = '', CH = 0x8000;
    for (var i = 0; i < bytes.length; i += CH) out += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
    return btoa(out);
  }
  function b64Size(b64) { return Math.floor(b64.length * 3 / 4) - (/==$/.test(b64) ? 2 : /=$/.test(b64) ? 1 : 0); }
  // a data: URL as {type, b64}, or null when it is not one
  function dataUrl(url) {
    var m = /^data:([^,]*?),/i.exec(url);
    if (!m) return null;
    var meta = m[1].split(';'), type = (meta[0] || '').trim().toLowerCase(), body = url.slice(m[0].length);
    var b64 = meta.slice(1).some(function (p) { return p.trim().toLowerCase() === 'base64'; });
    if (b64) { body = body.replace(/\s+/g, ''); return B64.test(body) && body.length % 4 === 0 ? {type: type, b64: body} : null; }
    try { return {type: type, b64: bytesB64(new TextEncoder().encode(decodeURIComponent(body)))}; } catch (e) { return null; }
  }
  // {filename, url (a data: or blob: URL of this origin) | blob, fallback?}: true when the host is sent it (it saves
  // it), false when the page's own download should be tried (not embedded, not authenticated, a name or type the host
  // does not take, a file over DOWNLOAD_MAX). A Blob is judged by its type and size at once; a blob: URL can only be
  // read after the click, so a file it turns out the host does not take (or that is gone) calls `fallback` (the
  // page's own download, engine-save.js) instead of being dropped
  function download(req) {
    if (!authed || !parentOrigin || !req || typeof req !== 'object') return false;
    var name = downloadName(req.filename);
    if (!name) return false;
    var ext = name.split('.').pop().toLowerCase(), mime = DOWNLOAD_TYPES[ext];
    if (ext === 'zip' && !hostZip) return false;
    var takes = function (type, size) {
      return !(type && type.split(';')[0].trim().toLowerCase() !== mime && type !== 'application/octet-stream')
        && size <= DOWNLOAD_MAX;
    };
    var send = function (type, b64) {
      if (!takes(type, b64Size(b64))) return false;
      post('os-optics.download', {filename: name, mime: mime, data: b64});
      return true;
    };
    var url = typeof req.url === 'string' ? req.url : '';
    if (/^data:/i.test(url)) {
      var d = dataUrl(url);
      return !!d && send(d.type, d.b64);
    }
    var fallback = typeof req.fallback === 'function' ? req.fallback : function () {};
    var blob;
    if (typeof Blob === 'function' && req.blob instanceof Blob) {
      if (!takes(req.blob.type, req.blob.size)) return false;
      blob = Promise.resolve(req.blob);
    } else if (/^blob:/i.test(url) && url.indexOf('blob:' + location.origin + '/') === 0) {
      blob = fetch(url).then(function (r) { return r.blob(); });
    } else {
      return false;
    }
    // read now (a blob: URL may be revoked right after the click), sent once read
    blob.then(function (b) {
      if (!b || !takes(b.type, b.size)) { fallback(); return; }
      return b.arrayBuffer().then(function (buf) { if (!send(b.type, bytesB64(new Uint8Array(buf)))) fallback(); });
    }).catch(function () { fallback(); });
    return true;
  }

  // ------------------------------------------------------------------------------------------- recompute, by the host
  // the host runs a recomputation the viewer asked for (Live page, a host whose challenge lists the action)
  var REQUEST_ID = /^[A-Za-z0-9_-]{8,64}$/, REASON = /^[A-Z][A-Z0-9_]{0,63}$/, ARGV_MAX = 64, ARG_MAX = 4096;
  var RECOMPUTE_STATES = ['confirming', 'started', 'refused', 'failed', 'finished'], RECOMPUTE_OPEN = ['confirming', 'started'];
  var asks = Object.create(null);
  function recomputeAvailable() { return authed && !!parentOrigin && hostRecompute && !!window.__live; }
  function requestId() {
    var b = new Uint8Array(12), out = 'r';
    crypto.getRandomValues(b);
    for (var i = 0; i < b.length; i++) out += (b[i] < 16 ? '0' : '') + b[i].toString(16);
    return out;
  }
  // the arguments of `os-optics-kit` as the server's recompute route gives them: a `live run` and nothing else
  function runArgs(argv) {
    if (!Array.isArray(argv) || argv.length < 3 || argv.length > ARGV_MAX || argv[0] !== 'live' || argv[1] !== 'run') return null;
    for (var i = 0; i < argv.length; i++) if (typeof argv[i] !== 'string' || argv[i].length > ARG_MAX) return null;
    return argv.slice();
  }
  // `key`: an attempt key "<case>/<n>". A promise of the request's id once it is sent, or of null when it is not (no
  // host action, not authenticated, no Project left to run again, a lost connection)
  function recompute(key) {
    var cut = typeof key === 'string' ? key.lastIndexOf('/') : -1;
    var caseKey = cut > 0 ? key.slice(0, cut) : '', n = cut > 0 ? key.slice(cut + 1) : '';
    if (!recomputeAvailable() || !caseKey || caseKey.length > 300 || !/^[1-9][0-9]{0,8}$/.test(n)) return Promise.resolve(null);
    var origin = parentOrigin;
    return fetch('/api/live/cases/' + encodeURIComponent(caseKey) + '/attempts/' + n + '/recompute',
                 {credentials: 'same-origin', cache: 'no-store', redirect: 'error'})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (doc) {
        var argv = doc && runArgs(doc.argv);
        if (!argv || typeof doc.command !== 'string' || typeof doc.run_dir !== 'string') return null;
        // still the host it was asked for (a new challenge by the same origin in between is the same host)
        if (!recomputeAvailable() || parentOrigin !== origin) return null;
        var id = requestId();
        asks[id] = key; asksOrigin = origin;
        post('os-optics.recompute', {request_id: id, attempt: key, 'case': caseKey, argv: argv, command: doc.command,
                                     run_dir: doc.run_dir});
        return id;
      }, function () { return null; });
  }
  // the host the requests were sent to is gone (the instance changed, or another origin proved itself): they are
  // answered no more, and the page forgets them
  function dropAsks() {
    var had = false;
    for (var k in asks) { had = true; break; }
    asks = Object.create(null); asksOrigin = null;
    if (had) emit('os-optics:recompute-reset', {});
  }
  function onRecomputeStatus(d) {
    var id = d.request_id;
    if (typeof id !== 'string' || !REQUEST_ID.test(id) || !Object.prototype.hasOwnProperty.call(asks, id)) return;
    if (d.instance_id !== undefined && d.instance_id !== cfg.instance_id) return;
    if (RECOMPUTE_STATES.indexOf(d.state) < 0) return;
    var key = asks[id];
    if (RECOMPUTE_OPEN.indexOf(d.state) < 0) delete asks[id];   // a final state: nothing more is taken for it
    emit('os-optics:recompute-status', {request_id: id, attempt: key, state: d.state,
                                         reason: typeof d.reason === 'string' && REASON.test(d.reason) ? d.reason : null,
                                         message: str(d.message)});
  }

  // ------------------------------------------------------------------------------------------- dispatch
  function handle(e) {
    if (e.source !== window.parent || !approved(e.origin)) return;
    var d = e.data;
    if (!d || typeof d !== 'object' || typeof d.type !== 'string') return;
    if (d.type === 'os-optics.auth.challenge') { onChallenge(e, d); return; }
    if (!authed || e.origin !== parentOrigin || d.v !== V) return;
    if (d.type === 'os-optics.select') onSelect(d);
    else if (d.type === 'os-optics.insets') onInsets(d);
    else if (d.type === 'os-optics.theme') onTheme(d);
    else if (d.type === 'os-optics.locale') onLocale(d);
    else if (d.type === 'os-optics.example.show') onExample(d);
    else if (d.type === 'os-optics.layout') onLayout(d);
    else if (d.type === 'os-optics.recompute.status') onRecomputeStatus(d);
    else if (d.type === 'os-optics.context') onContext(d);
  }
  window.addEventListener('message', function (e) {
    if (cfg) handle(e);
    else if (queue.length < MAX_QUEUE) queue.push(e);
  });

  // One /api/embed/config request at a time: the poll and every message share the one in flight, so a slow server
  // (a busy machine) is not sent a new request every second on top of the ones it has not answered yet. A request
  // that has not answered in CONFIG_TIMEOUT_MS fails, and stillSameInstance() then ends the authentication: the
  // parent's next challenge restores it once the server answers again. A message may wait for the request in flight
  // and then one more (at most about 2 x CONFIG_TIMEOUT_MS), and messages go out one at a time in order.
  var configInFlight = null, configGen = 0;
  // an answer to a request started now or later: wait out the one in flight if it began earlier, then ask again
  function freshConfig() {
    var gen = configGen;
    if (!configInFlight) return loadConfig();
    var again = function () { return configGen === gen ? loadConfig() : (configInFlight || loadConfig()); };
    return configInFlight.then(again, again);
  }
  function loadConfig() {
    if (configInFlight) return configInFlight;
    configGen++;
    var ctl = typeof AbortController === 'function' ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, CONFIG_TIMEOUT_MS) : null;
    var opts = {credentials: 'same-origin', cache: 'no-store', redirect: 'error'};
    if (ctl) opts.signal = ctl.signal;
    var p = fetch('/api/embed/config', opts).then(function (r) { return r.ok ? r.json() : null; });
    configInFlight = p.then(function (c) { done(); return c; }, function (e) { done(); throw e; });
    function done() { if (timer) clearTimeout(timer); configInFlight = null; }
    return configInFlight;
  }
  (function start(tries) {
    loadConfig().then(function (c) {
      if (!c || c.v !== V || typeof c.instance_id !== 'string' || !Array.isArray(c.parent_origins)) throw new Error();
      cfg = c;
      var pending = queue; queue = [];
      pending.forEach(handle);
    }).catch(function () { if (tries < 8) setTimeout(function () { start(tries + 1); }, 250 * (tries + 1)); });
  })(0);

  setInterval(pollSelection, SELECTION_POLL_MS);
  // the server behind this page restarted (a new instance): the authentication belonged to the old one
  setInterval(function () { if (authed && !configInFlight) stillSameInstance(); }, CONFIG_POLL_MS);

  window.__osOpticsEmbed = {
    authenticated: function () { return authed; },
    parentOrigin: function () { return parentOrigin; },
    instanceId: function () { return cfg ? cfg.instance_id : null; },
    // the parent-origin rule (embed.py's origin_allowed, the same rule): does the serialized origin match a pattern?
    matches: function (origin, pattern) { return typeof origin === 'string' && typeof pattern === 'string' && matches(origin, pattern); },
    // a download for the host to save (engine-save.js): {filename, url | blob} -> true when the host is sent it
    download: download,
    // the name the host is sent for a file name, or null (for tests and tools)
    downloadName: downloadName,
    // the host runs a recomputation (live-panels.js): may it now, and ask it for one attempt (a promise of its id)
    recomputeAvailable: recomputeAvailable,
    recompute: recompute
  };
})();
