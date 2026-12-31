/* Live broadcast: the automatic director (browser-local state machines, no server or model calls).
   Camera: HOME is the base state, an operations-wide view with the whole bench framed inside the page's safe rect
   (between the seats and the results, above the strip). From HOME the director eases into close-ups (the pass-1
   shots, cut on Engine progress beats) and returns: a running stream alternates HOME holds and short close-up
   sequences; an edit gets a brief HOME and an ease onto the changed element; a result is followed to the image plane,
   held, then returned to HOME (onReturnHome: the page flies the result to its panel). A stream switch lands on HOME.
   Selector: which design case is on air when nobody clicks (results first, starts, rotation; click-to-hold, AUTO);
   the page picks the attempt the case shows (its live attempt, else its newest verified result, or a pinned one).
   Direction (setDirected): directed (the above) or fixed wide: the camera stays on the HOME framing without drift; no
   close-up is played, a result's light runs along the bench in place and is handed over when it is done, an edit's
   element glows in place. Only a stream switch, a new bench geometry or a new safe rect / window size reframes it.
   Toggling either way eases from wherever the camera is (mid close-up, follow, image hold, edit ease, return).
   Direction is independent of the Selector (AUTO / pinned).
   Hold (setHeld): the camera stays exactly where the viewer has it and takes orbit, pan and zoom with no return,
   while the plan goes on as in fixed wide (a result lights in place and is handed over). Releasing eases back to the
   chosen direction. Exposes window.LiveDirector. */
