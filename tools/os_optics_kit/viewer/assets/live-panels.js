/* Live broadcast: the operations panels drawn over the 3D stage. Left: the seats, one per solution (the files that
   name it share the seat; a design case that names none has a seat of its own: live.js "groups"), with its title and
   the agents at work on it, each with its running attempts as rows ("v3 · a2") and a brief unfurl of every action.
   Right: results (the featured attempt's spot plots large, its parent chain's results as a trail, the other cases'
   latest results compact). Bottom: the instrument deck: recent commands (case, verb, target), one activity lane per
   case (Engine progress records over recent time, with its commands and results marked), the interaction rate with
   its recent history, and the numbers (running attempts, ended attempts, each case's newest verified targets). Top:
   the version tree of a case (VersionTree, a popover under its tab) and the Earlier picker of the archived cases
   (Earlier, at the end of the case strip). Commands (a dispatched run or edit) are counted apart from Engine progress
   records. Every item names its own case and attempt. Requirements draws the whole-workspace scope's cards, one per
   requirement.
   The rate counts events: every live interaction observed on the channel counts one, by its seat: a dispatch (a run
   or an edit starting), an Engine progress record, and a run's end (a result handed back, a failure or a stop; the
   result's snapshot is that end's payload, not another event). The big number is events per second over the last
   EV_WIN seconds; the bars are events per second in each RATE_BIN; commands keep their own count and marks.
   Exposes window.LivePanels. */
