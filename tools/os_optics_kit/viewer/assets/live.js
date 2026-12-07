/* Live broadcast page: the live client (state + SSE), stream tabs and data flows, and the show that ties the selected
   stream to the 3D stage and the director. Talks only to /api/live/*, /api/events and /audit. */
(function () {
  'use strict';
  var T = window.OPENSCI_THREE;
  var LS = window.LiveScene, LD = window.LiveDirector;
  var NEUTRAL_ACCENT = '#a9c3d6';
  var MODEL_CACHE = 3;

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
  // a stream's colours from its Project's source wavelengths; the UI accent is the (mean) colour lifted a little
  function streamColors(s, wavelengths) {
    var rgbs = (wavelengths || []).map(wavelengthRGB).filter(Boolean);
    s.rgbs = rgbs.length ? rgbs : null;
    if (!rgbs.length) { s.accent = NEUTRAL_ACCENT; return; }
    var m = [0, 0, 0];
    rgbs.forEach(function (c) { m[0] += c[0]; m[1] += c[1]; m[2] += c[2]; });
    var top = Math.max(m[0], m[1], m[2], 1e-6);
    s.accent = hexOf(m.map(function (c) { return (c / top) * 0.84 + 0.16; }));
  }

  // ================================================================================================ live client
  var live = {
    home: null, streams: {}, order: [], liveSeq: null, resyncing: false, buffer: [], es: null, connected: false,
    listeners: []
  };
  function emit(kind, data) { live.listeners.forEach(function (f) { f(kind, data); }); }

  function fetchJSON(url) {
    return fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) { var e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
      return r.json();
    });
  }

  function newStream(sum) {
    return {
      id: sum.stream_id, order: live.order.length, accent: NEUTRAL_ACCENT, rgbs: null,
      label: sum.label || sum.stream_id, attempt: 0, recTimes: [], paths: 0
    };
  }
  // a stream summary (state or a `stream` message): a new attempt resets everything attempt-bound
  function applySummary(sum, fromState) {
    var s = live.streams[sum.stream_id];
    var created = false;
    if (!s) { s = live.streams[sum.stream_id] = newStream(sum); live.order.push(s.id); created = true; }
    var fresh = sum.attempt !== s.attempt;
    s.label = sum.label || s.label;
    streamColors(s, sum.wavelengths_nm);
    if (fresh) {
      s.attempt = sum.attempt;
      s.paths = 0; s.recTimes = []; s.snapshot = null; s.end = null; s.resultAt = null;
      s.attemptSeenAt = now();
      s.startedAt = sum.started_at;
    }
    s.changes = sum.changes || null;
    s.status = sum.status || 'running';
    s.phase = sum.phase || null;
    s.last = sum.last || null;
    s.counters = Object.assign({ events: 0, gaps: 0, malformed: 0, last_seq: 0 }, sum.counters || {});
    if (sum.end && sum.end.attempt === s.attempt) s.end = sum.end;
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
        if (s.snapshot && isCurrent(s) && !s.resultAt) s.resultAt = now();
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

  var models = {};          // key -> {model, used}
  var loading = {};         // key -> true
  var failed = {};          // key -> time of the last failure
  var show = {
    key: null, streamId: null, attempt: null, model: null, revealedFor: null, homeModel: null,
    activity: 0, sweepAt: 3, sweepT: -1, focus: 0, cardMode: '', lastTag: '', prevModelFor: {}
  };
  camDir.onCut = function () { show.flash = 1; };

  function modelKey(streamId, snap) { return (streamId || 'home') + ':' + snap.snapshot_id; }
  function sceneUrl(streamId, snap) {
    var q = '?snapshot_id=' + encodeURIComponent(snap.snapshot_id);
    return streamId ? '/api/live/streams/' + encodeURIComponent(streamId) + '/scene' + q : '/api/live/home/scene' + q;
  }
  function ensureModel(streamId, snap) {
    var key = modelKey(streamId, snap);
    if (models[key]) { models[key].used = now(); return models[key].model; }
    if (loading[key] || (failed[key] && now() - failed[key] < 3)) return null;
    loading[key] = true;
    fetchJSON(sceneUrl(streamId, snap)).then(function (doc) {
      delete loading[key];
      var model = new LS.Model(stage, doc);
      model.key = key; model.owner = streamId || 'home'; model.snapshotId = snap.snapshot_id;
      models[key] = { model: model, used: now() };
      evict();
      tick(true);
    }).catch(function (e) {
      delete loading[key];
      failed[key] = now();
      if (e && e.status === 409) resync();   // superseded: the state names the newer snapshot
    });
    return null;
  }
  // an LRU of parsed stream scenes; the home scene stays (it is the fallback geometry while a stream's scene loads)
  function evict() {
    var keys = Object.keys(models).filter(function (k) { return k.indexOf('home:') !== 0 || !live.home || k !== modelKey(null, live.home); });
    if (keys.length <= MODEL_CACHE) return;
    keys.sort(function (a, b) { return models[a].used - models[b].used; });
    keys.slice(0, keys.length - MODEL_CACHE).forEach(function (k) {
      if (show.model === models[k].model) return;
      models[k].model.dispose();
      delete models[k];
    });
  }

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

  function curtain(fn) {
    var c = $('curtain');
    c.classList.add('down');
    setTimeout(function () { fn(); c.classList.remove('down'); }, 190);
  }

  // director-level choice of stream and model; called on events and a few times per second
  function tick(force) {
    var t = now();
    var list = live.order.map(function (id) {
      var s = live.streams[id];
      return { id: id, attempt: s.attempt, running: s.status === 'running', finished: s.status !== 'running' };
    });
    // protect a reveal (and the first seconds of its hold) and an edit's ease from stream switches
    var holdFor = camDir.shot ? t - camDir.shot.t0 : 0;
    var busy = camDir.mode === 'reveal' || (camDir.mode === 'reveal-hold' && holdFor < 8);
    var editBusy = camDir.mode === 'edit' && t - (show.editAt || 0) < 12;
    var id = selector.tick(t, list, busy, editBusy);
    if (id !== show.streamId) {
      var prev = show.streamId;
      show.streamId = id;
      show.attempt = null;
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
      if (m.owner === 'home' && !s) camDir.mode = 'idle';
      evict();
    }
    if (!show.model) return;
    if (s && show.attempt !== s.attempt) {
      // a new attempt on air (or a switch to this stream): direct it from its state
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
    if (!s && show.model.owner === 'home' && camDir.mode !== 'idle' && camDir.mode !== 'settled') camDir.mode = 'idle';
  }

  // ================================================================================================ tabs + overlay
  var tabsEl = $('tabs'), autoEl = $('auto');
  var tabEls = {};
  function renderTabs() {
    live.order.forEach(function (id) {
      var s = live.streams[id];
      var t = tabEls[id];
      if (!t) {
        t = tabEls[id] = el('div', 'tab');
        t.setAttribute('role', 'tab');
        t.tabIndex = 0;
        t.appendChild(el('span', 'glyph'));
        t.appendChild(el('span', 'label'));
        t.appendChild(el('span', 'att'));
        t.appendChild(el('span', 'count'));
        t.appendChild(el('span', 'rx'));
        var pick = function () { selector.hold(id, now()); autoEl.classList.remove('on'); tick(true); renderTabs(); };
        t.addEventListener('click', pick);
        t.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
        tabsEl.appendChild(t);
      }
      if (t._accent !== s.accent) { t._accent = s.accent; t.style.setProperty('--accent', s.accent); }
      var cls = 'tab ' + (s.status || 'running');
      if (id === show.streamId) cls += ' on';
      if (!selector.auto && id === selector.featured) cls += ' held';
      if (s.status === 'finished') {
        if (!isCurrent(s)) cls += ' pending';
        else if (s.snapshot.requirement_outcome && !/PASS|MET/.test(s.snapshot.requirement_outcome)) cls += ' unmet';
      }
      if (t.className.indexOf('hit') >= 0) cls += ' hit';
      if (t.className.indexOf('landed') >= 0) cls += ' landed';
      t.className = cls;
      t.setAttribute('aria-selected', id === show.streamId ? 'true' : 'false');
      t.children[1].textContent = s.label;
      t.children[2].textContent = s.attempt > 1 ? '#' + s.attempt : '';
      var count = t.children[3];
      if (s.paths > 0) {
        count.textContent = compact(s.paths);
        var u = el('small', null, 'paths');
        count.appendChild(u);
      } else count.textContent = '';
    });
    autoEl.classList.toggle('on', selector.auto);
  }
  autoEl.addEventListener('click', function () { selector.resume(); renderTabs(); tick(true); });

  // data flows: each background stream's records rise as packets straight into its own tab (a comet with a short
  // trail; a burst on a phase change, a larger one and a flare on a result); a soft shaft under each running background
  // tab carries its activity between packets. The tab on air drops its packets into the scene. 2D canvas only.
  var flowCv = $('flows'), fctx = flowCv.getContext('2d');
  var packets = [], flares = [];
  var flowDpr = Math.min(window.devicePixelRatio || 1, 1.5);
  function sizeFlows() {
    flowCv.width = Math.round(window.innerWidth * flowDpr);
    flowCv.height = Math.round(window.innerHeight * flowDpr);
  }
  sizeFlows();
  window.addEventListener('resize', sizeFlows);
  function tabBox(id) {
    var t = tabEls[id];
    if (!t) return null;
    var r = t.getBoundingClientRect();
    return { on: id === show.streamId, cx: r.left + r.width / 2, w: r.width, bottom: r.bottom - 1 };
  }
  function spawnPacket(id, kind, delay) {
    var big = kind === 'phase' || kind === 'result';
    packets.push({ id: id, t0: now() + (delay || 0), dur: (big ? 0.95 : 1.15) + Math.random() * 0.35, big: big,
      a: (Math.random() * 2 - 1) * (big ? 0.7 : 1), b: big ? 0.07 + Math.random() * 0.12 : 0.13 + Math.random() * 0.16,
      j: Math.random() * 2 - 1 });
    if (packets.length > 220) packets.shift();
  }
  var lastBurst = {};
  function burst(id, kind) {
    var t = now();
    // the closing phases arrive within a second: one full burst, then a few packets each
    var n = kind === 'result' ? 16 : (t - (lastBurst[id] || -9) < 1.2 ? 3 : 10);
    if (kind !== 'result') lastBurst[id] = t;
    for (var i = 0; i < n; i++) spawnPacket(id, kind, i * (kind === 'result' ? 0.035 : 0.05));
    if (kind === 'result') flares.push({ id: id, t0: now() + 0.9, big: true });
  }
  // a packet's path into its tab: rises from below, bends toward the tab and enters it from straight under
  function packetPoint(p, box, u, H) {
    var sx = box.cx + p.a * Math.max(120, box.w * 0.9), sy = H * (p.b + 0.08);
    var tx = box.cx + p.j * box.w * 0.18, ty = box.bottom;
    var c1x = sx, c1y = sy - (sy - ty) * 0.55, c2x = tx, c2y = ty + Math.min(60, (sy - ty) * 0.35);
    var v = 1 - u;
    return [v * v * v * sx + 3 * v * v * u * c1x + 3 * v * u * u * c2x + u * u * u * tx,
      v * v * v * sy + 3 * v * v * u * c1y + 3 * v * u * u * c2y + u * u * u * ty];
  }
  function drawFlows(t) {
    var W = flowCv.width, H = flowCv.height, h = window.innerHeight;
    fctx.setTransform(1, 0, 0, 1, 0, 0);
    fctx.clearRect(0, 0, W, H);
    fctx.setTransform(flowDpr, 0, 0, flowDpr, 0, 0);
    fctx.globalCompositeOperation = 'lighter';
    var boxes = {};
    live.order.forEach(function (id) { boxes[id] = tabBox(id); });
    // shafts under the running background tabs
    live.order.forEach(function (id) {
      var s = live.streams[id], box = boxes[id];
      if (!box || box.on || s.status !== 'running') return;
      var act = clamp(recentRate(s, t) / 2, 0, 1);
      var len = 46 + 80 * act, half = box.w * 0.16;
      var g = fctx.createLinearGradient(0, box.bottom, 0, box.bottom + len);
      g.addColorStop(0, hexA(s.accent, 0.07 + 0.12 * act));
      g.addColorStop(1, hexA(s.accent, 0));
      fctx.fillStyle = g;
      fctx.beginPath();
      fctx.moveTo(box.cx - half, box.bottom); fctx.lineTo(box.cx + half, box.bottom);
      fctx.lineTo(box.cx + half * 0.25, box.bottom + len); fctx.lineTo(box.cx - half * 0.25, box.bottom + len);
      fctx.fill();
    });
    packets = packets.filter(function (p) {
      var s = live.streams[p.id], box = boxes[p.id];
      if (!s || !box) return false;
      var u = (t - p.t0) / p.dur;
      if (u < 0) return true;
      if (u >= 1) { hitTab(p.id, p.big, t); return false; }
      if (box.on) return true;   // the stream on air shows its records in the scene itself
      var e = 0.25 * u + 0.75 * u * u;                 // accelerates into the tab
      var fade = clamp(u / 0.18, 0, 1);
      var trail = p.big ? 0.22 : 0.16, N = 8;
      var head = packetPoint(p, box, e, h), tail = packetPoint(p, box, Math.max(0, e - trail), h);
      var gr = fctx.createLinearGradient(tail[0], tail[1], head[0], head[1]);
      gr.addColorStop(0, hexA(s.accent, 0));
      gr.addColorStop(1, hexA(s.accent, (p.big ? 1 : 0.85) * fade));
      fctx.strokeStyle = gr;
      fctx.lineWidth = p.big ? 2.6 : 1.9;
      fctx.lineCap = 'round';
      fctx.beginPath();
      for (var k = 0; k <= N; k++) {
        var q = packetPoint(p, box, Math.max(0, e - trail) + trail * k / N, h);
        if (k) fctx.lineTo(q[0], q[1]); else fctx.moveTo(q[0], q[1]);
      }
      fctx.stroke();
      fctx.fillStyle = hexA(s.accent, 0.28 * fade);
      fctx.beginPath(); fctx.arc(head[0], head[1], p.big ? 6 : 4.2, 0, Math.PI * 2); fctx.fill();
      fctx.fillStyle = hexA('#ffffff', 0.95 * fade);
      fctx.beginPath(); fctx.arc(head[0], head[1], p.big ? 2.1 : 1.5, 0, Math.PI * 2); fctx.fill();
      return true;
    });
    // flares where a burst lands: a bright arc that opens under the tab
    flares = flares.filter(function (f) {
      var s = live.streams[f.id], box = boxes[f.id];
      if (!s || !box) return false;
      var u = (t - f.t0) / 0.9;
      if (u < 0) return true;
      if (u >= 1) return false;
      var rx = box.w * (0.25 + 0.55 * u), ry = 8 + 22 * u;
      fctx.strokeStyle = hexA(s.accent, 0.9 * (1 - u));
      fctx.lineWidth = 2.2 * (1 - u) + 0.6;
      fctx.beginPath(); fctx.ellipse(box.cx, box.bottom, rx, ry, 0, 0, Math.PI); fctx.stroke();
      var g = fctx.createRadialGradient(box.cx, box.bottom, 0, box.cx, box.bottom, rx);
      g.addColorStop(0, hexA(s.accent, 0.35 * (1 - u))); g.addColorStop(1, hexA(s.accent, 0));
      fctx.fillStyle = g;
      fctx.beginPath(); fctx.ellipse(box.cx, box.bottom, rx, ry * 1.6, 0, 0, Math.PI); fctx.fill();
      return true;
    });
  }
  function hexA(hex, a) {
    var n = parseInt(hex.slice(1), 16);
    return 'rgba(' + (n >> 16 & 255) + ',' + (n >> 8 & 255) + ',' + (n & 255) + ',' + a.toFixed(3) + ')';
  }
  function hitTab(id, big, at) {
    var t = tabEls[id];
    if (!t) return;
    if (!big && at - (t._hitAt || 0) < 0.15) return;
    t._hitAt = at;
    if (big && at - (t._flareAt || 0) > 0.6) { t._flareAt = at; flares.push({ id: id, t0: at, big: false }); }
    t.classList.remove('hit');
    void t.offsetWidth;
    t.classList.add('hit');
    clearTimeout(t._hit);
    t._hit = setTimeout(function () { t.classList.remove('hit'); }, 260);
    if (big) {
      t.classList.remove('landed'); void t.offsetWidth; t.classList.add('landed');
      clearTimeout(t._land);
      t._land = setTimeout(function () { t.classList.remove('landed'); }, 1700);
    }
  }
  function recentRate(s, t) {
    var n = 0;
    for (var i = s.recTimes.length - 1; i >= 0 && t - s.recTimes[i] < 2.5; i--) n++;
    return n / 2.5;
  }

  // ================================================================================================ edges: tag + card
  var tagEl = $('tag'), tagK = $('tag-k'), tagV = $('tag-v'), tagN = $('tag-n'), beatEl = $('beat');
  var cardEl = $('card');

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

  function updateTag(t) {
    var s = featured();
    if (!s) { tagEl.classList.remove('show'); return; }
    tagEl.style.setProperty('--accent', s.accent);
    var k = s.label + (s.attempt > 1 ? '  ·  #' + s.attempt : '');
    var v = '', n = '', edit = false;
    var before = show.prevModelFor[s.id + '#' + (s.attempt - 1)] || (models[live.home && modelKey(null, live.home)] || {}).model;
    if (s.changes && (camDir.mode === 'edit' || (s.status === 'running' && t - (s.attemptSeenAt || 0) < 14))) {
      v = editText(s.changes, before); edit = !!v;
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
    var bars = beatEl.children, act = show.activity;
    for (var i = 0; i < bars.length; i++) {
      var h = s.status === 'running' ? 3 + act * 10 * (0.5 + 0.5 * Math.abs(Math.sin(t * (5 + i * 1.7) + i))) : 3;
      bars[i].style.height = h.toFixed(1) + 'px';
    }
  }

  function updateCard(t) {
    var s = featured();
    var vis = resultVisible() && camDir.revealHead !== null && camDir.revealHead >= 1;
    var mode = vis ? (camDir.mode === 'settled' && t - (show.settledAt || t) > 8 ? 'compact' : 'full') : '';
    if (camDir.mode !== 'settled') show.settledAt = null; else if (!show.settledAt) show.settledAt = t;
    var key = mode + '|' + (s ? s.id + '#' + s.attempt + '|' + (s.snapshot && s.snapshot.snapshot_id) : '');
    if (key === show.cardMode) return;
    show.cardMode = key;
    if (!mode) { cardEl.classList.remove('show'); return; }
    cardEl.innerHTML = '';
    cardEl.style.setProperty('--accent', s.accent);
    var snap = s.snapshot, targets = snap.targets || [];
    var met = targets.filter(function (x) { return x.assessment === 'MET'; }).length;
    var head = el('div', 'head');
    head.appendChild(el('span', null, s.label + (s.attempt > 1 ? ' · #' + s.attempt : '')));
    var verdict = targets.length ? met + '/' + targets.length + ' met' : (snap.execution_outcome ? words(snap.execution_outcome).toLowerCase() : '');
    head.appendChild(el('span', 'verdict' + (targets.length && met < targets.length ? ' unmet' : ''), verdict));
    cardEl.appendChild(head);
    var rows = el('div', 'rows');
    targets.forEach(function (x) {
      rows.appendChild(el('span', 'id', words(x.id)));
      var f = fmtValue(x.value, x.unit);
      var val = el('span', 'val', f.v);
      val.appendChild(el('small', null, f.u + (x.bounds && typeof x.bounds.maximum === 'number' ? '  ≤ ' + fmtValue(x.bounds.maximum, x.unit).v : '')));
      rows.appendChild(val);
      var cls = x.assessment === 'MET' ? 'chip' : x.assessment === 'UNMET' ? 'chip unmet' : 'chip other';
      rows.appendChild(el('span', cls, x.assessment || '—'));
    });
    cardEl.appendChild(rows);
    var spots = show.model && show.model.spots;
    if (spots && spots.length) cardEl.appendChild(spotPlots(spots));
    cardEl.classList.toggle('compact', mode === 'compact');
    cardEl.classList.add('show');
  }

  // measured spot plots: each field's ray end points on the image plane around their centroid, one common scale
  function spotPlots(spots) {
    var wrap = el('div', 'plots');
    var ax = show.model.frame.side, ay = show.model.frame.lift;
    var spread = 0;
    var rel = spots.map(function (sp) {
      var c = new T.Vector3();
      sp.points.forEach(function (p) { c.add(p); });
      c.multiplyScalar(1 / sp.points.length);
      return sp.points.map(function (p) {
        var d = p.clone().sub(c), x = d.dot(ax), y = d.dot(ay);
        spread = Math.max(spread, Math.abs(x), Math.abs(y));
        return [x, y];
      });
    });
    var nice = [0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5];
    var half = nice.filter(function (v) { return v >= spread * 1.25; })[0] || spread * 1.25 || 0.001;
    spots.slice(0, 4).forEach(function (sp, i) {
      var cv = el('canvas');
      var px = 64 * Math.min(window.devicePixelRatio || 1, 2);
      cv.width = px; cv.height = px;
      var g = cv.getContext('2d');
      var k = px / 2 / half * 0.82;
      g.strokeStyle = 'rgba(150,200,235,0.14)'; g.lineWidth = 1;
      g.beginPath(); g.arc(px / 2, px / 2, half * k, 0, Math.PI * 2); g.stroke();
      g.beginPath(); g.moveTo(px / 2, 6); g.lineTo(px / 2, px - 6); g.moveTo(6, px / 2); g.lineTo(px - 6, px / 2); g.stroke();
      var col = sp.rgb.map(function (c) { return Math.round(clamp(c * 0.85 + 0.12, 0, 1) * 255); });
      g.fillStyle = 'rgba(' + col.join(',') + ',0.95)';
      g.shadowColor = 'rgba(' + col.join(',') + ',0.9)'; g.shadowBlur = 4 * px / 64;
      rel[i].forEach(function (p) {
        g.beginPath(); g.arc(px / 2 + p[0] * k, px / 2 - p[1] * k, 1.6 * px / 64, 0, Math.PI * 2); g.fill();
      });
      wrap.appendChild(cv);
    });
    var sc = fmtValue(half, 'mm');
    wrap.appendChild(el('span', 'scale', '○ ' + sc.v + ' ' + sc.u));
    return wrap;
  }

  // ================================================================================================ events -> show
  live.listeners.push(function (kind, data) {
    var t = now();
    if (kind === 'tabs') { renderTabs(); return; }
    if (kind === 'conn') { $('onair').classList.toggle('lost', !live.connected); return; }
    if (kind === 'start') {
      // keep the model this stream showed in its previous attempt for edit deltas
      if (show.model && show.model.owner === data.id) show.prevModelFor[data.id + '#' + (data.attempt - 1)] = show.model;
      selector.event('start', data.id, t, data.attempt);
      tick(true);
      return;
    }
    if (kind === 'progress') {
      var s = data.s;
      if (s.id === show.streamId) {
        stage.addPulse();
        if (show.model) show.model.spawnComets(data.phaseChanged ? 8 : 2 + Math.round(show.activity * 2));
        camDir.onBeat();
        if (data.phaseChanged) show.sweepAt = t;
      }
      if (data.phaseChanged) burst(s.id, 'phase');
      else { spawnPacket(s.id, 'rec'); if (Math.random() < 0.5) spawnPacket(s.id, 'rec', 0.12); }
      return;
    }
    if (kind === 'result') {
      selector.event('result', data.id, t, data.attempt);
      burst(data.id, 'result');
      tick(true);
      return;
    }
    if (kind === 'end' || kind === 'snapshot' || kind === 'home' || kind === 'resync') tick(true);
  });

  // ================================================================================================ frame loop
  var last = now(), frameTimes = [], qualityAt = 0, raf = 0, ticker = 0;
  var fixedQuality = /[?&]quality=fixed/.test(location.search);
  function frame() {
    raf = 0;
    if (document.hidden) return;
    raf = requestAnimationFrame(frame);
    var t = now(), dt = Math.min(t - last, 0.1);
    frameTimes.push(t - last);
    last = t;
    if (t - ticker > 0.5) { ticker = t; tick(false); }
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
    drawFlows(t);
    updateTag(t);
    updateCard(t);
    adapt(t);
  }
  // adaptive quality: drop the pixel ratio when frames are slow, recover when fast
  function adapt(t) {
    if (frameTimes.length < 60) return;
    var avg = frameTimes.reduce(function (a, b) { return a + b; }, 0) / frameTimes.length;
    frameTimes = [];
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
    } else if (e.key === 'f' || e.key === 'F') {
      if (document.fullscreenElement) document.exitFullscreen();
      else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(function () {});
    }
  });

  window.__live = { live: live, show: show, director: camDir, selector: selector, stage: stage };
  connect();
  raf = requestAnimationFrame(frame);
})();
