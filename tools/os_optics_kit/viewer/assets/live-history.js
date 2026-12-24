/* Live broadcast: 04, the history strip. A long, narrow strip above the instrument deck whose horizontal axis is always
   the whole session, scaled to fit (no scrolling): the overview beside 02 (the last two minutes per seat, the detail).
     - density: every listed seat's events (a dispatch, an Engine progress record, an end; a command) summed into one
       area, binned to the strip's pixel width, so the shape of the session shows: bursts, quiet thinking, long runs;
     - markers: each finished run (coloured as 01 colours its result: all targets met, some, none), a node a run became,
       milestones and deliveries of the design tree, a solution's first attempt, the requirement's start;
     - the best targets met so far (else the best merit of a script's evaluations) as a step line;
     - the gaps between calls (nothing running, nothing reported for THINK_SHADE_S or more) faintly shaded;
     - "now" at the right edge and the span as a label ("0 – 42 min").
   Hover names what is under the pointer (its time and what happened); a click on a run or a node marker selects that
   attempt (as the tree does). The session is the newest stretch of events without a pause of SESSION_GAP_S, at most
   the hub's history (RETENTION_S), at least MIN_SPAN_S. Drawn on one canvas, about once a second.
   The data are the page's (live.js): each attempt's events per second (a.secs, from the hub's state and then its
   messages), the commands, the attempts' ends and results, the tree's marks. Exposes window.LiveHistory. */
