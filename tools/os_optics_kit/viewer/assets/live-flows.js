/* Live broadcast: the flows of light between the page's places (one 2D canvas, CSS px at device pixel ratio 1; drawn
   additively on the dark stage and as ink with normal compositing on the light one: retheme). Immediate mode: the page declares every frame the links it wants (a bundle of fine bezier strands from one screen
   point to another) and the seat hubs they leave from; a link not declared fades out. On the links run streams of moving
   highlights: a steady trickle at the rate the page sets (Engine progress rate) plus bursts the page asks for (one per
   real record). Events add impulses (a command dispatched by a seat: a bolt from its hub to its target), flights (a
   result's light from the bench to the results and back to the seat) and flares (an ignition where light lands). Under
   it all drifts a field of motes that the bolts push aside and that quickens with the work on air.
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
  // a colour as [r, g, b] 0..255 from '#rrggbb', [0..1 x3] (the page's wavelength colours) or [0..255 x3]
  function rgbOf(c) {
    if (Array.isArray(c)) {
      if (c[0] <= 1 && c[1] <= 1 && c[2] <= 1) return c.map(function (v) { return Math.round(clamp(v, 0, 1) * 255); });
      return c;
    }
    var n = parseInt(String(c || '#a9c3d6').slice(1), 16);
    return [n >> 16 & 255, n >> 8 & 255, n & 255];
  }
  // the theme (retheme, from live-theme.js; live.css --cv-stage-*): how the canvas composes on the stage, the colour a
  // core runs toward (white on the dark stage, the ink's deepest on paper), how strongly strokes and glows are drawn,
  // and each colour as drawn (on paper: its ink, the hue kept, LiveTheme.ink255)
  var TH = { blend: 'lighter', core: [255, 255, 255], alpha: 1, glow: 1, ink: null };
  var inks = Object.create(null);
  function ink(rgb) {
    if (!TH.ink) return rgb;
    var key = rgb[0] + ',' + rgb[1] + ',' + rgb[2];
    return inks[key] || (inks[key] = TH.ink(rgb));
  }
  function rgba(rgb, a) { return 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + clamp(a * TH.alpha, 0, 1).toFixed(3) + ')'; }
  function glowA(a) { return clamp(a * TH.glow, 0, 1); }
  // a hotter version of a colour (towards the core: white on the dark stage), for cores
  function hot(rgb, w) {
    var c = TH.core;
    return [Math.round(rgb[0] + (c[0] - rgb[0]) * w), Math.round(rgb[1] + (c[1] - rgb[1]) * w), Math.round(rgb[2] + (c[2] - rgb[2]) * w)];
  }
  function easeOut(u, p) { return 1 - Math.pow(1 - u, p); }

  // soft round glow sprites, one per colour and theme (drawn scaled with drawImage: cheap on every canvas backend)
  var sprites = Object.create(null);
  function sprite(rgb) {
    var key = rgb.join(',');
    var c = sprites[key];
    if (c) return c;
    c = document.createElement('canvas');
    c.width = c.height = 64;
    var g = c.getContext('2d'), gr = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    gr.addColorStop(0, rgba(hot(rgb, 0.7), 1));
    gr.addColorStop(0.12, rgba(hot(rgb, 0.25), 0.75));
    gr.addColorStop(0.35, rgba(rgb, 0.28));
    gr.addColorStop(0.7, rgba(rgb, 0.07));
    gr.addColorStop(1, rgba(rgb, 0));
    g.fillStyle = gr;
    g.fillRect(0, 0, 64, 64);
    sprites[key] = c;
    return c;
  }

  var NEUTRAL = [120, 170, 210];

  function Flows(canvas) {
    this.cv = canvas;
    this.ctx = canvas.getContext('2d');
    this.links = Object.create(null);
    this.hubs = Object.create(null);
    this.flights = [];
    this.impulses = [];
    this.flares = [];
    this.sparks = [];
    this.motes = [];
    this.frame = 0;
    this.gain = 1;
    this.k = 0;              // the page's layout (0 HOME .. 1 close-up)
    this.activity = 0;       // the work on air, 0..1 (the page sets it: Engine progress over all running streams)
    this.tints = [];         // colours of the seats at work (the page sets them): some motes take them
    this.bench = null;       // {a, b, r}: the featured bench on screen (a segment and a radius): the motes keep off it
    this.field = null;       // {x0, x1, y1, rail?}: the open stage and the optional presentation gutter below the tabs
    this.quiet = false;      // true: nothing is drawn (the workspace layout without its diagnostics); what the flows
                             // carry still arrives on time (a result's flight lands it, a dispatch's bolt starts its light)
    this.stats = { links: 0, comets: 0, flights: 0, impulses: 0, sparks: 0, motes: 0 };
    this.resize();
    if (window.LiveTheme) this.retheme(window.LiveTheme.get());
    var self = this;
    window.addEventListener('resize', function () { self.resize(); });
  }

  // the theme, in place: what is on the canvas now is drawn in it from the next frame
  Flows.prototype.retheme = function (th) {
    var light = !!th && th.stageBlend !== 'lighter';
    TH.blend = th ? th.stageBlend : 'lighter';
    TH.core = th ? th.stageCore : [255, 255, 255];
    TH.alpha = th ? th.stageAlpha * (th.instruments ? th.instruments.flow : 1) : 1;
    TH.glow = light ? 0.55 : 1;
    TH.ink = light && window.LiveTheme ? window.LiveTheme.ink255 : null;
    inks = Object.create(null);
    sprites = Object.create(null);
  };

  Flows.prototype.resize = function () {
    this.W = window.innerWidth; this.H = window.innerHeight;
    this.cv.width = Math.max(1, Math.round(this.W));
    this.cv.height = Math.max(1, Math.round(this.H));
    // one scale for widths and glows: 1 at 1920x1080
    this.S = clamp(Math.min(this.W / 1920, this.H / 1080), 0.5, 1.5);
    var want = Math.round(clamp(this.W * this.H / (1920 * 1080), 0.25, 1.6) * 220);
    while (this.motes.length < want) this.motes.push(this.newMote(true));
    if (this.motes.length > want) this.motes.length = want;
  };

  // ------------------------------------------------------------------------------------------ declarations (per frame)
  // a link for this frame. p0, p1: {x, y} CSS px. opt: {color, strength 0..1, n strands, out [dx, dy], inn [dx, dy]
  // (arrival direction), spread0, spread1 (px at the ends), bulge (px in the middle), width, alpha, glow, sink, sinkR,
  // rate (highlights per second, steady), colors (highlight colours, cycled), speed (highlight travel s)}
  Flows.prototype.link = function (key, p0, p1, opt) {
    var L = this.links[key];
    if (!L) L = this.links[key] = { key: key, s: 0, seed: hash(key), p0: p0, p1: p1, hot: 0, parts: [], acc: Math.random(), cp: null };
    L.p0 = p0; L.p1 = p1; L.opt = opt; L.want = clamp(opt.strength, 0, 1); L.seen = this.frame;
    L.rgb = rgbOf(opt.color);
    L.cols = opt.colors && opt.colors.length ? opt.colors.map(rgbOf) : null;
    return L;
  };
  // a seat's hub for this frame: where its workstreams fan out. level 0..1 (its work), n: workstreams leaving
  Flows.prototype.hub = function (key, p, color, level, n) {
    var H = this.hubs[key];
    if (!H) H = this.hubs[key] = { key: key, s: 0, lv: 0, ring: 0, spin: hash(key) * 6.28 };
    H.p = p; H.rgb = rgbOf(color); H.want = clamp(level, 0, 1); H.n = n || 0; H.seen = this.frame;
    return H;
  };

  // highlights along a link: n of them, spaced by `gap` s; opt: {colors: [rgb...] (cycled), size, dur, gap, trail}
  Flows.prototype.pulse = function (key, n, opt) {
    var L = this.links[key];
    if (!L) return;
    opt = opt || {};
    var now = performance.now() / 1000;
    var strands = (L.opt && L.opt.n) || 5;
    var cols = opt.colors ? opt.colors.map(rgbOf) : null;
    for (var i = 0; i < n; i++) {
      L.parts.push({
        i: Math.floor(Math.random() * strands), t0: now + (opt.delay || 0) + i * (opt.gap || 0.07) * (0.6 + Math.random() * 0.8),
        dur: (opt.dur || 1.25) * (0.8 + Math.random() * 0.4), size: (opt.size || 1) * (0.75 + Math.random() * 0.5),
        rgb: cols ? cols[i % cols.length] : null, trail: (opt.trail || 0.12) * (0.7 + Math.random() * 0.6)
      });
    }
    L.hot = Math.min(1, L.hot + 0.12 * n);
    if (L.parts.length > 240) L.parts.splice(0, L.parts.length - 240);
  };

  // a link that lives `dur` seconds between two moving points (functions returning {x, y} or null), with a burst of
  // highlights, optionally led by a bright lance; onArrive fires when the lance (the first highlights) reaches the end.
  // opt as for link + pulse, plus count, cometDur, lead (true: a lance), leadW, flare (power of the ignition on arrival,
  // 0: none), launchFlare, onArrive.
  Flows.prototype.flight = function (key, from, to, opt) {
    var now = performance.now() / 1000;
    this.flights = this.flights.filter(function (f) { return f.key !== key; });
    this.flights.push({ key: key, from: from, to: to, opt: opt, t0: now, dur: opt.dur || 3.2, fired: false, launched: false });
  };
  Flows.prototype.cancel = function (prefix) {
    this.flights = this.flights.filter(function (f) { return f.key.indexOf(prefix) !== 0; });
    this.impulses = this.impulses.filter(function (b) { return b.key.indexOf(prefix) !== 0; });
    // a cancelled flight's lance and light go with it (its link would otherwise fade with a frozen lance)
    for (var k in this.links) {
      if (k.indexOf(prefix) === 0) { var L = this.links[k]; L.lead = null; L.parts.length = 0; L.want = 0; }
    }
  };

  // a command: a bolt from `from` to `to` (functions returning {x, y} or null, read every frame; the target is eased so
  // a target that moves mid-flight bends the bolt rather than jumping; the target may carry inn: its arrival direction).
  // opt: {color, edit, inn [dx, dy], travel s, hub (the key of the hub it leaves: its shock ring), onArrive}
  Flows.prototype.impulse = function (key, from, to, opt) {
    var now = performance.now() / 1000;
    opt = opt || {};
    this.impulses = this.impulses.filter(function (b) { return b.key !== key; });
    this.impulses.push({ key: key, from: from, to: to, opt: opt, t0: now, travel: opt.travel || 0.62, rgb: rgbOf(opt.color),
      a: null, b: null, side: Math.random() < 0.5 ? -1 : 1, arrived: false, cp: new Array(8), launched: false });
  };

  // a hub's shock ring (a seat acting: a dispatch leaving it, a result coming home)
  Flows.prototype.ring = function (key) {
    var H = this.hubs[key];
    if (H) H.ring = 1;
  };

  // an ignition at a point: a ring per colour, a core, a horizontal streak and a spray of sparks
  Flows.prototype.flare = function (p, colors, power) {
    if (!p) return;
    var list = Array.isArray(colors) && colors.length && typeof colors[0] !== 'number' ? colors : [colors];
    var cols = list.map(rgbOf);
    power = power === undefined ? 1 : power;
    var now = performance.now() / 1000;
    this.flares.push({ x: p.x, y: p.y, t0: now, cols: cols, power: power, life: 0.7 + 0.9 * power });
    var n = Math.round(10 + 34 * power), S = this.S * (this.field && this.field.rail ? 0.50 : 1);
    for (var i = 0; i < n; i++) {
      var a = Math.random() * Math.PI * 2, v = (60 + Math.random() * 380 * power) * S;
      // a flatter spray (wider than tall): the anamorphic feel of the streak
      this.spark(p.x, p.y, Math.cos(a) * v * 1.35, Math.sin(a) * v * 0.75, cols[i % cols.length],
        0.5 + Math.random() * 0.9 * (0.5 + power), 0.6 + Math.random());
    }
    if (this.flares.length > 24) this.flares.shift();
  };
  Flows.prototype.spark = function (x, y, vx, vy, rgb, life, size) {
    this.sparks.push({ x: x, y: y, vx: vx, vy: vy, t0: performance.now() / 1000, life: life, rgb: rgb, size: size || 1 });
    if (this.sparks.length > 700) this.sparks.splice(0, this.sparks.length - 700);
  };

  // ------------------------------------------------------------------------------------------ geometry
  // control points of strand i of a link at time t
  function strandPts(L, i, t, out) {
    var o = L.opt, n = o.n || 5;
    var p0 = L.p0, p1 = L.p1;
    var dx = p1.x - p0.x, dy = p1.y - p0.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
    var nx = -dy / d, ny = dx / d;
    var f = n > 1 ? (i / (n - 1)) * 2 - 1 : 0;
    var j = Math.sin(L.seed * 40 + i * 2.3);                // a fixed per-strand irregularity
    var drift = Math.sin(t * 0.37 + L.seed * 12 + i * 1.7);  // a slow breathing of the bundle
    var s0 = (o.spread0 === undefined ? 3 : o.spread0) * f;
    var s1 = (o.spread1 === undefined ? 8 : o.spread1) * (f * 0.8 + j * 0.2);
    var bm = (o.bulge === undefined ? 16 : o.bulge) * (f * 0.75 + j * 0.35) * (1 + 0.22 * drift) + (o.bend || 0);
    var ox = o.out || [1, 0], ix = o.inn || [1, 0];
    var k1 = d * (o.k1 || 0.42), k2 = d * (o.k2 || 0.42);
    out[0] = p0.x + nx * s0; out[1] = p0.y + ny * s0;
    out[2] = p0.x + ox[0] * k1 + nx * bm; out[3] = p0.y + ox[1] * k1 + ny * bm;
    out[4] = p1.x - ix[0] * k2 + nx * bm * 0.8; out[5] = p1.y - ix[1] * k2 + ny * bm * 0.8;
    out[6] = p1.x + nx * s1; out[7] = p1.y + ny * s1;
    return out;
  }
  function bez(c, o, u, out) {
    var v = 1 - u, a = v * v * v, b = 3 * v * v * u, cc = 3 * v * u * u, e = u * u * u;
    out[0] = a * c[o] + b * c[o + 2] + cc * c[o + 4] + e * c[o + 6];
    out[1] = a * c[o + 1] + b * c[o + 3] + cc * c[o + 5] + e * c[o + 7];
    return out;
  }
  // a bolt's path (out horizontal from the hub, in along `inn`), bulging to one side
  function boltPts(a, b, inn, side, out) {
    var dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
    var nx = -dy / d, ny = dx / d, bm = side * d * 0.08;
    out[0] = a.x; out[1] = a.y;
    out[2] = a.x + d * 0.45 + nx * bm; out[3] = a.y + ny * bm;
    out[4] = b.x - inn[0] * d * 0.4 + nx * bm; out[5] = b.y - inn[1] * d * 0.4 + ny * bm;
    out[6] = b.x; out[7] = b.y;
    return out;
  }

  // Presentation: up the side, under the tabs and down the other side. Three joined cubics with horizontal
  // tangents at the two joins. Store the two travel fractions with the curve so heads, glows and strands all
  // take the same path. A nearby tab only needs one arc, curving away from the seat before turning back.
  var RIM = 22;
  function rimPts(c, q, a, b, route, rail, wave, f) {
    var reach = rail.reach, dx = b.x - a.x, w = Math.abs(dx), dir = dx < 0 ? -1 : 1;
    var fromTab = route === 'result', toTab = route === 'work';
    c[q] = a.x; c[q + 1] = a.y + 2 * f;
    if (toTab && dx < 1.45 * reach) {
      c[q + 2] = a.x + reach * (0.81 + 0.36 * wave);
      c[q + 3] = a.y + wave * 0.1 * reach;
      c[q + 4] = Math.max(a.x, b.x) + reach * (0.37 + 0.32 * wave);
      c[q + 5] = b.y + (dx < 0 ? 0.07 : 0.19) * (a.y - b.y);
      c[q + 6] = b.x + 3 * f; c[q + 7] = b.y;
      c[q + 20] = 1;
      return;
    }
    var offset = (fromTab ? -0.09 : 0.42) * rail.spread;
    var y = rail.y + offset, dy = rail.spread * wave;
    var left = Math.min(w * 0.32, reach * (fromTab ? 0.58 : 1.05));
    var right = Math.min(w * 0.32, reach * (toTab ? 0.55 : 1.05));
    var ax = a.x + dir * left, bx = b.x - dir * right;
    var ay = y + dy * 0.72 + (toTab ? 0.85 : -0.31) * rail.spread;
    var by = y + dy * 0.86 + (toTab ? -0.32 : 1.05) * rail.spread;
    c[q + 2] = a.x + dir * left * (fromTab ? 0.12 : 0.54 + wave * 0.25);
    c[q + 3] = fromTab ? a.y + (ay - a.y) * 0.83 : a.y + dy * 0.28;
    c[q + 4] = ax - dir * left * (fromTab ? 0.55 : 0.62 - wave * 0.16);
    c[q + 5] = ay;
    c[q + 6] = ax; c[q + 7] = ay;
    c[q + 8] = ax + (bx - ax) * (0.33 - 0.13 * wave); c[q + 9] = ay;
    c[q + 10] = bx - (bx - ax) * (0.33 + 0.13 * wave); c[q + 11] = by;
    c[q + 12] = bx; c[q + 13] = by;
    c[q + 14] = bx + dir * right * (toTab ? 0.55 : 0.66 - wave * 0.16);
    c[q + 15] = by;
    c[q + 16] = b.x - dir * right * (toTab ? 0.12 : 0.55 + wave * 0.25);
    c[q + 17] = toTab ? b.y + (by - b.y) * 0.83 : b.y + dy * 0.28;
    c[q + 18] = b.x + (toTab ? 3 * f : 0); c[q + 19] = b.y + (toTab ? 0 : 3 * f);
    var start = Math.hypot(left, ay - a.y), end = Math.hypot(right, by - b.y);
    var length = start + Math.hypot(bx - ax, by - ay) + end || 1;
    c[q + 20] = start / length; c[q + 21] = 1 - end / length;
  }
  function sample(c, q, u, out, stride) {
    if (stride === RIM) {
      var t0 = c[q + 20], t1 = c[q + 21];
      if (u <= t0) u /= t0 || 1;
      else if (u < t1) { u = (u - t0) / (t1 - t0); q += 6; }
      else { u = (u - t1) / (1 - t1 || 1); q += 12; }
    }
    return bez(c, q, u, out);
  }
  function trace(g, c, q, stride) {
    g.moveTo(c[q], c[q + 1]);
    var end = q + (stride === RIM && c[q + 20] < 1 ? 18 : 6);
    for (; q < end; q += 6) g.bezierCurveTo(c[q + 2], c[q + 3], c[q + 4], c[q + 5], c[q + 6], c[q + 7]);
  }

  var C = new Array(8), P = [0, 0], Q = [0, 0];

  // ------------------------------------------------------------------------------------------ frame
  Flows.prototype.draw = function (t, dt, gain) {
    if (this.quiet) return this.carry(t);
    this.cleared = false;
    var g = this.ctx;
    this.gain = gain === undefined ? 1 : gain;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalCompositeOperation = 'source-over';
    g.clearRect(0, 0, this.cv.width, this.cv.height);
    g.globalCompositeOperation = TH.blend;
    g.lineCap = 'round'; g.lineJoin = 'round';
    this.runFlights(t);
    this.drawMotes(t, dt);
    // links: bundle, then their highlights
    var nLinks = 0, nParts = 0;
    for (var k in this.links) {
      var L = this.links[k];
      if (L.seen !== this.frame) { L.want = 0; if (L.stride === RIM) L.lead = null; }
      var fall = this.field && this.field.rail ? 5.2 : 1.4;
      L.s = approach(L.s, L.want, L.want > L.s ? 3.2 : fall, dt);
      L.hot = Math.max(0, L.hot - dt * 0.8);
      if (L.s < 0.004 && L.seen !== this.frame && !L.parts.length) { delete this.links[k]; continue; }
      this.emit(L, t, dt);
      if (L.s < 0.004 && !L.parts.length) continue;
      nLinks++;
      this.prepare(L, t);
      if (L.s >= 0.004) this.drawLink(L);
      nParts += this.drawParts(L, t);
    }
    this.drawHubs(dt);
    this.drawImpulses(t, dt);
    this.drawFlares(t);
    this.drawSparks(t, dt);
    g.globalCompositeOperation = 'source-over';
    g.globalAlpha = 1;
    this.frame++;
    this.stats = { links: nLinks, comets: nParts, flights: this.flights.length, impulses: this.impulses.length,
      sparks: this.sparks.length, motes: this.motes.length };
  };

  // quiet: the canvas is cleared once and nothing is drawn; flights still land and bolts still arrive at the end of
  // their travel (their onArrive fires as when drawn), the rest (links, highlights, flares, sparks) is dropped
  Flows.prototype.carry = function (t) {
    if (!this.cleared) {
      this.ctx.setTransform(1, 0, 0, 1, 0, 0);
      this.ctx.clearRect(0, 0, this.cv.width, this.cv.height);
      this.cleared = true;
    }
    this.runFlights(t);
    this.impulses = this.impulses.filter(function (B) {
      if (t - B.t0 < B.travel) return true;
      if (!B.arrived) { B.arrived = true; if (B.opt.onArrive) B.opt.onArrive(); }
      return false;
    });
    this.links = Object.create(null);
    this.flares = [];
    this.sparks = [];
    this.frame++;
    this.stats = { links: 0, comets: 0, flights: this.flights.length, impulses: this.impulses.length, sparks: 0,
      motes: this.motes.length };
  };

  // flights declare their links (a flight may start another on arrival: it joins the list after this pass)
  Flows.prototype.runFlights = function (t) {
    var self = this, running = this.flights;
    this.flights = [];
    var kept = running.filter(function (f) {
      var u = (t - f.t0) / f.dur, o = f.opt;
      var cd = o.cometDur || 1.15;
      if (u >= 1) {
        // a flight that ran out unseen (hidden page, endpoint off screen) still delivers what it carried
        if (!f.fired) { f.fired = true; if (o.onArrive) o.onArrive(); }
        return false;
      }
      var a = f.from(), b = f.to();
      if (!a || !b) return true;
      var env = clamp(u / 0.08, 0, 1) * clamp((1 - u) / 0.35, 0, 1);
      // flights cross the screen: in a close-up they thin out (the bench owns the frame)
      var lo = Object.assign({}, o, { strength: (o.strength || 0.7) * env * (1 - 0.7 * self.k) });
      // Let the body fade behind the head; the last particles and delivery clock remain independent.
      if (self.field && self.field.rail) lo.strength *= clamp((1.35 - (t - f.t0) / cd) * 2.6, 0, 1);
      var L = self.link(f.key, a, b, lo);
      if (!f.launched) {
        f.launched = true;
        self.pulse(f.key, o.count || 12, { colors: o.colors, gap: o.gap || 0.045, dur: cd, size: o.size || 1.2, trail: o.trail || 0.16 });
        if (o.launchFlare) self.flare(a, o.colors || [o.color], o.launchFlare);
      }
      // the lance: a bright head that leads the burst and arrives first
      var lu = (t - f.t0) / (cd * 0.92);
      L.lead = o.lead && lu < 1 ? { e: easeOut(clamp(lu, 0, 1), 1.6), rgb: rgbOf(o.color), w: o.leadW || 1,
        cols: o.colors ? o.colors.map(rgbOf) : null } : null;
      if (!f.fired && lu >= 1) {
        f.fired = true;
        if (o.flare) self.flare(b, o.colors || [o.color], o.flare);
        if (o.onArrive) o.onArrive();
      }
      return true;
    });
    this.flights = kept.concat(this.flights);
  };

  // steady highlights at the link's rate (the gaps vary at random, so the density breathes)
  Flows.prototype.emit = function (L, t, dt) {
    var r = L.seen === this.frame ? (L.opt.rate || 0) * L.s : 0;
    if (r <= 0) return;
    L.acc += r * dt * (0.4 + 1.2 * Math.random());
    var n = (L.opt && L.opt.n) || 5;
    while (L.acc >= 1) {
      L.acc -= 1;
      L.parts.push({ i: Math.floor(Math.random() * n), t0: t - Math.random() * dt, dur: (L.opt.speed || 1.4) * (0.75 + Math.random() * 0.5),
        size: (L.opt.psize || 0.85) * (0.7 + Math.random() * 0.5), rgb: L.cols ? L.cols[Math.floor(Math.random() * L.cols.length)] : null,
        trail: (L.opt.ptrail || 0.09) * (0.7 + Math.random() * 0.7) });
    }
    if (L.parts.length > 240) L.parts.splice(0, L.parts.length - 240);
  };

  // this frame's control points of every strand (the bundle and its highlights share them)
  Flows.prototype.prepare = function (L, t) {
    var n = (L.opt && L.opt.n) || 5;
    var rail = L.opt.route && this.field && this.field.rail;
    var stride = L.stride = rail ? RIM : 8;
    // Long tab-to-card trips need short tails to stay legible as moving particles around the turns.
    if (rail) {
      var travel = Math.abs(L.p1.x - L.p0.x) + Math.abs(L.p0.y - rail.y) + Math.abs(L.p1.y - rail.y);
      L.maxTrail = (L.opt.route === 'result' ? 58 : 82) * this.S / (travel || 1);
    }
    if (!L.cp || L.cp.length !== n * stride) L.cp = new Float32Array(n * stride);
    for (var i = 0; i < n; i++) {
      if (rail) {
        var f = n > 1 ? 2 * i / (n - 1) - 1 : 0;
        var wave = 0.78 * f + 0.27 * Math.sin(L.seed * 40 + i * 2.3) + 0.13 * Math.sin(t * 0.37 + L.seed * 12 + i * 1.7);
        rimPts(L.cp, i * stride, L.p0, L.p1, L.opt.route, rail, wave, f);
      } else {
        strandPts(L, i, t, C);
        for (var j = 0; j < 8; j++) L.cp[i * 8 + j] = C[j];
      }
    }
  };

  Flows.prototype.drawLink = function (L) {
    var g = this.ctx, o = L.opt, n = o.n || 5, rgb = ink(L.rgb), cp = L.cp, S = this.S;
    var a = L.s * this.gain * (o.alpha || 0.16) * (1 + 0.8 * L.hot);
    if (L.stride === RIM) a *= o.route === 'work' ? 1.04 : o.route === 'result' ? 0.50 : 0.65;
    if (a < 0.002) return;
    // the bundle's body: a wide faint stroke along its middle (the glow of many strands)
    if (o.glow !== false) {
      var mid = Math.floor((n - 1) / 2) * L.stride;
      var gb = g.createLinearGradient(L.p0.x, L.p0.y, L.p1.x, L.p1.y);
      gb.addColorStop(0, rgba(rgb, 0));
      gb.addColorStop(0.35, rgba(rgb, a * 0.16));
      gb.addColorStop(0.75, rgba(rgb, a * 0.2));
      gb.addColorStop(1, rgba(rgb, a * 0.08));
      g.strokeStyle = gb;
      g.lineWidth = Math.max(8, (o.bulge || 16) * 1.1) * S;
      g.beginPath(); trace(g, cp, mid, L.stride); g.stroke();
    }
    // the strands: one path
    var grad = g.createLinearGradient(L.p0.x, L.p0.y, L.p1.x, L.p1.y);
    grad.addColorStop(0, rgba(rgb, a * 0.9));
    grad.addColorStop(0.3, rgba(rgb, a * 0.65));
    grad.addColorStop(0.75, rgba(rgb, a));
    grad.addColorStop(1, rgba(rgb, a * (o.endFade === undefined ? 0.7 : o.endFade)));
    g.strokeStyle = grad;
    g.lineWidth = (o.width || 0.8) * Math.max(0.8, S);
    g.beginPath();
    for (var i = 0; i < n; i++) trace(g, cp, i * L.stride, L.stride);
    g.stroke();
    // a lance leads the flight: the bundle burns behind it
    if (L.lead) this.drawLance(L, L.lead);
    // where the strands converge: a glow that warms with arriving light
    if (o.sink !== false) {
      var r = (10 + 26 * L.hot + (o.sinkR || 0)) * S;
      g.globalAlpha = glowA(L.s * this.gain * (0.35 + 0.65 * L.hot));
      g.drawImage(sprite(rgb), L.p1.x - r, L.p1.y - r, 2 * r, 2 * r);
      g.globalAlpha = 1;
    }
  };

  // the lance of a flight: a thick bright run of the middle strands behind its head, and the head itself
  Flows.prototype.drawLance = function (L, ld) {
    var g = this.ctx, n = L.opt.n || 5, cp = L.cp, S = this.S, e = ld.e, rgb = ink(ld.rgb);
    var vis = Math.max(L.s, 0.5) * this.gain * (1 - 0.6 * this.k);
    var tail = Math.max(0, e - (L.stride === RIM ? 0.16 : 0.42)), N = L.stride === RIM ? 24 : 16;
    var mids = [Math.floor((n - 1) / 2)];
    if (n > 3) { mids.push(Math.max(0, mids[0] - 2)); mids.push(Math.min(n - 1, mids[0] + 2)); }
    sample(cp, mids[0] * L.stride, tail, P, L.stride); var tx = P[0], ty = P[1];
    sample(cp, mids[0] * L.stride, e, Q, L.stride); var hx = Q[0], hy = Q[1];
    var passes = [[9 * S * ld.w, 0.12, rgb], [3.2 * S * ld.w, 0.5, rgb], [1.3 * S * ld.w, 0.9, hot(rgb, 0.6)]];
    for (var p = 0; p < passes.length; p++) {
      var gr = g.createLinearGradient(tx, ty, hx, hy);
      gr.addColorStop(0, rgba(passes[p][2], 0));
      gr.addColorStop(1, rgba(passes[p][2], passes[p][1] * vis));
      g.strokeStyle = gr;
      g.lineWidth = passes[p][0];
      g.beginPath();
      for (var m = 0; m < (p === 1 ? mids.length : 1); m++) {
        var o = mids[m] * L.stride;
        for (var k = 0; k <= N; k++) {
          sample(cp, o, tail + (e - tail) * k / N, P, L.stride);
          if (k) g.lineTo(P[0], P[1]); else g.moveTo(P[0], P[1]);
        }
      }
      g.stroke();
    }
    var r = 26 * S * ld.w;
    g.globalAlpha = glowA(vis);
    g.drawImage(sprite(rgb), hx - r, hy - r, 2 * r, 2 * r);
    g.drawImage(sprite(hot(rgb, 0.5)), hx - r * 0.4, hy - r * 0.4, r * 0.8, r * 0.8);
    g.globalAlpha = 1;
    // the lance sheds a few sparks
    if (Math.random() < 0.7) {
      var sc = ld.cols ? ld.cols[Math.floor(Math.random() * ld.cols.length)] : ld.rgb;
      this.spark(hx, hy, (hx - tx) * 0.15 + (Math.random() - 0.5) * 90 * S, (hy - ty) * 0.15 + (Math.random() - 0.5) * 90 * S,
        sc, 0.35 + Math.random() * 0.4, 0.8);
    }
  };

  // the moving highlights of a link, batched by colour and brightness: a soft wide streak, a bright thin streak, a core
  Flows.prototype.drawParts = function (L, t) {
    var g = this.ctx, cp = L.cp, n = (L.opt && L.opt.n) || 5, S = this.S, live = 0;
    var parts = L.parts, keep = [];
    var base = Math.max(L.s, 0.35 * (1 - 0.7 * this.k)) * this.gain;
    var groups = Object.create(null), order = [];
    for (var j = 0; j < parts.length; j++) {
      var c = parts[j];
      var u = (t - c.t0) / c.dur;
      if (u < 0) { keep.push(c); continue; }
      if (u >= 1) {
        L.hot = Math.min(1, L.hot + 0.04);
        // where the light lands it throws up a cloud of sparks
        if (L.opt.sparkle && Math.random() < L.opt.sparkle * base) {
          var sa = Math.random() * Math.PI * 2, sv = (40 + Math.random() * 140) * S;
          this.spark(L.p1.x, L.p1.y, Math.cos(sa) * sv, Math.sin(sa) * sv, c.rgb || L.rgb, 0.4 + Math.random() * 0.6, 0.7);
        }
        continue;
      }
      keep.push(c);
      var e = u * 0.75 + easeOut(u, 2) * 0.25;
      var fade = clamp(u / 0.08, 0, 1) * clamp((1 - u) / 0.1, 0, 1);
      var vis = base * fade;
      if (vis < 0.02) continue;
      var si = (c.i % n) * L.stride;
      var tl = Math.max(0, e - (L.stride === RIM ? Math.min(c.trail, L.maxTrail * c.size) : c.trail));
      sample(cp, si, tl, P, L.stride); var tx = P[0], ty = P[1];
      sample(cp, si, (tl + e) / 2, P, L.stride); var mx = P[0], my = P[1];
      sample(cp, si, e, P, L.stride);
      var rgb = c.rgb || L.rgb;
      var hi = vis > 0.55;
      var gk = rgb[0] + ',' + rgb[1] + ',' + rgb[2] + (hi ? 'h' : 'l');
      var gr = groups[gk];
      if (!gr) { gr = groups[gk] = { rgb: rgb, vis: hi ? 0.85 : 0.4, pts: [] }; order.push(gk); }
      gr.pts.push(tx, ty, mx, my, P[0], P[1], c.size);
      live++;
    }
    L.parts = keep;
    for (var oi = 0; oi < order.length; oi++) {
      var G = groups[order[oi]], pts = G.pts, v = G.vis * (1 + 0.25 * L.hot), i, prgb = ink(G.rgb);
      // soft body
      g.strokeStyle = rgba(prgb, 0.16 * v);
      g.lineWidth = 4.2 * S;
      g.beginPath();
      for (i = 0; i < pts.length; i += 7) {
        g.moveTo(pts[i + 2], pts[i + 3]);
        if (L.stride === RIM) g.quadraticCurveTo(pts[i + 2] + (pts[i + 4] - pts[i]) / 4,
          pts[i + 3] + (pts[i + 5] - pts[i + 1]) / 4, pts[i + 4], pts[i + 5]);
        else g.lineTo(pts[i + 4], pts[i + 5]);
      }
      g.stroke();
      // the streak
      g.strokeStyle = rgba(prgb, (L.stride === RIM && L.opt.route === 'result' ? 0.48 : 0.7) * v);
      g.lineWidth = 1.25 * Math.max(0.8, S);
      g.beginPath();
      for (i = 0; i < pts.length; i += 7) {
        g.moveTo(pts[i], pts[i + 1]);
        // Fit one quadratic through the three samples so a moving tail never takes a sharp corner.
        if (L.stride === RIM) g.quadraticCurveTo(2 * pts[i + 2] - (pts[i] + pts[i + 4]) / 2,
          2 * pts[i + 3] - (pts[i + 1] + pts[i + 5]) / 2, pts[i + 4], pts[i + 5]);
        else { g.lineTo(pts[i + 2], pts[i + 3]); g.lineTo(pts[i + 4], pts[i + 5]); }
      }
      g.stroke();
      // a few heads carry a glow
      if (L.opt.pglow) {
        var spr = sprite(prgb), gr2 = L.opt.pglow * S * (L.stride === RIM ? 1.32 : 1);
        g.globalAlpha = glowA(0.8 * v);
        for (i = 0; i < pts.length; i += 21) g.drawImage(spr, pts[i + 4] - gr2, pts[i + 5] - gr2, 2 * gr2, 2 * gr2);
        g.globalAlpha = 1;
      }
      // hot heads
      g.fillStyle = rgba(hot(prgb, 0.65), Math.min(1, 1.1 * v));
      g.beginPath();
      for (i = 0; i < pts.length; i += 7) {
        var r = 1.25 * pts[i + 6] * Math.max(0.8, S);
        g.rect(pts[i + 4] - r, pts[i + 5] - r, 2 * r, 2 * r);
      }
      g.fill();
    }
    return live;
  };

  // ------------------------------------------------------------------------------------------ hubs
  Flows.prototype.drawHubs = function (dt) {
    var g = this.ctx, S = this.S;
    for (var k in this.hubs) {
      var H = this.hubs[k];
      if (H.seen !== this.frame) H.want = -1;
      H.s = approach(H.s, H.want < 0 ? 0 : 1, H.want < 0 ? 1.5 : 3, dt);
      H.lv = approach(H.lv, Math.max(0, H.want), 2.5, dt);
      H.ring = Math.max(0, H.ring - dt * 1.4);
      if (H.s < 0.01 && H.want < 0) { delete this.hubs[k]; continue; }
      var x = H.p.x, y = H.p.y, a = H.s * this.gain, lv = H.lv, hrgb = ink(H.rgb);
      H.spin += dt * (0.4 + 3.2 * lv);
      // the glow
      var r = (11 + 16 * lv + 22 * H.ring) * S;
      g.globalAlpha = glowA(a * (0.45 + 0.55 * lv + 0.6 * H.ring));
      g.drawImage(sprite(hrgb), x - r, y - r, 2 * r, 2 * r);
      g.globalAlpha = 1;
      // two arcs turning with the seat's work, a third ring for a fan-out
      g.strokeStyle = rgba(hrgb, a * (0.35 + 0.5 * lv));
      g.lineWidth = 1.2 * Math.max(0.8, S);
      var rr = 7.5 * S;
      g.beginPath();
      g.arc(x, y, rr, H.spin, H.spin + 1.7);
      g.moveTo(x + rr * Math.cos(H.spin + Math.PI), y + rr * Math.sin(H.spin + Math.PI));
      g.arc(x, y, rr, H.spin + Math.PI, H.spin + Math.PI + 1.7);
      if (H.n > 1) {
        var r2 = rr + 4 * S, a0 = -H.spin * 0.6;
        g.moveTo(x + r2 * Math.cos(a0), y + r2 * Math.sin(a0));
        g.arc(x, y, r2, a0, a0 + 0.9 + 0.5 * H.n);
      }
      g.stroke();
      // the core
      g.fillStyle = rgba(hot(hrgb, 0.5), a * (0.6 + 0.4 * lv));
      g.beginPath(); g.arc(x, y, 2.2 * S, 0, Math.PI * 2); g.fill();
      // the dispatch shock
      if (H.ring > 0) {
        var u = 1 - H.ring;
        g.strokeStyle = rgba(hot(hrgb, 0.3), a * H.ring * 0.9);
        g.lineWidth = 2 * S * H.ring + 0.6;
        g.beginPath(); g.arc(x, y, (8 + 60 * easeOut(u, 2.5)) * S, 0, Math.PI * 2); g.stroke();
      }
    }
  };

  // ------------------------------------------------------------------------------------------ impulses
  Flows.prototype.drawImpulses = function (t, dt) {
    var g = this.ctx, S = this.S, self = this;
    var vk = 1 - 0.35 * this.k;
    this.impulses = this.impulses.filter(function (B) {
      var tau = t - B.t0, o = B.opt;
      if (tau > B.travel + 1.1) return false;
      var a = B.from(), b = B.to();
      if (a) B.a = { x: a.x, y: a.y };
      if (b) {
        if (b.inn) B.inn = b.inn;
        if (!B.b) B.b = { x: b.x, y: b.y };
        else { B.b.x = approach(B.b.x, b.x, 9, dt); B.b.y = approach(B.b.y, b.y, 9, dt); }
      }
      if (!B.a || !B.b) return true;
      if (!B.launched) {
        B.launched = true;
        var H = o.hub && self.hubs[o.hub];
        if (H) H.ring = 1;
        else self.flare(B.a, B.rgb, 0.25);
      }
      var rail = self.field && self.field.rail, stride = rail ? RIM : 8, cp = B.cp;
      if (rail) rimPts(cp, 0, B.a, B.b, 'work', rail, B.side * 0.26, 0);
      else boltPts(B.a, B.b, B.inn || o.inn || [1, 0], B.side, cp);
      var u = clamp(tau / B.travel, 0, 1), e = easeOut(u, 1.7);
      var rgb = ink(B.rgb), core = o.edit ? ink([255, 226, 178]) : hot(rgb, 0.7);
      // after the head passes the whole path glows and fades
      var after = tau > B.travel ? Math.exp(-(tau - B.travel) * 2.6) : 0;
      if (after > 0.02) {
        g.strokeStyle = rgba(rgb, 0.5 * after * vk);
        g.lineWidth = 1.6 * S + 4 * S * after;
        g.beginPath(); trace(g, cp, 0, stride); g.stroke();
      }
      if (u < 1) {
        // the leader: the whole path flickers in ahead of the head
        g.strokeStyle = rgba(rgb, (0.1 + 0.12 * Math.random()) * (1 - u) * vk);
        g.lineWidth = Math.max(0.8, S);
        g.beginPath(); trace(g, cp, 0, stride); g.stroke();
        var tail = Math.max(0, e - (rail ? 0.3 : 0.55)), N = rail ? 36 : 20;
        sample(cp, 0, tail, P, stride); var tx = P[0], ty = P[1];
        sample(cp, 0, e, Q, stride); var hx = Q[0], hy = Q[1];
        var passes = [[30 * S, 0.24, rgb], [9 * S, 0.7, rgb], [3.2 * S, 1, core]];
        for (var p = 0; p < 3; p++) {
          var gr = g.createLinearGradient(tx, ty, hx, hy);
          gr.addColorStop(0, rgba(passes[p][2], 0));
          gr.addColorStop(0.7, rgba(passes[p][2], passes[p][1] * 0.5 * vk));
          gr.addColorStop(1, rgba(passes[p][2], passes[p][1] * vk));
          g.strokeStyle = gr;
          g.lineWidth = passes[p][0];
          g.beginPath();
          for (var kk = 0; kk <= N; kk++) {
            sample(cp, 0, tail + (e - tail) * kk / N, P, stride);
            // an edit's bolt crackles: a small lateral jitter on the bright passes
            var jx = 0, jy = 0;
            if (o.edit && p > 0 && kk > 0 && kk < N) { jx = (Math.random() - 0.5) * 5 * S; jy = (Math.random() - 0.5) * 5 * S; }
            if (kk) g.lineTo(P[0] + jx, P[1] + jy); else g.moveTo(P[0], P[1]);
          }
          g.stroke();
        }
        var r = 52 * S;
        g.globalAlpha = glowA(vk);
        g.drawImage(sprite(rgb), hx - r, hy - r, 2 * r, 2 * r);
        g.drawImage(sprite(core), hx - r * 0.4, hy - r * 0.4, r * 0.8, r * 0.8);
        g.globalAlpha = 1;
        // the bolt sheds sparks and pushes the motes aside
        for (var s = 0; s < 2; s++) {
          var ang = Math.random() * Math.PI * 2, sv = (40 + Math.random() * 120) * S;
          self.spark(hx, hy, Math.cos(ang) * sv, Math.sin(ang) * sv, Math.random() < 0.4 && o.edit ? [255, 226, 178] : B.rgb, 0.3 + Math.random() * 0.5, 0.9);
        }
        self.push(hx, hy, 90 * S, 260 * S);
      } else if (!B.arrived) {
        B.arrived = true;
        self.flare(B.b, o.edit ? [B.rgb, [255, 226, 178]] : B.rgb, o.edit ? 0.55 : 0.45);
        if (o.onArrive) o.onArrive();
      }
      return true;
    });
  };

  // ------------------------------------------------------------------------------------------ flares + sparks
  Flows.prototype.drawFlares = function (t) {
    var g = this.ctx, rail = this.field && this.field.rail, S = this.S * (rail ? 0.47 : 1), vk = 1 - 0.3 * this.k;
    this.flares = this.flares.filter(function (F) {
      var u = (t - F.t0) / F.life;
      if (u >= 1) return false;
      if (u < 0) return true;
      var p = F.power, a = (1 - u) * vk;
      var c0 = ink(F.cols[0]);
      // the core
      var r = (20 + 70 * p) * S * (0.6 + 0.8 * easeOut(clamp(u * 3, 0, 1), 2));
      g.globalAlpha = glowA(a * a * 1.2);
      g.drawImage(sprite(c0), F.x - r, F.y - r, 2 * r, 2 * r);
      g.drawImage(sprite(hot(c0, 0.6)), F.x - r * 0.3, F.y - r * 0.3, r * 0.6, r * 0.6);
      g.globalAlpha = 1;
      // the ring(s): one per colour, staggered
      for (var i = 0; i < F.cols.length; i++) {
        var ui = clamp(u * 1.5 - i * 0.08, 0, 1);
        if (ui <= 0 || ui >= 1) continue;
        g.strokeStyle = rgba(ink(F.cols[i]), (1 - ui) * 0.8 * vk);
        g.lineWidth = (2.6 * (1 - ui) + 0.6) * S;
        g.beginPath(); g.arc(F.x, F.y, (10 + 110 * p) * S * easeOut(ui, 3), 0, Math.PI * 2); g.stroke();
      }
      // the streak: a thin horizontal line of light through the point (the anamorphic flare of a lens)
      var len = (80 + (rail ? 78 : 320) * p) * S * (0.5 + 0.5 * easeOut(clamp(u * 2.5, 0, 1), 2));
      var sg = g.createLinearGradient(F.x - len, F.y, F.x + len, F.y);
      sg.addColorStop(0, rgba(c0, 0));
      sg.addColorStop(0.5, rgba(hot(c0, 0.5), a * 0.9));
      sg.addColorStop(1, rgba(c0, 0));
      g.strokeStyle = sg;
      g.lineWidth = (1.2 + 2.5 * p * (1 - u)) * S;
      g.beginPath(); g.moveTo(F.x - len, F.y); g.lineTo(F.x + len, F.y); g.stroke();
      return true;
    });
  };

  Flows.prototype.drawSparks = function (t, dt) {
    var g = this.ctx, S = this.S, groups = Object.create(null), order = [];
    var damp = Math.exp(-2.4 * dt), vk = 1 - 0.3 * this.k;
    this.sparks = this.sparks.filter(function (p) {
      var u = (t - p.t0) / p.life;
      if (u >= 1) return false;
      p.x += p.vx * dt; p.y += p.vy * dt;
      p.vx *= damp; p.vy *= damp; p.vy += 14 * dt;
      var key = p.rgb[0] + ',' + p.rgb[1] + ',' + p.rgb[2] + (u < 0.5 ? 'h' : 'l');
      var G = groups[key];
      if (!G) { G = groups[key] = { rgb: p.rgb, a: u < 0.5 ? 0.95 : 0.45, pts: [] }; order.push(key); }
      // a streak along the motion
      var len = 0.035 + 0.02 * p.size;
      G.pts.push(p.x - p.vx * len, p.y - p.vy * len, p.x, p.y);
      return true;
    });
    g.lineWidth = 1.3 * Math.max(0.8, S);
    for (var i = 0; i < order.length; i++) {
      var G = groups[order[i]], pts = G.pts;
      g.strokeStyle = rgba(hot(ink(G.rgb), 0.35), G.a * vk);
      g.beginPath();
      for (var j = 0; j < pts.length; j += 4) { g.moveTo(pts[j], pts[j + 1]); g.lineTo(pts[j + 2] + 0.5, pts[j + 3] + 0.5); }
      g.stroke();
    }
  };

  // ------------------------------------------------------------------------------------------ the field of motes
  Flows.prototype.newMote = function (anywhere) {
    return { x: anywhere ? Math.random() * this.W : -10 - Math.random() * 40, y: Math.random() * this.H, vx: 0, vy: 0,
      ph: Math.random() * 6.28, sp: 0.5 + Math.random(), z: Math.random(), tint: Math.random() < 0.38 ? Math.random() : -1 };
  };
  // a passing bolt shoves the motes aside
  Flows.prototype.push = function (x, y, R, f) {
    var R2 = R * R, ms = this.motes;
    for (var i = 0; i < ms.length; i++) {
      var m = ms[i], dx = m.x - x, dy = m.y - y, d2 = dx * dx + dy * dy;
      if (d2 > R2 || d2 < 1) continue;
      var d = Math.sqrt(d2), k = (1 - d / R) * f / d;
      m.vx += dx * k; m.vy += dy * k;
    }
  };
  // long faint filaments across the open stage, slowly undulating, a highlight now and then running along them
  Flows.prototype.drawFilaments = function (t, x0, x1, vis) {
    var g = this.ctx, H = this.H, S = this.S, act = this.activity, tints = this.tints, n = 5;
    var span = x1 - x0, bench = this.bench;
    if (span < 200) return;
    var rail = this.field && this.field.rail;
    if (rail) {
      vis *= act;
      if (vis < 0.01) return;
    }
    // with a bench on screen they bow around it: half above, half below its line
    var by = null;
    if (bench && !rail) {
      var sl = (bench.b.y - bench.a.y) / ((bench.b.x - bench.a.x) || 1e-6);
      sl = clamp(sl, -1.5, 1.5);
      by = function (x, side, off) { return bench.a.y + sl * (x - bench.a.x) + side * (bench.r * 1.3 + off); };
    }
    g.lineWidth = Math.max(0.8, S * 0.9);
    for (var i = 0; i < n; i++) {
      var ph = i * 1.93, w = Math.sin(t * 0.05 + ph);
      var y0 = H * (0.18 + 0.66 * ((i * 0.37) % 1)), y1 = H * (0.15 + 0.7 * ((i * 0.61 + 0.3) % 1));
      var c1 = H * (0.5 + 0.45 * Math.sin(t * 0.07 + ph * 1.3)), c2 = H * (0.5 + 0.45 * Math.cos(t * 0.06 + ph * 0.7));
      var rgb = ink(tints.length && i % 2 ? tints[i % tints.length] : NEUTRAL);
      var a = (0.06 + 0.06 * act) * vis * (0.6 + 0.4 * w);
      C[0] = x0 - 30; C[1] = y0; C[2] = x0 + span * 0.35; C[3] = c1; C[4] = x0 + span * 0.65; C[5] = c2; C[6] = x1 + 30; C[7] = y1;
      if (rail) {
        var band = rail.y + rail.spread * (i * 0.33 - 0.6);
        C[1] = band + 9 * S * w; C[3] = band + 19 * S * Math.sin(t * 0.07 + ph);
        C[5] = band + 20 * S * Math.cos(t * 0.06 + ph); C[7] = band - 10 * S * w;
      } else if (by) {
        var side = i % 2 ? -1 : 1, off = (16 + 52 * (i >> 1)) * S;
        C[1] = by(C[0], side, off * 2.2 + 60 * S * w);
        C[3] = by(C[2], side, Math.max(0, off * 0.8 + 110 * S * Math.sin(t * 0.07 + ph * 1.3)));
        C[5] = by(C[4], side, Math.max(0, off * 1.4 + 120 * S * Math.cos(t * 0.06 + ph * 0.7)));
        C[7] = by(C[6], side, off * 0.5 + 90 * S * (1 + Math.sin(t * 0.04 + ph)));
      }
      var lo = 60 * S, hi = (this.field && this.field.y1 ? this.field.y1 : H) - 30 * S;
      C[1] = clamp(C[1], lo, hi); C[3] = clamp(C[3], lo, hi); C[5] = clamp(C[5], lo, hi); C[7] = clamp(C[7], lo, hi);
      var gr = g.createLinearGradient(C[0], 0, C[6], 0);
      gr.addColorStop(0, rgba(rgb, 0)); gr.addColorStop(0.2, rgba(rgb, a)); gr.addColorStop(0.8, rgba(rgb, a)); gr.addColorStop(1, rgba(rgb, 0));
      g.strokeStyle = gr;
      g.beginPath(); g.moveTo(C[0], C[1]); g.bezierCurveTo(C[2], C[3], C[4], C[5], C[6], C[7]); g.stroke();
      // a slow highlight along it (one per filament, at its own pace; faster and brighter with the work)
      var u = (this.fph + i * 0.29) % 1;
      if (u > 0.08 && u < 0.92) {
        var C8 = [C[0], C[1], C[2], C[3], C[4], C[5], C[6], C[7]];
        bez(C8, 0, u - 0.05, P); var tx = P[0], ty = P[1];
        bez(C8, 0, u, Q);
        var hg = g.createLinearGradient(tx, ty, Q[0], Q[1]);
        hg.addColorStop(0, rgba(rgb, 0)); hg.addColorStop(1, rgba(hot(rgb, 0.3), (0.25 + 0.35 * act) * vis));
        g.strokeStyle = hg;
        g.beginPath(); g.moveTo(tx, ty);
        for (var k = 1; k <= 6; k++) { bez(C8, 0, u - 0.05 + 0.05 * k / 6, P); g.lineTo(P[0], P[1]); }
        g.stroke();
      }
    }
  };

  Flows.prototype.drawMotes = function (t, dt) {
    var g = this.ctx, W = this.W, H = this.H, S = this.S, ms = this.motes;
    var act = this.activity, tints = this.tints, bench = this.bench, field = this.field;
    var vis = this.gain * (0.85 + 0.35 * act) * (1 - 0.7 * this.k);
    if (vis < 0.02) return;
    var speed = (12 + 46 * act) * S, relax = 1 - Math.exp(-1.5 * dt);
    var groups = Object.create(null), order = [];
    var bx = 0, by = 0, bdx = 0, bdy = 0, bl2 = 1, br = 0;
    if (bench) { bx = bench.a.x; by = bench.a.y; bdx = bench.b.x - bx; bdy = bench.b.y - by; bl2 = bdx * bdx + bdy * bdy || 1; br = bench.r; }
    // the open stage between the panels (where the field is at full strength; it thins out over the panels)
    var x0 = field ? field.x0 : W * 0.15, x1 = field ? field.x1 : W * 0.85, ramp = 60 * S;
    var y1 = field && field.y1 ? field.y1 : H;
    var len = 0.1 + 0.16 * act, glints = [];
    this.fph = (this.fph || 0) + dt * (0.035 + 0.05 * act);
    this.drawFilaments(t, x0, x1, vis);
    for (var i = 0; i < ms.length; i++) {
      var m = ms[i];
      // the field: a drift from the seats towards the results, meandering in slow waves, faster with the work
      var fx = speed * m.sp * (0.6 + 0.4 * Math.sin(m.y * 0.006 + t * 0.21 + m.ph));
      var fy = speed * m.sp * 0.3 * Math.sin(m.x * 0.0047 - t * 0.17 + m.ph * 0.3);
      var a = 1;
      if (bench) {
        // it parts around the bench like water around a stone, and the motes fade as they near it
        var u = clamp(((m.x - bx) * bdx + (m.y - by) * bdy) / bl2, 0, 1);
        var ex = m.x - (bx + bdx * u), ey = m.y - (by + bdy * u), d = Math.sqrt(ex * ex + ey * ey) || 1;
        var near = 1 - d / (br * 1.8);
        if (near > 0) { var push = near * speed * 2.2 / d; fx += ex * push; fy += ey * push; }
        a = clamp((d - br * 0.55) / (br * 0.8), 0, 1);
      }
      m.vx += (fx - m.vx) * relax; m.vy += (fy - m.vy) * relax;
      m.x += m.vx * dt; m.y += m.vy * dt;
      if (m.x > W + 20 || m.y < -30 || m.y > H + 30) { m = ms[i] = this.newMote(false); }
      var tw = 0.5 + 0.5 * Math.sin(t * (0.8 + m.sp * 1.6) + m.ph);
      a *= (0.25 + 0.75 * tw) * (0.3 + 0.7 * m.z);
      a *= 0.25 + 0.75 * clamp((m.x - x0 + ramp) / ramp, 0, 1) * clamp((x1 + ramp - m.x) / ramp, 0, 1);
      // and stay out of the lower deck (its instruments stay legible)
      a *= clamp((y1 - m.y) / (24 * S), 0, 1);
      if (a < 0.05) continue;
      var rgb = m.tint >= 0 && tints.length ? tints[Math.floor(m.tint * tints.length) % tints.length] : NEUTRAL;
      var lvl = a > 0.5 ? 2 : a > 0.22 ? 1 : 0;
      var key = rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ':' + lvl;
      var G = groups[key];
      if (!G) { G = groups[key] = { rgb: rgb, a: [0.2, 0.4, 0.7][lvl], pts: [] }; order.push(key); }
      // a streak along its motion: longer when the field runs fast (at least a short dash)
      var sp2 = Math.sqrt(m.vx * m.vx + m.vy * m.vy) || 1, sl2 = Math.max(len, 2.2 * S / sp2);
      G.pts.push(m.x - m.vx * sl2, m.y - m.vy * sl2, m.x, m.y);
      // a few are glints: a soft point of light that swells and fades
      if (m.z > 0.93 && tw > 0.6) glints.push(m.x, m.y, (tw - 0.6) * 2.5 * a, rgb);
    }
    var gs = 7 * S;
    for (var q = 0; q < glints.length; q += 4) {
      g.globalAlpha = glowA(glints[q + 2] * vis * 0.8);
      g.drawImage(sprite(ink(glints[q + 3])), glints[q] - gs, glints[q + 1] - gs, 2 * gs, 2 * gs);
    }
    g.globalAlpha = 1;
    g.lineWidth = Math.max(0.9, S);
    for (var o = 0; o < order.length; o++) {
      var Gr = groups[order[o]], pts = Gr.pts;
      g.strokeStyle = rgba(ink(Gr.rgb), Gr.a * vis);
      g.beginPath();
      for (var j = 0; j < pts.length; j += 4) { g.moveTo(pts[j], pts[j + 1]); g.lineTo(pts[j + 2] + 0.4, pts[j + 3] + 0.4); }
      g.stroke();
    }
  };

  Flows.prototype.debug = function () {
    var self = this;
    return Object.assign({ keys: Object.keys(this.links).map(function (k) { return k + ':' + self.links[k].s.toFixed(2); }),
      hubs: Object.keys(this.hubs) }, this.stats);
  };

  // the looks of the page's flows (options for link / flight / impulse), shared by every caller. lv: the stream's Engine
  // progress rate 0..1, act: the activity on air 0..1, k: the page's layout, S: the canvas scale
  var styles = {
    // a running row of a seat to the seat's hub
    feeder: function (color) {
      return { color: color, strength: 0.75, n: 2, alpha: 0.5, bulge: 2, spread0: 0, spread1: 1, out: [1, 0], inn: [1, 0], width: 1,
        glow: false, sink: false };
    },
    // the featured stream: a fan of fine strands from the hub to the tab (bench part in workspace diagnostics)
    featured: function (color, running, lv, act, k, S) {
      return { route: 'work', color: color, strength: (running ? 0.55 + 0.45 * act : 0.2) * (1 - 0.6 * Math.pow(k, 0.7)), n: 26, alpha: 0.26,
        bulge: 72 * S, spread0: 3, spread1: 14 * S, out: [1, 0], inn: [1, 0], width: 0.7, sinkR: 8, pglow: 9, sparkle: 0.9,
        rate: running ? 4 + 20 * lv : 0, speed: 1.5 - 0.45 * lv, psize: 1.3, ptrail: 0.1 };
    },
    // another running stream: a narrower bundle from the hub up into its tab
    background: function (color, lv, k, S) {
      return { route: 'work', color: color, strength: 0.75 * (1 - 0.65 * k), n: 9, alpha: 0.26, bulge: 30 * S, spread0: 2, spread1: 7,
        out: [1, 0], inn: [0, -1], k1: 0.5, k2: 0.55, width: 0.7, glow: false, sinkR: -2,
        rate: 1 + 6 * lv, speed: 1.7 - 0.4 * lv, psize: 1, ptrail: 0.08 };
    },
    // bursts for real records on a stream's bundle
    burst: function (featured) {
      return { dur: featured ? 1.2 : 1.5, size: featured ? 1.4 : 1, gap: 0.045, trail: featured ? 0.14 : 0.11 };
    },
    // a result's handoff: its own light from the image plane (or its tab) to the results, igniting on arrival
    result: function (color, colors) {
      return { route: 'result', color: color, colors: colors, strength: 1, n: 12, alpha: 0.3, bulge: 34, spread0: 4, spread1: 14, out: [1, 0], inn: [1, 0],
        count: 48, gap: 0.02, dur: 3.4, cometDur: 1.15, size: 1.45, trail: 0.2, sink: true, sinkR: 10, width: 0.9,
        lead: true, leadW: 1.25, launchFlare: 0.3, flare: 1 };
    },
    // and back to the seat, in the seat's colour
    ret: function (color) {
      return { route: 'return', color: color, strength: 0.6, n: 6, alpha: 0.16, bulge: 40, spread0: 6, spread1: 3, out: [-1, 0], inn: [-1, 0],
        count: 14, gap: 0.05, dur: 3.2, cometDur: 1.35, size: 1, trail: 0.14, sink: false, lead: true, leadW: 0.6, flare: 0.3 };
    },
    // a command
    dispatch: function (color, edit) {
      return { color: color, edit: !!edit, travel: 0.6 };
    }
  };

  window.LiveFlows = { Flows: Flows, rgbOf: rgbOf, styles: styles };
})();