(function () {
  'use strict';
  var T = window.OPENSCI_THREE;

  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function ease(x) { x = clamp(x, 0, 1); return x * x * x * (x * (x * 6 - 15) + 10); }
  // A short acceleration and braking ramp, with constant geometric speed through the middle of a trace.
  // A full camera ease here would race through precisely the part where a folded bench changes direction.
  function travel(x) {
    var ramp = 0.16, t = clamp(Math.min(x, 1 - x), 0, 0.5);
    var s = t < ramp ? (t - ramp / Math.PI * Math.sin(t * Math.PI / ramp)) * 0.5 : t - ramp * 0.5;
    return x < 0.5 ? s / (1 - ramp) : 1 - s / (1 - ramp);
  }
  function rand(a, b) { return a + Math.random() * (b - a); }
  function pick(r) { return rand(r[0], r[1]); }
  // a point between a and b on an arc about c: direction slerped, distance interpolated in log
  function arcLerp(a, b, c, k) {
    var da = a.clone().sub(c), db = b.clone().sub(c);
    var ra = da.length(), rb = db.length();
    if (ra < 1e-9 || rb < 1e-9) return a.clone().lerp(b, k);
    da.multiplyScalar(1 / ra); db.multiplyScalar(1 / rb);
    var dot = clamp(da.dot(db), -1, 1), om = Math.acos(dot);
    var dir;
    if (om < 1e-4) dir = da.clone().lerp(db, k).normalize();
    else {
      var so = Math.sin(om);
      dir = da.clone().multiplyScalar(Math.sin((1 - k) * om) / so).addScaledVector(db, Math.sin(k * om) / so);
    }
    return c.clone().addScaledVector(dir, Math.exp(Math.log(ra) + (Math.log(rb) - Math.log(ra)) * k));
  }

  // choreography timing (seconds)
  var TIMING = {
    homeFirst: [10, 14],       // HOME after a fresh start / a switch to a running stream, before the first close-up
    homeCompute: [12, 20],     // HOME between close-up sequences while the stream computes
    closeHold: [7, 11],        // each compute close-up (a travel shot runs 11-14); cuts snap to the next progress beat
    closeExtra: 0.3,           // chance of a third close-up in a sequence (else two)
    easeIn: 3.4,               // HOME -> close-up
    easeOut: 4.2,              // close-up -> HOME
    editHome: [3.5, 4.5],      // a fresh edited attempt: brief HOME, then
    editEase: 3.6,             // ease onto the changed element
    editHold: [8, 9],
    preFollow: 2.2,            // a result right after a switch: HOME this long (from the cut) before following
    followEaseHome: 2.4,       // ease from HOME into the follow
    followEaseClose: 1.4,      // ease from a close-up into the follow
    follow: 4.6,               // the light runs to the image plane (the reveal head)
    revealShort: 2.2,          // a result already landed (switch to a finished stream): the head runs in HOME
    revealInPlace: 3.4,        // a stream's result soon after its last full reveal: the head runs in HOME
    revealAgain: 50,           // ... "soon": within this long
    imageEase: 1.6,
    imageHold: [9, 10],        // at the image plane with the spots
    returnEase: 4.6,           // the return to HOME after a reveal
    afterReturn: 6,            // stream switches wait this long after the return (the result's flight)
    homeSettled: [24, 36],     // finished stream: HOME, then an occasional close-up of its result
    settledClose: [10, 14],
    homeIdle: [32, 46],        // nothing on air (home scene): HOME, then a rare close look at the glass
    layoutCut: 0.9,            // layoutK transition when a cut changes layout
    resume: 5,                 // after a user drag: resume this long after release
    resumeEase: 3.2,
    driftAmp: 0.075,           // HOME drift: orbit amplitude (rad), period (s), vertical breathing (fraction of distance)
    driftPeriod: 76,
    driftLift: 0.02,
    toggleEase: 2.2,           // a direction toggle: ease from where the camera is to HOME (fixed) / into the plan
    revealFixed: 4.2,          // fixed wide: a fresh result's light runs along the bench in place this long
    fixedEdit: [11, 12],       // fixed wide: an edit's element glows (mode 'edit') this long
    directedHome: [3.5, 5]     // back to direction while computing: HOME this long before the next close-up
  };
  // HOME: a calm, raised three-quarter view from the source end on the viewer's side, a long lens, the bench inside a
  // margin of the safe rect. A long slim bench is seen more down its axis (it gains depth instead of becoming a line).
  var HOME_ALONG = [0.45, 0.95], HOME_ALONG_K = 0.07, HOME_UP = 0.52;
  var FOLDED_ALONG = 0.62;
  var HOME_FOV = 26;
  var HOME_MARGIN = 0.72;
  var REG = { camera: null };   // the page's camera (the selector reads its layout and protection)

  // ------------------------------------------------------------------------------------------------ camera
  function Camera() {
    this.model = null;
    this.receiverTurn = 0;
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
    this.now = 0;
    // layout: 'home' (operations-wide) or 'close'; layoutK 0 (home) .. 1 (close), eased with the camera
    this.layout = 'home';
    this.layoutK = 0;
    this.layoutAnim = null;
    this.safe = { x0: 0.25, x1: 0.73, y0: 0.12, y1: 0.84 };
    this.onReturnHome = null;   // fn(reason): an ease back to HOME starts
    this.homeReason = null;     // why the camera is (going) home: switch|attempt|compute|reveal|toggle|result|result-interrupted|settled|idle
    this.homeAt = 0;            // when the camera arrives (arrived) home
    this.closeLeft = 0;         // close-ups left in the current sequence
    this.revealedAt = Object.create(null);       // model owner (stream id) -> last full reveal (a repeat soon after is revealed in place)
    this.inPlace = null;        // {at}: an in-place reveal at HOME completes
    this.fitKey = '';
    this.fitGoal = null;
    this.fitCur = null;
    this.fitSnap = true;
    this.onCut = null;
    this.directed = true;       // false: fixed wide (no automatic motion)
    this.explicitWide = false;  // a requested wide view fits even remote sampled misses
    this.held = false;          // true: the viewer's own framing stays, whatever the direction
    this.onHold = null;         // fn(held): the hold began or ended
    REG.camera = this;
  }

  // a signal between frames (e.g. right after a long scene build) starts its shot on the page clock, not at the last
  // frame's time: a reveal or an ease must not begin already part-way through
  Camera.prototype.sync = function () {
    var t = window.performance ? window.performance.now() / 1000 : 0;
    if (this.lastNow !== undefined && t > this.now && t - this.now < 30) this.now = t;
  };

  // A folded path's average axis can leave parallel receivers edge-on, with a rim hiding the spot.
  // Keep the same side of those planes, turning the horizontal view toward a three-quarter angle.
  // Mixed orientations have no single preferred side. Choose once so a moving front cannot flip it.
  function receiverTurn(model) {
    var f = model.frame, sensors = model.image ? [model.image] : model.sensors, n = null;
    if (!f || !f.folded || !sensors) return 0;
    for (var i = 0; i < sensors.length; i++) {
      var normal = sensors[i].normal;
      if (!normal || Math.abs(normal.dot(f.lift)) > 0.1) continue;
      if (n && Math.abs(normal.dot(n)) < 0.99) return 0;
      n = normal;
    }
    if (!n) return 0;
    var eye = f.side.clone().addScaledVector(f.axis, -FOLDED_ALONG).normalize();
    var cosine = eye.dot(n);
    if (Math.abs(cosine) >= 0.45) return 0;
    var sign = eye.cross(n).dot(f.lift) * cosine > 0 ? -1 : 1;
    return sign * (Math.acos(Math.abs(cosine)) - Math.PI / 4);
  }

  Camera.prototype.setModel = function (model, opts) {
    this.sync();
    var changed = this.model !== model;
    var owner = this.model && this.model.owner;
    this.model = model;
    // a held view belongs to the design it was framed on: benches differ in size and place, so the same camera could
    // miss another design's bench entirely. The hold ends and that bench gets its own HOME; the same design's newer
    // geometry stays under the held view.
    if (changed && (!model || model.owner !== owner)) this.setHeld(false);
    if (!changed || !model) return;
    this.receiverTurn = receiverTurn(model);
    this.fitSnap = !(opts && opts.keepShot && this.fitCur);
    // the same stream's newer geometry keeps the edit on air (anchors().focus); a switch clears it until onAttempt
    model.focus = opts && opts.keepShot ? this.focus : null;
    if (!(opts && opts.keepShot)) {
      // a switch lands on HOME, the operations view
      this.queue = [];
      this.closeLeft = 0;
      this.homeReason = 'switch';
      // the previous stream's edit is not this bench's: its focus and glow end here (onAttempt sets the new one)
      this.focus = null;
      if (this.mode === 'edit') this.mode = 'compute';
      this.play(this.shotFor('home', { hold: TIMING.homeFirst }), 'cut', 0, 'switch');
    }
  };

  // the bench's place in the HOME shot: viewport fractions (y down)
  Camera.prototype.setSafeRect = function (r) {
    if (!r) return;
    var x0 = clamp(+r.x0, 0, 1), x1 = clamp(+r.x1, 0, 1), y0 = clamp(+r.y0, 0, 1), y1 = clamp(+r.y1, 0, 1);
    if (!(x1 - x0 > 0.05 && y1 - y0 > 0.05)) return;
    this.safe = { x0: x0, x1: x1, y0: y0, y1: y1 };
  };
  // the camera has arrived home (no layout transition running)
  Camera.prototype.atHome = function () { return this.layout === 'home' && !this.layoutAnim; };
  // a reveal (from the result signal to a few seconds after the return home) must not be cut by a stream switch
  Camera.prototype.isBusy = function (now) {
    now = now === undefined ? this.now : now;
    if (this.mode === 'reveal' || this.mode === 'reveal-hold') return true;
    return this.homeReason === 'result' && this.layout === 'home' && now < this.homeAt + TIMING.afterReturn;
  };
  Camera.prototype.editBusy = function () { return this.mode === 'edit'; };

  // ---------------------------------------------------------------- HOME framing
  Camera.prototype.viewport = function () {
    var st = this.model && this.model.stage;
    var r = st ? (st.rect || (st.measure && st.measure())) : null;
    var W = window.innerWidth || 1, H = window.innerHeight || 1;
    if (!r || r.width < 2 || r.height < 2) r = { left: 0, top: 0, width: W, height: H };
    return { r: r, W: W, H: H };
  };
  Camera.prototype.homeDir = function () {
    var f = this.F();
    var along = clamp(0.35 + HOME_ALONG_K * f.length / Math.max(2 * f.radius, 1e-6), HOME_ALONG[0], HOME_ALONG[1]);
    if (f.folded) along = FOLDED_ALONG;
    var flat = Math.sqrt(1 + along * along);
    var dir = new T.Vector3().addScaledVector(f.axis, -along).addScaledVector(f.side, 1)
      .addScaledVector(f.lift, (f.folded ? 0.76 : HOME_UP) * flat).normalize();
    return this.receiverTurn ? this.orbit(dir, new T.Vector3(), this.receiverTurn) : dir;
  };
  // the bench's projected box (NDC) from an eye looking at a target, with the bench's lift as up
  function ndcBox(pts, eye, target, up, tanH, asp) {
    var fwd = target.clone().sub(eye).normalize();
    var right = new T.Vector3().crossVectors(fwd, up).normalize();
    var u = new T.Vector3().crossVectors(right, fwd);
    var b = { x0: Infinity, x1: -Infinity, y0: Infinity, y1: -Infinity, right: right, up: u };
    var q = new T.Vector3();
    for (var i = 0; i < pts.length; i++) {
      q.copy(pts[i]).sub(eye);
      var z = q.dot(fwd);
      if (z < 1e-6) return null;
      var x = q.dot(right) / (z * tanH * asp), y = q.dot(u) / (z * tanH);
      if (x < b.x0) b.x0 = x; if (x > b.x1) b.x1 = x; if (y < b.y0) b.y0 = y; if (y > b.y1) b.y1 = y;
    }
    return b;
  }
  // HOME fit for the current model, viewport and safe rect: the distance that keeps the whole bench (through the
  // drift) inside the rect, and an aim that centres it there
  Camera.prototype.computeFit = function () {
    var m = this.model, f = m.frame, pts = m.extentPoints(this.explicitWide);
    var vp = this.viewport(), r = vp.r, s = this.safe;
    var X0 = (s.x0 * vp.W - r.left) / r.width * 2 - 1, X1 = (s.x1 * vp.W - r.left) / r.width * 2 - 1;
    var Y0 = 1 - (s.y1 * vp.H - r.top) / r.height * 2, Y1 = 1 - (s.y0 * vp.H - r.top) / r.height * 2;
    var asp = r.width / r.height, tanH = Math.tan(HOME_FOV * Math.PI / 360);
    var lo = new T.Vector3(Infinity, Infinity, Infinity), hi = new T.Vector3(-Infinity, -Infinity, -Infinity);
    pts.forEach(function (p) { lo.min(p); hi.max(p); });
    var c = lo.clone().add(hi).multiplyScalar(0.5);
    var spanX = (X1 - X0) * HOME_MARGIN, spanY = (Y1 - Y0) * HOME_MARGIN;
    var dir0 = this.homeDir(), L = Math.max(f.length, f.radius * 2), self = this;
    if (this.explicitWide && f.fullLength) L = Math.max(L, f.fullLength);
    var D = 0;
    [-TIMING.driftAmp, 0, TIMING.driftAmp].forEach(function (a) {
      var dir = self.orbit(c.clone().add(dir0), c, a).sub(c);
      var lo2 = L * 0.2, hi2 = L * 60;
      for (var k = 0; k < 40; k++) {
        var mid = (lo2 + hi2) / 2;
        var b = ndcBox(pts, c.clone().addScaledVector(dir, mid), c, f.lift, tanH, asp);
        if (b && b.x1 - b.x0 <= spanX && b.y1 - b.y0 <= spanY) hi2 = mid; else lo2 = mid;
      }
      D = Math.max(D, hi2);
    });
    var eye = c.clone().addScaledVector(dir0, D), target = c.clone();
    for (var it = 0; it < 5; it++) {
      var b = ndcBox(pts, eye, target, f.lift, tanH, asp);
      if (!b) break;
      var dx = (X0 + X1) / 2 - (b.x0 + b.x1) / 2, dy = (Y0 + Y1) / 2 - (b.y0 + b.y1) / 2;
      var dist = target.distanceTo(eye);
      target.addScaledVector(b.right, -dx * tanH * asp * dist).addScaledVector(b.up, -dy * tanH * dist);
    }
    // The camera's FOV is vertical. On a tall stage keep enough horizontal room for the moving fronts
    // and their separated targets, including the transition from the fitted HOME view.
    return { center: c, eye: eye, target: target, fov: HOME_FOV, D: D, revealScale: Math.max(1, 1.10 / asp) };
  };
  Camera.prototype.updateFit = function (dt) {
    if (!this.model) return;
    var vp = this.viewport(), s = this.safe, m = this.model;
    if (!m._fitId) m._fitId = ++Camera.fitIds;
    var key = m._fitId + '|' + this.explicitWide + '|' + Math.round(vp.r.width) + 'x' + Math.round(vp.r.height) +
      '|' + vp.W + 'x' + vp.H + '|' +
      [s.x0, s.x1, s.y0, s.y1].map(function (v) { return v.toFixed(3); }).join(',');
    if (key !== this.fitKey) { this.fitKey = key; this.fitGoal = this.computeFit(); }
    var g = this.fitGoal;
    if (this.fitSnap || !this.fitCur) {
      this.fitCur = { center: g.center.clone(), eye: g.eye.clone(), target: g.target.clone(), fov: g.fov, D: g.D,
        revealScale: g.revealScale };
      this.fitSnap = false;
      return;
    }
    // a new safe rect or window size: glide to the new framing
    var k = 1 - Math.exp(-2.2 * (dt || 0));
    var c = this.fitCur;
    c.center.lerp(g.center, k); c.eye.lerp(g.eye, k); c.target.lerp(g.target, k);
    c.fov += (g.fov - c.fov) * k; c.D += (g.D - c.D) * k;
    c.revealScale += (g.revealScale - c.revealScale) * k;
  };
  Camera.fitIds = 0;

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
    if (!ms.length || m.frame.folded) return m.frame.center.clone();
    return m.onAxis((ms[0].axial + ms[ms.length - 1].axial) / 2);
  };
  Camera.prototype.imagePoint = function () {
    var m = this.model;
    return m.image ? (this.revealHead !== null && m.previewCenter || m.image.center).clone() : null;
  };
  Camera.prototype.framingPoint = function () {
    // In a folded overview, frame the end of the reveal to keep split outputs in sight.
    // This camera aim is not a receiver and never anchors an image label or a reading.
    var m = this.model;
    return this.imagePoint() || (m.frame.folded && m.followPaths && m.followPaths.length
      ? m.revealTarget(1.1) : m.frame.center.clone());
  };
  Camera.prototype.receiverChanged = function () {
    if (this.model) this.receiverTurn = receiverTurn(this.model);
  };

  // shot library -------------------------------------------------------------------------------
  // every shot: {kind, hold: [min, max] s, pose(tau) -> {eye, target, fov}}
  Camera.prototype.shotFor = function (kind, opt) {
    opt = opt || {};
    var self = this, m = this.model, f = m.frame, L = f.length;
    var dir = Math.random() < 0.5 ? -1 : 1;
    var shot = { kind: kind, hold: opt.hold || [7, 11], t0: 0, layout: kind === 'home' ? 'home' : 'close' };
    var center = f.center.clone();
    if (kind === 'home') {
      // the operations-wide view: the fitted eye and aim, turned slowly about the bench (absolute time: HOME holds
      // chain without a seam)
      shot.pose = function () {
        if (!self.fitCur) self.updateFit(0);
        var fc = self.fitCur, ff = self.model.frame, t = self.now;
        // fixed wide: the fitted framing itself, still
        if (!self.directed) return { eye: fc.eye.clone(), target: fc.target.clone(), fov: fc.fov };
        var a = TIMING.driftAmp * Math.sin(t * 2 * Math.PI / TIMING.driftPeriod);
        var eye = self.orbit(fc.eye, fc.center, a), tgt = self.orbit(fc.target, fc.center, a);
        eye.addScaledVector(ff.lift, fc.D * TIMING.driftLift * Math.sin(t * 2 * Math.PI / (TIMING.driftPeriod * 0.61) + 1.3));
        return { eye: eye, target: tgt, fov: fc.fov };
      };
    } else if (kind === 'wide') {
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
        var img = self.framingPoint();
        var tgt = self.lensCenter();
        var eye = self.at(img, 0.10, -0.75, 0.26);   // beside the image plane: its housing stays at the frame edge
        return { eye: self.orbit(eye, img, -0.08 + tau * 0.008), target: tgt, fov: 30 };
      };
    } else if (kind === 'travel') {
      var dur = opt.dur || 12;
      shot.hold = opt.hold || [dur * 0.8, dur + 2];
      shot.pose = function (tau) {
        var u = ease(tau / dur);
        if (f.folded) {
          // Before the result there is no path to travel. Survey the real layout rather than an empty axis.
          var focus = m.followPaths && m.followPaths.length ? m.revealTarget(u) : center.clone();
          var high = self.at(focus, -0.40, -0.90, 0.86);
          return { eye: self.orbit(high, focus, self.receiverTurn + (u - 0.5) * 0.28), target: focus, fov: 31 };
        }
        var x = f.axStart + L * (0.08 + 0.86 * u);
        var tgt = m.onAxis(x);
        return { eye: self.at(tgt, -0.26, -0.62, 0.18 + 0.06 * dir), target: tgt, fov: 29 };
      };
    } else if (kind === 'image') {
      shot.pose = function (tau) {
        var img = self.framingPoint();
        var tgt = img.clone().lerp(self.lensCenter(), 0.18);
        var eye = f.folded ? self.at(img, -0.36, -0.72, 0.52) : self.at(img, -0.30 - 0.06 * dir, -0.62, 0.20 + 0.07 * dir);
        return { eye: self.orbit(eye, img, self.receiverTurn - 0.05 + tau * 0.010), target: tgt, fov: 28 - Math.min(tau, 10) * 0.2 };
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
        var u = travel(tau / fdur);
        if (f.folded && m.revealTarget) {
          var aim = m.revealTarget(u * 1.03);
          // Keep both outputs in sight at a split and ease toward the active leg as the panels recede.
          var focus = center.clone().lerp(aim, 0.70 + 0.24 * u);
          var eye = self.at(focus, -0.50, -1.02 + 0.20 * u, 0.86 - 0.19 * u);
          if (self.receiverTurn) eye = self.orbit(eye, focus, self.receiverTurn);
          return { eye: eye, target: focus, fov: 30 - 2 * u };
        }
        var img = self.framingPoint();
        var tgt = m.onAxis(f.axStart + (img.dot(f.axis) - f.axStart) * (0.15 + 0.85 * u)).lerp(img, u * u);
        var eye = self.at(tgt, -0.30 - 0.12 * u, -0.66 + 0.12 * u, 0.20 - 0.04 * u);
        return { eye: eye, target: tgt, fov: 30 - 3 * u };
      };
    }
    return shot;
  };

  // play a shot now: 'cut' (instant) or 'ease' (seconds); reason: why a HOME shot is played
  Camera.prototype.play = function (shot, transition, dur, reason) {
    var now = this.now || 0;
    var wasLayout = this.layout, wasShot = this.shot;
    shot.t0 = now;
    shot.holdFor = rand(shot.hold[0], shot.hold[1]);
    this.from = transition === 'cut' || !wasShot ? null : { eye: this.pose.eye.clone(), target: this.pose.target.clone(), fov: this.pose.fov, dur: dur || 3, t0: now };
    // HOME <-> close: the eye travels on an arc about the bench (a crane move: distance eases in log, direction turns)
    if (this.from && shot.layout !== wasLayout && this.fitCur) this.from.arc = this.fitCur.center.clone();
    this.shot = shot;
    this.lastKinds.push(shot.kind);
    if (this.lastKinds.length > 4) this.lastKinds.shift();
    if (shot.layout !== wasLayout || this.layoutAnim) {
      this.setLayout(shot.layout, transition === 'cut' || !wasShot ? (wasShot ? TIMING.layoutCut : 0) : (dur || 3));
    }
    if (shot.layout === 'home') {
      // a HOME hold counts from the arrival
      if (this.from) shot.holdFor += this.from.dur;
      this.homeAt = now + (this.from ? this.from.dur : 0);
      if (reason) this.homeReason = reason;
      if (wasLayout === 'close' && this.from && this.onReturnHome) {
        try { this.onReturnHome(this.homeReason); } catch (e) { if (window.console) console.error(e); }
      }
    }
    if (shot.kind === 'follow') { this.reveal = { t0: now, dur: shot.hold[0] }; this.revealHead = 0; }
    if (transition === 'cut' && this.onCut) this.onCut(shot.kind);
  };
  Camera.prototype.setLayout = function (layout, dur) {
    this.layout = layout;
    var to = layout === 'close' ? 1 : 0;
    if (!(dur > 0)) { this.layoutK = to; this.layoutAnim = null; return; }
    this.layoutAnim = { from: this.layoutK, to: to, t0: this.now || 0, dur: dur };
  };
  // to HOME (an ease from a close-up; already home: hold there `hold` seconds from now)
  Camera.prototype.goHome = function (reason, hold, dur) {
    if (this.shot && this.shot.kind === 'home') {
      this.shot.holdFor = (this.now - this.shot.t0) + pick(hold);
      if (reason) this.homeReason = reason;
      return;
    }
    this.play(this.shotFor('home', { hold: hold }), 'ease', dur || TIMING.easeOut, reason);
  };

  // the next close-up while the Engine computes: cycle close glass, low axis, travel, high, rear
  Camera.prototype.nextComputeShot = function () {
    var order = ['travel', 'glass', 'low', 'high', 'glass', 'rear'];
    var kind = order[this.cycle % order.length];
    this.cycle++;
    if (kind === 'travel') return this.shotFor('travel', { dur: rand(11, 14) });
    return this.shotFor(kind, { hold: TIMING.closeHold });
  };
  // an occasional close-up from HOME when nothing computes: the latest result (the spots), else the glass
  Camera.prototype.restCloseShot = function () {
    var withResult = this.revealHead !== null && this.revealHead >= 1 && this.model.hasTraced();
    var kinds = withResult ? ['image', 'rear', 'image', 'glass'] : ['glass', 'high', 'low'];
    var kind = kinds[this.cycle % kinds.length];
    this.cycle++;
    if (kind === 'image' && !this.model.image) kind = 'glass';
    return this.shotFor(kind, { hold: TIMING.settledClose });
  };

  // the director moves the camera on its own (else it stays put: fixed wide, or a held view)
  Camera.prototype.moves = function () { return this.directed && !this.held; };

  // signals --------------------------------------------------------------------------------------
  // a new attempt went on air (or the viewer switched to a running stream)
  Camera.prototype.onAttempt = function (focus, fresh) {
    if (!this.model) return;
    this.sync();
    var interrupted = this.mode === 'reveal' || this.mode === 'reveal-hold';
    this.attemptAt = this.now;
    this.inPlace = null;
    this.reveal = null;
    this.revealHead = null;
    this.focus = focus || null;
    this.model.focus = this.focus;
    this.queue = [];
    if (!this.moves()) {
      // fixed wide: the edited element glows in place for a while (mode 'edit'), the camera stays
      this.mode = focus && fresh ? 'edit' : 'compute';
      this.closeLeft = 0;
      this.goHome(interrupted ? 'result-interrupted' : 'attempt', focus && fresh ? TIMING.fixedEdit : TIMING.homeCompute);
      return;
    }
    if (focus && fresh) {
      // brief HOME (an ease back first when a close-up is on), then onto the changed element
      this.mode = 'edit';
      this.goHome(interrupted ? 'result-interrupted' : 'attempt', TIMING.editHome, 3.0);
      this.queue.push({ shot: this.shotFor('edit', { focus: focus, hold: TIMING.editHold }), transition: 'ease', dur: TIMING.editEase, mode: 'edit' });
      this.closeLeft = 1;
    } else {
      this.mode = 'compute';
      this.closeLeft = 0;
      this.goHome(interrupted ? 'result-interrupted' : 'attempt', TIMING.homeFirst, 3.0);
    }
  };
  Camera.prototype.onBeat = function () { this.beat = true; };
  // a current result is on screen: follow the light to the image plane, hold, return HOME. short: the result landed
  // a while ago (a switch to a finished stream): the light runs in place in HOME
  Camera.prototype.onResult = function (short) {
    if (!this.model) return;
    this.sync();
    this.focus = null;
    this.model.focus = null;
    this.queue = [];
    this.closeLeft = 0;
    var owner = this.model.owner || '';
    var again = this.now - (this.revealedAt[owner] === undefined ? -1e9 : this.revealedAt[owner]) < TIMING.revealAgain;
    if (short || again || !this.moves()) {
      // in place at HOME: the light runs along the bench, then the result is handed to the page (onReturnHome)
      this.mode = 'reveal';
      this.reveal = { t0: this.now, dur: short ? TIMING.revealShort : again ? TIMING.revealInPlace : TIMING.revealFixed };
      this.revealHead = 0;
      this.inPlace = { at: this.now + this.reveal.dur };
      // the result is handed over when the in-place light is done, not when the ease home starts
      this.goHome('reveal', TIMING.homeSettled, 3.0);
      return;
    }
    this.revealedAt[owner] = this.now;
    this.mode = 'reveal';
    this.reveal = null;
    this.revealHead = 0;
    var follow = { shot: this.shotFor('follow', { dur: TIMING.follow }), transition: 'ease', mode: 'reveal' };
    this.queue = [
      { shot: this.shotFor('image', { hold: TIMING.imageHold }), transition: 'ease', dur: TIMING.imageEase, mode: 'reveal-hold' },
      { shot: this.shotFor('home', { hold: TIMING.homeSettled }), transition: 'ease', dur: TIMING.returnEase, mode: 'settled', reason: 'result' }
    ];
    var sh = this.shot;
    if (sh && sh.kind === 'home') {
      var tau = this.now - sh.t0;
      follow.dur = TIMING.followEaseHome;
      if (tau < TIMING.preFollow) {
        // just landed on HOME (a switch): let the eye settle, then follow
        sh.holdFor = TIMING.preFollow;
        this.queue.unshift(follow);
        return;
      }
    } else follow.dur = TIMING.followEaseClose;
    this.play(follow.shot, 'ease', follow.dur);
  };
  // finished stream with no result to reveal (or one already shown): settle at HOME
  Camera.prototype.onSettled = function () {
    this.sync();
    this.mode = 'settled';
    this.revealHead = 1.2;
    this.focus = null;
    if (this.model) this.model.focus = null;
    this.queue = [];
    this.closeLeft = 0;
    if (this.shot && this.shot.kind === 'home') this.goHome('settled', TIMING.homeSettled);
    else if (this.shot) this.shot.holdFor = Math.min(this.shot.holdFor, (this.now - this.shot.t0) + 3);
  };
  // directed (true) or fixed wide (false). Either way the camera eases from where it is; the plan's state carries over:
  // a result in flight to the image plane (or still queued) finishes in place and is handed over when its light is done;
  // one already held at the image plane is handed over on the way back; an edit keeps its glow (fixed) or gets its
  // ease (directed); a computing stream resumes close-ups after a short HOME.
  Camera.prototype.setDirected = function (on, opts) {
    on = !!on;
    this.explicitWide = !on && !(opts && opts.automatic);
    if (on === this.directed) return;
    this.sync();
    this.directed = on;
    if (!this.held) this.replan();   // held: the choice counts from the release
  };
  // keep the view as the viewer has it now (true), or give the camera back to the chosen direction (false)
  Camera.prototype.setHeld = function (on) {
    on = !!on && !!this.model;
    if (on === this.held) return;
    this.sync();
    this.held = on;
    // released: the camera returns at once (no resume delay for an earlier drag), unless a drag is under way
    if (!on && this.resumeAt !== Infinity) this.paused = false;
    this.replan();
    if (this.onHold) this.onHold(on);
  };
  // moves() may have changed: carry the plan's state over (see setDirected)
  Camera.prototype.replan = function () {
    this.queue = [];
    this.closeLeft = 0;
    if (!this.model || !this.shot) return;
    var reason = null;
    if (!this.moves()) {
      if (this.mode === 'reveal' || this.mode === 'reveal-hold') {
        if (this.inPlace) reason = 'reveal';
        else if (this.reveal) { reason = 'reveal'; this.inPlace = { at: this.reveal.t0 + this.reveal.dur }; }
        else if (this.revealHead !== null && this.revealHead < 1) {
          // the follow was still queued (a switch's settle): run the light in place now
          reason = 'reveal';
          this.reveal = { t0: this.now, dur: TIMING.revealFixed };
          this.revealHead = 0;
          this.inPlace = { at: this.now + TIMING.revealFixed };
        } else { reason = 'result'; this.mode = 'settled'; }
        if (reason === 'reveal') this.mode = 'reveal';
      }
      var wasClose = this.layout === 'close';
      var hold = this.mode === 'edit' ? TIMING.fixedEdit : TIMING.homeCompute;
      if (this.mode === 'edit' && this.attemptAt !== undefined) {
        // the glow lasts from the attempt's start, as it would have in fixed wide
        var left = TIMING.fixedEdit[0] - (this.now - this.attemptAt);
        hold = [Math.max(left, 2), Math.max(left, 2) + 0.5];
      }
      this.play(this.shotFor('home', { hold: hold }), 'ease', TIMING.toggleEase, reason || 'toggle');
      // a held result leaves for its panel now (a return from a close-up hands it over in play(); from HOME do it here)
      if (reason === 'result' && !wasClose && this.onReturnHome) {
        try { this.onReturnHome('result'); } catch (e) { if (window.console) console.error(e); }
      }
      return;
    }
    // back to direction: from the still wide view into the plan, starting at HOME
    var h = this.mode === 'compute' ? TIMING.directedHome
      : this.mode === 'edit' ? [1.5, 2]
      : this.mode === 'idle' ? TIMING.homeIdle : TIMING.homeSettled;
    if (this.mode === 'reveal' && this.inPlace) h = [this.inPlace.at - this.now + 6, this.inPlace.at - this.now + 8];
    if (this.mode === 'edit' && this.focus) {
      this.queue.push({ shot: this.shotFor('edit', { focus: this.focus, hold: TIMING.editHold }), transition: 'ease', dur: TIMING.editEase, mode: 'edit' });
      this.closeLeft = 1;
    }
    // a toggle hands nothing over: its own reason, so a stale 'result' does not hold the selector again
    this.play(this.shotFor('home', { hold: h }), 'ease', TIMING.toggleEase, this.inPlace ? 'reveal' : 'toggle');
  };

  Camera.prototype.userActive = function (active) {
    this.sync();
    if (active) { this.paused = true; this.resumeAt = Infinity; }
    else this.resumeAt = this.now + TIMING.resume;
  };

  Camera.prototype.next = function () {
    if (!this.moves()) {
      // fixed wide: no close-ups; the state moves on (an edit's glow ends, a reveal settles), the camera stays HOME
      this.queue = [];
      this.closeLeft = 0;
      if (this.mode === 'edit') this.mode = 'compute';
      else if ((this.mode === 'reveal' || this.mode === 'reveal-hold') && !this.inPlace && !this.reveal) this.mode = 'settled';
      if (this.shot.layout !== 'home') { this.play(this.shotFor('home', { hold: TIMING.homeCompute }), 'ease', TIMING.toggleEase); return; }
      this.shot.holdFor = (this.now - this.shot.t0) + pick(TIMING.homeCompute);
      return;
    }
    if (this.queue.length) {
      var q = this.queue.shift();
      if (q.mode) this.mode = q.mode;
      this.play(q.shot, q.transition, q.dur, q.reason);
      return;
    }
    var close = this.shot.layout === 'close';
    if (this.mode === 'compute' || this.mode === 'edit') {
      this.mode = 'compute';
      if (close && this.closeLeft > 0) {
        // within a sequence: cut on a progress beat; with no beats ease slowly
        this.closeLeft--;
        this.play(this.nextComputeShot(), this.beatCut ? 'cut' : 'ease', 3.5);
      } else if (close) this.goHome('compute', TIMING.homeCompute, TIMING.easeOut);
      else {
        this.closeLeft = Math.random() < TIMING.closeExtra ? 2 : 1;
        this.play(this.nextComputeShot(), 'ease', TIMING.easeIn);
      }
      return;
    }
    if (this.mode === 'reveal' || this.mode === 'reveal-hold') this.mode = 'settled';
    var idle = this.mode === 'idle';
    if (close) this.goHome(idle ? 'idle' : 'settled', idle ? TIMING.homeIdle : TIMING.homeSettled, TIMING.easeOut);
    else {
      this.closeLeft = 0;
      this.play(idle ? this.shotFor('glass', { hold: TIMING.settledClose }) : this.restCloseShot(), 'ease', TIMING.easeIn);
    }
  };

  // per frame: the camera pose (eye, target, fov), or null while the viewer owns the camera (a drag, a held view)
  Camera.prototype.update = function (now) {
    var dt = this.lastNow === undefined ? 0 : Math.max(0, Math.min(now - this.lastNow, 0.2));
    this.lastNow = now;
    this.now = now;
    if (!this.model || !this.shot) return null;
    this.updateFit(dt);
    if (this.reveal) {
      var u = (now - this.reveal.t0) / this.reveal.dur;
      this.revealHead = u >= 1 ? 1.2 : travel(u) * 1.03;
      if (u >= 1) this.reveal = null;
    }
    if (this.inPlace && now >= this.inPlace.at) {
      // an in-place reveal is done: settle and hand the result over as a return home does
      this.inPlace = null;
      if (this.mode === 'reveal') this.mode = 'settled';
      this.homeReason = 'result';
      this.homeAt = Math.max(this.homeAt, now);
      if (this.onReturnHome) { try { this.onReturnHome('result'); } catch (e) { if (window.console) console.error(e); } }
    }
    if (this.layoutAnim) {
      var a = this.layoutAnim, k = (now - a.t0) / a.dur;
      this.layoutK = a.from + (a.to - a.from) * ease(k);
      if (k >= 1) { this.layoutK = a.to; this.layoutAnim = null; }
    }
    if (this.held) {
      if (now - this.shot.t0 >= this.shot.holdFor) this.next();   // the plan's state moves on, the camera does not
      this.beat = false;
      return null;
    }
    if (this.paused) {
      if (now < this.resumeAt) { this.beat = false; return null; }
      this.paused = false;
      // resume: ease from where the user left the camera into the current shot
      // The light kept moving during the drag. A follow must resume at that distance or go to its hold.
      if (this.shot.kind !== 'follow') this.shot.t0 = now - 0.01;
      this.from = { eye: this.pose.eye.clone(), target: this.pose.target.clone(), fov: this.pose.fov, dur: TIMING.resumeEase, t0: now };
    }
    var tau = now - this.shot.t0;
    var held = tau >= this.shot.holdFor;
    var beatWait = this.mode === 'compute' && !this.queue.length && this.shot.layout === 'close' && this.closeLeft > 0;
    if (beatWait) {
      // cut points snap to the next progress beat after the hold; a travel shot ends on its own; no beats: ease on
      if (this.shot.kind === 'travel' ? held : (held && this.beat)) { this.beatCut = this.beat; this.next(); }
      else if (tau >= this.shot.holdFor + 6) { this.beatCut = false; this.next(); }
    } else if (held) { this.beatCut = false; this.next(); }
    this.beat = false;
    tau = now - this.shot.t0;
    var p = this.shot.pose(tau);
    if ((this.shot.kind === 'follow' || this.shot.kind === 'image') && this.fitCur.revealScale > 1) {
      p.eye.sub(p.target).multiplyScalar(this.fitCur.revealScale).add(p.target);
    }
    if (this.from) {
      var e = ease((now - this.from.t0) / this.from.dur);
      if (e >= 1) this.from = null;
      else {
        var eye = this.from.arc ? arcLerp(this.from.eye, p.eye, this.from.arc, e) : this.from.eye.clone().lerp(p.eye, e);
        p = { eye: eye, target: this.from.target.clone().lerp(p.target, e), fov: this.from.fov + (p.fov - this.from.fov) * e };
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
  // Which design case is on air. Candidates are cases (one per tab); the page picks the attempt a case shows. Auto: a
  // fresh result first (from a case not on air a moment ago, not one the viewer saw revealed recently), then a case
  // where an attempt just started (edited attempts first), then rotation among running cases (least recently on air).
  // With many cases no running case starves: one kept off air too long goes ahead of results. With nothing running,
  // the newest result (by its durable finish time). Switches other than results wait for the camera to be HOME where
  // they can (a switch lands on HOME); nothing cuts a reveal or an edit. A click holds a case (auto off) until AUTO.
  // "Running" is the page's verdict: an attempt that runs, is not lost and not superseded; a quiet (late) long run
  // stays running but is not fresh activity. Lost, superseded, failed and cancelled attempts are never candidates.
  // Pending events are keyed by attempt: a start on one branch never cancels another branch's pending result.
  var SEL = {
    resultDwell: 6,        // a result elsewhere: after this long on the current case
    settleStart: 12,       // ... after this long when it came on air for a start
    settleRotate: 22,      // ... after this long when it came on air by rotation
    resultGap: 24,         // between result-driven switches
    resultStale: 25,       // ... from a case off air at least this long
    repeat: 75,            // a case's result within this long of its last reveal is not urgent
    resultTTL: 40, startTTL: 25, minorTTL: 30,
    startDwell: 14, startDwellMany: 20,
    rotate: 42, rotateMany: 34, rotateFinished: 18,
    starve: 28,            // a running case off air longer than starve * cases (>= starveMin) goes first
    starveMin: 120,
    homeWait: 22,          // switches (not results) wait for HOME at most this much longer
    idleDwell: 18,
    many: 5
  };
  function Selector() {
    this.auto = true;
    this.featured = null;
    this.why = null;         // {kind, attempt}: the pending event that put the featured case on air (null: other)
    this.since = 0;
    this.protectUntil = 0;
    this.pending = [];
    this.lastOnAir = Object.create(null);     // case key -> last time on air (kept current while on air)
    this.firstSeen = Object.create(null);
    this.lastReveal = Object.create(null);
    this.lastResultSwitch = -1e9;
    this.camera = null;      // optional: the Camera (default: the page's camera)
  }
  // protectFor: no start/rotation switch for this long; settle: no result switch either (a case gets a real look);
  // why: the pending event behind the switch, if any
  Selector.prototype.feature = function (id, now, protectFor, settle, why) {
    if (id !== this.featured) { this.featured = id; this.since = now; }
    this.why = why ? { kind: why.kind, attempt: why.attempt } : null;
    this.settle = settle || SEL.resultDwell;
    this.lastOnAir[id] = now;
    this.protectUntil = now + (protectFor || 0);
    this.pending = this.pending.filter(function (p) { return p.id !== id; });
  };
  Selector.prototype.hold = function (id, now) { this.auto = false; this.feature(id, now, 0); };
  Selector.prototype.resume = function () { this.auto = true; };
  // seconds since a case was last on air (since it appeared, if never)
  Selector.prototype.offAir = function (id, now) {
    var t = this.lastOnAir[id] !== undefined ? this.lastOnAir[id] : this.firstSeen[id] !== undefined ? this.firstSeen[id] : now;
    return now - t;
  };
  // kind: 'result' | 'start'; id: the case key; attempt: the attempt key; edited (optional): a start with an edit record.
  // Only an event of the same attempt replaces a pending one
  Selector.prototype.event = function (kind, id, now, attempt, edited) {
    this.pending = this.pending.filter(function (p) { return p.attempt !== attempt; });
    if (kind === 'result') {
      // revealed on air: the page shows a result of the case on air there, its featured attempt's at once, another
      // attempt's (a parallel branch) at the next calm moment
      if (id === this.featured) { this.lastReveal[id] = now; return; }
      var urgent = now - (this.lastReveal[id] === undefined ? -1e9 : this.lastReveal[id]) > SEL.repeat;
      this.pending.push({ id: id, attempt: attempt, kind: kind, at: now, prio: urgent ? 3 : 1, edited: false });
    } else if (kind === 'start') this.pending.push({ id: id, attempt: attempt, kind: kind, at: now, prio: 2, edited: !!edited });
  };
  // cases: [{id, running, fresh, resultAt, atts}] in tab order: running = it has a running attempt, fresh = one of them
  // is not late, resultAt = its newest verified result's finish time (page clock), atts = attempt key -> 'running' |
  // 'result' for its eligible attempts (a pending event lives while its attempt is still that). busy / editBusy: the
  // page's protection (the camera's own is added). Returns the case key to show (or null: home)
  Selector.prototype.tick = function (now, cases, busy, editBusy) {
    var self = this, cam = this.camera || REG.camera;
    // a held view stays on its design: AUTO goes on once it is released
    if (cam) { busy = busy || cam.held || cam.isBusy(now); editBusy = editBusy || cam.editBusy(); }
    var home = !cam || cam.atHome();
    var ids = cases.map(function (s) { return s.id; });
    var byId = Object.create(null);
    cases.forEach(function (s) {
      byId[s.id] = s;
      if (self.firstSeen[s.id] === undefined) self.firstSeen[s.id] = now;
    });
    this.pending = this.pending.filter(function (p) {
      var ttl = p.prio === 3 ? SEL.resultTTL : p.prio === 2 ? SEL.startTTL : SEL.minorTTL;
      var c = byId[p.id], st = c && c.atts ? c.atts[p.attempt] : undefined;
      return !!c && st === (p.kind === 'result' ? 'result' : 'running') && now - p.at < ttl;
    });
    if (!cases.length) { this.featured = null; this.why = null; return null; }
    var running = cases.filter(function (s) { return s.running; });
    if (this.featured === null || ids.indexOf(this.featured) < 0) {
      var res = this.pending.filter(function (p) { return p.prio === 3; }).sort(function (a, b) { return b.at - a.at; })[0];
      var newest = cases.filter(function (s) { return s.resultAt !== null && s.resultAt !== undefined; })
        .sort(function (a, b) { return b.resultAt - a.resultAt; })[0];
      // a fresh running case before a quiet one; among them the last in tab order
      var fresh = running.filter(function (s) { return s.fresh !== false; });
      var live = fresh.length ? fresh : running;
      var first = res ? res.id : live.length ? live[live.length - 1].id : newest ? newest.id : cases[cases.length - 1].id;
      this.feature(first, now, 6, 0, res);
      return this.featured;
    }
    this.lastOnAir[this.featured] = now;
    // what happens to the case on air is already on air
    this.pending = this.pending.filter(function (p) { return p.id !== self.featured; });
    if (!this.auto || busy) return this.featured;
    var dwell = now - this.since;
    var many = cases.length >= SEL.many;
    var calm = !editBusy && now >= this.protectUntil;
    var sd = many ? SEL.startDwellMany : SEL.startDwell;
    var atHome = function (d) { return home || dwell > d + SEL.homeWait; };
    // a running case kept off air too long
    var others = running.filter(function (s) { return s.id !== self.featured; });
    others.sort(function (a, b) { return self.offAir(b.id, now) - self.offAir(a.id, now); });
    var starveAfter = Math.max(SEL.starveMin, SEL.starve * cases.length);
    var starving = many && others.length && this.offAir(others[0].id, now) > starveAfter ? others[0] : null;
    if (starving && calm && dwell > sd && atHome(sd)) { this.feature(starving.id, now, 8, SEL.settleRotate); return this.featured; }
    // a fresh result elsewhere (the newest), unless a more neglected case waits
    var result = this.pending.filter(function (p) { return p.prio === 3 && self.offAir(p.id, now) > SEL.resultStale; })
      .sort(function (a, b) { return b.at - a.at; })[0];
    if (result && starving && this.offAir(starving.id, now) > this.offAir(result.id, now)) result = null;
    if (result && dwell > Math.max(SEL.resultDwell, this.settle || 0) && now - this.lastResultSwitch > SEL.resultGap) {
      this.feature(result.id, now, 16, 0, result);
      this.lastReveal[result.id] = now;
      this.lastResultSwitch = now;
      return this.featured;
    }
    if (starving) return this.featured;
    // a start (edited first, then the oldest) or a repeat result elsewhere: at HOME
    var start = this.pending.filter(function (p) { return p.prio < 3; }).sort(function (a, b) {
      return b.prio - a.prio || (b.edited ? 1 : 0) - (a.edited ? 1 : 0) || a.at - b.at;
    })[0];
    if (start && calm && dwell > sd && atHome(sd)) {
      this.feature(start.id, now, 10, SEL.settleStart, start);
      if (start.prio === 1) this.lastReveal[start.id] = now;
      return this.featured;
    }
    // rotation among running cases (the least recently on air)
    var cur = byId[this.featured];
    var limit = cur && cur.running ? (many ? SEL.rotateMany : SEL.rotate) : SEL.rotateFinished;
    if (others.length && calm && dwell > limit && atHome(limit)) { this.feature(others[0].id, now, 8, SEL.settleRotate); return this.featured; }
    // nothing running: the newest result stays on air
    if (!running.length && calm && dwell > SEL.idleDwell && home) {
      var has = function (s) { return s && s.resultAt !== null && s.resultAt !== undefined; };
      var latest = cases.filter(has).sort(function (a, b) { return b.resultAt - a.resultAt; })[0];
      if (latest && latest.id !== this.featured && (!has(cur) || latest.resultAt > cur.resultAt)) this.feature(latest.id, now, 0);
    }
    return this.featured;
  };

  window.LiveDirector = { Camera: Camera, Selector: Selector, TIMING: TIMING, SELECT: SEL };
})();