(function () {
  'use strict';

  var LT = window.LT || (function () {
    var f = function (t, v) { return String(t).replace(/\{(\w+)\}/g, function (m, k) { return v && k in v ? v[k] : m; }); };
    f.word = function (w) { return w; }; f.lang = function () { return 'en'; }; return f;
  })();
  var SESSION_GAP_S = 3600;   // a pause this long ends the session before it
  var MIN_SPAN_S = 60;        // the strip spans a minute at least
  var THINK_SHADE_S = 10;     // a gap between calls this long is shaded
  var WAIT_S = 180;           // and longer than this it reads as waiting, not thinking (D7)
  var REDRAW_S = 1;           // the strip redraws about once a second (sooner after an event, at most 4 a second)
  var HIT_PX = 6;             // a marker answers the pointer this close

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function num(x) { return typeof x === 'number' && isFinite(x) ? x : null; }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function clock(t) {
    var d = new Date(t * 1000);
    function p2(v) { return (v < 10 ? '0' : '') + v; }
    return p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds());
  }
  // a span in the strip's words: seconds, minutes, then hours
  function duration(s) {
    s = Math.max(0, s);
    if (s < 120) return Math.round(s) + ' s';
    if (s < 7200) return Math.round(s / 60) + ' min';
    return (s / 3600).toFixed(1) + ' h';
  }

  function History(ctx) {
    this.ctx = ctx;   // {serverNow(), attempts() -> the listed attempts, commands() -> the listed commands,
                      //  marks() -> [{t, kind: 'milestone'|'delivery'|'solution'|'requirement', label}], select(a),
                      //  version() -> changes with the data, score(targets) -> {met, total, all},
                      //  resultAbout(snapshot) -> what a result's title adds (no targets set, outside the model)}
    this.root = document.getElementById('hist');
    this.cv = document.getElementById('hist-cv');
    this.spanEl = document.getElementById('hist-span');
    this.tip = document.getElementById('hist-tip');
    this.drawnAt = -1e9;
    this.drawnVersion = null;
    this.hits = [];
    this.model = null;
    var self = this;
    if (!this.root || !this.cv) return;
    this.cv.addEventListener('mousemove', function (e) { self.hover(e); });
    this.cv.addEventListener('mouseleave', function () { self.hideTip(); });
    this.cv.addEventListener('click', function (e) { self.click(e); });
    window.addEventListener('resize', function () { self.invalidate(); });
  }

  // ---------------------------------------------------------------- the session's data
  History.prototype.collect = function () {
    var ctx = this.ctx, t1 = ctx.serverNow();
    if (t1 === null) return null;
    var secs = Object.create(null), atts = ctx.attempts(), cmds = ctx.commands();
    atts.forEach(function (a) {
      var s = a.secs || {};
      for (var k in s) secs[k] = (secs[k] || 0) + s[k];
    });
    cmds.forEach(function (c) { var k = Math.floor(c.t); secs[k] = (secs[k] || 0) + 1; });
    var keys = Object.keys(secs).map(Number).filter(function (k) { return k <= t1 + 1; }).sort(function (x, y) { return x - y; });
    var t0;
    if (keys.length) {
      var i = keys.length - 1;
      while (i > 0 && keys[i] - keys[i - 1] <= SESSION_GAP_S) i--;
      t0 = keys[i];
    } else t0 = t1 - MIN_SPAN_S;
    // the axis ends now while the agent works or thinks; once nothing runs and its last event is older than WAIT_S
    // (the pulse says waiting), it ends WAIT_S after that event and stops rescaling: the session keeps its width and
    // the idle time is a label (the next event carries the axis on, the pause shaded as waiting)
    var running = atts.some(function (a) { return a.status === 'running'; });
    var last = keys.length ? keys[keys.length - 1] : null;
    var tEnd = t1, idle = 0;
    if (!running && last !== null && t1 - last > WAIT_S) { tEnd = last + WAIT_S; idle = t1 - last; }
    if (tEnd - t0 < MIN_SPAN_S) t0 = tEnd - MIN_SPAN_S;
    keys = keys.filter(function (k) { return k >= t0; });
    // what ran when (no gap of thought while something runs)
    var busy = [];
    atts.forEach(function (a) {
      var s = num(a.startedT);
      if (s === null) return;
      var e = num(a.finishedT);
      busy.push([s, e === null ? (a.status === 'running' ? t1 : s) : e]);
    });
    var gaps = [];
    var prev = null;
    keys.concat([tEnd]).forEach(function (k, j) {
      var at = j === keys.length ? tEnd : k + 1;
      if (prev !== null && k - prev >= THINK_SHADE_S) {
        var mid = (prev + k) / 2;
        var covered = busy.some(function (b) { return b[0] <= mid && mid <= b[1]; });
        if (!covered) gaps.push([prev, k]);
      }
      prev = at;
    });
    // the markers: runs and the nodes they became, the tree's marks
    var marks = [];
    atts.forEach(function (a) {
      if (a.activity || !a.end) return;
      var ft = num(a.finishedT);
      if (ft === null || ft < t0) return;
      var sc = a.snapshot && ctx.isCurrent(a) ? ctx.score(a.snapshot.targets) : null;
      var tone = a.status !== 'finished' ? 'bad' : sc && sc.total ? (sc.all ? 'met' : 'unmet') : 'none';
      marks.push({ t: ft, kind: 'run', tone: tone, a: a, score: sc });
      if (a.nodeId) marks.push({ t: ft, kind: 'node', a: a });
    });
    (ctx.marks() || []).forEach(function (m) { if (num(m.t) !== null && m.t >= t0 && m.t <= t1 + 1) marks.push(m); });
    // the best so far: a run's targets met (of its verified result), a script's best; else a script's best merit
    var steps = [], merits = [];
    atts.forEach(function (a) {
      if (!a.activity && a.end && a.snapshot && ctx.isCurrent(a)) {
        var sc = ctx.score(a.snapshot.targets);
        if (sc.total && num(a.finishedT) !== null) steps.push({ t: a.finishedT, v: sc.met / sc.total });
      }
      (a.bests || []).forEach(function (b) {
        var bt = num(b.t);
        if (bt === null) return;
        if (num(b.declared) && num(b.met) !== null) steps.push({ t: bt, v: b.met / b.declared });
        else if (num(b.merit) !== null) merits.push({ t: bt, m: b.merit });
      });
    });
    var line = [], kind = null;
    if (steps.length) {
      kind = 'targets';
      steps.sort(function (p, q) { return p.t - q.t; });
      var top = -1;
      steps.forEach(function (p) { if (p.v > top) { top = p.v; line.push({ t: p.t, v: p.v }); } });
    } else if (merits.length) {
      kind = 'merit';
      merits.sort(function (p, q) { return p.t - q.t; });
      var lo = Infinity, hi = -Infinity, run = [];
      merits.forEach(function (p) { if (p.m < lo) { lo = p.m; run.push(p); } hi = Math.max(hi, p.m); });
      var lowest = run[run.length - 1].m;
      run.forEach(function (p) { line.push({ t: p.t, v: hi > lowest ? (hi - p.m) / (hi - lowest) : 1, m: p.m }); });
    }
    var total = 0;
    keys.forEach(function (k) { total += secs[k]; });
    return { t0: t0, t1: tEnd, now: t1, idle: idle, secs: secs, keys: keys, gaps: gaps, marks: marks, line: line,
      lineKind: kind, total: total, commands: cmds.length };
  };

  // ---------------------------------------------------------------- drawing
  // Opening Diagnostics or changing layout, language or theme must paint the new strip on the very next frame.
  History.prototype.invalidate = function () {
    this.drawnAt = -1e9;
    if (this.cv) this.hideTip();
  };
  History.prototype.update = function (t, force) {
    if (!this.root || !this.cv) return;
    var v = this.ctx.version();
    var due = t - this.drawnAt >= REDRAW_S || (v !== this.drawnVersion && t - this.drawnAt >= 0.25);
    if (!due && !force) return;
    this.drawnAt = t;
    this.drawnVersion = v;
    this.draw();
  };
  function cssColor(node, name, fallback) {
    var v = getComputedStyle(node).getPropertyValue(name).trim();
    return v || fallback;
  }
  History.prototype.draw = function () {
    var cv = this.cv, g = cv.getContext('2d');
    var r = cv.getBoundingClientRect(), w = Math.round(r.width), h = Math.round(r.height);
    if (!w || !h) return;
    var M = this.model = this.collect();
    this.hits = [];
    if (!M) return;
    var span = M.t1 - M.t0;
    var spanText = M.idle ? LT('0 – {d} · idle {i}', { d: duration(span), i: duration(M.idle) })
      : LT('0 – {d}', { d: duration(span) });
    // The span shares a row with the plot. An idle label or translated duration can change its width.
    if (this.spanEl && this.spanEl.textContent !== spanText) {
      this.spanEl.textContent = spanText;
      w = Math.round(cv.getBoundingClientRect().width);
      if (!w) return;
    }
    cv.setAttribute('aria-label', LT('Session history: {n} events over {d}', { n: M.total, d: duration(span) }));
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    var root = this.root;
    var gains = window.LiveTheme && window.LiveTheme.get().instruments;
    var ink = cssColor(root, '--hist-ink', cssColor(root, '--acc', '#9fdcff'));
    var met = cssColor(root, '--met', '#6fe3c1'), unmet = cssColor(root, '--unmet', '#ffad5c');
    var bad = cssColor(root, '--bad', '#ff6b7a'), dim = cssColor(root, '--dim', '#7f93a6');
    var mark = cssColor(root, '--hist-mark', ink);
    var thin = h < 10;                       // the close-up's line: the activity alone
    // rows: the runs and the tree's marks along the top (when the strip has room for them), the activity curve under
    // them, so a marker never hides the curve
    var lane = !thin && h >= 30 ? 10 : 0;
    var top = thin ? 0 : h < 20 ? 1 : 3, base = h - (thin ? 0 : h < 20 ? 1 : 2);
    var ctop = top + (lane ? lane + 2 : 0), ph = Math.max(1, base - ctop);
    function X(t) { return (t - M.t0) / span * w; }
    // thinking gaps: faint shading
    if (!thin) {
      M.gaps.forEach(function (gp) {
        var x0 = X(gp[0]), x1 = X(gp[1]);
        if (x1 - x0 < 1) return;
        g.globalAlpha = gp[1] - gp[0] >= WAIT_S ? 0.05 : 0.09;
        g.fillStyle = dim;
        g.fillRect(x0, ctop, x1 - x0, ph);
      });
      g.globalAlpha = 1;
    }
    // activity: every seat's events in time slots of about 5 px over the whole session, smoothed, on a gentle scale,
    // drawn as 02 draws its lanes (a filled curve under a line): high where the session was busy
    var n = clamp(Math.round(w / 5), 24, 320), bins = new Array(n), peak = 0, i;
    for (i = 0; i < n; i++) bins[i] = 0;
    M.keys.forEach(function (k) {
      var b = clamp(Math.floor((k - M.t0) / span * n), 0, n - 1);
      bins[b] += M.secs[k];
    });
    var KER = [1, 4, 6, 4, 1], sm = new Array(n);
    for (i = 0; i < n; i++) {
      var acc = 0, wt = 0;
      for (var q = -2; q <= 2; q++) {
        var j = i + q;
        if (j < 0 || j >= n) continue;
        acc += bins[j] * KER[q + 2]; wt += KER[q + 2];
      }
      sm[i] = acc / wt;
      peak = Math.max(peak, sm[i]);
    }
    this.bins = { n: n, peak: peak };
    if (peak > 0) {
      var pts = [];
      for (i = 0; i < n; i++) {
        var v = sm[i] > 0 ? Math.pow(sm[i] / peak, 0.7) : 0;
        pts.push([(i + 0.5) * w / n, base - v * ph * (thin ? 1 : 0.94)]);
      }
      var trace = function () {
        g.beginPath(); g.moveTo(0, pts[0][1]);
        for (var p = 0; p < pts.length - 1; p++) {
          var mx = (pts[p][0] + pts[p + 1][0]) / 2, my = (pts[p][1] + pts[p + 1][1]) / 2;
          g.quadraticCurveTo(pts[p][0], pts[p][1], mx, my);
        }
        g.lineTo(w, pts[pts.length - 1][1]);
      };
      // Close on the baseline at BOTH ends. Closing back to the first sample cuts across the quiet intervals.
      trace(); g.lineTo(w, base); g.lineTo(0, base); g.closePath();
      g.globalAlpha = thin ? 0.9 : 0.26 * (gains ? gains.historyFill : 1);
      g.fillStyle = ink; g.fill();
      if (!thin) {
        trace();
        g.globalAlpha = 0.9; g.strokeStyle = ink; g.lineWidth = 1.4 * (gains ? gains.historyWidth : 1);
        g.lineJoin = 'round'; g.stroke();
      }
      g.globalAlpha = 1;
    }
    // the base line
    g.globalAlpha = 0.35; g.fillStyle = dim; g.fillRect(0, base - 0.5, w, 1); g.globalAlpha = 1;
    if (!thin) {
      var self = this;
      // the best so far: a step line over the curve
      if (M.line.length) {
        g.beginPath();
        var lx = X(M.line[0].t), ly = ctop + (1 - M.line[0].v) * (ph - 2) + 1;
        g.moveTo(lx, ly);
        M.line.slice(1).forEach(function (p) {
          var nx = X(p.t), ny = ctop + (1 - p.v) * (ph - 2) + 1;
          g.lineTo(nx, ly); g.lineTo(nx, ny); ly = ny;
        });
        g.lineTo(w, ly);
        g.strokeStyle = met; g.lineWidth = 1.5; g.globalAlpha = 0.95; g.stroke(); g.globalAlpha = 1;
        M.line.forEach(function (p) {
          self.hits.push({ x: X(p.t), kind: 'best', t: p.t, v: p.v, m: p.m });
        });
      }
      // markers: in their row along the top, each with a faint hairline down through the curve to place it in time
      // (a strip too short for the row keeps them over the curve, as before)
      var mt = lane ? top : ctop, mh = lane || ph, mc = mt + mh / 2;
      var hair = function (x, color, alpha) {
        if (!lane) return;
        g.globalAlpha = alpha; g.fillStyle = color; g.fillRect(x - 0.5, ctop, 1, ph); g.globalAlpha = 1;
      };
      M.marks.forEach(function (m) {
        // Keep the newest marker whole, and its hit target clear of the canvas edge.
        var x = clamp(Math.round(X(m.t)) + 0.5, 3.5, w - 4.5);
        if (m.kind === 'run') {
          var tone = m.tone === 'met' ? met : m.tone === 'unmet' ? unmet : m.tone === 'bad' ? bad : dim;
          hair(x, tone, 0.3);
          g.fillStyle = tone;
          if (!lane) { g.globalAlpha = 0.85; g.fillRect(x - 0.75, mt, 1.5, mh); g.globalAlpha = 1; }
          g.beginPath(); g.arc(x, lane ? mc : mt + 2.5, lane ? 3 : 2.5, 0, Math.PI * 2); g.fill();
        } else if (m.kind === 'node') {
          g.fillStyle = mark;
          var ny0 = lane ? mc : mt + mh - 5.5;
          g.beginPath(); g.moveTo(x, ny0 - 3.5); g.lineTo(x + 3.5, ny0); g.lineTo(x, ny0 + 3.5);
          g.lineTo(x - 3.5, ny0); g.closePath(); g.fill();
        } else if (m.kind === 'milestone' || m.kind === 'delivery') {
          var flag = m.kind === 'delivery' ? met : mark;
          hair(x, flag, 0.35);
          g.fillStyle = flag;
          g.fillRect(x - 0.5, mt, 1, lane ? mh : ph);
          g.beginPath(); g.moveTo(x, mt); g.lineTo(x + 6, mt + 2.5); g.lineTo(x, mt + 5); g.closePath(); g.fill();
        } else if (m.kind === 'solution') {
          g.fillStyle = mark;
          var sy = lane ? mt + mh - 1 : base;
          g.beginPath(); g.moveTo(x - 3.5, sy); g.lineTo(x + 3.5, sy); g.lineTo(x, sy - 6); g.closePath(); g.fill();
        } else if (m.kind === 'requirement') {
          hair(x, mark, 0.35);
          g.fillStyle = mark;
          g.fillRect(x - 1, mt, 2, lane ? mh : ph);
        }
        self.hits.push({ x: x, kind: m.kind, t: m.t, m: m });
      });
    }
    // now (an idle session's axis ends before now: no now line)
    if (!M.idle) {
      g.fillStyle = cssColor(root, '--hist-now', ink);
      g.globalAlpha = 0.9; g.fillRect(w - 1.5, 0, 1.5, h); g.globalAlpha = 1;
    }
  };

  // ---------------------------------------------------------------- the pointer
  History.prototype.at = function (e) {
    var r = this.cv.getBoundingClientRect(), x = e.clientX - r.left, best = null;
    this.hits.forEach(function (hh) {
      var d = Math.abs(hh.x - x);
      // a run or a node first, then the tree's marks, then the line's steps
      var rank = hh.kind === 'run' || hh.kind === 'node' ? 0 : hh.kind === 'best' ? 2 : 1;
      if (d <= HIT_PX && (!best || rank < best.rank || (rank === best.rank && d < best.d))) best = { h: hh, d: d, rank: rank };
    });
    return { x: x, w: r.width, hit: best ? best.h : null };
  };
  History.prototype.describe = function (p) {
    var M = this.model;
    if (!M) return '';
    var hh = p.hit;
    if (hh) {
      var m = hh.m || {}, a = m.a;
      if (hh.kind === 'run') {
        var what = a.versionId ? a.versionId : 'a' + a.n;
        var about = m.score ? this.ctx.resultAbout(a.snapshot) : '';
        var res = m.score && m.score.total
          ? LT('{met}/{total} targets met', { met: m.score.met, total: m.score.total }) + (about ? ' · ' + about : '')
          : about || LT.word(a.status);
        return clock(hh.t) + ' · ' + LT('run {v}', { v: what }) + ' · ' + res;
      }
      if (hh.kind === 'node') return clock(hh.t) + ' · ' + LT('node of {v}', { v: a.versionId || 'a' + a.n });
      if (hh.kind === 'milestone') return clock(hh.t) + ' · ' + LT('milestone') + (m.label ? ': ' + m.label : '');
      if (hh.kind === 'delivery') return clock(hh.t) + ' · ' + LT('delivery') + (m.label ? ': ' + m.label : '');
      if (hh.kind === 'solution') return clock(hh.t) + ' · ' + LT('solution {s} started', { s: m.label || '' });
      if (hh.kind === 'requirement') return clock(hh.t) + ' · ' + LT('requirement chosen') + (m.label ? ': ' + m.label : '');
      if (hh.kind === 'best') {
        return clock(hh.t) + ' · ' + (hh.m !== undefined && hh.m !== null ? LT('best merit {m}', { m: Number(hh.m).toPrecision(3) })
          : LT('best so far: {p}% of targets met', { p: Math.round(hh.v * 100) }));
      }
    }
    var span = M.t1 - M.t0, t = M.t0 + clamp(p.x / Math.max(p.w, 1), 0, 1) * span;
    var gap = null;
    M.gaps.forEach(function (gp) { if (gp[0] <= t && t <= gp[1]) gap = gp; });
    if (gap) {
      var len = gap[1] - gap[0];
      return clock(gap[0]) + ' · ' + (len >= WAIT_S ? LT('waiting, {d}', { d: duration(len) }) : LT('thinking, {d}', { d: duration(len) }));
    }
    // the events of this pixel column's time
    var per = span / Math.max(1, Math.floor(p.w)), from = t - per / 2, to = t + per / 2, count = 0;
    M.keys.forEach(function (k) { if (k >= Math.floor(from) && k <= to) count += M.secs[k]; });
    return clock(t) + ' · ' + LT('{n} events', { n: count });
  };
  History.prototype.hover = function (e) {
    if (!this.tip) return;
    var p = this.at(e), text = this.describe(p);
    if (!text) { this.hideTip(); return; }
    this.tip.textContent = text;
    this.tip.hidden = false;
    var tw = this.tip.offsetWidth;
    this.tip.style.left = Math.round(clamp(this.cv.offsetLeft + p.x - tw / 2, 0, Math.max(0, this.root.clientWidth - tw))) + 'px';
    this.cv.style.cursor = p.hit && p.hit.m && p.hit.m.a ? 'pointer' : '';
  };
  History.prototype.hideTip = function () { if (this.tip) this.tip.hidden = true; this.cv.style.cursor = ''; };
  History.prototype.click = function (e) {
    var p = this.at(e);
    if (p.hit && p.hit.m && p.hit.m.a) this.ctx.select(p.hit.m.a);
  };

  // for tests and tools: what the strip shows now
  History.prototype.debug = function () {
    var M = this.model, r = this.cv ? this.cv.getBoundingClientRect() : { width: 0, height: 0 };
    var vis = !!this.root && r.width > 0 && r.height > 0 && getComputedStyle(this.root).visibility === 'visible';
    if (!M) return { visible: vis };
    return { visible: vis, width: Math.round(r.width), height: Math.round(r.height), t0: M.t0, t1: M.t1, span: M.t1 - M.t0,
      label: this.spanEl ? this.spanEl.textContent : '', events: M.total, commands: M.commands, idle: Math.round(M.idle),
      bins: this.bins || null, gaps: M.gaps.length, waiting: M.gaps.filter(function (gp) { return gp[1] - gp[0] >= WAIT_S; }).length,
      marks: M.marks.map(function (m) { return { kind: m.kind, tone: m.tone || null, t: m.t, key: m.a ? m.a.id : null }; }),
      line: M.line.map(function (p) { return [p.t, Number(p.v.toFixed(4))]; }), lineKind: M.lineKind,
      hits: this.hits.map(function (hh) { return { x: Math.round(hh.x), kind: hh.kind, key: hh.m && hh.m.a ? hh.m.a.id : null }; }) };
  };
  History.prototype.tipAt = function (x) {
    var r = this.cv.getBoundingClientRect();
    return this.describe(this.at({ clientX: r.left + x }));
  };

  window.LiveHistory = History;
})();