(function () {
  'use strict';

  // the Live page's strings (live-i18n.js); English when it is absent
  var LT = window.LT || (function () {
    var f = function (t, v) { return String(t).replace(/\{(\w+)\}/g, function (m, k) { return v && k in v ? v[k] : m; }); };
    f.word = function (w) { return w; }; f.lang = function () { return 'en'; }; f.onChange = function () {}; return f;
  })();
  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function rgbOf(hex) { var n = parseInt(String(hex).slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
  function rgba(rgb, a) { return 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + clamp(a, 0, 1).toFixed(3) + ')'; }
  // the canvases' colours come from the theme (live-theme.js reads them from live.css); without it, the dark ones
  var DARK = { blend: 'lighter', grid: [150, 190, 220], ink: [230, 240, 248], hot: [255, 255, 255], slot: [150, 200, 235],
    scale: [170, 205, 230], spotBlend: 'screen', spotRing: [150, 200, 235], spotRms: [220, 235, 250], spotLift: true };
  function theme() { return window.LiveTheme ? window.LiveTheme.get() : DARK; }
  function seatRGB(rgb) { return window.LiveTheme ? window.LiveTheme.seat(rgb) : rgb; }
  function seatTextRGB(rgb) { return window.LiveTheme ? window.LiveTheme.seatText(rgb) : rgb; }
  var NICE = [0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10];
  var TRACE_S = 120;          // the activity lanes' window (s)
  // Every design case has a seat, and a workspace soon holds a dozen. The seats column and the activity lanes show
  // the most active ones (rankSeats, pickSeats) and fold the rest away:
  var SEATS_SHOWN = 8;        // seats drawn in the column (fewer where the column is too short for their slots)
  var SEAT_MIN_H = 64;        // a seat's least slot (px)
  var SEAT_OPEN_H = 40;       // and its least slot while the folded seats are unfolded
  var IDLE_H = 22;            // the line that stands for the folded seats (px)
  var TRACE_LANES = 8;        // activity lanes at most; fewer where the panel is too short (TRACE_LANE_MIN each)
  var TRACE_LANE_MIN = 26;    // a lane's least height (px): its name's line and a trace one can read
  // what an instrument asks of the deck (fitDeck, px): a lane with its gap, the time axis under the lanes, the rate's
  // plot under its number, the gap between two counts
  var TRACE_LANE_H = 48, TRACE_AXIS_H = 14, RATE_PLOT_H = 46, NUM_GAP = 6;
  // A burst's afterglow: each second keeps this share of the trace's height from the second before, so a run of one
  // second (a few pixels wide in the window) leaves a slope the eye finds. The ticks along the lane's base and the
  // rate at its name stay the counted records.
  var TRACE_HOLD = 0.72;
  var RATE_BIN = 10, RATE_N = 30; // the rate history: 10 s bins over five minutes
  var EV_WIN = 10;            // the rate now: events per second over the last 10 s
  var LOG_MAX = 40;           // command rows kept (the deck shows what fits)
  var RECENT_FINISHED_S = 50; // an ended attempt stays as a row on its seat this long
  var NEUTRAL = '#a9c3d6';    // the accent of what has no seat (an archived case's attempt)
  // Between two calls of the agent's (nothing runs, nothing reported) the activity panel shows a quiet pulse with the
  // time since the last one, "last call 12 s ago", and the seat of that call says "last call"; after WAIT_S the pulse
  // rests. It claims no more than it knows: the agent may be thinking or done, which no record says (D7).
  var THINK_S = 3;            // the pulse shows from this many seconds after the last event
  var WAIT_S = 180;           // and rests from this many on
  var PENDING_S = 5;          // a result still being checked this many seconds after its run says so
  var RERUN_ASK_S = 3;        // the command that recomputes a result is asked for this often while it is shown
  var HOST_ANSWER_S = 10;     // a workbench asked to recompute says within this many seconds whether it started
  var HOST_CONFIRM_S = 600;   // or, when it asks the viewer to confirm first ('confirming'), within this many after that
  var HOST_RUN_S = 120;       // and a run it started appears within this many seconds, else the button opens again
  var WORD_ROOM = 28;         // a name shortened before the seat's word keeps this much (px), else it steps aside
  var CMD_SEAT = '~cmd';      // the seat key of a command that names no listed solution (live.js commandSeat)
  var SCRIPT = 'script';      // the activity (and 01 verb) of a script's attempt (live.provider SCRIPT_ACTIVITY)

  // the met fraction of a result's targets
  function score(targets) {
    targets = targets || [];
    var met = 0, judged = 0;
    targets.forEach(function (x) {
      if (x.assessment === 'MET') { met++; judged++; } else if (x.assessment === 'UNMET') judged++;
    });
    return { met: met, total: targets.length, judged: judged, all: targets.length > 0 && met === targets.length };
  }
  function powerOnly(targets) {
    return !!(targets && targets.length && targets.every(function (x) { return x.metric === 'power_W'; }));
  }
  function scopeOf(targets) {
    var sc = score(targets), notes = [];
    if (powerOnly(targets)) notes.push(LT('The targets cover power only. Image quality and stray light are separate checks.'));
    if (sc.total > sc.judged) notes.push(LT('{n} targets undecided', { n: sc.total - sc.judged }));
    return notes.join(' · ');
  }
  function scoreTone(sc, targets) {
    if (sc.judged > sc.met) return 'unmet';
    return sc.all && !powerOnly(targets) ? 'met' : 'neutral';
  }
  // a current result in one mark, for the rows, chips and tabs: its targets met ("3/4", toned met or unmet). Without
  // declared targets there is nothing to meet or miss: the mark only says it was computed, in a tone of its own.
  // Where the Engine qualifies the result (modelNote) the mark is `noted`: a dotted line under it, never in the colour
  // of a pass (live.css), and the Engine's words for a screen reader (`said`), as the tooltip has them (resultAbout)
  function resultMark(snapshot) {
    var sc = score(snapshot.targets), note = modelNote(snapshot);
    var text = sc.total ? sc.met + '/' + sc.total : LT.word(snapshot.execution_outcome === 'PARTIAL' ? 'partial' : 'done');
    var scope = scopeOf(snapshot.targets);
    return { text: text, tone: scoreTone(sc, snapshot.targets) + (note ? ' noted' : ''),
      said: scope || note ? [text, scope, note && note.text].filter(Boolean).join(', ') : '' };
  }
  // the words a screen reader says for a mark drawn as `node`, where they are more than its text
  function sayMark(node, said) {
    if ((node.getAttribute('aria-label') || '') === (said || '')) return;
    if (said) { node.setAttribute('role', 'img'); node.setAttribute('aria-label', said); }
    else { node.removeAttribute('role'); node.removeAttribute('aria-label'); }
  }
  // (`earlier`: it stands on the card of an attempt that runs or failed, which must not read as finished itself)
  function untargeted(snapshot, earlier) {
    var partial = snapshot.execution_outcome === 'PARTIAL';
    return LT(earlier ? (partial ? 'Earlier run partly finished' : 'Earlier run finished')
      : partial ? 'Computation partly finished' : 'Computation finished') + ' · ' + LT('no acceptance target set');
  }
  // what the Engine says of the model a result was computed with, apart from its targets: null while there is nothing
  // to add (hub.compact_summary: in_model_scope, engine_status)
  function modelNote(snapshot) {
    if (snapshot.in_model_scope === false) {
      return { cls: 'out', key: "Outside the model's scope", text: LT("Outside the model's scope"),
        why: LT('Part of this result is outside what the optical model covers. The light paths are still shown.') };
    }
    if (snapshot.engine_status === 'UNKNOWN') {
      return { cls: 'open', key: 'Engine status: undetermined', text: LT('Engine status: undetermined'),
        why: LT('The Engine left some quantities undetermined. Targets are judged separately.') };
    }
    return null;
  }
  // what a mark leaves out, for its title: that no target is set, and what the Engine says of the model
  function resultAbout(snapshot) {
    var said = snapshot.targets && snapshot.targets.length ? [] : [untargeted(snapshot)], note = modelNote(snapshot);
    var scope = scopeOf(snapshot.targets);
    if (scope) said.push(scope);
    if (note) said.push(note.text);
    return said.join(' · ');
  }
  // a script's evaluations on its run row (live.provider): how many, and the best so far; `long` (its tooltip): also
  // that its declared targets were not assessed, where no evaluation assessed them (the row has no room for that)
  function scriptNote(a, long) {
    if (!a || a.activity !== 'script' || !a.evaluations) return '';
    var n = LT(a.evaluations === 1 ? '{n} evaluation' : '{n} evaluations', { n: a.evaluations });
    var b = a.best, bt = b && b.targets;
    // (declared targets nobody assessed are no "0 of N": the best is only of evaluations that assessed them)
    var judged = bt && (bt.met || bt.unmet || bt.indeterminate);
    if (bt && bt.declared && judged) return n + ' · ' + LT('best {met}/{total}', { met: bt.met, total: bt.declared });
    if (b && typeof b.merit === 'number' && isFinite(b.merit)) return n + ' · ' + LT('best merit {m}', { m: b.merit.toPrecision(3) });
    if (long && a.targetsAssessed === false) return n + ' · ' + LT('targets not assessed');
    return n;
  }
  // a finished attempt without a current result, in the hub's words (its result_state): 'pending' while it is still
  // being verified (or its verdict is on the way), else why there is none: 'replaced' (another run is in its run
  // directory now), 'not current' (verified and failed integrity or freshness), 'other input' (its run directory holds
  // a run of other Project content than its version's), 'no result' (it recorded none). null for every other attempt
  // (running, failed, cancelled, lost, or with its result current)
  function resultWord(a, isCurrent) {
    if (!a || a.status !== 'finished' || isCurrent(a)) return null;
    var rs = a.resultState;
    return rs === 'replaced' ? 'replaced' : rs === 'not-current' ? 'not current' : rs === 'other-input' ? 'other input'
      : rs === 'none' ? (a.activity ? 'analysis done' : 'no result') : 'pending';
  }
  // what a result word means, for the titles of the dimmed places that show it
  var RESULT_WHY = {
    'replaced': 'another run is in its run directory now',
    'not current': 'its run failed the integrity or freshness check',
    'other input': 'the run directory holds a run of other Project content',
    'no result': 'it recorded no result',
    'analysis done': 'an analysis of this version: it wrote no run to show'
  };
  function resultWhy(word) { return RESULT_WHY[word] || ''; }
  // what it means for the stage, on the card and on the closed Figure button; the hub's result_reasons follow it
  var RESULT_HELP = {
    'pending': 'This result is still being checked. Its beam appears once it passes.',
    'replaced': "Another run has taken this run's folder, so its beam is not shown.",
    'not current': 'The old result did not pass the current check, so its beam is not shown.',
    'other input': 'The run folder holds a run of a different Project, so its beam is not shown.'
  };
  var RUN_GONE = "This run's folder has been deleted or moved, so its beam is not shown.";
  // what became of a recomputation the workbench was asked for (embed-bridge.js os-optics.recompute.status), by its
  // state, and for "refused" by its reason
  var HOST_SAID = {
    'sent': 'Asking the app to recompute…',
    'confirming': 'Confirm the recomputation in the app to start it.',
    'started': 'The app is recomputing. The new run appears here when it starts; this record stays as it is.',
    'finished': 'The app has finished recomputing.',
    'failed': 'The recomputation failed in the app. This record stays as it is: try again, or copy the command.',
    'silent': 'The app did not answer. Copy the command instead.',
    'lost': 'The app said it started, but no new run has appeared. Try again, or copy the command.',
    'unsent': 'The app could not be asked. Copy the command instead.',
    'refused': 'The app did not start the recomputation. Copy the command instead.',
    'WORKSPACE_READ_ONLY': 'The app may not write to this workspace, so it cannot start a new run here. Copy the command and run it where the workspace can be written.',
    'BUSY': 'The app is busy with another run. Try again when it is done, or copy the command.',
    'DECLINED': 'The recomputation was not started.',
    'KIT_UNAVAILABLE': 'The app has no Kit to run it with. Copy the command instead.',
    'reset': 'The connection to the app was reset; it may still be recomputing. Check before pressing again.'
  };
  function hostSaid(ask) {
    if (!ask) return '';
    return LT(ask.state === 'refused' && ask.reason && HOST_SAID[ask.reason] ? HOST_SAID[ask.reason] : HOST_SAID[ask.state] || '');
  }
  // the run directories the hub gives a recomputation of an attempt that ran in `dir` (hub.recompute): the next free
  // of "<dir>-recomputed", "<dir>-recomputed-2", ...
  function recomputes(dir, other) {
    if (typeof dir !== 'string' || !dir || typeof other !== 'string') return false;
    var tail = other.slice(dir.length);
    return other.indexOf(dir) === 0 && /^-recomputed(-[1-9][0-9]*)?$/.test(tail);
  }
  var REASON = {
    'ENGINE_CHANGED': 'the Engine has changed since the run',
    'CATALOG_CHANGED': 'the catalog has changed since the run',
    'PHYSICS_CHANGED': 'the optical inputs no longer match the run',
    'TARGETS_CHANGED': 'the targets no longer match the run',
    'OTHER_PROJECT_CHANGED': 'the Project no longer matches the run',
    'CONFIGURATIONS_CHANGED': 'the configurations no longer match the run',
    'CONFIGURATION_NOT_IN_RUN': 'the run does not include this configuration',
    'PROJECT_NOT_CHECKED': 'the Project does not pass the current Engine check',
    'ENGINE_REQUEST_NOT_AVAILABLE': 'the Project does not pass the current Engine check',
    'PROJECT_SCHEMA_UNSUPPORTED': 'the recorded file is not an OS Optics Project',
    'PROJECT_UNAVAILABLE': 'its Project file is missing',
    'RUN_INTEGRITY_FAILED': 'the run files are damaged or were changed',
    'RUN_INCONSISTENT_SNAPSHOT': 'the run files are damaged or were changed',
    'RUN_PROJECT_HASH_MISMATCH': 'the run files are damaged or were changed',
    'RUN_UNREADABLE': 'the run files cannot be read',
    'SCENE_UNREADABLE': 'the run files cannot be read',
    'FILE_READ_FAILED': 'the run files cannot be read',
    'RUN_MISSING': 'the run folder is missing',
    'RUN_INCOMPLETE': 'the run files are incomplete'
  };
  function resultHelp(a, isCurrent) {
    var word = resultWord(a, isCurrent), help = RESULT_HELP[word];
    if (!help) return '';
    if (word === 'replaced' && (a.resultReasons || []).indexOf('RUN_MISSING') >= 0) return LT(RUN_GONE);
    var why = (a.resultReasons || []).map(function (code) { return REASON[code] ? LT(REASON[code]) : code; });
    return why.length ? LT('{help} Reason: {reason}.', { help: LT(help), reason: why.join(LT(', ')) }) : LT(help);
  }
  // the same Project would fail again: the Project itself is what the check could not read
  function projectAtFault(a) {
    return (a.resultReasons || []).some(function (code) { return /^PROJECT_/.test(code) && code !== 'PROJECT_UNAVAILABLE'; });
  }
  // Copies the text of `code`. An embedded page may not write to the clipboard: the text is then selected and copied
  // as a selection, else it stays selected for the keyboard. done(true | false)
  function copyText(code, done) {
    var select = function () {
      var range = document.createRange(), sel = window.getSelection(), ok = false;
      range.selectNodeContents(code);
      sel.removeAllRanges(); sel.addRange(range);
      try { ok = document.execCommand('copy'); } catch (e) { /* left selected */ }
      done(ok);
    };
    if (!(navigator.clipboard && navigator.clipboard.writeText)) { select(); return; }
    navigator.clipboard.writeText(code.textContent).then(function () { done(true); }, select);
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
  // On paper, source-over would paint the last wavelength over all the others at the same landing point. Mix
  // coincident colours first, then apply the paper contrast to the mixture. Keep separate landings separate,
  // even when their dots happen to overlap at this zoom. Cache the groups across the reveal's animation frames.
  var paperSpots = new WeakMap();
  function paperLayers(rays, U) {
    if (paperSpots.has(rays)) return paperSpots.get(rays);
    var hits = new Map(), groups = new Map();
    rays.forEach(function (ray, i) {
      (ray.points || []).forEach(function (p) {
        // Coordinates in mm. Round off floating-point noise, including opposite signs at the optical axis.
        var key = Math.round(p[0] * 1e9) + ',' + Math.round(p[1] * 1e9);
        var hit = hits.get(key);
        if (!hit) { hit = { p: p, layers: [] }; hits.set(key, hit); }
        if (hit.layers[hit.layers.length - 1] !== i) hit.layers.push(i);
      });
    });
    hits.forEach(function (hit) {
      var key = hit.layers.join(','), group = groups.get(key);
      if (!group) {
        // The same screen blend as the dark plot, without the lift for a dark background.
        var mix = [0, 0, 0];
        hit.layers.forEach(function (i) {
          var rgb = U.wavelengthRGB(rays[i].wavelength_nm) || [0.8, 0.85, 0.9];
          for (var j = 0; j < 3; j++) mix[j] += rgb[j] * (1 - mix[j]);
        });
        group = { mix: mix, points: [] }; groups.set(key, group);
      }
      group.points.push(hit.p);
    });
    var layers = Array.from(groups.values());
    paperSpots.set(rays, layers);
    return layers;
  }
  // a field's real ray landing points (mm, about the field centroid), every wavelength overlaid in its colour, around
  // a scale ring of radius `half` (mm)
  function drawSpot(cv, field, half, U, opt) {
    opt = opt || {};
    var g = cv.getContext('2d'), px = cv.width, c = px / 2;
    var k = (px * 0.40) / half;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.clearRect(0, 0, px, px);
    var s = px / 64, th = theme();
    g.globalCompositeOperation = 'source-over';
    g.strokeStyle = rgba(th.spotRing, opt.dim ? 0.08 : 0.13);
    g.lineWidth = Math.max(1, s * 0.75);
    g.beginPath(); g.arc(c, c, half * k, 0, Math.PI * 2); g.stroke();
    g.beginPath();
    g.moveTo(c, c - half * k * 1.18); g.lineTo(c, c - half * k * 0.82); g.moveTo(c, c + half * k * 0.82); g.lineTo(c, c + half * k * 1.18);
    g.moveTo(c - half * k * 1.18, c); g.lineTo(c - half * k * 0.82, c); g.moveTo(c + half * k * 0.82, c); g.lineTo(c + half * k * 1.18, c);
    g.stroke();
    if (!field) return;
    if (typeof field.rms_mm === 'number' && field.rms_mm > 0 && !opt.tiny) {
      g.setLineDash([s * 1.5, s * 2.5]);
      g.strokeStyle = rgba(th.spotRms, opt.dim ? 0.1 : 0.2);
      g.beginPath(); g.arc(c, c, Math.min(field.rms_mm * k, px * 0.48), 0, Math.PI * 2); g.stroke();
      g.setLineDash([]);
    }
    // on the dark, 'screen' keeps overlapping wavelengths coloured where 'lighter' would burn them to white; on the
    // light theme's panel the dots are inked as the stage inks its light (the wavelength's hue, deepened as far as
    // it takes to read on paper) and laid over each other
    g.globalCompositeOperation = th.spotBlend;
    var reveal = opt.reveal === undefined ? 1 : opt.reveal;
    var r = (opt.tiny ? 1.1 : 0.85) * s * (opt.dot || 1);
    var inked = !th.spotLift && window.LiveTheme;
    var rays = field.rays || [];
    if (inked && rays.length > 1) rays = paperLayers(rays, U);
    rays.forEach(function (ray) {
      var rgb = ray.mix || U.wavelengthRGB(ray.wavelength_nm) || [0.8, 0.85, 0.9];
      var col = inked ? window.LiveTheme.ink(rgb).map(function (v) { return Math.round(v * 255); })
        : rgb.map(function (v) { return Math.round(clamp(th.spotLift ? v * 0.82 + 0.16 : v * 0.72, 0, 1) * 255); });
      var pts = ray.points || [];
      var n = Math.ceil(pts.length * reveal);
      g.fillStyle = rgba(col, (opt.dim ? 0.4 : inked ? 0.85 : 0.6));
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
    this.ctx = ctx;           // {live, seats(), isCurrent(a), isRunning(a), featuredId(), pinned(), caseOf(a), vtag(a),
                              //  prior(a), trail(a), newestResult(case), newestAgent(case), U: helpers,
                              //  recompute(a) -> a promise of {command} that runs its recorded Project again; optional,
                              //  the page's scope (live.js): mine(a), mineCase(case), counts(case, a), origin(a),
                              //  caseOrigin(case) -> the label of another conversation's attempt or case, or '';
                              //  optional, the page's groups: seatCases(seat) -> the cases a seat stands for
                              //  (default: the case of the seat's key), rowTag(a) -> an attempt's name on its seat;
                              //  optional, the conversation as a label: seatNote(seat), attemptNote(a) -> text or ''}
    this.U = ctx.U;
    this.seatsEl = document.getElementById('seats');
    this.resultsEl = document.getElementById('results');
    this.moreEl = document.getElementById('results-more');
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
    this.logged = Object.create(null);   // attempt key -> true: its command is in the list
    this.loggedCmd = Object.create(null);   // a command record (time|label) -> true: its row is in the list
    this.thinking = { on: false, waiting: false, gap: 0, seat: null, text: '' };
    this.seatEls = Object.create(null);        // case key -> {root, act, runs, rows: {attempt key -> row}}
    this.bins = Object.create(null);           // second -> {seat key -> records}
    this.ticks = [];          // {t, seat, kind: 'dispatch'|'result', all}
    this.feat = { key: '', el: null, spots: [], animT0: 0, half: 1 };
    // attempt key -> {id, state, at, reason, message}: the recomputation the workbench was last asked for, per attempt
    this.asks = Object.create(null);
    var self = this;
    window.addEventListener('os-optics:recompute-status', function (e) { self.heard(e.detail); });
    // a new authentication (or its end): the workbench answers nothing asked before it (resetAsks)
    window.addEventListener('os-optics:recompute-reset', function () { self.resetAsks(); });
    this.recentKey = '';
    this.numsKey = '';
    this.slotH = 0;
    this.lastSlow = 0;
    this.rect = {};
    this.rc = new Map();
    this.buildResults();
    this.buildNums();
  }

  // the page's scope (live.js "scope"); without it every attempt and case is this design's
  Panels.prototype.mine = function (a) { return this.ctx.mine ? this.ctx.mine(a) : true; };
  Panels.prototype.mineCase = function (C) { return this.ctx.mineCase ? this.ctx.mineCase(C) : true; };
  Panels.prototype.counts = function (C, a) { return this.ctx.counts ? this.ctx.counts(C, a) : true; };
  Panels.prototype.origin = function (a) { return this.ctx.origin ? this.ctx.origin(a) : ''; };
  Panels.prototype.caseOrigin = function (C) { return this.ctx.caseOrigin ? this.ctx.caseOrigin(C) : ''; };
  // the cases a seat stands for, and an attempt's name on its seat
  Panels.prototype.seatCases = function (seat) {
    if (this.ctx.seatCases) return this.ctx.seatCases(seat);
    var C = this.ctx.live.cases[seat.key];
    return C ? [C] : [];
  };
  Panels.prototype.rowTag = function (a) { return this.ctx.rowTag ? this.ctx.rowTag(a) : this.ctx.vtag(a); };

  Panels.prototype.buildResults = function () {
    var r = this.resultsEl;
    r.innerHTML = '';
    this.featEl = el('section', 'feat');
    this.receiverEl = el('section', 'receivers');
    this.receiverEl.hidden = true;
    this.sidesEl = el('section', 'receivers sides');
    this.sidesEl.hidden = true;
    this.recentEl = el('section', 'recent');
    r.appendChild(el('i', 'edge'));
    r.appendChild(this.featEl);
    r.appendChild(this.receiverEl);
    r.appendChild(this.sidesEl);
    r.appendChild(this.recentEl);
    var self = this, more = function () { self.markMore(); };
    r.addEventListener('scroll', more, { passive: true });
    if (window.ResizeObserver) {
      var seen = new ResizeObserver(more);
      [r, this.featEl, this.receiverEl, this.sidesEl, this.recentEl].forEach(function (e) { seen.observe(e); });
    }
  };
  // the result in a frame too short for it: the keyboard reaches it to scroll, and the workspace's header says which
  // way there is more (the presentation has no header: the column fades out, live.css)
  Panels.prototype.markMore = function () {
    var r = this.resultsEl, sign = this.moreEl, most = r.scrollHeight - r.clientHeight;
    var over = r.clientHeight > 0 && most > 1;
    if (over) r.tabIndex = 0; else r.removeAttribute('tabindex');
    r.classList.toggle('over', over);
    r.classList.toggle('below', over && most - r.scrollTop > 1);
    sign.hidden = !over;
    if (over) sign.textContent = LT('More') + ' ' + (r.scrollTop > 1 ? '↑' : '') + (most - r.scrollTop > 1 ? '↓' : '');
  };
  Panels.prototype.buildNums = function () {
    var n = this.numsEl;
    n.innerHTML = '';
    var self = this;
    this.num = {};
    this.numLabel = {};
    [['run', 'in progress'], ['done', 'runs done'], ['met', 'targets met']].forEach(function (d) {
      var b = el('div', 'num n-' + d[0]);
      var v = el('b', null, '0');
      b.appendChild(v);
      var lab = el('span', null, LT(d[1]));
      lab.setAttribute('data-en', d[1]);
      self.numLabel[d[0]] = lab;
      b.appendChild(lab);
      n.appendChild(b);
      self.num[d[0]] = v;
    });
  };

  // ---------------------------------------------------------------- seats
  // a seat per group (a solution, else a design case): its title and the agent(s) at work on it, its attempts as rows
  Panels.prototype.seatBox = function (seat) {
    var S = this.seatEls[seat.key];
    if (S) return S;
    var root = el('div', 'seat');
    root.style.setProperty('--seat', seat.color);
    var head = el('div', 'seat-head');
    head.appendChild(el('i', 'seat-dot'));
    var name = el('span', 'seat-name', seat.name);
    name.title = seat.name;
    head.title = seat.name;   // where the name itself is not shown (the presentation's narrow rail in the workbench)
    head.appendChild(name);
    var org = el('span', 'seat-org');
    head.appendChild(org);
    var who = el('span', 'seat-who');
    head.appendChild(who);
    // the action unfurls on the seat's own line, right of its name
    var act = el('div', 'seat-act');
    var av = el('span', 'v'), at = el('span', 't');
    act.appendChild(av); act.appendChild(at);
    head.appendChild(act);
    var think = el('span', 'seat-think');   // "last call" (renderThink)
    head.appendChild(think);
    var n = el('span', 'seat-n');
    head.appendChild(n);
    root.appendChild(head);
    var runs = el('div', 'runs');
    root.appendChild(runs);
    var port = el('i', 'port');
    root.appendChild(port);
    this.seatsEl.appendChild(root);
    S = this.seatEls[seat.key] = { seat: seat, root: root, head: head, name: name, org: org, who: who, n: n, think: think, thinkW: '', act: act, av: av, at: at,
      runs: runs, rows: Object.create(null), port: port, queue: [], showing: null, order: [] };
    this.place();
    return S;
  };
  // seats keep their slots: a fixed slot height from the column height and the number of seats (min 3)
  // Beyond SEATS_SHOWN seats (or as many as the column holds at SEAT_MIN_H each) only the most active ones are drawn
  // (pickSeats); the others are folded into one line at the column's foot, "+N idle", which names them in its title
  // and unfolds them on a click (and folds them again on the next).
  Panels.prototype.place = function () {
    var every = this.ctx.seats();
    var h = this.seatsEl.clientHeight || 600;
    var most = Math.min(SEATS_SHOWN, Math.max(3, Math.floor((h - IDLE_H) / SEAT_MIN_H)));
    var folding = every.length > most;
    var shown = folding && !this.seatsOpen ? this.pickSeats(every, most) : every;
    var keys = shown.map(function (s) { return s.key; });
    var colRoom = folding ? h - IDLE_H : h;        // the column without the line at its foot
    // unfolded, the seats share the column in slimmer slots (a head and a run), so the line at its foot stays free
    var slot = clamp(colRoom / Math.max(keys.length, 3), folding && this.seatsOpen ? SEAT_OPEN_H : SEAT_MIN_H, 172);
    this.slotH = slot;
    this.placedKey = keys.join('|') + (this.seatsOpen ? '|open' : '');
    this.placedAll = every.map(function (s) { return s.key; }).join('|');
    var self = this;
    // the command log follows: rows of a seat the page does not list are put away with it
    this.listedSeats = Object.create(null);
    every.forEach(function (s) { self.listedSeats[s.key] = true; });
    Array.prototype.forEach.call(this.logIn ? this.logIn.children : [], function (row) {
      var k = row.getAttribute('data-seat');
      row.style.display = k === null || k === CMD_SEAT || self.listedSeats[k] ? '' : 'none';
    });
    // every seat box drawn so far: one the page no longer lists (its scope) is put away like a folded one
    Object.keys(this.seatEls).forEach(function (k) {
      var S = self.seatEls[k];
      var hide = keys.indexOf(k) < 0;
      if (S.hidden !== hide) { S.hidden = hide; S.root.style.display = hide ? 'none' : ''; }
    });
    var idle = this.idleEl;
    if (!idle) {
      idle = this.idleEl = el('button', 'seat-idle');
      idle.type = 'button';
      idle.addEventListener('click', function () { self.seatsOpen = !self.seatsOpen; self.place(); });
      this.seatsEl.appendChild(idle);
    }
    var folded = every.filter(function (seat) { return keys.indexOf(seat.key) < 0; });
    idle.style.display = folding ? '' : 'none';
    if (folding) {
      var text = this.seatsOpen ? LT('fold idle') : LT('+{n} idle', { n: folded.length });
      if (idle.textContent !== text) idle.textContent = text;
      idle.title = this.seatsOpen ? LT('Show the most active seats only')
        : folded.map(function (seat) { return seat.name; }).join('\n');
      idle.style.top = Math.round(Math.min(h - IDLE_H, keys.length * slot)) + 'px';
    }
    keys.forEach(function (k, i) {
      var S = self.seatEls[k];
      if (!S) return;
      // the last seat may use the rest of the column (one agent with many runs)
      var room = i === keys.length - 1 ? Math.max(slot, colRoom - i * slot) : slot;
      S.root.style.top = Math.round(i * slot) + 'px';
      S.root.style.height = Math.round(room - 12) + 'px';
      var row = S.runs.firstChild, rowH = row ? row.offsetHeight + 2 : 21;
      var used = S.runs.offsetTop || 50;
      S.maxRows = Math.max(1, Math.floor((room - 12 - used - 12) / Math.max(rowH, 8)));
    });
  };

  // an action of a seat unfurls briefly: verb + target, a pulse, then it recedes
  Panels.prototype.action = function (s, verb, target, kind) {
    if (!s || !s.seat) return;
    this.logAction(s, verb, target, kind);
    var S = this.seatBox(s.seat);
    S.queue.push({ verb: verb, target: target, kind: kind || verb, sid: s.id });
    if (S.queue.length > 3) S.queue.splice(0, S.queue.length - 3);
  };
  // Results carry an execution outcome or a target count from Live. Only those generated words are translated,
  // both on the seat and in the command log. Other actions may carry a user-supplied command, file name or label.
  function writeActionTarget(node, verb, text) {
    node.textContent = text;
    if (verb !== 'result') return;
    var count = /^(\d+\/\d+) met$/.exec(text);
    var key = count ? 'met' : text;
    if (!LT.has || !LT.has(key)) return;
    node.textContent = count ? count[1] + ' ' : '';
    var label = el('span', null, LT(key));
    label.setAttribute('data-i18n', key);
    node.appendChild(label);
  }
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
      S.av.textContent = LT.word(a.verb);
      S.av.setAttribute('data-i18n', a.verb);
      writeActionTarget(S.at, a.verb, a.target);
      S.act.className = 'seat-act ' + a.kind;
      void S.act.offsetWidth;
      S.act.classList.add('show');
      S.head.classList.add('acting');
      S.root.classList.remove('pulse'); void S.root.offsetWidth; S.root.classList.add('pulse');
    }
  };

  // the rows a seat shows: its cases' running attempts, then the ones that ended in the last RECENT_FINISHED_S
  Panels.prototype.seatRuns = function (seat, t) {
    var cases = this.seatCases(seat);
    var mine = cases.length === 1 ? cases[0].attList : [];
    if (cases.length > 1) {
      cases.forEach(function (C) { mine = mine.concat(C.attList); });
      mine.sort(function (a, b) { return (a.attemptSeenAt || 0) - (b.attemptSeenAt || 0) || a.n - b.n; });
    }
    var out = mine.filter(function (a) {
      if (a.status === 'running' && a.liveness !== 'lost') return true;
      return a.end && a.endedAt !== null && t - a.endedAt < RECENT_FINISHED_S;
    });
    // an idle seat keeps its latest attempt (dim)
    if (!out.length && mine.length) out = [mine[mine.length - 1]];
    var self = this;
    return out.sort(function (a, b) {
      var ra = self.ctx.isRunning(a) ? 0 : 1, rb = self.ctx.isRunning(b) ? 0 : 1;
      return ra - rb || (a.attemptSeenAt || 0) - (b.attemptSeenAt || 0) || a.n - b.n;
    });
  };

  // the origin of a seat whose case is another conversation's (scoped), or ''
  Panels.prototype.seatOrigin = function (seat) {
    var cases = this.ctx.caseOrigin ? this.seatCases(seat) : [];
    return cases.length ? this.caseOrigin(cases[cases.length - 1]) : '';
  };
  Panels.prototype.renderSeat = function (S, t, featuredId) {
    var self = this;
    var runs = this.seatRuns(S.seat, t);
    var running = runs.filter(function (a) { return self.ctx.isRunning(a); }).length;
    var nTxt = running ? String(running) : '';
    if (S.n.textContent !== nTxt) S.n.textContent = nTxt;
    S.root.classList.toggle('busy', running > 0);
    if (S.name.textContent !== S.seat.name) { S.name.textContent = S.seat.name; S.name.title = S.head.title = S.seat.name; }
    // another conversation's case (scoped): its seat says so
    var cases = this.seatCases(S.seat), C = cases.length ? cases[cases.length - 1] : null;
    var org = this.seatOrigin(S.seat);
    // (a seat of the scope whose runs are all another conversation's says that, without the look of a reference)
    var orgText = org || (this.ctx.seatNote ? this.ctx.seatNote(S.seat) : '');
    if (S.org.textContent !== orgText) { S.org.textContent = orgText; S.org.classList.toggle('note', !org && !!orgText); }
    if (S.foreign !== !!org) { S.foreign = !!org; S.root.classList.toggle('foreign', !!org); }
    // the agents at work on the seat's cases (else their latest), newest first; all of them in the tooltip
    var agents = [], every = [];
    runs.forEach(function (a) { if (a.agent !== null && self.ctx.isRunning(a) && agents.indexOf(String(a.agent)) < 0) agents.push(String(a.agent)); });
    if (!agents.length && C) { var ag = this.ctx.newestAgent(C); if (ag) agents.push(ag); }
    cases.forEach(function (c) { c.agents.forEach(function (x) { if (every.indexOf(x) < 0) every.push(x); }); });
    var who = agents.slice(0, 2).join(' · ') + (agents.length > 2 ? ' +' + (agents.length - 2) : '');
    if (S.who.textContent !== who) { S.who.textContent = who; S.who.title = every.length ? every.join(', ') : who; }
    var shown = runs.slice(0, S.maxRows || 3);
    var ids = shown.map(function (a) { return a.id; });
    // rows: keyed by attempt key; a row belongs to one attempt and shows only that attempt
    Object.keys(S.rows).forEach(function (id) {
      if (ids.indexOf(id) < 0) { S.rows[id].root.remove(); delete S.rows[id]; }
    });
    shown.forEach(function (a, i) {
      var R = S.rows[a.id];
      if (!R) {
        R = S.rows[a.id] = { root: el('div', 'run'), pip: el('i', 'pip'), p: el('span', 'rp'), l: el('span', 'rl'),
          n: el('span', 'rn'), a: el('span', 'ra'), st: el('span', 'rs'), key: '' };
        R.root.appendChild(R.pip); R.root.appendChild(R.p); R.root.appendChild(R.l); R.root.appendChild(R.n); R.root.appendChild(R.a); R.root.appendChild(R.st);
      }
      if (S.runs.children[i] !== R.root) S.runs.insertBefore(R.root, S.runs.children[i] || null);
      // the score reaches the seat with its result (after it landed in the results column)
      var cur = self.ctx.isCurrent(a) && a.landed;
      var res = cur ? resultMark(a.snapshot) : null, about = cur ? resultAbout(a.snapshot) : '';
      var stat = a.superseded && a.status === 'running' ? 'superseded' : a.status;
      var word = resultWord(a, self.ctx.isCurrent), stale = !!word && word !== 'pending';
      var st = stat === 'running' ? '' : stat === 'finished' ? (res ? res.text : '') :
        stat === 'failed' ? '✕' : stat === 'cancelled' ? '–' : stat === 'lost' ? LT.word('lost') : stat === 'superseded' ? LT.word('sup') : '';
      var tag = self.rowTag(a), note = self.ctx.attemptNote ? self.ctx.attemptNote(a) : '';
      var ev = scriptNote(a);
      // (a script's row leaves out its label where the seat is named by it already: its note gets the room)
      var label = ev && a.label && a.label === S.seat.name ? '' : a.label;
      var key = tag + '|' + label + '|' + a.targetsAssessed + '|' + st + '|' + stat + '|' + (res && res.tone) + '|' + about + '|' + a.liveness + '|' + word + '|' + note + '|' + ev;
      if (key !== R.key) {
        R.key = key;
        R.p.textContent = tag;
        R.l.textContent = label;
        R.n.textContent = ev;   // (a script's evaluations: takes what is left of the row, never widens the column)
        R.a.textContent = '';
        R.st.textContent = st;
        sayMark(R.st, stat === 'finished' && res ? res.said : '');
        R.root.className = 'run ' + stat + (res && res.tone !== 'met' ? ' ' + res.tone : '') + (a.liveness === 'late' ? ' late' : '') +
          (stale ? ' stale' : '') + (ev ? ' script' : '');
        R.root.title = tag + (label !== a.label && a.label ? ' · ' + a.label : '') + (ev ? ' · ' + scriptNote(a, true) : '') + (a.agent !== null ? ' · ' + a.agent : '') + ' · ' + LT.word(stat) +
          (about ? ' · ' + about : '') + (a.liveness && stat === 'running' ? ' (' + LT.word(a.liveness) + ')' : '') + (stale ? ' · ' + LT.word(word) + ': ' + LT(resultWhy(word)) : '') +
          (note ? ' · ' + note : '');
      }
      R.root.classList.toggle('air', a.id === featuredId);
      // the pip flashes with every record of this attempt
      var since = t - (a.hitAt || -9);
      var glow = a.status === 'running' ? clamp(1 - since / 0.5, 0, 1) : 0;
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
  // what the featured card shows: this attempt's landed result, else the nearest earlier result (its version's, else
  // its nearest ancestor's), else waiting
  Panels.prototype.featState = function (s) {
    if (!s) return { mode: 'none' };
    if (this.ctx.isCurrent(s) && s.landed) {
      return { mode: 'result', att: s, targets: s.snapshot.targets, spots: s.snapshot.spots || [], sid: s.snapshot.snapshot_id };
    }
    var p = this.ctx.prior(s);
    if (p) return { mode: 'prior', att: p, targets: p.snapshot.targets, spots: p.snapshot.spots || [], sid: 'p' + p.id };
    return { mode: 'wait' };
  };

  // the command that recomputes an attempt, asked for again every RERUN_ASK_S while the card shows it: the Project file
  // may be edited meanwhile, or the folder it names be taken
  Panels.prototype.rerunOf = function (a, t) {
    var R = this.rerun;
    if (!R || R.id !== a.id) R = this.rerun = { id: a.id, askedAt: -Infinity, state: 'asked', command: '' };
    if (t - R.askedAt < RERUN_ASK_S) return R;
    R.askedAt = t;
    this.ctx.recompute(a).then(function (doc) { R.command = doc.command; R.state = 'ready'; }, function (e) {
      if (e && e.status === 404) R.state = 'none';   // else a lost connection: asked again
    });
    return R;
  };
  // the newest later attempt of the same case that recomputes `a` (it ran into one of the run directories the hub gives
  // for that: hub.recompute), or null. It is a new record of its own: `a` keeps its own, and never its beam
  Panels.prototype.recomputedOf = function (a) {
    var C = this.ctx.caseOf(a), found = null;
    if (!a || !a.runDir || !C || !C.attList) return null;
    C.attList.forEach(function (x) { if (x.n > a.n && recomputes(a.runDir, x.runDir) && (!found || x.n > found.n)) found = x; });
    return found;
  };
  // the workbench's word on a recomputation it was asked for (embed-bridge.js): only for the request it was asked last,
  // once its id is known (the bridge gives it before the request is posted, so no answer to it comes earlier: one that
  // does is an earlier request's)
  Panels.prototype.heard = function (d) {
    var ask = d && typeof d.attempt === 'string' ? this.asks[d.attempt] : null;
    if (!ask || !ask.id || ask.id !== d.request_id) return;
    ask.state = d.state; ask.reason = d.reason || null; ask.message = d.message || ''; ask.since = null;
  };
  // the bridge forgot every request it sent (the Viewer's instance changed, or another host proved itself; a new
  // challenge by the same host keeps them): no answer to them comes any more. An ask the workbench may still be
  // running ('sent', 'confirming', 'started') becomes
  // 'reset': the card says the app may still be recomputing and keeps the button, so that a press is the viewer's
  // informed choice; the asks that had ended are forgotten
  Panels.prototype.resetAsks = function () {
    var asks = this.asks, kept = Object.create(null);
    Object.keys(asks).forEach(function (k) {
      var ask = asks[k];
      if (ask.state === 'sent' || ask.state === 'confirming' || ask.state === 'started')
        kept[k] = { id: null, state: 'reset', at: ask.at, since: null, reason: null, message: '', after: ask.after };
    });
    this.asks = kept;
    this.feat.key = '';
  };
  // asks the workbench to recompute `a` (the viewer's press): the card says what came of it
  Panels.prototype.askHost = function (a) {
    var C = this.ctx.caseOf(a), last = 0;
    if (C && C.attList) C.attList.forEach(function (x) { last = Math.max(last, x.n); });
    // `after`: the case's newest attempt when asked, so that a recomputation that ended since closes the ask
    var self = this, ask = this.asks[a.id] = { id: null, state: 'sent', at: null, since: null, reason: null, message: '',
      after: last };
    this.ctx.hostRecompute.request(a).then(function (id) {
      if (self.asks[a.id] !== ask) return;
      if (id) { if (!ask.id) ask.id = id; } else if (ask.state === 'sent') ask.state = 'unsent';
    }, function () { if (self.asks[a.id] === ask && ask.state === 'sent') ask.state = 'unsent'; });
    this.feat.key = '';   // drawn again at once, with the button closed
  };
  // what the card says of the workbench's recomputation of `a` at `t` (null: it was not asked); `again`: the newest
  // recomputation of `a` there is (recomputedOf): one that began since the ask and has ended answers it, whatever the
  // workbench said
  Panels.prototype.hostAsk = function (a, t, again) {
    var ask = this.asks[a.id];
    if (!ask) return null;
    if (ask.at === null) ask.at = t;
    if (ask.since === null) ask.since = t;   // when its last word was heard
    var open = ask.state === 'sent' || ask.state === 'confirming' || ask.state === 'started' || ask.state === 'reset';
    var newer = !!again && again.n > ask.after;
    if (open && newer && !this.ctx.isRunning(again)) ask.state = 'finished';
    else if (ask.state === 'sent' && t - ask.at > HOST_ANSWER_S) ask.state = 'silent';
    // the app asks the viewer to confirm: no answer is due while its dialog is open (but not for ever)
    else if (ask.state === 'confirming' && t - ask.since > HOST_CONFIRM_S) ask.state = 'silent';
    // started, and no run of it in all that time: the button opens again
    else if (ask.state === 'started' && !newer && t - ask.since > HOST_RUN_S) ask.state = 'lost';
    return ask;
  };
  // beside a finished attempt without a current result: why its beam is missing, and how to get it back: the
  // workbench's recomputation where it runs one (`host`: {ask, press}), the command to copy, and the recomputed run
  // (`redo`: {att, press}) once there is one
  Panels.prototype.helpBox = function (help, action, rerun, host, redo) {
    var box = el('div', 'f-help');
    box.appendChild(el('p', null, help));
    if (action) box.appendChild(el('p', null, action));
    if (redo && redo.press) {
      var see = el('button', 'f-show', LT('Show {a}', { a: 'a' + redo.att.n }));
      see.type = 'button';
      see.addEventListener('click', redo.press);
      box.appendChild(see);
    }
    if (!rerun || rerun.state !== 'ready') return box;
    if (host) {
      var said = hostSaid(host.ask);
      if (said) box.appendChild(el('p', 'f-host-said', said));
      if (host.ask && host.ask.message) box.appendChild(el('p', 'f-host-msg', host.ask.message));
      var busy = !!host.ask && (host.ask.state === 'sent' || host.ask.state === 'confirming' || host.ask.state === 'started');
      var go = el('button', 'f-host', LT('Recompute in the app'));
      go.type = 'button';
      go.disabled = busy;
      go.addEventListener('click', host.press);
      box.appendChild(go);
    }
    var code = el('code', null, rerun.command), copy = el('button', 'f-copy', LT('Copy command'));
    copy.type = 'button';
    copy.addEventListener('click', function () {
      copyText(code, function (ok) { copy.textContent = LT(ok ? 'Copied' : 'Press Ctrl+C to copy'); });
    });
    box.appendChild(code);
    box.appendChild(copy);
    return box;
  };

  // The selector belongs to the visible scene. The target count above it always covers the
  // whole attempt. Crossing counts below it only ever come from the bound receiver reading.
  function receiverKind(r) {
    var p = r.part, extent = r.reading.absorbing_extent || (p.facts || {}).absorbing_extent;
    if (extent === 'NONE') return LT('Non-absorbing');
    if (extent === 'ACTIVE_AREA' || extent === 'UNBOUNDED_PLANE') return LT('Absorbing');
    return LT('Observation');
  }
  function receiverCoords(p) {
    return p.map(function (x) { return Math.abs(x) < 1e-12 ? 0 : Number(x.toPrecision(6)); }).join(', ');
  }
  function describeCoating(root, coating, side) {
    function line(text, cls) { root.appendChild(el('div', cls || 'receiver-note', text)); }
    if (side) line(side, 'receiver-power');
    if (!coating) { line(LT('No coating specified')); return; }
    line(coating.kind);
    var reference = coating.aoi_reference === 'INCIDENT_MEDIUM' ? LT('Incidence in medium') : LT('Air-equivalent incidence');
    line(reference + ' · ' + coating.min_deg + '–' + coating.max_deg + '°');
    if (!coating.bands) {
      line(coating.min_nm + '–' + coating.max_nm + ' nm');
      line(coating.response === 'spectrum' ? LT('Wavelength-dependent R/T') : LT('Wavelength- and angle-dependent R/T'));
      return;
    }
    line(LT('Declared power fractions'));
    coating.bands.forEach(function (b) {
      var band = (b.min_nm === b.max_nm ? b.min_nm : b.min_nm + '–' + b.max_nm) + ' nm';
      if (b.reflectance_s != null) {
        line(band);
        line('s · R=' + b.reflectance_s + ' · T=' + b.transmittance_s, 'receiver-power');
        line('p · R=' + b.reflectance_p + ' · T=' + b.transmittance_p, 'receiver-power');
      } else line(band + ' · R=' + b.reflectance + ' · T=' + b.transmittance, 'receiver-power');
    });
  }

  // Only build the requested component's choices. All cells of an array share a face list.
  Panels.prototype.renderSides = function (m) {
    var root = this.sidesEl;
    var key = m && JSON.stringify([m.key, LT.lang()]);
    if (key === this.sidesKey) return;
    this.sidesKey = key;
    var old = root.querySelector('details');
    var open = old && old.open && m && m.key === this.sidesScene;
    var previous = open ? Array.from(old.querySelectorAll('select'), function (s) { return s.selectedIndex; }) : [];
    this.sidesScene = m && m.key;
    root.replaceChildren();
    root.hidden = !m || !m.sidedParts.length;
    if (root.hidden) return;
    var detail = el('details');
    detail.appendChild(el('summary', null, LT('Mirror sides and coatings')));
    function build() {
      if (!detail.open || detail.querySelector('select')) return;
      var parts = el('select'), members = el('select'), faces = el('select'), description = el('div', 'receiver-note');
      parts.setAttribute('aria-label', LT('Component'));
      members.setAttribute('aria-label', LT('Member or array cell'));
      faces.setAttribute('aria-label', LT('Surface or facet group'));
      m.sidedParts.forEach(function (p) { parts.appendChild(el('option', null, p.id)); });
      if (previous.length) parts.selectedIndex = previous[0];
      var entries, cells, groups, sides = { FRONT: LT('Front (+normal)'), BACK: LT('Back (−normal)'),
        INSIDE: LT('Inside'), OUTSIDE: LT('Outside'), BOTH: LT('Both sides') };
      function showSide() {
        var face = entries[faces.selectedIndex];
        var side = sides[face.reflective_side] || face.reflective_side;
        description.replaceChildren();
        if (!groups) {
          // Older snapshots carry explicit side facts only.
          description.textContent = [side, face.coating_kind,
            face.back_coating_kind && LT('Back coating') + ' · ' + face.back_coating_kind].filter(Boolean).join(' · ');
          return;
        }
        var coatings = m.doc.mirror_sides.coatings, facet = face.group_index != null;
        var reverse = face.reverse_coating !== undefined;
        description.appendChild(el('div', 'receiver-power', side + (face.defaulted ? ' · ' + LT('Default') : '')));
        describeCoating(description, coatings[face.coating], reverse && (facet ? sides.INSIDE : sides.FRONT));
        if (reverse) describeCoating(description, coatings[face.reverse_coating], facet ? sides.OUTSIDE : sides.BACK);
      }
      function showFaces() {
        if (cells.length) entries = cells[members.selectedIndex];
        faces.replaceChildren();
        entries.forEach(function (s) {
          var id = s.surface_id || LT('Facet group {n}', { n: s.group_index });
          faces.appendChild(el('option', null, s.member_id ? s.member_id + ' / ' + id : id));
        });
        if (previous.length) faces.selectedIndex = previous[previous.length - 1];
        previous = [];
        showSide();
      }
      function showMembers() {
        var p = m.sidedParts[parts.selectedIndex];
        groups = m.mirrorGroups.get(p.id);
        cells = [];
        members.remove();
        members.replaceChildren();
        if (groups) {
          groups.forEach(function (group) {
            group.members.forEach(function (id) {
              if (id == null) { entries = group.faces; return; }
              members.appendChild(el('option', null, id));
              cells.push(group.faces);
            });
          });
          if (cells.length) {
            detail.insertBefore(members, faces);
            if (previous.length === 3) members.selectedIndex = previous[1];
          }
        } else {
          entries = (p.surfaces || []).filter(function (s) { return s.reflective_side; })
            .concat((p.facts || {}).mirror_facets || []);
        }
        showFaces();
      }
      parts.addEventListener('change', showMembers);
      members.addEventListener('change', showFaces);
      faces.addEventListener('change', showSide);
      detail.appendChild(parts);
      detail.appendChild(faces);
      detail.appendChild(description);
      detail.appendChild(el('div', 'receiver-note', LT('Reflected power depends on the incident light and the coating.')));
      showMembers();
    }
    detail.addEventListener('toggle', build);
    root.appendChild(detail);
    detail.open = !!open;
    build();
  };

  Panels.prototype.renderReceivers = function (m, result) {
    var root = this.receiverEl, ctx = this.ctx, self = this;
    var key = m && JSON.stringify([m.key, result, m.planeId, m.unavailablePlane, m.onlyPlane,
      m.showCounted, !!(m.counted && m.counted.failed), m.previewMode, m.previewPath, LT.lang()]);
    if (this.receiverKey === key) return;
    this.receiverKey = key;
    var old = root.querySelector('details'), opened = m && old && old.open && this.receiverScene === m.key;
    var focus = root.contains(document.activeElement) ? document.activeElement.id : '';
    root.replaceChildren();
    var r = m && m.image;
    // Keep the ordinary single-plane lens card compact. A link can still ask for its
    // controls explicitly, and sampled results always identify the source of their counts.
    root.hidden = !m || !m.receivers.length ||
      (m.receivers.length === 1 && !r.reading.sampled && !m.planeId && !m.unavailablePlane);
    this.receiverScene = m && m.key;
    if (root.hidden) return;
    function refresh() {
      self.feat.key = '';
      self.refresh(ctx.now());
    }
    function option(select, value, label) {
      var o = el('option', null, label);
      o.value = value;
      select.appendChild(o);
    }
    var head = el('div', 'receiver-head');
    var name = el('label', null, LT('Observation plane'));
    name.htmlFor = 'receiver-id';
    head.appendChild(name);
    if (r && r.normal && ctx.facePlane) {
      var views = el('div', 'receiver-views');
      [false, true].forEach(function (back) {
        var face = el('button', null, back ? LT('View back') : LT('Face plane'));
        face.type = 'button';
        face.title = back ? LT('Look at the plane origin from −N') : LT('Look at the plane origin from +N');
        face.id = back ? 'receiver-back' : 'receiver-face';
        face.addEventListener('click', function () { ctx.facePlane(m, back); });
        views.appendChild(face);
      });
      head.appendChild(views);
    }
    if (r) root.appendChild(head);
    var select = el('select');
    select.id = 'receiver-id';
    if (!r) select.setAttribute('aria-label', LT('Observation plane'));
    if (m.receivers.length > 1) {
      var targets = m.receivers.filter(function (p) { return p.target; });
      var overview = LT('Overview · {n} planes', { n: m.receivers.length });
      if (!m.autoPlane && targets.length) overview += ' · ' + LT('{n} target planes', { n: targets.length }) +
        ' · ' + targets.map(function (p) { return p.part.id; }).join(', ');
      option(select, '', m.autoPlane ? LT('Auto · {id}', { id: m.autoPlane.part.id }) : overview);
    }
    m.receivers.forEach(function (p) {
      option(select, p.part.id, p.part.id + ' · ' + (p.target ? LT('Declared target') : receiverKind(p)));
    });
    select.value = m.planeId || (m.receivers.length > 1 ? '' : r.part.id);
    select.title = select.selectedOptions[0].textContent;
    select.addEventListener('change', function () {
      if (ctx.choosePlane(m, select.value || null)) refresh();
    });
    root.appendChild(select);
    function line(text, cls) { root.appendChild(el('div', cls || 'receiver-note', text)); }
    if (m.unavailablePlane) line(LT('Plane {id} unavailable in this scene', { id: m.unavailablePlane }));
    if (!r) {
      select.title += ' · ' + LT('Choose a plane to locate its preview markers.');
      if (focus === select.id) select.focus({ preventScroll: true });
      return;
    }
    var q = r.reading;
    line((r.target ? LT('Declared target') + ' · ' : '') + receiverKind(r), 'receiver-kind');
    if (m.receivers.length > 1) {
      var isolate = el('label', 'receiver-isolate');
      var box = el('input');
      box.type = 'checkbox';
      box.id = 'receiver-only';
      box.checked = m.onlyPlane;
      box.addEventListener('change', function () {
        if (ctx.receiverModel(ctx.live.atts[ctx.featuredId()]) === m && m.isolatePlane(box.checked)) refresh();
      });
      isolate.appendChild(box);
      isolate.appendChild(el('span', null, LT('Hide other planes')));
      root.appendChild(isolate);
    }
    if (result) {
      var known = q.power_complete && q.quantity_state === 'KNOWN' && typeof q.total_power_W === 'number';
      var power = this.U.fmtValue(q.total_power_W, 'W');
      if (known) line(LT('Received power') + ' · ' + power.v + ' W', 'receiver-power');
      else if (q.quantity_state) line(LT('Received power incomplete or unknown'));
      if (q.sampled && q.counted_crossing_count != null && q.crossing_count != null) {
        line(LT('{counted} of {all} sampled crossings counted', {
          counted: q.counted_crossing_count.toLocaleString(), all: q.crossing_count.toLocaleString()
        }), 'receiver-records');
      } else if (q.sampled) line(LT('Sampled crossing counts unavailable'));
      if (q.marker_count && !m.unavailablePlane && ctx.facePlane) {
        var dots = el('label', 'receiver-isolate');
        var toggle = el('input');
        toggle.type = 'checkbox';
        toggle.id = 'receiver-counted';
        toggle.checked = !!m.showCounted;
        toggle.addEventListener('change', function () {
          if (ctx.receiverModel(ctx.live.atts[ctx.featuredId()]) !== m || m.image !== r) return;
          m.showCounted = toggle.checked;
          m.counted = null;
          refresh();
        });
        dots.appendChild(toggle);
        dots.appendChild(el('span', null, LT('Plot {n} counted crossings', { n: q.marker_count })));
        root.appendChild(dots);
        if (m.showCounted) line(m.counted && m.counted.failed ? LT('Crossing positions unavailable') :
          LT('Pink dots show positions. Records can overlap.'));
      }
    }
    var detail = el('details');
    detail.open = !!opened;
    detail.appendChild(el('summary', null, !result ? LT('Geometry preview') :
      m.previewCount ? LT('{n} preview markers', { n: m.previewCount }) : LT('No preview markers')));
    function detailLine(text) { detail.appendChild(el('div', 'receiver-note', text)); }
    detailLine(LT('Plane origin') + ' · ' + receiverCoords(r.center.toArray()) + ' mm');
    if (r.normal) detailLine(LT('Normal') + ' · ' + receiverCoords(r.normal.toArray()));
    if (q.u_axis && q.v_axis) {
      detailLine('U · ' + receiverCoords(q.u_axis));
      detailLine('V · ' + receiverCoords(q.v_axis));
    }
    if (result && m.previewCenter) {
      detailLine(LT('Preview centre') + ' · ' + receiverCoords(m.previewCenter.toArray()) + ' mm');
    }
    if (result) detailLine(LT('Markers only guide the view. A preview can omit arriving light.'));
    if (result && q.sampled) detailLine(LT('Wavelengths, passes and branches can share a launch sample.'));
    if (result && m.previewBeams.size) {
      var label = el('label', null, LT('Preview paths'));
      label.htmlFor = 'receiver-path';
      var paths = el('select');
      paths.id = 'receiver-path';
      option(paths, 'all', LT('Entire scene'));
      option(paths, 'plane', LT('Paths to this plane'));
      Array.from(m.previewBeams).sort().forEach(function (id) { option(paths, 'path:' + id, id); });
      paths.value = m.previewMode === 'path' ? 'path:' + m.previewPath : m.previewMode;
      paths.title = paths.selectedOptions[0].textContent;
      paths.addEventListener('change', function () {
        if (ctx.receiverModel(ctx.live.atts[ctx.featuredId()]) !== m) return;
        var value = paths.value;
        if (value.indexOf('path:') === 0 ? m.selectPreview('path', value.slice(5)) : m.selectPreview(value)) refresh();
      });
      detail.appendChild(label);
      detail.appendChild(paths);
    }
    root.appendChild(detail);
    if (focus) {
      var active = document.getElementById(focus);
      if (active && root.contains(active)) active.focus({ preventScroll: true });
    }
  };

  Panels.prototype.renderFeat = function (s, t) {
    var U = this.U, self = this, ctx = this.ctx;
    var st = this.featState(s);
    var scene = ctx.receiverModel && ctx.receiverModel(s);
    this.renderSides(scene || (!s && ctx.homeSides && ctx.homeSides()));
    this.renderReceivers(scene, st.mode === 'result');
    // the trail: the parent chain's verified results (oldest first), except the one shown large
    var hist = s ? ctx.trail(s).filter(function (x) { return !(st.mode === 'prior' && x === st.att); }) : [];
    var w = Math.round(this.box(this.resultsEl).width);
    var narrow = w < 200;
    var pinned = !!s && ctx.pinned() === s.id;
    var word = resultWord(s, ctx.isCurrent);
    // (a run that just ended is checked within a moment: nothing to explain yet)
    var help = word === 'pending' && t - (s.endedAt || 0) < PENDING_S ? '' : resultHelp(s, ctx.isCurrent);
    var action = '', rerun = null, host = null, redo = null;
    if (help && word !== 'pending') {
      // a recomputation of this attempt: a record of its own, on air by the viewer's press (this card keeps its own)
      var again = this.recomputedOf(s);
      if (again && ctx.show) redo = { att: again, press: function () { ctx.show(again); } };
      var againWord = again ? resultWord(again, ctx.isCurrent) : null;
      if (st.mode === 'prior' && s.versionId && st.att.versionId === s.versionId) {
        action = LT('Run {a} of the same version has a current result.', { a: 'a' + st.att.n });
      } else if (again && (ctx.isRunning(again) || againWord === 'pending')) {
        action = LT(ctx.isRunning(again) ? 'Recomputing as {a}. This record stays as it is.'
          : 'Recomputed as {a}: its result is being checked. This record stays as it is.', { a: 'a' + again.n });
      } else if (projectAtFault(s)) action = LT('Correct the Project, then run it again.');
      else {
        rerun = this.rerunOf(s, t);
        var hostOn = !!(ctx.hostRecompute && ctx.hostRecompute.available());
        if (rerun.state === 'ready') {
          action = LT(hostOn ? 'Recompute to see the beam and make a figure: in the app, or with this command in a terminal or from your assistant. It makes a new run and keeps this record.'
            : 'Recompute to see the beam and make a figure. Run this command in a terminal or give it to your assistant. It makes a new run and keeps this record.');
          if (again && !ctx.isCurrent(again)) {
            action = LT('The recomputation {a} has no current result either.', { a: 'a' + again.n }) + ' ' + action;
          }
          if (hostOn) host = { ask: this.hostAsk(s, t, again), press: function () { self.askHost(s); } };
        } else if (rerun.state === 'none') {
          action = LT('Its recorded Project is no longer available. Run the design again from your Project file.');
        }
      }
    }
    // whose result it is (scoped): the shown one's origin (an earlier result may be another conversation's)
    var org = st.att ? this.origin(st.att) : s ? this.origin(s) : '';
    var key = (s ? s.id + '|' + s.status + '|' + word + '|' + (s.phase || '') + '|' + pinned + '|' + (s.seat ? s.seat.name : '') : '') + '|' + org + '|' +
      st.mode + '|' + (st.sid || '') + '|' + (st.spots ? st.spots.length : 0) + '|' +
      (scene && scene.image ? scene.image.part.id : '') + '|' +
      hist.map(function (x) { return x.id; }).join(',') + '|' + w + '|' + help + '|' + action + '|' + (rerun ? rerun.command : '') +
      '|' + (host ? (host.ask ? host.ask.state + ':' + host.ask.reason + ':' + host.ask.message : 'on') : '') +
      '|' + (redo ? redo.att.id : '');
    if (key === this.feat.key) return;
    var wasMode = this.feat.mode, wasSid = this.feat.sid;
    this.feat.key = key; this.feat.mode = st.mode; this.feat.sid = st.sid;
    if (this.feat.id !== (s ? s.id : '')) this.resultsEl.scrollTop = 0;   // another attempt reads from its top
    this.feat.id = s ? s.id : '';
    var f = this.featEl;
    f.innerHTML = '';
    // an archived case's attempt (pinned from the Earlier picker) has no seat: its case's title, in the neutral accent
    var C = s ? ctx.caseOf(s) : null;
    var seat = s ? s.seat || (pinned && C ? { name: C.title, color: NEUTRAL } : null) : null;
    if (!seat) { f.className = 'feat empty'; return; }
    f.className = 'feat ' + st.mode + (pinned ? ' hist' : '');
    f.style.setProperty('--seat', seat.color);
    var who = el('div', 'f-who');
    who.appendChild(el('i', 'seat-dot'));
    who.appendChild(el('span', 'f-seat', s.agent !== null ? String(s.agent) : LT('local')));
    who.appendChild(el('span', 'f-proj', seat.name));
    if (org) who.appendChild(el('span', 'f-org', org));
    f.appendChild(who);
    f.classList.toggle('foreign', !!org);
    var title = el('div', 'f-title');
    title.appendChild(el('span', 'f-label', (s.versionId || 'a' + s.n) + (s.label ? ' · ' + s.label : '')));
    // an earlier result is titled with its own version and attempt (and the one now running)
    title.appendChild(el('span', 'f-att', st.mode === 'prior'
      ? ctx.vtag(st.att) + (s.status === 'running' ? ' › a' + s.n : '') : 'a' + s.n + (pinned ? ' · ' + LT('history') : '')));
    f.appendChild(title);
    var sc = st.targets ? score(st.targets) : null;
    var row = el('div', 'f-score');
    if (st.mode === 'result' || st.mode === 'prior') {
      if (sc.total) {
        row.appendChild(el('b', scoreTone(sc, st.targets), sc.met + '/' + sc.total));
        row.appendChild(el('span', 'f-unit', powerOnly(st.targets) ? LT('power targets met') : LT('met')));
      } else row.appendChild(el('span', 'f-none', untargeted(st.att.snapshot, st.mode === 'prior')));
    }
    if (s.status === 'running' && st.mode === 'wait') {
      // no result yet: the light paths this attempt has traced so far
      this.feat.paths = el('b', 'paths', s.paths ? s.paths.toLocaleString('en-US') : '0');
      row.appendChild(this.feat.paths);
      row.appendChild(el('span', 'f-unit', LT('paths')));
    } else this.feat.paths = null;
    if (s.status === 'running' && st.mode !== 'result') {
      var ph = el('span', 'f-phase');
      ph.appendChild(el('i', 'beat'));
      ph.appendChild(el('span', null, s.superseded ? LT.word('superseded') : s.phase ? LT.word(U.words(s.phase)) : LT.word('start')));
      row.appendChild(ph);
    } else if (s.status === 'failed' || s.status === 'cancelled' || s.status === 'lost') {
      row.appendChild(el('span', 'f-phase bad', LT.word(s.status)));
    } else if (word && word !== 'pending') {
      var why = el('span', 'f-phase stale', LT.word(word));   // why this finished attempt has no result to show
      why.title = help || LT(resultWhy(word));
      row.appendChild(why);
    }
    // the count, and what the Engine says of the model behind it: one block, so that a layout can keep them on one line
    var sum = el('div', 'f-sum');
    sum.appendChild(row);
    f.appendChild(sum);
    if (sc && sc.total) {
      var ticks = el('div', 'f-ticks');
      st.targets.forEach(function (x) {
        ticks.appendChild(el('i', x.assessment === 'MET' ? 'm' : x.assessment === 'UNMET' ? 'u' : 'o'));
      });
      sum.appendChild(ticks);
    }
    var model = st.att ? modelNote(st.att.snapshot) : null;
    if (model) {
      var mn = el('div', 'f-model ' + model.cls, model.text);
      mn.title = model.why;
      sum.appendChild(mn);
    }
    var scope = scopeOf(st.targets);
    if (scope) sum.appendChild(el('div', 'f-scope', scope));
    if (help) f.appendChild(this.helpBox(help, action, rerun, host, redo));
    // spot plots: fields side by side
    var fields = (st.spots || []).filter(function (field) {
      return st.mode !== 'result' || !scene || !scene.image || scene.receivers.length < 2 ||
        field.observation_id === scene.image.part.id;
    }).slice(0, 4);
    this.feat.spots = [];
    this.feat.drawnU = null;   // new canvases: drawn below whatever the same key drew before (a language switch rebuilds)
    if (fields.length) {
      // each field on its own nice scale (a common one would shrink the sharp fields to a dot); the ring is labelled
      // the largest a plot is drawn: the layout's (--spot-max on the results column: the workspace's result strip
      // keeps its plots small), else by the column's width
      var styles = getComputedStyle(this.resultsEl);
      var paired = fields.length === 4 && styles.getPropertyValue('--spot-columns').trim() === '2';
      var across = paired ? 2 : fields.length;
      var gap = 6, inner = w - 28, most = parseFloat(styles.getPropertyValue('--spot-max'));
      if (!(most > 0)) most = narrow ? 60 : 104;
      var size = Math.floor(clamp((inner - gap * (across - 1)) / across, 38, Math.max(38, most)));
      var wrap = el('div', 'f-spots' + (paired ? ' paired' : size < 60 ? ' compact' : ''));
      fields.forEach(function (fd) {
        var cell = el('div', 'cell');
        var cv = spotCanvas(size);
        cell.appendChild(cv);
        var half = scaleOf([fd]);
        var lab = el('div', 'lab');
        if (scene && scene.receivers.length > 1 && !scene.image && fd.observation_id) {
          var id = el('span', 'plane-label', fd.observation_id);
          id.title = fd.observation_id;
          id.style.maxWidth = size + 'px';
          lab.appendChild(id);
        }
        lab.appendChild(el('span', null, fieldLabel(fd.field_deg)));
        if (typeof fd.rms_mm === 'number' && !narrow) {
          // an ideal lens focuses to rounding noise: below 1 nm reads as such, not as a string of zeros
          var v = U.fmtValue(fd.rms_mm, 'mm');
          lab.appendChild(el('span', 'rms', fd.rms_mm < 1e-6 ? '< 0.001 µm' : v.v + ' ' + v.u));
        }
        if (!narrow) {
          var sc2 = U.fmtValue(half, 'mm');
          // A compact ruler can drop its trailing zeros. The measured RMS above keeps its full precision.
          lab.appendChild(el('span', 'ring', '○ ' + (size < 60 ? Number(sc2.v) : sc2.v) + ' ' + sc2.u));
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
    } else if (st.mode !== 'none' && !(scene && !this.receiverEl.hidden)) {
      var ph2 = el('div', 'f-spots ghost');
      for (var i = 0; i < 3; i++) ph2.appendChild(el('i', 'ring'));
      f.appendChild(ph2);
    }
    // the parent chain's results: a trail of small first-field plots, oldest ancestor first
    if (hist.length && !narrow) {
      var trail = el('div', 'f-trail');
      hist.slice(-5).forEach(function (h) {
        var mark = resultMark(h.snapshot), about = resultAbout(h.snapshot);
        var c = el('div', 'h' + (mark.tone === 'met' ? '' : ' ' + mark.tone));
        c.title = ctx.vtag(h) + (about ? ' · ' + about : '');
        var cv = spotCanvas(30, 'thumb');
        var hs = (h.snapshot.spots || []).slice(0, 1);
        drawSpot(cv, hs[0], scaleOf(hs), U, { tiny: true, dot: 1.4 });
        c.appendChild(cv);
        c.appendChild(el('span', null, h.versionId || 'a' + h.n));
        var hb = el('b', null, mark.text);
        sayMark(hb, mark.said);
        c.appendChild(hb);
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

  // the other cases' latest results, newest first: one row per case, its newest landed verified result
  Panels.prototype.renderRecent = function (featuredId) {
    var live = this.ctx.live, self = this, U = this.U, ctx = this.ctx;
    var fa = featuredId ? live.atts[featuredId] : null;
    var items = [];
    live.caseOrder.forEach(function (ck) {
      if (fa && fa.caseKey === ck) return;
      var C = live.cases[ck], best = null;
      if (!self.mineCase(C)) return;   // scoped: another conversation's results stay under its tab
      C.attList.forEach(function (a) {
        if (!self.counts(C, a)) return;
        if (ctx.isCurrent(a) && a.landed && (!best || (a.finishedT || 0) > (best.finishedT || 0) ||
            ((a.finishedT || 0) === (best.finishedT || 0) && a.n > best.n))) best = a;
      });
      if (best) items.push({ s: best, C: C, spots: best.snapshot.spots || [], at: best.landedAt || 0 });
    });
    items.sort(function (a, b) { return b.at - a.at; });
    var hAvail = this.resultsEl.clientHeight - this.featEl.offsetHeight -
      this.receiverEl.offsetHeight - this.sidesEl.offsetHeight - 24;
    var max = Math.max(0, Math.floor(hAvail / 40));
    items = items.slice(0, max);
    var key = items.map(function (x) { return x.s.id + '|' + x.spots.length + x.C.color + x.C.title; }).join(',') + '|' + max;
    if (key === this.recentKey) return;
    this.recentKey = key;
    var r = this.recentEl;
    r.innerHTML = '';
    this.recentRows = Object.create(null);
    items.forEach(function (x) {
      var mark = resultMark(x.s.snapshot);
      var row = el('div', 'rrow' + (mark.tone === 'met' ? '' : ' ' + mark.tone));
      row.title = resultAbout(x.s.snapshot);
      row.style.setProperty('--seat', x.C.color);
      row.appendChild(el('i', 'seat-dot'));
      var txt = el('div', 'rtxt');
      txt.appendChild(el('span', 'rp', x.C.title));
      txt.appendChild(el('span', 'rl', (x.s.versionId || '') + (x.s.label ? (x.s.versionId ? ' · ' : '') + x.s.label : '')));
      row.appendChild(txt);
      row.appendChild(el('span', 'ra', 'a' + x.s.n));
      var rb = el('b', null, mark.text);
      sayMark(rb, mark.said);
      row.appendChild(rb);
      var cv = spotCanvas(28, 'thumb');
      var hs = x.spots.slice(0, 1);
      drawSpot(cv, hs[0], scaleOf(hs), U, { tiny: true, dot: 1.5 });
      row.appendChild(cv);
      r.appendChild(row);
      self.recentRows[x.C.key] = row;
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
    // (a script's dispatch is one too: its verb is its activity, as the backfill names it)
    var script = verb === SCRIPT && s.activity === SCRIPT;
    var cmd = verb === 'run' || verb === 'edit' || script;
    if (cmd) this.logged[s.id] = true;
    var vt = s.versionId ? s.versionId + (s.label ? ' ' + s.label : '') : (s.label || 'a' + s.n);
    var row = {
      seat: s.seat, verb: verb, sid: s.id, attempt: s.n,
      cls: script ? 'run' : cmd ? verb : verb === 'result' ? 'result' + (kind === 'met' ? '' : ' ' + kind) : 'bad',
      // a run names its version; an edit and a result say what, then whose; a script its command line (no Project)
      x: verb === 'run' || script ? vt : target,
      p: script ? '' : shortProject(s.seat.name) + (verb === 'run' ? '' : ' ' + (s.versionId || '')),
      note: verb === 'result' && s.snapshot ? modelNote(s.snapshot) : null,
      ms: Date.now()
    };
    this.logQ.push(row);
    if (this.logQ.length > LOG_MAX) this.logQ.splice(0, this.logQ.length - LOG_MAX);
  };
  // a run of another conversation or of none says so on its row too, as its tab and seat do (live.js originOf)
  Panels.prototype.markOrigin = function (row) {
    var a = this.ctx.live.atts[row.getAttribute('data-sid')], org = a ? this.origin(a) : '';
    var lo = row.querySelector('.lo');
    if (lo.textContent !== org) lo.textContent = org;
  };
  Panels.prototype.logRow = function (r, fresh) {
    var n = el('div', 'lr ' + r.cls + (fresh ? ' new' : ' old'));
    n.style.setProperty('--seat', r.seat.color);
    n.setAttribute('data-seat', r.seat.key);
    if (this.listedSeats && r.seat.key !== CMD_SEAT && !this.listedSeats[r.seat.key]) n.style.display = 'none';
    n.appendChild(el('span', 'lt', clock(r.ms)));
    var ls = el('span', 'ls', r.seat.word ? LT(r.seat.word) : r.seat.name);
    if (r.seat.word) ls.setAttribute('data-i18n', r.seat.word);
    n.appendChild(ls);
    if (r.sid) n.setAttribute('data-sid', r.sid);
    n.appendChild(el('span', 'lo'));
    this.markOrigin(n);
    var lv = el('span', 'lv', LT.word(r.verb));
    lv.setAttribute('data-verb', r.verb);
    n.appendChild(lv);
    var target = el('span', 'lx');
    writeActionTarget(target, r.verb, r.x);
    if (r.note) { target.title = r.note.text; target.setAttribute('data-i18n-title', r.note.key); }
    n.appendChild(target);
    if (r.p) n.appendChild(el('span', 'lp', r.p));
    n.appendChild(el('span', 'la', r.la !== undefined ? r.la : 'a' + r.attempt));
    return n;
  };
  // a command of the channel (an agent's lookup, live.provider): a row of 01 (its words, and how long it took);
  // `queue` false: the row only (the backfill places it)
  Panels.prototype.commandRow = function (c, seat, queue) {
    var key = c.t + '|' + c.label;
    if (this.loggedCmd[key]) return null;
    this.loggedCmd[key] = true;
    var d = typeof c.duration_s === 'number' && isFinite(c.duration_s) ? c.duration_s : null;
    var row = { seat: seat, verb: 'cmd', sid: null, attempt: null, cls: 'cmd' + (c.exit_code ? ' bad' : ''), x: c.label,
      p: '', la: d === null ? '' : (d < 10 ? d.toFixed(1) : d.toFixed(0)) + ' s', ms: c.t * 1000 };
    this.cmdTotal++;   // (03's total counts it, live or backfilled: once, as its row)
    if (queue === false) return row;
    this.logQ.push(row);
    if (this.logQ.length > LOG_MAX) this.logQ.splice(0, this.logQ.length - LOG_MAX);
    return row;
  };
  // rows step in one at a time: a burst of commands keeps a beat instead of landing as one block
  Panels.prototype.runLog = function (t) {
    if (!this.logQ.length) return;
    // a long backlog (a hidden tab coming back): all but the last few go in at once, quietly
    if (this.logQ.length > 8) {
      var self = this, frag = document.createDocumentFragment();
      this.logQ.splice(0, this.logQ.length - 8).reverse().forEach(function (r) { frag.appendChild(self.logRow(r, false)); });
      if (this.logIn.firstChild) this.logIn.firstChild.classList.remove('new');
      this.logIn.insertBefore(frag, this.logIn.firstChild);
    }
    var gap = this.logQ.length > 6 ? 0.16 : this.logQ.length > 2 ? 0.26 : 0.38;
    if (t - this.logAt < gap) return;
    this.logAt = t;
    var r = this.logQ.shift();
    var box = this.logIn;
    var prev = box.firstChild;
    if (prev) prev.classList.remove('new');
    var n = this.logRow(r, true);
    box.insertBefore(n, prev);
    while (box.children.length > LOG_MAX) box.removeChild(box.lastChild);
    this.logStep++;
    box.className = 'log-in ' + (this.logStep % 2 ? 'stepA' : 'stepB');
    this.logShown = (this.logShown || 0) + 1;
  };
  // rows for what was dispatched while the page was not connected (first load, or a reconnect): every attempt in the
  // state at its start time, once (the newest LOG_MAX as rows). Every backfilled command counts in the total; the
  // rate bars and lane ticks only get the ones inside their window
  Panels.prototype.backfill = function (t) {
    var first = !this.backfilled;
    this.backfilled = true;
    var live = this.ctx.live, self = this, nowMs = Date.now();
    var rows = [];
    Object.keys(live.atts).forEach(function (k) {
      var s = live.atts[k];
      if (!s.seat || self.logged[s.id]) return;
      self.logged[s.id] = true;
      var ms = s.startedAt ? Date.parse(s.startedAt) : NaN;
      if (!isFinite(ms) && typeof s.startedT === 'number') ms = s.startedT * 1000;
      if (!isFinite(ms) || ms > nowMs) ms = nowMs;
      var edit = !!(s.changes && s.changes.ops && s.changes.ops.length);
      var vt = s.versionId ? s.versionId + (s.label ? ' ' + s.label : '') : (s.label || 'a' + s.n);
      var script = s.activity === SCRIPT;   // (as live: its verb, and no Project to name)
      rows.push({ seat: s.seat, verb: script ? SCRIPT : edit ? 'edit' : 'run', sid: s.id, attempt: s.n, cls: edit && !script ? 'edit' : 'run',
        x: edit && s.editTxt && !script ? s.editTxt : vt,
        p: script ? '' : shortProject(s.seat.name) + (edit && s.editTxt ? ' ' + (s.versionId || '') : ''), ms: ms });
      var age = (nowMs - ms) / 1000;
      if (age < RATE_BIN * RATE_N) { self.command(s.seat, t - age, false); self.ticks.push({ t: t - age, seat: s.seat, kind: 'dispatch' }); }
      else self.cmdTotal++;
    });
    // the commands of the channel (an agent's lookups) the page has not listed yet
    (this.ctx.commands ? this.ctx.commands() : []).forEach(function (c) {
      var r = self.commandRow(c, self.ctx.commandSeat(c), false);
      if (r) rows.push(r);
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
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    var every = this.ctx.seats();
    // up to four seats each have a lane, as ever; beyond that as many as the panel holds legibly, eight at most
    var gapFit = 3;
    var fit = every.length <= 4 ? every.length
      : clamp(Math.floor((h + gapFit) / (TRACE_LANE_MIN + gapFit)), 4, TRACE_LANES);
    var seats = this.pickSeats(every, fit);
    var now = Math.floor(t), frac = t - now;
    var n = TRACE_S, self = this;
    // A name and its rate share the lane's top line. Give the time labels a separate baseline when there is
    // room. Smaller plots keep their height for the traces, and the same 30 s grid.
    var x0 = 7, cw = w - x0 - 6, dx = cw / n;
    var L = Math.max(seats.length, 1), gapY = L > 4 ? 3 : 5;
    var minLane = w < 330 ? 37 : TRACE_LANE_MIN;    // keep room for two name lines in a narrow pane
    var axis = w >= 176 && h >= L * (minLane + gapY) + 14 ? 14 : 0;
    var plotH = h - axis, lh = (plotH - gapY * (L - 1)) / L;
    this.laneCenters = Object.create(null);
    var nameFont = getComputedStyle(this.traceCv).fontFamily;
    var th = theme(), paper = th.name === 'light';
    this.traceNames = [];
    // a lane's name in lines: the first at most `room` px (beside the rate), the further ones `rest` px (the lane's
    // width); words kept whole where they fit, at most `most` lines (as many as the lane holds above a trace): {lines,
    // whole}
    function nameLines(name, room, rest, most) {
      if (g.measureText(name).width <= room) return { lines: [name], whole: true };
      var width = function (i) { return i ? rest : room; };
      var words = String(name).split(/(\s+)/), lines = [], line = '';
      for (var wi = 0; wi < words.length; wi++) {
        var next = line + words[wi];
        if (!line || g.measureText(next).width <= width(lines.length)) { line = next; continue; }
        lines.push(line.replace(/\s+$/, ''));
        line = words[wi].replace(/^\s+/, '');
      }
      if (line) lines.push(line);
      // a word wider than its line is broken where it reaches the line's end (never drawn over the rate)
      for (var li2 = 0; li2 < lines.length; li2++) {
        var l2 = lines[li2], cut = l2.length;
        while (cut > 1 && g.measureText(l2.slice(0, cut)).width > width(li2)) cut--;
        if (cut < l2.length) lines.splice(li2, 1, l2.slice(0, cut), l2.slice(cut).replace(/^\s+/, ''));
      }
      var fits = lines.length <= most && lines.every(function (l, i) { return g.measureText(l).width <= width(i); });
      if (fits) return { lines: lines, whole: true };
      lines = lines.slice(0, most);
      var last = lines.slice(most - 1).join(' ');
      while (last.length > 1 && g.measureText(last + '…').width > width(most - 1)) last = last.slice(0, -1);
      lines[lines.length - 1] = last + '…';
      return { lines: lines, whole: false };
    }
    var nameHs = [];                               // each lane's name lines' height (the ticks start under them)
    var series = seats.map(function (seat) {
      var v = new Array(n + 2);
      for (var i = 0; i <= n + 1; i++) { var b = self.bins[now - n + i]; v[i] = b ? (b[seat.key] || 0) : 0; }
      var held = new Array(n + 2), carry = 0;       // the afterglow (TRACE_HOLD)
      for (var hi = 0; hi <= n + 1; hi++) { carry = Math.max(v[hi], carry * TRACE_HOLD); held[hi] = carry; }
      var sm = held.map(function (x, i) { return (held[i - 1] || 0) * 0.25 + x * 0.5 + (held[i + 1] || 0) * 0.25; });
      var r = 0; for (var k2 = n - 4; k2 <= n; k2++) r += v[k2] || 0;   // the last five seconds
      return { seat: seat, v: sm, rate: r / (4 + frac) };
    });
    var top = 2;
    series.forEach(function (sr) { sr.v.forEach(function (x) { top = Math.max(top, x); }); });
    var sq = Math.sqrt(top);
    // The same time buckets and data values at every display gain.
    var style = th.instruments || { grid: 1, curveWidth: 1, curveFill: 1 };
    // the time grid: every 30 s
    g.fillStyle = rgba(th.grid, style.grid * (paper ? 0.10 : 0.07));
    for (var m = 30; m < n; m += 30) g.fillRect(Math.round(x0 + cw - m * dx), 0, 1, plotH);
    series.forEach(function (sr, li) {
      var rgb = seatRGB(rgbOf(sr.seat.color));
      var y0 = Math.round(li * (lh + gapY)), base = Math.round(y0 + lh) - 1.5;
      self.laneCenters[sr.seat.key] = y0 + lh / 2;
      if (!paper) {
        var band = g.createLinearGradient(x0, 0, x0 + cw, 0);
        band.addColorStop(0, rgba(rgb, 0.015)); band.addColorStop(1, rgba(rgb, 0.075));
        g.fillStyle = band; g.fillRect(x0, y0, cw, lh);
      }
      g.fillStyle = rgba(rgb, 0.22); g.fillRect(x0, base, cw, 1);
      g.fillStyle = rgba(rgb, 0.9); g.fillRect(0, y0, 2, lh);
      // name and rate
      var since = t - (self.seatHit[sr.seat.key] || -99);
      var hot = clamp(1 - since / 0.8, 0, 1);
      g.textBaseline = 'top';
      var rateTxt = sr.rate >= 9.95 ? sr.rate.toFixed(0) : sr.rate.toFixed(1);
      g.font = '400 11px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
      var rw = g.measureText(rateTxt).width;
      g.textAlign = 'right';
      g.fillStyle = rgba(th.ink, 0.72 + 0.28 * hot);
      g.fillText(rateTxt, w - 6, y0 + 1);
      g.textAlign = 'left';
      g.font = '600 11px ' + nameFont;
      g.fillStyle = rgba(seatTextRGB(rgbOf(sr.seat.color)), 1);
      // the lines the lane holds above a trace of at least 6 px
      var room = cw - rw - 8, most = Math.max(1, Math.floor((lh - 1 - 4 - 6) / 13));
      var named = nameLines(sr.seat.name, room, cw, most);
      named.lines.forEach(function (l, i) { g.fillText(l, x0, y0 + 1 + i * 13); });
      // another conversation's case says so after its name, on a line of its own where that line is too short
      var org = self.seatOrigin(sr.seat), nl = named.lines.length;
      if (org) {
        var used = g.measureText(named.lines[nl - 1]).width + 8, left = (nl > 1 ? cw : room) - used;
        g.font = '500 11px ' + nameFont;
        g.fillStyle = rgba(th.scale, 0.95);
        var below = g.measureText(org).width > left && nl < most, one = nameLines(org, below ? cw : left, cw, 1);
        g.fillText(one.lines[0], below ? x0 : x0 + used, y0 + 1 + (below ? nl++ : nl - 1) * 13);
      }
      nameHs[li] = nl * 13 + 1;
      var span = Math.max(2, lh - nameHs[li] - (lh > 30 ? 8 : 4));
      self.traceNames.push({ name: sr.seat.name, origin: org, whole: named.whole, room: Math.round(room), lines: named.lines.length,
                             within: named.lines.every(function (l, i) {
                               return g.measureText(l).width <= (i ? cw : room) + 0.5; }) });
      // the trace (fills toward the lane's base), drawn additively so the ticks and the head glow over it
      g.save();
      g.beginPath(); g.rect(x0, y0, cw, lh); g.clip();
      g.globalCompositeOperation = th.blend;
      g.beginPath();
      for (var i = 0; i <= n; i++) {
        var x = x0 + (i - frac) * dx, y = base - Math.sqrt(sr.v[i]) / sq * span;
        if (i) g.lineTo(x, y); else g.moveTo(x, y);
      }
      var headY = base - Math.sqrt(sr.v[n]) / sq * span;
      g.strokeStyle = rgba(rgb, 0.85); g.lineWidth = 1.2 * style.curveWidth; g.stroke();
      g.lineTo(x0 + cw, base); g.lineTo(x0 - frac * dx, base); g.closePath();
      var gr = g.createLinearGradient(0, y0, 0, base);
      gr.addColorStop(0, rgba(rgb, 0.32 * style.curveFill)); gr.addColorStop(1, rgba(rgb, 0.03 * style.curveFill));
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
      g.fillStyle = rgba(th.hot, Number((0.5 + 0.5 * hot).toFixed(2)));
      g.fillRect(hx - 1, headY - 1, 2, 2);
      g.restore();
    });
    // The grid's ages. Leave the oldest end clear for the count of idle seats.
    g.font = '500 10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    g.textBaseline = 'bottom';
    g.fillStyle = rgba(th.scale, 0.86);
    this.traceHidden = every.length - seats.length;
    if (this.traceHidden > 0) g.fillText(LT('+{n} idle', { n: this.traceHidden }), x0, h - (axis ? 0 : 4));
    if (axis) {
      g.textAlign = 'center';
      for (var m2 = 30; m2 < n; m2 += 30) {
        var tx = Math.round(x0 + cw - m2 * dx);
        if (!this.traceHidden || tx > 80) g.fillText('−' + m2 + ' s', tx, h);
      }
      g.textAlign = 'left';
    }
    // ticks: a command rises through its seat's lane; a result is a diamond at the lane's top (filled: all met)
    var laneOf = Object.create(null);
    seats.forEach(function (seat, li) { laneOf[seat.key] = li; });
    this.ticks = this.ticks.filter(function (k) { return t - k.t < n + 2; });
    g.globalCompositeOperation = th.blend;
    var lhAll = lh;
    this.ticks.forEach(function (k) {
      var li = laneOf[k.seat.key];
      if (li === undefined) return;
      var nh = nameHs[li], y0 = Math.round(li * (lhAll + gapY)) + nh, lh = lhAll - nh;
      var x = Math.round(x0 + cw - (t - k.t) * dx);
      if (x < x0) return;
      var rgb = seatRGB(rgbOf(k.seat.color));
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

  // How active each seat is, for the places that show only some of them (the seats column, the activity lanes):
  // {running, featured, at} per seat key. A seat with a running attempt comes first, then the seat of the attempt on
  // the stage, then the seats by the durable time of their newest attempt's start or end (so a page that was just
  // opened ranks them as one that watched). Refreshed a few times a second (update).
  Panels.prototype.rankSeats = function (fid) {
    var live = this.ctx.live, ctx = this.ctx, rank = Object.create(null);
    live.caseOrder.forEach(function (ck) {
      var C = live.cases[ck];
      if (!C || !C.seat) return;
      var r = rank[C.seat.key] || (rank[C.seat.key] = { running: 0, featured: 0, at: -Infinity });
      (C.attList || []).forEach(function (a) {
        if (ctx.isRunning(a)) r.running = 1;
        if (fid && a.id === fid) r.featured = 1;
        [a.startedT, a.finishedT].forEach(function (v) { if (typeof v === 'number' && isFinite(v) && v > r.at) r.at = v; });
      });
    });
    this.seatRank = rank;
  };
  // At most `limit` of the seats `every`, the most active ones (rankSeats; among equals the newer case), in the
  // seats' own order. A seat keeps its place until another one is more active, so the choice changes only when
  // something happens.
  Panels.prototype.pickSeats = function (every, limit) {
    if (every.length <= limit) return every;
    var rank = this.seatRank || Object.create(null);
    var ranked = every.map(function (seat, i) {
      var r = rank[seat.key] || {};
      return { seat: seat, i: i, running: r.running || 0, featured: r.featured || 0, at: typeof r.at === 'number' ? r.at : -Infinity };
    });
    ranked.sort(function (p, q) {
      return (q.running - p.running) || (q.featured - p.featured) || (q.at > p.at ? 1 : q.at < p.at ? -1 : 0) || (q.i - p.i);
    });
    return ranked.slice(0, limit).sort(function (p, q) { return p.i - q.i; }).map(function (p) { return p.seat; });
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
    var tot = this.cmdTotal ? 'Σ ' + this.cmdTotal + ' ' + LT.word('cmd') : '';
    if (this.rateN.textContent !== tot) this.rateN.textContent = tot;
    var b0 = Math.floor(t / RATE_BIN);
    for (var bk in this.evBins) if (b0 - (+bk) >= RATE_N) delete this.evBins[bk];
    if (!w || !h) return;
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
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
    var th = theme(), paper = th.name === 'light';
    var style = th.instruments || { grid: 1, bars: 1 };
    var axis = h > 56 && w >= 126 ? 14 : 0;
    g.font = '500 10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    var gut = Math.ceil(g.measureText(evFmt(top)).width) + 5;
    var pw = Math.max(RATE_N, w - gut);
    var gap = pw / RATE_N > 6 ? 2 : 1, bw = pw / RATE_N - gap;
    var base = h - axis - 1, ph = Math.max(4, base - 2 - mark), unit = ph / top;
    if (paper) {
      // Quiet bins stay empty. Only the scale and its ticks run through intervals with no events.
      g.fillStyle = rgba(th.slot, 0.10 * style.grid);
      g.fillRect(0, Math.round(base - ph / 2), pw, 1);
    }
    bins.forEach(function (b, i) {
      var x = Math.round(i * (bw + gap)), bwr = Math.max(1, Math.round(bw));
      if (paper) {
        var tick = i % 6 === 0 ? 5 : 2;
        g.fillStyle = rgba(th.slot, 0.24 * style.grid);
        g.fillRect(x, base - tick, 1, tick);
      } else {
        g.fillStyle = rgba(th.slot, (0.03 + 0.04 * i / RATE_N) * style.grid);
        g.fillRect(x, mark, bwr, base - mark);
      }
      var y = base, now = i === RATE_N - 1;
      b.parts.forEach(function (p) {
        var hh = p.n / RATE_BIN * unit;
        g.fillStyle = rgba(seatRGB(rgbOf(p.seat.color)), (now ? 0.95 : 0.72) * style.bars);
        g.fillRect(x, y - hh, bwr, Math.max(1, hh - (hh > 3 ? 1 : 0)));
        y -= hh;
      });
      if (now && b.parts.length) { g.fillStyle = rgba(th.hot, 0.55); g.fillRect(x, Math.round(y), bwr, 1); }
      // commands: a short seat-coloured dash each, stacked down from the top of the slot
      cmdBins[i].sort(function (p, q) { return p.seat.order - q.seat.order; });
      cmdBins[i].slice(0, 3).forEach(function (c, j) {
        var fresh = clamp(1 - (t - c.t) / 1.5, 0, 1);
        g.fillStyle = fresh > 0 ? rgba(th.hot, Number((0.6 + 0.4 * fresh).toFixed(2))) : rgba(seatRGB(rgbOf(c.seat.color)), 0.95);
        g.fillRect(x, j * 2 + (j ? 1 : 0), bwr, 1.5);
      });
    });
    g.fillStyle = rgba(th.slot, 0.25);
    g.fillRect(0, base, pw, 1);
    // the scale: its top as a hairline and a number
    g.fillStyle = rgba(th.slot, 0.14 * style.grid);
    g.fillRect(0, base - ph, pw, 1);
    g.fillStyle = rgba(th.scale, 0.86);
    g.textAlign = 'right'; g.textBaseline = 'top';
    g.fillText(evFmt(top), w, base - ph - 4);
    if (axis) {
      g.textAlign = 'center'; g.textBaseline = 'bottom';
      for (var age = 2; age <= 4; age += 2) {
        g.fillText('−' + age + ' min', Math.round(pw * (1 - age * 60 / (RATE_N * RATE_BIN))), h);
      }
    }
  };
  // running: running attempts; runs done: ended attempts; targets met: each case's newest verified result (scoped:
  // this design's cases and attempts only, so a conversation with none reads —)
  Panels.prototype.renderNums = function () {
    var live = this.ctx.live, ctx = this.ctx, self = this;
    var running = 0, done = 0, met = 0, total = 0, undecided = 0, powerCases = 0, notes = [];
    live.caseOrder.forEach(function (ck) {
      var C = live.cases[ck];
      if (!self.mineCase(C)) return;
      C.attList.forEach(function (a) {
        if (!self.mine(a)) return;
        if (ctx.isRunning(a)) running++;
        if (a.end) done++;
      });
      var r = ctx.newestResult(C);
      if (!r) return;
      var sc = score(r.snapshot.targets), note = modelNote(r.snapshot);
      met += sc.met; total += sc.total;
      if (sc.total && note && notes.indexOf(note.text) < 0) notes.push(note.text);
      undecided += sc.total - sc.judged;
      if (powerOnly(r.snapshot.targets)) powerCases++;
    });
    if (undecided) notes.push(LT('{n} targets undecided', { n: undecided }));
    if (powerCases) notes.push(LT('Cases with power targets only') + ' · ' + powerCases);
    var text = total ? met + '/' + total : '—', about = notes.join(' · ');
    var key = running + '|' + done + '|' + text + '|' + about;
    if (key === this.numsKey) return;
    this.numsKey = key;
    this.num.run.textContent = running;
    this.num.done.textContent = done;
    this.num.met.textContent = text;
    this.num.met.title = about;
    this.num.met.classList.toggle('noted', !!about);
    sayMark(this.num.met, about && text + ', ' + about);
  };

  // ---------------------------------------------------------------- per frame
  Panels.prototype.update = function (t, k) {
    var self = this;
    var fid = this.ctx.featuredId();
    var seats = this.ctx.seats();
    seats.forEach(function (seat) { self.seatBox(seat); });
    var colH = Math.round(this.box(this.seatsEl).height);
    if (seats.length !== this.placedN || colH !== this.placedH ||
        seats.map(function (s) { return s.key; }).join('|') !== this.placedAll) {
      this.placedN = seats.length; this.placedH = colH;
      this.place();
    }
    this.slowFrame = t - this.lastSlow > 0.25;
    if (this.slowFrame) {
      // who is active may have changed: the seats column follows (the lanes read the ranking each time they draw)
      this.rankSeats(fid);
      var most = Math.min(SEATS_SHOWN, Math.max(3, Math.floor((colH - IDLE_H) / SEAT_MIN_H)));
      if (seats.length > most && !this.seatsOpen) {
        var key = this.pickSeats(seats, most).map(function (s) { return s.key; }).join('|');
        if (key !== this.placedKey) this.place();
      }
    }
    seats.forEach(function (seat) { var S = self.seatEls[seat.key]; if (!S.hidden) self.renderSeat(S, t, fid); });
    var f = fid ? this.ctx.live.atts[fid] || null : null;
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
      this.renderThink();
      Array.prototype.forEach.call(this.logIn.children, function (row) { self.markOrigin(row); });
      this.fitDeck(seats.length);
    }
    this.runLog(t);
    // the lanes move a few px per second of history: ten redraws a second are enough; the rate four times a second
    if (t - (this.traceAt || 0) > 0.1) { this.traceAt = t; this.drawTrace(t); }
    if (t - (this.rateAt || 0) > 0.25) { this.rateAt = t; this.drawRate(t); }
  };

  // ---- the deck's height: what its instruments need now (the command rows, the activity lanes, the rate, the counts),
  // each with its heading. The presentation in the workbench takes it, up to a share of the frame (live-embedded.css)
  Panels.prototype.fitDeck = function (lanes) {
    var need = 0, bodies = [
      [this.logEl, this.logIn.offsetHeight],
      [this.traceCv.parentNode, Math.max(1, lanes) * TRACE_LANE_H + TRACE_AXIS_H],
      [this.rateCv.parentNode, this.rateV.offsetHeight + RATE_PLOT_H],
      [this.numsEl, 0]
    ];
    var nums = this.numsEl.children;
    for (var i = 0; i < nums.length; i++) if (nums[i].offsetHeight) bodies[3][1] += nums[i].offsetHeight + NUM_GAP;
    bodies.forEach(function (b) {
      var dp = b[0].closest('.dp');
      if (dp.offsetHeight) need = Math.max(need, dp.offsetHeight - b[0].offsetHeight + b[1]);
    });
    var v = Math.ceil(need) + 'px';
    if (need && v !== this.deckNeed) document.documentElement.style.setProperty('--deck-need', this.deckNeed = v);
    this.logEl.classList.toggle('whole', this.logIn.offsetHeight <= this.logEl.clientHeight);
  };

  // ---- the pulse between calls (THINK_S, WAIT_S): beside the activity heading, and the word on the last call's seat
  Panels.prototype.renderThink = function () {
    var A = this.ctx.lastActivity ? this.ctx.lastActivity() : null, self = this;
    var gap = A && A.t !== null && A.now !== null ? A.now - A.t : null;
    var on = gap !== null && !A.busy && gap >= THINK_S, waiting = on && gap >= WAIT_S;
    var text = !on ? '' : gap < 120 ? LT('last call {n} s ago', { n: Math.floor(gap) })
      : gap < 5400 ? LT('last call {n} min ago', { n: Math.round(gap / 60) }) : LT('last call {n} h ago', { n: Math.round(gap / 3600) });
    if (!this.thinkEl && this.traceCv && this.traceCv.parentNode) {
      this.thinkEl = el('div', 'think');
      this.thinkEl.setAttribute('aria-live', 'off');
      this.thinkEl.appendChild(el('i', 'think-dot'));
      this.thinkT = el('span', 'think-t');
      this.thinkEl.appendChild(this.thinkT);
      var header = this.statusEl.querySelector('.dp-act .dp-h');
      header.insertBefore(this.thinkEl, header.querySelector('em'));
    }
    if (this.thinkEl) {
      if (this.thinkT.textContent !== text) this.thinkT.textContent = text;
      this.thinkEl.classList.toggle('on', on);
      this.thinkEl.classList.toggle('waiting', waiting);
    }
    var seatKey = on ? A.seatKey : null, word = on ? LT('last call') : '';
    Object.keys(this.seatEls).forEach(function (k) {
      var S = self.seatEls[k], w = k === seatKey ? word : '';
      S.think.classList.toggle('rest', waiting);
      if (S.thinkW === w) return;
      S.thinkW = w;
      S.think.textContent = w;
      S.root.classList.toggle('thinking', !!w);
    });
    Object.keys(this.seatEls).forEach(function (k) { self.clearWord(self.seatEls[k]); });
    this.thinking = { on: on, waiting: waiting, gap: gap, seat: seatKey, text: text };
  };

  // The workspace lays the word over the end of the seat's first line (live-workspace.css). While it shows, a name or an
  // agent under it ends in an ellipsis before it. Each keeps the room and the lines it had, so nothing else moves.
  Panels.prototype.clearWord = function (S) {
    var laid = S.thinkW && getComputedStyle(S.think).position === 'absolute';
    var key = laid ? [S.thinkW, S.head.clientWidth, S.name.textContent, S.who.textContent, S.act.className].join('|') : '';
    if (key === (S.wordKey || '')) return;
    S.wordKey = key;
    var texts = [S.name, S.who];
    texts.forEach(function (n) { n.classList.remove('cut'); n.style.maxWidth = n.style.marginRight = ''; });
    if (!key) return;
    var word = S.think.getBoundingClientRect();
    texts.map(function (n) { return n.getBoundingClientRect(); }).forEach(function (r, i) {
      if (!r.width || r.right <= word.left || r.top >= word.bottom) return;
      var n = texts[i], room = Math.floor(word.left - r.left);
      if (room < WORD_ROOM) room = 0;
      n.style.setProperty('--lines', Math.max(1, Math.round(r.height / (parseFloat(getComputedStyle(n).lineHeight) || r.height))));
      n.style.maxWidth = room + 'px';
      n.style.marginRight = (r.width - room) + 'px';
      n.classList.add('cut');
    });
  };

  // at once (an event or a switch): the featured card and the recent list follow their attempts without waiting a frame
  Panels.prototype.refresh = function (t) {
    var fid = this.ctx.featuredId();
    this.renderFeat(fid ? this.ctx.live.atts[fid] || null : null, t);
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
  // where an attempt's strands leave its seat: the port at the right edge of its row (else of the seat's head)
  Panels.prototype.runAnchor = function (s) {
    if (!s.seat) return null;
    var S = this.seatEls[s.seat.key];
    if (!S) return null;
    var R = S.rows[s.id];
    var col = this.box(this.seatsEl);
    if (S.hidden) return this.idleAnchor(col);
    var box = R ? this.box(R.root) : this.box(S.head);
    if (!box.height) box = this.box(S.head);
    return { x: col.right + 2, y: box.top + box.height / 2 };
  };
  // a folded seat's place: the line that stands for the folded seats (else the column's foot)
  Panels.prototype.idleAnchor = function (col) {
    var box = this.idleEl ? this.box(this.idleEl) : null;
    return { x: col.right + 2, y: box && box.height ? box.top + box.height / 2 : col.bottom - IDLE_H / 2 };
  };
  // an attempt's own row on its seat (null when it has none)
  Panels.prototype.rowAnchor = function (s) {
    var S = s.seat ? this.seatEls[s.seat.key] : null, R = S && !S.hidden ? S.rows[s.id] : null;
    if (!R) return null;
    var col = this.box(this.seatsEl), box = this.box(R.root);
    return box.height ? { x: col.right + 2, y: box.top + box.height / 2 } : null;
  };
  Panels.prototype.seatAnchor = function (seat) {
    var S = this.seatEls[seat.key];
    if (!S) return null;
    var col = this.box(this.seatsEl);
    if (S.hidden) return this.idleAnchor(col);
    var box = this.box(S.head);
    return { x: col.right + 2, y: box.top + box.height / 2 };
  };
  // where an attempt's result lands: the featured card's plots, else its case's row in the recent list, else the
  // list's top
  Panels.prototype.resultAnchor = function (s) {
    var col = this.box(this.resultsEl);
    var fid = this.ctx.featuredId();
    var box = null;
    if (s.id === fid) {
      box = this.box(this.featEl.querySelector('.f-spots') || this.featEl);
    } else if (this.recentRows && this.recentRows[s.caseKey]) {
      box = this.box(this.recentRows[s.caseKey]);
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
    var y = this.laneCenters && this.laneCenters[seat.key];
    if (y === undefined) return null;
    var b = this.box(this.traceCv);
    return { x: b.right - 6, y: b.top + y };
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
      thinking: this.thinking,
      seats: Object.keys(this.seatEls).map(function (k) {
        var S = self.seatEls[k];
        return [S.seat.name, Object.keys(S.rows), S.showing ? S.av.textContent + ' ' + S.at.textContent : null, k];
      }),
      feat: this.feat.key, featMode: this.feat.mode, featSid: this.feat.sid, recent: this.recentKey,
      recentCases: this.recentRows ? Object.keys(this.recentRows) : [],
      nums: { running: this.num.run.textContent, done: this.num.done.textContent, met: this.num.met.textContent },
      deck: { commands: this.cmdTotal, rows: this.logIn.children.length, queued: this.logQ.length,
        lastMin: this.cmds.filter(function (c) { return performance.now() / 1000 - c.t < 60; }).length,
        events: this.evTotal, eventsWindow: this.evT.length, rateShown: this.rateB.textContent }
    };
  };

  // ------------------------------------------------------------------------------------------------ version tree
  // The disclosure of one design case's history: a popover (#vtree, a non-modal dialog) under the case's tab holding a
  // role=tree, one treeitem per version in parent/child order (roots first, children by number) with branch guides;
  // badges CURRENT (the case's pointer), RUNNING n, ON AIR (what the stage shows), the version's latest verified score
  // or its failure, its agent, its label or edit summary. Under each version its attempts as small buttons and an audit
  // link each. Up/Down move between versions, Right expands or enters the attempts, Left collapses or goes to the
  // parent (or back from the attempts), Enter/Space select (a version: its newest verified attempt, else its newest
  // running one, else its newest), Escape closes and returns focus to the toggle; a click outside closes.
  // ctx: {live, isCurrent(a), isRunning(a), editSummary(changes), onAir() -> attempt key, pinned() -> attempt key,
  //       anchor(case key) -> tab element, toggle(case key) -> toggle button, pick(attempt key), changed(),
  //       versionOrigin(case, version record) -> "earlier conversation" or "later conversation" for another conversation's version of a case
  //       this conversation continued (the page's scope), else ''}
  function VersionTree(ctx) {
    var self = this;
    this.ctx = ctx;
    this.caseKey = null;
    this.opened = false;
    this.collapsed = Object.create(null);   // case key + '\n' + version id -> true
    this.key = '';
    this.focusKey = null;
    var root = document.getElementById('vtree');
    if (!root) {
      root = el('div', 'vtree');
      root.id = 'vtree';
      (document.getElementById('live-app') || document.body).appendChild(root);
    }
    root.setAttribute('role', 'dialog');
    root.tabIndex = -1;   // focus stays in the dialog (its Escape) when it has no row to focus
    root.hidden = true;
    root.innerHTML = '';
    this.el = root;
    var head = el('div', 'vt-h');
    this.titleEl = el('span', 'vt-title');
    this.metaEl = el('span', 'vt-meta');
    head.appendChild(this.titleEl);
    head.appendChild(this.metaEl);
    this.tree = el('ul', 'vt-tree');
    this.tree.setAttribute('role', 'tree');
    this.emptyEl = el('p', 'vt-empty', LT('No versions yet'));
    this.emptyEl.hidden = true;
    // the files of the case's solution, where it has several (ctx.files): a row of buttons above the tree; the one
    // whose versions the tree shows is pressed, another one is put on the stage and shown (ctx.pickFile)
    this.filesEl = el('div', 'vt-files');
    this.filesEl.setAttribute('role', 'group');
    this.filesEl.hidden = true;
    root.appendChild(head);
    root.appendChild(this.filesEl);
    root.appendChild(this.tree);
    root.appendChild(this.emptyEl);
    root.addEventListener('keydown', function (e) { self.onKey(e); });
    root.addEventListener('click', function (e) { self.onClick(e); });
    root.addEventListener('focusin', function (e) {
      var f = e.target && e.target.getAttribute && e.target.getAttribute('data-f');
      if (f) self.focusKey = f;
    });
    document.addEventListener('pointerdown', function (e) {
      if (!self.opened || root.contains(e.target)) return;
      var tg = self.ctx.toggle(self.caseKey);
      if (tg && tg.contains(e.target)) return;
      self.close(false);
    }, true);
  }
  VersionTree.prototype.isOpen = function () { return this.opened; };
  VersionTree.prototype.contains = function (node) { return !!node && this.opened && this.el.contains(node); };
  VersionTree.prototype.toggle = function (ck) {
    if (this.opened && this.caseKey === ck) this.close(true);
    else this.open(ck);
  };
  VersionTree.prototype.open = function (ck) {
    if (!this.ctx.live.cases[ck]) return;
    this.caseKey = ck;
    this.opened = true;
    this.focusKey = null;
    this.key = '';
    this.el.hidden = false;
    this.render();
    this.place();
    // focus: what is on air (when it is this case's), else the current version, else the newest
    var rows = this.items();
    var air = this.ctx.onAir(), a = air ? this.ctx.live.atts[air] : null;
    var C = this.ctx.live.cases[ck];
    var want = a && a.caseKey === ck ? 'v:' + (a.versionId || '') : C.current ? 'v:' + C.current : null;
    var target = (want && this.tree.querySelector('[data-f="' + cssq(want) + '"]')) || rows[rows.length - 1] || null;
    if (target) this.focus(target); else this.el.focus();
    this.ctx.changed();
  };
  VersionTree.prototype.close = function (returnFocus) {
    if (!this.opened) return;
    var ck = this.caseKey;
    this.opened = false;
    this.el.hidden = true;
    this.ctx.changed();
    var tg = this.ctx.toggle(ck);
    if (returnFocus && tg) tg.focus();
  };
  // under its tab, inside the viewport
  VersionTree.prototype.place = function () {
    var anchor = this.opened ? this.ctx.anchor(this.caseKey) : null;
    if (!anchor) return;
    var r = anchor.getBoundingClientRect(), W = window.innerWidth;
    var w = this.el.offsetWidth || 360;
    this.el.style.left = Math.round(clamp(r.left, 8, Math.max(8, W - w - 8))) + 'px';
    this.el.style.top = Math.round(r.bottom + 6) + 'px';
  };
  function cssq(s) { return String(s).replace(/["\\]/g, '\\$&'); }
  // an audit or node link (live-inspect.js): embedded, it opens the audit page inside this page (no new window);
  // standalone, in a new tab as before
  function inspectLink(a, url) {
    if (window.OSOpticsInspect) { window.OSOpticsInspect.link(a, url); return; }
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
  }
  VersionTree.prototype.items = function () {
    return Array.prototype.slice.call(this.tree.querySelectorAll('[role=treeitem]'));
  };
  VersionTree.prototype.focus = function (node) {
    if (!node) return;
    this.items().forEach(function (r) { r.tabIndex = -1; });
    var row = node.closest('[role=treeitem]');
    if (row) row.tabIndex = 0;
    node.focus();
    this.focusKey = node.getAttribute('data-f');
  };
  // the versions of a case in tree order: [{id, depth, last, guides}]; versions whose recorded parent is unknown start
  // trees of their own
  VersionTree.prototype.order = function (C) {
    var vs = C.versions, ids = Object.keys(vs);
    var numOf = function (id) { var n = vs[id].number; return typeof n === 'number' ? n : 1e9; };
    var byNum = function (a, b) { return numOf(a) - numOf(b) || (a < b ? -1 : a > b ? 1 : 0); };
    var kids = Object.create(null), roots = [];
    ids.forEach(function (id) {
      var p = vs[id].parent;
      if (typeof p === 'string' && p !== id && vs[p]) (kids[p] || (kids[p] = [])).push(id); else roots.push(id);
    });
    roots.sort(byNum);
    var out = [], seen = Object.create(null);
    var walk = function (id, depth, last, guides) {
      if (seen[id]) return;
      seen[id] = true;
      out.push({ id: id, depth: depth, last: last, guides: guides });
      var ch = (kids[id] || []).sort(byNum);
      var g = depth >= 1 ? guides.concat([!last]) : [];
      ch.forEach(function (c, i) { walk(c, depth + 1, i === ch.length - 1, g); });
    };
    roots.forEach(function (r, i) { walk(r, 0, i === roots.length - 1, []); });
    ids.filter(function (id) { return !seen[id]; }).sort(byNum).forEach(function (id) { walk(id, 0, true, []); });
    return out;
  };
  // an attempt's chip: "a1 ✕", "a2 4/5", "a2 done" (no targets), "a3 ⟳", "a4 lost", "a5 superseded"
  VersionTree.prototype.chip = function (a) {
    var ctx = this.ctx, mark, cls, said = '';
    if (ctx.isCurrent(a)) {
      var res = resultMark(a.snapshot);
      mark = res.text; cls = res.tone; said = res.said && 'a' + a.n + ' ' + res.said;
    } else if (a.status === 'running' && a.superseded) { mark = LT.word('superseded'); cls = 'lost'; }
    else if (a.status === 'running' && a.liveness !== 'lost') { mark = '⟳'; cls = 'running' + (a.liveness === 'late' ? ' late' : ''); }
    else if (a.status === 'lost' || a.liveness === 'lost') { mark = LT.word('lost'); cls = 'lost'; }
    else if (a.status === 'failed') { mark = '✕'; cls = 'failed'; }
    else if (a.status === 'cancelled') { mark = '–'; cls = 'cancelled'; }
    else {
      // finished without a current result: still being verified, or why it has none (never a verified mark)
      var word = resultWord(a, ctx.isCurrent);
      mark = word === 'pending' || !word ? '…' : LT.word(word);
      cls = word === 'pending' || !word ? 'finished pending' : 'finished stale';
    }
    return { text: 'a' + a.n + ' ' + mark, cls: cls, said: said };
  };
  // the rows' content, as plain data (the DOM is rebuilt only when it changes)
  VersionTree.prototype.model = function (C) {
    var ctx = this.ctx, self = this;
    var air = ctx.onAir(), pin = ctx.pinned();
    var byV = Object.create(null), loose = [];
    C.attList.forEach(function (a) {
      if (a.versionId && C.versions[a.versionId]) (byV[a.versionId] || (byV[a.versionId] = [])).push(a); else loose.push(a);
    });
    var att = function (a) {
      var c = self.chip(a);
      // the attempt's design-tree node: linked only when the viewer serves the tree (view --tree); a requirement's
      // run's node lives in that requirement's tree (named <node>@<requirement>)
      var node = a.nodeId && ctx.treeOn && ctx.treeOn() ? a.nodeId : null;
      return { key: a.id, text: c.text, cls: c.cls, said: c.said, air: a.id === air, pin: a.id === pin, node: node,
        design: node && typeof a.design === 'string' && a.design ? a.design : null,
        title: 'a' + a.n + ' · ' + LT.word(a.superseded && a.status === 'running' ? 'superseded' : a.status) +
          (resultWord(a, ctx.isCurrent) ? ' (' + LT('result') + ' ' + LT.word(resultWord(a, ctx.isCurrent)) +
            (resultWhy(resultWord(a, ctx.isCurrent)) ? ': ' + LT(resultWhy(resultWord(a, ctx.isCurrent))) : '') + ')' : '') +
          (ctx.isCurrent(a) && resultAbout(a.snapshot) ? ' · ' + resultAbout(a.snapshot) : '') +
          (a.liveness && a.status === 'running' ? ' (' + LT.word(a.liveness) + ')' : '') + (a.agent !== null ? ' · ' + a.agent : '') +
          (a.label ? ' · ' + a.label : '') + (a.startedAt ? ' · ' + a.startedAt : '') +
          (ctx.attemptNote && ctx.attemptNote(a) ? ' · ' + ctx.attemptNote(a) : '') };
    };
    var rows = this.order(C).map(function (o) {
      var v = C.versions[o.id], list = byV[o.id] || [];
      var running = list.filter(ctx.isRunning).length;
      var best = null, failed = false;
      list.forEach(function (a) { if (ctx.isCurrent(a) && (!best || a.n > best.n)) best = a; });
      var newest = list[list.length - 1];
      if (!best && newest && (newest.status === 'failed' || newest.status === 'lost' || newest.liveness === 'lost')) failed = newest.status === 'failed' ? 'failed' : 'lost';
      var res = best ? resultMark(best.snapshot) : null;
      var note = v.label || ctx.editSummary(v.changes) || '';
      return { id: o.id, depth: o.depth, last: o.last, guides: o.guides, current: C.current === o.id, running: running,
        air: list.some(function (a) { return a.id === air; }), score: res ? res.text : (failed ? LT.word(failed) : ''),
        scoreCls: res ? res.tone : failed ? 'bad' : '', scoreSaid: res ? res.said : '', scoreAbout: res ? resultAbout(best.snapshot) : '', agent: v.agent || '', note: note,
        origin: ctx.versionOrigin ? ctx.versionOrigin(C, v) : '',
        parent: typeof v.parent === 'string' && C.versions[v.parent] ? v.parent : null,
        open: !self.collapsed[C.key + '\n' + o.id], atts: list.map(att) };
    });
    if (loose.length) {
      rows.push({ id: '', depth: 0, last: true, guides: [], current: false, running: loose.filter(ctx.isRunning).length,
        air: loose.some(function (a) { return a.id === air; }), score: '', scoreCls: '', agent: '', note: C.legacy ? LT('earlier kit: no versions') : '',
        parent: null, open: !self.collapsed[C.key + '\n'], atts: loose.map(att), loose: true });
    }
    return rows;
  };
  VersionTree.prototype.render = function () {
    if (!this.opened) return;
    var self0 = this;
    var C = this.ctx.live.cases[this.caseKey];
    if (!C) { this.close(false); return; }
    var rows = this.model(C);
    var nv = Object.keys(C.versions).length;
    var meta = LT(nv === 1 ? '{n} version' : '{n} versions', { n: nv }) + (C.current ? ' · ' + LT('current {v}', { v: C.current }) : '') +
      (C.archived && C.order < 0 ? ' · ' + LT('earlier') : '');
    var ctx = this.ctx, files = ctx.files ? ctx.files(C.key) : [];
    if (files.length < 2) files = [];
    var fileRows = files.map(function (F) {
      var line = ctx.caseLine ? ctx.caseLine(F) : { status: '', txt: '', st: '' };
      return { key: F.key, title: F.title, on: F.key === C.key, status: line.status, txt: line.txt, st: line.st };
    });
    var key = JSON.stringify([C.title, meta, rows, fileRows]);
    if (key === this.key) return;
    this.key = key;
    var hadFile = this.filesEl.contains(document.activeElement) ? document.activeElement.getAttribute('data-case') : null;
    this.filesEl.innerHTML = '';
    this.filesEl.hidden = !fileRows.length;
    this.filesEl.setAttribute('aria-label', LT('Files of this solution'));
    fileRows.forEach(function (f) {
      var b = el('button', 'vt-file' + (f.on ? ' on' : ''));
      if (f.status) b.setAttribute('data-status', f.status);
      b.type = 'button';
      b.setAttribute('data-case', f.key);
      b.setAttribute('aria-pressed', f.on ? 'true' : 'false');
      b.appendChild(el('span', 'vf-name', f.title));
      if (f.txt || f.st) b.appendChild(el('span', 'vf-line', f.txt + (f.st ? ' ' + f.st : '')));
      b.title = f.title + (f.txt ? ' · ' + f.txt : '');
      self0.filesEl.appendChild(b);
    });
    if (hadFile) { var again = this.filesEl.querySelector('[data-case="' + cssq(hadFile) + '"]'); if (again) again.focus(); }
    var label = LT('Version history of {title}', { title: C.title });
    this.el.setAttribute('aria-label', label);
    this.tree.setAttribute('aria-label', LT('Versions of {title}', { title: C.title }));
    this.titleEl.textContent = C.title;
    this.metaEl.textContent = meta;
    this.el.style.setProperty('--seat', C.color || NEUTRAL);
    var had = this.el.contains(document.activeElement) ? this.focusKey : null;
    var tree = this.tree, self = this;
    tree.innerHTML = '';
    this.emptyEl.hidden = rows.length > 0;
    rows.forEach(function (r) {
      var li = el('li', 'vt-row' + (r.current ? ' current' : '') + (r.air ? ' air' : '') + (r.running ? ' running' : ''));
      li.setAttribute('role', 'treeitem');
      li.setAttribute('aria-level', String(r.depth + 1));
      li.setAttribute('aria-selected', r.air ? 'true' : 'false');
      if (r.atts.length) li.setAttribute('aria-expanded', r.open ? 'true' : 'false');
      li.setAttribute('data-f', 'v:' + r.id);
      li.setAttribute('data-v', r.id);
      if (r.parent) li.setAttribute('data-parent', r.parent);
      li.tabIndex = -1;
      li.style.setProperty('--d', String(r.depth));
      var line = el('div', 'vt-line');
      var g = '';
      for (var j = 0; j < r.depth - 1; j++) g += r.guides[j] ? '│ ' : '  ';
      if (r.depth > 0) g += r.last ? '└─' : '├─';
      if (g) { var gs = el('span', 'vt-g', g); gs.setAttribute('aria-hidden', 'true'); line.appendChild(gs); }
      line.appendChild(el('span', 'vt-id', r.loose ? LT('unversioned') : r.id));
      if (r.current) line.appendChild(el('b', 'vt-b cur', LT('CURRENT')));
      if (r.running) line.appendChild(el('b', 'vt-b run', LT('IN PROGRESS') + (r.running > 1 ? ' ' + r.running : '')));
      if (r.air) line.appendChild(el('b', 'vt-b air', LT('ON AIR')));
      if (r.score) {
        var vs = el('span', 'vt-score ' + r.scoreCls, r.score);
        vs.title = r.scoreAbout || '';
        sayMark(vs, r.scoreSaid);
        line.appendChild(vs);
      }
      if (r.agent) line.appendChild(el('span', 'vt-agent', r.agent));
      if (r.origin) line.appendChild(el('span', 'vt-org', r.origin));
      if (r.note) { var nt = el('span', 'vt-note', r.note); nt.title = r.note; line.appendChild(nt); }
      li.appendChild(line);
      if (r.atts.length) {
        var grp = el('div', 'vt-atts');
        grp.setAttribute('role', 'group');
        grp.hidden = !r.open;
        r.atts.forEach(function (x) {
          var b = el('button', 'vt-att ' + x.cls + (x.air ? ' air' : '') + (x.pin ? ' pin' : ''), x.text);
          b.type = 'button';
          b.tabIndex = -1;
          b.title = x.title;
          if (x.said) b.setAttribute('aria-label', x.said);
          b.setAttribute('data-a', x.key);
          b.setAttribute('data-f', 'a:' + x.key);
          if (x.air) b.setAttribute('aria-current', 'true');
          grp.appendChild(b);
          var u = el('a', 'vt-audit', '↗');
          inspectLink(u, '/audit?stream=' + encodeURIComponent(x.key));
          u.tabIndex = -1;
          u.title = LT('Audit {what}', { what: x.text.split(' ')[0] });
          u.setAttribute('aria-label', LT('Audit {what}', { what: (r.loose ? '' : r.id + ' ') + x.text.split(' ')[0] }));
          u.setAttribute('data-f', 'u:' + x.key);
          grp.appendChild(u);
          if (x.node) {
            // the design-tree node this attempt is for: opened in the inspection page (and selected in the tree)
            var nl = el('a', 'vt-audit vt-node', '◆');
            inspectLink(nl, '/audit?node=' + encodeURIComponent(x.node + (x.design ? '@' + x.design : '')));
            nl.tabIndex = -1;
            nl.title = LT('Design-tree node {id}', { id: x.node.slice(0, 12) });
            nl.setAttribute('aria-label', LT('Design-tree node {id} of {what}', { id: x.node.slice(0, 12), what: x.text.split(' ')[0] }));
            nl.setAttribute('data-f', 'n:' + x.key);
            nl.setAttribute('data-node', x.node);
            nl.addEventListener('click', function () {
              if (window.OSOpticsTree) window.OSOpticsTree.select(x.node, x.design || '~');
            });
            grp.appendChild(nl);
          }
        });
        li.appendChild(grp);
      }
      tree.appendChild(li);
    });
    // roving focus: the focused (or on-air, current, last) row is the tree's one tab stop
    var items = this.items();
    var stop = (this.focusKey && tree.querySelector('[data-f="' + cssq(this.focusKey) + '"]')) ||
      tree.querySelector('.vt-row.air') || tree.querySelector('.vt-row.current') || items[items.length - 1];
    if (stop) { var sr = stop.closest('[role=treeitem]'); if (sr) sr.tabIndex = 0; }
    if (had) {
      var back = tree.querySelector('[data-f="' + cssq(had) + '"]');
      if (!back && had.indexOf('v:') !== 0) {
        var ak = had.slice(2), a = this.ctx.live.atts[ak];
        back = a ? tree.querySelector('[data-f="' + cssq('v:' + (a.versionId && C.versions[a.versionId] ? a.versionId : '')) + '"]') : null;
      }
      this.focus(back || items[0]);
    }
    this.place();
  };
  // a version's pick: its newest verified attempt, else its newest running one, else its newest
  VersionTree.prototype.pickVersion = function (vid) {
    var C = this.ctx.live.cases[this.caseKey], ctx = this.ctx;
    if (!C) return;
    var list = C.attList.filter(function (a) { return vid ? a.versionId === vid : !(a.versionId && C.versions[a.versionId]); });
    var pick = null;
    list.forEach(function (a) { if (ctx.isCurrent(a)) pick = a; });
    if (!pick) list.forEach(function (a) { if (ctx.isRunning(a)) pick = a; });
    if (!pick) pick = list[list.length - 1] || null;
    if (pick) ctx.pick(pick.id);
  };
  VersionTree.prototype.setOpen = function (row, open) {
    var vid = row.getAttribute('data-v');
    var k = this.caseKey + '\n' + vid;
    if (open) delete this.collapsed[k]; else this.collapsed[k] = true;
    this.focusKey = 'v:' + vid;
    this.render();
    this.focus(this.tree.querySelector('[data-f="' + cssq('v:' + vid) + '"]'));
  };
  VersionTree.prototype.onClick = function (e) {
    var t = e.target;
    // another file of the solution: on the stage, and its versions here
    var fb = t.closest && t.closest('button.vt-file');
    if (fb) {
      var ck = fb.getAttribute('data-case');
      if (ck !== this.caseKey && this.ctx.live.cases[ck]) {
        if (this.ctx.pickFile) this.ctx.pickFile(ck);
        this.open(ck);
      }
      return;
    }
    var b = t.closest && t.closest('button.vt-att');
    if (b) { this.focus(b); this.ctx.pick(b.getAttribute('data-a')); return; }
    if (t.closest && t.closest('a.vt-audit')) return;   // an audit or node link: live-inspect.js or the browser opens it
    var row = t.closest && t.closest('[role=treeitem]');
    if (row) { this.focus(row); this.pickVersion(row.getAttribute('data-v')); }
  };
  VersionTree.prototype.onKey = function (e) {
    var t = e.target, key = e.key;
    if (key === 'Escape') { e.preventDefault(); e.stopPropagation(); this.close(true); return; }
    if (!t || !t.closest) return;
    var row = t.closest('[role=treeitem]');
    if (!row) return;
    var rows = this.items(), i = rows.indexOf(row), inRow = t === row;
    var grp = row.querySelector('.vt-atts');
    var parts = grp && !grp.hidden ? Array.prototype.slice.call(grp.querySelectorAll('[data-f]')) : [];
    var handled = true;
    if (key === 'ArrowDown') this.focus(rows[Math.min(i + 1, rows.length - 1)]);
    else if (key === 'ArrowUp') this.focus(rows[Math.max(i - 1, 0)]);
    else if (key === 'Home') this.focus(rows[0]);
    else if (key === 'End') this.focus(rows[rows.length - 1]);
    else if (key === 'ArrowRight') {
      if (inRow) {
        if (row.getAttribute('aria-expanded') === 'false') this.setOpen(row, true);
        else if (parts.length) this.focus(parts[0]);
      } else {
        var j = parts.indexOf(t);
        if (j >= 0 && j < parts.length - 1) this.focus(parts[j + 1]);
      }
    } else if (key === 'ArrowLeft') {
      if (inRow) {
        if (row.getAttribute('aria-expanded') === 'true') this.setOpen(row, false);
        else {
          var p = row.getAttribute('data-parent');
          var pr = p ? this.tree.querySelector('[data-f="' + cssq('v:' + p) + '"]') : null;
          if (pr) this.focus(pr);
        }
      } else {
        var k = parts.indexOf(t);
        this.focus(k > 0 ? parts[k - 1] : row);
      }
    } else if (key === 'Enter' || key === ' ') {
      if (inRow) this.pickVersion(row.getAttribute('data-v'));
      else if (t.tagName === 'BUTTON') this.ctx.pick(t.getAttribute('data-a'));
      else if (key === ' ') handled = true;
      else handled = false;   // Enter on an audit link: the browser opens it
    } else handled = false;
    if (handled) { e.preventDefault(); e.stopPropagation(); }
  };

  // ---------------------------------------------------------------- the Earlier picker
  // The archived design cases (inactive for the retention window before the viewer started: no tab, no seat) behind
  // one button at the end of the case strip, "Earlier N", shown while there is one. It opens a small dialog holding a
  // listbox of them, most recently active first (title, agent, last activity, current version): Up/Down/Home/End move,
  // Enter/Space (or a click) opens that case's version tree, Escape closes and returns focus to the button; a click
  // outside, or focus leaving it, closes. A case that gets a new attempt leaves it (it gets its tab).
  // ctx: {cases() -> [{key, title, agent, lastT (server epoch s), current}], open(case key), onOpen()}
  function Earlier(ctx) {
    var self = this;
    this.ctx = ctx;
    this.opened = false;
    this.key = '';
    this.focusKey = null;
    var btn = document.getElementById('earlier');
    if (!btn) {
      btn = el('button', 'earlier');
      btn.id = 'earlier';
      var end = document.querySelector('#top .top-end');
      if (end) end.parentNode.insertBefore(btn, end); else (document.getElementById('top') || document.body).appendChild(btn);
    }
    btn.type = 'button';
    btn.hidden = true;
    btn.setAttribute('aria-haspopup', 'dialog');
    btn.setAttribute('aria-controls', 'earlier-list');
    btn.setAttribute('aria-expanded', 'false');
    btn.title = LT('Earlier design cases: inactive, kept as history');
    this.button = btn;
    var root = document.getElementById('earlier-list');
    if (!root) {
      root = el('div', 'earlier-list');
      root.id = 'earlier-list';
      (document.getElementById('live-app') || document.body).appendChild(root);
    }
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-label', LT('Earlier design cases'));
    root.tabIndex = -1;
    root.hidden = true;
    root.innerHTML = '';
    this.el = root;
    this.list = el('ul', 'ea-list');
    this.list.setAttribute('role', 'listbox');
    this.list.setAttribute('aria-label', LT('Earlier design cases'));
    root.appendChild(this.list);
    btn.addEventListener('click', function () { if (self.opened) self.close(true); else self.open(); });
    root.addEventListener('keydown', function (e) { self.onKey(e); });
    root.addEventListener('click', function (e) {
      var li = e.target.closest && e.target.closest('[role=option]');
      if (li) self.pick(li.getAttribute('data-k'));
    });
    root.addEventListener('focusout', function (e) {
      // focus left the list (Tab out, or to nothing): close it, so the next press of the button opens it again
      var to = e.relatedTarget;
      if (self.opened && (!to || (!root.contains(to) && to !== btn))) self.close(false);
    });
    document.addEventListener('pointerdown', function (e) {
      if (!self.opened || root.contains(e.target) || btn.contains(e.target)) return;
      self.close(false);
    }, true);
  }
  Earlier.prototype.isOpen = function () { return this.opened; };
  Earlier.prototype.contains = function (node) { return !!node && this.opened && this.el.contains(node); };
  function when(t) {
    if (typeof t !== 'number' || !isFinite(t) || t <= 0) return '';
    var d = new Date(t * 1000);
    var p2 = function (v) { return (v < 10 ? '0' : '') + v; };
    return d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate()) + ' ' + p2(d.getHours()) + ':' + p2(d.getMinutes());
  }
  Earlier.prototype.items = function () {
    return Array.prototype.slice.call(this.list.querySelectorAll('[role=option]'));
  };
  Earlier.prototype.open = function () {
    if (!this.ctx.cases().length) return;
    if (this.ctx.onOpen) this.ctx.onOpen();
    this.opened = true;
    this.focusKey = null;
    this.key = '';
    this.el.hidden = false;
    this.render();
    this.focus(this.items()[0] || null);
  };
  Earlier.prototype.close = function (returnFocus) {
    if (!this.opened) return;
    this.opened = false;
    this.el.hidden = true;
    this.button.setAttribute('aria-expanded', 'false');
    if (returnFocus && !this.button.hidden) this.button.focus();
  };
  Earlier.prototype.focus = function (li) {
    if (!li) { this.el.focus(); return; }
    this.items().forEach(function (r) { r.tabIndex = -1; r.setAttribute('aria-selected', 'false'); });
    li.tabIndex = 0;
    li.setAttribute('aria-selected', 'true');
    li.focus();
    this.focusKey = li.getAttribute('data-k');
  };
  // its case's version tree (the picker closes; the tree's Escape returns focus to the button)
  Earlier.prototype.pick = function (ck) {
    if (!ck) return;
    this.close(false);
    this.ctx.open(ck);
  };
  Earlier.prototype.place = function () {
    var r = this.button.getBoundingClientRect(), W = window.innerWidth;
    var w = this.el.offsetWidth || 300;
    this.el.style.left = Math.round(clamp(r.right - w, 8, Math.max(8, W - w - 8))) + 'px';
    this.el.style.top = Math.round(r.bottom + 6) + 'px';
  };
  // the button (its count) and, while open, the list (rebuilt only when it changes; focus stays on its case)
  Earlier.prototype.render = function () {
    var cases = this.ctx.cases(), btn = this.button;
    var txt = LT('Earlier {n}', { n: cases.length });
    if (btn.textContent !== txt) btn.textContent = txt;
    btn.hidden = !cases.length;
    btn.setAttribute('aria-expanded', this.opened ? 'true' : 'false');
    if (!cases.length) {
      // the last one left (a new attempt brought it back): focus held in the list goes to the strip, not to nothing
      var held = this.opened && this.el.contains(document.activeElement);
      this.close(false);
      if (held && this.ctx.refocus) this.ctx.refocus(this.focusKey);
      if (this.key) { this.key = ''; this.list.innerHTML = ''; }   // the last one left it: nothing to list
      return;
    }
    if (!this.opened) return;
    var rows = cases.map(function (c) {
      return { key: c.key, title: c.title, meta: [c.agent || LT('local'), when(c.lastT), c.current ? LT('current {v}', { v: c.current }) : LT('no version')]
        .filter(Boolean).join(' · ') };
    });
    var key = JSON.stringify(rows);
    if (key !== this.key) {
      this.key = key;
      var had = this.el.contains(document.activeElement) ? this.focusKey : null;
      var list = this.list;
      list.innerHTML = '';
      rows.forEach(function (r) {
        var li = el('li', 'ea-item');
        li.setAttribute('role', 'option');
        li.setAttribute('data-k', r.key);
        li.setAttribute('aria-selected', 'false');
        li.setAttribute('aria-label', r.title + ' · ' + r.meta);
        li.tabIndex = -1;
        li.appendChild(el('span', 'ea-title', r.title));
        li.appendChild(el('span', 'ea-meta', r.meta));
        list.appendChild(li);
      });
      var items = this.items();
      var stop = (this.focusKey && list.querySelector('[data-k="' + cssq(this.focusKey) + '"]')) || items[0];
      if (stop) stop.tabIndex = 0;
      if (had) this.focus(stop);
    }
    this.place();
  };
  Earlier.prototype.onKey = function (e) {
    var key = e.key;
    if (key === 'Escape') { e.preventDefault(); e.stopPropagation(); this.close(true); return; }
    var items = this.items(), i = items.indexOf(document.activeElement), handled = true;
    if (key === 'ArrowDown') this.focus(items[Math.min(i + 1, items.length - 1)] || items[0]);
    else if (key === 'ArrowUp') this.focus(items[Math.max(i - 1, 0)] || items[0]);
    else if (key === 'Home') this.focus(items[0]);
    else if (key === 'End') this.focus(items[items.length - 1]);
    else if (key === 'Enter' || key === ' ') { if (i >= 0) this.pick(items[i].getAttribute('data-k')); }
    else handled = false;
    if (handled) { e.preventDefault(); e.stopPropagation(); }
  };

  // a language switch: the labels built once are relabelled, the cached renders are drawn again on the next frame
  Panels.prototype.relabel = function () {
    var self = this, t = this.ctx.now(), fid = this.ctx.featuredId();
    this.renderNums();   // translated status and scope in the title and accessible name
    Object.keys(this.numLabel || {}).forEach(function (k) {
      var lab = self.numLabel[k];
      lab.textContent = LT(lab.getAttribute('data-en'));
    });
    Array.prototype.forEach.call(this.logEl.querySelectorAll('[data-verb]'), function (n) {
      n.textContent = LT.word(n.getAttribute('data-verb'));
    });
    Object.keys(this.seatEls).forEach(function (k) {
      var S = self.seatEls[k], rows = S && S.rows ? S.rows : {};
      Object.keys(rows).forEach(function (r) { rows[r].key = ''; });
      if (S && !S.hidden) self.renderSeat(S, t, fid);
    });
    this.feat.key = '';
    this.recentKey = '';
    this.numsKey = '';   // the deck's count says what the Engine left open in words of the page's language
  };
  // a theme switch: the spot plots are drawn again (the lanes and the rate are drawn every few frames anyway)
  Panels.prototype.retheme = function () {
    this.feat.key = '';
    this.feat.drawnU = null;
    this.recentKey = '';
    this.traceAt = 0;
    this.rateAt = 0;
  };
  VersionTree.prototype.relabel = function () {
    this.emptyEl.textContent = LT('No versions yet');
    this.key = '';
    this.render();
  };
  Earlier.prototype.relabel = function () {
    this.button.title = LT('Earlier design cases: inactive, kept as history');
    this.el.setAttribute('aria-label', LT('Earlier design cases'));
    this.list.setAttribute('aria-label', LT('Earlier design cases'));
    this.key = '';
    this.render();
  };
  // ------------------------------------------------------------------------------------------------ requirements
  // The whole-workspace scope's cards (#reqs; live.js "requirements" makes their content and decides when they are on
  // show): one card per requirement, with its name, its statement (two lines; whole in the title), its solutions
  // (title or name, status, milestones and nodes, its runs in progress; four at most, then "+N more"), its counts, when it
  // was last active and whether something runs now. A card is a button: it opens its requirement (ctx.open). The
  // records that name no requirement are the last card, "History".
  // ctx: {cards() -> [{id, history, current, name, statement, solutions: [{name, title, status, reason, nodes,
  //       milestones, running, lastT}], nodes, milestones, runs, running, lastT, mine}], open(id), ago(t) -> text,
  //       status: {active, abandoned, chosen -> the English word}, only() -> "This conversation only" is on}
  var SOLUTIONS_SHOWN = 4;
  function Requirements(ctx) {
    var self = this;
    this.ctx = ctx;
    this.on = false;
    this.key = '';
    var root = document.getElementById('reqs');
    if (!root) {
      root = el('section', 'reqs');
      root.id = 'reqs';
      (document.getElementById('live-app') || document.body).appendChild(root);
    }
    root.hidden = true;
    root.innerHTML = '';
    this.el = root;
    var head = el('header', 'rq-h');
    this.titleEl = el('h2', 'rq-title');
    this.countEl = el('span', 'rq-count');
    head.appendChild(this.titleEl);
    head.appendChild(this.countEl);
    this.list = el('div', 'rq-list');
    this.emptyEl = el('p', 'rq-empty');
    this.emptyEl.hidden = true;
    root.appendChild(head);
    root.appendChild(this.list);
    root.appendChild(this.emptyEl);
    var open = function (e) {
      var card = e.target && e.target.closest ? e.target.closest('.rq-card') : null;
      if (!card || !self.list.contains(card)) return;
      e.preventDefault();
      self.ctx.open(card.getAttribute('data-id'));
    };
    this.list.addEventListener('click', open);
    this.list.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { open(e); return; }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      var cards = Array.prototype.slice.call(self.list.querySelectorAll('.rq-card')), i = cards.indexOf(document.activeElement);
      if (i < 0) return;
      e.preventDefault();
      var next = cards[clamp(i + (e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : -1), 0, cards.length - 1)];
      if (next) next.focus();
    });
  }
  function plural(n, one, many) { return LT(n === 1 ? one : many, { n: n }); }
  // a card's words, as plain data (the DOM is rebuilt only when they change)
  Requirements.prototype.model = function () {
    var ctx = this.ctx;
    return ctx.cards().map(function (c) {
      var sols = c.solutions.slice(0, SOLUTIONS_SHOWN).map(function (s) {
        var counts = [];
        if (s.milestones !== null) counts.push(plural(s.milestones, '{n} milestone', '{n} milestones'));
        if (s.nodes !== null) counts.push(plural(s.nodes, '{n} node', '{n} nodes'));
        return { title: s.title, status: s.status || '', word: s.status ? LT(ctx.status[s.status]) : '',
          counts: counts.join(' · '), why: s.status === 'abandoned' && s.reason ? s.reason : '',
          running: s.running ? plural(s.running, '{n} run in progress', '{n} runs in progress') : '' };
      });
      var foot = [];
      if (c.solutions.length) foot.push(plural(c.solutions.length, '{n} solution', '{n} solutions'));
      if (c.milestones !== null) foot.push(plural(c.milestones, '{n} milestone', '{n} milestones'));
      if (c.nodes !== null) foot.push(plural(c.nodes, '{n} node', '{n} nodes'));
      else if (c.runs) foot.push(plural(c.runs, '{n} run', '{n} runs'));
      var when = ctx.ago(c.lastT);
      return { id: c.id, name: c.name, statement: c.statement, history: c.history, current: c.current, sols: sols,
        more: c.solutions.length - sols.length, counts: foot.join(' · '), last: when ? LT('Last activity {when}', { when: when }) : '',
        running: c.running ? plural(c.running, '{n} run in progress', '{n} runs in progress') : '' };
    });
  };
  Requirements.prototype.show = function (on) {
    if (on !== this.on) { this.on = on; this.el.hidden = !on; this.key = ''; }
    if (on) this.render();
  };
  Requirements.prototype.relabel = function () { this.key = ''; this.render(); };
  Requirements.prototype.render = function () {
    if (!this.on) return;
    var cards = this.model(), only = this.ctx.only ? this.ctx.only() : false;
    var key = JSON.stringify([LT.lang(), only, cards]);
    if (key === this.key) return;
    this.key = key;
    var active = document.activeElement, had = active && this.list.contains(active) ? active.getAttribute('data-id') : null;
    this.el.setAttribute('aria-label', LT('Requirements of this workspace'));
    this.titleEl.textContent = LT('Requirements of this workspace');
    var real = cards.filter(function (c) { return !c.history; }).length;
    this.countEl.textContent = real ? plural(real, '{n} requirement', '{n} requirements') : '';
    this.emptyEl.hidden = cards.length > 0;
    this.emptyEl.textContent = only
      ? LT('This conversation has not worked on a requirement of this workspace yet. Turn off "This conversation only" to see them all.')
      : LT('This workspace has no requirement yet.');
    var list = this.list;
    list.innerHTML = '';
    cards.forEach(function (c) {
      var card = el('div', 'rq-card' + (c.history ? ' history' : '') + (c.current ? ' current' : '') + (c.running ? ' running' : ''));
      card.setAttribute('role', 'button');
      card.tabIndex = 0;
      card.setAttribute('data-id', c.id);
      var top = el('div', 'rq-top');
      top.appendChild(el('span', 'rq-name', c.name));
      if (c.current) top.appendChild(el('span', 'rq-chip', LT('Current requirement')));
      if (c.running) { var run = el('span', 'rq-run'); run.appendChild(el('i')); run.appendChild(el('span', null, c.running)); top.appendChild(run); }
      card.appendChild(top);
      if (c.statement) { var st = el('p', 'rq-st', c.statement); st.title = c.statement; card.appendChild(st); }
      var sols = el('div', 'rq-sols');
      c.sols.forEach(function (s) {
        var row = el('div', 'rq-sol' + (s.status ? ' ' + s.status : ''));
        row.appendChild(el('span', 'rq-sol-name', s.title));
        if (s.word) row.appendChild(el('span', 'rq-sol-status', s.word));
        if (s.counts) row.appendChild(el('span', 'rq-sol-n', s.counts));
        if (s.running) { var sr = el('span', 'rq-sol-run'); sr.appendChild(el('i')); sr.appendChild(el('span', null, s.running)); row.appendChild(sr); }
        if (s.why) row.title = s.title + ' · ' + s.word + ': ' + s.why;
        sols.appendChild(row);
      });
      if (c.more > 0) sols.appendChild(el('div', 'rq-more', plural(c.more, '+{n} more solution', '+{n} more solutions')));
      if (!c.sols.length) sols.appendChild(el('div', 'rq-more', LT('No solution yet')));
      card.appendChild(sols);
      var foot = el('div', 'rq-foot');
      var facts = [c.counts, c.last].filter(function (x) { return x; }).join(' · ');
      foot.appendChild(el('span', 'rq-facts', facts));
      foot.appendChild(el('span', 'rq-go', LT('Open') + ' →'));
      card.appendChild(foot);
      list.appendChild(card);
    });
    if (had !== null) {
      var back = list.querySelector('.rq-card[data-id="' + cssq(had) + '"]');
      if (back) back.focus();
    }
  };

  window.LivePanels = { Panels: Panels, VersionTree: VersionTree, Earlier: Earlier, Requirements: Requirements, score: score, sayMark: sayMark,
    resultMark: resultMark, resultAbout: resultAbout,
    resultWord: resultWord, resultWhy: resultWhy, resultHelp: resultHelp, drawSpot: drawSpot, scaleOf: scaleOf };
})();
