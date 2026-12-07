/* Live broadcast: the operations panels drawn over the 3D stage. Left: the seats (who works), each with its runs and
   a brief unfurl of every action. Right: results (the featured stream's spot plots large, its earlier attempts as a
   trail, other streams' latest results compact). Bottom: one activity trace from real progress records, with
   dispatch and result ticks in seat colours, and three numbers. Every item names its own stream and attempt.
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
  var TRACE_S = 180;          // the activity trace's window (s)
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

  // ---------------------------------------------------------------- strip
  Panels.prototype.record = function (s, t) {
    s.hitAt = t;
    var sec = Math.floor(t);
    var b = this.bins[sec] || (this.bins[sec] = Object.create(null));
    b[s.seat.key] = (b[s.seat.key] || 0) + 1;
  };
  Panels.prototype.tick = function (s, kind, t, all) {
    this.ticks.push({ t: t, seat: s.seat, kind: kind, all: all });
    if (this.ticks.length > 300) this.ticks.shift();
  };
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
    var n = TRACE_S, dx = w / n;
    var self = this;
    // per seat: records per second, lightly smoothed, as a filled line
    var series = seats.map(function (seat) {
      var v = new Array(n + 1);
      for (var i = 0; i <= n; i++) { var b = self.bins[now - n + i]; v[i] = b ? (b[seat.key] || 0) : 0; }
      var sm = v.map(function (x, i) { return (v[i - 1] || 0) * 0.25 + x * 0.5 + (v[i + 1] || 0) * 0.25; });
      return { seat: seat, v: sm };
    });
    var top = 3;
    series.forEach(function (sr) { sr.v.forEach(function (x) { top = Math.max(top, x); }); });
    var base = h - 4, span = h - 12;
    g.globalCompositeOperation = 'lighter';
    // a faint baseline and minute marks
    g.fillStyle = 'rgba(150, 190, 220, 0.10)';
    g.fillRect(0, base, w, 1);
    for (var m = 60; m < n; m += 60) {
      var mx = w - (m + frac) * dx;
      g.fillRect(Math.round(mx), base - 3, 1, 3);
    }
    series.forEach(function (sr) {
      var rgb = rgbOf(sr.seat.color);
      g.beginPath();
      for (var i = 0; i <= n; i++) {
        var x = (i - frac) * dx, y = base - (sr.v[i] / top) * span;
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      }
      g.strokeStyle = rgba(rgb, 0.75);
      g.lineWidth = 1.1;
      g.stroke();
      g.lineTo(w, base); g.lineTo(-frac * dx, base); g.closePath();
      var gr = g.createLinearGradient(0, base - span, 0, base);
      gr.addColorStop(0, rgba(rgb, 0.16)); gr.addColorStop(1, rgba(rgb, 0.02));
      g.fillStyle = gr;
      g.fill();
    });
    // ticks: a dispatch rises from the baseline; a result lands as a diamond on top
    this.ticks = this.ticks.filter(function (k) { return t - k.t < n + 2; });
    this.ticks.forEach(function (k) {
      var x = w - (t - k.t) * dx;
      var rgb = rgbOf(k.seat.color);
      if (k.kind === 'dispatch') {
        g.fillStyle = rgba(rgb, 0.85);
        g.fillRect(Math.round(x), base - 9, 1, 9);
        g.beginPath(); g.arc(Math.round(x) + 0.5, base - 10, 1.6, 0, Math.PI * 2); g.fill();
      } else {
        var y = 4.5;
        g.beginPath(); g.moveTo(x, y - 3.5); g.lineTo(x + 3.5, y); g.lineTo(x, y + 3.5); g.lineTo(x - 3.5, y); g.closePath();
        if (k.all) { g.fillStyle = rgba(rgb, 0.95); g.fill(); } else { g.strokeStyle = rgba(rgb, 0.95); g.lineWidth = 1.2; g.stroke(); }
        g.fillStyle = rgba(rgb, 0.16);
        g.fillRect(Math.round(x), y + 4, 1, base - y - 4);
      }
    });
    g.globalCompositeOperation = 'source-over';
    // drop old bins
    if (t - (this.binsPruned || 0) > 10) {
      this.binsPruned = t;
      Object.keys(this.bins).forEach(function (k) { if (+k < now - n - 4) delete self.bins[k]; });
    }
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
    // the trace moves ~1 px per second of history: ten redraws a second are enough
    if (t - (this.traceAt || 0) > 0.1) { this.traceAt = t; this.drawTrace(t); }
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
      feat: this.feat.key, recent: this.recentKey
    };
  };

  window.LivePanels = { Panels: Panels, score: score, drawSpot: drawSpot, scaleOf: scaleOf };
})();
