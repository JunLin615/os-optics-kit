/* Live broadcast: flows of light between the page's places (2D canvas, additive). A link is a bundle of fine bezier
   strands from one screen point to another (a seat's run to its lens, a lens to the results, a result back to its
   seat); comets travel along the strands only when the page asks (one per real progress record, a burst on a start or a
   result). Immediate mode: the page declares the links it wants every frame; a link not declared fades out.
   Exposes window.LiveFlows. */
(function () {
  'use strict';

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function approach(cur, target, rate, dt) { return cur + (target - cur) * (1 - Math.exp(-rate * dt)); }
  function hash(s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return ((h >>> 0) % 100000) / 100000;
  }
  function rgbOf(c) {
    if (Array.isArray(c)) return c.map(function (v) { return Math.round(clamp(v, 0, 1) * 255); });
    var n = parseInt(String(c || '#a9c3d6').slice(1), 16);
    return [n >> 16 & 255, n >> 8 & 255, n & 255];
  }
  function rgba(rgb, a) { return 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + clamp(a, 0, 1).toFixed(3) + ')'; }
  function easeInOut(u) { return u < 0.5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2; }

  var SAMPLES = 26;

  function Flows(canvas) {
    this.cv = canvas;
    this.ctx = canvas.getContext('2d');
    this.links = Object.create(null);
    this.comets = [];
    this.flights = [];
    this.frame = 0;
    this.gain = 1;
    this.k = 0;           // the page's layout (0 HOME .. 1 close-up)
    this.stats = { links: 0, comets: 0, flights: 0 };
    this.resize();
    var self = this;
    window.addEventListener('resize', function () { self.resize(); });
  }

  Flows.prototype.resize = function () {
    this.dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    this.W = window.innerWidth; this.H = window.innerHeight;
    this.cv.width = Math.round(this.W * this.dpr);
    this.cv.height = Math.round(this.H * this.dpr);
  };

  // declare a link for this frame. p0, p1: {x, y} CSS px. opt: {color, strength 0..1, n strands, out [dx, dy],
  // inn [dx, dy] (arrival direction), spread0, spread1 (px at the ends), bulge (px in the middle), width, glow}
  Flows.prototype.link = function (key, p0, p1, opt) {
    var L = this.links[key];
    if (!L) {
      L = this.links[key] = { key: key, s: 0, seed: hash(key), p0: p0, p1: p1, hot: 0 };
    }
    L.p0 = p0; L.p1 = p1; L.opt = opt; L.want = clamp(opt.strength, 0, 1); L.seen = this.frame;
    L.rgb = rgbOf(opt.color);
    return L;
  };

  // comets along a link: n of them, spaced by `gap` s; opt: {colors: [rgb...] (cycled), size, dur, gap, rev}
  Flows.prototype.pulse = function (key, n, opt) {
    var L = this.links[key];
    if (!L) return;
    opt = opt || {};
    var now = performance.now() / 1000;
    var strands = (L.opt && L.opt.n) || 5;
    for (var i = 0; i < n; i++) {
      var cols = opt.colors;
      this.comets.push({
        key: key, i: Math.floor(Math.random() * strands), t0: now + (opt.delay || 0) + i * (opt.gap || 0.07),
        dur: (opt.dur || 1.25) * (0.88 + Math.random() * 0.24), size: opt.size || 1,
        rgb: cols && cols.length ? rgbOf(cols[i % cols.length]) : null, trail: opt.trail || 0.16
      });
    }
    L.hot = Math.min(1, L.hot + 0.25 * n);
    if (this.comets.length > 420) this.comets.splice(0, this.comets.length - 420);
  };

  // a link that lives `dur` seconds between two moving points (functions returning {x, y} or null), with a burst of
  // comets; onArrive fires when the first comets reach the end. opt as for link + pulse, plus count, onArrive.
  Flows.prototype.flight = function (key, from, to, opt) {
    var now = performance.now() / 1000;
    this.flights = this.flights.filter(function (f) { return f.key !== key; });
    this.flights.push({ key: key, from: from, to: to, opt: opt, t0: now, dur: opt.dur || 3.2, fired: false, launched: false });
  };
  Flows.prototype.cancel = function (prefix) {
    this.flights = this.flights.filter(function (f) { return f.key.indexOf(prefix) !== 0; });
  };

  // a strand of a link at time t: control points with this strand's offsets
  function strandPts(L, i, t, out) {
    var o = L.opt, n = o.n || 5;
    var p0 = L.p0, p1 = L.p1;
    var dx = p1.x - p0.x, dy = p1.y - p0.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
    var nx = -dy / d, ny = dx / d;
    var f = n > 1 ? (i / (n - 1)) * 2 - 1 : 0;
    var j = Math.sin(L.seed * 40 + i * 2.3);                // a fixed per-strand irregularity
    var drift = Math.sin(t * 0.21 + L.seed * 12 + i * 1.7);  // a very slow breathing of the bundle
    var s0 = (o.spread0 === undefined ? 3 : o.spread0) * f;
    var s1 = (o.spread1 === undefined ? 8 : o.spread1) * (f * 0.8 + j * 0.2);
    var bm = (o.bulge === undefined ? 16 : o.bulge) * (f * 0.75 + j * 0.35) * (1 + 0.18 * drift);
    var ox = o.out || [1, 0], ix = o.inn || [1, 0];
    var k1 = d * (o.k1 || 0.42), k2 = d * (o.k2 || 0.42);
    out[0] = p0.x + nx * s0; out[1] = p0.y + ny * s0;
    out[2] = p0.x + ox[0] * k1 + nx * bm; out[3] = p0.y + ox[1] * k1 + ny * bm;
    out[4] = p1.x - ix[0] * k2 + nx * bm * 0.8; out[5] = p1.y - ix[1] * k2 + ny * bm * 0.8;
    out[6] = p1.x + nx * s1; out[7] = p1.y + ny * s1;
    return out;
  }
  function bez(c, u, out) {
    var v = 1 - u, a = v * v * v, b = 3 * v * v * u, cc = 3 * v * u * u, e = u * u * u;
    out[0] = a * c[0] + b * c[2] + cc * c[4] + e * c[6];
    out[1] = a * c[1] + b * c[3] + cc * c[5] + e * c[7];
    return out;
  }

  var C = new Array(8), P = [0, 0];

  Flows.prototype.draw = function (t, dt, gain) {
    var g = this.ctx, self = this;
    this.gain = gain === undefined ? 1 : gain;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, this.cv.width, this.cv.height);
    g.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    g.globalCompositeOperation = 'lighter';
    g.lineCap = 'round';
    // flights declare their links (a flight may start another on arrival: it joins the list after this pass)
    var running = this.flights;
    this.flights = [];
    var kept = running.filter(function (f) {
      var u = (t - f.t0) / f.dur;
      if (u >= 1) {
        // a flight that ran out unseen (hidden page, endpoint off screen) still delivers what it carried
        if (!f.fired) { f.fired = true; if (f.opt.onArrive) f.opt.onArrive(); }
        return false;
      }
      var a = f.from(), b = f.to();
      if (!a || !b) return true;
      var env = clamp(u / 0.12, 0, 1) * clamp((1 - u) / 0.35, 0, 1);
      // flights cross the screen: in a close-up they all but vanish (the bench owns the frame)
      var o = Object.assign({}, f.opt, { strength: (f.opt.strength || 0.7) * env * (1 - 0.85 * self.k) });
      self.link(f.key, a, b, o);
      if (!f.launched) {
        f.launched = true;
        self.pulse(f.key, f.opt.count || 12, { colors: f.opt.colors, gap: f.opt.gap || 0.045, dur: f.opt.cometDur || 1.15,
          size: f.opt.size || 1.2, trail: f.opt.trail || 0.2 });
      }
      if (!f.fired && t - f.t0 >= (f.opt.cometDur || 1.15) * 0.92) {
        f.fired = true;
        if (f.opt.onArrive) f.opt.onArrive();
      }
      return true;
    });
    this.flights = kept.concat(this.flights);
    var keys = Object.keys(this.links), nLinks = 0;
    keys.forEach(function (k) {
      var L = self.links[k];
      if (L.seen !== self.frame) L.want = 0;
      L.s = approach(L.s, L.want, L.want > L.s ? 3.2 : 1.6, dt);
      L.hot = Math.max(0, L.hot - dt * 0.9);
      if (L.s < 0.004 && L.seen !== self.frame) {
        // keep it while comets still run on it
        if (!self.comets.some(function (c) { return c.key === k; })) { delete self.links[k]; return; }
      }
      if (L.s < 0.004) return;
      nLinks++;
      self.drawLink(L, t);
    });
    // comets
    var live = 0;
    this.comets = this.comets.filter(function (c) {
      var L = self.links[c.key];
      if (!L) return false;
      var u = (t - c.t0) / c.dur;
      if (u < 0) return true;
      if (u >= 1) { L.hot = Math.min(1, L.hot + 0.08); return false; }
      live++;
      self.drawComet(L, c, u, t);
      return true;
    });
    this.frame++;
    this.stats = { links: nLinks, comets: live, flights: this.flights.length };
  };

  Flows.prototype.drawLink = function (L, t) {
    var g = this.ctx, o = L.opt, n = o.n || 5, rgb = L.rgb;
    var a = L.s * this.gain * (o.alpha || 0.16) * (1 + 0.6 * L.hot);
    if (a < 0.002) return;
    var w = o.width || 0.8;
    var grad = g.createLinearGradient(L.p0.x, L.p0.y, L.p1.x, L.p1.y);
    grad.addColorStop(0, rgba(rgb, a * 0.55));
    grad.addColorStop(0.35, rgba(rgb, a * 0.8));
    grad.addColorStop(0.75, rgba(rgb, a));
    grad.addColorStop(1, rgba(rgb, a * (o.endFade === undefined ? 0.6 : o.endFade)));
    g.strokeStyle = grad;
    g.lineWidth = w;
    for (var i = 0; i < n; i++) {
      strandPts(L, i, t, C);
      g.beginPath();
      g.moveTo(C[0], C[1]);
      g.bezierCurveTo(C[2], C[3], C[4], C[5], C[6], C[7]);
      g.stroke();
    }
    // a soft body for the bundle: one wide, faint stroke along its middle
    if (o.glow !== false) {
      strandPts(L, (n - 1) / 2, t, C);
      var gb = g.createLinearGradient(L.p0.x, L.p0.y, L.p1.x, L.p1.y);
      gb.addColorStop(0, rgba(rgb, 0));
      gb.addColorStop(0.5, rgba(rgb, a * 0.12));
      gb.addColorStop(1, rgba(rgb, a * 0.05));
      g.strokeStyle = gb;
      g.lineWidth = Math.max(6, (o.bulge || 16) * 0.9);
      g.beginPath(); g.moveTo(C[0], C[1]); g.bezierCurveTo(C[2], C[3], C[4], C[5], C[6], C[7]); g.stroke();
    }
    // where the strands converge: a small glow that warms with arriving comets
    if (o.sink !== false) {
      var r = 5 + 14 * L.hot + (o.sinkR || 0);
      var sg = g.createRadialGradient(L.p1.x, L.p1.y, 0, L.p1.x, L.p1.y, r);
      sg.addColorStop(0, rgba(rgb, Math.min(0.9, a * (1.2 + 3 * L.hot))));
      sg.addColorStop(1, rgba(rgb, 0));
      g.fillStyle = sg;
      g.beginPath(); g.arc(L.p1.x, L.p1.y, r, 0, Math.PI * 2); g.fill();
    }
  };

  Flows.prototype.drawComet = function (L, c, u, t) {
    var g = this.ctx, rgb = c.rgb || L.rgb;
    var e = easeInOut(u) * 0.35 + u * 0.65;
    var fade = clamp(u / 0.12, 0, 1) * clamp((1 - u) / 0.08, 0, 1);
    var vis = Math.max(L.s, 0.35 * (1 - 0.85 * this.k)) * this.gain * fade;
    if (vis < 0.01) return;
    strandPts(L, c.i, t, C);
    var tail = Math.max(0, e - c.trail), N = 7;
    bez(C, tail, P);
    var tx = P[0], ty = P[1];
    bez(C, e, P);
    var hx = P[0], hy = P[1];
    var gr = g.createLinearGradient(tx, ty, hx, hy);
    gr.addColorStop(0, rgba(rgb, 0));
    gr.addColorStop(1, rgba(rgb, 0.85 * vis));
    g.strokeStyle = gr;
    g.lineWidth = 1.3 * c.size;
    g.beginPath();
    for (var k = 0; k <= N; k++) {
      bez(C, tail + (e - tail) * k / N, P);
      if (k) g.lineTo(P[0], P[1]); else g.moveTo(P[0], P[1]);
    }
    g.stroke();
    g.fillStyle = rgba(rgb, 0.22 * vis);
    g.beginPath(); g.arc(hx, hy, 3.6 * c.size, 0, Math.PI * 2); g.fill();
    g.fillStyle = rgba([255, 255, 255], 0.9 * vis);
    g.beginPath(); g.arc(hx, hy, 1.05 * c.size, 0, Math.PI * 2); g.fill();
  };

  Flows.prototype.debug = function () {
    var self = this;
    return Object.assign({ keys: Object.keys(this.links).map(function (k) { return k + ':' + self.links[k].s.toFixed(2); }) }, this.stats);
  };

  window.LiveFlows = { Flows: Flows };
})();
