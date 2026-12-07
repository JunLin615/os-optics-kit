/* Live broadcast: the automatic director (browser-local state machines, no server or model calls).
   Camera: shots composed from the bench frame; holds and cuts timed with Engine progress beats; an edit eases toward
   the changed element; a result is followed to the image plane, held, then the camera returns wide.
   Selector: which stream is on air when nobody clicks. Exposes window.LiveDirector. */
(function () {
  'use strict';
  var T = window.OPENSCI_THREE;

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function ease(x) { x = clamp(x, 0, 1); return x * x * x * (x * (x * 6 - 15) + 10); }
  function rand(a, b) { return a + Math.random() * (b - a); }

  // ------------------------------------------------------------------------------------------------ camera
  function Camera() {
    this.model = null;
    this.queue = [];
    this.shot = null;
    this.mode = 'idle';
    this.paused = false;
    this.resumeAt = 0;
    this.beat = false;
    this.pose = { eye: new T.Vector3(0, -300, 100), target: new T.Vector3(), fov: 32 };
    this.from = null;
    this.reveal = null;      // {t0, dur} while the reveal head travels
    this.revealHead = null;  // 0..1.2 during/after a reveal; null: no result shown
    this.focus = null;       // {point, radius} of an edit
    this.cycle = 0;
    this.lastKinds = [];
  }

  Camera.prototype.setModel = function (model, opts) {
    var changed = this.model !== model;
    this.model = model;
    if (changed && model && !(opts && opts.keepShot)) {
      this.queue = [];
      this.play(this.shotFor('wide', { hold: [5, 7] }), 'cut');
    }
  };

  // frame helpers ------------------------------------------------------------------------------
  Camera.prototype.F = function () { return this.model.frame; };
  Camera.prototype.at = function (target, along, side, lift) {
    var f = this.F(), L = f.length;
    // in bench lengths; side < 0 is the viewer's side (the frame's `side` vector points toward the default eye)
    return target.clone().addScaledVector(f.axis, along * L).addScaledVector(f.side, -side * L).addScaledVector(f.lift, lift * L);
  };
  // rotate an eye position around the lift axis through the target
  Camera.prototype.orbit = function (eye, target, angle) {
    var f = this.F();
    var d = eye.clone().sub(target);
    var up = f.lift.clone().multiplyScalar(d.dot(f.lift));
    var flat = d.clone().sub(up);
    var x = flat.dot(f.axis), y = flat.dot(f.side);
    var c = Math.cos(angle), s = Math.sin(angle);
    return target.clone().add(up).addScaledVector(f.axis, x * c - y * s).addScaledVector(f.side, x * s + y * c);
  };
  Camera.prototype.lensCenter = function () {
    var m = this.model, ms = m.members;
    if (!ms.length) return m.frame.center.clone();
    return m.onAxis((ms[0].axial + ms[ms.length - 1].axial) / 2);
  };
  Camera.prototype.imagePoint = function () {
    var m = this.model;
    if (m.spots && m.spots.length && this.revealHead !== null) {
      var c = new T.Vector3();
      m.spots.forEach(function (s) { c.add(s.center); });
      return c.multiplyScalar(1 / m.spots.length);
    }
    return m.image ? m.image.center.clone() : m.onAxis(m.frame.axEnd);
  };

  // shot library -------------------------------------------------------------------------------
  // every shot: {kind, hold: [min, max] s, pose(tau) -> {eye, target, fov}}
  Camera.prototype.shotFor = function (kind, opt) {
    opt = opt || {};
    var self = this, m = this.model, f = m.frame, L = f.length;
    var dir = Math.random() < 0.5 ? -1 : 1;
    var shot = { kind: kind, hold: opt.hold || [7, 11], t0: 0 };
    var center = f.center.clone();
    if (kind === 'wide') {
      var a0 = rand(-0.12, 0.12);
      shot.pose = function (tau) {
        var tgt = center.clone().addScaledVector(f.axis, L * 0.02);
        var eye = self.at(tgt, -0.40, -1.16, 0.40);
        return { eye: self.orbit(eye, tgt, a0 + dir * tau * 0.010), target: tgt, fov: 31 - Math.min(tau, 20) * 0.04 };
      };
    } else if (kind === 'high') {
      shot.pose = function (tau) {
        var tgt = center.clone().addScaledVector(f.axis, L * 0.05);
        var eye = self.at(tgt, -0.30, -0.52, 0.95);
        return { eye: self.orbit(eye, tgt, dir * (0.1 + tau * 0.012)), target: tgt, fov: 33 };
      };
    } else if (kind === 'low') {
      // low and diagonal: near the table, looking down the bench past the sources into the glass
      shot.pose = function (tau) {
        var lc = self.lensCenter();
        var tgt = lc.clone().addScaledVector(f.axis, L * 0.12);
        var eye = lc.clone().addScaledVector(f.axis, -L * (0.78 - tau * 0.006)).addScaledVector(f.side, L * 0.5)   // f.side points toward the viewer's side
          .addScaledVector(f.lift, -f.radius * 0.35);
        return { eye: eye, target: tgt, fov: 30 };
      };
    } else if (kind === 'glass') {
      var ms = m.members;
      var mem = opt.member || (ms.length ? ms[(this.cycle * 3 + 1) % ms.length] : null);
      var mc = mem ? mem.center.clone() : this.lensCenter();
      var side = 1;   // always the viewer's side of the bench (the 180-degree rule)
      shot.pose = function (tau) {
        var tgt = mc.clone().addScaledVector(f.axis, (tau - 5) * L * 0.004);
        var eye = self.at(tgt, -0.46, -0.56 * side, 0.16);
        return { eye: eye, target: tgt, fov: 27 };
      };
    } else if (kind === 'rear') {
      shot.pose = function (tau) {
        var img = self.imagePoint();
        var tgt = self.lensCenter();
        var eye = self.at(img, 0.10, -0.75, 0.26);   // beside the image plane: its housing stays at the frame edge
        return { eye: self.orbit(eye, img, -0.08 + tau * 0.008), target: tgt, fov: 30 };
      };
    } else if (kind === 'travel') {
      var dur = opt.dur || 12;
      shot.hold = opt.hold || [dur * 0.8, dur + 2];
      shot.pose = function (tau) {
        var u = ease(tau / dur);
        var x = f.axStart + L * (0.08 + 0.86 * u);
        var tgt = m.onAxis(x);
        return { eye: self.at(tgt, -0.26, -0.62, 0.18 + 0.06 * dir), target: tgt, fov: 29 };
      };
    } else if (kind === 'image') {
      shot.pose = function (tau) {
        var img = self.imagePoint();
        var tgt = img.clone().lerp(self.lensCenter(), 0.18);
        var eye = self.at(img, -0.30 - 0.06 * dir, -0.62, 0.20 + 0.07 * dir);
        return { eye: self.orbit(eye, img, -0.05 + tau * 0.010), target: tgt, fov: 28 - Math.min(tau, 10) * 0.2 };
      };
    } else if (kind === 'edit') {
      var fp = opt.focus.point.clone(), r = opt.focus.radius;
      var d = Math.max(r * 3.0, L * 0.42);
      var dv = new T.Vector3().addScaledVector(f.axis, -0.42).addScaledVector(f.side, 0.82).addScaledVector(f.lift, 0.30).normalize();
      shot.pose = function (tau) {
        var eye = fp.clone().addScaledVector(dv, d * (1 - Math.min(tau, 12) * 0.008));
        return { eye: self.orbit(eye, fp, -0.18 + tau * 0.03), target: fp, fov: 27 };
      };
    } else if (kind === 'follow') {
      var fdur = opt.dur || 4.5;
      shot.hold = [fdur, fdur];
      shot.pose = function (tau) {
        var u = ease(tau / fdur);
        var img = self.imagePoint();
        var tgt = m.onAxis(f.axStart + (img.dot(f.axis) - f.axStart) * (0.15 + 0.85 * u)).lerp(img, u * u);
        var eye = self.at(tgt, -0.30 - 0.12 * u, -0.66 + 0.12 * u, 0.20 - 0.04 * u);
        return { eye: eye, target: tgt, fov: 30 - 3 * u };
      };
    }
    return shot;
  };

  // play a shot now: 'cut' (instant) or 'ease' (seconds)
  Camera.prototype.play = function (shot, transition, dur) {
    shot.t0 = this.now || 0;
    shot.holdFor = rand(shot.hold[0], shot.hold[1]);
    this.from = transition === 'cut' ? null : { eye: this.pose.eye.clone(), target: this.pose.target.clone(), fov: this.pose.fov, dur: dur || 3, t0: shot.t0 };
    this.shot = shot;
    this.lastKinds.push(shot.kind);
    if (this.lastKinds.length > 4) this.lastKinds.shift();
    if (transition === 'cut' && this.onCut) this.onCut(shot.kind);
  };

  // the next shot while the Engine computes: cycle close glass, low axis, travel, high, rear
  Camera.prototype.nextComputeShot = function () {
    var order = ['travel', 'glass', 'low', 'high', 'glass', 'rear'];
    var kind = order[this.cycle % order.length];
    this.cycle++;
    if (kind === 'travel') return this.shotFor('travel', { dur: rand(11, 14) });
    return this.shotFor(kind, { hold: [7, 11] });
  };

  // signals --------------------------------------------------------------------------------------
  // a new attempt went on air (or the viewer switched to a running stream)
  Camera.prototype.onAttempt = function (focus, fresh) {
    if (!this.model) return;
    this.mode = 'compute';
    this.reveal = null;
    this.revealHead = null;
    this.focus = focus || null;
    this.queue = [];
    if (focus && fresh) {
      this.mode = 'edit';
      this.play(this.shotFor('wide', { hold: [3.5, 4] }), 'cut');
      this.queue.push({ shot: this.shotFor('edit', { focus: focus, hold: [8, 9] }), transition: 'ease', dur: 3.6, mode: 'edit' });
    } else {
      // an opening for the stream: the establishing wide on a fresh start, else a varied first look
      var opening = fresh ? 'wide' : ['high', 'travel', 'wide', 'low'][this.cycle % 4];
      this.cycle += 1 + Math.floor(Math.random() * 3);
      this.play(this.shotFor(opening, { hold: fresh ? [5, 6] : [4, 6], dur: 11 }), 'cut');
    }
  };
  Camera.prototype.onBeat = function () { this.beat = true; };
  // a current result is on screen: follow the light to the image plane, hold, return wide
  Camera.prototype.onResult = function (short) {
    if (!this.model) return;
    this.mode = 'reveal';
    this.focus = null;
    var dur = short ? 2.2 : 4.6;
    this.reveal = { t0: this.now, dur: dur };
    this.revealHead = 0;
    this.queue = [
      { shot: this.shotFor('image', { hold: short ? [5, 6] : [9, 10] }), transition: 'ease', dur: 1.6, mode: 'reveal-hold' },
      { shot: this.shotFor('wide', { hold: [9, 12] }), transition: 'ease', dur: 4.0, mode: 'settled' }
    ];
    this.play(this.shotFor('follow', { dur: dur }), short ? 'cut' : 'ease', short ? 0 : 1.4);
  };
  // finished stream with a result already shown (e.g. after a switch): just settle
  Camera.prototype.onSettled = function () {
    this.mode = 'settled';
    this.revealHead = 1.2;
  };
  Camera.prototype.userActive = function (active) {
    if (active) { this.paused = true; this.resumeAt = Infinity; }
    else this.resumeAt = this.now + 5;
  };

  Camera.prototype.next = function () {
    if (this.queue.length) {
      var q = this.queue.shift();
      if (q.mode) this.mode = q.mode;
      this.play(q.shot, q.transition, q.dur);
      return;
    }
    if (this.mode === 'compute' || this.mode === 'edit') {
      this.mode = 'compute';
      // during compute cut on a progress beat; with no beats ease slowly
      this.play(this.nextComputeShot(), this.beatCut ? 'cut' : 'ease', 3.5);
    } else {
      var kinds = ['rear', 'high', 'wide', 'glass', 'image', 'wide'];
      var kind = kinds[this.cycle % kinds.length];
      this.cycle++;
      if (kind === 'image' && !(this.model.image)) kind = 'wide';
      this.play(this.shotFor(kind, { hold: [10, 14] }), 'ease', 4.5);
    }
  };

  // per frame: the camera pose (eye, target, fov) and whether a user drag owns the camera
  Camera.prototype.update = function (now) {
    this.now = now;
    if (!this.model || !this.shot) return null;
    if (this.reveal) {
      var u = (now - this.reveal.t0) / this.reveal.dur;
      this.revealHead = u >= 1 ? 1.2 : ease(u) * 1.03;
      if (u >= 1) this.reveal = null;
    }
    if (this.paused) {
      if (now < this.resumeAt) { this.beat = false; return null; }
      this.paused = false;
      // resume: ease from where the user left the camera into the current shot
      this.shot.t0 = now - 0.01;
      this.from = { eye: this.pose.eye.clone(), target: this.pose.target.clone(), fov: this.pose.fov, dur: 3.2, t0: now };
    }
    var tau = now - this.shot.t0;
    var held = tau >= this.shot.holdFor;
    var computing = this.mode === 'compute' && !this.queue.length;
    if (computing) {
      // cut points snap to the next progress beat after the hold; a travel shot ends on its own; no beats: ease on
      if (this.shot.kind === 'travel' ? held : (held && this.beat)) { this.beatCut = this.beat; this.next(); }
      else if (tau >= this.shot.holdFor + 6) { this.beatCut = false; this.next(); }
    } else if (held) { this.beatCut = false; this.next(); }
    this.beat = false;
    tau = now - this.shot.t0;
    var p = this.shot.pose(tau);
    if (this.from) {
      var k = ease((now - this.from.t0) / this.from.dur);
      if (k >= 1) this.from = null;
      else {
        p = { eye: this.from.eye.clone().lerp(p.eye, k), target: this.from.target.clone().lerp(p.target, k), fov: this.from.fov + (p.fov - this.from.fov) * k };
      }
    }
    this.pose = p;
    return p;
  };
  // the user's camera (OrbitControls) wrote a pose: remember it for the resume ease
  Camera.prototype.observe = function (eye, target, fov) {
    this.pose = { eye: eye.clone(), target: target.clone(), fov: fov };
  };

  // ------------------------------------------------------------------------------------------------ selector
  // Which stream is on air. Auto: follow a result as it lands, show a stream that just started, rotate among
  // running streams with long holds. A click holds a stream (auto off) until AUTO is pressed.
  function Selector() {
    this.auto = true;
    this.featured = null;
    this.since = 0;
    this.protectUntil = 0;
    this.pending = [];
    this.lastOnAir = {};
  }
  Selector.prototype.feature = function (id, now, protectFor) {
    if (id !== this.featured) { this.featured = id; this.since = now; }
    this.lastOnAir[id] = now;
    this.protectUntil = now + (protectFor || 0);
    this.pending = this.pending.filter(function (p) { return p.id !== id; });
  };
  Selector.prototype.hold = function (id, now) { this.auto = false; this.feature(id, now, 0); };
  Selector.prototype.resume = function () { this.auto = true; };
  Selector.prototype.event = function (kind, id, now, attempt) {
    // a new attempt supersedes anything still pending for that stream
    this.pending = this.pending.filter(function (p) { return p.id !== id; });
    if (kind === 'result') this.pending.unshift({ id: id, attempt: attempt, kind: kind, at: now, prio: 3 });
    else if (kind === 'start') this.pending.push({ id: id, attempt: attempt, kind: kind, at: now, prio: 2 });
  };
  // streams: [{id, attempt, running, finished}]; returns the id to show (or null for home)
  Selector.prototype.tick = function (now, streams, busy, editBusy) {
    var self = this;
    var ids = streams.map(function (s) { return s.id; });
    var attempts = {};
    streams.forEach(function (s) { attempts[s.id] = s.attempt; });
    this.pending = this.pending.filter(function (p) {
      return ids.indexOf(p.id) >= 0 && attempts[p.id] === p.attempt && now - p.at < (p.prio === 3 ? 40 : 25);
    });
    if (!streams.length) { this.featured = null; return null; }
    if (this.featured === null || ids.indexOf(this.featured) < 0) {
      var running = streams.filter(function (s) { return s.running; });
      this.feature((running.length ? running[running.length - 1] : streams[streams.length - 1]).id, now, 6);
      return this.featured;
    }
    // what happens to the stream on air is already on air
    this.pending = this.pending.filter(function (p) { return p.id !== self.featured; });
    if (!this.auto) return this.featured;
    var dwell = now - this.since;
    if (busy) return this.featured;
    // the newest result first, then the oldest start
    var pend = this.pending.slice().sort(function (a, b) { return b.prio - a.prio || (a.prio === 3 ? b.at - a.at : a.at - b.at); })[0];
    // a result elsewhere: switch after a short dwell; a start: after a longer one, never during an edit's ease
    if (pend && ((pend.prio === 3 && dwell > 6) || (pend.prio === 2 && dwell > 14 && !editBusy && now >= this.protectUntil))) {
      this.feature(pend.id, now, pend.prio === 3 ? 16 : 10);
      return this.featured;
    }
    var cur = streams.filter(function (s) { return s.id === self.featured; })[0];
    var others = streams.filter(function (s) { return s.id !== self.featured && s.running; });
    var limit = cur && cur.running ? 42 : 18;
    if (others.length && dwell > limit && !editBusy && now >= this.protectUntil) {
      others.sort(function (a, b) { return (self.lastOnAir[a.id] || 0) - (self.lastOnAir[b.id] || 0); });
      this.feature(others[0].id, now, 8);
    }
    return this.featured;
  };

  window.LiveDirector = { Camera: Camera, Selector: Selector };
})();
