/* Live broadcast: the operations panels drawn over the 3D stage. Left: the seats (who works), each with its runs and
   a brief unfurl of every action. Right: results (the featured stream's spot plots large, its earlier attempts as a
   trail, other streams' latest results compact). Bottom: the instrument deck: recent commands (seat, verb, target),
   one activity lane per seat (Engine progress records over recent time, with its commands and results marked), the
   interaction rate with its recent history, and the numbers. Commands (a seat dispatching a run or an edit) are counted
   apart from Engine progress records. Every item names its own stream and attempt.
   The rate counts events: every live interaction observed on the channel counts one, by its seat: a dispatch (a run
   or an edit starting), an Engine progress record, and a run's end (a result handed back, a failure or a stop; the
   result's snapshot is that end's payload, not another event). The big number is events per second over the last
   EV_WIN seconds; the bars are events per second in each RATE_BIN; commands keep their own count and marks.
   Exposes window.LivePanels. */
(function () {
  'use strict';

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function rgbOf(hex) { var n = parseInt(String(hex).slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
  function rgba(rgb, a) { return 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + clamp(a, 0, 1).toFixed(3) + ')'; }
  var NICE = [0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10];
  var TRACE_S = 120;          // the activity lanes' window (s)
  var RATE_BIN = 10, RATE_N = 30; // the rate history: 10 s bins over five minutes
  var EV_WIN = 10;            // the rate now: events per second over the last 10 s
  var LOG_MAX = 28;           // command rows kept (the deck shows what fits)
  var RECENT_FINISHED_S = 50; // a finished run stays as a row on its seat this long

  // the met fraction of a result's targets
  function score(targets) {
    targets = targets || [];
    var met = 0, judged = 0;
    targets.forEach(function (x) {
      if (x.assessment === 'MET') { met++; judged++; } else if (x.assessment === 'UNMET') judged++;
    });
    return { met: met, total: targets.length, judged: judged, all: targets.length > 0 && met === targets.length };
  }
  function shortProject(name) {
    name = String(name || '');
    if (name.length <= 12) return name;
    var w = name.split(/\s+/)[0];
    return w.length <= 14 ? w : name.slice(0, 13) + '…';
  }
  function fieldLabel(deg) {
    if (typeof deg !== 'number') return '';
    var a = Math.abs(deg);
    return (a < 10 && a !== Math.round(a) ? a.toFixed(1) : String(Math.round(a * 10) / 10)) + '°';
  }

  // ------------------------------------------------------------------------------------------------ spot plots
  // a field's real ray landing points (mm, about the field centroid), every wavelength overlaid in its colour, around
  // a scale ring of radius `half` (mm)
  function drawSpot(cv, field, half, U, opt) {
    opt = opt || {};
    var g = cv.getContext('2d'), px = cv.width, c = px / 2;
    var k = (px * 0.40) / half;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, px, px);
    var s = px / 64;
    g.globalCompositeOperation = 'source-over';
    g.strokeStyle = 'rgba(150, 200, 235, ' + (opt.dim ? 0.08 : 0.13) + ')';
    g.lineWidth = Math.max(1, s * 0.75);
    g.beginPath(); g.arc(c, c, half * k, 0, Math.PI * 2); g.stroke();
    g.beginPath();
    g.moveTo(c, c - half * k * 1.18); g.lineTo(c, c - half * k * 0.82); g.moveTo(c, c + half * k * 0.82); g.lineTo(c, c + half * k * 1.18);
    g.moveTo(c - half * k * 1.18, c); g.lineTo(c - half * k * 0.82, c); g.moveTo(c + half * k * 0.82, c); g.lineTo(c + half * k * 1.18, c);
    g.stroke();
    if (!field) return;
    if (typeof field.rms_mm === 'number' && field.rms_mm > 0 && !opt.tiny) {
      g.setLineDash([s * 1.5, s * 2.5]);
      g.strokeStyle = 'rgba(220, 235, 250, ' + (opt.dim ? 0.1 : 0.2) + ')';
      g.beginPath(); g.arc(c, c, Math.min(field.rms_mm * k, px * 0.48), 0, Math.PI * 2); g.stroke();
      g.setLineDash([]);
    }
    // 'screen' keeps overlapping wavelengths coloured where 'lighter' would burn them to white
    g.globalCompositeOperation = 'screen';
    var reveal = opt.reveal === undefined ? 1 : opt.reveal;
    var r = (opt.tiny ? 1.1 : 0.85) * s * (opt.dot || 1);
    (field.rays || []).forEach(function (ray) {
      var rgb = U.wavelengthRGB(ray.wavelength_nm) || [0.8, 0.85, 0.9];
      var col = rgb.map(function (v) { return Math.round(clamp(v * 0.82 + 0.16, 0, 1) * 255); });
      var pts = ray.points || [];
      var n = Math.ceil(pts.length * reveal);
      g.fillStyle = rgba(col, (opt.dim ? 0.4 : 0.6));
      if (!opt.tiny && !opt.dim) { g.shadowColor = rgba(col, 0.7); g.shadowBlur = 1.2 * s; }
      for (var i = 0; i < n; i++) {
        var p = pts[i];
        var x = c + p[0] * k, y = c - p[1] * k;
        if (x < -4 || y < -4 || x > px + 4 || y > px + 4) continue;
        g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill();
      }
      g.shadowBlur = 0;
    });
    g.globalCompositeOperation = 'source-over';
  }
  // one scale for a set of fields: the smallest nice half-width that holds every point
  function scaleOf(fields) {
    var spread = 0;
    (fields || []).forEach(function (f) {
      (f.rays || []).forEach(function (r) {
        (r.points || []).forEach(function (p) { spread = Math.max(spread, Math.abs(p[0]), Math.abs(p[1])); });
      });
    });
    if (!spread) return 0.001;
    return NICE.filter(function (v) { return v >= spread * 1.05; })[0] || spread * 1.1;
  }
  function spotCanvas(size, cls) {
    var cv = el('canvas', cls);
    var px = Math.round(size * Math.min(window.devicePixelRatio || 1, 2));
    cv.width = px; cv.height = px;
    cv.style.width = size + 'px'; cv.style.height = size + 'px';
    return cv;
  }

  // ------------------------------------------------------------------------------------------------ Panels
  function Panels(ctx) {
    this.ctx = ctx;           // {live, seats(), isCurrent(s), featuredId(), U: helpers}
    this.U = ctx.U;
    this.seatsEl = document.getElementById('seats');
    this.resultsEl = document.getElementById('results');
    this.statusEl = document.getElementById('status');
    this.traceCv = document.getElementById('trace');
    this.numsEl = document.getElementById('nums');
    this.logEl = document.getElementById('cmdlog');
    this.logIn = document.getElementById('cmdlog-in');
    this.logN = document.getElementById('log-n');
    this.rateCv = document.getElementById('rate');
    this.rateV = document.getElementById('rate-v');
    this.rateB = this.rateV.querySelector('b');
    this.rateN = document.getElementById('rate-n');
    this.logQ = [];           // command rows waiting for their beat
    this.logAt = 0;           // when the last row stepped in
    this.logStep = 0;
    this.cmds = [];           // {t, seat}: commands (dispatches) only, never Engine progress
    this.cmdTotal = 0;
    this.evT = [];            // times of the events of the last EV_WIN s (dispatches, progress records, ends)
    this.evBins = Object.create(null);   // RATE_BIN index -> {seat key -> {seat, n}}: events per bin
    this.evTotal = 0;
    this.evShown = 0;         // the rate the number shows (eases toward the measured one)
    this.seatHit = Object.create(null);  // seat key -> time of its latest progress record
    this.logged = Object.create(null);   // stream id -> the latest attempt whose command is in the list
    this.seatEls = Object.create(null);        // seat key -> {root, act, runs, rows: {stream id -> row}}
    this.bins = Object.create(null);           // second -> {seat key -> records}
    this.ticks = [];          // {t, seat, kind: 'dispatch'|'result', all}
    this.feat = { key: '', el: null, spots: [], animT0: 0, half: 1 };
    this.recentKey = '';
    this.numsKey = '';
    this.slotH = 0;
    this.lastSlow = 0;
    this.rect = {};
    this.rc = new Map();
    this.buildResults();
    this.buildNums();
  }

  Panels.prototype.buildResults = function () {
    var r = this.resultsEl;
    r.innerHTML = '';
    this.featEl = el('section', 'feat');
    this.recentEl = el('section', 'recent');
    r.appendChild(el('i', 'edge'));
    r.appendChild(this.featEl);
    r.appendChild(this.recentEl);
  };
  Panels.prototype.buildNums = function () {
    var n = this.numsEl;
    n.innerHTML = '';
    var self = this;
    this.num = {};
    [['run', 'running'], ['done', 'runs done'], ['met', 'targets met']].forEach(function (d) {
      var b = el('div', 'num n-' + d[0]);
      var v = el('b', null, '0');
      b.appendChild(v);
      b.appendChild(el('span', null, d[1]));
      n.appendChild(b);
      self.num[d[0]] = v;
    });
  };

  // ---------------------------------------------------------------- seats
  Panels.prototype.seatBox = function (seat) {
    var S = this.seatEls[seat.key];
    if (S) return S;
    var root = el('div', 'seat');
    root.style.setProperty('--seat', seat.color);
    var head = el('div', 'seat-head');
    head.appendChild(el('i', 'seat-dot'));
    var name = el('span', 'seat-name', seat.name);
    name.title = seat.name;
    head.appendChild(name);
    // the action unfurls on the seat's own line, right of its name
    var act = el('div', 'seat-act');
    var av = el('span', 'v'), at = el('span', 't');
    act.appendChild(av); act.appendChild(at);
    head.appendChild(act);
    var n = el('span', 'seat-n');
    head.appendChild(n);
    root.appendChild(head);
    var runs = el('div', 'runs');
    root.appendChild(runs);
    var port = el('i', 'port');
    root.appendChild(port);
    this.seatsEl.appendChild(root);
    S = this.seatEls[seat.key] = { seat: seat, root: root, head: head, n: n, act: act, av: av, at: at, runs: runs, rows: Object.create(null), port: port,
      queue: [], showing: null, order: [] };
    this.place();
    return S;
  };
  // seats keep their slots: a fixed slot height from the column height and the number of seats (min 3)
  Panels.prototype.place = function () {
    var keys = this.ctx.seats().map(function (s) { return s.key; });
    var h = this.seatsEl.clientHeight || 600;
    var slot = clamp(h / Math.max(keys.length, 3), 64, 172);
    this.slotH = slot;
    var self = this;
    keys.forEach(function (k, i) {
      var S = self.seatEls[k];
      if (!S) return;
      // the last seat may use the rest of the column (one agent with many runs)
      var room = i === keys.length - 1 ? Math.max(slot, h - i * slot) : slot;
      S.root.style.top = Math.round(i * slot) + 'px';
      S.root.style.height = Math.round(room - 12) + 'px';
      var row = S.runs.firstChild, rowH = row ? row.offsetHeight + 2 : 21;
      var used = S.runs.offsetTop || 50;
      S.maxRows = Math.max(1, Math.floor((room - 12 - used - 12) / Math.max(rowH, 8)));
    });
  };

  // an action of a seat unfurls briefly: verb + target, a pulse, then it recedes
  Panels.prototype.action = function (s, verb, target, kind) {
    this.logAction(s, verb, target, kind);
    var S = this.seatBox(s.seat);
    S.queue.push({ verb: verb, target: target, kind: kind || verb, sid: s.id });
    if (S.queue.length > 3) S.queue.splice(0, S.queue.length - 3);
  };
  Panels.prototype.runActions = function (S, t) {
    if (S.showing && t - S.showing.t0 > S.showing.dur) {
      S.act.classList.remove('show');
      S.head.classList.remove('acting');
      S.showing = null;
      S.gapUntil = t + 0.45;
    }
    if (!S.showing && S.queue.length && t >= (S.gapUntil || 0)) {
      var a = S.queue.shift();
      S.showing = { t0: t, dur: S.queue.length ? 2.2 : 3.4 };
      S.av.textContent = a.verb;
      S.at.textContent = a.target;
      S.act.className = 'seat-act ' + a.kind;
      void S.act.offsetWidth;
      S.act.classList.add('show');
      S.head.classList.add('acting');
      S.root.classList.remove('pulse'); void S.root.offsetWidth; S.root.classList.add('pulse');
    }
  };

  // the runs a seat shows: running ones, then the ones that finished in the last minute
  Panels.prototype.seatRuns = function (seat, t) {
    var live = this.ctx.live;
    var mine = live.order.map(function (id) { return live.streams[id]; }).filter(function (s) { return s.seat === seat; });
    var out = mine.filter(function (s) {
      if (s.status === 'running') return true;
      return s.endedAt && t - s.endedAt < RECENT_FINISHED_S;
    });
    // an idle seat keeps its latest run (dim)
    if (!out.length && mine.length) {
      out = [mine.slice().sort(function (a, b) { return (b.endedAt || 0) - (a.endedAt || 0); })[0]];
    }
    return out.sort(function (a, b) {
      var ra = a.status === 'running' ? 0 : 1, rb = b.status === 'running' ? 0 : 1;
      return ra - rb || (a.attemptSeenAt || 0) - (b.attemptSeenAt || 0);
    });
  };

  Panels.prototype.renderSeat = function (S, t, featuredId) {
    var self = this, U = this.U;
    var runs = this.seatRuns(S.seat, t);
    var running = runs.filter(function (s) { return s.status === 'running'; }).length;
    var nTxt = running ? String(running) : '';
    if (S.n.textContent !== nTxt) S.n.textContent = nTxt;
    S.root.classList.toggle('busy', running > 0);
    var shown = runs.slice(0, S.maxRows || 3);
    var ids = shown.map(function (s) { return s.id; });
    // rows: keyed by stream id; a row belongs to one stream and shows only that stream's attempt
    Object.keys(S.rows).forEach(function (id) {
      if (ids.indexOf(id) < 0) { S.rows[id].root.remove(); delete S.rows[id]; }
    });
    shown.forEach(function (s, i) {
      var R = S.rows[s.id];
      if (!R) {
        R = S.rows[s.id] = { root: el('div', 'run'), pip: el('i', 'pip'), p: el('span', 'rp'), l: el('span', 'rl'),
          a: el('span', 'ra'), st: el('span', 'rs'), key: '' };
        R.root.appendChild(R.pip); R.root.appendChild(R.p); R.root.appendChild(R.l); R.root.appendChild(R.a); R.root.appendChild(R.st);
      }
      if (S.runs.children[i] !== R.root) S.runs.insertBefore(R.root, S.runs.children[i] || null);
      // the score reaches the seat with its result (after it landed in the results column)
      var cur = self.ctx.isCurrent(s) && s.landed === s.attempt;
      var sc = cur ? score(s.snapshot.targets) : null;
      var st = s.status === 'running' ? '' : s.status === 'finished' ? (sc ? (sc.total ? sc.met + '/' + sc.total : '✓') : '') : s.status === 'failed' ? '✕' : '–';
      var key = shortProject(s.projectName) + '|' + s.label + '|' + s.attempt + '|' + st + '|' + s.status + '|' + (sc && sc.all);
      if (key !== R.key) {
        R.key = key;
        R.p.textContent = shortProject(s.projectName);
        R.l.textContent = s.label;
        R.a.textContent = s.attempt > 1 ? '#' + s.attempt : '';
        R.st.textContent = st;
        R.root.className = 'run ' + s.status + (sc && !sc.all ? ' unmet' : '');
      }
      R.root.classList.toggle('air', s.id === featuredId);
      // the pip flashes with every record of this run
      var since = t - (s.hitAt || -9);
      var glow = s.status === 'running' ? clamp(1 - since / 0.5, 0, 1) : 0;
      if (Math.abs((R.glow || 0) - glow) > 0.02) {
        R.glow = glow;
        R.pip.style.opacity = (0.45 + 0.55 * glow).toFixed(2);
        R.pip.style.transform = 'scale(' + (1 + 0.6 * glow).toFixed(2) + ')';
      }
    });
    if (this.slowFrame) {
      var portH = S.runs.offsetTop + S.runs.offsetHeight;
      if (portH !== S.portH) { S.portH = portH; S.port.style.height = portH + 'px'; }
    }
    var more = runs.length - shown.length;
    S.root.classList.toggle('more', more > 0);
    S.root.setAttribute('data-more', more > 0 ? '+' + more : '');
    this.runActions(S, t);
  };

  // ---------------------------------------------------------------- results
  // what the featured card shows: this stream's landed current result, else its latest earlier attempt, else waiting
  Panels.prototype.featState = function (s) {
    if (!s) return { mode: 'none' };
    if (this.ctx.isCurrent(s) && s.landed === s.attempt) {
      return { mode: 'result', attempt: s.attempt, targets: s.snapshot.targets, spots: s.snapshot.spots || [],
        sid: s.snapshot.snapshot_id };
    }
    var h = (s.history || []).filter(function (x) { return x.attempt < s.attempt; });
    if (h.length) {
      var last = h[h.length - 1];
      return { mode: 'prior', attempt: last.attempt, targets: last.targets, spots: last.spots || [], sid: 'h' + last.attempt };
    }
    return { mode: 'wait' };
  };

  Panels.prototype.renderFeat = function (s, t) {
    var U = this.U, self = this;
    var st = this.featState(s);
    // the trail: earlier attempts, except the one shown large
    var hist = s ? (s.history || []).filter(function (x) { return x.attempt < s.attempt && !(st.mode === 'prior' && x.attempt === st.attempt); }) : [];
    var w = Math.round(this.box(this.resultsEl).width);
    var narrow = w < 200;
    var key = (s ? s.id + '#' + s.attempt + '|' + s.status + '|' + (s.phase || '') : '') + '|' + st.mode + '|' + (st.sid || '') + '|' +
      (st.spots ? st.spots.length : 0) + '|' + hist.length + '|' + w;
    if (key === this.feat.key) return;
    var wasMode = this.feat.mode, wasSid = this.feat.sid;
    this.feat.key = key; this.feat.mode = st.mode; this.feat.sid = st.sid;
    var f = this.featEl;
    f.innerHTML = '';
    if (!s) { f.className = 'feat empty'; return; }
    f.className = 'feat ' + st.mode;
    f.style.setProperty('--seat', s.seat.color);
    var who = el('div', 'f-who');
    who.appendChild(el('i', 'seat-dot'));
    who.appendChild(el('span', 'f-seat', s.seat.name));
    who.appendChild(el('span', 'f-proj', s.projectName));
    f.appendChild(who);
    var title = el('div', 'f-title');
    title.appendChild(el('span', 'f-label', s.label));
    // an earlier attempt's result is titled with its own number (and the one now running)
    title.appendChild(el('span', 'f-att', st.mode === 'prior'
      ? '#' + st.attempt + (s.attempt !== st.attempt && s.status === 'running' ? ' › #' + s.attempt : '') : '#' + s.attempt));
    f.appendChild(title);
    var sc = st.targets ? score(st.targets) : null;
    var row = el('div', 'f-score');
    if (st.mode === 'result' || st.mode === 'prior') {
      var big = el('b', sc.all ? 'met' : 'unmet', sc.total ? sc.met + '/' + sc.total : '✓');
      row.appendChild(big);
      row.appendChild(el('span', 'f-unit', 'met'));
    }
    if (s.status === 'running' && st.mode === 'wait') {
      // no result yet: the light paths this attempt has traced so far
      this.feat.paths = el('b', 'paths', s.paths ? s.paths.toLocaleString('en-US') : '0');
      row.appendChild(this.feat.paths);
      row.appendChild(el('span', 'f-unit', 'paths'));
    } else this.feat.paths = null;
    if (s.status === 'running' && st.mode !== 'result') {
      var ph = el('span', 'f-phase');
      ph.appendChild(el('i', 'beat'));
      ph.appendChild(el('span', null, s.phase ? U.words(s.phase) : 'start'));
      row.appendChild(ph);
    } else if (s.status === 'failed' || s.status === 'cancelled') {
      row.appendChild(el('span', 'f-phase bad', s.status));
    }
    f.appendChild(row);
    if (sc && sc.total) {
      var ticks = el('div', 'f-ticks');
      st.targets.forEach(function (x) {
        ticks.appendChild(el('i', x.assessment === 'MET' ? 'm' : x.assessment === 'UNMET' ? 'u' : 'o'));
      });
      f.appendChild(ticks);
    }
    // spot plots: fields side by side, one scale
    var fields = (st.spots || []).slice(0, 4);
    this.feat.spots = [];
    if (fields.length) {
      // each field on its own nice scale (a common one would shrink the sharp fields to a dot); the ring is labelled
      var gap = 6, inner = w - 28;
      var size = Math.floor(clamp((inner - gap * (fields.length - 1)) / fields.length, 38, narrow ? 60 : 104));
      var wrap = el('div', 'f-spots');
      fields.forEach(function (fd) {
        var cell = el('div', 'cell');
        var cv = spotCanvas(size);
        cell.appendChild(cv);
        var half = scaleOf([fd]);
        var lab = el('div', 'lab');
        lab.appendChild(el('span', null, fieldLabel(fd.field_deg)));
        if (typeof fd.rms_mm === 'number' && !narrow) {
          // an ideal lens focuses to rounding noise: below 1 nm reads as such, not as a string of zeros
          var v = U.fmtValue(fd.rms_mm, 'mm');
          lab.appendChild(el('span', 'rms', fd.rms_mm < 1e-6 ? '< 0.001 µm' : v.v + ' ' + v.u));
        }
        if (!narrow) {
          var sc = U.fmtValue(half, 'mm');
          lab.appendChild(el('span', 'ring', '○ ' + sc.v + ' ' + sc.u));
        }
        cell.appendChild(lab);
        wrap.appendChild(cell);
        self.feat.spots.push({ cv: cv, field: fd, half: half });
      });
      f.appendChild(wrap);
      // a landed result draws itself in; anything else appears at once
      var fresh = st.mode === 'result' && (wasMode !== 'result' || wasSid !== st.sid) && t - (s.landedAt || 0) < 3;
      this.feat.animT0 = fresh ? t : -9;
      this.feat.dim = st.mode === 'prior';
      this.drawFeatSpots(t);
    } else if (st.mode !== 'none') {
      var ph2 = el('div', 'f-spots ghost');
      for (var i = 0; i < 3; i++) ph2.appendChild(el('i', 'ring'));
      f.appendChild(ph2);
    }
    // earlier attempts of this stream: a trail of small first-field plots, oldest first
    if (hist.length && !narrow) {
      var trail = el('div', 'f-trail');
      hist.slice(-5).forEach(function (h) {
        var c = el('div', 'h' + (score(h.targets).all ? '' : ' unmet'));
        var cv = spotCanvas(30, 'thumb');
        var hs = (h.spots || []).slice(0, 1);
        drawSpot(cv, hs[0], scaleOf(hs), U, { tiny: true, dot: 1.4 });
        c.appendChild(cv);
        var hsc = score(h.targets);
        c.appendChild(el('span', null, '#' + h.attempt));
        c.appendChild(el('b', null, hsc.total ? hsc.met + '/' + hsc.total : ''));
        trail.appendChild(c);
      });
      f.appendChild(trail);
    }
    if (st.mode === 'result' && wasSid !== st.sid) {
      f.classList.remove('landed'); void f.offsetWidth; f.classList.add('landed');
    }
  };
  Panels.prototype.drawFeatSpots = function (t) {
    var F = this.feat, U = this.U;
    if (!F.spots.length) return;
    var u = clamp((t - F.animT0) / 1.1, 0, 1);
    if (F.drawnU === 1 && u === 1 && F.drawnKey === F.key) return;
    F.drawnU = u; F.drawnKey = F.key;
    F.spots.forEach(function (sp, i) {
      var ui = clamp(u * 1.3 - i * 0.1, 0, 1);
      drawSpot(sp.cv, sp.field, sp.half, U, { reveal: ui, dim: F.dim });
    });
  };

  // other streams' latest results, newest first; each row is its own stream's own attempt
  Panels.prototype.renderRecent = function (featuredId) {
    var live = this.ctx.live, self = this, U = this.U;
    var items = [];
    live.order.forEach(function (id) {
      if (id === featuredId) return;
      var s = live.streams[id];
      if (self.ctx.isCurrent(s) && s.landed === s.attempt) {
        items.push({ s: s, attempt: s.attempt, targets: s.snapshot.targets, spots: s.snapshot.spots || [], at: s.landedAt || 0, cur: true });
      } else {
        var h = (s.history || []).filter(function (x) { return x.attempt < s.attempt; });
        if (h.length) {
          var last = h[h.length - 1];
          items.push({ s: s, attempt: last.attempt, targets: last.targets, spots: last.spots || [], at: s.priorAt || 0, cur: false });
        }
      }
    });
    items.sort(function (a, b) { return b.at - a.at; });
    var hAvail = this.resultsEl.clientHeight - this.featEl.offsetHeight - 24;
    var max = Math.max(0, Math.floor(hAvail / 40));
    items = items.slice(0, max);
    var key = items.map(function (x) { return x.s.id + '#' + x.attempt + (x.cur ? 'c' : 'p') + (x.spots.length) + x.s.seat.color; }).join(',') + '|' + max;
    if (key === this.recentKey) return;
    this.recentKey = key;
    var r = this.recentEl;
    r.innerHTML = '';
    this.recentRows = Object.create(null);
    items.forEach(function (x) {
      var sc = score(x.targets);
      var row = el('div', 'rrow' + (sc.all ? '' : ' unmet') + (x.cur ? '' : ' prior'));
      row.style.setProperty('--seat', x.s.seat.color);
      row.appendChild(el('i', 'seat-dot'));
      var txt = el('div', 'rtxt');
      txt.appendChild(el('span', 'rp', x.s.projectName));
      var l2 = el('span', 'rl', x.s.label);
      txt.appendChild(l2);
      row.appendChild(txt);
      row.appendChild(el('span', 'ra', '#' + x.attempt));
      row.appendChild(el('b', null, sc.total ? sc.met + '/' + sc.total : '✓'));
      var cv = spotCanvas(28, 'thumb');
      var hs = x.spots.slice(0, 1);
      drawSpot(cv, hs[0], scaleOf(hs), U, { tiny: true, dot: 1.5 });
      row.appendChild(cv);
      r.appendChild(row);
      self.recentRows[x.s.id] = row;
    });
  };

  // ---------------------------------------------------------------- the deck
  Panels.prototype.record = function (s, t) {
    s.hitAt = t;
    this.seatHit[s.seat.key] = t;
    var sec = Math.floor(t);
    var b = this.bins[sec] || (this.bins[sec] = Object.create(null));
    b[s.seat.key] = (b[s.seat.key] || 0) + 1;
  };
  // an interaction observed live on the channel (see the counting convention at the top): it feeds the rate only
  Panels.prototype.event = function (s, kind, t) {
    if (!s || !s.seat) return;
    if (this.evT0 === undefined) this.evT0 = t;   // the page watches from its first event, drawn or not (a hidden tab)
    this.evT.push(t);
    if (this.evT.length > 6000) this.evT.splice(0, this.evT.length - 6000);
    var bi = Math.floor(t / RATE_BIN);
    var b = this.evBins[bi] || (this.evBins[bi] = Object.create(null));
    var e = b[s.seat.key] || (b[s.seat.key] = { seat: s.seat, n: 0 });
    e.n++;
    this.evTotal++;
  };
  // a dispatch is a command (counted and marked apart from the events); a result is marked on its seat's lane only
  Panels.prototype.tick = function (s, kind, t, all) {
    this.ticks.push({ t: t, seat: s.seat, kind: kind, all: all });
    if (this.ticks.length > 300) this.ticks.shift();
    if (kind === 'dispatch') this.command(s.seat, t, true);
  };
  Panels.prototype.command = function (seat, t, live) {
    this.cmds.push({ t: t, seat: seat });
    if (this.cmds.length > 400) this.cmds.shift();
    this.cmdTotal++;
    if (live) {
      this.rateStep = (this.rateStep || 0) + 1;
      this.rateV.className = 'rate-v ' + (this.rateStep % 2 ? 'hitA' : 'hitB');
    }
    this.rateAt = 0;
  };

  // ---- 01 commands: a row per seat action (run / edit dispatched, a result handed back, a failure)
  function clock(ms) {
    var d = new Date(ms);
    function p2(v) { return (v < 10 ? '0' : '') + v; }
    return p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds());
  }
  Panels.prototype.logAction = function (s, verb, target, kind) {
    var cmd = verb === 'run' || verb === 'edit';
    if (cmd && !(this.logged[s.id] >= s.attempt)) this.logged[s.id] = s.attempt;
    var row = {
      seat: s.seat, verb: verb, sid: s.id, attempt: s.attempt,
      cls: cmd ? verb : verb === 'result' ? 'result' + (kind === 'unmet' ? ' unmet' : '') : 'bad',
      // a run names its lens; an edit and a result say what, then whose
      x: verb === 'run' ? s.label : target,
      p: shortProject(s.projectName) + (verb === 'run' ? '' : ' ' + s.label),
      ms: Date.now()
    };
    this.logQ.push(row);
    if (this.logQ.length > LOG_MAX) this.logQ.splice(0, this.logQ.length - LOG_MAX);
  };
  Panels.prototype.logRow = function (r, fresh) {
    var n = el('div', 'lr ' + r.cls + (fresh ? ' new' : ' old'));
    n.style.setProperty('--seat', r.seat.color);
    n.appendChild(el('span', 'lt', clock(r.ms)));
    n.appendChild(el('span', 'ls', r.seat.name));
    n.appendChild(el('span', 'lv', r.verb));
    n.appendChild(el('span', 'lx', r.x));
    if (r.p) n.appendChild(el('span', 'lp', r.p));
    n.appendChild(el('span', 'la', r.attempt > 1 ? '#' + r.attempt : ''));
    return n;
  };
  // rows step in one at a time: a burst of commands keeps a beat instead of landing as one block
  Panels.prototype.runLog = function (t) {
    if (!this.logQ.length) return;
    // a long backlog (a hidden tab coming back): all but the last few go in at once, quietly
    if (this.logQ.length > 8) {
      var self = this, frag = document.createDocumentFragment();
      this.logQ.splice(0, this.logQ.length - 8).reverse().forEach(function (r) { frag.appendChild(self.logRow(r, false)); });
      if (this.logIn.firstChild) this.logIn.firstChild.classList.remove('top', 'new');
      this.logIn.insertBefore(frag, this.logIn.firstChild);
    }
    var gap = this.logQ.length > 6 ? 0.16 : this.logQ.length > 2 ? 0.26 : 0.38;
    if (t - this.logAt < gap) return;
    this.logAt = t;
    var r = this.logQ.shift();
    var box = this.logIn;
    var prev = box.firstChild;
    if (prev) prev.classList.remove('top', 'new');
    var n = this.logRow(r, true);
    n.classList.add('top');
    box.insertBefore(n, prev);
    while (box.children.length > LOG_MAX) box.removeChild(box.lastChild);
    this.logStep++;
    box.className = 'log-in ' + (this.logStep % 2 ? 'stepA' : 'stepB');
    this.logShown = (this.logShown || 0) + 1;
  };
  // rows for what was dispatched while the page was not connected (first load, or a reconnect): each stream's
  // current attempt at its start time, once. Every backfilled command counts in the total; the rate bars and lane
  // ticks only get the ones inside their window
  Panels.prototype.backfill = function (t) {
    var first = !this.backfilled;
    this.backfilled = true;
    var live = this.ctx.live, self = this, nowMs = Date.now();
    var rows = [];
    live.order.forEach(function (id) {
      var s = live.streams[id];
      if (!s || !s.attempt || !s.seat || self.logged[s.id] >= s.attempt) return;
      self.logged[s.id] = s.attempt;
      var ms = s.startedAt ? Date.parse(s.startedAt) : NaN;
      if (!isFinite(ms) || ms > nowMs) ms = nowMs;
      var edit = !!(s.changes && s.changes.ops && s.changes.ops.length);
      rows.push({ seat: s.seat, verb: edit ? 'edit' : 'run', sid: s.id, attempt: s.attempt, cls: edit ? 'edit' : 'run',
        x: edit && s.editFor === s.attempt && s.editTxt ? s.editTxt : s.label,
        p: shortProject(s.projectName) + (edit && s.editFor === s.attempt && s.editTxt ? ' ' + s.label : ''), ms: ms });
      var age = (nowMs - ms) / 1000;
      if (age < RATE_BIN * RATE_N) { self.command(s.seat, t - age, false); self.ticks.push({ t: t - age, seat: s.seat, kind: 'dispatch' }); }
      else self.cmdTotal++;
    });
    if (!rows.length) return;
    this.cmds.sort(function (a, b) { return a.t - b.t; });
    if (!first) {
      // after a reconnect the missed commands are newer than the list: they step in on the beat, oldest first
      rows.sort(function (a, b) { return a.ms - b.ms; });
      this.logQ.push.apply(this.logQ, rows);
      if (this.logQ.length > LOG_MAX) this.logQ.splice(0, this.logQ.length - LOG_MAX);
      return;
    }
    rows.sort(function (a, b) { return b.ms - a.ms; });
    var frag = document.createDocumentFragment();
    rows.slice(0, LOG_MAX).forEach(function (r) { frag.appendChild(self.logRow(r, false)); });
    this.logIn.appendChild(frag);
  };

  // ---- 02 activity: one lane per seat. The lane's band, its records per second over the last two minutes (a
  // shared square-root scale), a head at "now" that flares with each record, command ticks and result diamonds
  Panels.prototype.drawTrace = function (t) {
    var cv = this.traceCv, g = cv.getContext('2d');
    var tb = this.box(cv), w = Math.round(tb.width), h = Math.round(tb.height);
    if (!w || !h) return;
    var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    var seats = this.ctx.seats();
    var now = Math.floor(t), frac = t - now;
    var n = TRACE_S, self = this;
    var gut = w < 260 ? 38 : 54;                   // the lane's name and its rate now
    var x0 = gut, cw = w - gut - 6, dx = cw / n;
    var L = Math.max(seats.length, 1), gapY = L > 4 ? 3 : 5, lh = (h - gapY * (L - 1)) / L;
    var series = seats.map(function (seat) {
      var v = new Array(n + 2);
      for (var i = 0; i <= n + 1; i++) { var b = self.bins[now - n + i]; v[i] = b ? (b[seat.key] || 0) : 0; }
      var sm = v.map(function (x, i) { return (v[i - 1] || 0) * 0.25 + x * 0.5 + (v[i + 1] || 0) * 0.25; });
      var r = 0; for (var k2 = n - 4; k2 <= n; k2++) r += v[k2] || 0;   // the last five seconds
      return { seat: seat, v: sm, rate: r / (4 + frac) };
    });
    var top = 2;
    series.forEach(function (sr) { sr.v.forEach(function (x) { top = Math.max(top, x); }); });
    var sq = Math.sqrt(top);
    var font = lh < 22 ? 9 : 10;
    // the time grid: every 30 s
    g.fillStyle = 'rgba(150, 190, 220, 0.07)';
    for (var m = 30; m < n; m += 30) g.fillRect(Math.round(x0 + cw - m * dx), 0, 1, h);
    series.forEach(function (sr, li) {
      var rgb = rgbOf(sr.seat.color);
      var y0 = li * (lh + gapY), base = y0 + lh - 1.5, span = lh - (lh > 30 ? 8 : 4);
      // the band
      var band = g.createLinearGradient(x0, 0, x0 + cw, 0);
      band.addColorStop(0, rgba(rgb, 0.015)); band.addColorStop(1, rgba(rgb, 0.075));
      g.fillStyle = band; g.fillRect(x0, y0, cw, lh);
      g.fillStyle = rgba(rgb, 0.22); g.fillRect(x0, base, cw, 1);
      g.fillStyle = rgba(rgb, 0.9); g.fillRect(0, y0, 2, lh);
      // name and rate
      var since = t - (self.seatHit[sr.seat.key] || -99);
      var hot = clamp(1 - since / 0.8, 0, 1);
      g.font = '600 ' + font + 'px ' + 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
      g.textBaseline = 'top';
      g.fillStyle = rgba(rgb, 0.95);
      var nm = sr.seat.name.length > 7 ? sr.seat.name.slice(0, 6) + '…' : sr.seat.name;
      g.fillText(nm, 7, y0 + (lh > 30 ? 3 : 1));
      if (lh >= font * 2 + 4) {
        g.textBaseline = 'bottom';
        g.fillStyle = 'rgba(230, 240, 248, ' + (0.55 + 0.45 * hot).toFixed(2) + ')';
        g.font = '400 ' + (font + 2) + 'px ' + 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
        g.fillText(sr.rate >= 9.95 ? sr.rate.toFixed(0) : sr.rate.toFixed(1), 7, y0 + lh - 1);
      }
      // the trace (fills toward the lane's base), drawn additively so the ticks and the head glow over it
      g.save();
      g.beginPath(); g.rect(x0, y0, cw, lh); g.clip();
      g.globalCompositeOperation = 'lighter';
      g.beginPath();
      for (var i = 0; i <= n; i++) {
        var x = x0 + (i - frac) * dx, y = base - Math.sqrt(sr.v[i]) / sq * span;
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      }
      var headY = base - Math.sqrt(sr.v[n]) / sq * span;
      g.strokeStyle = rgba(rgb, 0.85); g.lineWidth = 1.2; g.stroke();
      g.lineTo(x0 + cw, base); g.lineTo(x0 - frac * dx, base); g.closePath();
      var gr = g.createLinearGradient(0, y0, 0, base);
      gr.addColorStop(0, rgba(rgb, 0.32)); gr.addColorStop(1, rgba(rgb, 0.03));
      g.fillStyle = gr; g.fill();
      // every second's records as a tick along the base (a barcode of the Engine's progress)
      var sk = sr.seat.key;
      for (var j = 0; j <= n; j++) {
        var bj = self.bins[now - n + j], c = bj ? (bj[sk] || 0) : 0;
        if (!c) continue;
        g.fillStyle = rgba(rgb, Math.min(0.25 + c * 0.12, 0.85));
        g.fillRect(x0 + (j - frac) * dx, base - 3, Math.max(1, dx * 0.6), 3);
      }
      // the head at now: flares with each record of this seat
      var hx = x0 + cw - frac * dx;
      var rg = g.createRadialGradient(hx, headY, 0, hx, headY, 4 + hot * 12);
      rg.addColorStop(0, rgba(rgb, 0.5 + 0.5 * hot)); rg.addColorStop(1, rgba(rgb, 0));
      g.fillStyle = rg; g.fillRect(hx - 18, headY - 18, 36, 36);
      g.fillStyle = 'rgba(255, 255, 255, ' + (0.5 + 0.5 * hot).toFixed(2) + ')';
      g.fillRect(hx - 1, headY - 1, 2, 2);
      g.restore();
    });
    // the grid's ages, on the last lane's base
    g.font = '500 8px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    g.textBaseline = 'bottom';
    g.fillStyle = 'rgba(150, 190, 220, 0.45)';
    for (var m2 = 30; m2 < n; m2 += 30) g.fillText('-' + m2 + 's', Math.round(x0 + cw - m2 * dx) + 3, h - 4);
    // ticks: a command rises through its seat's lane; a result is a diamond at the lane's top (filled: all met)
    var laneOf = Object.create(null);
    seats.forEach(function (seat, li) { laneOf[seat.key] = li; });
    this.ticks = this.ticks.filter(function (k) { return t - k.t < n + 2; });
    g.globalCompositeOperation = 'lighter';
    this.ticks.forEach(function (k) {
      var li = laneOf[k.seat.key];
      if (li === undefined) return;
      var y0 = li * (lh + gapY);
      var x = Math.round(x0 + cw - (t - k.t) * dx);
      if (x < x0) return;
      var rgb = rgbOf(k.seat.color);
      var age = t - k.t, fresh = clamp(1 - age / 2.5, 0, 1);
      if (k.kind === 'dispatch') {
        g.fillStyle = rgba(rgb, 0.55 + 0.45 * fresh);
        g.fillRect(x, y0 + 2, 1, lh - 3);
        g.beginPath(); g.moveTo(x - 3, y0 + 1); g.lineTo(x + 4, y0 + 1); g.lineTo(x + 0.5, y0 + 6); g.closePath(); g.fill();
        if (fresh > 0) { g.fillStyle = rgba(rgb, 0.35 * fresh); g.fillRect(x - 3, y0, 7, lh); }
      } else {
        var y = y0 + 6, r = 3.6 + fresh * 2;
        g.beginPath(); g.moveTo(x, y - r); g.lineTo(x + r, y); g.lineTo(x, y + r); g.lineTo(x - r, y); g.closePath();
        if (k.all) { g.fillStyle = rgba(rgb, 0.95); g.fill(); } else { g.strokeStyle = rgba(rgb, 0.95); g.lineWidth = 1.2; g.stroke(); }
        g.fillStyle = rgba(rgb, 0.14 + 0.2 * fresh);
        g.fillRect(x, y + r, 1, lh - (y - y0) - r - 1);
      }
    });
    g.globalCompositeOperation = 'source-over';
    // drop old bins
    if (t - (this.binsPruned || 0) > 10) {
      this.binsPruned = t;
      Object.keys(this.bins).forEach(function (k) { if (+k < now - n - 4) delete self.bins[k]; });
    }
  };

  // ---- 03 rate: events per second now, and per 10 s over five minutes (stacked by seat), with each command marked
  // above its bin. The number is the observed interactions, so it moves with the Engine's tracing; the command
  // total beside it counts commands only
  function evFmt(v) { return v <= 0 ? '0' : v < 9.95 ? v.toFixed(1) : v.toFixed(0); }
  Panels.prototype.drawRate = function (t) {
    var cv = this.rateCv, g = cv.getContext('2d');
    var tb = this.box(cv), w = Math.round(tb.width), h = Math.round(tb.height);
    var self = this;
    this.cmds = this.cmds.filter(function (c) { return t - c.t < RATE_BIN * RATE_N + RATE_BIN; });
    var k0 = 0;
    while (k0 < this.evT.length && t - this.evT[k0] >= EV_WIN) k0++;
    if (k0) this.evT.splice(0, k0);
    // the measured rate over the window (the page's first seconds: over the time it has watched)
    var span = Math.min(EV_WIN, Math.max(1, t - (this.evT0 === undefined ? (this.evT0 = t) : this.evT0)));
    var rate = this.evT.length / span;
    this.evShown += (rate - this.evShown) * 0.45;
    if (Math.abs(rate - this.evShown) < 0.05) this.evShown = rate;
    var v = evFmt(this.evShown);
    if (this.rateB.textContent !== v) this.rateB.textContent = v;
    var tot = this.cmdTotal ? 'Σ ' + this.cmdTotal + ' cmd' : '';
    if (this.rateN.textContent !== tot) this.rateN.textContent = tot;
    var b0 = Math.floor(t / RATE_BIN);
    for (var bk in this.evBins) if (b0 - (+bk) >= RATE_N) delete this.evBins[bk];
    if (!w || !h) return;
    var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    // bins aligned to the wall of 10 s, the newest (still filling) at the right
    var bins = [], cmdBins = [];
    for (var i = 0; i < RATE_N; i++) {
      var eb = this.evBins[b0 - (RATE_N - 1 - i)], parts = [], sum = 0;
      if (eb) for (var sk in eb) { parts.push(eb[sk]); sum += eb[sk].n; }
      parts.sort(function (p, q) { return p.seat.order - q.seat.order; });
      bins.push({ parts: parts, rate: sum / RATE_BIN });
      cmdBins.push([]);
    }
    this.cmds.forEach(function (c) {
      var i = RATE_N - 1 - (b0 - Math.floor(c.t / RATE_BIN));
      if (i >= 0 && i < RATE_N) cmdBins[i].push(c);
    });
    // a scale that steps (1, 2, 5 ...) so a quiet minute stays low and a burst does not jitter the axis
    var peak = 0.5;
    bins.forEach(function (b) { peak = Math.max(peak, b.rate); });
    var top = Math.ceil(peak / 10) * 10;
    for (var ni = 0; ni < NICE.length; ni++) if (NICE[ni] >= peak) { top = NICE[ni]; break; }
    var mark = 7;                                  // room above the bars for the command marks
    var gut = 20;                                  // the scale's number sits right of the bars, never over them
    var pw = Math.max(RATE_N * 2, w - gut);
    var gap = pw / RATE_N > 6 ? 2 : 1, bw = pw / RATE_N - gap;
    var base = h - 1, ph = Math.max(4, h - 3 - mark), unit = ph / top;
    bins.forEach(function (b, i) {
      var x = Math.round(i * (bw + gap)), bwr = Math.max(1, Math.round(bw));
      // the slot (the history's frame), brighter toward now
      g.fillStyle = 'rgba(150, 200, 235, ' + (0.03 + 0.04 * i / RATE_N).toFixed(3) + ')';
      g.fillRect(x, mark, bwr, h - mark);
      var y = base, now = i === RATE_N - 1;
      b.parts.forEach(function (p) {
        var hh = p.n / RATE_BIN * unit;
        g.fillStyle = rgba(rgbOf(p.seat.color), now ? 0.95 : 0.72);
        g.fillRect(x, y - hh, bwr, Math.max(1, hh - (hh > 3 ? 1 : 0)));
        y -= hh;
      });
      if (now && b.parts.length) { g.fillStyle = 'rgba(255, 255, 255, 0.55)'; g.fillRect(x, Math.round(y), bwr, 1); }
      // commands: a short seat-coloured dash each, stacked down from the top of the slot
      cmdBins[i].sort(function (p, q) { return p.seat.order - q.seat.order; });
      cmdBins[i].slice(0, 3).forEach(function (c, j) {
        var fresh = clamp(1 - (t - c.t) / 1.5, 0, 1);
        g.fillStyle = fresh > 0 ? 'rgba(255, 255, 255, ' + (0.6 + 0.4 * fresh).toFixed(2) + ')' : rgba(rgbOf(c.seat.color), 0.95);
        g.fillRect(x, j * 2 + (j ? 1 : 0), bwr, 1.5);
      });
    });
    g.fillStyle = 'rgba(150, 200, 235, 0.25)';
    g.fillRect(0, base, pw, 1);
    // the scale: its top as a hairline and a number
    g.fillStyle = 'rgba(150, 200, 235, 0.14)';
    g.fillRect(0, base - ph, pw, 1);
    g.font = '500 9px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    g.fillStyle = 'rgba(170, 205, 230, 0.55)';
    g.textAlign = 'right'; g.textBaseline = 'top';
    g.fillText(evFmt(top), w, base - ph - 4);
  };
  Panels.prototype.renderNums = function () {
    var live = this.ctx.live, self = this;
    var running = 0, done = 0, met = 0, total = 0;
    live.order.forEach(function (id) {
      var s = live.streams[id];
      if (s.status === 'running') running++;
      done += s.status === 'running' ? s.attempt - 1 : s.attempt;
      var tg = null;
      if (self.ctx.isCurrent(s)) tg = s.snapshot.targets;
      else {
        var h = (s.history || []).filter(function (x) { return x.attempt < s.attempt; });
        if (h.length) tg = h[h.length - 1].targets;
      }
      if (tg) { var sc = score(tg); met += sc.met; total += sc.total; }
    });
    var key = running + '|' + done + '|' + met + '/' + total;
    if (key === this.numsKey) return;
    this.numsKey = key;
    this.num.run.textContent = running;
    this.num.done.textContent = done;
    this.num.met.textContent = total ? met + '/' + total : '—';
  };

  // ---------------------------------------------------------------- per frame
  Panels.prototype.update = function (t, k) {
    var self = this;
    var fid = this.ctx.featuredId();
    var seats = this.ctx.seats();
    seats.forEach(function (seat) { self.seatBox(seat); });
    var colH = Math.round(this.box(this.seatsEl).height);
    if (seats.length !== this.placedN || colH !== this.placedH) {
      this.placedN = seats.length; this.placedH = colH;
      this.place();
    }
    this.slowFrame = t - this.lastSlow > 0.25;
    seats.forEach(function (seat) { self.renderSeat(self.seatEls[seat.key], t, fid); });
    var f = fid ? this.ctx.live.streams[fid] : null;
    this.renderFeat(f, t);
    if (this.feat.paths && f) {
      var pt = f.paths ? f.paths.toLocaleString('en-US') : '0';
      if (this.feat.paths.textContent !== pt) this.feat.paths.textContent = pt;
    }
    this.drawFeatSpots(t);
    if (t - this.lastSlow > 0.25) {
      this.lastSlow = t;
      if (t - (this.placedAt || 0) > 2) { this.placedAt = t; this.place(); }
      this.renderRecent(fid);
      this.renderNums();
    }
    this.runLog(t);
    // the lanes move a few px per second of history: ten redraws a second are enough; the rate four times a second
    if (t - (this.traceAt || 0) > 0.1) { this.traceAt = t; this.drawTrace(t); }
    if (t - (this.rateAt || 0) > 0.25) { this.rateAt = t; this.drawRate(t); }
  };

  // at once (an event or a switch): the featured card and the recent list follow their streams without waiting a frame
  Panels.prototype.refresh = function (t) {
    var fid = this.ctx.featuredId();
    this.renderFeat(fid ? this.ctx.live.streams[fid] : null, t);
    this.recentKey = '';
    this.renderRecent(fid);
  };

  // ---------------------------------------------------------------- anchors (CSS px)
  // where a stream's strands leave its seat: the port at the right edge of its run row (else of the seat)
  // layout reads happen once per frame, before the frame writes anything (no forced layouts): beginFrame reads every
  // box the flows may need; box(el) returns this frame's reading
  Panels.prototype.box = function (el) {
    var r = this.rc.get(el);
    if (!r) { r = el.getBoundingClientRect(); this.rc.set(el, r); }
    return r;
  };
  Panels.prototype.beginFrame = function (extra) {
    var self = this;
    this.rc = new Map();
    this.box(this.seatsEl); this.box(this.resultsEl); this.box(this.recentEl); this.box(this.featEl); this.box(this.traceCv);
    this.box(this.rateCv); this.box(this.logEl); this.box(this.statusEl);
    if (this.logIn.firstChild) this.box(this.logIn.firstChild);
    var sp = this.featEl.querySelector('.f-spots');
    if (sp) this.box(sp);
    Object.keys(this.seatEls).forEach(function (k) {
      var S = self.seatEls[k];
      self.box(S.head);
      Object.keys(S.rows).forEach(function (id) { self.box(S.rows[id].root); });
    });
    if (this.recentRows) Object.keys(this.recentRows).forEach(function (id) { self.box(self.recentRows[id]); });
    (extra || []).forEach(function (el) { self.box(el); });
  };
  Panels.prototype.runAnchor = function (s) {
    var S = this.seatEls[s.seat.key];
    if (!S) return null;
    var R = S.rows[s.id];
    var col = this.box(this.seatsEl);
    var box = R ? this.box(R.root) : this.box(S.head);
    if (!box.height) box = this.box(S.head);
    return { x: col.right + 2, y: box.top + box.height / 2 };
  };
  Panels.prototype.seatAnchor = function (seat) {
    var S = this.seatEls[seat.key];
    if (!S) return null;
    var col = this.box(this.seatsEl), box = this.box(S.head);
    return { x: col.right + 2, y: box.top + box.height / 2 };
  };
  // where a stream's result lands: the featured card's plots, else its row in the recent list, else the list's top
  Panels.prototype.resultAnchor = function (s) {
    var col = this.box(this.resultsEl);
    var fid = this.ctx.featuredId();
    var box = null;
    if (s.id === fid) {
      box = this.box(this.featEl.querySelector('.f-spots') || this.featEl);
    } else if (this.recentRows && this.recentRows[s.id]) {
      box = this.box(this.recentRows[s.id]);
    } else {
      box = this.box(this.recentEl);
      box = { top: box.top, height: 24 };
    }
    return { x: col.left - 2, y: box.top + Math.min(box.height, 120) / 2 };
  };
  // the deck's ends for strands (optional): the newest command row's left edge; a seat's lane head (its "now")
  Panels.prototype.commandAnchor = function () {
    var r = this.logIn.firstChild;
    if (!r) return null;
    var b = this.box(r);
    return { x: b.left + 4, y: b.top + b.height / 2 };
  };
  Panels.prototype.laneAnchor = function (seat) {
    var seats = this.ctx.seats(), li = seats.indexOf(seat);
    if (li < 0) return null;
    var b = this.box(this.traceCv), L = Math.max(seats.length, 1), gapY = L > 4 ? 3 : 5;
    var lh = (b.height - gapY * (L - 1)) / L;
    return { x: b.right - 6, y: b.top + li * (lh + gapY) + lh / 2 };
  };
  Panels.prototype.rects = function () {
    return {
      seats: this.seatsEl.getBoundingClientRect(), results: this.resultsEl.getBoundingClientRect(),
      status: this.statusEl.getBoundingClientRect()
    };
  };
  Panels.prototype.debug = function () {
    var self = this;
    return {
      seats: Object.keys(this.seatEls).map(function (k) {
        var S = self.seatEls[k];
        return [S.seat.name, Object.keys(S.rows), S.showing ? S.av.textContent + ' ' + S.at.textContent : null];
      }),
      feat: this.feat.key, recent: this.recentKey,
      deck: { commands: this.cmdTotal, rows: this.logIn.children.length, queued: this.logQ.length,
        lastMin: this.cmds.filter(function (c) { return performance.now() / 1000 - c.t < 60; }).length,
        events: this.evTotal, eventsWindow: this.evT.length, rateShown: this.rateB.textContent }
    };
  };

  window.LivePanels = { Panels: Panels, score: score, drawSpot: drawSpot, scaleOf: scaleOf };
})();
