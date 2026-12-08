/* Live broadcast page: the live client (state + SSE), the seats / workstream tabs / results / status panels, the flows
   of light between them, and the show that ties the featured stream to the 3D stage and the director. Talks only to
   /api/live/*, /api/events and /audit. */
(function () {
  'use strict';
  var T = window.OPENSCI_THREE;
  var LS = window.LiveScene, LD = window.LiveDirector;
  var NEUTRAL_ACCENT = '#a9c3d6';
  var MODEL_CACHE = 5;   // stream benches kept built (a five-design show switches among ready benches)
  // seat colours: categorical, by first appearance (a seat is WHO works; the 3D light keeps its wavelengths)
  var SEAT_COLORS = ['#5fd4ff', '#ffb24a', '#c39bff', '#6ff0a8', '#ff7d9f', '#e6e15c', '#7f9dff', '#ff9a62',
    '#4fe0d2', '#f28be6', '#b8e86b', '#ffd27a'];

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function now() { return performance.now() / 1000; }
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
  function hexA(hex, a) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + a.toFixed(3) + ')';
  }
  // a stream's light colours from its Project's source wavelengths; `wave` (the tab glyph) is their mean, lifted
  function streamColors(s, wavelengths) {
    var rgbs = (wavelengths || []).map(wavelengthRGB).filter(Boolean);
    s.rgbs = rgbs.length ? rgbs : null;
    if (!rgbs.length) { s.wave = NEUTRAL_ACCENT; return; }
    var m = [0, 0, 0];
    rgbs.forEach(function (c) { m[0] += c[0]; m[1] += c[1]; m[2] += c[2]; });
    var top = Math.max(m[0], m[1], m[2], 1e-6);
    s.wave = hexOf(m.map(function (c) { return (c / top) * 0.84 + 0.16; }));
  }

  // ================================================================================================ live client
  var live = {
    // maps keyed by names from the channel have no prototype ('constructor' is a valid agent or stream id)
    home: null, streams: Object.create(null), order: [], liveSeq: null, resyncing: false, buffer: [], es: null,
    connected: false, listeners: [], seats: Object.create(null), seatOrder: [], projects: Object.create(null)
  };
  function emit(kind, data) { live.listeners.forEach(function (f) { f(kind, data); }); }

  // a seat per agent name (null: the one implicit local seat), coloured by first appearance
  function seatFor(agent) {
    var key = agent === null || agent === undefined || agent === '' ? '' : String(agent);
    var seat = live.seats[key];
    if (!seat) {
      var i = live.seatOrder.length;
      seat = live.seats[key] = { key: key, name: key || 'local', color: SEAT_COLORS[i % SEAT_COLORS.length], order: i };
      live.seatOrder.push(key);
    }
    return seat;
  }
  function seatList() { return live.seatOrder.map(function (k) { return live.seats[k]; }); }

  function fetchJSON(url) {
    return fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) { var e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
      return r.json();
    });
  }

  function newStream(sum) {
    return {
      id: sum.stream_id, order: live.order.length, accent: NEUTRAL_ACCENT, wave: NEUTRAL_ACCENT, rgbs: null,
      label: sum.label || sum.stream_id, attempt: 0, recTimes: [], paths: 0, history: [], landed: null, landedAt: 0,
      pend: 0
    };
  }
  // a stream summary (state or a `stream` message): a new attempt resets everything attempt-bound
  function applySummary(sum, fromState) {
    var s = live.streams[sum.stream_id];
    var created = false;
    if (!s) { s = live.streams[sum.stream_id] = newStream(sum); live.order.push(s.id); created = true; }
    var fresh = sum.attempt !== s.attempt;
    s.label = sum.label || s.label;
    s.agent = sum.agent === undefined ? null : sum.agent;
    s.seat = seatFor(s.agent);
    s.accent = s.seat.color;
    s.projectName = sum.project_name || s.projectName || s.label;
    if (!(s.projectName in live.projects)) live.projects[s.projectName] = Object.keys(live.projects).length;
    streamColors(s, sum.wavelengths_nm);
    if (fresh) {
      s.attempt = sum.attempt;
      s.paths = 0; s.recTimes = []; s.snapshot = null; s.end = null; s.resultAt = null; s.endedAt = null;
      s.landed = null; s.pend = 0;
      s.attemptSeenAt = now();
      s.startedAt = sum.started_at;
    }
    // earlier results of this stream by the same seat on the same Project only (a reused stream id keeps them apart)
    var hist = (sum.history || []).filter(function (x) {
      return (x.agent === undefined || (x.agent === null ? null : x.agent) === s.agent) &&
        (x.project_name === undefined || x.project_name === sum.project_name);
    });
    if (hist.length !== s.history.length) s.priorAt = now();
    s.history = hist;
    s.changes = sum.changes || null;
    s.status = sum.status || 'running';
    s.phase = sum.phase || null;
    s.last = sum.last || null;
    s.counters = Object.assign({ events: 0, gaps: 0, malformed: 0, last_seq: 0 }, sum.counters || {});
    if (sum.end && sum.end.attempt === s.attempt) { s.end = sum.end; if (!s.endedAt) s.endedAt = now(); }
    if (sum.snapshot) s.snapshot = sum.snapshot;
    if (s.last && /path/.test(s.last.unit || '')) s.paths = Math.max(s.paths, s.last.done || 0);
    if (fresh && !fromState) emit('start', s);
    if (fresh && fromState && !created) emit('start', s);
    if (created) emit('tabs');
    return s;
  }
  function statusOf(end) {
    if (!end) return 'running';
    if (end.exit_code === 130) return 'cancelled';
    return end.exit_code >= 0 && end.exit_code <= 3 ? 'finished' : 'failed';
  }

  function applyMessage(m) {
    if (live.liveSeq !== null && m.live_seq <= live.liveSeq) return;        // already applied (duplicate / pre-resync)
    if (live.liveSeq !== null && m.live_seq > live.liveSeq + 1) { resync(); return; }  // dropped messages: re-read
    live.liveSeq = m.live_seq;
    if (m.kind === 'home') { live.home = m.snapshot; emit('home'); return; }
    if (m.kind === 'stream') { applySummary(m.stream, false); emit('tabs'); return; }
    var s = live.streams[m.stream_id];
    if (!s) { resync(); return; }
    if (m.attempt !== s.attempt) return;   // a late message of another attempt never touches this one
    if (m.kind === 'progress') {
      if (m.seq <= s.counters.last_seq) return;
      s.counters.events += 1;
      s.counters.last_seq = m.seq;
      s.last = m.rec || null;
      var prevPhase = s.phase;
      s.phase = (m.rec && m.rec.phase) || s.phase;
      if (m.rec && /path/.test(m.rec.unit || '')) s.paths = Math.max(s.paths, m.rec.done || 0);
      s.recTimes.push(now());
      if (s.recTimes.length > 40) s.recTimes.shift();
      emit('progress', { s: s, phaseChanged: prevPhase !== s.phase, rec: m.rec });
    } else if (m.kind === 'gap') {
      s.counters.gaps += 1;
    } else if (m.kind === 'end') {
      s.end = m.end;
      s.status = statusOf(m.end);
      s.endedAt = now();
      emit('end', s);
    } else if (m.kind === 'snapshot') {
      s.snapshot = m.snapshot;
      if (isCurrent(s) && !s.resultAt) { s.resultAt = now(); emit('result', s); }
      emit('snapshot', s);
    }
    emit('tabs');
  }

  function resync() {
    if (live.resyncing) return;
    live.resyncing = true;
    fetchJSON('/api/live/state').then(function (st) {
      live.home = st.home || null;
      (st.streams || []).forEach(function (sum) { applySummary(sum, true); });
      Object.keys(live.streams).forEach(function (id) {
        var s = live.streams[id];
        // results that were already there when the page (re)read the state are simply in place: no flight
        if (s.snapshot && isCurrent(s) && !s.resultAt) { s.resultAt = now(); s.landed = s.attempt; s.landedAt = now() - 60; }
        if (s.end && !s.endedAt) s.endedAt = now() - 60;
      });
      live.liveSeq = st.live_seq;
      live.resyncing = false;
      var buf = live.buffer; live.buffer = [];
      buf.forEach(applyMessage);
      emit('home'); emit('tabs'); emit('resync');
    }).catch(function () {
      live.resyncing = false;
      setTimeout(resync, 2000);
    });
  }

  function connect() {
    if (live.es) live.es.close();
    var es = new EventSource('/api/events');
    live.es = es;
    es.addEventListener('open', function () { live.connected = true; emit('conn'); resync(); });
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

  // the integrity rule as the page applies it: the hub's verdict, for this stream's current attempt, after its end
  function isCurrent(s) {
    return !!(s && s.snapshot && s.snapshot.is_current_result === true && s.end && s.end.attempt === s.attempt);
  }

  // ================================================================================================ stage + show
  var stage = new LS.Stage($('stage'));
  var camDir = new LD.Camera();
  var selector = new LD.Selector();
  var controls = new T.OrbitControls(stage.camera, stage.renderer.domElement);
  controls.enableDamping = false;
  controls.addEventListener('start', function () { camDir.userActive(true); });
  controls.addEventListener('end', function () { camDir.userActive(false); });

  var models = Object.create(null);          // key -> {model, used}
  var loading = Object.create(null);         // key -> true
  var failed = Object.create(null);          // key -> time of the last failure
  var show = {
    key: null, streamId: null, attempt: null, model: null, revealedFor: null, homeModel: null,
    activity: 0, sweepAt: 3, sweepT: -1, focus: 0, lastTag: '', prevModelFor: Object.create(null), k: 0, fallbackK: 0
  };
  camDir.onCut = function () { show.flash = 1; };

  var HOME = '~home'; // the home scene's owner: '~' is outside the stream id pattern, so no stream can claim it
  function modelKey(streamId, snap) { return (streamId || HOME) + ':' + snap.snapshot_id; }
  function sceneUrl(streamId, snap) {
    var q = '?snapshot_id=' + encodeURIComponent(snap.snapshot_id);
    return streamId ? '/api/live/streams/' + encodeURIComponent(streamId) + '/scene' + q : '/api/live/home/scene' + q;
  }
  function ensureModel(streamId, snap) {
    var key = modelKey(streamId, snap);
    if (models[key]) { models[key].used = now(); return models[key].model; }
    if (loading[key] || (failed[key] && now() - failed[key] < 3)) return null;
    loadModel(streamId, snap);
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
  // goes on stage without stopping the frame loop
  function loadModel(streamId, snap) {
    var key = modelKey(streamId, snap);
    loading[key] = true;
    return loadScene(sceneUrl(streamId, snap)).then(function (doc) {
      return LS.Model.build ? LS.Model.build(stage, doc) : new LS.Model(stage, doc);
    }).then(function (model) {
      model.key = key; model.owner = streamId || HOME; model.snapshotId = snap.snapshot_id;
      return stage.precompile ? stage.precompile(model) : model;
    }).then(function (model) {
      delete loading[key];
      models[key] = { model: model, used: now() };
      evict();
      tick(true);
    }).catch(function (e) {
      delete loading[key];
      failed[key] = now();
      if (e && e.status === 409) resync();   // superseded: the state names the newer snapshot
    });
  }
  // a cached bench whose stream has moved on to another snapshot (or is gone) will not be featured again
  function staleModel(k) {
    var m = models[k].model, s = live.streams[m.owner];
    return m.owner === HOME || !s || !s.snapshot || s.snapshot.snapshot_id !== m.snapshotId;
  }
  // an LRU of parsed stream scenes, superseded ones first; the home scene stays (it is the fallback geometry while a
  // stream's scene loads)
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
  // running streams by their latest start), while the cache has room beside the featured one; a switch then puts a
  // ready bench on stage. Never during a reveal.
  var warming = false;
  function prewarm() {
    if (warming || document.hidden || camDir.mode === 'reveal') return;
    var fid = show.streamId, fs = featured();
    var held = 0;
    Object.keys(models).forEach(function (k) { if (!staleModel(k)) held++; });
    if (fs && fs.snapshot && !models[modelKey(fs.id, fs.snapshot)]) held++;    // the featured bench's own place
    if (held >= MODEL_CACHE) return;
    var t = now();
    var cands = live.order.map(function (id) { return live.streams[id]; }).filter(function (s) {
      if (s.id === fid || !s.snapshot) return false;
      var k = modelKey(s.id, s.snapshot);
      return !models[k] && !loading[k] && !(failed[k] && t - failed[k] < 10);
    });
    if (!cands.length) return;
    var rank = function (s) { return isCurrent(s) && s.landed !== s.attempt ? 2 : s.status === 'running' ? 1 : 0; };
    cands.sort(function (a, b) {
      return rank(b) - rank(a) || Math.max(b.attemptSeenAt || 0, b.resultAt || 0) - Math.max(a.attemptSeenAt || 0, a.resultAt || 0);
    });
    var s = cands[0], snap = s.snapshot;
    warming = true;
    var go = function () {
      if (s.snapshot !== snap || models[modelKey(s.id, snap)] || loading[modelKey(s.id, snap)]) { warming = false; return; }
      loadModel(s.id, snap).then(function () { warming = false; }, function () { warming = false; });
    };
    if (window.requestIdleCallback) window.requestIdleCallback(go, { timeout: 2000 }); else setTimeout(go, 200);
  }
  setInterval(prewarm, 1500);

  function featured() { return show.streamId ? live.streams[show.streamId] : null; }

  // the model to show for the featured stream: its own latest snapshot; before it has one, the home geometry
  function wantedModel() {
    var s = featured();
    if (s && s.snapshot) {
      var m = ensureModel(s.id, s.snapshot);
      if (m) return m;
      // its snapshot is still loading: keep what is on screen if it is this stream's geometry, else home
      if (show.model && show.model.owner === s.id) return show.model;
    }
    // a new attempt before its first snapshot: this stream's previous bench stays (the page holds the stage dark
    // for any other stream's bench)
    if (s && !s.snapshot && show.model && show.model.owner === s.id) return show.model;
    if (live.home) {
      var h = ensureModel(null, live.home);
      if (h) return h;
    }
    // nothing else loaded yet: keep the geometry on screen (results stay hidden: resultVisible checks the owner)
    return show.model;
  }

  // a result is visible only for the featured stream's current attempt, from its own snapshot's model
  function resultVisible() {
    var s = featured(), m = show.model;
    return !!(s && m && isCurrent(s) && m.owner === s.id && m.snapshotId === s.snapshot.snapshot_id && m.hasTraced());
  }

  // a featured stream's bench is its own: until its scene is on the stage, the stage stays dark
  function holdStage() {
    var s = featured();
    var own = !s || !!(show.model && show.model.owner === s.id);
    if (own !== show.ownBench) { show.ownBench = own; $('curtain').classList.toggle('hold', !own); }
  }
  function curtain(fn) {
    wantedModel();   // the newly featured stream's bench starts loading now, under the curtain
    var c = $('curtain');
    c.classList.add('down');
    setTimeout(function () { fn(); c.classList.remove('down'); }, 190);
  }

  // director-level choice of stream and model; called on events and a few times per second
  function tick(force) {
    var t = now();
    var list = live.order.map(function (id) {
      var s = live.streams[id];
      return { id: id, attempt: s.attempt, running: s.status === 'running', finished: s.status !== 'running',
        resultAt: isCurrent(s) ? s.resultAt : null };
    });
    // protect a reveal (and the first seconds of its hold) and an edit's ease from stream switches
    var holdFor = camDir.shot ? t - camDir.shot.t0 : 0;
    var busy = typeof camDir.isBusy === 'function' ? camDir.isBusy(t)
      : camDir.mode === 'reveal' || (camDir.mode === 'reveal-hold' && holdFor < 8);
    var editBusy = (typeof camDir.editBusy === 'function' ? camDir.editBusy() : camDir.mode === 'edit') && t - (show.editAt || 0) < 12;
    var id = selector.tick(t, list, busy, editBusy);
    if (id !== show.streamId) {
      var prev = show.streamId;
      show.streamId = id;
      show.attempt = null;
      // the previous stream's result leaves the stage and the card at once
      if (show.model && show.model.state) { show.model.state.traced = 0; show.model.state.spot = 0; }
      show.landWanted = null;
      panels.refresh(t);
      if (prev !== null || id !== null) {
        curtain(function () { applyModel(true); });
        renderTabs();
        return;
      }
    }
    applyModel(force);
  }

  function applyModel() {
    var s = featured();
    var m = wantedModel();
    if (m && m !== show.model) {
      // the same stream getting its own (or newer) geometry keeps the director's plan; a switch starts fresh
      var keep = show.modelStream === show.streamId && show.model !== null;
      show.modelStream = show.streamId;
      show.model = m;
      stage.setModel(m);
      camDir.setModel(m, { keepShot: keep });
      if (m.owner === HOME && !s) camDir.mode = 'idle';
      evict();
    }
    holdStage();
    if (!show.model) return;
    if (s && show.attempt !== s.attempt && show.model.owner === s.id) {
      // a new attempt on air (or a switch to this stream): direct it from its state, located on its own bench only
      // (while another Project's bench stands in, the stage is held dark and the attempt waits for its geometry)
      show.attempt = s.attempt;
      show.revealedFor = null;
      var freshStart = now() - (s.attemptSeenAt || 0) < 15 && s.status === 'running';
      var focus = s.changes ? show.model.locate(s.changes.targets, s.changes.ops) : null;
      show.focusPoint = focus;
      if (focus && freshStart) show.editAt = now();
      if (s.status === 'running') camDir.onAttempt(focus, freshStart);
      else if (!isCurrent(s)) camDir.onSettled();
    }
    if (s && resultVisible() && show.revealedFor !== s.id + '#' + s.attempt) {
      show.revealedFor = s.id + '#' + s.attempt;
      var freshResult = s.resultAt && now() - s.resultAt < 12;
      camDir.onResult(!freshResult);
    }
    if (!s && show.model.owner === HOME && camDir.mode !== 'idle' && camDir.mode !== 'settled') camDir.mode = 'idle';
  }

  // ================================================================================================ tabs
  // a tab per workstream: seat accent, project, workstream label, attempt, status; grouped by seat, then project
  var tabsNav = $('tabs'), tabsEl = $('tabs-track'), autoEl = $('auto');
  var tabEls = Object.create(null);
  function tabOrder() {
    return live.order.slice().sort(function (a, b) {
      var x = live.streams[a], y = live.streams[b];
      return x.seat.order - y.seat.order || live.projects[x.projectName] - live.projects[y.projectName] || x.order - y.order;
    });
  }
  function renderTabs() {
    var ids = tabOrder();
    var prevSeat = null;
    ids.forEach(function (id, i) {
      var s = live.streams[id];
      var t = tabEls[id];
      if (!t) {
        t = tabEls[id] = el('div', 'tab');
        t.setAttribute('role', 'tab');
        t.tabIndex = 0;
        t.appendChild(el('span', 'glyph'));
        var txt = el('span', 'txt');
        txt.appendChild(el('span', 'proj'));
        txt.appendChild(el('span', 'label'));
        t.appendChild(txt);
        t.appendChild(el('span', 'att'));
        t.appendChild(el('span', 'st'));
        t.appendChild(el('span', 'rx'));
        var pick = function () { selector.hold(id, now()); autoEl.classList.remove('on'); tick(true); renderTabs(); };
        t.addEventListener('click', pick);
        t.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
      }
      if (tabsEl.children[i] !== t) tabsEl.insertBefore(t, tabsEl.children[i] || null);
      if (t._accent !== s.accent) { t._accent = s.accent; t.style.setProperty('--accent', s.accent); }
      if (t._wave !== s.wave) { t._wave = s.wave; t.style.setProperty('--wave', s.wave); }
      var cls = 'tab ' + (s.status || 'running');
      if (prevSeat !== null && prevSeat !== s.seat.key) cls += ' grp';
      prevSeat = s.seat.key;
      if (id === show.streamId) cls += ' on';
      if (!selector.auto && id === selector.featured) cls += ' held';
      var st = '';
      if (s.status === 'finished') {
        if (!isCurrent(s)) cls += ' pending';
        else {
          var sc = window.LivePanels.score(s.snapshot.targets);
          st = sc.total ? sc.met + '/' + sc.total : '';
          if (!sc.all) cls += ' unmet';
        }
      } else if (s.status === 'failed') st = '✕';
      else if (s.status === 'cancelled') st = '–';
      else if (s.paths > 0) st = compact(s.paths);
      t.className = cls;
      t.setAttribute('aria-selected', id === show.streamId ? 'true' : 'false');
      t.title = s.seat.name + ' · ' + s.projectName + ' · ' + s.label + ' #' + s.attempt;
      var tx = t.children[1];
      if (tx.children[0].textContent !== s.projectName) tx.children[0].textContent = s.projectName;
      if (tx.children[1].textContent !== s.label) tx.children[1].textContent = s.label;
      t.children[2].textContent = s.attempt > 1 ? '#' + s.attempt : '';
      t.children[3].textContent = st;
    });
    autoEl.classList.toggle('on', selector.auto);
    show.tabsDirty = true;
  }
  autoEl.addEventListener('click', function () { selector.resume(); renderTabs(); tick(true); });

  // camera direction: directed (the director's shots) or fixed wide (HOME, still); independent of AUTO / pinned.
  // `D` or the button toggles; ?camera=wide starts fixed wide. A drag still turns the camera; it eases back after.
  var camdirEl = $('camdir');
  if (!camdirEl) {
    camdirEl = el('button', 'camdir');
    camdirEl.type = 'button';
    camdirEl.id = 'camdir';
    autoEl.parentNode.insertBefore(camdirEl, autoEl);
  }
  camdirEl.textContent = 'DIRECT';
  camdirEl.title = 'Camera direction (D)';
  function renderCamdir() {
    camdirEl.classList.toggle('on', camDir.directed);
    camdirEl.setAttribute('aria-pressed', camDir.directed ? 'true' : 'false');
  }
  // the choice lasts for this tab's session (a trip to the audit page and back keeps it); ?camera= wins
  var CAM_KEY = 'os-optics-kit.live.camera';
  function setDirected(on) {
    camDir.setDirected(on);
    renderCamdir();
    try { sessionStorage.setItem(CAM_KEY, on ? 'directed' : 'wide'); } catch (e) { /* storage off: this page only */ }
  }
  camdirEl.addEventListener('click', function () { setDirected(!camDir.directed); });
  var camQ = /[?&]camera=(wide|directed)(&|$)/.exec(location.search), camS = null;
  try { camS = sessionStorage.getItem(CAM_KEY); } catch (e) { camS = null; }
  if ((camQ ? camQ[1] : camS) === 'wide') camDir.setDirected(false);
  renderCamdir();
  // overflow: the featured tab stays in view; a wheel scrolls the row; the edges fade where tabs continue
  tabsNav.addEventListener('wheel', function (e) {
    if (tabsNav.scrollWidth <= tabsNav.clientWidth) return;
    tabsNav.scrollLeft += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY);
    show.tabsScrolledAt = now();
    e.preventDefault();
  }, { passive: false });
  function keepTabInView(t) {
    var over = tabsNav.scrollWidth > tabsNav.clientWidth + 1;
    tabsNav.classList.toggle('fl', over && tabsNav.scrollLeft > 2);
    tabsNav.classList.toggle('fr', over && tabsNav.scrollLeft < tabsNav.scrollWidth - tabsNav.clientWidth - 2);
    if (!over || t - (show.tabsScrolledAt || -99) < 6) return;
    var tab = tabEls[show.streamId];
    if (!tab) return;
    var l = tab.offsetLeft, r = l + tab.offsetWidth, pad = 48;
    var want = tabsNav.scrollLeft;
    if (l - pad < want) want = Math.max(0, l - pad);
    else if (r + pad > want + tabsNav.clientWidth) want = r + pad - tabsNav.clientWidth;
    if (Math.abs(want - tabsNav.scrollLeft) > 1) tabsNav.scrollLeft = approach(tabsNav.scrollLeft, want, 6, 1 / 30);
  }
  function tabPoint(id) {
    var t = tabEls[id];
    if (!t) return null;
    var r = panels.box(t), nav = panels.box(tabsNav);
    var cx = clamp(r.left + r.width / 2, nav.left + 8, nav.right - 8);
    return { x: cx, y: r.bottom - 1 };
  }

  // ================================================================================================ panels + flows
  var panels = new window.LivePanels.Panels({
    live: live, seats: seatList, isCurrent: isCurrent, featuredId: function () { return show.streamId; },
    U: { fmtValue: fmtValue, words: words, wavelengthRGB: wavelengthRGB }
  });
  var flows = new window.LiveFlows.Flows($('flows')), FS = window.LiveFlows.styles;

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
    var image = m.image ? m.image.center.clone() : m.onAxis(m.frame.axEnd);
    if (m.spots && m.spots.length) {
      image = new T.Vector3();
      m.spots.forEach(function (sp) { image.add(sp.center); });
      image.multiplyScalar(1 / m.spots.length);
    }
    return { lens: lens, image: image, source: null, focus: show.focusPoint ? show.focusPoint.point : null };
  }
  // the featured stream's work point on screen: the edited element while its attempt computes, else the lens
  function workPoint(s) {
    var m = show.model;
    if (!m || m.owner !== s.id) return null;
    var a = anchors();
    if (!a) return null;
    var p = toScreen(s.status === 'running' && a.focus ? a.focus : a.lens);
    return p && p.visible !== false ? p : null;
  }
  function imagePoint(s) {
    var m = show.model;
    if (!m || m.owner !== s.id) return null;
    var a = anchors();
    var p = a && toScreen(a.image);
    return p && p.visible !== false ? p : null;
  }

  // the safe rect for the HOME shot: between the seats and the results, under the tabs, above the instrument deck
  function safeRect() {
    var W = window.innerWidth, H = window.innerHeight;
    var seats = $('seats'), results = $('results'), status = $('status'), top = $('top');
    var gap = clamp(W * 0.05, 28, 110);
    var x0 = (seats.offsetLeft + seats.offsetWidth + gap) / W;
    var x1 = (results.offsetLeft - gap) / W;
    var y0 = (top.offsetTop + top.offsetHeight + clamp(H * 0.05, 16, 56)) / H;
    var y1 = (status.offsetTop - clamp(H * 0.03, 10, 32)) / H;
    if (x1 - x0 < 0.3) { var c = (x0 + x1) / 2; x0 = c - 0.15; x1 = c + 0.15; }
    return { x0: +x0.toFixed(4), x1: +x1.toFixed(4), y0: +y0.toFixed(4), y1: +y1.toFixed(4) };
  }
  function pushSafeRect(force) {
    var r = safeRect(), key = JSON.stringify(r);
    show.safe = r;
    if (!force && key === show.safeKey) return;
    show.safeKey = key;
    if (typeof camDir.setSafeRect === 'function') camDir.setSafeRect(r);
  }
  window.addEventListener('resize', function () { show.feat = null; setTimeout(function () { pushSafeRect(true); }, 60); });

  // the result of a stream lands in the results column: a flight of its light from where it is (the image plane of
  // the bench on screen, else its tab), then a faint return strand to its seat, where the result unfurls
  function landResult(s, from) {
    var attempt = s.attempt;
    if (!isCurrent(s) || s.landed === attempt || s.landing === attempt) return;
    s.landing = attempt;
    var key = 'R:' + s.id + '#' + attempt;
    var cols = s.rgbs && s.rgbs.length ? s.rgbs : [s.accent];
    var ok = function () { return s.attempt === attempt && isCurrent(s); };
    // the handoff: a lance of the result's own light (its wavelengths) leads a dense burst from the image plane to the
    // card, which ignites on arrival; then the seat's colour runs back to the seat, where it lands with a smaller flare
    flows.flight(key, function () { return ok() ? from() : null; }, function () { return ok() ? panels.resultAnchor(s) : null; },
      Object.assign(FS.result(s.wave || s.accent, cols), {
        onArrive: function () {
          if (!ok()) return;
          s.landed = attempt; s.landedAt = now();
          flows.flight('B:' + s.id + '#' + attempt, function () { return ok() ? panels.resultAnchor(s) : null; },
            function () { return ok() ? seatHub(s.seat) || panels.runAnchor(s) : null; }, Object.assign(FS.ret(s.accent), {
              onArrive: function () {
                if (!ok()) return;
                flows.ring('H:' + s.seat.key);
                var sc = window.LivePanels.score(s.snapshot.targets);
                panels.action(s, 'result', sc.total ? sc.met + '/' + sc.total + ' met' : words(s.snapshot.execution_outcome || 'done').toLowerCase(),
                  sc.all ? 'met' : 'unmet');
              }
            }));
        }
      }));
  }
  // the director starts its ease back to HOME: the flight leaves once the panels are mostly back in view
  function returnHome(reason) {
    // an in-place reveal hands its result over when its light is done; a camera toggle hands nothing over
    if (reason === 'reveal' || reason === 'toggle') return;
    var s = featured();
    if (!s || !isCurrent(s) || s.landed === s.attempt) return;
    show.landWanted = { id: s.id, attempt: s.attempt, at: now() };
  }
  function launchLanding(t, k) {
    var w = show.landWanted;
    if (!w) return;
    var s = live.streams[w.id];
    if (!s || s.attempt !== w.attempt || w.id !== show.streamId) { show.landWanted = null; return; }
    if (k > 0.3 && t - w.at < 7) return;
    show.landWanted = null;
    landResult(s, function () { return imagePoint(s) || tabPoint(s.id); });
  }
  camDir.onReturnHome = returnHome;

  // ================================================================================================ action text
  // a short human line for the edit of an attempt (the edit record's ops), with deltas against the geometry the
  // page saw before the edit (this stream's previous model or the home scene) when it has the number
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
        } else txt = id + ' moved';
      } else if (op.op === 'set_optical_model_value' && typeof op.value === 'number') {
        var m = /^\/surfaces\/(\d+)\/(\w+)/.exec(op.path || '');
        var info = m && before ? before.describe(op.model_id, parseInt(m[1], 10)) : null;
        var field = m ? m[2].replace(/_mm$/, '') : 'value';
        var name = info ? info.surface : op.model_id;
        if (info && field === 'radius' && typeof info.radius_mm === 'number' && info.radius_mm) {
          txt = name + ' R ' + signed((op.value / info.radius_mm - 1) * 100, 1) + ' %';
        } else txt = name + ' ' + words(field) + ' → ' + op.value;
      } else if (op.op === 'transform') {
        txt = (op.selector && op.selector.ids ? op.selector.ids.join(', ') : 'selection') + ' moved';
      } else {
        txt = words(op.op.replace(/^set_/, '')) + (op.instance_id || op.target_id || op.model_id ? ' ' + (op.instance_id || op.target_id || op.model_id) : '');
      }
      if (txt && !seen[txt]) { seen[txt] = true; out.push(txt); }
    });
    return out.slice(0, 2).join(' · ') + (out.length > 2 ? ' · +' + (out.length - 2) : '');
  }
  // the geometry an edit is measured against: this stream's own earlier bench only (never another Project's)
  function beforeModel(s) {
    var prev = show.prevModelFor[s.id + '#' + (s.attempt - 1)];
    if (prev) return prev;
    var own = null;
    Object.keys(models).forEach(function (k) {
      var m = models[k].model;
      if (m.owner === s.id && (!s.snapshot || m.snapshotId !== s.snapshot.snapshot_id) && (!own || models[k].used > own.used)) own = models[k];
    });
    return own ? own.model : null;
  }
  function shortName(s) {
    var p = String(s.projectName || '');
    var first = p.split(/\s+/)[0];
    var proj = p.length <= 10 ? p : (first.length <= 14 ? first : p.slice(0, 13) + '…');
    return proj + ' ' + s.label;
  }

  // ================================================================================================ featured tag
  // the featured stream's caption in the close-up (the pass-1 corner tag); in HOME the panels carry it
  var tagEl = $('tag'), tagK = $('tag-k'), tagV = $('tag-v'), tagN = $('tag-n'), beatEl = $('beat');
  function updateTag(t) {
    var s = featured();
    if (!s) { tagEl.classList.remove('show'); return; }
    tagEl.style.setProperty('--accent', s.accent);
    var k = s.seat.name + '  ·  ' + s.projectName + '  ·  ' + s.label + (s.attempt > 1 ? '  ·  #' + s.attempt : '');
    var v = '', n = '', edit = false;
    if (s.changes && (camDir.mode === 'edit' || (s.status === 'running' && t - (s.attemptSeenAt || 0) < 14))) {
      // measured once, when the attempt started (later this stream's cache also holds the edited bench)
      v = s.editFor === s.attempt ? s.editTxt : editText(s.changes, show.prevModelFor[s.id + '#' + (s.attempt - 1)] || null);
      edit = !!v;
    }
    if (!v) {
      if (s.status === 'running') v = s.phase ? words(s.phase) : 'starting';
      else if (s.status === 'finished') v = isCurrent(s) ? (s.snapshot.execution_outcome ? words(s.snapshot.execution_outcome).toLowerCase() : 'done') : 'finishing';
      else v = s.status;
    }
    if (s.paths > 0) n = s.paths.toLocaleString('en-US') + ' paths';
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
        var h = s.status === 'running' ? 3 + act * 10 * (0.5 + 0.5 * Math.abs(Math.sin(t * (5 + i * 1.7) + i))) : 3;
        bars[i].style.height = h.toFixed(1) + 'px';
      }
    }
  }

  // ================================================================================================ events -> show
  live.listeners.push(function (kind, data) {
    var t = now();
    if (kind === 'tabs') { renderTabs(); return; }
    if (kind === 'conn') { $('onair').classList.toggle('lost', !live.connected); return; }
    if (kind === 'start') {
      // keep the model this stream showed in its previous attempt for edit deltas
      if (show.model && show.model.owner === data.id) {
        // only the stream's previous attempt is ever read: drop its older ones (each holds a whole bench)
        for (var pk in show.prevModelFor) if (pk.indexOf(data.id + '#') === 0) delete show.prevModelFor[pk];
        show.prevModelFor[data.id + '#' + (data.attempt - 1)] = show.model;
      }
      var s0 = data;
      var verb = s0.changes && s0.changes.ops && s0.changes.ops.length ? 'edit' : 'run';
      selector.event('start', data.id, t, data.attempt, verb === 'edit');
      var txt = verb === 'edit' ? editText(s0.changes, beforeModel(s0)) : '';
      s0.editTxt = txt; s0.editFor = s0.attempt;
      panels.action(s0, verb, txt || shortName(s0), verb);
      panels.tick(s0, 'dispatch', t);
      // an event of the rate only when seen live (a start the page reads from the state on a resync was not)
      if (!live.resyncing) panels.event(s0, 'dispatch', t);
      s0.pend += 6;
      flows.cancel('R:' + s0.id + '#'); flows.cancel('B:' + s0.id + '#');
      dispatchImpulse(s0, verb);
      tick(true);
      return;
    }
    if (kind === 'progress') {
      var s = data.s;
      panels.record(s, t);
      panels.event(s, 'progress', t);
      if (s.id === show.streamId) {
        stage.addPulse();
        if (show.model) show.model.spawnComets(data.phaseChanged ? 8 : 2 + Math.round(show.activity * 2));
        camDir.onBeat();
        if (data.phaseChanged) show.sweepAt = t;
      }
      s.pend = Math.min(s.pend + (data.phaseChanged ? 3 : 1), 14);
      return;
    }
    if (kind === 'result') {
      selector.event('result', data.id, t, data.attempt);
      panels.tick(data, 'result', t, window.LivePanels.score(data.snapshot.targets).all);
      // a background stream's result flies from its tab now; the featured one waits for the return to HOME
      if (data.id !== show.streamId) landResult(data, function () { return tabPoint(data.id); });
      tick(true);
      return;
    }
    if (kind === 'end') {
      panels.event(data, 'end', t);
      if (data.status === 'failed' || data.status === 'cancelled') panels.action(data, data.status === 'failed' ? 'fail' : 'stop', shortName(data), 'bad');
      tick(true);
      return;
    }
    if (kind === 'snapshot' || kind === 'home' || kind === 'resync') tick(true);
  });
  live.listeners.push(function (kind) {
    if (kind === 'start' || kind === 'end' || kind === 'snapshot' || kind === 'resync') panels.refresh(now());
  });
  // the deck's command list: what was dispatched before this page connected (each stream's current attempt)
  live.listeners.push(function (kind) { if (kind === 'resync') panels.backfill(now()); });

  // the flows of this frame. Every seat has a hub just right of its column, where its workstreams fan out: a short
  // feeder from each running row to the hub, then a bundle from the hub to the work (the featured stream: the part of
  // the bench it works on; the others: their tabs). Highlights run on the bundles at the Engine progress rate (a steady
  // trickle) plus a burst per record; the motes under it all quicken with the work on air and keep off the bench.
  function seatHub(seat) {
    var head = panels.seatAnchor(seat);
    if (!head) return null;
    var lo = head.y, hi = head.y, x = head.x;
    live.order.forEach(function (id) {
      var s = live.streams[id];
      if (s.seat !== seat) return;
      var a = panels.runAnchor(s);
      if (a) { lo = Math.min(lo, a.y); hi = Math.max(hi, a.y); x = a.x; }
    });
    return { x: x + 18 * flows.S, y: (lo + hi) / 2 };
  }
  // where a stream's work is on screen: the featured stream's bench part, else its tab
  function workTarget(s) {
    var p = s.id === show.streamId ? workPoint(s) : null;
    if (p) return { x: p.x, y: p.y, inn: [1, 0] };
    p = tabPoint(s.id);
    return p ? { x: p.x, y: p.y, inn: [0, -1] } : null;
  }
  // a command dispatched by a seat: a bolt from its hub to the work it starts
  function dispatchImpulse(s, verb) {
    var attempt = s.attempt;
    s.pend = 0;   // the attempt's first light follows the bolt (onArrive), not ahead of it
    flows.impulse('I:' + s.id + '#' + attempt, function () { return seatHub(s.seat); },
      function () { return s.attempt === attempt ? workTarget(s) : null; }, Object.assign(FS.dispatch(s.accent, verb === 'edit'), {
        hub: 'H:' + s.seat.key, onArrive: function () { if (s.attempt === attempt) s.pend += 5; }
      }));
  }
  var flowsAt = 0, seatsCol = $('seats'), resultsCol = $('results'), deckEl = $('status');
  function declareFlows(t, k) {
    var fid = show.streamId, S = flows.S, fdt = clamp(t - flowsAt, 0, 0.1);
    flowsAt = t;
    var bySeat = Object.create(null), total = 0, tints = [];
    live.order.forEach(function (id) {
      var s = live.streams[id];
      var b = bySeat[s.seat.key] || (bySeat[s.seat.key] = { seat: s.seat, n: 0, rate: 0 });
      if (s.status === 'running') {
        var r = recentRate(s, t);
        b.n++; b.rate += r; total += r;
      }
    });
    seatList().forEach(function (seat) {
      var b = bySeat[seat.key];
      if (!b) return;
      b.hub = seatHub(seat);
      if (b.hub) flows.hub('H:' + seat.key, b.hub, seat.color, b.n ? 0.35 + 0.65 * clamp(b.rate / 3, 0, 1) : 0, b.n);
      if (b.n) tints.push(window.LiveFlows.rgbOf(seat.color));
    });
    live.order.forEach(function (id) {
      var s = live.streams[id];
      var a = panels.runAnchor(s), hub = bySeat[s.seat.key] && bySeat[s.seat.key].hub;
      if (!a || !hub) return;
      var key = null, running = s.status === 'running';
      var rate = running ? recentRate(s, t) : 0, lv = clamp(rate / 2.5, 0, 1);
      if (running) flows.link('F:' + id + '#' + s.attempt, a, hub, FS.feeder(s.accent));
      if (id === fid) {
        var p = workPoint(s);
        if (p) {
          key = 'L:' + id + '#' + s.attempt;
          flows.link(key, hub, p, FS.featured(s.accent, running, lv, show.activity, k, S));
        }
      } else if (running) {
        var tp = tabPoint(id);
        if (tp) {
          key = 'T:' + id + '#' + s.attempt;
          flows.link(key, hub, tp, FS.background(s.accent, lv, k, S));
        }
      }
      if (key && s.pend > 0) {
        flows.pulse(key, Math.min(s.pend, id === fid ? 6 : 3), FS.burst(id === fid));
        s.pend = 0;
      } else if (!key) s.pend = 0;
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
  }

  // a featured result still waiting to land: the director's return to HOME carries it; failing that, its own clock
  function pendingLanding(t) {
    var s = featured();
    if (s && isCurrent(s) && s.landed !== s.attempt && s.landing !== s.attempt) {
      var mode = camDir.mode;
      if (!hasLayoutApi && show.prevMode === 'reveal-hold' && mode === 'settled') returnHome();
      else if (t - (s.resultAt || t) > 32 && !show.landWanted) returnHome();
    }
    show.prevMode = camDir.mode;
    // a result that lands while another stream is on air (e.g. after a switch away) flies from its tab
    live.order.forEach(function (id) {
      var x = live.streams[id];
      if (id !== show.streamId && isCurrent(x) && x.landed !== x.attempt && x.landing !== x.attempt) {
        landResult(x, function () { return tabPoint(x.id); });
      }
    });
  }

  // the brand corner follows the layout: its frame fades with --k (CSS); past halfway it slims to one line and its GitHub
  // link leaves (inert: no click, no focus) until the wide shot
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
    if (t - ticker > 0.5) { ticker = t; tick(false); }
    // this frame's layout reads first (the panels, the tabs), then the writes
    var tabList = [tabsNav];
    for (var tid in tabEls) tabList.push(tabEls[tid]);
    panels.beginFrame(tabList);
    keepTabInView(t);
    if (t - safeAt > 1) { safeAt = t; pushSafeRect(false); hasLayoutApi = typeof camDir.layoutK === 'number'; }
    var s = featured();
    // rhythm: progress records drive activity (pulse rate and brightness), never a percentage
    var rate = s && s.status === 'running' ? recentRate(s, t) : 0;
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
    // while the stage is held dark (the featured bench is loading) the operations view stays up
    show.holdK = approach(show.holdK || 0, show.ownBench === false ? 1 : 0, 3, dt);
    var k = clamp(layoutK() || 0, 0, 1) * (1 - show.holdK);
    if (Math.abs(k - show.k) > 0.002 || (k !== show.k && (k === 0 || k === 1))) {
      show.k = k;
      appEl.style.setProperty('--k', k.toFixed(3));
      if (k > 0.55 || k < 0.45) brandSlim(k > 0.5);
    }
    holdStage();
    // light
    var m = show.model;
    if (m) {
      m.setLight(s ? s.rgbs : null);
      var st = m.state, res = resultVisible();
      var head = res ? (camDir.revealHead === null ? 0 : camDir.revealHead) : 0;
      st.head = head;
      st.traced = res ? approach(st.traced, 1, 4, dt) : 0;           // never fades out slowly: off at once
      var schemTarget = res ? clamp(1 - head * 1.1, 0, 1) : (s ? (s.status === 'running' ? 1 : 0.55) : 0.6);
      st.schem = approach(st.schem, schemTarget, res ? 6 : 1.2, dt);
      var spotWas = st.spot;
      st.spot = res && head >= 1 ? approach(st.spot, 1, 2.5, dt) : 0;
      if (spotWas === 0 && st.spot > 0) st.burst = 1;
      st.burst = Math.max(0, st.burst - dt * 0.7);
      st.hint = approach(st.hint, res ? 0 : (s && s.status === 'running' ? 0.35 + 0.65 * show.activity : 0.25), 1.5, dt);
      st.srcLevel = approach(st.srcLevel, res ? 1 : (s && s.status === 'running' ? 0.55 + 0.45 * show.activity : 0.35), 2, dt);
      // a slow sweep of light across the glass every few seconds, and one on every phase change
      var f = m.frame;
      if (t >= show.sweepAt) { show.sweepT = t; show.sweepAt = t + 6.5 + Math.random() * 3 - show.activity * 2; }
      var su = (t - show.sweepT) / (2.4 - show.activity * 0.6);
      stage.U.uSweep.value = su >= 0 && su <= 1 ? f.axStart - f.length * 0.1 + su * f.length * 1.25 : -1e7;
      // the edited element glows while its attempt computes
      var fp = show.focusPoint;
      var wantFocus = fp && s && s.status === 'running' ? (camDir.mode === 'edit' ? 1 : 0.35) : 0;
      if (fp) { stage.U.uFocusP.value.copy(fp.point); stage.U.uFocusR.value = Math.max(fp.radius * 0.7, f.radius * 0.5); }
      stage.U.uFocus.value = approach(stage.U.uFocus.value, wantFocus, 1.5, dt);
      if (!fp) stage.U.uFocusR.value = f.radius;
    }
    stage.render(t, dt);
    panels.update(t, k);
    tabGlow(t);
    pendingLanding(t);
    launchLanding(t, k);
    declareFlows(t, k);
    flows.k = k;
    flows.draw(t, dt, 1);
    updateTag(t);
    adapt(t);
  }
  // a background tab's receiver brightens as its records arrive (after their comets' flight)
  function tabGlow(t) {
    live.order.forEach(function (id) {
      var s = live.streams[id], tb = tabEls[id];
      if (!tb) return;
      var since = t - (s.hitAt || -9) - 1.3;
      var g = id !== show.streamId && s.status === 'running' && since > 0 ? clamp(1 - since / 0.6, 0, 1) : 0;
      if (Math.abs((tb._glow || 0) - g) > 0.03) { tb._glow = g; tb.style.setProperty('--hit', g.toFixed(2)); }
    });
  }
  function recentRate(s, t) {
    var n = 0;
    for (var i = s.recTimes.length - 1; i >= 0 && t - s.recTimes[i] < 2.5; i--) n++;
    return n / 2.5;
  }
  // adaptive quality: drop the pixel ratio when frames are slow, recover when fast
  function adapt(t) {
    if (frameTimes.length < 60) return;
    var avg = frameTimes.reduce(function (a, b) { return a + b; }, 0) / frameTimes.length;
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
  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'a' || e.key === 'A') {
      var id = show.streamId;
      location.assign(id ? '/audit?stream=' + encodeURIComponent(id) : '/audit');
    } else if (e.key === 'd' || e.key === 'D') {
      if (!e.repeat) setDirected(!camDir.directed);
    } else if (e.key === 'f' || e.key === 'F') {
      if (document.fullscreenElement) document.exitFullscreen();
      else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(function () {});
    }
  });

  window.__live = {
    live: live, show: show, director: camDir, selector: selector, stage: stage, panels: panels, flows: flows,
    layoutK: function () { return show.k; }, safeRect: function () { return show.safe; },
    camera: function () { return camDir.directed ? 'directed' : 'wide'; }, setCamera: function (mode) { setDirected(mode !== 'wide'); }
  };
  pushSafeRect(true);
  connect();
  raf = requestAnimationFrame(frame);
})();
