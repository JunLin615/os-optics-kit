/* Live broadcast page: the live client (state + SSE), the seats / design-case tabs / version trees / results / status
   panels, the flows of light between them, and the show that ties the featured attempt to the 3D stage and the
   director. A design case is one lens design of the channel (one tab, one seat); its versions form a tree (parent
   links); each `live run` of a version is an attempt. Messages apply to their own attempt, whatever else runs. An
   archived case (inactive before the viewer started) has no tab and no seat: its history opens from the Earlier picker.
   Scope: a host that embeds the page for one conversation names it (os-optics.select {session, lineage}); the page then
   features only that conversation's own cases, says it waits for this design's first visualization while it has none,
   and labels every other result as a reference (see "scope" below). Without one, every case is shown as before.
   Talks only to /api/live/*, /api/events, /api/examples/* (a bundled example) and /audit. */
(function () {
  'use strict';
  var T = window.OPENSCI_THREE;
  var LS = window.LiveScene, LD = window.LiveDirector, LP = window.LivePanels;
  // the page's words (live-i18n.js): LT(english, vars), LT.word(a status or phase word)
  var LT = window.LT || (function () {
    var f = function (s, v) { return v ? s.replace(/\{(\w+)\}/g, function (m, k) { return k in v ? String(v[k]) : m; }) : s; };
    f.word = function (w) { return String(w === undefined || w === null ? '' : w); };
    f.lang = function () { return 'en'; }; f.onChange = function () {};
    return f;
  })();
  var NEUTRAL_ACCENT = '#a9c3d6';
  var MODEL_CACHE = 5;   // attempt benches kept built (a five-design show switches among ready benches)
  var STATE_SCHEMA_VERSION = 2;
  // a verified result that finished longer ago than this (server clock) when the page learns of it is history: it is
  // placed as landed, with no flight, no ignition and no director "result" event (a reload never re-reveals)
  var NEW_RESULT_S = 45;
  var HINT_S = 30;       // the attempt a switch was for stays on air this long (and through a reveal)
  var PIN_KEEP_S = 30;   // a pinned attempt's view is asked for this often (the hub keeps a pinned session alive)
  // a featured attempt without a view (snapshot) of its own is asked for at once and this often (the request pins it in
  // the hub, which builds its session); the stage stays curtained for it this long at most, then shows what it can with
  // a note
  var VIEW_ASK_S = 1, VIEW_WAIT_S = 15;
  // case colours: categorical, by a hash of the case key with linear probing against earlier cases (stable across
  // reloads; the 3D light keeps its wavelengths)
  var SEAT_COLORS = ['#5fd4ff', '#ffb24a', '#c39bff', '#6ff0a8', '#ff7d9f', '#e6e15c', '#7f9dff', '#ff9a62',
    '#4fe0d2', '#f28be6', '#b8e86b', '#ffd27a'];

  function $(id) { return document.getElementById(id); }
  // the layout (prefs.js decides it before the first paint: the workspace when embedded, else the presentation; the
  // host may switch it): live-workspace.css lays the page out, the layout code below (after the flows) keeps the rest
  function isWorkspace() { return document.documentElement.getAttribute('data-os-optics-layout') === 'workspace'; }
  var workspaceOn = isWorkspace();
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  // the page clock (s); tests move it ahead through window.__live.advance instead of waiting
  var clockAhead = 0;
  function now() { return performance.now() / 1000 + clockAhead; }
  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function approach(cur, target, rate, dt) { return cur + (target - cur) * (1 - Math.exp(-rate * dt)); }
  function compact(n) {
    if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + 'M';
    if (n >= 1e4) return Math.round(n / 1e3) + 'k';
    return n.toLocaleString('en-US');
  }
  function words(s) { return String(s || '').replace(/_/g, ' '); }
  function fmtValue(v, unit) {
    if (typeof v !== 'number' || !isFinite(v)) return { v: '—', u: '' };
    if (unit === 'mm' && Math.abs(v) < 0.1) {
      var um = v * 1000;
      return { v: Math.abs(um) < 0.1 ? um.toPrecision(2) : (Math.abs(um) < 10 ? um.toFixed(2) : um.toFixed(1)), u: 'µm' };
    }
    var a = Math.abs(v);
    return { v: a >= 100 ? v.toFixed(1) : a >= 1 ? v.toFixed(3) : v.toPrecision(3), u: unit || '' };
  }
  function signed(x, digits) { return (x >= 0 ? '+' : '−') + Math.abs(x).toFixed(digits); }
  function num(x) { return typeof x === 'number' && isFinite(x) ? x : null; }
  function hashKey(s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }

  // a wavelength's display colour: the Engine's mapping for scene beams (os_optics.optical_view.colors), so a tab, its
  // schematic light and its traced light agree. Pure presentation.
  var BANDS = [[380, 440, ['-', 0, 1]], [440, 490, [0, '+', 1]], [490, 510, [0, 1, '-']], [510, 580, ['+', 1, 0]],
    [580, 645, [1, '-', 0]], [645, 750, [1, 0, 0]]];
  function wavelengthRGB(nm) {
    var w = Number(nm);
    if (!isFinite(w)) return null;
    if (w > 750) return [0.85, 0.12, 0.55];
    if (w < 380) return [0.45, 0.2, 0.95];
    var band = BANDS.filter(function (b) { return w < b[1]; })[0] || BANDS[BANDS.length - 1];
    return band[2].map(function (c) {
      return c === '+' ? (w - band[0]) / (band[1] - band[0]) : c === '-' ? (band[1] - w) / (band[1] - band[0]) : c;
    });
  }
  function hexOf(rgb) {
    return '#' + rgb.map(function (c) { var v = Math.round(clamp(c, 0, 1) * 255).toString(16); return v.length < 2 ? '0' + v : v; }).join('');
  }
  // an attempt's light colours from its Project's source wavelengths; `wave` (the tab glyph) is their mean, lifted
  function streamColors(s, wavelengths) {
    var rgbs = (Array.isArray(wavelengths) ? wavelengths : []).map(wavelengthRGB).filter(Boolean);
    s.rgbs = rgbs.length ? rgbs : null;
    if (!rgbs.length) { s.wave = NEUTRAL_ACCENT; return; }
    var m = [0, 0, 0];
    rgbs.forEach(function (c) { m[0] += c[0]; m[1] += c[1]; m[2] += c[2]; });
    var top = Math.max(m[0], m[1], m[2], 1e-6);
    s.wave = hexOf(m.map(function (c) { return (c / top) * 0.84 + 0.16; }));
  }

  // ================================================================================================ live client
  // live.cases: case key -> case (meta, versions, its attempts in attempt order); live.atts: attempt key -> attempt (what
  // the panels, flows and stage follow: status, liveness, last record, paths, snapshot, end, changes, landing...).
  // Maps keyed by names from the channel have no prototype ('constructor' is a valid case id)
  var live = {
    home: null, channel: '', cases: Object.create(null), caseOrder: [], atts: Object.create(null), liveSeq: null, resyncing: false,
    buffer: [], es: null, connected: false, listeners: [], loaded: false, skew: null, serverTime: null,
    designs: Object.create(null),  // requirement id -> its name (the workspace's registered ones, /api/live/state)
    specs: Object.create(null),    // requirement id -> its statement, as that list has it
    // what a tab, a seat and an activity lane stand for (see "groups"): group key -> group, and their order
    groups: Object.create(null), groupOrder: [], groupSeq: 0,
    // the commands of the channel (live.provider: an agent's lookups), oldest first, and a count that moves with the
    // session history (the 04 strip redraws when it changes)
    commands: [], histSeq: 0
  };
  function emit(kind, data) { live.listeners.forEach(function (f) { f(kind, data); }); }
  function flush(out) { out.forEach(function (e) { emit(e[0], e[1]); }); }

  // the server's clock: a durable event time t (server epoch s) is page time now() - (server_time - t)
  function clockFrom(serverTime) {
    if (num(serverTime) === null) return;
    live.serverTime = serverTime;
    live.skew = serverTime - now();
  }
  function pageTime(t, fallback) {
    if (num(t) === null || live.skew === null) return fallback;
    return Math.min(t - live.skew, now());
  }
  function serverNow() { return live.skew === null ? null : now() + live.skew; }

  // ------------------------------------------------------------------------------------------------ session history
  // What the 04 strip draws (live-history.js): each attempt's events per second of the server's clock (a.secs: its
  // start, each record, its end), first from the hub's state (st.history), then from its messages; and the commands.
  var COMMANDS_KEPT = 2000;
  function bumpSec(a, t) {
    var at = num(t) !== null ? t : serverNow();
    if (at === null) return;
    var k = Math.floor(at);
    a.secs[k] = (a.secs[k] || 0) + 1;
    if (a.lastT === null || at > a.lastT) a.lastT = at;
    live.histSeq++;
  }
  // the hub's series of one attempt: [second, count, gap, count, ...] -> {second: count}
  function seriesOf(flat) {
    var out = Object.create(null), at = null;
    if (!Array.isArray(flat)) return out;
    for (var i = 0; i + 1 < flat.length; i += 2) {
      var d = num(flat[i]), c = num(flat[i + 1]);
      if (d === null || c === null) break;
      at = at === null ? d : at + d;
      out[at] = c;
    }
    return out;
  }
  // whether an evaluation assessed its declared targets (live.provider `assessed`): null when it declares none, false
  // when it declares some and assessed none (nobody asked for the requirements: no "0 of N met")
  function targetsAssessed(tg) {
    if (!tg || typeof tg !== 'object' || !num(tg.declared)) return null;
    return !!(num(tg.met) || num(tg.unmet) || num(tg.indeterminate));
  }
  // a script's `evaluated` record (live.provider): its count and its best; a new best is a step of its line (never
  // one whose targets were not assessed)
  function evaluatedRec(a, rec, t) {
    if (num(rec.evaluations) !== null) a.evaluations = Math.max(a.evaluations, rec.evaluations);
    a.targetsAssessed = targetsAssessed(rec.targets);
    var b = rec.best;
    if (!b || typeof b !== 'object' || targetsAssessed(b.targets) === false) return;
    if (!a.best || a.best.evaluation !== b.evaluation) {
      var tg = b.targets && typeof b.targets === 'object' ? b.targets : {};
      a.bests.push({ t: num(b.t) !== null ? b.t : t, evaluation: b.evaluation, met: num(tg.met), declared: num(tg.declared),
        merit: num(b.merit) });
    }
    a.best = b;
  }

  // a group's colour: its key's hash into the palette, probing on past colours earlier groups hold (all held: the
  // least)
  function groupColor(key) {
    var used = Object.create(null), n = SEAT_COLORS.length, i0 = hashKey(key) % n;
    live.groupOrder.forEach(function (k) { var c = live.groups[k].color; used[c] = (used[c] || 0) + 1; });
    var best = null;
    for (var j = 0; j < n; j++) {
      var c = SEAT_COLORS[(i0 + j) % n];
      if (!used[c]) return c;
      if (best === null || used[c] < used[best]) best = c;
    }
    return best;
  }
  // ------------------------------------------------------------------------------------------------ groups
  // What a tab, a seat and an activity lane stand for: one solution of a requirement. A case that names its line of
  // work is grouped with the other cases (files) of that line: the first solution that ran it (the last of the hub's
  // `solutions`, newest first), else its `solution` (the hub publishes it on the case, its versions and its attempts),
  // else its `variant` (an earlier hub: on attempts and versions); the case's own word first, then its newest
  // attempt's. A case that two solutions ran (one Project file run on s1, then on b2) stays on the first one: its
  // tab, seat and colour never move to the solution that ran it last, so no solution's tab goes away and none flips. Such a group's key is '~s~<requirement id>~<name>' (never a case key). A case
  // that names neither is a group of its own under its case key, with its own title: a page fed by an earlier hub
  // keeps one tab, one seat and one lane per design case, as before.
  // A group has one colour and one seat, shared by its cases; it takes its place in the strip when its first case is
  // shown and keeps it. A case moves to another group only when what it names changes (its first attempt of a variant
  // arriving after the case itself): a group left empty goes, and the group that takes its only case takes its place.
  var GROUP = '~s~';
  function nameOf(x) { return typeof x === 'string' && x ? x : null; }
  // the line of work a case names: {design, name}, or null. `docs`: its attempts as the state lists them (oldest
  // first), for a case whose attempts are not applied yet
  function lineOf(C, docs) {
    var d = C.design || C.designs[0] || null;
    var atts = C.attList.length ? C.attList : (docs || []);
    var newest = function (field) {
      for (var i = atts.length - 1; i >= 0; i--) {
        var a = atts[i], v = a ? nameOf(a[field]) : null;
        if (v) return { design: nameOf(a.design) || d, name: v };
      }
      return null;
    };
    if (C.solutions.length) return { design: d, name: C.solutions[C.solutions.length - 1] };
    if (C.solution) return { design: d, name: C.solution };
    var line = newest('solution');
    if (line) return line;
    if (C.variant) return { design: d, name: C.variant };
    return newest('variant');
  }
  function groupTitle(G) {
    if (!G.line) return G.cases.length ? G.cases[0].title : '';
    var info = solutionInfo(G.line.design, G.line.name);
    return (info && nameOf(info.title)) || G.line.name;
  }
  function nameGroup(G) { if (G && live.groups[G.key] === G) G.seat.name = groupTitle(G); }
  // puts a shown case into the group it belongs to now
  function placeCase(C, docs) {
    var line = lineOf(C, docs), key = line ? GROUP + (line.design || '') + '~' + line.name : C.key;
    var G = C.group, at = live.groupOrder.length;
    if (G && G.key === key) { nameGroup(G); return G; }
    if (G) {
      G.cases.splice(G.cases.indexOf(C), 1);
      if (!G.cases.length) { at = live.groupOrder.indexOf(G.key); live.groupOrder.splice(at, 1); delete live.groups[G.key]; }
    }
    var N = live.groups[key];
    if (!N) {
      N = live.groups[key] = { key: key, line: line, cases: [], color: groupColor(key), order: live.groupSeq++, seat: null };
      N.seat = { key: key, name: '', color: N.color, order: N.order };
      live.groupOrder.splice(at, 0, key);
      if (line) readTreeInfo(false);
    }
    N.cases.push(C);
    N.cases.sort(function (x, y) { return x.order - y.order; });
    C.group = N;
    C.color = N.color;
    C.seat = N.seat;
    C.attList.forEach(function (a) { a.seat = N.seat; a.accent = N.color; });
    nameGroup(N);
    nameGroup(G);
    return N;
  }
  // a case gets its tab (and seat) the first time it is seen not archived; from then on it never leaves
  function revealCase(C, docs) {
    C.order = live.caseOrder.length;
    live.caseOrder.push(C.key);
    placeCase(C, docs);
  }
  function applyCase(doc) {
    var key = doc && doc.case_key;
    if (typeof key !== 'string' || !key) return null;
    var C = live.cases[key];
    if (!C) {
      C = live.cases[key] = { key: key, attList: [], versions: Object.create(null), order: -1, seat: null, color: null,
        agents: [], sessions: [], createdSession: null, title: null, createdT: 0, current: null, design: null, designs: [],
        solution: null, solutions: [], variant: null, group: null };
    }
    if (doc.design !== undefined) C.design = typeof doc.design === 'string' && doc.design ? doc.design : null;
    if (doc.solution !== undefined) C.solution = nameOf(doc.solution);
    if (Array.isArray(doc.solutions)) C.solutions = doc.solutions.filter(nameOf);
    if (doc.variant !== undefined) C.variant = nameOf(doc.variant);
    if (Array.isArray(doc.designs)) C.designs = doc.designs.filter(function (x) { return typeof x === 'string' && x; });
    if (doc.case_id !== undefined) C.id = doc.case_id;
    if (doc.scene_style !== undefined) { C.sceneStyle = doc.scene_style; restyle(); }
    C.legacy = !!doc.legacy;
    C.archived = !!doc.archived;
    C.title = String(doc.title || C.title || doc.case_id || key);
    if (num(doc.created_t) !== null) C.createdT = doc.created_t;
    if (Array.isArray(doc.agents)) {
      C.agents = doc.agents.filter(function (x) { return x !== null && x !== undefined && x !== ''; }).map(String);
    }
    if (Array.isArray(doc.sessions)) C.sessions = doc.sessions.filter(function (x) { return typeof x === 'string' && x; });
    if (doc.created_session !== undefined) C.createdSession = typeof doc.created_session === 'string' ? doc.created_session : null;
    if (doc.current_version !== undefined) C.current = doc.current_version === null ? null : String(doc.current_version);
    if (Array.isArray(doc.versions)) {
      doc.versions.forEach(function (v) { if (v && typeof v.version_id === 'string') C.versions[v.version_id] = v; });
    }
    var docs = Array.isArray(doc.attempts) ? doc.attempts : null;
    if (C.order < 0 && (!C.archived || ownArchived(C))) revealCase(C, docs);
    else if (C.order >= 0) placeCase(C, docs);
    return C;
  }

  function attKey(caseKey, n) { return caseKey + '/' + n; }
  function newAtt(C, key, n) {
    return {
      id: key, caseKey: C.key, n: n, seat: C.seat, accent: C.color || NEUTRAL_ACCENT, wave: NEUTRAL_ACCENT, rgbs: null,
      versionId: null, runDir: null, label: '', agent: null, session: null, design: null, variant: null, solution: null, status: 'running', liveness: null, superseded: false, phase: null,
      last: null, counters: { events: 0, gaps: 0, malformed: 0, last_seq: 0 }, recTimes: [], paths: 0, pend: 0,
      snapshot: null, end: null, endedAt: null, endedLive: false, finishedT: null, resultAt: null, landed: false, landedAt: 0,
      attemptSeenAt: null, startedAt: null, startedT: null, activeAt: null, changes: null, resultState: 'none', resultReasons: [],
      // the session history (bumpSec) and a script's evaluations (evaluatedRec)
      secs: Object.create(null), lastT: null, evaluations: 0, best: null, bests: [], targetsAssessed: null
    };
  }
  function statusOf(end) {
    if (!end) return 'running';
    if (end.exit_code === 130) return 'cancelled';
    return end.exit_code >= 0 && end.exit_code <= 3 ? 'finished' : 'failed';
  }
  // the integrity rule as the page applies it: the hub's verdict on this attempt's own result, after its end; an
  // attempt the hub says has no result has none, whatever a snapshot says
  function isCurrent(a) {
    return !!(a && a.snapshot && a.snapshot.is_current_result === true && a.end && !NO_RESULT[a.resultState]);
  }
  var NO_RESULT = { 'replaced': true, 'not-current': true, 'other-input': true };
  // running for the broadcast: it runs, is not lost and no retry of its version replaced it (a quiet, late run is)
  function isRunning(a) {
    return !!a && a.status === 'running' && a.liveness !== 'lost' && !a.superseded;
  }
  function endAttempt(a, end, finishedT, status, how, out) {
    a.end = end;
    a.status = status || statusOf(end);
    var ft = num(finishedT) !== null ? finishedT : end ? num(end.finished_t) : null;
    a.finishedT = ft;
    a.endedAt = how === 'live' ? now() : pageTime(a.finishedT, now());
    a.endedLive = how === 'live';
    if (how === 'live') out.push(['end', a]);
  }
  // The results this tab has shown. A page built again in the same tab (the workbench comes back from its chat, a
  // reload) puts the light of one it has shown on the bench at once: the close-ups belong to a result's first show.
  var SHOWN_KEY = 'os-optics.viewer.shown', SHOWN_MAX = 40;
  var shownIds = [];
  try {
    var shownSaved = JSON.parse(window.sessionStorage.getItem(SHOWN_KEY) || '[]');
    if (Array.isArray(shownSaved)) shownIds = shownSaved.map(String).slice(-SHOWN_MAX);
  } catch (e) { /* storage off: every page is the first */ }
  var shownAtOpen = shownIds.slice();
  function shownId(a) { return a.id + '|' + (a.snapshot.snapshot_id || ''); }
  function shownBefore(a) { return !!a.snapshot && shownAtOpen.indexOf(shownId(a)) >= 0; }
  function noteShown(a) {
    var id = shownId(a);
    if (shownIds.indexOf(id) >= 0) return;
    shownIds = shownIds.concat(id).slice(-SHOWN_MAX);
    try { window.sessionStorage.setItem(SHOWN_KEY, JSON.stringify(shownIds)); } catch (e) { /* storage off: this page only */ }
  }
  // a verified result is new when it arrives live for an attempt whose end the page saw live (however long its
  // verification took), or when it finished within NEW_RESULT_S of the server's clock (without times: when it arrives
  // live); else (read from the state, older) it is in place already
  function checkResult(a, how, out) {
    if (a.resultAt !== null || !isCurrent(a)) return;
    var sn = serverNow();
    var fresh = (how === 'live' && a.endedLive) ||
      (num(a.finishedT) !== null && sn !== null ? sn - a.finishedT <= NEW_RESULT_S : how === 'live');
    var C = live.cases[a.caseKey];
    if (fresh && C && !C.archived && aired(a) && !shownBefore(a)) { a.resultAt = now(); out.push(['result', a]); }
    else { a.resultAt = a.endedAt === null ? now() : a.endedAt; a.landed = true; a.landedAt = a.resultAt; }
  }
  // an attempt document (state or an `attempt` message). how: 'first' (the page's first state), 'state' (a later
  // re-read), 'live' (a message)
  function applyAttempt(C, d, how, out) {
    var n = parseInt(d && d.attempt, 10);
    if (!(n >= 1)) return null;
    var key = typeof d.attempt_key === 'string' && d.attempt_key ? d.attempt_key : attKey(C.key, n);
    var a = live.atts[key], created = !a;
    if (created) {
      a = live.atts[key] = newAtt(C, key, n);
      C.attList.push(a);
      C.attList.sort(function (x, y) { return x.n - y.n; });
    }
    a.versionId = d.version_id === null || d.version_id === undefined ? null : String(d.version_id);
    a.label = d.label ? String(d.label) : '';
    a.agent = d.agent === undefined || d.agent === '' ? null : d.agent;
    if (d.session !== undefined) a.session = typeof d.session === 'string' && d.session ? d.session : null;
    if (d.design !== undefined) a.design = typeof d.design === 'string' && d.design ? d.design : null;
    if (d.variant !== undefined) a.variant = typeof d.variant === 'string' && d.variant ? d.variant : null;
    if (d.solution !== undefined) a.solution = nameOf(d.solution);
    a.changes = d.changes || null;
    // its run directory, as the hub names it: how a recomputation of an earlier attempt is known (live-panels.js)
    if (d.run_dir !== undefined) a.runDir = typeof d.run_dir === 'string' && d.run_dir ? d.run_dir : null;
    a.activity = typeof d.activity === 'string' && d.activity ? d.activity : null;   // an analysis, not a run
    if (created || d.wavelengths_nm !== undefined) streamColors(a, d.wavelengths_nm);
    if (d.started_at) a.startedAt = d.started_at;
    if (num(d.started_t) !== null) a.startedT = d.started_t;
    if (a.attemptSeenAt === null) a.attemptSeenAt = how === 'live' ? now() : pageTime(a.startedT, now());
    var wasStatus = a.status;
    a.liveness = d.liveness || null;
    a.lostReason = d.lost_reason || null;
    a.superseded = !!d.superseded;
    if (d.status && !a.end) a.status = String(d.status);
    if (d.phase) a.phase = d.phase;
    // a new attempt seen live: every record of it follows as its own message (the hub may read records in the same
    // poll as the attempt and count them on the attempt message already), so the page counts from nothing
    var c = created && how === 'live' ? {} : d.counters || {};
    if (!(created && how === 'live') && !(num(c.last_seq) !== null && c.last_seq < a.counters.last_seq)) {
      a.counters = Object.assign({ events: 0, gaps: 0, malformed: 0, last_seq: 0 }, c);
      if (d.last) a.last = d.last;
    }
    if (num(d.last_t) !== null && a.activeAt === null) a.activeAt = pageTime(d.last_t, null);
    a.beatT = num(d.beat_t);
    a.resultState = d.result_state || a.resultState || 'none';
    a.resultReasons = Array.isArray(d.result_reasons) ? d.result_reasons.map(String) : [];
    // a script's evaluations (live.provider), as the hub counted them
    if (num(d.evaluations) !== null) a.evaluations = Math.max(a.evaluations, d.evaluations);
    if (d.best && typeof d.best === 'object' && targetsAssessed(d.best.targets) !== false) a.best = d.best;
    if ('targets_assessed' in d) a.targetsAssessed = typeof d.targets_assessed === 'boolean' ? d.targets_assessed : null;
    if (Array.isArray(d.bests) && d.bests.length >= a.bests.length) a.bests = d.bests.slice();
    [d.last_t, d.finished_t, d.started_t].forEach(function (v) { if (num(v) !== null && (a.lastT === null || v > a.lastT)) a.lastT = v; });
    // the design-tree node the attempt links, when its start or end record names one
    a.nodeId = typeof d.node_id === 'string' && /^[0-9a-f]{64}$/.test(d.node_id) ? d.node_id : null;
    if (a.last && /path/.test(a.last.unit || '')) a.paths = Math.max(a.paths, a.last.done || 0);
    if (d.end && !a.end) endAttempt(a, d.end, d.finished_t, d.status, how, out);
    else if (a.end && d.status) a.status = String(d.status);
    // the server's word on the result, also when it has none (a restarted viewer still verifying, a run directory
    // rewritten while the page was away): a result shown as current is always one this viewer verified
    if (d.snapshot !== undefined) a.snapshot = d.snapshot || null;
    if (a.agent !== null && C.agents.indexOf(String(a.agent)) < 0) C.agents.unshift(String(a.agent));
    // this conversation's first attempt of an archived case brings the case back with its tab (scope)
    if (C.order < 0 && ownArchived(C)) revealCase(C);
    else if (C.order >= 0) placeCase(C);   // the line of work its newest attempt names
    if (created && a.status === 'running') {
      // a start seen live; on a re-read (a reconnect), one that started within NEW_RESULT_S
      var sn = serverNow();
      if (how === 'live' || (how === 'state' && num(a.startedT) !== null && sn !== null && sn - a.startedT <= NEW_RESULT_S)) {
        out.push(['start', a]);
      }
    }
    if (!created && how !== 'first' && wasStatus !== a.status && a.status === 'lost') out.push(['lost', a]);
    if (created && how === 'live') bumpSec(a, a.startedT);   // (a start in the state is in its history already)
    checkResult(a, how, out);
    return a;
  }

  function applyMessage(m) {
    if (live.liveSeq !== null && m.live_seq <= live.liveSeq) return;        // already applied (duplicate / pre-resync)
    if (live.liveSeq !== null && m.live_seq > live.liveSeq + 1) { resync(); return; }  // dropped messages: re-read
    live.liveSeq = m.live_seq;
    clockFrom(m.server_time);
    var out = [];
    if (m.kind === 'home') { live.home = m.snapshot; restyle(); emit('home'); return; }
    if (m.kind === 'case') {
      var known = !!live.cases[m.case_key];
      var C0 = applyCase(Object.assign({}, m.case || {}, { case_key: m.case_key }));
      if (!C0) return;
      if (!known) emit('case', C0);
      emit('tabs');
      return;
    }
    if (m.kind === 'command') {
      // a command of the channel (an agent's lookup): listed in 01, counted in 03, drawn in 04
      if (m.command && num(m.command.t) !== null) {
        live.commands.push(m.command);
        if (live.commands.length > COMMANDS_KEPT) live.commands.splice(0, live.commands.length - COMMANDS_KEPT);
        live.histSeq++;
        emit('command', m.command);
      }
      return;
    }
    var C = live.cases[m.case_key];
    if (!C) { resync(); return; }
    if (m.kind === 'attempt') {
      if (!applyAttempt(C, m.data || {}, 'live', out)) return;
      flush(out);
      emit('tabs');
      return;
    }
    var a = live.atts[attKey(m.case_key, m.attempt)];
    if (!a) { resync(); return; }
    if (m.kind === 'progress') {
      if (m.seq <= a.counters.last_seq) return;
      a.counters.events += 1;
      a.counters.last_seq = m.seq;
      a.last = m.rec || null;
      bumpSec(a, m.t);
      if (m.rec && m.rec.event === 'evaluated') evaluatedRec(a, m.rec, m.t);
      var prevPhase = a.phase;
      a.phase = (m.rec && m.rec.phase) || a.phase;
      if (m.rec && /path/.test(m.rec.unit || '')) a.paths = Math.max(a.paths, m.rec.done || 0);
      a.recTimes.push(now());
      a.activeAt = now();
      if (a.recTimes.length > 40) a.recTimes.shift();
      emit('progress', { s: a, phaseChanged: prevPhase !== a.phase, rec: m.rec });
    } else if (m.kind === 'gap') {
      a.counters.gaps += 1;
    } else if (m.kind === 'end') {
      // an end that names the manifest it wrote has a result on the way (the hub's attempt message follows with its
      // verdict): never "no result" in between
      if (m.end && m.end.run_manifest && typeof m.end.run_manifest === 'object' && a.resultState === 'none') a.resultState = 'pending';
      if (!a.end) bumpSec(a, m.end && m.end.finished_t);
      if (!a.end && m.end) endAttempt(a, m.end, m.end.finished_t, null, 'live', out);
      checkResult(a, 'live', out);
    } else if (m.kind === 'snapshot') {
      a.snapshot = m.snapshot === undefined ? a.snapshot : m.snapshot || null;
      checkResult(a, 'live', out);
      out.push(['snapshot', a]);
    }
    flush(out);
    emit('tabs');
  }

  function resync() {
    if (live.resyncing) return;
    live.resyncing = true;
    fetchJSON('/api/live/state').then(function (st) {
      if (!st || st.schema_version !== STATE_SCHEMA_VERSION || !Array.isArray(st.cases)) throw new Error('live state schema');
      var how = live.loaded ? 'state' : 'first';
      live.loaded = true;
      clockFrom(st.server_time);
      live.home = st.home || null;
      live.channel = typeof st.channel === 'string' ? st.channel : '';
      restyle();
      if (Array.isArray(st.designs)) {
        live.designs = Object.create(null);
        live.specs = Object.create(null);
        st.designs.forEach(function (d) {
          if (!d || typeof d.id !== 'string') return;
          // its name and whole statement (the registration's own); an earlier server sends only title and spec
          live.designs[d.id] = nameOf(d.name) || (typeof d.title === 'string' ? d.title : '');
          live.specs[d.id] = nameOf(d.statement) || (typeof d.spec === 'string' ? d.spec : '');
        });
      }
      var out = [];
      // new cases take their tabs in (created_t, case_key) order, after every case already shown
      st.cases.filter(function (d) { return d && typeof d.case_key === 'string'; }).sort(function (x, y) {
        return (num(x.created_t) || 0) - (num(y.created_t) || 0) || (x.case_key < y.case_key ? -1 : x.case_key > y.case_key ? 1 : 0);
      }).forEach(function (doc) {
        var C = applyCase(doc);
        if (C) (doc.attempts || []).forEach(function (d) { applyAttempt(C, d, how, out); });
      });
      // the session history as the hub holds it (it replaces what the page counted)
      var hs = st.history && st.history.series && typeof st.history.series === 'object' ? st.history.series : {};
      Object.keys(live.atts).forEach(function (k) { live.atts[k].secs = seriesOf(hs[k]); });
      live.commands = Array.isArray(st.commands) ? st.commands.filter(function (c) { return c && num(c.t) !== null; }) : [];
      live.histSeq++;
      live.liveSeq = st.live_seq;
      // what the state holds is not live: its listeners still see live.resyncing (a start read here is no rate event)
      flush(out);
      live.resyncing = false;
      var buf = live.buffer; live.buffer = [];
      buf.forEach(applyMessage);
      emit('home'); emit('tabs'); emit('resync');
    }).catch(function () {
      live.resyncing = false;
      setTimeout(resync, 2000);
    });
  }

  function fetchJSON(url) {
    return fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
      if (r.ok) return r.json();
      return r.json().catch(function () { return null; }).then(function (doc) {
        var e = new Error('HTTP ' + r.status);
        e.status = r.status; e.code = doc && doc.error ? doc.error.code : null;
        throw e;
      });
    });
  }

  function connect() {
    if (live.es) live.es.close();
    var es = new EventSource('/api/events');
    live.es = es;
    es.addEventListener('open', function () {
      live.connected = true; emit('conn'); resync();
      if (window.OSOpticsTree) window.OSOpticsTree.connected();   // the design tree re-reads its state too
      treeRead.off = false;
      readTreeInfo(false);
    });
    // design-tree changes (view --tree): tree_seq-numbered, passed to the tree browser (live-tree.js)
    es.addEventListener('tree', function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (window.OSOpticsTree) window.OSOpticsTree.message(m);
      readTreeInfo(false);
    });
    es.addEventListener('live', function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (live.resyncing) { live.buffer.push(m); return; }
      applyMessage(m);
    });
    es.addEventListener('error', function () {
      live.connected = false; emit('conn');
      if (es.readyState === 2) setTimeout(connect, 2000);   // CLOSED: the browser will not retry by itself
    });
  }

  // ------------------------------------------------------------------------------------------------ scope
  // Whose work the page shows. Standalone, and in a host that names no conversation, nothing changes ('off'): every
  // case of the channel is shown and AUTO features any of them. A host that embeds the page for one conversation names
  // it with os-optics.select {session, lineage} (embed-bridge.js -> scopeTo; lineage: the conversations it was rewound
  // from). Then:
  //   - own: the attempts that conversation published (their recorded `session`), and every case holding one (an
  //     archived one too: it gets its tab back, so a conversation that returns after a day still finds its result);
  //   - AUTO, the featured card, the results list and the deck's counts take own cases only, and in an own case only
  //     its own attempts (another conversation's attempts of a case this one continued are its history: shown in the
  //     version tree and the trail as "earlier conversation" or "later conversation", never as this one's current
  //     result);
  //   - with no own case the stage is empty under a waiting card (state 'waiting'): no AUTO featuring of another
  //     conversation's result, no home bench presented as this one's, "targets met" reads —;
  //   - the other cases are tagged "From another conversation" (or "Not linked to a conversation" when their runs
  //     name none) and put away (see "What is listed" below); holding or pinning one (the host's select) shows it
  //     under a persistent reference banner ('reference');
  //   - the first own attempt replaces the waiting card as it arrives (an `attempt` message), like any start.
  // A bundled example keeps its own EXAMPLE labelling. Ownership is the recorded session only: never inferred from
  // times, paths or names.
  // A host that binds conversations to requirements (capability "design-scope"; the protocol and the records call a
  // requirement `design`) also names the requirement and the scope mode: os-optics.select {design, scope: 'design' |
  // 'conversation' | 'workspace'} (default 'design' when a requirement is named, else 'conversation'):
  //   - 'design': own = the attempts whose recorded `design` is that requirement (any conversation of it); everything
  //     else is "From another requirement", and records that name none are the workspace's history ("Not linked to a
  //     requirement");
  //   - 'conversation' with a requirement named: the requirement's scope with "This conversation only" on (below);
  //     without one: own by the recorded session, as above;
  //   - 'workspace': the workspace's requirements as cards (see "requirements" below); a workspace that has none
  //     lists every case, as before.
  // The viewer sees two scopes on the scope control (#scopesel), "Current requirement" and "Whole workspace", and
  // beside it the filter "This conversation only" (#convonly). The filter narrows what is listed (and what AUTO takes)
  // to the cases this conversation ran; it changes nothing about whose a result is. It is announced for the design
  // tree (live-tree.js): <html data-conversation-only="1" | ""> and the document event "oso:conversation-only"
  // {detail: {on, conversation, lineage}} whenever it changes; the same event from the tree sets it here. Without a
  // conversation there is nothing to narrow to (the control says so); a conversation without a requirement shows its
  // own runs only, so the filter is on and fixed there.
  // What is listed: in the requirement's and the conversation's scope the page lists the scope's own cases only
  // (listed): the tabs, seats, lanes and flows of the other cases are put away (their tabs stay in the strip, hidden,
  // `away`), except the case on the stage (a reference the host or the viewer holds).
  // The viewer's own choices (chooseScope, setOnly, openRequirement): the scope, the filter and a requirement opened
  // from the workspace's cards. They last until the host names another conversation, requirement, scope or filter
  // than it did before, or says that the viewer chose the scope in the host just now (os-optics.select
  // {user_choice: true}, capability "scope-choice": scopeTo {userChoice: true}): then the host's message decides again.
  // Any change of the scope key (session, requirement, mode) resets everything the page showed for the previous one:
  // AUTO, pins, the cases AUTO showed, the featured attempt's view, the recent benches, the cached benches, the
  // version tree, the Earlier picker, the Inspect overlay and the design tree (live-tree.js: its own nodes, selection,
  // detail and remembered node, per scope key); answers still on their way for the previous key are dropped (scopeGen).
  var scope = { session: null, lineage: [], design: null, mode: 'off' };
  // what the host's messages ask for: the mode ('off': none yet), the requirement and "This conversation only"
  var host = { mode: 'off', design: null, only: false };
  // the viewer's own choices (null: the host's): the mode, the filter, and the requirement opened from the cards
  // (HISTORY: the records that name no requirement)
  var chosenMode = null, chosenOnly = null, browsed = null;
  var SCOPE_ID_MAX = 300, LINEAGE_MAX = 8, SCOPE_MODES = ['design', 'conversation', 'workspace'];
  var DESIGN_ID = /^[a-z0-9][a-z0-9._-]{0,62}$/, HISTORY = '~';
  var scopeGen = 0;   // increases with every change of the scope key
  // own and foreign: in a conversation's or a requirement's scope (the workspace scope browses everything, as 'off')
  function scoped() { return scope.mode === 'design' || scope.mode === 'conversation'; }
  function byDesign() { return scope.mode === 'design'; }
  function ownSession(s) { return typeof s === 'string' && s !== '' && (s === scope.session || scope.lineage.indexOf(s) >= 0); }
  // a record of the requirement on show (the history: one that names none)
  function ownDesign(d) { return scope.design === HISTORY ? typeof d !== 'string' : d === scope.design; }
  // an attempt or a version of this scope: its recorded requirement (that scope), else its recorded conversation
  function ownRecord(x) { return !!x && (byDesign() ? ownDesign(x.design) : ownSession(x.session)); }
  // a case of this scope (any case when not scoped)
  function ownCase(C) {
    if (!scoped()) return true;
    if (!C) return false;
    for (var i = 0; i < C.attList.length; i++) if (ownRecord(C.attList[i])) return true;
    return false;
  }
  function ownArchived(C) { return scoped() && C.archived && ownCase(C); }
  // "This conversation only": whether it can be set, and whether it is on
  function onlyFixed() { return scope.mode === 'conversation'; }
  function onlyAvailable() { return scope.session !== null && scope.mode !== 'off' && !onlyFixed(); }
  function onlyOn() {
    if (scope.session === null || scope.mode === 'off') return false;
    return onlyFixed() || (chosenOnly !== null ? chosenOnly : host.only);
  }
  // a case this conversation ran (every case while the filter is off)
  function inFilter(C) {
    if (!onlyOn() || onlyFixed()) return true;
    for (var i = 0; C && i < C.attList.length; i++) if (ownSession(C.attList[i].session)) return true;
    return false;
  }
  // a case the scope lists by itself: its own, narrowed by the filter
  function shownCase(C) { return !!C && !overviewOn() && ownCase(C) && inFilter(C); }
  // a case the page lists (tab, seat, lane, flows): every case when not scoped; scoped, the scope's own and the one on
  // the stage or held. The workspace's cards stand for every case: none is listed under them
  function listed(C) {
    if (overviewOn()) return false;
    if (shownCase(C)) return true;
    return !!C && (C.key === show.caseKey || (!selector.auto && C.key === selector.featured));
  }
  function awayCases() { return overviewOn() ? [] : visibleCases().filter(function (C) { return !listed(C); }); }
  // the attempts that speak for case C: in an own case this scope's only; every attempt of another case
  function counts(C, a) { return !scoped() || !ownCase(C) || ownRecord(a); }
  // an attempt of this scope (everything when not scoped): its result may be revealed, flown and counted
  function aired(a) { var C = caseOf(a); return !scoped() || (ownCase(C) && ownRecord(a)); }
  // a command of this scope (live.provider records its conversation and requirement as an attempt does): every one
  // when not scoped; "This conversation only" narrows it to this conversation's
  function ownCommand(c) {
    if (!c) return false;
    if (onlyOn() && !ownSession(c.session)) return false;
    return !scoped() || ownRecord(c);
  }
  // why an attempt is not this scope's: '' (it is), 'earlier' / 'later' (another conversation's, in a case this one
  // continued: before or after this conversation's own attempts), 'other' (another conversation's case) or 'unlinked'
  // (it names no conversation; in the requirement's scope: no requirement)
  function originOf(a) {
    if (!scoped() || !a || ownRecord(a)) return '';
    var C = caseOf(a);
    var owner = byDesign() ? a.design : a.session;
    if (!ownCase(C)) return typeof owner === 'string' ? 'other' : 'unlinked';
    for (var i = 0; i < C.attList.length; i++) if (ownRecord(C.attList[i]) && C.attList[i].n > a.n) return 'earlier';
    return 'later';
  }
  function caseOrigin(C) {
    if (!scoped() || ownCase(C)) return '';
    var key = byDesign() ? 'design' : 'session';
    for (var i = 0; i < C.attList.length; i++) if (typeof C.attList[i][key] === 'string') return 'other';
    if (byDesign()) return C.design || C.designs.length ? 'other' : 'unlinked';
    return C.sessions && C.sessions.length ? 'other' : 'unlinked';
  }
  // a version's origin in the version tree: another conversation's version of a case this one continued ("earlier
  // conversation" when this conversation made a later version, else "later conversation")
  function versionOrigin(C, v) {
    var owner = v ? (byDesign() ? v.design : v.session) : null;
    if (!scoped() || !v || !ownCase(C) || typeof owner !== 'string' || ownRecord(v)) return '';
    if (byDesign()) return LT(DESIGN_ORIGIN_TEXT.earlier);
    var n = Number(v.number);
    for (var id in C.versions) {
      var u = C.versions[id];
      if (u && ownRecord(u) && Number(u.number) > n) return LT(ORIGIN_TEXT.earlier);
    }
    return LT(ORIGIN_TEXT.later);
  }
  var ORIGIN_TEXT = { earlier: 'earlier conversation', later: 'later conversation', other: 'From another conversation',
                      unlinked: 'Not linked to a conversation' };
  var DESIGN_ORIGIN_TEXT = { earlier: 'another requirement', later: 'another requirement', other: 'From another requirement',
                             unlinked: 'Not linked to a requirement' };
  function originText(o) { return o ? LT((byDesign() ? DESIGN_ORIGIN_TEXT : ORIGIN_TEXT)[o]) : ''; }
  // The conversation as a label (it decides nothing): whose a run is, in a requirement's scope where a conversation
  // is known: 'own', 'other', 'none' (it recorded no conversation); '' elsewhere
  function conversationOf(a) {
    if (!byDesign() || scope.session === null || !a) return '';
    if (typeof a.session !== 'string' || !a.session) return 'none';
    return ownSession(a.session) ? 'own' : 'other';
  }
  function conversationText(a) {
    var c = conversationOf(a);
    return c === 'own' ? LT('this conversation') : c === 'other' ? LT('another conversation') + ' ' + a.session.slice(0, 12)
      : c === 'none' ? LT('No recorded conversation') : '';
  }
  // of cases: 'own' when this conversation ran any of their attempts of the scope, else 'other', else 'none'
  function conversationOfCases(cases) {
    var seen = '';
    for (var i = 0; i < cases.length; i++) {
      var C = cases[i];
      for (var j = 0; j < C.attList.length; j++) {
        var c = ownRecord(C.attList[j]) ? conversationOf(C.attList[j]) : '';
        if (c === 'own') return 'own';
        if (c === 'other' || (c === 'none' && !seen)) seen = c;
      }
    }
    return seen;
  }
  // a requirement's name: the tree's record of it, else the workspace's list, else "Untitled requirement"
  function requirementName(id) {
    if (id === HISTORY || !id) return LT('History');
    var g = treeGroup(id), r = g && g.requirement;
    return (r && nameOf(r.name)) || (g && nameOf(g.title)) || live.designs[id] || LT('Untitled requirement');
  }
  // the workspace scope's tag of a case (a workspace without requirements lists its cases): the name of the
  // requirement that published it, else "History (read-only)"
  function designTag(C) {
    var d = C.design || C.designs[0] || null;
    if (!d) return LT('History (read-only)');
    return requirementName(d);
  }
  function scopeState() {
    if (scope.mode === 'workspace') return 'workspace';
    if (!scoped()) return 'off';
    var C = show.caseKey ? live.cases[show.caseKey] : null;
    if (C && !ownCase(C)) return 'reference';
    for (var k in live.cases) if (ownCase(live.cases[k])) return 'own';
    return 'waiting';
  }
  // the scope has cases of its own, and "This conversation only" lists none of them
  function narrowedAway() {
    if (!scoped() || !onlyOn() || onlyFixed()) return false;
    var any = false;
    for (var k in live.cases) {
      if (!ownCase(live.cases[k])) continue;
      if (inFilter(live.cases[k])) return false;
      any = true;
    }
    return any;
  }
  function ownKeys() {
    if (!scoped()) return [];
    return Object.keys(live.cases).filter(function (k) { return ownCase(live.cases[k]); }).sort();
  }
  function scopeInfo() {
    return { session: scope.session, lineage: scope.lineage.slice(), own: ownKeys(), state: scopeState(),
             design: scope.design === HISTORY ? null : scope.design, mode: scope.mode };
  }
  // what the page lists: the mode on show, the host's, the viewer's own choice (null: the host's), the modes the
  // viewer may choose, the cases the scope puts away, whether "This conversation only" is on, the requirement opened
  // from the cards (HISTORY for the records that name none) and whether the cards are on show
  function listingInfo() {
    return { mode: scope.mode, host: host.mode, chosen: chosenMode, choices: scopeChoices(),
             away: scoped() || onlyOn() ? awayCases().map(function (C) { return C.key; }).sort() : [],
             only: onlyOn(), browsing: browsing() ? scope.design : null, overview: overviewOn() };
  }
  // the scopes the viewer may choose, by their protocol names: the current requirement ('design'; for a conversation
  // that has none yet 'conversation', its own runs) and the whole workspace. None before the host named a
  // conversation or a requirement
  function scopeChoices() {
    if (host.mode === 'off') return [];
    var own = host.design !== null ? 'design' : scope.session !== null ? 'conversation' : null;
    return own ? [own, 'workspace'] : ['workspace'];
  }
  function browsing() { return browsed !== null && scope.mode === 'design' && scope.design === browsed; }
  function scopeKeyOf(s) { return JSON.stringify([s.mode, s.design, s.session]); }
  // everything the page showed for the previous scope key goes (the case strip itself stays: its tabs are relabelled)
  function resetScoped() {
    scopeGen++;
    planeChoices.clear();
    show.pinned = null;
    show.wantAtt = Object.create(null);
    show.autoAtt = Object.create(null);
    show.view = null;
    show.benches = [];
    selector.resume();
    if (vtree.isOpen()) vtree.close(false);
    if (earlier.isOpen && earlier.isOpen()) earlier.close(false);
    Object.keys(models).forEach(function (k) {
      if (models[k].model === show.model) return;
      models[k].model.dispose();
      delete models[k];
    });
    Object.keys(loading).forEach(function (k) { delete loading[k]; });
    Object.keys(failed).forEach(function (k) { delete failed[k]; });
    if (window.OSOpticsInspect) window.OSOpticsInspect.close();
    if (window.OSOFigure && window.OSOFigure.close) window.OSOFigure.close();
  }
  // the design tree's scope: the page's (the records that name no requirement are the workspace's own tree, which the
  // tree shows unscoped)
  function treeScope() {
    if (scope.mode === 'off' || scope.design === HISTORY) return null;
    return { mode: scope.mode, design: scope.design, session: scope.session, lineage: scope.lineage.slice() };
  }
  // what is on show: the host's scope, the viewer's choice of mode over it, and the requirement opened from the cards
  function resolved(session, lineage) {
    var mode = chosenMode || host.mode, design = host.design;
    if (mode === 'workspace' && browsed !== null) { mode = 'design'; design = browsed; }
    return { session: session, lineage: lineage, design: design, mode: mode };
  }
  // the host's conversation (embed-bridge.js): {session, lineage?, design?, scope?, userChoice?}; a new scope key starts on AUTO (a
  // hold or pin made for another one is not carried over). A message naming neither a session nor a design or scope
  // changes nothing; a new session that names no design leaves the requirement's scope (its binding is the
  // conversation's)
  function scopeTo(info) {
    var str = function (x) { return typeof x === 'string' && x.length > 0 && x.length <= SCOPE_ID_MAX; };
    if (!info) return scopeInfo();
    var keyed = Object.prototype.hasOwnProperty.call(info, 'design') || Object.prototype.hasOwnProperty.call(info, 'scope');
    if (!str(info.session) && !keyed) return scopeInfo();
    var session = str(info.session) ? info.session : scope.session;
    var lineage = scope.lineage;
    if (str(info.session)) {
      lineage = (Array.isArray(info.lineage) ? info.lineage : []).filter(function (x) { return str(x) && x !== info.session; });
      lineage = lineage.filter(function (x, i) { return lineage.indexOf(x) === i; }).slice(0, LINEAGE_MAX);
    }
    var same = !keyed && session === scope.session && host.mode !== 'off';   // the conversation it named before
    var design = keyed ? (typeof info.design === 'string' && DESIGN_ID.test(info.design) ? info.design : null)
      : session === scope.session ? host.design : null;
    var mode = keyed && SCOPE_MODES.indexOf(info.scope) >= 0 ? info.scope : same ? host.mode : design ? 'design' : 'conversation';
    var only = same ? host.only : false;
    // the conversation's scope of a conversation that has a requirement: the requirement, narrowed to the conversation
    if (mode === 'conversation' && design) { mode = 'design'; only = true; }
    if (mode === 'design' && !design) mode = 'conversation';
    if (mode === 'conversation' && session === null) mode = 'off';
    // the viewer's own choices stay while the host asks for what it asked before, unless the viewer chose this in the
    // host just now (userChoice: the host's own scope control)
    var hostSame = mode === host.mode && design === host.design && only === host.only && session === scope.session;
    host = { mode: mode, design: design, only: only };
    if (!hostSame || info.userChoice === true) { chosenMode = null; chosenOnly = null; browsed = null; }
    return applyScope(resolved(session, lineage));
  }
  // the viewer's own choice of scope (the scope control); null or the host's mode: back to the host's. 'conversation'
  // where the conversation has a requirement is that requirement with "This conversation only" on
  function chooseScope(mode) {
    if (mode === 'conversation' && host.design !== null && scope.session !== null) {
      chosenOnly = host.only ? null : true;
      mode = 'design';
    }
    if (mode !== null && scopeChoices().indexOf(mode) < 0) return scopeInfo();
    browsed = null;
    chosenMode = mode === host.mode ? null : mode;
    return applyScope(resolved(scope.session, scope.lineage));
  }
  // a requirement of the workspace's cards, opened (HISTORY: the records that name none): its own scope, with the way
  // back to the cards (closeRequirement); null: back to the cards
  function openRequirement(id) {
    if (id !== null && id !== HISTORY && !(typeof id === 'string' && DESIGN_ID.test(id))) return scopeInfo();
    if ((chosenMode || host.mode) !== 'workspace') {
      if (id === null || scopeChoices().indexOf('workspace') < 0) return scopeInfo();
      chosenMode = 'workspace';
    }
    // the conversation's own requirement is the "Current requirement" scope, not a visit
    if (id !== null && id === host.design) return chooseScope('design');
    browsed = id;
    return applyScope(resolved(scope.session, scope.lineage));
  }
  function closeRequirement() { return browsed === null ? scopeInfo() : openRequirement(null); }
  // "This conversation only", by the viewer (the control, or the design tree's own control through the document
  // event); true when it is now as asked
  function setOnly(on) {
    on = !!on;
    if (!onlyAvailable()) { announceOnly(true); return onlyOn() === on; }
    if (on === onlyOn()) return true;
    chosenOnly = on === host.only ? null : on;
    applyFilter();
    return true;
  }
  // the filter moved: what is listed follows; a case it no longer lists is not held on the stage
  var onlyShown = false;   // the filter as the lists were last drawn with it
  function applyFilter() {
    onlyShown = onlyOn();
    var C = show.caseKey ? live.cases[show.caseKey] : null;
    if (C && scoped() && ownCase(C) && !inFilter(C)) { show.pinned = null; selector.resume(); }
    announceOnly(false);
    renderTabs();
    renderOverview(true);
    tick(true);
    panels.refresh(now());
    scopeKey = '';
    renderScope();
  }
  // the filter, announced for the design tree: the attribute always, the event when it or the conversation changed
  // (`again`: also when not, to put a control that asked for what cannot be back in step)
  var onlyTold = '|', onlyTelling = false;
  function announceOnly(again) {
    var on = onlyOn(), key = (on ? '1' : '') + '|' + (scope.session || '');
    document.documentElement.dataset.conversationOnly = on ? '1' : '';
    if (key === onlyTold && !again) return;
    onlyTold = key;
    onlyTelling = true;
    try {
      document.dispatchEvent(new CustomEvent('oso:conversation-only', {
        detail: { on: on, conversation: scope.session, lineage: scope.lineage.slice() } }));
    } catch (e) { /* a listener's error */ }
    onlyTelling = false;
  }
  document.documentElement.dataset.conversationOnly = '';
  document.addEventListener('oso:conversation-only', function (e) {
    if (onlyTelling || !e.detail || typeof e.detail.on !== 'boolean') return;
    if (e.detail.on !== onlyOn()) setOnly(e.detail.on);
  });
  function applyScope(next) {
    var keyChanged = scopeKeyOf(next) !== scopeKeyOf(scope);
    if (!keyChanged && next.lineage.join('\n') === scope.lineage.join('\n')) {
      if (onlyOn() !== onlyShown) applyFilter(); else renderScopeSel();
      return scopeInfo();
    }
    scope.session = next.session;
    scope.lineage = next.lineage;
    scope.design = next.design;
    scope.mode = next.mode;
    Object.keys(live.cases).forEach(function (k) { var C = live.cases[k]; if (C.order < 0 && ownArchived(C)) revealCase(C); });
    if (keyChanged) resetScoped();
    if (window.OSOpticsTree) window.OSOpticsTree.widen = scopeChoices().indexOf('workspace') >= 0 && scope.mode !== 'workspace'
      ? function () { chooseScope('workspace'); } : null;
    if (window.OSOpticsTree && window.OSOpticsTree.scope) window.OSOpticsTree.scope(treeScope());
    onlyShown = onlyOn();
    announceOnly(false);
    // another conversation's results already in place: landed without a flight (nothing of theirs flies to this one)
    Object.keys(live.atts).forEach(function (k) {
      var a = live.atts[k];
      if (!aired(a) && isCurrent(a) && !a.landed) { a.landed = true; a.landedAt = a.resultAt === null ? now() : a.resultAt; }
    });
    readTreeInfo(true);
    renderTabs();
    tick(true);
    panels.refresh(now());
    scopeKey = '';
    renderScope();
    return scopeInfo();
  }

  // ------------------------------------------------------------------------------------------------ requirements
  // What the design tree records of the requirements and their solutions: the tree's scope document
  // (tree_source.py, /api/tree/scope) read without its nodes (&probe=1), each group with `requirement` {id, name,
  // statement} (null: the workspace's own tree, the history) and `solutions` [{name, title, status, reason, from,
  // head, nodes, milestone_count, milestones, last, metrics, conversations, running}]. The page takes from it a
  // solution's title and status (its tab and seat) and the workspace's cards. A document without those members (an
  // earlier Viewer) and a Viewer that serves no tree leave the page with what the channel and the workspace's list
  // say: a solution under its name, a requirement under its title, the counts the page can make itself.
  // Read when the scope changes, when a solution is first seen, when the tree's stream reports a change, and every
  // TREE_POLL_S while the page is visible; never more often than every TREE_READ_S.
  var TREE_READ_S = 2, TREE_POLL_S = 10;
  var treeDocs = Object.create(null);   // 'workspace' | requirement id -> {by: store -> group, order: [store]}
  var treeRead = { at: -1e9, inflight: false, off: false, again: false, timer: 0 };
  function treeQuery() {
    if (treeRead.off) return null;
    if (scope.mode === 'design' && scope.design !== HISTORY) {
      return { key: scope.design, q: 'scope=design&design=' + encodeURIComponent(scope.design) };
    }
    if (scope.mode === 'workspace') return { key: 'workspace', q: 'scope=workspace' };
    // unscoped (a page of its own): only once a case names a solution of a requirement
    if (scope.mode === 'off') {
      for (var k in live.groups) if (live.groups[k].line && live.groups[k].line.design) return { key: 'workspace', q: 'scope=workspace' };
    }
    return null;
  }
  function readTreeInfo(atOnce) {
    var Q = treeQuery();
    if (!Q) return;
    if (treeRead.inflight) { treeRead.again = true; return; }
    var wait = TREE_READ_S - (performance.now() / 1000 - treeRead.at);
    if (wait > 0 && !atOnce) {
      if (!treeRead.timer) treeRead.timer = setTimeout(function () { treeRead.timer = 0; readTreeInfo(true); }, wait * 1000 + 20);
      return;
    }
    treeRead.at = performance.now() / 1000;
    treeRead.inflight = true;
    fetchJSON('/api/tree/scope?' + Q.q + '&probe=1').then(function (doc) {
      treeRead.inflight = false;
      var by = Object.create(null), order = [];
      (doc && Array.isArray(doc.groups) ? doc.groups : []).forEach(function (g) {
        if (!g || typeof g.store !== 'string' || by[g.store]) return;
        by[g.store] = g;
        order.push(g.store);
      });
      var mark = JSON.stringify([doc && doc.fingerprint, order.map(function (k) { return [by[k].requirement, by[k].solutions]; })]);
      var moved = !treeDocs[Q.key] || treeDocs[Q.key].mark !== mark;
      treeDocs[Q.key] = { by: by, order: order, mark: mark };
      if (moved) treeChanged();
      if (treeRead.again) { treeRead.again = false; readTreeInfo(false); }
    }, function (e) {
      treeRead.inflight = false;
      treeRead.again = false;
      if (e && e.status === 404) treeRead.off = true;   // this Viewer serves no design tree
    });
  }
  // the tree's group of a requirement (HISTORY: the workspace's own tree), from the newest document that has it
  function treeGroup(id) {
    var d = treeDocs[id], w = treeDocs.workspace;
    return (d && d.by[id]) || (w && w.by[id]) || null;
  }
  function solutionInfo(design, name) {
    var g = design ? treeGroup(design) : null, list = g && Array.isArray(g.solutions) ? g.solutions : null;
    for (var i = 0; list && i < list.length; i++) if (list[i] && list[i].name === name) return list[i];
    return null;
  }
  function treeChanged() {
    Object.keys(live.groups).forEach(function (k) { nameGroup(live.groups[k]); });
    scopeSelKey = '';
    renderTabs();
    renderOverview(true);
  }
  // the workspace has requirements (it stays so): its scope shows them as cards
  var reqsSeen = false;
  function hasRequirements() {
    if (reqsSeen) return true;
    var k, w = treeDocs.workspace;
    for (k in live.designs) reqsSeen = true;
    for (k in live.cases) if (live.cases[k].design || live.cases[k].designs.length) reqsSeen = true;
    if (w) for (k in w.by) if (k !== HISTORY && w.by[k].historical !== true) reqsSeen = true;
    return reqsSeen;
  }
  // The whole-workspace scope: one card per requirement in place of every tab of every requirement (and one, last,
  // for the records that name none, "History"). A workspace without a requirement lists its cases, as before.
  function overviewOn() { return scope.mode === 'workspace' && hasRequirements(); }
  function timeOf(x) {
    if (num(x) !== null) return x;
    if (typeof x !== 'string') return null;
    var ms = Date.parse(x);
    return isFinite(ms) ? ms / 1000 : null;
  }
  function later(a, b) { return a === null ? b : b === null ? a : Math.max(a, b); }
  function isMine(x) { return ownSession(typeof x === 'string' ? x : x && typeof x === 'object' ? x.root || x.id : null); }
  // the cards' content, as plain data: [{id, history, current, name, statement, solutions: [{name, title, status,
  // reason, nodes, milestones, running, lastT}], nodes, milestones, runs, running, lastT, mine}] (a count the page
  // cannot know is null). From the tree's document where it has the members, else from the workspace's list of
  // requirements, the tree's refs and the channel's runs
  function requirementCards() {
    var w = treeDocs.workspace, cards = [], by = Object.create(null);
    var card = function (id) {
      if (by[id]) return by[id];
      var c = by[id] = { id: id, history: id === HISTORY, group: null, runs: 0, running: 0, lastT: null, mine: false,
        lines: Object.create(null) };
      cards.push(c);
      return c;
    };
    if (w) w.order.forEach(function (store) {
      var g = w.by[store], hist = g.historical === true || store === HISTORY;
      if (hist || DESIGN_ID.test(store)) card(hist ? HISTORY : store).group = g;
    });
    Object.keys(live.designs).forEach(function (id) { if (DESIGN_ID.test(id)) card(id); });
    Object.keys(live.cases).forEach(function (k) {
      var C = live.cases[k], line = lineOf(C);
      C.attList.forEach(function (a) {
        var c = card(a.design || HISTORY);
        var name = a.solution || a.variant || (line && line.design === a.design ? line.name : null);
        var L = name ? c.lines[name] || (c.lines[name] = { running: 0, lastT: null }) : null;
        var t = later(later(num(a.finishedT), num(a.startedT)), num(a.beatT));
        c.runs++;
        c.lastT = later(c.lastT, t);
        if (L) L.lastT = later(L.lastT, t);
        if (isRunning(a)) { c.running++; if (L) L.running++; }
        if (ownSession(a.session)) c.mine = true;
      });
    });
    var rank = { chosen: 0, active: 1, abandoned: 3 };
    var out = [];
    cards.forEach(function (c) {
      var g = c.group, r = g && g.requirement && typeof g.requirement === 'object' ? g.requirement : null;
      var list = g && Array.isArray(g.solutions) ? g.solutions : null, sols = [], seen = Object.create(null);
      var lineOfName = function (name) { return c.lines[name] || { running: 0, lastT: null }; };
      if (list) {
        list.forEach(function (s) {
          if (!s || !nameOf(s.name) || seen[s.name]) return;
          seen[s.name] = true;
          var L = lineOfName(s.name);
          sols.push({ name: s.name, title: nameOf(s.title) || s.name, status: rank[s.status] !== undefined ? s.status : null,
            reason: nameOf(s.reason), nodes: num(s.nodes), milestones: num(s.milestone_count),
            running: Math.max(L.running, Array.isArray(s.running) ? s.running.length : 0),
            lastT: later(L.lastT, timeOf(s.last && s.last.t)) });
          if (Array.isArray(s.conversations) && s.conversations.some(isMine)) c.mine = true;
        });
      } else if (g && g.refs && typeof g.refs === 'object') {
        // an earlier Viewer's document: the tree's branches are its solutions, their status and counts unknown
        Object.keys(g.refs).forEach(function (ref) {
          var name = ref.indexOf('refs/heads/') === 0 ? ref.slice(11) : ref.indexOf('/') < 0 ? ref : null;
          if (!name || seen[name]) return;
          seen[name] = true;
          var L = lineOfName(name);
          sols.push({ name: name, title: name, status: null, reason: null, nodes: null, milestones: null,
            running: L.running, lastT: L.lastT });
        });
      }
      Object.keys(c.lines).forEach(function (name) {
        if (seen[name]) return;
        sols.push({ name: name, title: name, status: null, reason: null, nodes: null, milestones: null,
          running: c.lines[name].running, lastT: c.lines[name].lastT });
      });
      var order = function (s) { return rank[s.status] === undefined ? 2 : rank[s.status]; };
      sols.sort(function (x, y) {
        return order(x) - order(y) || y.running - x.running || (y.lastT || 0) - (x.lastT || 0) || (x.name < y.name ? -1 : x.name > y.name ? 1 : 0);
      });
      var nodes = sols.length ? 0 : null, miles = sols.length ? 0 : null, lastT = c.lastT, running = 0;
      sols.forEach(function (s) {
        nodes = nodes === null || s.nodes === null ? null : nodes + s.nodes;
        miles = miles === null || s.milestones === null ? null : miles + s.milestones;
        lastT = later(lastT, s.lastT);
        running += s.running;
      });
      // the history only when it holds something: runs that name no requirement, or nodes of the workspace's own tree
      if (c.history && !c.runs && !sols.length && !(g && g.exists !== false && (num(g.tree_seq) || 0) > 0)) return;
      out.push({
        id: c.id, history: c.history, current: !c.history && c.id === host.design,
        name: c.history ? LT('History') : (r && nameOf(r.name)) || (g && nameOf(g.title)) || live.designs[c.id] || LT('Untitled requirement'),
        statement: c.history ? LT('Runs and nodes recorded in this workspace without a requirement.')
          : (r && nameOf(r.statement)) || live.specs[c.id] || '',
        solutions: sols, nodes: nodes, milestones: miles, runs: c.runs, running: Math.max(c.running, running), lastT: lastT,
        mine: c.mine
      });
    });
    out.sort(function (x, y) { return (x.history ? 1 : 0) - (y.history ? 1 : 0); });
    return onlyOn() ? out.filter(function (c) { return c.mine; }) : out;
  }
  // how long ago a server time was, in the page's words ('' when unknown)
  function ago(t) {
    var sn = serverNow();
    if (num(t) === null || sn === null) return '';
    var d = Math.max(0, sn - t);
    if (d < 90) return LT('just now');
    if (d < 5400) return LT('{n} min ago', { n: Math.round(d / 60) });
    if (d < 129600) return LT('{n} h ago', { n: Math.round(d / 3600) });
    if (d < 2592000) return LT('{n} d ago', { n: Math.round(d / 86400) });
    return new Date(t * 1000).toISOString().slice(0, 10);
  }

  // ------------------------------------------------------------------------------------------------ case helpers
  function visibleCases() { return live.caseOrder.map(function (k) { return live.cases[k]; }); }
  function caseOf(a) { return a ? live.cases[a.caseKey] || null : null; }
  function titleOf(a) { var C = caseOf(a); return C ? C.title : ''; }
  // an attempt's short name: its version and number ("v3 · a2"); a legacy attempt has its number only
  function vtag(a) { return (a.versionId ? a.versionId + ' · ' : '') + 'a' + a.n; }
  function newestBy(list, f) {
    var best = null, bv = -Infinity;
    list.forEach(function (x) { var v = f(x); if (v !== null && v !== undefined && v >= bv) { bv = v; best = x; } });
    return best;
  }
  // a case's newest verified result (by its durable finish time); in scope, of the attempts that speak for it
  function newestResult(C) {
    return newestBy(C.attList.filter(function (a) { return isCurrent(a) && counts(C, a); }),
      function (a) { return num(a.finishedT) !== null ? a.finishedT : a.endedAt; });
  }
  // the attempt a case shows when the director picks it: its live attempt with the newest progress or start (fresh
  // before quiet), else its newest verified result, else its newest attempt
  function autoPick(C) {
    var mine = C.attList.filter(function (a) { return counts(C, a); });
    var run = mine.filter(isRunning);
    if (run.length) {
      run.sort(function (x, y) {
        return ((x.liveness === 'late') - (y.liveness === 'late')) ||
          Math.max(y.activeAt || -1e9, y.attemptSeenAt || -1e9) - Math.max(x.activeAt || -1e9, x.attemptSeenAt || -1e9) || y.n - x.n;
      });
      return run[0];
    }
    return newestResult(C) || mine[mine.length - 1] || null;
  }
  // the version tree's parent chain of an attempt's version, nearest first (never guessed: recorded parents only)
  function ancestors(a) {
    var C = caseOf(a), out = [], seen = Object.create(null);
    var v = C && a.versionId ? C.versions[a.versionId] : null;
    while (v && typeof v.parent === 'string' && !seen[v.parent] && C.versions[v.parent]) {
      seen[v.parent] = true;
      v = C.versions[v.parent];
      out.push(v.version_id);
    }
    return out;
  }
  // a version's newest verified result that has landed
  function landedOf(C, versionId, except) {
    return newestBy(C.attList.filter(function (x) {
      return x.versionId === versionId && x.id !== except && isCurrent(x) && x.landed;
    }), function (x) { return x.n; });
  }
  // the earlier result the featured card shows while this attempt has none: the same version's, else the nearest
  // ancestor's; a legacy (unversioned) attempt: its case's latest earlier attempt's
  function priorResult(a) {
    var C = caseOf(a);
    if (!C) return null;
    if (!a.versionId) {
      return newestBy(C.attList.filter(function (x) { return x.n < a.n && isCurrent(x) && x.landed; }), function (x) { return x.n; });
    }
    var same = landedOf(C, a.versionId, a.id);
    if (same) return same;
    var anc = ancestors(a);
    for (var i = 0; i < anc.length; i++) { var r = landedOf(C, anc[i], null); if (r) return r; }
    return null;
  }
  // the trail under the featured card: the parent chain's verified results, oldest ancestor first (newest last); a
  // legacy attempt: its case's earlier attempts' results
  function trailOf(a) {
    var C = caseOf(a);
    if (!C) return [];
    if (!a.versionId) return C.attList.filter(function (x) { return x.n < a.n && isCurrent(x) && x.landed; });
    var out = [];
    ancestors(a).forEach(function (v) { var r = landedOf(C, v, null); if (r) out.unshift(r); });
    return out;
  }

  // ================================================================================================ stage + show
  var stage = new LS.Stage($('stage'));
  // A static, data-only profile. Never delay the event stream or a scene if the local file is missing.
  fetchJSON('/assets/live-appearance.json').then(function (profile) {
    if (!stage.setAppearance(profile)) throw new Error('Invalid appearance profile');
  }).catch(function () { console.warn('Kit Live: using neutral gains for live-appearance.json'); });
  var camDir = new LD.Camera();
  var selector = new LD.Selector();
  var controls = new T.OrbitControls(stage.camera, stage.renderer.domElement);
  controls.enableDamping = false;
  controls.addEventListener('start', function () { camDir.userActive(true); });
  controls.addEventListener('end', function () { camDir.userActive(false); });

  var models = Object.create(null);          // key -> {model, used}
  var planeChoices = new Map();             // explicit observation IDs by case in this page's current scope
  var initialPlane = new URLSearchParams(location.search).get('observation_id');
  var loading = Object.create(null);         // key -> true
  var failed = Object.create(null);          // key -> time of the last failure
  var show = {
    // caseKey: the case on air; attemptKey: the attempt it shows; pinned: an attempt the viewer picked from a version
    // tree (AUTO never moves it); attempt: the attempt the director was last told about
    caseKey: null, attemptKey: null, pinned: null, pinnedShown: null, attempt: null, model: null, revealedFor: null,
    activity: 0, sweepAt: 3, sweepT: -1, focus: 0, lastTag: '', k: 0, fallbackK: 0,
    autoAtt: Object.create(null),      // case key -> the attempt AUTO shows for it (kept while it stays eligible)
    wantAtt: Object.create(null),      // case key -> {key, at, result}: a start, or a verified result of another
                                       // attempt (a parallel branch), on the case on air, waiting for a calm moment
    view: null,                        // {key, since, askedAt, inflight, gone}: the featured attempt's own view
    benches: []                        // [{caseKey, versionId, model}]: recent benches per version (edit deltas)
  };
  camDir.onCut = function () { show.flash = 1; };

  var HOME = '~home'; // the home scene's owner: never a case key or an attempt key
  function modelKey(a, snap) { return (a ? a.id : HOME) + ':' + snap.snapshot_id; }
  function attemptPath(a) { return '/api/live/cases/' + encodeURIComponent(a.caseKey) + '/attempts/' + a.n; }
  function sceneUrl(a, snap) {
    var q = '?snapshot_id=' + encodeURIComponent(snap.snapshot_id) + '&receivers=1';
    return a ? attemptPath(a) + '/scene' + q : '/api/live/home/scene' + q;
  }
  function ensureModel(a, snap) {
    var key = modelKey(a, snap);
    if (models[key]) { models[key].used = now(); return models[key].model; }
    if (loading[key] || (failed[key] && now() - failed[key] < 3)) return null;
    loadModel(a, snap);
    return null;
  }
  // a scene document arrives parsed and decoded: from a worker (fetch, JSON parse and base64 decode off the main
  // thread), or, where the worker is unavailable, fetched here and decoded in slices between frames
  var sceneWorker = null, sceneJobs = Object.create(null), sceneJobSeq = 0;
  function loadSceneHere(url) {
    return fetchJSON(url).then(function (doc) { return LS.prepare ? LS.prepare(doc) : doc; });
  }
  function startSceneWorker() {
    var w;
    try { w = new Worker('/assets/live-scene-worker.js'); } catch (e) { return false; }
    w.onmessage = function (e) {
      var job = sceneJobs[e.data && e.data.id];
      if (!job) return;
      delete sceneJobs[e.data.id];
      if (e.data.error) { var err = new Error(e.data.error); err.status = e.data.status; job.reject(err); } else job.resolve(e.data.doc);
    };
    w.onerror = function (e) {
      // the worker could not start (or broke): every waiting load and every later one runs here instead
      if (e && e.preventDefault) e.preventDefault();
      sceneWorker = false;
      var jobs = sceneJobs; sceneJobs = Object.create(null);
      Object.keys(jobs).forEach(function (id) { loadSceneHere(jobs[id].url).then(jobs[id].resolve, jobs[id].reject); });
      try { w.terminate(); } catch (x) { /* gone */ }
    };
    return w;
  }
  function loadScene(url) {
    if (sceneWorker === null && typeof Worker === 'function') sceneWorker = startSceneWorker();
    if (!sceneWorker) return loadSceneHere(url);
    return new Promise(function (resolve, reject) {
      var id = ++sceneJobSeq;
      sceneJobs[id] = { url: url, resolve: resolve, reject: reject };
      sceneWorker.postMessage({ id: id, url: url });
    });
  }
  // a bench is ready when its scene is loaded, the model built step by step and its shader programs compiled: then it
  // goes on stage without stopping the frame loop. A bench belongs to its case (owner), attempt and version
  function loadModel(a, snap) {
    var key = modelKey(a, snap), gen = scopeGen;
    loading[key] = true;
    return loadScene(sceneUrl(a, snap)).then(function (doc) {
      return LS.Model.build ? LS.Model.build(stage, doc) : new LS.Model(stage, doc);
    }).then(function (model) {
      model.key = key; model.owner = a ? a.caseKey : HOME; model.attemptKey = a ? a.id : null;
      model.versionId = a ? a.versionId : null; model.snapshotId = snap.snapshot_id;
      return stage.precompile ? stage.precompile(model) : model;
    }).then(function (model) {
      if (gen !== scopeGen) { model.dispose(); return; }   // asked for under another scope: dropped (asked again if wanted)
      delete loading[key];
      model.setStyle(styleOf(model.owner));
      models[key] = { model: model, used: now() };
      evict();
      tick(true);
    }).catch(function (e) {
      if (gen !== scopeGen) return;
      delete loading[key];
      failed[key] = now();
      if (e && e.status === 409) resync();   // superseded: the state names the newer snapshot
    });
  }
  // every design is drawn in its own style ('optical' unless the server says 'bench'), the kept benches of the designs
  // off stage included: a new style shows at once, on the scene already there
  function styleOf(owner) {
    var doc = owner === HOME ? live.home : owner === EXAMPLE ? example.info : live.cases[owner];
    var told = doc && (owner === HOME || owner === EXAMPLE ? doc.scene_style : doc.sceneStyle);
    return told && told.style === 'bench' ? 'bench' : 'optical';
  }
  function restyle() {
    Object.keys(models).forEach(function (k) { models[k].model.setStyle(styleOf(models[k].model.owner)); });
  }
  // a cached bench whose attempt has moved on to another snapshot (or is gone) will not be featured again
  function staleModel(k) {
    var m = models[k].model, a = m.attemptKey ? live.atts[m.attemptKey] : null;
    return m.owner === HOME || !a || !a.snapshot || a.snapshot.snapshot_id !== m.snapshotId;
  }
  // an LRU of parsed attempt scenes, superseded ones first; the home scene stays (it is the fallback geometry while an
  // attempt's scene loads)
  function evict() {
    var keys = Object.keys(models).filter(function (k) { return k.indexOf(HOME + ':') !== 0 || !live.home || k !== modelKey(null, live.home); });
    if (keys.length <= MODEL_CACHE) return;
    keys.sort(function (a, b) { return (staleModel(b) - staleModel(a)) || models[a].used - models[b].used; });
    keys.slice(0, keys.length - MODEL_CACHE).forEach(function (k) {
      if (show.model === models[k].model) return;
      models[k].model.dispose();
      delete models[k];
    });
  }
  // in idle time, one at a time: the benches the director is likely to feature next (a result still to land, then
  // running cases by their latest start), while the cache has room beside the featured one; a switch then puts a
  // ready bench on stage. Never during a reveal.
  var warming = false;
  function prewarm() {
    if (warming || document.hidden || camDir.mode === 'reveal') return;
    var fa = featured();
    var held = 0;
    Object.keys(models).forEach(function (k) { if (!staleModel(k)) held++; });
    if (fa && fa.snapshot && !models[modelKey(fa, fa.snapshot)]) held++;    // the featured bench's own place
    if (held >= MODEL_CACHE) return;
    var t = now(), seen = Object.create(null), cands = [];
    visibleCases().forEach(function (C) {
      var pick = live.atts[show.autoAtt[C.key]] || autoPick(C);
      C.attList.forEach(function (a) {
        if (a === pick || (isCurrent(a) && !a.landed)) cands.push(a);
      });
    });
    cands = cands.filter(function (a) {
      if (seen[a.id] || a === fa || !a.snapshot) return false;
      seen[a.id] = true;
      var k = modelKey(a, a.snapshot);
      return !models[k] && !loading[k] && !(failed[k] && t - failed[k] < 10);
    });
    if (!cands.length) return;
    var rank = function (a) { return isCurrent(a) && !a.landed ? 2 : isRunning(a) ? 1 : 0; };
    cands.sort(function (a, b) {
      return rank(b) - rank(a) || Math.max(b.attemptSeenAt || 0, b.resultAt || 0) - Math.max(a.attemptSeenAt || 0, a.resultAt || 0);
    });
    var a = cands[0], snap = a.snapshot;
    warming = true;
    var go = function () {
      if (a.snapshot !== snap || models[modelKey(a, snap)] || loading[modelKey(a, snap)]) { warming = false; return; }
      loadModel(a, snap).then(function () { warming = false; }, function () { warming = false; });
    };
    if (window.requestIdleCallback) window.requestIdleCallback(go, { timeout: 2000 }); else setTimeout(go, 200);
  }
  setInterval(prewarm, 1500);

  function featured() { return show.attemptKey ? live.atts[show.attemptKey] || null : null; }

  // the featured attempt's own view. Without one it is asked for at once and every VIEW_ASK_S (then PIN_KEEP_S): the
  // request pins the attempt in the hub, which builds its session, and the snapshot follows as a live message. A pinned
  // attempt is asked for every PIN_KEEP_S (the hub keeps a pinned session alive). The reply says when there is none to
  // come: the hub has no such attempt or no Project of it (404), or its session has nothing to show and says why (its
  // Project cannot be read as one; the session keeps waiting for the file, and a snapshot it builds later still comes
  // as a message). `gone` is the note's words for it
  function keepView(t) {
    var a = featured();
    if (!a) { show.view = null; return; }
    var v = show.view;
    if (!v || v.key !== a.id) v = show.view = { key: a.id, since: t, askedAt: -1e9, inflight: false, gone: null };
    if (a.snapshot) v.gone = null;
    var every = !a.snapshot ? (t - v.since < VIEW_WAIT_S ? VIEW_ASK_S : PIN_KEEP_S) : show.pinned === a.id ? PIN_KEEP_S : 0;
    if (!every || v.inflight || document.hidden || t - v.askedAt < every) return;
    v.askedAt = t;
    v.inflight = true;
    var gen = scopeGen;
    fetchJSON(attemptPath(a) + '/snapshot').then(function (env) {
      v.inflight = false;
      if (gen !== scopeGen) return;   // the view of the previous scope's featured attempt
      var snap = env && (env.snapshot || env.last_valid_snapshot);
      v.gone = snap || !env || !env.error ? null
        : /^PROJECT_/.test(env.error.code) ? 'its Project cannot be shown' : 'its run cannot be shown';
    }, function (e) {
      v.inflight = false;
      if (gen !== scopeGen) return;
      if (e && e.status === 404) {   // else (503): still being prepared
        v.gone = e.code === 'PROJECT_UNAVAILABLE' ? 'its Project is no longer available' : 'no longer in the channel';
      }
    });
  }
  // why the featured attempt has no view of its own and will not get one soon (null: it has one, or it may still come)
  function viewMissing(a) {
    var v = show.view;
    if (!a || a.snapshot || !v || v.key !== a.id) return null;
    return v.gone || (now() - v.since >= VIEW_WAIT_S ? 'no view yet' : null);
  }
  // the bench of a case most recently on stage that is still built (another attempt's geometry of the same design)
  function caseBench(ck) {
    var best = null;
    Object.keys(models).forEach(function (k) {
      var m = models[k];
      if (m.model.owner === ck && (!best || m.used > best.used)) best = m;
    });
    return best ? best.model : null;
  }

  // the model to show for the featured attempt: its own latest snapshot; before it has one, its case's geometry on
  // stage, else the home geometry
  function wantedModel() {
    // a bundled example on show (or on its way) holds the stage until the user goes back to the project
    if (example.state !== 'off') return example.model || show.model;
    var a = featured();
    if (a && a.snapshot) {
      var m = ensureModel(a, a.snapshot);
      if (m) return m;
      // its snapshot is still loading: keep what is on screen if it is this case's geometry, else home
      if (show.model && show.model.owner === a.caseKey) return show.model;
    }
    // an attempt without a snapshot (a new one, one whose view is being built, one with none to show): its case's
    // bench stays, else another of its case's built benches comes (the page keeps the stage curtained for any other
    // case's bench while the attempt's own view may still come)
    if (a && !a.snapshot && show.model && show.model.owner === a.caseKey) return show.model;
    var cb = a && !a.snapshot ? caseBench(a.caseKey) : null;
    if (cb) return cb;
    // scoped, the home bench (the Viewer's own Project: often another conversation's delivered design) is never shown
    // as this design: nothing featured leaves the stage empty under the waiting card
    if (scoped()) return a ? show.model : null;
    if (live.home) {
      var h = ensureModel(null, live.home);
      if (h) return h;
    }
    // nothing else loaded yet: keep the geometry on screen (results stay hidden: resultVisible checks the attempt)
    return show.model;
  }

  // a result is visible only for the featured attempt, from its own snapshot's model
  function resultVisible() {
    if (onExample()) return show.model.hasTraced();   // an example is a computed result of its own
    var a = featured(), m = show.model;
    return !!(a && m && isCurrent(a) && m.attemptKey === a.id && m.snapshotId === a.snapshot.snapshot_id && m.hasTraced());
  }

  // A case can temporarily borrow a bench while its own snapshot loads. Only the exact
  // computed model on stage can be handed to Figure, including a pinned history entry.
  var figureButton = $('open-figure');
  figureButton.hidden = !(window.OSOFigure && window.OSOFigure.open);
  function figureModel() {
    var m = show.model, a = featured();
    if (!m || m !== stage.model || !m.doc || !m.hasTraced() || $('curtain').classList.contains('down')) return null;
    if (example.state !== 'off') {
      return example.state === 'shown' && onExample() && m === example.model ? m : null;
    }
    if (overviewOn() || !m.snapshotId) return null;
    if (a) {
      return m.owner === a.caseKey && show.caseKey === a.caseKey && resultVisible() ? m : null;
    }
    return !scoped() && !show.attemptKey && m.owner === HOME && live.home && live.home.is_current_result &&
      m.snapshotId === live.home.snapshot_id ? m : null;
  }
  function syncFigure() {
    window.OSOFigure?.check?.();
    var lang = LT.lang(), zh = lang === 'zh-CN';
    var disabled = figureButton.hidden || !figureModel();
    // closed, it says why, as the card beside it does
    var title = !disabled ? (zh ? '用当前结果制作论文插图' : 'Create a figure from the displayed result')
      : (example.state === 'off' && LP.resultHelp(featured(), isCurrent)) ||
        (zh ? '有已计算结果后可制图' : 'A computed result is required to create a figure');
    if (figureButton.lang === lang && figureButton.disabled === disabled && figureButton.title === title) return;
    figureButton.lang = lang;
    figureButton.disabled = disabled;
    var label = zh ? '制图' : 'Figure';
    figureButton.querySelector('span').textContent = label;
    figureButton.setAttribute('aria-label', label);
    figureButton.title = title;
  }
  function figureResult() {
    var m = figureModel(), a = featured();
    if (!m) return null;
    var name = onExample() ? example.name : a ? a.caseKey + '-a' + a.n : 'os-optics';
    return { scene: m.doc, name: name };
  }
  figureButton.addEventListener('click', function () {
    var result = figureResult();
    if (!result) { syncFigure(); return; }
    window.OSOFigure.open({ ...result, latest: figureResult });
  });

  // a featured case's bench is its own: until its scene is on the stage, the stage stays curtained; never for an
  // attempt that has no view to come (the stage shows what it has, and the note says why). (Embedded, the whole page
  // is held until the host's first theme arrives: live.css, on prefs.js's data-host-pending.)
  var noteEl = $('note');
  function holdStage() {
    var a = featured(), m = show.model;
    var miss = example.state !== 'off' ? null : viewMissing(a);
    var own = example.state !== 'off' || !a || !!(m && m.owner === a.caseKey) || !!miss;
    if (own !== show.ownBench) { show.ownBench = own; $('curtain').classList.toggle('hold', !own); }
    var note = '';
    if (miss && m && m.attemptKey !== a.id) {
      note = titleOf(a) + ' · ' + vtag(a) + ': ' + LT(miss) + ' · ' + (m.owner === a.caseKey
        ? (m.versionId ? LT("showing {v}'s bench", { v: m.versionId }) : LT("showing its case's bench"))
        : LT('showing the home bench'));
    }
    if (noteEl && noteEl.textContent !== note) noteEl.textContent = note;
  }
  function curtain(fn) {
    wantedModel();   // the newly featured attempt's bench starts loading now, under the curtain
    var c = $('curtain');
    c.classList.add('down');
    syncFigure();
    setTimeout(function () { fn(); c.classList.remove('down'); syncFigure(); }, 190);
  }

  // the selector's view of the cases: those with a tab, and an archived case (no tab) only while one of its attempts
  // is pinned from the Earlier picker, with nothing AUTO could pick (no running attempt, no result): AUTO returns to the
  // cases with tabs
  // (scoped: this conversation's cases, plus another case only while the user holds or pins it)
  function selectorCases() {
    var p = show.pinned ? live.atts[show.pinned] : null, PC = p ? live.cases[p.caseKey] : null;
    var extra = PC && PC.order < 0 ? [{ id: PC.key, running: false, fresh: false, finished: true, atts: {}, resultAt: null }] : [];
    var held = (scoped() || onlyOn()) && !selector.auto ? selector.featured : null;
    return visibleCases().filter(function (C) {
      if (C.attList.length && C.attList.every(function (a) { return a.activity === 'script'; }) && C.key !== held) return false;
      return shownCase(C) || C.key === held || (!!PC && PC.key === C.key);
    }).map(function (C) {
      var atts = Object.create(null), running = false, fresh = false;
      C.attList.forEach(function (a) {
        // (a script's evaluations have no Project to stage: never what AUTO puts on air)
        if (!counts(C, a) || a.activity === 'script') return;
        if (isRunning(a)) { atts[a.id] = 'running'; running = true; if (a.liveness !== 'late') fresh = true; }
        else if (isCurrent(a)) atts[a.id] = 'result';
      });
      var r = newestResult(C);
      return { id: C.key, running: running, fresh: fresh, finished: !running, atts: atts,
        resultAt: r ? (r.endedAt === null ? r.resultAt : r.endedAt) : null };
    }).concat(extra);
  }
  // the attempt a case on air shows: the pinned one; else AUTO's choice, which stays while it runs, while its result
  // is still to land or to come, and through a reveal; a start on the case, or a result of another of its attempts,
  // waits for a calm moment (a result while it is current and still to land: it is revealed and lands from the stage)
  function displayFor(C, t, busy) {
    var p = show.pinned ? live.atts[show.pinned] : null;
    if (p && p.caseKey === C.key) return p.id;
    var want = show.wantAtt[C.key];
    if (want && (!wantStands(want) || t - want.at > 25 || !counts(C, live.atts[want.key]))) { delete show.wantAtt[C.key]; want = null; }
    if (want && !busy) { delete show.wantAtt[C.key]; show.autoAtt[C.key] = want.key; return want.key; }
    var cur = live.atts[show.autoAtt[C.key]];
    if (cur && cur.caseKey === C.key && counts(C, cur)) {
      var onAir = cur.id === show.attemptKey;
      var keep = isRunning(cur) || (onAir && busy) || (isCurrent(cur) && !cur.landed) ||
        (onAir && t - (show.hintAt || -1e9) < HINT_S) ||
        (cur.end && cur.resultState === 'pending' && t - (cur.endedAt || 0) < HINT_S);
      if (keep) return cur.id;
    }
    var pick = autoPick(C);
    show.autoAtt[C.key] = pick ? pick.id : null;
    return pick ? pick.id : null;
  }

  function wantStands(want) {
    var w = live.atts[want.key];
    return want.result ? isCurrent(w) && !w.landed && !w.landing : isRunning(w);
  }
  // a result of the case on air that waits to be shown there (it lands from the stage, not from its tab)
  function wantedResult(a) {
    var w = show.wantAtt[a.caseKey];
    return !!w && w.result && w.key === a.id && a.caseKey === show.caseKey && !show.pinned && now() - w.at <= 25;
  }

  // director-level choice of case, attempt and model; called on events and a few times per second
  function tick(force) {
    var t = now();
    var list = selectorCases();
    // protect a reveal (and the first seconds of its hold) and an edit's ease from switches
    var holdFor = camDir.shot ? t - camDir.shot.t0 : 0;
    var busy = typeof camDir.isBusy === 'function' ? camDir.isBusy(t)
      : camDir.mode === 'reveal' || (camDir.mode === 'reveal-hold' && holdFor < 8);
    var editBusy = (typeof camDir.editBusy === 'function' ? camDir.editBusy() : camDir.mode === 'edit') && t - (show.editAt || 0) < 12;
    var ck = selector.tick(t, list, busy, editBusy);
    var caseChanged = ck !== show.caseKey;
    if (caseChanged && ck && selector.why && live.atts[selector.why.attempt] && live.atts[selector.why.attempt].caseKey === ck) {
      // the event that brought the case on air is what it shows
      show.autoAtt[ck] = selector.why.attempt;
      show.hintAt = t;
    }
    var C = ck ? live.cases[ck] : null;
    var ak = C ? displayFor(C, t, busy || editBusy) : null;
    var pinChanged = show.pinned !== show.pinnedShown;
    if (caseChanged || ak !== show.attemptKey || pinChanged) {
      var prev = show.caseKey;
      show.caseKey = ck;
      show.attemptKey = ak;
      show.pinnedShown = show.pinned;
      // the previous attempt's result leaves the stage and the card at once
      if (show.model && show.model.state) { show.model.state.traced = 0; show.model.state.spot = 0; }
      show.landWanted = null;
      panels.refresh(t);
      renderTabs();
      if ((caseChanged && (prev !== null || ck !== null)) || pinChanged) {
        show.attempt = null;
        curtain(function () { applyModel(true); });
        return;
      }
    }
    applyModel(force);
  }

  function rememberBench(m) {
    if (!m || m.owner === HOME || !m.versionId) return;
    show.benches = show.benches.filter(function (b) { return !(b.caseKey === m.owner && b.versionId === m.versionId); });
    show.benches.push({ caseKey: m.owner, versionId: m.versionId, model: m });
    if (show.benches.length > 8) show.benches.shift();
  }

  function applyModel() {
    var a = featured();
    var m = wantedModel();
    if (!m && !a && scoped() && show.model && example.state === 'off') {
      // waiting for this design's first visualization: the previous bench leaves the stage
      stage.setModel(null);
      camDir.setModel(null);
      show.model = null;
      show.modelCase = null;
      show.attempt = null;
    }
    if (m && m !== show.model) {
      // the same case getting its own (or newer) geometry keeps the director's plan; a switch starts fresh
      var keep = show.modelCase === show.caseKey && show.model !== null &&
        m.owner !== EXAMPLE && show.model.owner !== EXAMPLE;
      show.modelCase = show.caseKey;
      show.model = m;
      var receiver = planeChoices.has(m.owner) ? planeChoices.get(m.owner) : initialPlane;
      // A later result can arrive in a different order. Reuse only a choice present in that
      // scene. A ray selection belongs to one snapshot and never carries to another.
      m.unavailablePlane = null;
      if (m.planeId !== (receiver || null)) {
        if (!m.selectPlane(receiver)) {
          m.unavailablePlane = receiver;
          m.selectPlane(null);
        }
      }
      stage.setModel(m);
      camDir.setModel(m, { keepShot: keep });
      rememberBench(m);
      if (m.owner === HOME && !a) camDir.mode = 'idle';
      if (m.owner === EXAMPLE) camDir.onSettled();   // its light is shown whole, at once (no reveal)
      evict();
    }
    holdStage();
    syncFigure();
    renderScope();
    if (!show.model) return;
    if (show.model.owner === EXAMPLE) return;   // the featured attempt is directed on its own bench only
    if (a && show.attempt !== a.id && show.model.owner === a.caseKey) {
      // a new attempt on air (or a switch to this case): direct it from its state, located on its case's bench only
      // (while another case's bench stands in, the stage is held curtained and the attempt waits for its geometry)
      show.attempt = a.id;
      show.revealedFor = null;
      var running = a.status === 'running' && a.liveness !== 'lost';
      var freshStart = now() - (a.attemptSeenAt || 0) < 15 && running;
      var focus = a.changes ? show.model.locate(a.changes.targets, a.changes.ops) : null;
      show.focusPoint = focus;
      if (focus && freshStart) show.editAt = now();
      if (running) camDir.onAttempt(focus, freshStart);
      else if (!isCurrent(a)) camDir.onSettled();
    }
    if (a && resultVisible() && show.revealedFor !== a.id) {
      show.revealedFor = a.id;
      var freshResult = a.resultAt !== null && !a.landed && now() - a.resultAt < 12;
      if (shownBefore(a)) camDir.onSettled(); else camDir.onResult(!freshResult);
      noteShown(a);
    }
    if (!a && show.model.owner === HOME && camDir.mode !== 'idle' && camDir.mode !== 'settled') camDir.mode = 'idle';
  }

  // ================================================================================================ example
  // A bundled example design, shown when the workbench asks for one (its "See an example": os-optics.example.show
  // through embed-bridge.js, accepted only after the host's proof) or through window.__live.example.show. It is a
  // catalog-free Kit case that the Viewer server computes in memory (/api/examples/<name>; examples.py), never read
  // from or written into the workspace and with no model involved. It holds the stage read-only and is labelled as an
  // example; the user's own cases keep running underneath (their panels step aside while it is shown), and "Back to
  // your project" (or Escape, or the host selecting something of the project) returns to them.
  var EXAMPLE = '~example';   // the example bench's owner: never a case key, an attempt key or HOME
  var EXAMPLE_NAME = /^[a-z0-9][a-z0-9-]{0,63}$/;
  // state: off | loading | shown | failed; seq: the request a load belongs to (a later request or Back cancels it)
  var example = { state: 'off', name: null, seq: 0, info: null, model: null, rgbs: null };
  syncFigure();
  function onExample() { return !!(show.model && show.model.owner === EXAMPLE); }
  (function () {   // its styles (the CSP is style-src 'self': a style sheet of the page's own, never inline)
    var link = document.createElement('link');
    link.rel = 'stylesheet'; link.href = '/assets/live-example.css';
    document.head.appendChild(link);
  })();
  var exBar = null;
  function exampleBar() {
    if (exBar) return exBar;
    var bar = el('div', 'example-bar');
    bar.id = 'example-bar';
    bar.setAttribute('role', 'region');
    bar.hidden = true;
    var badge = el('span', 'ex-badge'), text = el('div', 'ex-text');
    var title = el('span', 'ex-title'), sub = el('span', 'ex-sub'), res = el('span', 'ex-res');
    text.appendChild(title); text.appendChild(sub); text.appendChild(res);
    var back = el('button', 'ex-back');
    back.type = 'button';
    back.addEventListener('click', function () { hideExample(); });
    bar.appendChild(badge); bar.appendChild(text); bar.appendChild(back);
    appEl.appendChild(bar);
    exBar = { bar: bar, badge: badge, title: title, sub: sub, res: res, back: back };
    return exBar;
  }
  function exampleResult(info) {
    var ts = info && Array.isArray(info.targets) ? info.targets : [];
    if (!ts.length) return '';
    var met = ts.filter(function (t) { return t && t.assessment === 'MET'; }).length;
    var line = LT('{met} of {n} targets met', { met: met, n: ts.length });
    var t = ts[0], b = t && t.bounds || {};
    if (t && num(t.value) !== null) {
      var v = fmtValue(t.value, t.unit), lim = num(b.maximum) !== null ? fmtValue(b.maximum, t.unit) : null;
      line += ' · ' + words(t.target_id) + ' ' + v.v + ' ' + v.u + (lim ? ' (≤ ' + lim.v + ' ' + lim.u + ')' : '');
    }
    return line;
  }
  function renderExample() {
    syncFigure();
    var on = example.state !== 'off';
    appEl.classList.toggle('example-on', on);
    if (!on && !exBar) return;
    var E = exampleBar();
    E.bar.hidden = !on;
    if (!on) return;
    var info = example.info, zh = LT.lang() === 'zh-CN';
    E.bar.setAttribute('aria-label', LT('Example'));
    E.bar.setAttribute('data-state', example.state);
    E.badge.textContent = LT('EXAMPLE');
    E.title.textContent = info ? (zh ? info.title_zh || info.title : info.title) : '';
    E.sub.textContent = example.state === 'loading' ? LT('Loading the example…')
      : example.state === 'failed' ? LT('The example could not be shown.')
        : LT('A read-only example that comes with OS Optics. It is not part of your project, and nothing is saved.');
    E.res.textContent = example.state === 'shown' ? exampleResult(info) : '';
    E.back.textContent = '← ' + LT('Back to your project');
  }
  // show the example `name` (null: the Viewer's default); true when the request was taken
  function showExample(name) {
    if (name !== undefined && name !== null && (typeof name !== 'string' || !EXAMPLE_NAME.test(name))) return false;
    if (name && name === example.name && example.state !== 'off' && example.state !== 'failed') return true;
    var seq = ++example.seq;
    example.state = 'loading';
    example.name = name || null;
    example.info = null;
    renderExample();
    var current = function () { return seq === example.seq; };
    (name ? Promise.resolve(name) : fetchJSON('/api/examples').then(function (list) {
      if (!list || typeof list.default !== 'string' || !EXAMPLE_NAME.test(list.default)) throw new Error('no default example');
      return list.default;
    })).then(function (n) {
      if (!current()) return null;
      example.name = n;
      var base = '/api/examples/' + encodeURIComponent(n);
      return fetchJSON(base).then(function (info) {
        if (!current()) return null;
        example.info = info;
        renderExample();
        return loadScene(base + '/scene');
      }).then(function (doc) {
        if (!doc || !current()) return null;
        var seen = Object.create(null), rgbs = [];
        (doc.beams || []).forEach(function (b) {
          var w = b && b.wavelength_nm;
          if (seen[w]) return;
          seen[w] = true;
          var c = wavelengthRGB(w);
          if (c) rgbs.push(c);
        });
        example.rgbs = rgbs.length ? rgbs : null;
        return LS.Model.build ? LS.Model.build(stage, doc) : new LS.Model(stage, doc);
      }).then(function (model) {
        if (!model) return null;
        model.setStyle(styleOf(EXAMPLE));
        model.owner = EXAMPLE; model.attemptKey = null; model.versionId = null; model.snapshotId = null;
        return stage.precompile ? stage.precompile(model) : model;
      });
    }).then(function (model) {
      if (!model) return;
      if (!current()) { model.dispose(); return; }
      var old = example.model;
      example.model = model;
      example.state = 'shown';
      renderExample();
      curtain(function () {
        applyModel();
        if (old && old !== show.model) old.dispose();
      });
    }).catch(function () {
      if (!current()) return;
      example.state = 'failed';
      renderExample();
    });
    return true;
  }
  // back to the project: the stage takes the project's bench again, the panels come back
  function hideExample() {
    if (example.state === 'off') return;
    example.seq++;
    example.state = 'off';
    example.name = null;
    example.info = null;
    renderExample();
    var old = example.model;
    example.model = null;
    show.attempt = null;   // the featured attempt is directed again on its own bench
    curtain(function () {
      applyModel();
      if (show.model === old) { stage.setModel(null); show.model = null; }   // nothing of the project built yet
      if (old) old.dispose();
      tick(true);
    });
  }

  // ================================================================================================ scope on the stage
  // the waiting card (no case of this conversation yet), which for a page without a scope or the whole workspace says how
  // the channel's first run gets here, and the reference banner (the user holds another conversation's case):
  // live-example.css styles them. An example on show has its own bar and hides them
  var scopeUI = null, scopeKey = '';
  function scopeElements() {
    if (scopeUI) return scopeUI;
    var app = $('live-app');
    var card = el('div', 'scope-card');
    card.id = 'scope-card';
    card.setAttribute('role', 'status');
    card.hidden = true;
    var ct = el('div', 'sc-title'), cs = el('div', 'sc-sub');
    card.appendChild(el('i', 'sc-beat'));
    card.appendChild(ct); card.appendChild(cs);
    var bar = el('div', 'scope-bar');
    bar.id = 'scope-bar';
    bar.setAttribute('role', 'region');
    bar.hidden = true;
    var badge = el('span', 'sb-badge'), text = el('div', 'sb-text'), bt = el('span', 'sb-title'), bs = el('span', 'sb-sub');
    text.appendChild(bt); text.appendChild(bs);
    var back = el('button', 'sb-back');
    back.type = 'button';
    back.addEventListener('click', function () { resumeAuto(); });
    bar.appendChild(badge); bar.appendChild(text); bar.appendChild(back);
    app.appendChild(card);
    app.appendChild(bar);
    scopeUI = { card: card, ct: ct, cs: cs, start: false, bar: bar, badge: badge, bt: bt, bs: bs, back: back };
    return scopeUI;
  }
  // the command that starts a run: the channel this page reads is named where it is not one a run finds by itself (its
  // workspace's, or the Kit's cache of the Project's folder)
  function startCommand() {
    var c = live.channel || '', own = !c || /\/\.os-optics\/live$|\/os-optics-kit\/live\//.test(c);
    return ['os-optics-kit live run PROJECT', '--out-dir RUN', '--case ID'].concat(own ? [] : '--channel "' + c + '"');
  }
  function renderScope() {
    var st = scopeState(), exOn = example.state !== 'off';
    var C = st === 'reference' ? live.cases[show.caseKey] : null;
    var origin = C ? caseOrigin(C) : '';
    // its own cases are all narrowed away ("This conversation only"): the card says so instead of an empty stage
    var narrowed = st === 'own' && !show.caseKey && narrowedAway();
    // (the workspace's requirement cards say where its work stands themselves)
    var start = (st === 'off' || st === 'workspace') && !overviewOn() && live.loaded && !Object.keys(live.atts).length;
    var key = st + '|' + exOn + '|' + origin + '|' + scope.mode + '|' + narrowed + '|' + start + '|' + LT.lang();
    if (key === scopeKey) return;
    scopeKey = key;
    var app = $('live-app');
    if (app.getAttribute('data-scope') !== st) app.setAttribute('data-scope', st);
    if ((st === 'off' || st === 'workspace') && !scopeUI && !start) return;
    var U = scopeElements(), req = byDesign();
    U.start = start && !exOn;
    U.card.hidden = !(st === 'waiting' || narrowed || start) || exOn;
    U.bar.hidden = st !== 'reference' || exOn;
    U.card.setAttribute('data-why', start ? 'start' : narrowed ? 'narrowed' : 'waiting');
    U.ct.textContent = start ? LT('No live run yet. Start one with this command and it appears here:')
      : narrowed ? LT('This conversation has not run anything for this requirement yet')
      : LT(req ? "Waiting for this requirement's first visualization" : "Waiting for this conversation's first visualization");
    U.cs.textContent = start ? '' : narrowed ? LT('Other conversations have. Turn off "This conversation only" to see their results.')
      : LT(req
        ? 'It appears here as soon as a run is published for this requirement. Results of other requirements in this workspace are put away: choose "Whole workspace" to see them.'
        : 'It appears here as soon as this conversation publishes a run. Results of other conversations in this workspace are put away: choose "Whole workspace" to see them.');
    if (start) startCommand().forEach(function (part, i) { U.cs.append(i ? ' ' : '', el('span', null, part)); });
    var what = LT(req ? 'Reference result, not this requirement' : "Reference result, not this conversation's");
    U.bar.setAttribute('aria-label', what);
    U.bar.setAttribute('data-origin', origin);
    U.badge.textContent = LT('REFERENCE');
    U.bt.textContent = what;
    U.bs.textContent = LT(req
      ? (origin === 'unlinked' ? 'Recorded without a requirement (the history of this workspace). It is not evidence for this requirement.'
        : 'Published for another requirement in this workspace. It is not evidence for this requirement.')
      : origin === 'unlinked' ? "Published outside any conversation. It is not evidence for this conversation's work."
        : "Published by another conversation in this workspace. It is not evidence for this conversation's work.");
    U.back.textContent = '← ' + LT(req ? 'Back to this requirement' : 'Back to this conversation');
    relayout();   // the columns start under a banner that reaches over them, the bench stays clear of either
  }

  // ================================================================================================ selection
  // a tab holds its case (AUTO off; the stage follows the case's display attempt); a version-tree pick pins one attempt
  // (AUTO off; nothing moves it); AUTO hands the choice back to the director. None of them touches a case's current
  // version. Each is a choice of the project's own: it ends an example on show
  // (while the workspace's cards are on show, the case's requirement is opened first)
  function requirementOf(C) { return C.design || C.designs[0] || HISTORY; }
  function holdCase(ck) {
    if (!live.cases[ck]) return;
    if (overviewOn()) openRequirement(requirementOf(live.cases[ck]));
    hideExample();
    show.pinned = null;
    selector.hold(ck, now());
    tick(true);
    keepView(now());   // its view asked for now, not at the next frame
    renderTabs();
  }
  function pinAttempt(key) {
    var a = live.atts[key];
    if (!a) return;
    if (overviewOn()) openRequirement(a.design || requirementOf(live.cases[a.caseKey]));
    hideExample();
    show.pinned = key;
    selector.hold(a.caseKey, now());
    tick(true);
    keepView(now());
    renderTabs();
  }
  function resumeAuto() {
    hideExample();
    show.pinned = null;
    selector.resume();
    renderTabs();
    tick(true);
  }

  // ================================================================================================ tabs
  // a tab per group (a solution with its files, else one design case), in the order first seen: status glyph, the
  // solution's title or name (else the case's title), agent chip, the activity or latest result of the case it stands
  // for; beside it the disclosure of its files and their version trees
  var tabsNav = $('tabs'), tabsEl = $('tabs-track'), autoEl = $('auto');
  var tabEls = Object.create(null);         // group key -> {wrap, tab, toggle, ...}
  function phaseText(a) {
    var r = a.last, pct = '';
    if (r && num(r.total) && r.total > 0 && num(r.done) !== null) pct = ' ' + Math.round(clamp(r.done / r.total, 0, 1) * 100) + '%';
    if (a.liveness === 'late' && !pct) return LT('quiet');
    return (a.phase ? LT.word(words(a.phase)) : LT('starting')) + pct;
  }
  // a case's line: what runs ("v3 · trace 41%", "2 runs in progress"), else its latest attempt's outcome ("v3 4/5",
  // "v3 failed", "v3 replaced"); idle before its first attempt
  function caseLine(C) {
    var mine = C.attList.filter(function (x) { return counts(C, x); });
    var run = mine.filter(isRunning);
    if (run.length > 1) return { status: 'running', txt: LT('{n} runs in progress', { n: run.length }), st: '' };
    if (run.length === 1) {
      var r = run[0];
      return { status: 'running', txt: (r.versionId || 'a' + r.n) + ' · ' + phaseText(r), st: r.paths > 0 ? compact(r.paths) : '' };
    }
    var a = mine[mine.length - 1];
    if (!a) return { status: 'idle', txt: C.current || '', st: '' };
    var v = a.versionId || 'a' + a.n;
    if (isCurrent(a)) {
      var res = LP.resultMark(a.snapshot);
      return { status: 'finished', txt: v, st: res.text, tone: res.tone, said: res.said, about: LP.resultAbout(a.snapshot) };
    }
    var word = LP.resultWord(a, isCurrent);
    if (word === 'pending') return { status: 'finished', txt: v, st: '', pending: true };
    if (word) return { status: 'finished', txt: v + ' ' + LT(word), st: '', stale: true, why: LT(LP.resultWhy(word)) };
    if (a.status === 'failed') return { status: 'failed', txt: v + ' ' + LT('failed'), st: '✕' };
    if (a.status === 'cancelled') return { status: 'cancelled', txt: v + ' ' + LT('stopped'), st: '–' };
    if (a.status === 'lost' || a.liveness === 'lost') return { status: 'lost', txt: v + ' ' + LT('lost'), st: '' };
    if (a.superseded) return { status: 'lost', txt: v + ' ' + LT('superseded'), st: '' };
    return { status: 'running', txt: v, st: '' };
  }
  function newestAgent(C) {
    for (var i = C.attList.length - 1; i >= 0; i--) if (C.attList[i].agent !== null) return String(C.attList[i].agent);
    return C.agents[0] || null;
  }
  // ---- groups on the page
  function visibleGroups() { return live.groupOrder.map(function (k) { return live.groups[k]; }); }
  function groupOfKey(ck) { var C = ck ? live.cases[ck] : null; return C ? C.group || null : null; }
  function tabOf(ck) { var G = groupOfKey(ck); return G ? tabEls[G.key] || null : null; }
  function groupListed(G) { return G.cases.some(listed); }
  // the cases of a group the page lists (a group put away: all of them, drawn as they would be)
  function groupCases(G) {
    if (G.cases.length === 1) return G.cases;
    var list = G.cases.filter(listed);
    return list.length ? list : G.cases;
  }
  function runningIn(C) {
    var n = 0;
    C.attList.forEach(function (a) { if (counts(C, a) && isRunning(a)) n++; });
    return n;
  }
  // the case a group's tab stands for: the one on the stage, else one that runs, else the one last active
  function leadCase(G) {
    var list = groupCases(G);
    if (list.length === 1) return list[0];
    var best = null, br = -1, bt = -1;
    for (var i = 0; i < list.length; i++) {
      var C = list[i];
      if (C.key === show.caseKey) return C;
      var r = runningIn(C) ? 1 : 0, t = lastActivity(C) || 0;
      if (r > br || (r === br && t >= bt)) { best = C; br = r; bt = t; }
    }
    return best;
  }
  // a group's line: its lead case's, named by its file where the tab carries the solution's name; several runs across
  // its files are counted together
  function groupLine(G, C) {
    var line = caseLine(C);
    if (!G.line) return line;
    var list = groupCases(G);
    if (list.length > 1) {
      var run = 0;
      list.forEach(function (c) { run += runningIn(c); });
      if (run > 1) return { status: 'running', txt: LT('{n} runs in progress', { n: run }), st: '' };
    }
    if (C.title && C.title !== G.seat.name) line.txt = C.title + (line.txt ? ' · ' + line.txt : '');
    return line;
  }
  // the words of a solution's status the page shows
  var SOLUTION_STATUS = { active: 'In progress', abandoned: 'Abandoned', chosen: 'Chosen' };
  // the next tab on show from place `i` on, going `step` (the tabs a scope puts away are passed over)
  function focusTab(i, step) {
    var n = live.groupOrder.length;
    for (var tries = 0; tries < n; tries++, i += step) {
      var E = tabEls[live.groupOrder[((i % n) + n) % n]];
      if (E && !E._away) { E.tab.focus(); return; }
    }
  }
  function holdGroup(gk) {
    var G = live.groups[gk], C = G ? leadCase(G) : null;
    if (C) holdCase(C.key);
  }
  function makeTab(gk) {
    var E = { wrap: el('span', 'tabw'), tab: el('div', 'tab'), glyph: el('span', 'glyph'), who: el('span', 'who'),
      act: el('span', 'act'), label: el('span', 'label'), st: el('span', 'st'), toggle: el('button', 'vt-toggle'),
      org: el('span', 'org'), files: el('span', 'files'), conv: el('span', 'conv') };
    // a selector, not a tab: there are no tab panels, and its version-tree toggle sits beside it in the group
    E.tab.setAttribute('role', 'button');
    E.tab.tabIndex = 0;
    E.tab.appendChild(E.glyph);
    var txt = el('span', 'txt'), sub = el('span', 'sub');
    sub.appendChild(E.org); sub.appendChild(E.conv); sub.appendChild(E.who); sub.appendChild(E.files); sub.appendChild(E.act);
    txt.appendChild(sub); txt.appendChild(E.label);
    E.tab.appendChild(txt);
    E.tab.appendChild(E.st);
    E.tab.appendChild(el('span', 'rx'));
    E.tab.addEventListener('click', function () { holdGroup(gk); });
    E.tab.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); holdGroup(gk); }
      else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        e.preventDefault();
        var step = e.key === 'ArrowRight' ? 1 : -1;
        focusTab(live.groupOrder.indexOf(gk) + step, step);
      }
    });
    E.toggle.type = 'button';
    E.toggle.setAttribute('aria-expanded', 'false');
    E.toggle.setAttribute('aria-controls', 'vtree');
    E.toggle.setAttribute('aria-haspopup', 'dialog');
    E.toggle.appendChild(el('i'));
    E.toggle.addEventListener('click', function () {
      var G = live.groups[gk];
      if (!G) return;
      if (vtree.isOpen() && groupOfKey(vtree.caseKey) === G) vtree.close(true);
      else vtree.open(leadCase(G).key);
    });
    E.wrap.appendChild(E.tab);
    E.wrap.appendChild(E.toggle);
    return E;
  }
  var stripKey = '';
  function renderTabs() {
    // a group that is gone (its only case moved to the group of the line it names) leaves the strip
    Object.keys(tabEls).forEach(function (k) { if (!live.groups[k]) { tabEls[k].wrap.remove(); delete tabEls[k]; } });
    var fa = featured(), onG = groupOfKey(show.caseKey), pinG = show.pinned && live.atts[show.pinned]
      ? groupOfKey(live.atts[show.pinned].caseKey) : null;
    var solutions = false;
    live.groupOrder.forEach(function (gk, i) {
      var G = live.groups[gk], C = leadCase(G);
      var E = tabEls[gk] || (tabEls[gk] = makeTab(gk));
      if (tabsEl.children[i] !== E.wrap) tabsEl.insertBefore(E.wrap, tabsEl.children[i] || null);
      var lead = fa && fa.caseKey === C.key ? fa : autoPick(C);
      var wave = lead ? lead.wave : NEUTRAL_ACCENT;
      if (E._accent !== G.color) { E._accent = G.color; E.wrap.style.setProperty('--accent', G.color); }
      if (E._wave !== wave) { E._wave = wave; E.tab.style.setProperty('--wave', wave); }
      var line = groupLine(G, C);
      var on = onG === G;
      var origin = caseOrigin(C);
      var cls = 'tab ' + line.status + (line.tone && line.tone !== 'met' ? ' ' + line.tone : '') + (line.pending ? ' pending' : '') + (line.stale ? ' stale' : '') +
        (origin ? ' foreign' : '');
      if (on) cls += ' on';
      if (on && !selector.auto) cls += ' held';
      if (on && pinG === G) cls += ' hist';
      if (E.tab.className !== cls) E.tab.className = cls;
      // a group the scope does not list: its tab is put away (the scope control says how many cases are)
      var away = !groupListed(G);
      if (E._away !== away) { E._away = away; E.wrap.classList.toggle('away', away); E.wrap.hidden = away; }
      if (!away && G.line) solutions = true;
      if (on) E.tab.setAttribute('aria-current', 'true'); else E.tab.removeAttribute('aria-current');
      var files = groupCases(G), name = G.seat.name, agent = newestAgent(C), all = [];
      files.forEach(function (c) { c.agents.forEach(function (x) { if (all.indexOf(x) < 0) all.push(x); }); });
      var agents = all.length ? all.join(', ') : (agent || LT('local'));
      // a solution the requirement's tree marks as chosen or abandoned says so (its tab is dimmed when abandoned)
      var info = G.line ? solutionInfo(G.line.design, G.line.name) : null;
      var status = info && (info.status === 'chosen' || info.status === 'abandoned') ? info.status : '';
      if (E._status !== status) {
        E._status = status;
        E.wrap.classList.toggle('chosen', status === 'chosen');
        E.wrap.classList.toggle('abandoned', status === 'abandoned');
      }
      if (E._sol !== !!G.line) { E._sol = !!G.line; E.wrap.classList.toggle('sol', E._sol); }
      var orgText = scope.mode === 'workspace' ? designTag(C) : originText(origin) || (status ? LT(SOLUTION_STATUS[status]) : '');
      var others = G.line ? files.map(function (c) { return c.title; }).filter(function (t) { return t && t !== name; }) : [];
      // whose runs they are: said on the tab when they are all another conversation's, in its title either way
      var conv = origin ? '' : conversationOfCases(files);
      var convText = conv === 'own' ? LT('this conversation') : conv === 'other' ? LT('another conversation')
        : conv === 'none' ? LT('No recorded conversation') : '';
      if (conv) E.tab.setAttribute('data-conversation', conv); else E.tab.removeAttribute('data-conversation');
      var convShown = conv === 'other' ? convText : '';
      if (E.conv.textContent !== convShown) E.conv.textContent = convShown;
      var title = name + (others.length ? ' · ' + others.join(', ') : '') + (orgText ? ' · ' + orgText : '') +
        (convText ? ' · ' + convText : '') + ' · ' +
        LT(all.length > 1 ? 'agents: {who}' : 'agent: {who}', { who: agents }) +
        (info && info.status === 'abandoned' && nameOf(info.reason) ? ' · ' + info.reason : '') +
        (line.about ? ' · ' + line.about : '') + (line.why ? ' · ' + line.txt + ': ' + line.why : '');
      if (E.org.textContent !== orgText) E.org.textContent = orgText;
      if (origin) E.tab.setAttribute('data-origin', origin); else E.tab.removeAttribute('data-origin');
      var group = scope.mode === 'workspace' ? (C.design || C.designs[0] || '~') : null;
      if (group) E.tab.setAttribute('data-design', group); else E.tab.removeAttribute('data-design');
      if (G.line) E.tab.setAttribute('data-solution', G.line.name); else E.tab.removeAttribute('data-solution');
      if (E.tab.title !== title) E.tab.title = title;
      if (E.label.textContent !== name) E.label.textContent = name;
      var who = agent || '';
      if (E.who.textContent !== who) { E.who.textContent = who; E.who.title = agents; }
      var nf = files.length > 1 ? LT('{n} files', { n: files.length }) : '';
      if (E.files.textContent !== nf) E.files.textContent = nf;
      if (E.act.textContent !== line.txt) E.act.textContent = line.txt;
      if (E.st.textContent !== line.st) E.st.textContent = line.st;
      LP.sayMark(E.st, line.said);
      var lab = files.length > 1 ? LT('Files and version history of {title}', { title: name })
        : LT('Version history of {title}', { title: C.title });
      if (E.toggle.getAttribute('aria-label') !== lab) E.toggle.setAttribute('aria-label', lab);
      var open = vtree.isOpen() && groupOfKey(vtree.caseKey) === G;
      E.toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      E.toggle.classList.toggle('open', open);
    });
    // what the strip and the seats hold: solutions once one is listed, else design cases
    var sk = (solutions ? 's' : 'c') + LT.lang();
    if (sk !== stripKey) {
      stripKey = sk;
      stripWord = solutions ? 'Solutions' : 'Design cases';
      tabsNav.setAttribute('aria-label', LT(stripWord));
      labelWorkspace();
    }
    autoEl.classList.toggle('on', selector.auto);
    var onAir = show.caseKey ? live.cases[show.caseKey] : null;
    earlier.button.classList.toggle('on', !!onAir && onAir.order < 0);
    earlier.render();
    vtree.render();
    renderScopeSel();
    renderOverview(false);
    show.tabsDirty = true;
  }
  var stripWord = 'Design cases';
  // the scope control: what the page lists, "Current requirement" or "Whole workspace"; beside it the filter "This
  // conversation only"; before the tabs, the way back from a requirement opened from the workspace's cards. Shown
  // once a host named a conversation or a requirement (standalone there is nothing to choose between); the control's
  // title counts the cases the scope and the filter put away
  var scopeSel = $('scopesel'), onlyBtn = $('convonly'), crumbEl = $('reqcrumb'), crumbBack = $('reqback'),
    crumbName = $('reqname'), scopeSelKey = '';
  var SCOPE_NAME = { design: 'Current requirement', conversation: 'Current requirement', workspace: 'Whole workspace' };
  var SCOPE_HINT = {
    design: 'Only the runs of the requirement this conversation works on',
    conversation: 'This conversation has no requirement yet: only its own runs',
    workspace: 'Every requirement of this workspace'
  };
  function renderScopeSel() {
    if (!scopeSel) return;
    var choices = scopeChoices(), other = 0, narrowed = 0, visit = browsing();
    if (scoped() || onlyOn()) awayCases().forEach(function (C) { if (ownCase(C)) narrowed++; else other++; });
    var shown = visit ? 'workspace' : scope.mode;
    var key = [choices.join(','), shown, other, narrowed, onlyOn(), onlyAvailable(), onlyFixed(), scope.session !== null,
      host.mode, visit ? requirementName(scope.design) : '', LT.lang()].join('|');
    if (key === scopeSelKey) return;
    scopeSelKey = key;
    stripSoon();   // the strip of controls may take another row
    scopeSel.hidden = choices.length < 2;
    // (live.css: a phone-wide window gives the strip of controls a second row while the scope's controls are in it)
    $('live-app').classList.toggle('scope-ctl', host.mode !== 'off' && (choices.length >= 2 || scope.session !== null));
    scopeSel.innerHTML = '';
    choices.forEach(function (m) {
      var o = el('option', null, LT(SCOPE_NAME[m]));
      o.value = m;
      o.title = LT(SCOPE_HINT[m]);
      scopeSel.appendChild(o);
    });
    scopeSel.value = shown;
    scopeSel.setAttribute('aria-label', LT('What the page shows'));
    scopeSel.setAttribute('data-away', String(other + narrowed));
    scopeSel.title = LT('What the page shows') + ': ' + LT(SCOPE_HINT[shown] || '') +
      (other ? ' · ' + LT(other === 1 ? '{n} case of other requirements is put away' : '{n} cases of other requirements are put away', { n: other }) : '') +
      (narrowed ? ' · ' + LT(narrowed === 1 ? '{n} case of other conversations is put away' : '{n} cases of other conversations are put away', { n: narrowed }) : '');
    if (onlyBtn) {
      var on = onlyOn(), can = onlyAvailable();
      onlyBtn.hidden = host.mode === 'off' || (choices.length < 2 && scope.session === null);
      onlyBtn.textContent = LT('This conversation only');
      onlyBtn.classList.toggle('on', on);
      onlyBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
      // not `disabled`: its reason stays within reach of the pointer and the keyboard
      if (can) onlyBtn.removeAttribute('aria-disabled'); else onlyBtn.setAttribute('aria-disabled', 'true');
      var why = scope.session === null ? 'No conversation is open here, so there is nothing to narrow the list to'
        : onlyFixed() ? 'This conversation has no requirement yet, so the page already lists its own runs only'
          : on ? 'Listing only what this conversation ran. Press to list everything again'
            : 'List only what this conversation ran';
      onlyBtn.title = LT(why);
      onlyBtn.setAttribute('aria-label', LT('This conversation only') + ': ' + LT(why));
    }
    if (crumbEl) {
      crumbEl.hidden = !visit;
      if (visit) {
        crumbBack.textContent = '← ' + LT('All requirements');
        crumbBack.title = LT('Back to the requirements of this workspace');
        crumbName.textContent = requirementName(scope.design);
        crumbName.title = crumbName.textContent;
      }
    }
  }
  if (scopeSel) scopeSel.addEventListener('change', function () { chooseScope(scopeSel.value); scopeSel.blur(); });
  if (onlyBtn) onlyBtn.addEventListener('click', function () { if (onlyAvailable()) setOnly(!onlyOn()); });
  if (crumbBack) crumbBack.addEventListener('click', function () { closeRequirement(); });
  autoEl.addEventListener('click', resumeAuto);

  // the version tree of one case: a popover under its tab (LivePanels.VersionTree draws it and handles its keys)
  var vtree = new LP.VersionTree({
    live: live, isCurrent: isCurrent, isRunning: isRunning, editSummary: function (ch) { return editText(ch, null); },
    onAir: function () { return show.attemptKey; }, pinned: function () { return show.pinned; },
    // an archived case has no tab: its tree hangs under the Earlier button, which takes focus back
    anchor: function (ck) { var E = tabOf(ck); return E ? E.tab : earlier.button; },
    toggle: function (ck) { var E = tabOf(ck); return E ? E.toggle : earlier.button; },
    pick: pinAttempt, changed: function () { renderTabs(); }, versionOrigin: versionOrigin,
    // the files of the case's solution (its group), where it has more than one: the tree's file row
    files: function (ck) { var G = groupOfKey(ck); return G && G.line ? groupCases(G) : []; },
    pickFile: holdCase, caseLine: caseLine, attemptNote: conversationText,
    treeOn: function () { return !!(window.OSOpticsTree && window.OSOpticsTree.enabled()); }
  });
  // the version tree's node links (◆) follow the design tree's availability
  if (window.OSOpticsTree) window.OSOpticsTree.onEnabled = function () { vtree.key = ''; vtree.render(); };

  // the archived cases (no tab, no seat, never featured by AUTO, no flights, not in the rates), browsable from the
  // Earlier picker at the end of the case strip: a pick opens the case's version tree, whose picks pin like any other
  // (a case that was shown with a tab keeps it: tabs never leave while the page lives)
  function lastActivity(C) {
    var t = num(C.createdT) || 0;
    C.attList.forEach(function (a) { t = Math.max(t, num(a.finishedT) || 0, num(a.startedT) || 0, num(a.beatT) || 0); });
    Object.keys(C.versions).forEach(function (v) { t = Math.max(t, num(C.versions[v].created_t) || 0); });
    return t || null;
  }
  function earlierCases() {
    return Object.keys(live.cases).map(function (k) { return live.cases[k]; }).filter(function (C) {
      return C.archived && C.order < 0;
    }).map(function (C) {
      return { key: C.key, title: C.title, agent: newestAgent(C), lastT: lastActivity(C), current: C.current };
    }).sort(function (x, y) { return (y.lastT || 0) - (x.lastT || 0) || (x.key < y.key ? -1 : x.key > y.key ? 1 : 0); });
  }
  var earlier = new LP.Earlier({
    cases: earlierCases, open: function (ck) { vtree.open(ck); },
    onOpen: function () { if (vtree.isOpen()) vtree.close(false); },
    refocus: function (ck) { var E = tabOf(ck), t = E ? E.tab : $('auto'); if (t) t.focus(); }
  });

  // camera direction: directed (the director's shots) or fixed wide (HOME, still); independent of AUTO / pinned.
  // `D` or the button toggles; ?camera=wide starts fixed wide. A drag still turns the camera; it eases back after.
  var camdirEl = $('camdir');
  if (!camdirEl) {
    camdirEl = el('button', 'camdir');
    camdirEl.type = 'button';
    camdirEl.id = 'camdir';
    autoEl.parentNode.insertBefore(camdirEl, autoEl);
  }
  function labelCamdir() {
    camdirEl.textContent = LT('DIRECT');
    camdirEl.title = LT('Camera direction (D)');
  }
  labelCamdir();
  function renderCamdir() {
    camdirEl.classList.toggle('on', camDir.directed);
    camdirEl.setAttribute('aria-pressed', camDir.directed ? 'true' : 'false');
  }
  // the choice lasts for this tab's session (a trip to the audit page and back keeps it); ?camera= wins
  var CAM_KEY = 'os-optics-kit.live.camera';
  var camExplicit = false;   // the viewer chose (D, the control, ?camera=, earlier in this tab's session)
  function setDirected(on) {
    camExplicit = true;
    camDir.setDirected(on);
    renderCamdir();
    try { sessionStorage.setItem(CAM_KEY, on ? 'directed' : 'wide'); } catch (e) { /* storage off: this page only */ }
  }
  camdirEl.addEventListener('click', function () { setDirected(!camDir.directed); });
  var camQ = /[?&]camera=(wide|directed)(&|$)/.exec(location.search), camS = null;
  try { camS = sessionStorage.getItem(CAM_KEY); } catch (e) { camS = null; }
  // reduced motion (the system setting): the camera holds still unless the viewer chose the directed camera
  var reducedMotion = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  var camChoice = camQ ? camQ[1] : camS;
  if (camChoice) camExplicit = true;
  // the workspace layout (prefs.js) keeps the camera where the engineer puts it unless the directed camera is chosen;
  // the presentation is directed
  if (camChoice === 'wide') camDir.setDirected(false);
  else if (!camChoice && (reducedMotion || isWorkspace())) camDir.setDirected(false, { automatic: true });
  renderCamdir();
  // hold this view (the button or `H`): the camera stays as the viewer has it, still open to orbit, pan and zoom,
  // until the viewer releases it or goes to another design. Not stored: a framing belongs to the bench on screen.
  var holdEl = $('holdview');
  camDir.onHold = function (held) {
    holdEl.classList.toggle('on', held);
    holdEl.setAttribute('aria-pressed', held ? 'true' : 'false');
  };
  function toggleHold() { camDir.setHeld(!camDir.held); }
  holdEl.addEventListener('click', toggleHold);
  // overflow: the featured tab stays in view; a wheel scrolls the row; the edges fade where tabs continue
  tabsNav.addEventListener('wheel', function (e) {
    // the workspace's tabs wrap to rows (live-workspace.css): past its last row the bar scrolls up and down by itself
    if (workspaceOn) { show.tabsScrolledAt = now(); return; }
    if (tabsNav.scrollWidth <= tabsNav.clientWidth) return;
    tabsNav.scrollLeft += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY);
    show.tabsScrolledAt = now();
    e.preventDefault();
  }, { passive: false });
  tabsNav.addEventListener('scroll', function () { if (vtree.isOpen()) vtree.place(); });
  function keepTabInView(t) {
    if (workspaceOn) {
      // the workspace: rows of tabs; when there are more rows than the bar shows, the featured tab's row is in view
      tabsNav.classList.remove('fl', 'fr');
      if (tabsNav.scrollHeight <= tabsNav.clientHeight + 1 || t - (show.tabsScrolledAt || -99) < 6 || vtree.isOpen()) return;
      var W = tabOf(show.caseKey);
      if (!W) return;
      var tp = W.wrap.offsetTop, bt = tp + W.wrap.offsetHeight, wantY = tabsNav.scrollTop;
      if (tp < wantY) wantY = tp;
      else if (bt > wantY + tabsNav.clientHeight) wantY = bt - tabsNav.clientHeight;
      if (Math.abs(wantY - tabsNav.scrollTop) > 1) tabsNav.scrollTop = wantY;
      return;
    }
    var over = tabsNav.scrollWidth > tabsNav.clientWidth + 1;
    tabsNav.classList.toggle('fl', over && tabsNav.scrollLeft > 2);
    tabsNav.classList.toggle('fr', over && tabsNav.scrollLeft < tabsNav.scrollWidth - tabsNav.clientWidth - 2);
    if (!over || t - (show.tabsScrolledAt || -99) < 6 || vtree.isOpen()) return;
    var E = tabOf(show.caseKey);
    if (!E) return;
    var l = E.wrap.offsetLeft, r = l + E.wrap.offsetWidth, pad = 48;
    var want = tabsNav.scrollLeft;
    if (l - pad < want) want = Math.max(0, l - pad);
    else if (r + pad > want + tabsNav.clientWidth) want = r + pad - tabsNav.clientWidth;
    if (Math.abs(want - tabsNav.scrollLeft) > 1) tabsNav.scrollLeft = approach(tabsNav.scrollLeft, want, 6, 1 / 30);
  }
  function tabPoint(ck) {
    var E = tabOf(ck);
    if (!E) return null;
    var r = panels.box(E.tab), nav = panels.box(tabsNav);
    var cx = clamp(r.left + r.width / 2, nav.left + 8, nav.right - 8);
    return { x: cx, y: r.bottom + (workspaceOn ? -1 : 3 * flows.S) };
  }

  // ================================================================================================ panels + flows
  // the attempts the history strip and the pulse between calls read: those of the cases the page lists (every case under the
  // workspace's cards), the ones that speak for their case
  function historyAttempts() {
    var out = [], all = overviewOn();
    visibleCases().forEach(function (C) {
      if (!C || (!all && !listed(C))) return;
      C.attList.forEach(function (a) { if (counts(C, a)) out.push(a); });
    });
    return out;
  }
  // a command's seat: its solution's, where the page lists it; else one of its own (the agent's, neutral)
  function commandSeat(c) {
    var G = c && c.solution ? live.groups[GROUP + (c.design || '') + '~' + c.solution] : null;
    if (G && groupListed(G)) return G.seat;
    // (`word`: the name is the page's own word, so it follows the language)
    var agent = c && c.agent ? String(c.agent) : null;
    return { key: '~cmd', name: agent || LT('assistant'), word: agent ? null : 'assistant', color: NEUTRAL_ACCENT, order: 1e9 };
  }
  // when the work last moved (server s), on which seat, and whether something runs now: between two calls of the
  // agent's (nothing runs) the deck shows a pulse with the time since (live-panels.js renderThink)
  function lastCall() {
    var best = null, busy = false;
    historyAttempts().forEach(function (a) {
      if (isRunning(a)) busy = true;
      if (num(a.lastT) !== null && (!best || a.lastT > best.t)) best = { t: a.lastT, seatKey: a.seat ? a.seat.key : null };
    });
    live.commands.forEach(function (c) {
      if (ownCommand(c) && (!best || c.t > best.t)) best = { t: c.t, seatKey: commandSeat(c).key };
    });
    return { t: best ? best.t : null, seatKey: best ? best.seatKey : null, busy: busy, now: serverNow() };
  }
  function epochOf(iso) { var ms = typeof iso === 'string' ? Date.parse(iso) : NaN; return isFinite(ms) ? ms / 1000 : null; }
  // the strip's marks besides the runs: the tree's milestones and deliveries, the requirement's start, each solution's
  // first attempt
  function historyMarks() {
    var out = [], Q = treeQuery(), d = Q ? treeDocs[Q.key] : null;
    if (d) {
      d.order.forEach(function (k) {
        var g = d.by[k];
        (Array.isArray(g.solutions) ? g.solutions : []).forEach(function (sol) {
          (sol && Array.isArray(sol.milestones) ? sol.milestones : []).forEach(function (m) {
            var t = m ? epochOf(m.t) : null;
            if (t === null) return;
            var kinds = Array.isArray(m.marks) ? m.marks : [];
            out.push({ t: t, kind: kinds.indexOf('delivery') >= 0 ? 'delivery' : 'milestone', label: m.label || m.message || '' });
          });
        });
        var rq = g.requirement, rt = rq ? epochOf(rq.created_at) : null;
        if (rt !== null) out.push({ t: rt, kind: 'requirement', label: rq.name || '' });
      });
    }
    var first = Object.create(null);
    historyAttempts().forEach(function (a) {
      if (!a.solution || num(a.startedT) === null) return;
      var key = (a.design || '') + '~' + a.solution;
      if (!first[key] || a.startedT < first[key].t) {
        var info = solutionInfo(a.design, a.solution);
        first[key] = { t: a.startedT, kind: 'solution', label: (info && nameOf(info.title)) || a.solution };
      }
    });
    Object.keys(first).forEach(function (k) { out.push(first[k]); });
    return out;
  }
  function receiverModel(a) {
    var m = show.model;
    if (!m || !a || !a.snapshot || m.attemptKey !== a.id || m.snapshotId !== a.snapshot.snapshot_id) return null;
    // Never borrow an old result's geometry or preview while this attempt is being loaded.
    return isCurrent(a) || a.snapshot.result_mode === 'geometry_preview' || a.snapshot.result_mode === 'stale_run' ? m : null;
  }
  // Declarations also belong to a standalone home layout. Never show a borrowed bench's sides.
  function homeSides() {
    var m = show.model;
    return !scoped() && !show.attemptKey && example.state === 'off' && m && m === stage.model &&
      m.owner === HOME && live.home && m.snapshotId === live.home.snapshot_id ? m : null;
  }
  function choosePlane(m, id) {
    if (m !== receiverModel(featured()) || !m.selectPlane(id)) return false;
    m.unavailablePlane = null;
    planeChoices.set(m.owner, id);
    camDir.receiverChanged();
    return true;
  }
  function syncCounted(m, a) {
    var r = m.image, q = r && r.reading;
    var active = m.showCounted && q && q.marker_count && !stage.noGL && !m.unavailablePlane &&
      m === stage.model && m === receiverModel(a) && isCurrent(a) && a.landed;
    if (!active) m.counted = null;
    if (m.countedLayer) m.countedLayer.visible = !!(m.counted && m.counted.ready);
    if (!active || m.counted) return;
    var request = m.counted = {}, gen = scopeGen;
    var url = attemptPath(a) + '/scene?snapshot_id=' + encodeURIComponent(m.snapshotId) +
      '&counted_plane=' + encodeURIComponent(r.part.id);
    fetchJSON(url).then(function (reply) {
      if (m.counted !== request) return;
      if (gen !== scopeGen || m !== stage.model || m !== receiverModel(featured()) || !isCurrent(featured()) ||
          m.image !== r || !m.showCounted) { m.counted = null; return; }
      var uv = reply.uv_mm;
      if (reply.snapshot_id !== m.snapshotId || reply.observation_id !== r.part.id ||
          !Array.isArray(uv) || uv.length !== q.marker_count || uv.length > 128 ||
          !uv.every(function (p) { return Array.isArray(p) && p.length === 2 && p.every(Number.isFinite); })) {
        request.failed = true; return;
      }
      m.plotCounted(uv);
      request.ready = true;
    }).catch(function () { request.failed = true; });
  }
  function facePlane(m, back) {
    if (m !== receiverModel(featured()) || !m.image || !m.image.normal || stage.noGL) return;
    // Use the design normal regardless of the previous shot or the position of a spot cue.
    var r = m.image, cam = stage.camera, n = r.normal.clone();
    if (back) n.negate();
    // Keep +V at the top even when the normal is parallel to the bench's lifting
    // direction. An offset aperture can extend farther from the origin than its span.
    if (r.reading.v_axis) cam.up.fromArray(r.reading.v_axis).normalize();
    var offset = r.min.clone().lerp(r.max, 0.5).distanceTo(r.center);
    var span = Math.max(r.size.length() + 2 * offset, 1e-3);
    var tan = Math.tan(cam.fov * Math.PI / 360);
    var distance = Math.max(2 * cam.near, 0.62 * span / (tan * Math.min(1, cam.aspect)));
    // Only these two commands fit the lower edge above the presentation's history
    // strip. Leave an unobstructed view and subsequent manual zoom alone.
    var hist = $('hist');
    if (!workspaceOn && r.reading.v_axis && hist && !hist.hidden) {
      var bar = hist.getBoundingClientRect(), style = getComputedStyle(hist);
      if (bar.height && bar.width && style.visibility === 'visible' && +style.opacity > 0) {
        var view = stage.measure(), room = bar.top - view.top - view.height / 2;
        var down = m.planeExtent(cam.up.clone().negate()) * view.height / (2 * distance * tan);
        if (room > 8 && down > room) distance *= down / (room - 8);
      }
    }
    camDir.setHeld(true);
    controls.target.copy(r.center);
    cam.position.copy(r.center).addScaledVector(n, distance);
    controls.update();
    camDir.observe(cam.position, controls.target, cam.fov);
  }
  var panels = new LP.Panels({
    homeSides: homeSides,
    receiverModel: receiverModel, choosePlane: choosePlane, facePlane: stage.noGL ? null : facePlane, now: now,
    live: live, seats: function () { return visibleGroups().filter(groupListed).map(function (G) { return G.seat; }); },
    // a seat's cases (the files of its solution the page lists), and an attempt's name on it (with its file's, where
    // the seat holds several)
    seatCases: function (seat) { var G = live.groups[seat.key]; return G ? G.cases.filter(listed) : []; },
    rowTag: function (a) {
      var C = caseOf(a), G = C ? C.group : null;
      return (G && G.line && groupCases(G).length > 1 ? C.title + ' · ' : '') + vtag(a);
    },
    isCurrent: isCurrent, isRunning: isRunning, featuredId: function () { return show.attemptKey; },
    pinned: function () { return show.pinned; }, caseOf: caseOf, vtag: vtag, prior: priorResult, trail: trailOf,
    recompute: function (a) { return fetchJSON(attemptPath(a) + '/recompute'); },
    // the workbench runs a recomputation itself where its challenge offered it (embed-bridge.js): available() now,
    // request(a) -> a promise of the request's id (null: not sent)
    hostRecompute: {
      available: function () { var E = window.__osOpticsEmbed; return !!(E && E.recomputeAvailable && E.recomputeAvailable()); },
      request: function (a) { var E = window.__osOpticsEmbed; return E && E.recompute ? E.recompute(a.id) : Promise.resolve(null); }
    },
    // put an attempt on air, as a pick from the history does
    show: function (a) { pinAttempt(a.id); },
    newestResult: newestResult, newestAgent: newestAgent, U: { fmtValue: fmtValue, words: words, wavelengthRGB: wavelengthRGB },
    // scope: this design's cases and attempts (everything when not scoped), and why another one is not
    mine: aired, mineCase: ownCase, counts: counts, origin: function (a) { return originText(originOf(a)); },
    caseOrigin: function (C) { return originText(caseOrigin(C)); },
    // the conversation as a label: on a seat whose runs are all another conversation's, and in every run's title
    seatNote: function (seat) {
      var G = live.groups[seat.key];
      return G && conversationOfCases(G.cases.filter(listed)) === 'other' ? LT('another conversation') : '';
    },
    attemptNote: conversationText,
    // the commands of this scope, a command's seat, and when the work last moved (the pulse)
    commands: function () { return live.commands.filter(ownCommand); }, commandSeat: commandSeat,
    lastActivity: lastCall
  });
  // 04: the history strip (live-history.js)
  var histStrip = window.LiveHistory ? new window.LiveHistory({
    serverNow: serverNow, attempts: historyAttempts, commands: function () { return live.commands.filter(ownCommand); },
    marks: historyMarks, select: function (a) { pinAttempt(a.id); }, isCurrent: isCurrent, score: LP.score,
    resultAbout: LP.resultAbout,
    version: function () { return live.histSeq + '|' + scopeGen + '|' + live.caseOrder.length + '|' + (onlyOn() ? 1 : 0); }
  }) : null;
  var flows = new window.LiveFlows.Flows($('flows')), FS = window.LiveFlows.styles;
  // the workspace's cards (LivePanels.Requirements draws them; "requirements" above makes their content)
  var reqs = new LP.Requirements({ cards: requirementCards, open: openRequirement, ago: ago, status: SOLUTION_STATUS,
    only: onlyOn });
  // drawn at once when they come on show and when the scope, the filter or the tree's records change (`atOnce`); the
  // runs' own changes (a message each) reach them at the ticker's next turn
  var reqsOn = false;
  function renderOverview(atOnce) {
    var on = overviewOn();
    if (on !== reqsOn) {
      reqsOn = on;
      syncFigure();
      $('live-app').classList.toggle('reqs-on', on);
      renderScope();
      relayout();
      atOnce = true;
    }
    if (!on || atOnce) reqs.show(on);
  }

  // the director's layout: 0 = HOME (operations-wide), 1 = close. Until the director provides layoutK, it is read from
  // the shot on screen (wide shots are HOME), eased here.
  var hasLayoutApi = typeof camDir.layoutK === 'number';
  function layoutK() {
    if (typeof camDir.layoutK === 'number') return camDir.layoutK;
    return show.fallbackK;
  }
  function fallbackLayout(dt) {
    var kind = camDir.shot && camDir.shot.kind;
    var homeShot = !kind || kind === 'wide' || kind === 'high' || camDir.paused;
    show.fallbackK = approach(show.fallbackK, homeShot ? 0 : 1, 1.6, dt);
  }

  // scene points on screen (CSS px) and the featured model's anchors, from the director's lane when it provides them
  var tmpV = new T.Vector3();
  function toScreen(v) {
    if (!v) return null;
    if (typeof stage.toScreen === 'function') return stage.toScreen(v);
    tmpV.copy(v).project(stage.camera);
    var W = window.innerWidth, H = window.innerHeight;
    return { x: (tmpV.x + 1) / 2 * W, y: (1 - tmpV.y) / 2 * H, visible: tmpV.z > -1 && tmpV.z < 1 && Math.abs(tmpV.x) < 1.1 && Math.abs(tmpV.y) < 1.1 };
  }
  function anchors() {
    var m = show.model;
    if (!m) return null;
    if (typeof m.anchors === 'function') return m.anchors();
    var ms = m.members || [];
    var lens = ms.length ? m.onAxis((ms[0].axial + ms[ms.length - 1].axial) / 2) : m.frame.center.clone();
    var image = m.image ? m.image.center.clone() : null;
    return { lens: lens, image: image, source: null, focus: show.focusPoint ? show.focusPoint.point : null };
  }
  // the featured attempt's work point on screen: the edited element while it computes, else the lens
  function workPoint(a) {
    var m = show.model;
    if (!m || m.owner !== a.caseKey) return null;
    var an = anchors();
    if (!an) return null;
    var p = toScreen(a.status === 'running' && an.focus ? an.focus : an.lens);
    return p && p.visible !== false ? p : null;
  }
  function imagePoint(a) {
    if (!receiverModel(a)) return null;
    var an = anchors();
    var p = an && toScreen(an.image);
    return p && p.visible !== false ? p : null;
  }

  // the host's insets (embed-bridge.js: the parts of the frame its chat covers), CSS px
  function insets() {
    var cs = getComputedStyle(document.documentElement), out = {};
    ['top', 'right', 'bottom', 'left'].forEach(function (k) {
      var v = parseFloat(cs.getPropertyValue('--os-optics-inset-' + k));
      out[k] = isFinite(v) && v > 0 ? v : 0;
    });
    return out;
  }
  // the safe rect for the HOME shot. The presentation: between the seats and the results, under the tabs, above the
  // instrument deck. The workspace: its grid's open stage cell (between the docked columns, under the toolbar, above
  // the strips and the drawer), a margin in from its edges. Either way clear of the host's insets, of the words that say
  // how to start a run, and, in a window too short to spare the room, of the reference banner.
  var stageCell = $('stage-cell'), shortMq = window.matchMedia ? window.matchMedia('(max-height: 580px)') : null;
  function safeRect() {
    var W = window.innerWidth, H = window.innerHeight, ins = insets(), x0, x1, y0, y1;
    var short = !!(shortMq && shortMq.matches), banner = !short || !scopeUI ? bannerB : scopeUI.bar.getBoundingClientRect().bottom;
    if (workspaceOn && stageCell) {
      // the presentation's margins (below), taken from the cell instead of the window: the same shot, in the cell
      var r = stageCell.getBoundingClientRect(), mx = clamp(r.width * 0.05, 16, 110);
      x0 = (r.left + mx) / W; x1 = (r.right - mx) / W;
      y0 = (r.top + clamp(r.height * 0.05, 12, 56)) / H; y1 = (r.bottom - clamp(r.height * 0.03, 10, 32)) / H;
    } else {
      var seats = $('seats'), results = $('results'), status = $('status'), top = $('top');
      var gap = clamp(W * 0.05, 28, 110);
      x0 = (Math.max(seats.offsetLeft + seats.offsetWidth, ins.left) + gap) / W;
      x1 = (Math.min(results.offsetLeft, W - ins.right) - gap) / W;
      // a phone-wide window puts the bar's right end on a strip of its own under the bar (live.css): the stage starts
      // under whichever is lower
      var te = top.querySelector('.top-end');
      var topBottom = Math.max(top.offsetTop + top.offsetHeight, te ? te.getBoundingClientRect().bottom : 0,
        banner, ins.top);
      y0 = (topBottom + clamp(H * 0.05, 16, 56)) / H;
      y1 = (Math.min(status.offsetTop, H - ins.bottom) - clamp(H * 0.03, 10, 32)) / H;
    }
    var foot = scopeUI && scopeUI.start ? scopeUI.card.getBoundingClientRect() : null;
    if (foot && foot.height) y1 = Math.min(y1, (foot.top - 10) / H);
    if (x1 - x0 < 0.3) { var c = (x0 + x1) / 2; x0 = c - 0.15; x1 = c + 0.15; }
    if ((workspaceOn || short) && y1 - y0 < 0.2) { var cy = (y0 + y1) / 2; y0 = cy - 0.1; y1 = cy + 0.1; }
    return { x0: +x0.toFixed(4), x1: +x1.toFixed(4), y0: +y0.toFixed(4), y1: +y1.toFixed(4) };
  }
  function pushSafeRect(force) {
    var r = safeRect(), key = JSON.stringify(r);
    show.safe = r;
    if (!force && key === show.safeKey) return;
    show.safeKey = key;
    if (typeof camDir.setSafeRect === 'function') camDir.setSafeRect(r);
  }
  window.addEventListener('resize', function () {
    show.feat = null;
    setTimeout(function () {
      measureStrip();
      measureBanner();
      pushSafeRect(true);
      if (vtree.isOpen()) vtree.place();
      if (earlier.isOpen()) earlier.place();
    }, 60);
  });

  // A result leaves its tab (the image plane in workspace diagnostics) and returns from its card to the seat.
  function landResult(a, from) {
    if (!isCurrent(a) || a.landed || a.landing) return;
    a.landing = true;
    var cols = a.rgbs && a.rgbs.length ? a.rgbs : [a.accent];
    var ok = function () { return isCurrent(a); };
    // the handoff: a lance of the result's own light (its wavelengths) leads a dense burst from the source to the
    // card, which ignites on arrival; then the seat's colour runs back to the seat, where it lands with a smaller flare
    flows.flight('R:' + a.id, function () { return ok() ? from() : null; }, function () { return ok() ? panels.resultAnchor(a) : null; },
      Object.assign(FS.result(a.wave || a.accent, cols), {
        onArrive: function () {
          a.landing = false;
          if (!ok()) return;
          a.landed = true; a.landedAt = now();
          flows.flight('B:' + a.id, function () { return ok() ? panels.resultAnchor(a) : null; },
            function () { return ok() && a.seat ? seatHub(a.seat) || panels.runAnchor(a) : null; }, Object.assign(FS.ret(a.accent), {
              onArrive: function () {
                if (!ok() || !a.seat) return;
                flows.ring('H:' + a.seat.key);
                var sc = LP.score(a.snapshot.targets);
                panels.action(a, 'result', sc.total ? sc.met + '/' + sc.total + ' met' : words(a.snapshot.execution_outcome || 'done').toLowerCase(),
                  LP.resultMark(a.snapshot).tone);
              }
            }));
        }
      }));
  }
  // the director starts its ease back to HOME: the flight leaves once the panels are mostly back in view
  function returnHome(reason) {
    // an in-place reveal hands its result over when its light is done; a camera toggle hands nothing over
    if (reason === 'reveal' || reason === 'toggle') return;
    var a = featured();
    if (!a || !isCurrent(a) || a.landed) return;
    show.landWanted = { key: a.id, at: now() };
  }
  function launchLanding(t, k) {
    var w = show.landWanted;
    if (!w) return;
    var a = live.atts[w.key];
    if (!a || w.key !== show.attemptKey) { show.landWanted = null; return; }
    if (k > 0.3 && t - w.at < 7) return;
    show.landWanted = null;
    // A presentation's streams belong to the tabs. Only diagnostics point directly at the projected optics.
    landResult(a, function () { return (workspaceOn && imagePoint(a)) || tabPoint(a.caseKey); });
  }
  camDir.onReturnHome = returnHome;

  // ================================================================================================ action text
  // a short human line for the edit of an attempt (the edit record's ops), with deltas against the parent version's
  // bench when the page has it (else without numbers)
  function editText(changes, before) {
    if (!changes || !changes.ops) return '';
    var out = [], seen = {};
    changes.ops.forEach(function (op) {
      var txt = '';
      if (op.op === 'set_source_model' && op.changes && typeof op.changes.wavelength_nm === 'number') {
        txt = 'λ ' + op.changes.wavelength_nm.toFixed(1) + ' nm';
      } else if ((op.op === 'set_observation_pose' || op.op === 'set_component_pose') && op.position_mm) {
        var id = op.observation_id || op.instance_id;
        var old = before && before.partPosition(id);
        if (old && before) {
          var ax = before.frame.axis;
          var d = (op.position_mm[0] - old[0]) * ax.x + (op.position_mm[1] - old[1]) * ax.y + (op.position_mm[2] - old[2]) * ax.z;
          txt = id + ' ' + signed(d, Math.abs(d) < 1 ? 2 : 1) + ' mm';
        } else txt = id + ' ' + LT('moved');
      } else if (op.op === 'set_optical_model_value' && typeof op.value === 'number') {
        var m = /^\/surfaces\/(\d+)\/(\w+)/.exec(op.path || '');
        var info = m && before ? before.describe(op.model_id, parseInt(m[1], 10)) : null;
        var field = m ? m[2].replace(/_mm$/, '') : 'value';
        var name = info ? info.surface : op.model_id;
        if (info && field === 'radius' && typeof info.radius_mm === 'number' && info.radius_mm) {
          txt = name + ' R ' + signed((op.value / info.radius_mm - 1) * 100, 1) + ' %';
        } else txt = name + ' ' + LT.word(words(field)) + ' → ' + op.value;
      } else if (op.op === 'transform') {
        txt = (op.selector && op.selector.ids ? op.selector.ids.join(', ') : LT('selection')) + ' ' + LT('moved');
      } else if (op.op) {
        txt = words(String(op.op).replace(/^set_/, '')) + (op.instance_id || op.target_id || op.model_id ? ' ' + (op.instance_id || op.target_id || op.model_id) : '');
      }
      if (txt && !seen[txt]) { seen[txt] = true; out.push(txt); }
    });
    return out.slice(0, 2).join(' · ') + (out.length > 2 ? ' · +' + (out.length - 2) : '');
  }
  // the geometry an edit is measured against: the parent version's bench (cached or recently on stage), never
  // another version's and never another case's
  function beforeModel(a) {
    var C = caseOf(a), v = C && a.versionId ? C.versions[a.versionId] : null;
    var parent = v && typeof v.parent === 'string' ? v.parent : null;
    if (!parent) return null;
    var own = null;
    Object.keys(models).forEach(function (k) {
      var m = models[k].model;
      if (m.owner === a.caseKey && m.versionId === parent && (!own || models[k].used > own.used)) own = models[k];
    });
    if (own) return own.model;
    for (var i = show.benches.length - 1; i >= 0; i--) {
      var b = show.benches[i];
      if (b.caseKey === a.caseKey && b.versionId === parent) return b.model;
    }
    return null;
  }
  function shortName(a) {
    if (a.activity === 'script') return (a.label || titleOf(a)) + ' a' + a.n;   // its command line, whole
    var p = titleOf(a);
    var first = p.split(/\s+/)[0];
    var proj = p.length <= 10 ? p : (first.length <= 14 ? first : p.slice(0, 13) + '…');
    return proj + ' ' + vtag(a);
  }

  // ================================================================================================ featured tag
  // the featured attempt's caption in the close-up (the pass-1 corner tag); in HOME the panels carry it
  var tagEl = $('tag'), tagK = $('tag-k'), tagV = $('tag-v'), tagN = $('tag-n'), beatEl = $('beat');
  function updateTag(t) {
    var a = featured();
    // an archived case's attempt has no seat; it is on air only as a pin from the Earlier picker
    if (!a || (!a.seat && show.pinned !== a.id)) { tagEl.classList.remove('show'); return; }
    tagEl.style.setProperty('--accent', a.accent);
    var who = a.agent !== null ? String(a.agent) : LT('local');
    var k = who + '  ·  ' + titleOf(a) + '  ·  ' + vtag(a) + (show.pinned === a.id ? '  ·  ' + LT('history') : '');
    var v = '', n = '', edit = false;
    if (a.changes && (camDir.mode === 'edit' || (a.status === 'running' && t - (a.attemptSeenAt || 0) < 14))) {
      // measured once, when the attempt started (against its parent version's bench)
      v = a.editTxt !== undefined ? a.editTxt : editText(a.changes, beforeModel(a));
      edit = !!v;
    }
    if (!v) {
      if (isRunning(a)) v = a.phase ? LT.word(words(a.phase)) : LT('starting');
      else if (a.status === 'finished') {
        var rw = LP.resultWord(a, isCurrent);
        v = !rw ? (a.snapshot.execution_outcome ? LT.word(words(a.snapshot.execution_outcome).toLowerCase()) : LT('done'))
          : rw === 'pending' ? LT('finishing')
          : rw === 'no result' || rw === 'other input' || rw === 'analysis done' ? LT(rw)
          : LT('result {w}', { w: LT(rw) });
      }
      else if (a.superseded) v = LT('superseded');
      else v = LT.word(a.status);
    }
    if (a.paths > 0) n = LT('{n} paths', { n: a.paths.toLocaleString('en-US') });
    var key = k + '|' + v + '|' + n + '|' + edit;
    if (key !== show.lastTag) {
      show.lastTag = key;
      tagK.textContent = k;
      tagV.textContent = v;
      tagN.textContent = n;
      tagV.parentNode.classList.toggle('edit', edit);
    }
    tagEl.classList.add('show');
    // the beat meter: a rhythm of arriving records, not a fraction of work
    if (show.k > 0.05) {
      var bars = beatEl.children, act = show.activity;
      for (var i = 0; i < bars.length; i++) {
        var h = a.status === 'running' ? 3 + act * 10 * (0.5 + 0.5 * Math.abs(Math.sin(t * (5 + i * 1.7) + i))) : 3;
        bars[i].style.height = h.toFixed(1) + 'px';
      }
    }
  }

  // ================================================================================================ events -> show
  live.listeners.push(function (kind, data) {
    var t = now();
    if (kind === 'tabs') { renderTabs(); return; }
    if (kind === 'conn') { labelOnair(); return; }
    if (kind === 'start') {
      var a0 = data;
      if (!a0.seat) return;
      var verb = a0.changes && a0.changes.ops && a0.changes.ops.length ? 'edit' : 'run';
      // pending events carry their durable times (a start read from the state started when it started)
      selector.event('start', a0.caseKey, Math.min(a0.attemptSeenAt === null ? t : a0.attemptSeenAt, t), a0.id, verb === 'edit');
      // the case on air shows its new attempt at the next calm moment (AUTO only: a pinned attempt stays); a result
      // waiting there goes first (the new attempt follows it: AUTO picks the running attempt once it landed)
      var w0 = show.wantAtt[a0.caseKey];
      if (a0.caseKey === show.caseKey && !show.pinned && !(w0 && w0.result && wantStands(w0)) && counts(caseOf(a0), a0)) {
        show.wantAtt[a0.caseKey] = { key: a0.id, at: t };
      }
      var txt = verb === 'edit' ? editText(a0.changes, beforeModel(a0)) : '';
      a0.editTxt = txt;
      panels.action(a0, a0.activity || verb, txt || shortName(a0), verb);
      panels.tick(a0, 'dispatch', t);
      // an event of the rate only when seen live (a start the page reads from the state on a resync was not)
      if (!live.resyncing) panels.event(a0, 'dispatch', t);
      a0.pend += 6;
      dispatchImpulse(a0, verb);
      tick(true);
      return;
    }
    if (kind === 'progress') {
      var s = data.s;
      if (!s.seat) return;
      panels.record(s, t);
      panels.event(s, 'progress', t);
      if (s.id === show.attemptKey) {
        stage.addPulse();
        if (show.model) show.model.spawnComets(data.phaseChanged ? 8 : 2 + Math.round(show.activity * 2));
        camDir.onBeat();
        if (data.phaseChanged) show.sweepAt = t;
      }
      s.pend = Math.min(s.pend + (data.phaseChanged ? 3 : 1), 14);
      return;
    }
    if (kind === 'result') {
      if (!data.seat) return;
      selector.event('result', data.caseKey, Math.min(data.endedAt === null ? t : data.endedAt, t), data.id);
      panels.tick(data, 'result', t, LP.score(data.snapshot.targets).all);
      // a result of another attempt of the case on air (a parallel branch): shown there at the next calm moment,
      // revealed and landed from the stage like the featured one's (AUTO only: a pinned attempt stays)
      if (data.caseKey === show.caseKey && data.id !== show.attemptKey && !show.pinned && counts(caseOf(data), data)) {
        show.wantAtt[data.caseKey] = { key: data.id, at: t, result: true };
      } else if (data.id !== show.attemptKey && aired(data)) {
        // a background case's result flies from its tab now; the featured one waits for the return to HOME
        landResult(data, function () { return tabPoint(data.caseKey); });
      }
      tick(true);
      return;
    }
    if (kind === 'end') {
      if (!data.seat) return;
      panels.event(data, 'end', t);
      if (data.status === 'failed' || data.status === 'cancelled') panels.action(data, data.status === 'failed' ? 'fail' : 'stop', shortName(data), 'bad');
      tick(true);
      return;
    }
    if (kind === 'lost') {
      if (data.seat) panels.action(data, 'lost', shortName(data), 'bad');
      tick(true);
      return;
    }
    if (kind === 'snapshot' || kind === 'home' || kind === 'resync' || kind === 'case') tick(true);
  });
  live.listeners.push(function (kind) {
    if (kind === 'start' || kind === 'end' || kind === 'snapshot' || kind === 'resync' || kind === 'lost') panels.refresh(now());
  });
  live.listeners.push(function (kind, c) {
    if (kind !== 'command' || live.resyncing || !ownCommand(c)) return;
    var seat = commandSeat(c);
    panels.commandRow(c, seat);
    panels.event({ seat: seat }, 'command', now());
  });
  // the deck's command list: what was dispatched before this page connected (every attempt in the state)
  live.listeners.push(function (kind) { if (kind === 'resync') panels.backfill(now()); });

  // the flows of this frame. Every seat (a case) has a hub just right of its column, where its attempts fan out: a
  // short feeder from each running row to the hub, then a bundle to its tab (to the featured bench in workspace
  // diagnostics). Highlights run on the bundles at the Engine progress
  // rate (a steady trickle) plus a burst per record; the motes under it all quicken with the work on air and keep off
  // the bench. Keys: H:<case key>, F:/L:/T:/I:/R:/B:<attempt key>
  function seatHub(seat) {
    var head = panels.seatAnchor(seat);
    if (!head) return null;
    var lo = head.y, hi = head.y, x = head.x;
    var G = live.groups[seat.key];
    (G ? G.cases : []).forEach(function (C) {
      C.attList.forEach(function (a) {
        var an = panels.rowAnchor(a);
        if (an) { lo = Math.min(lo, an.y); hi = Math.max(hi, an.y); x = an.x; }
      });
    });
    return { x: x + 18 * flows.S, y: (lo + hi) / 2 };
  }
  // The workspace's diagnostics can target a visible bench part. All other dispatches go to the tab.
  function workTarget(a) {
    var p = workspaceOn && a.id === show.attemptKey ? workPoint(a) : null;
    if (p) return { x: p.x, y: p.y, inn: [1, 0] };
    p = tabPoint(a.caseKey);
    return p ? { x: p.x, y: p.y, inn: [0, -1] } : null;
  }
  // a command dispatched by a seat: a bolt from its hub to the work it starts
  function dispatchImpulse(a, verb) {
    a.pend = 0;   // the attempt's first light follows the bolt (onArrive), not ahead of it
    flows.impulse('I:' + a.id, function () { return a.seat ? seatHub(a.seat) : null; },
      function () { return isRunning(a) ? workTarget(a) : null; }, Object.assign(FS.dispatch(a.accent, verb === 'edit'), {
        hub: 'H:' + (a.seat ? a.seat.key : a.caseKey), onArrive: function () { a.pend += 5; }
      }));
  }
  var flowsAt = 0, seatsCol = $('seats'), resultsCol = $('results'), deckEl = $('status');
  function declareFlows(t, k) {
    var fid = show.attemptKey, S = flows.S, fdt = clamp(t - flowsAt, 0, 0.1);
    flowsAt = t;
    var total = 0, tints = [];
    visibleGroups().filter(groupListed).forEach(function (G) {
      var n = 0, rate = 0, act = [];
      G.cases.filter(listed).forEach(function (C) {
        C.attList.forEach(function (a) { if (a.status === 'running' || a.id === fid) act.push(a); });
      });
      act.forEach(function (a) { if (isRunning(a)) { var r = recentRate(a, t); n++; rate += r; total += r; } });
      var hub = seatHub(G.seat);
      if (hub) flows.hub('H:' + G.key, hub, G.color, n ? 0.35 + 0.65 * clamp(rate / 3, 0, 1) : 0, n);
      if (n) tints.push(window.LiveFlows.rgbOf(G.color));
      if (!hub) return;
      act.forEach(function (a) {
        var an = panels.runAnchor(a);
        if (!an) return;
        var key = null, running = isRunning(a);
        var r = running ? recentRate(a, t) : 0, lv = clamp(r / 2.5, 0, 1);
        if (running) flows.link('F:' + a.id, an, hub, FS.feeder(a.accent));
        if (a.id === fid) {
          // Stop declaring the active fan when computation ends. In-flight records still travel to the tab.
          var p = workspaceOn ? workPoint(a) : (running || a.pend > 0) && tabPoint(a.caseKey);
          if (p) {
            key = 'L:' + a.id;
            flows.link(key, hub, p, FS.featured(a.accent, running, lv, show.activity, k, S));
          }
        } else if (running) {
          var tp = tabPoint(a.caseKey);
          if (tp) {
            key = 'T:' + a.id;
            flows.link(key, hub, tp, FS.background(a.accent, lv, k, S));
          }
        }
        if (key && a.pend > 0) {
          flows.pulse(key, Math.min(a.pend, a.id === fid ? 6 : 3), FS.burst(a.id === fid));
          a.pend = 0;
        } else if (!key) a.pend = 0;
      });
    });
    flows.activity = approach(flows.activity, clamp(total / 6, 0, 1), 1.2, fdt);
    flows.tints = tints;
    // the bench on screen (the motes keep off it)
    var m = show.model, an = m && anchors(), sa = an && toScreen(an.source || an.lens), ia = an && toScreen(an.image);
    if (sa && ia) {
      var dx = ia.x - sa.x, dy = ia.y - sa.y;
      flows.bench = { a: sa, b: ia, r: 50 * S + 0.2 * Math.sqrt(dx * dx + dy * dy) };
    } else flows.bench = null;
    var sb = panels.box(seatsCol), rb = panels.box(resultsCol), db = deckEl ? panels.box(deckEl) : null;
    flows.field = { x0: sb.right, x1: rb.left, y1: db && db.height ? db.top : window.innerHeight };
    if (!workspaceOn) {
      var top = panels.box(tabsNav).bottom;
      var space = Math.max(12, show.safe ? show.safe.y0 * window.innerHeight - top : 48 * S);
      flows.field.rail = { y: top + space * 0.77, spread: Math.min(space * 0.46, 26 * S),
        reach: Math.max(24, Math.min((rb.left - sb.right) * 0.13, 166 * S)) };
    }
  }

  // a featured result still waiting to land: the director's return to HOME carries it; failing that, its own clock
  function pendingLanding(t) {
    var a = featured();
    if (a && isCurrent(a) && !a.landed && !a.landing) {
      var mode = camDir.mode;
      if (!hasLayoutApi && show.prevMode === 'reveal-hold' && mode === 'settled') returnHome();
      else if (t - (a.resultAt || t) > 32 && !show.landWanted) returnHome();
    }
    show.prevMode = camDir.mode;
    // a result that lands while another attempt is on air (e.g. after a switch away) flies from its tab
    visibleCases().forEach(function (C) {
      C.attList.forEach(function (x) {
        if (x.id !== show.attemptKey && isCurrent(x) && !x.landed && !x.landing && !wantedResult(x)) {
          if (!aired(x)) { x.landed = true; x.landedAt = now(); return; }
          landResult(x, function () { return tabPoint(x.caseKey); });
        }
      });
    });
  }

  // the brand corner follows the layout: its frame fades with --k (CSS); past halfway it slims to one line and its GitHub
  // link leaves (inert: no click, no focus) until the wide shot
  // embedded in the workbench the page renders no link that leaves it: the brand corner keeps the name only
  if (window.OSOPrefs && window.OSOPrefs.embedded()) {
    Array.prototype.forEach.call(document.querySelectorAll('#brand .brand-gh, #brand .brand-url, #brand .brand-dot'),
      function (e) { e.remove(); });
  }
  var brandEl = $('brand'), brandGh = brandEl && brandEl.querySelector('.brand-gh');
  var brandMoving = brandEl ? Array.prototype.slice.call(brandEl.querySelectorAll('.brand-name, .brand-url, .brand-gh')) : [];
  function brandSlim(on) {
    if (!brandEl || brandEl.classList.contains('slim') === on) return;
    // the words glide together from where they were drawn: the name shrinks (or grows) in place and the address arcs
    // around it, across while it is under the name's line, up beside the name (or, back, down first, then across)
    var glide = typeof brandEl.animate === 'function';
    var was = brandMoving.map(function (e) {
      var r = e.getBoundingClientRect();    // where it is drawn now, mid-glide included; then the glide stops there
      if (glide) e.getAnimations().forEach(function (a) { if (a.id === 'brand-glide') a.cancel(); });
      return r;
    });
    brandEl.classList.toggle('slim', on);
    if (brandGh) brandGh.inert = on;
    if (!glide) return;
    brandMoving.forEach(function (e, i) {
      var r = e.getBoundingClientRect(), a = was[i];
      if (!r.height || !a.height) return;
      var url = e.classList.contains('brand-url'), dx = a.left - r.left, dy = a.top - r.top, s = a.height / r.height;
      var n = url ? 8 : 1, frames = [];
      for (var j = 0; j <= n; j++) {
        var q = j / n, early = Math.pow(1 - q, 4), late = 1 - Math.pow(q, 4);   // the share of the way still to go
        var fx = url ? (on ? early : late) : 1 - q, fy = url ? (on ? late : early) : 1 - q;
        frames.push({ translate: dx * fx + 'px ' + dy * fy + 'px', scale: String(1 + (s - 1) * (1 - q)) });
      }
      e.animate(frames, { id: 'brand-glide', duration: 620, easing: 'cubic-bezier(0.3, 0, 0.2, 1)' });
    });
  }
  // the corner's width holds its close-up line in both states, so the tabs never move: a hidden copy of the line is
  // measured with the fonts at hand (they differ by platform), on load, once the fonts are ready and on resize
  var brandLine = '';
  function brandFit() {
    if (!brandEl) return;
    var copy = brandEl.cloneNode(true);
    copy.removeAttribute('id');
    copy.classList.add('slim');
    copy.setAttribute('aria-hidden', 'true');
    copy.inert = true;
    copy.style.cssText = 'visibility: hidden; width: max-content; left: 0; top: 0';
    brandEl.parentNode.appendChild(copy);
    var w = copy.getBoundingClientRect().width;   // its borders included: the line keeps 3 px or more at the right
    copy.remove();
    var line = Math.ceil(w) + 2 + 'px';
    if (line !== brandLine) document.documentElement.style.setProperty('--brand-line', brandLine = line);
  }
  brandFit();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(brandFit);
  window.addEventListener('resize', brandFit);

  // ================================================================================================ layout
  // The workspace (live-workspace.css): the cases and the result docked beside the stage and collapsible, the design
  // tree docked, the instrument deck and the strands of light in a Diagnostics drawer (closed until asked for). What
  // the viewer folds or opens is kept for this page's session (sessionStorage: a reload or a reconnect of the same
  // frame keeps it; the workbench starts each Viewer on a new loopback port, a new origin, so nothing is left behind
  // per start). Never anything of the host's: the layout itself is the host's (prefs.js). A narrow frame folds the
  // cases to a rail unless the viewer opened them (their tabs name them whole).
  // The workspace's own words (the rest are live-i18n.js's)
  var WS_ZH = {
    'Diagnostics': '诊断', 'Diagnostics: commands, activity, rate and session history': '诊断：命令、活动、速率与会话历史',
    'Collapse {what}': '收起{what}', 'Expand {what}': '展开{what}'
  };
  function WT(en, vars) { return LT(LT.lang() === 'zh-CN' && WS_ZH[en] ? WS_ZH[en] : en, vars); }
  var WS_KEY = 'os-optics.viewer.workspace';
  var ws = { seats: null, results: null, diag: false };   // null: the default for the frame's width
  try {
    var wsSaved = JSON.parse(window.sessionStorage.getItem(WS_KEY) || 'null');
    if (wsSaved && typeof wsSaved === 'object') {
      ['seats', 'results'].forEach(function (k) { if (typeof wsSaved[k] === 'boolean') ws[k] = wsSaved[k]; });
      ws.diag = wsSaved.diag === true;
    }
  } catch (e) { /* storage off or unreadable: the defaults */ }
  function saveWorkspace() {
    try { window.sessionStorage.setItem(WS_KEY, JSON.stringify(ws)); } catch (e) { /* storage off: this page only */ }
  }
  var narrowMq = window.matchMedia ? window.matchMedia('(max-width: 760px)') : null;
  // the default, until the viewer folds or opens a column: nothing to show folds it (no design case yet), and a narrow
  // frame folds the cases to a rail (their tabs name them)
  var wsCases = false;
  function folded(which) {
    if (ws[which] !== null) return ws[which];
    if (!wsCases) return true;
    return which === 'seats' && !!(narrowMq && narrowMq.matches);
  }
  var diagBtn = $('diagbtn'), seatsFold = $('seats-fold'), resultsFold = $('results-fold');
  var seatsTitle = $('seats-title'), resultsTitle = $('results-title');
  function labelWorkspace() {
    if (seatsTitle) seatsTitle.textContent = LT(stripWord);
    if (resultsTitle) resultsTitle.textContent = LT('Results');
    panels.markMore();
    if (diagBtn) {
      diagBtn.textContent = WT('Diagnostics');
      diagBtn.title = WT('Diagnostics: commands, activity, rate and session history');
    }
    [[seatsFold, 'seats', stripWord], [resultsFold, 'results', 'Results']].forEach(function (f) {
      if (!f[0]) return;
      var lab = WT(folded(f[1]) ? 'Expand {what}' : 'Collapse {what}', { what: LT(f[2]) });
      f[0].title = lab;
      f[0].setAttribute('aria-label', lab);
      f[0].setAttribute('aria-expanded', folded(f[1]) ? 'false' : 'true');
    });
  }
  // where the open stage cell is (the stage's notes and the example bar centre on it: live-workspace.css)
  function measureStage() {
    if (!workspaceOn || !stageCell) return;
    var r = stageCell.getBoundingClientRect(), st = document.documentElement.style;
    st.setProperty('--ws-stage-l', Math.round(r.left) + 'px');
    st.setProperty('--ws-stage-t', Math.round(r.top) + 'px');
    st.setProperty('--ws-stage-w', Math.round(r.width) + 'px');
    st.setProperty('--ws-stage-h', Math.round(r.height) + 'px');
  }
  // a phone-wide presentation: where the strip of controls under the bar ends (live.css starts the columns under it
  // while the scope's controls are in the strip, which may then take a second row)
  var stripEl = document.querySelector('#top .top-end'), stripB = '';
  function measureStrip() {
    if (!stripEl) return;
    var b = Math.round(stripEl.getBoundingClientRect().bottom) + 'px';
    if (b !== stripB) $('live-app').style.setProperty('--strip-b', stripB = b);
  }
  // the reference banner, where it reaches over the columns (a frame too narrow to hold it between them): where it
  // ends. The columns and the stage start under it (live-example.css, safeRect)
  var bannerB = 0;
  function measureBanner() {
    var app = $('live-app'), seats = $('seats'), results = $('results');
    var b = scopeUI && !workspaceOn ? scopeUI.bar.getBoundingClientRect() : null;
    var over = !!b && b.width > 0 && (b.left < seats.offsetLeft + seats.offsetWidth || b.right > results.offsetLeft);
    bannerB = over ? Math.round(b.bottom) : 0;
    app.classList.toggle('banner-over', over);
    app.style.setProperty('--banner-b', bannerB + 'px');
  }
  // (after a change of the strip's controls: measured at the next frame; the stage's frame follows only if it moved)
  var stripAt = 0;
  function stripSoon() {
    if (stripAt) return;
    stripAt = requestAnimationFrame(function () {
      stripAt = 0;
      var was = stripB;
      measureStrip();
      if (stripB !== was) { measureBanner(); pushSafeRect(false); }
    });
  }
  var relayoutAt = 0;
  function relayout() {
    if (relayoutAt) return;
    relayoutAt = requestAnimationFrame(function () {
      relayoutAt = 0;
      measureStrip();
      measureBanner();
      measureStage();
      panels.place();
      pushSafeRect(true);
      if (vtree.isOpen()) vtree.place();
      if (earlier.isOpen()) earlier.place();
    });
  }
  function applyLayout() {
    var on = isWorkspace(), was = workspaceOn;
    workspaceOn = on;
    appEl.classList.toggle('ws-seats-folded', on && folded('seats'));
    appEl.classList.toggle('ws-results-folded', on && folded('results'));
    appEl.classList.toggle('ws-diag', on && ws.diag);
    if (histStrip) histStrip.invalidate();
    if (diagBtn) {
      diagBtn.hidden = !on;
      diagBtn.setAttribute('aria-expanded', on && ws.diag ? 'true' : 'false');
    }
    // the strands of light are diagnostics in the workspace: not drawn (what they carry still arrives) until asked for
    flows.quiet = on && !ws.diag;
    if (on !== was) {
      // the camera follows the layout unless the viewer chose: fixed in the workspace, directed in the presentation
      if (!camExplicit) { camDir.setDirected(!on && !reducedMotion, { automatic: true }); renderCamdir(); }
      if (on) { show.k = 0; appEl.style.setProperty('--k', '0'); brandSlim(false); }
      show.feat = null;
    }
    labelWorkspace();
    relayout();
  }
  function toggleFold(which) {
    ws[which] = !folded(which);
    saveWorkspace();
    applyLayout();
  }
  if (seatsFold) seatsFold.addEventListener('click', function () { toggleFold('seats'); });
  if (resultsFold) resultsFold.addEventListener('click', function () { toggleFold('results'); });
  if (diagBtn) diagBtn.addEventListener('click', function () { ws.diag = !ws.diag; saveWorkspace(); applyLayout(); });
  if (narrowMq) {
    var onNarrow = function () { applyLayout(); };
    if (narrowMq.addEventListener) narrowMq.addEventListener('change', onNarrow); else if (narrowMq.addListener) narrowMq.addListener(onNarrow);
  }
  if (window.OSOPrefs) window.OSOPrefs.onChange(function (kind) { if (kind === 'layout') applyLayout(); });
  // the host's insets moved (its chat floats, docks or is minimized): the stage is framed clear of them
  window.addEventListener('os-optics:insets', relayout);
  // the grid's open cell changes with the columns, the strips, the drawer, the tree and the insets
  if (window.ResizeObserver && stageCell) new ResizeObserver(function () { if (workspaceOn) relayout(); }).observe(stageCell);

  // ================================================================================================ frame loop
  var appEl = $('live-app');
  var last = now(), frameTimes = [], qualityAt = 0, raf = 0, ticker = 0, safeAt = 0;
  var fixedQuality = /[?&]quality=fixed/.test(location.search);
  function frame() {
    raf = 0;
    if (document.hidden) return;
    raf = requestAnimationFrame(frame);
    var t = now(), dt = Math.min(t - last, 0.1);
    frameTimes.push(t - last);
    last = t;
    if (t - ticker > 0.5) {
      ticker = t;
      tick(false);
      // the workspace's default folds follow whether there is a design case to show
      if ((live.caseOrder.length > 0) !== wsCases) { wsCases = live.caseOrder.length > 0; if (workspaceOn) applyLayout(); }
      renderOverview(true);
      if (performance.now() / 1000 - treeRead.at > TREE_POLL_S) readTreeInfo(false);
    }
    keepView(t);
    // this frame's layout reads first (the panels, the tabs), then the writes
    var tabList = [tabsNav];
    for (var tid in tabEls) tabList.push(tabEls[tid].tab);
    panels.beginFrame(tabList);
    keepTabInView(t);
    if (t - safeAt > 1) { safeAt = t; pushSafeRect(false); hasLayoutApi = typeof camDir.layoutK === 'number'; }
    var a = featured();
    // rhythm: progress records drive activity (pulse rate and brightness), never a percentage
    var rate = a && a.status === 'running' ? recentRate(a, t) : 0;
    show.activity = approach(show.activity, clamp(rate / 2.2, 0, 1), 1.5, dt);
    stage.U.uActivity.value = show.activity;
    // camera
    var pose = camDir.update(t);
    var cam = stage.camera;
    if (pose) {
      cam.position.copy(pose.eye);
      cam.up.copy(show.model ? show.model.frame.lift : new T.Vector3(0, 0, 1));
      cam.lookAt(pose.target);
      controls.target.copy(pose.target);
      if (Math.abs(cam.fov - pose.fov) > 1e-3) { cam.fov = pose.fov; cam.updateProjectionMatrix(); }
    } else {
      controls.update();
      camDir.observe(cam.position, controls.target, cam.fov);
    }
    // layout: the panels recede as the director moves into a close-up
    fallbackLayout(dt);
    // while the stage is held curtained (the featured bench is loading) the operations view stays up
    show.holdK = approach(show.holdK || 0, show.ownBench === false ? 1 : 0, 3, dt);
    // (the workspace's columns are docked: no close-up slide, whatever the camera does)
    var k = workspaceOn ? 0 : clamp(layoutK() || 0, 0, 1) * (1 - show.holdK);
    if (Math.abs(k - show.k) > 0.002 || (k !== show.k && (k === 0 || k === 1))) {
      show.k = k;
      appEl.style.setProperty('--k', k.toFixed(3));
      if (k > 0.55 || k < 0.45) brandSlim(k > 0.5);
    }
    holdStage();
    // light
    var m = show.model;
    if (m) {
      var exOn = m.owner === EXAMPLE;
      m.setLight(exOn ? example.rgbs : a ? a.rgbs : null);
      var st = m.state, res = resultVisible();
      syncCounted(m, a);
      var head = res ? (camDir.revealHead === null ? 0 : camDir.revealHead) : 0;
      st.head = head;
      st.traced = res ? approach(st.traced, 1, 4, dt) : 0;           // never fades out slowly: off at once
      var running = !exOn && !!a && a.status === 'running';
      var schemTarget = res ? clamp(1 - head * 1.1, 0, 1) : (a ? (running ? 1 : 0.55) : 0.6);
      st.schem = approach(st.schem, schemTarget, res ? 6 : 1.2, dt);
      var spotWas = st.spot;
      st.spot = res && head >= 1 ? approach(st.spot, 1, 2.5, dt) : 0;
      if (spotWas === 0 && st.spot > 0) st.burst = 1;
      st.burst = Math.max(0, st.burst - dt * 0.7);
      st.hint = approach(st.hint, res ? 0 : (running ? 0.35 + 0.65 * show.activity : 0.25), 1.5, dt);
      st.srcLevel = approach(st.srcLevel, res ? 1 : (running ? 0.55 + 0.45 * show.activity : 0.35), 2, dt);
      // a slow sweep of light across the glass every few seconds, and one on every phase change
      var f = m.frame;
      if (t >= show.sweepAt) { show.sweepT = t; show.sweepAt = t + 6.5 + Math.random() * 3 - show.activity * 2; }
      var su = (t - show.sweepT) / (2.4 - show.activity * 0.6);
      stage.U.uSweep.value = su >= 0 && su <= 1 ? f.axStart - f.length * 0.1 + su * f.length * 1.25 : -1e7;
      // the edited element glows while its attempt computes
      var fp = show.focusPoint;
      var wantFocus = fp && running ? (camDir.mode === 'edit' ? 1 : 0.35) : 0;
      if (fp) { stage.U.uFocusP.value.copy(fp.point); stage.U.uFocusR.value = Math.max(fp.radius * 0.7, f.radius * 0.5); }
      stage.U.uFocus.value = approach(stage.U.uFocus.value, wantFocus, 1.5, dt);
      if (!fp) stage.U.uFocusR.value = f.radius;
    }
    stage.render(t, dt);
    panels.update(t, k);
    if (histStrip && (!workspaceOn || ws.diag)) histStrip.update(t);
    tabGlow(t);
    pendingLanding(t);
    launchLanding(t, k);
    if (!flows.quiet) declareFlows(t, k);
    flows.k = k;
    flows.draw(t, dt, 1);
    updateTag(t);
    adapt(t);
  }
  // a background tab's receiver brightens as its records arrive (after their comets' flight)
  function tabGlow(t) {
    var onG = groupOfKey(show.caseKey);
    visibleGroups().forEach(function (G) {
      var E = tabEls[G.key];
      if (!E) return;
      var hit = -9, running = false;
      G.cases.forEach(function (C) {
        C.attList.forEach(function (a) { if (a.status === 'running') { running = true; hit = Math.max(hit, a.hitAt || -9); } });
      });
      var since = t - hit - 1.3;
      var g = G !== onG && running && since > 0 ? clamp(1 - since / 0.6, 0, 1) : 0;
      if (Math.abs((E._glow || 0) - g) > 0.03) { E._glow = g; E.tab.style.setProperty('--hit', g.toFixed(2)); }
    });
  }
  function recentRate(a, t) {
    var n = 0;
    for (var i = a.recTimes.length - 1; i >= 0 && t - a.recTimes[i] < 2.5; i--) n++;
    return n / 2.5;
  }
  // adaptive quality: drop the pixel ratio when frames are slow, recover when fast
  function adapt(t) {
    if (frameTimes.length < 60) return;
    var avg = frameTimes.reduce(function (x, y) { return x + y; }, 0) / frameTimes.length;
    frameTimes = [];
    show.frameMs = avg * 1000;
    if (fixedQuality || t - qualityAt < 4) return;
    if (avg > 0.034 && stage.quality > 0.55) { stage.setQuality(Math.max(0.55, stage.quality * 0.8)); qualityAt = t; }
    else if (avg < 0.018 && stage.quality < 1) { stage.setQuality(Math.min(1, stage.quality * 1.15)); qualityAt = t; }
  }
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && !raf) { last = now(); raf = requestAnimationFrame(frame); }
  });

  // ================================================================================================ keys
  // A: the audit page of what is on air (inside this page); D: camera direction; H: hold this view; F: full screen; Escape: closes an open version tree or
  // Earlier picker, else back to AUTO. Ignored while focus is in the version tree or the picker (their own keys) and
  // while focus is in a form control (the theme menu: D, H, A, F and Escape belong to the control there)
  document.addEventListener('keydown', function (e) {
    var el = e.target;
    if (el && ((el.closest && el.closest('select,input,textarea')) || el.isContentEditable)) return;
    if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    if (vtree.contains(document.activeElement) || earlier.contains(document.activeElement)) return;
    if (e.key === 'a' || e.key === 'A') {
      // inside this page (live-inspect.js): the page, its camera, trees and channel stay as they are behind it
      var id = show.attemptKey, url = id ? '/audit?stream=' + encodeURIComponent(id) : '/audit';
      if (!(window.OSOpticsInspect && window.OSOpticsInspect.open(url))) location.assign(url);
    } else if (e.key === 'd' || e.key === 'D') {
      if (!e.repeat) setDirected(!camDir.directed);
    } else if (e.key === 'h' || e.key === 'H') {
      if (!e.repeat) toggleHold();
    } else if (e.key === 'f' || e.key === 'F') {
      if (document.fullscreenElement) document.exitFullscreen();
      else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(function () {});
    } else if (e.key === 'Escape') {
      if (vtree.isOpen()) vtree.close(true);
      else if (earlier.isOpen()) earlier.close(true);
      else if (example.state !== 'off') hideExample();
      else if (!selector.auto) resumeAuto();
    }
  });

  window.__live = {
    live: live, show: show, director: camDir, selector: selector, stage: stage, panels: panels, flows: flows, vtree: vtree,
    // the orbit controls (tools aim the camera with them while director.userActive(true) holds the director off)
    orbit: controls,
    history: histStrip,
    earlier: earlier,
    layoutK: function () { return show.k; }, safeRect: function () { return show.safe; },
    // the layout (prefs.js's) and the workspace's folds and drawer: state(), fold('seats'|'results', on), diagnostics(on)
    workspace: {
      state: function () {
        return { layout: workspaceOn ? 'workspace' : 'presentation', seatsFolded: folded('seats'),
          resultsFolded: folded('results'), diagnostics: ws.diag, flows: !flows.quiet };
      },
      fold: function (which, on) { if (which in ws && which !== 'diag') { ws[which] = !!on; saveWorkspace(); applyLayout(); } },
      diagnostics: function (on) { ws.diag = !!on; saveWorkspace(); applyLayout(); }
    },
    camera: function () { return camDir.directed ? 'directed' : 'wide'; }, setCamera: function (mode) { setDirected(mode !== 'wide'); },
    // for tests and tools: the page and server clocks, the selection, a director tick now
    now: now, serverNow: serverNow, pin: pinAttempt, hold: holdCase, auto: resumeAuto, tick: function () { tick(true); },
    resync: resync, connect: connect, render: function () { renderTabs(); panels.refresh(now()); },
    advance: function (s) { clockAhead += Math.max(0, +s || 0); tick(true); return now(); },
    isRunning: isRunning, isCurrent: isCurrent, cases: selectorCases,
    // the conversation the page shows (embed-bridge.js's os-optics.select {session, lineage}): scope() ->
    // {session, lineage, own: [case keys], state: 'off' | 'waiting' | 'own' | 'reference'}; scopeTo({session, lineage})
    scope: scopeInfo, scopeTo: scopeTo,
    // the viewer's own choice of scope (the scope control): chooseScope(mode | null) and listing() -> {mode, host,
    // chosen, choices, away: [case keys the scope puts away]}
    chooseScope: chooseScope, listing: listingInfo,
    // "This conversation only" (setOnly(on) -> whether it is now as asked), the workspace's cards (their content,
    // openRequirement(id | '~' for the history), closeRequirement()) and the groups the tabs and seats stand for
    // ([{key, title, solution, design, cases: [case keys], listed}])
    setOnly: setOnly, requirements: requirementCards, openRequirement: openRequirement, closeRequirement: closeRequirement,
    groups: function () {
      return visibleGroups().map(function (G) {
        return { key: G.key, title: G.seat.name, solution: G.line ? G.line.name : null, design: G.line ? G.line.design : null,
          cases: G.cases.map(function (C) { return C.key; }), listed: groupListed(G) };
      });
    },
    readTree: function () { readTreeInfo(true); },
    autoPick: function (ck) { var C = live.cases[ck]; var a = C && autoPick(C); return a ? a.id : null; },
    // a bundled example (embed-bridge.js's os-optics.example.show): show(name or null), back(), state()
    example: {
      show: showExample, back: hideExample,
      state: function () {
        return { state: example.state, name: example.name, onStage: onExample(), title: example.info ? example.info.title : null };
      }
    }
  };
  // the on-air mark: LIVE, or (the channel down) the reconnecting note as its title
  function labelOnair() {
    var oa = $('onair');
    oa.classList.toggle('lost', !live.connected);
    var t = live.connected ? '' : LT('Connection to the Viewer lost. Reconnecting…');
    if (t) { oa.title = t; oa.setAttribute('aria-label', t); } else { oa.removeAttribute('title'); oa.removeAttribute('aria-label'); }
  }
  // no WebGL: the page still runs (results, deck, tree); the stage says why it is empty
  function labelGl() {
    var g = $('gl-note');
    if (!g) return;
    g.hidden = !stage.noGL;
    if (stage.noGL) g.textContent = LT('The 3D view needs WebGL, which this browser or graphics driver does not provide. Results and the design tree still update; turn on hardware acceleration or update the graphics driver to see the optical system.');
  }
  // standalone only: a one-press switch between English and Chinese (embedded, the workbench sets the language)
  var langBtn = $('langbtn');
  function labelLang() {
    if (!langBtn) return;
    var zh = LT.lang() === 'zh-CN';
    langBtn.textContent = zh ? 'EN' : '中文';
    langBtn.title = LT(zh ? 'Switch to English' : 'Switch to Chinese');
    langBtn.setAttribute('aria-label', langBtn.title);
    langBtn.setAttribute('lang', zh ? 'en' : 'zh-CN');
  }
  if (langBtn && window.OSOPrefs && !window.OSOPrefs.embedded()) {
    langBtn.hidden = false;
    langBtn.addEventListener('click', function () {
      window.OSOPrefs.locale.set(LT.lang() === 'zh-CN' ? 'en' : 'zh-CN');
    });
  }
  // standalone only: the appearance (System, Light, Dark), kept by prefs.js as on the classic page (embedded, the
  // workbench sets it). It covers the whole page: the panels, the 3D stage, its light and the strands
  var themeSel = $('themesel');
  function labelTheme() {
    if (!themeSel || !window.OSOPrefs) return;
    themeSel.value = window.OSOPrefs.theme.pref();
  }
  if (themeSel && window.OSOPrefs && !window.OSOPrefs.embedded()) {
    themeSel.hidden = false;
    themeSel.addEventListener('change', function () { window.OSOPrefs.theme.set(themeSel.value); });
  }
  if (window.OSOPrefs) window.OSOPrefs.onChange(function (kind) { if (kind === 'theme') labelTheme(); });
  // a theme switch, in place: the canvases, the strands and the 3D stage take the new colours on their next frame (the
  // stage by uniforms only: the camera, the bench, its state and its compiled programs stay)
  if (window.LiveTheme) {
    window.LiveTheme.onChange(function (_, reason) {
      var th = window.LiveTheme.get();
      panels.retheme();
      if (histStrip) histStrip.invalidate();
      if (reason !== 'instruments') stage.applyTheme(th);
      flows.retheme(th);
    });
    fetchJSON('/assets/live-instruments.json').then(function (profile) {
      if (!window.LiveTheme.setInstruments(profile)) throw new Error('Invalid instrument profile');
    }).catch(function () { console.warn('Kit Live: using neutral gains for live-instruments.json'); });
  }
  // a language switch, in place: the camera, the case on air and every open panel stay as they are
  LT.onChange(function () {
    labelCamdir(); labelOnair(); labelGl(); labelLang(); labelTheme(); labelWorkspace();
    // an edit's text is measured against its parent bench: recomputed only while that bench is still at hand
    Object.keys(live.atts).forEach(function (k) {
      var a = live.atts[k];
      if (a && a.editTxt !== undefined && beforeModel(a)) delete a.editTxt;
    });
    show.lastTag = '';
    panels.relabel();
    if (histStrip) histStrip.invalidate();
    vtree.relabel();
    earlier.relabel();
    reqs.relabel();
    stripKey = '';
    scopeSelKey = '';
    renderTabs();
    holdStage();
    renderExample();
    scopeKey = '';
    renderScope();
    panels.refresh(now());
  });
  labelOnair(); labelGl(); labelLang(); labelTheme();
  applyLayout();
  pushSafeRect(true);
  connect();
  raf = requestAnimationFrame(frame);
})();
