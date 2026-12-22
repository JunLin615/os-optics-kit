/* Live broadcast: the 3D stage (os-optics-kit view --live). Builds one Engine scene document into a lit optical bench:
   glass, hardware, schematic light (before a result), traced light (a current result only), spot and ambient motion.
   No optical calculation happens here: geometry and rays come from the scene document; the schematic envelope is
   decoration drawn from the clear apertures.
   Themes (live-theme.js, from live.css): on the dark stage light is added to what is behind it (the broadcast look);
   on the light stage (uPaper 1) it is ink on paper: the same programs output a premultiplied colour, with alpha 0 (an
   addition) on the dark stage and the ink's coverage on paper, under one blend state, so a theme switch only sets
   uniforms (no program is compiled again, the camera and the bench stay). Every light keeps its colour's hue
   (LiveTheme.ink). Exposes window.LiveScene. */
(function () {
  'use strict';
  var T = window.OPENSCI_THREE;
  var NORMAL = 1;       // THREE.NormalBlending (not exported by the bundle): with premultipliedAlpha, ONE / ONE_MINUS_SRC_ALPHA
  var MAX_PULSES = 8;
  var MAX_SPOTS = 8;
  var DYNAMIC_DRAW = 35048;   // THREE.DynamicDrawUsage (not exported by the bundle)
  var RIM = 0.5;              // traced beams drawn over one another: each beam below the top one shows a rim this wide
  var RIM_ALL = 1.0;          //   (in stroke half-widths; its stroke only, never its path), all rims together at most,
  var RIM_TOP = 0.2;          //   and the top one's core this much wider than a beam alone (it is the narrowest)

  // base64 -> bytes: the browser's own decoder where it has one (several times faster than atob and a loop)
  var NATIVE_B64 = typeof Uint8Array.fromBase64 === 'function';
  function bytesOf(s) {
    if (NATIVE_B64) return Uint8Array.fromBase64(s);
    var bin = atob(s), bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }
  // a scene field as a typed array: base64 text, or the bytes prepare() decoded ahead of the build
  function b64(s, Kind) {
    var bytes = typeof s === 'string' ? bytesOf(s) : s;
    return new Kind(bytes.buffer, bytes.byteOffset, bytes.byteLength / Kind.BYTES_PER_ELEMENT);
  }
  // decode a scene document's binary fields ahead of its build, a few milliseconds at a time between frames, so that
  // loading a bench (a large design carries ~10 MB of mesh and outline data) never holds the frame loop for long
  var B64_FIELDS = { meshes: ['positions', 'indices', 'normals'], outlines: ['points', 'sides', 'feature'] };
  function prepare(doc, budgetMs) {
    var jobs = [];
    (doc.parts || []).forEach(function (p) {
      Object.keys(B64_FIELDS).forEach(function (kind) {
        (p[kind] || []).forEach(function (o) {
          B64_FIELDS[kind].forEach(function (f) { if (typeof o[f] === 'string') jobs.push([o, f]); });
        });
      });
    });
    var budget = budgetMs || 4, i = 0;
    return new Promise(function (resolve, reject) {
      function slice() {
        try {
          var t0 = performance.now();
          while (i < jobs.length) {
            var j = jobs[i++];
            j[0][j[1]] = bytesOf(j[0][j[1]]);
            if (performance.now() - t0 > budget) break;
          }
        } catch (e) { reject(e); return; }
        if (i < jobs.length) setTimeout(slice, 0); else resolve(doc);
      }
      slice();
    });
  }
  function v3(a) { return new T.Vector3(a[0], a[1], a[2]); }
  function clamp(x, a, b) { return x < a ? a : x > b ? b : x; }
  function smooth(x) { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); }

  // ------------------------------------------------------------------------------------------------ shaders
  var COMMON = [
    'uniform float uTime, uActivity, uSweep, uSweepW, uFocus, uFocusR, uFade, uFogD, uPaper;',
    'uniform vec3 uAxis, uFocusP, uCenter, uHorizon, uZenith, uLift, uSideV;',
    'uniform vec3 uFloorCol, uMetalRim, uEdgeCol, uGlassTint, uGlassRim, uSensorCol, uSensorFrame;',
    'float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }',
    'float fogK(vec3 w) { vec3 d = w - uCenter; return exp(-dot(d, d) / (uFogD * uFogD)); }',
    // the backdrop's colour along a view direction (the floor and hardware fade into exactly this)
    'vec3 bgCol(vec3 d) {',
    '  float h = dot(d, uLift);',
    '  vec3 col = mix(uHorizon, uZenith, smoothstep(-0.02, 0.55, h));',
    '  return mix(col, uHorizon * mix(0.55, 0.94, uPaper), smoothstep(0.0, -0.4, h));',
    '}',
    // a colour c put on a surface with weight w: added on the dark stage, laid on as ink (mixed in) on paper
    'vec3 put(vec3 col, vec3 c, float w) { return uPaper < 0.5 ? col + c * w : mix(col, c, clamp(w, 0.0, 1.0)); }',
    // the stage fading out: to black on the dark stage, to paper on the light one
    'vec3 faded(vec3 c) { return uPaper < 0.5 ? c * uFade : mix(uZenith, c, uFade); }',
    // a light drawn over the scene (premultiplied blending): its energy added on the dark stage (alpha 0), its ink at
    // coverage a on paper
    'vec4 lightOut(vec3 energy, vec3 ink, float a) {',
    '  if (uPaper < 0.5) return vec4(energy, 0.0);',
    '  a = clamp(a, 0.0, 1.0);',
    '  return vec4(ink * a, a);',
    '}'
  ].join('\n');

  var BG_V = [
    'uniform mat4 uInvVP;',
    'varying vec3 vDir; varying vec2 vUv;',
    'void main() {',
    '  vec4 p = uInvVP * vec4(position.xy, 1.0, 1.0);',
    '  vDir = p.xyz / p.w - cameraPosition;',
    '  vUv = position.xy;',
    '  gl_Position = vec4(position.xy, 0.9999, 1.0);',
    '}'].join('\n');
  var BG_F = [COMMON,
    'uniform vec3 uSide, uGlowCol;',
    'varying vec3 vDir; varying vec2 vUv;',
    'void main() {',
    '  vec3 d = normalize(vDir);',
    '  float h = dot(d, uLift);',
    '  vec3 col = bgCol(d);',
    // far "operations room": faint vertical light columns around the bench
    '  float az = atan(dot(d, uSide), dot(d, uAxis));',
    '  float cols = pow(max(0.0, sin(az * 9.0 + 0.7)), 60.0) * smoothstep(0.32, 0.02, abs(h - 0.05));',
    '  float cols2 = pow(max(0.0, sin(az * 23.0 + 2.1)), 140.0) * smoothstep(0.18, 0.0, abs(h - 0.02));',
    // (on paper: faint pencil lines)
    '  col += mix(vec3(0.05, 0.12, 0.16), vec3(-0.035, -0.030, -0.022), uPaper) * cols * (0.35 + 0.15 * uActivity)',
    '    + mix(vec3(0.08, 0.10, 0.12), vec3(-0.03, -0.028, -0.024), uPaper) * cols2 * 0.25;',
    '  col = put(col, uGlowCol, 0.05 * exp(-h * h * 60.0) * (0.4 + 0.6 * uActivity));',
    '  col += (hash(gl_FragCoord.xy + fract(uTime) * 61.0) - 0.5) / 255.0;',
    '  gl_FragColor = vec4(faded(col), 1.0);',
    '}'].join('\n');

  var WORLD_V = [
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec4 w = modelMatrix * vec4(position, 1.0);',
    '  vW = w.xyz;',
    '  vN = normalize(mat3(modelMatrix) * normal);',
    '  gl_Position = projectionMatrix * viewMatrix * w;',
    '}'].join('\n');

  var FLOOR_F = [COMMON,
    'uniform vec3 uSide2, uLightCol; uniform float uPitch, uAxStart, uAxEnd, uBeamW, uLight;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  float u = dot(vW - uCenter, uAxis), v = dot(vW - uCenter, uSide2);',
    '  vec2 g = vec2(u, v) / uPitch;',
    '  vec2 cell = fract(g) - 0.5;',
    '  float r = length(cell) * uPitch;',
    '  float fw = fwidth(r) + 1e-4;',
    '  float holeR = uPitch * 0.09;',
    '  float hole = 1.0 - smoothstep(holeR - fw, holeR + fw, r);',
    '  float rim = (1.0 - smoothstep(0.0, fw * 1.5, abs(r - holeR - fw))) * 0.6;',
    '  float vis = 1.0 - smoothstep(0.15, 0.9, fw / holeR);',
    '  vec3 base = uFloorCol + (hash(floor(vec2(u, v) * 0.5)) - 0.5) * 0.004 * (1.0 + 2.0 * uPaper);',
    // the tapped holes: darker than the table, each with a lit rim (on the dark stage the table's pattern reads by
    // its rims: a visible platform, not a void)
    '  vec3 col = put(base * (1.0 - mix(0.5, 0.14, uPaper) * hole * vis), mix(vec3(0.16, 0.19, 0.22), vec3(0.42, 0.47, 0.54), uPaper),',
    '    rim * vis * mix(0.45, 0.45, uPaper));',
    // the light's reflection on the table under the beam
    '  float along = smoothstep(uAxStart - uBeamW, uAxStart + uBeamW, dot(vW, uAxis)) * (1.0 - smoothstep(uAxEnd - uBeamW * 0.2, uAxEnd + uBeamW * 1.5, dot(vW, uAxis)));',
    '  float pool = exp(-v * v / (uBeamW * uBeamW * 1.6)) * along;',
    '  col = put(col, uLightCol, pool * (0.05 + 0.10 * uActivity) * uLight * mix(1.0, 1.4, uPaper));',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  float graze = pow(1.0 - abs(dot(e, vN)), 4.0);',
    '  col = put(col, mix(vec3(0.04, 0.06, 0.08), vec3(0.74, 0.77, 0.81), uPaper), graze * mix(0.6, 0.3, uPaper));',
    '  float k = fogK(vW);',
    '  gl_FragColor = vec4(faded(mix(bgCol(-e), col, k)), 1.0);',
    '}'].join('\n');

  var METAL_F = [COMMON,
    'uniform vec3 uColor, uKey;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 n = normalize(vN); vec3 e = normalize(cameraPosition - vW);',
    '  if (dot(n, e) < 0.0) n = -n;',
    '  float lam = max(dot(n, uKey), 0.0);',
    '  float fres = pow(1.0 - max(dot(n, e), 0.0), 3.0);',
    '  vec3 h = normalize(uKey + e);',
    '  float spec = pow(max(dot(n, h), 0.0), 40.0);',
    // lit by a key light; on the dark stage a face turned up (the rail's top) is lit at least as by a light
    // overhead, so it stays legible however the key falls on it; its silhouette catches a rim (lit on the dark
    // stage, inked on paper) and a highlight
    '  float sky = max(dot(n, uLift), 0.0) * (1.0 - uPaper);',
    '  vec3 col = uColor * (0.30 + max(1.05 * lam, 0.9 * sky));',
    '  col = put(col, uMetalRim, fres * 0.55);',
    '  col = put(col, mix(vec3(0.5, 0.55, 0.6), vec3(1.0), uPaper), spec * 0.35);',
    '  float ax = dot(vW, uAxis);',
    '  col = put(col, mix(vec3(0.25, 0.4, 0.5), vec3(0.85, 0.92, 1.0), uPaper), exp(-pow((ax - uSweep) / (uSweepW * 1.4), 2.0)) * fres * 0.35);',
    '  gl_FragColor = vec4(faded(mix(bgCol(-e), col, fogK(vW))), 1.0);',
    '}'].join('\n');

  // a lens face: almost clear body; what reads is reflection. A studio of lights (a soft key, a long strip light
  // over the bench, a cool kicker from behind) mirrored in the curved face bends into arcs that show the curvature;
  // an AR-coating tint on the reflection; a glint sweeping diagonally across each face as the sweep runs down the bench
  var GLASS_F = [COMMON,
    'uniform vec3 uKey, uUp; uniform float uBody, uEdge, uLevel;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 n = normalize(vN); vec3 e = normalize(cameraPosition - vW);',
    '  float nv = abs(dot(n, e));',
    '  if (dot(n, e) < 0.0) n = -n;',
    '  float fres = 0.04 + 0.96 * pow(1.0 - nv, 5.0);',
    '  float soft = pow(1.0 - nv, 2.0);',
    '  vec3 r = reflect(-e, n);',
    // two bar lights across the bench (along `side`): one overhead, one low and warm; a curved face bends them into arcs
    '  vec3 rq = r - uSideV * dot(r, uSideV); float ql = length(rq); rq = ql > 1e-4 ? rq / ql : uUp;',
    '  float qa = abs(dot(rq, uAxis));',
    '  float strip = smoothstep(0.972, 0.996, dot(rq, uUp) * 0.80 + qa * 0.60) * smoothstep(0.15, 0.55, ql);',
    '  float strip2 = smoothstep(0.985, 0.998, qa * 0.94 - dot(rq, uUp) * 0.34) * smoothstep(0.15, 0.55, ql);',
    '  float key = pow(max(dot(r, uKey), 0.0), 40.0) * 1.6 + smoothstep(0.55, 0.95, dot(r, uKey)) * 0.18;',
    '  float kick = smoothstep(0.70, 0.97, dot(r, -uKey)) * 0.35;',
    '  float env = 0.05 + 0.20 * smoothstep(-0.3, 0.8, dot(r, uUp));',
    '  vec3 coat = mix(vec3(0.62, 0.42, 1.0), vec3(0.45, 1.0, 0.70), smoothstep(0.25, 0.85, nv));',
    '  vec3 refl = vec3(0.92, 0.96, 1.0) * (strip * 1.1 + key) + vec3(1.0, 0.88, 0.72) * strip2 * 0.45 + vec3(0.55, 0.75, 1.0) * kick;',
    '  float sd = dot(vW, uAxis) + dot(vW - uCenter, normalize(uUp - uSideV)) * 1.1;',
    '  float sweep = exp(-pow((sd - uSweep) / (uSweepW * 0.55), 2.0));',
    '  vec3 fp = vW - uFocusP;',
    '  float focus = uFocus * exp(-dot(fp, fp) / (uFocusR * uFocusR));',
    '  float lum = dot(refl, vec3(0.3, 0.5, 0.2));',
    '  if (uPaper > 0.5) {',
    // on paper glass reads by a pale tinted body that deepens toward its silhouette, and the studio's lights as
    // white arcs on it; the edit's warmth is an amber tint
    '    vec3 c = mix(uGlassTint, uGlassRim, clamp(soft * 1.1 + fres * 0.6, 0.0, 1.0));',
    '    c = mix(c, vec3(1.0), clamp(lum * 0.55 + sweep * (0.25 + 0.5 * soft) * (0.55 + 0.45 * uActivity), 0.0, 0.75));',
    '    c = mix(c, vec3(0.72, 0.42, 0.08), clamp(focus * (0.25 + 0.9 * soft), 0.0, 0.8));',
    '    float al = clamp(0.16 + soft * 0.42 + fres * 0.35 + lum * 0.2 + sweep * 0.15 + focus * 0.25, 0.0, 0.85) * uLevel;',
    '    gl_FragColor = vec4(c, al);',
    '    return;',
    '  }',
    '  vec3 col = uGlassTint * uBody + coat * env * (0.25 + fres * 2.0) + refl * (0.35 + 0.65 * fres) * mix(vec3(1.0), coat, 0.25);',
    '  col += vec3(0.85, 0.95, 1.0) * sweep * (0.22 + 0.7 * soft) * (0.55 + 0.45 * uActivity);',
    '  col += uGlassRim * soft * 0.32 + coat * soft * soft * 0.25;',
    '  col += vec3(1.0, 0.82, 0.48) * focus * (0.18 + 0.9 * soft);',
    '  float a = clamp(uBody * 0.6 + fres * 0.55 + soft * 0.22 + lum * 0.55 + sweep * 0.30 + focus * 0.25, 0.0, 0.9) * uLevel;',
    '  gl_FragColor = vec4(col * uFade, a);',
    '}'].join('\n');

  // a lens edge (ground side wall, flat annulus): a frosted band, lit from the key side, so a lens has a thickness
  // from the side and in three-quarter view (not two rings in the air); on paper a grey band
  var EDGE_F = [COMMON,
    'uniform vec3 uRim, uKey; uniform float uLevel;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 n = normalize(vN); vec3 e = normalize(cameraPosition - vW);',
    '  float nv = abs(dot(n, e));',
    '  float fres = pow(1.0 - nv, 4.0);',
    '  if (dot(n, e) < 0.0) n = -n;',
    '  float lit = 0.55 + 0.45 * max(dot(n, uKey), 0.0);',
    '  float sd = dot(vW, uAxis) + dot(vW - uCenter, normalize(uLift - uSideV)) * 1.1;',
    '  float sweep = exp(-pow((sd - uSweep) / (uSweepW * 0.55), 2.0));',
    // (on the dark stage the ground glass catches a little of the studio's light: a pale grey-blue, darker away from
    // the key, never as bright as a face's reflections)
    '  vec3 frost = mix(uEdgeCol, uGlassRim * 0.48, 0.66) * lit;',
    '  vec3 col = mix(frost, uEdgeCol, uPaper) + uRim * (fres * 0.10 + sweep * 0.06) * (1.0 - uPaper);',
    '  float a = mix(0.42 + fres * 0.16 + sweep * 0.05, 0.30 + fres * 0.20 + sweep * 0.08, uPaper);',
    '  gl_FragColor = vec4(col, a * uLevel);',
    '}'].join('\n');

  var LINE_V = [
    'varying vec3 vW;',
    'void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }'
  ].join('\n');
  var LINE_F = [COMMON,
    'uniform vec3 uColor; uniform float uAlpha, uGlint;',
    'varying vec3 vW;',
    'void main() {',
    // a rim catches the light on one side (it turns slowly), the rest of the ring stays dim: rims, not hoops
    '  vec3 d = vW - uCenter;',
    '  float ang = atan(dot(d, uLift), dot(d, uSideV));',
    '  float glint = pow(0.5 + 0.5 * cos(ang - 2.25 - 0.35 * sin(uTime * 0.21)), 4.0);',
    '  float sd = dot(vW, uAxis) + dot(d, normalize(uLift - uSideV)) * 1.1;',
    '  float sweep = exp(-pow((sd - uSweep) / (uSweepW * 0.55), 2.0));',
    '  vec3 fp = vW - uFocusP;',
    '  float focus = uFocus * exp(-dot(fp, fp) / (uFocusR * uFocusR));',
    // (on paper a rim is an ink line that the glint only strengthens: an outline, not a sparkle)
    '  float k = uAlpha * (mix(1.0, mix(0.07 + 1.8 * glint, 0.55 + 0.7 * glint, uPaper), uGlint) + 1.8 * sweep);',
    '  vec3 col = uColor * k + vec3(1.0, 0.8, 0.45) * focus * 0.9;',
    '  float f = fogK(vW) * uFade;',
    '  gl_FragColor = lightOut(col * f, mix(uColor, vec3(0.66, 0.36, 0.04), clamp(focus * 1.5, 0.0, 1.0)), (k * 1.6 + focus * 0.9) * f);',
    '}'].join('\n');

  // a source: the emitting face (toward the bench) burns hot (on paper: in its light's ink), the rest of the body is
  // hardware
  var EMIT_F = [COMMON,
    'uniform vec3 uColor; uniform float uLevel;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  vec3 n = normalize(vN);',
    '  float nv = abs(dot(n, e));',
    '  float front = smoothstep(0.55, 0.9, dot(n, uAxis));',
    '  vec3 hot = uPaper < 0.5 ? mix(uColor * 0.75, vec3(1.0, 0.97, 0.9), pow(nv, 2.0)) * (0.8 + 0.5 * uLevel + 0.25 * uActivity)',
    '    : mix(uColor, mix(uColor, vec3(1.0), 0.4), pow(nv, 2.0) * (0.3 + 0.4 * uLevel));',
    '  float fres = pow(1.0 - nv, 3.0);',
    '  vec3 body = mix(vec3(0.045, 0.05, 0.06), vec3(0.42, 0.45, 0.49), uPaper) * (0.5 + 0.5 * abs(n.z));',
    '  body = put(body, mix(vec3(0.25, 0.32, 0.4), uMetalRim, uPaper), fres * 0.5);',
    '  body += uColor * 0.12 * uLevel * (1.0 - nv) * (1.0 - uPaper);',
    '  gl_FragColor = vec4(faded(mix(body, hot, front)), 1.0);',
    '}'].join('\n');

  var SENSOR_F = [COMMON,
    'uniform vec3 uU, uV, uC, uSpot[' + MAX_SPOTS + '], uSpotCol[' + MAX_SPOTS + '], uHintCol;',
    'uniform float uHalfU, uHalfV, uSpotN, uSpotLevel, uHint;',
    'uniform vec3 uHintP;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 d = vW - uC;',
    '  float x = dot(d, uU), y = dot(d, uV);',
    '  float ex = uHalfU - abs(x), ey = uHalfV - abs(y);',
    '  float edge = min(ex, ey);',
    '  float fw = fwidth(x) + fwidth(y) + 1e-4;',
    '  vec2 gp = abs(fract(vec2(x, y) / (uHalfU / 5.0)) - 0.5);',
    '  float grid = (1.0 - smoothstep(0.0, fw * 5.0 / uHalfU * 2.0, min(gp.x, gp.y))) * 0.5;',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  float fres = pow(1.0 - abs(dot(normalize(vN), e)), 2.0);',
    '  vec3 col = put(uSensorCol, mix(vec3(0.05, 0.09, 0.12), uSensorFrame, uPaper), fres * mix(1.0, 0.15, uPaper));',
    '  col = put(col, mix(vec3(0.08, 0.16, 0.2), uSensorFrame, uPaper), grid * mix(0.2, 0.14, uPaper));',
    '  col = put(col, uSensorFrame, (1.0 - smoothstep(0.0, fw * 3.0, edge)) * mix(0.8, 0.9, uPaper));',
    '  vec3 fp = vW - uFocusP;',
    // an edited image plane: its face warms and its frame lights up while the attempt computes
    '  float fk = uFocus * exp(-dot(fp, fp) / (uFocusR * uFocusR));',
    '  vec3 warm = mix(vec3(1.0, 0.82, 0.48), vec3(0.72, 0.42, 0.08), uPaper);',
    '  col = put(col, warm, fk * (0.10 + grid * 0.25));',
    '  col = put(col, mix(vec3(1.0, 0.85, 0.55), vec3(0.66, 0.36, 0.04), uPaper), fk * (1.0 - smoothstep(0.0, fw * 6.0, edge)) * 0.9);',
    '  float hr = length(vW - uHintP);',
    '  col = put(col, uHintCol, uHint * (exp(-hr * hr / (uHalfU * uHalfU * 0.03)) * 0.35 + exp(-hr * hr / (uHalfU * uHalfU * 0.003)) * 0.25) * (0.7 + 0.3 * sin(uTime * 1.7)));',
    '  for (int i = 0; i < ' + MAX_SPOTS + '; i++) {',
    '    if (float(i) >= uSpotN) break;',
    '    float r2 = dot(vW - uSpot[i], vW - uSpot[i]);',
    '    col = put(col, uSpotCol[i], uSpotLevel * (exp(-r2 / (uHalfU * uHalfU * 0.0004)) * 1.6 + exp(-r2 / (uHalfU * uHalfU * 0.006)) * 0.35));',
    '  }',
    '  gl_FragColor = vec4(faded(col), 1.0);',
    '}'].join('\n');

  // camera-facing ribbon: one quad per polyline segment
  var RIBBON_V = [
    'attribute vec3 aDir; attribute float aSide; attribute float aS; attribute float aW; attribute float aSeed; attribute float aSrc;',
    'uniform float uWidth, uNCol, uNest; uniform vec3 uCols[4];',
    'varying float vSide; varying float vS; varying float vSeed; varying vec3 vW; varying vec3 vCol;',
    'void main() {',
    '  vec4 w = modelMatrix * vec4(position, 1.0);',
    '  vec3 toCam = normalize(cameraPosition - w.xyz);',
    '  vec3 off = cross(normalize(aDir), toCam);',
    '  float l = length(off);',
    '  off = l > 1e-4 ? off / l : vec3(0.0, 0.0, 1.0);',
    '  float dist = length(cameraPosition - w.xyz);',
    // uNest: a flat band of the stroke's full colour (in half-widths) added around the ray's own path, so a beam below
    // another shows as a rim around it; the path itself never moves
    '  float width = max(uWidth * aW, dist * 0.0018);',
    '  w.xyz += off * aSide * width * (1.0 + uNest);',
    '  vSide = aSide * (1.0 + uNest); vS = aS; vSeed = aSeed; vW = w.xyz;',
    '  vCol = uNCol > 0.5 ? uCols[int(mod(aSrc + 0.5, uNCol))] : vec3(1.0);',
    '  gl_Position = projectionMatrix * viewMatrix * w;',
    '}'].join('\n');
  var RIBBON_F = [COMMON,
    'uniform vec3 uColor; uniform float uLevel, uHead, uCore, uHalo, uPulse[' + MAX_PULSES + '], uFlow, uSoft, uInkK, uInkMax, uOcc, uNest, uWhite;',
    'varying float vSide; varying float vS; varying float vSeed; varying vec3 vW; varying vec3 vCol;',
    'void main() {',
    '  if (vS > uHead + 0.002) discard;',
    '  float x = max(abs(vSide) - uNest, 0.0);',
    '  float prof = exp(-x * x * 18.0) * uCore + exp(-x * x * 2.5) * uHalo;',
    '  float pulse = 0.0;',
    '  for (int i = 0; i < ' + MAX_PULSES + '; i++) { float d = (vS - uPulse[i]) / 0.035; pulse += exp(-d * d); }',
    '  float flow = 0.5 + 0.5 * sin((vS * 9.0 - uTime * 1.6 * uFlow) + vSeed * 6.28);',
    '  float head = exp(-pow((vS - uHead) / 0.02, 2.0)) * step(uHead, 1.2) * 2.5;',
    '  float drift = mix(1.0, 0.65 + 0.35 * flow, uSoft);',
    '  float k = prof * uLevel * (drift + pulse * (0.9 + 0.8 * uActivity) + head);',
    // a white-hot core on the dark stage only (on paper the ink keeps its hue), and only on a beam alone (uWhite: in a
    // nest of wavelengths every stroke keeps its colour)
    '  vec3 col = uColor * vCol * k + mix(vec3(1.0), vCol, 0.5) * exp(-x * x * 40.0) * (pulse * 0.25 + head * 0.4) * uLevel * uCore * uWhite;',
    '  float f = fogK(vW) * uFade;',
    '  if (uPaper < 0.5 && uOcc > 0.0) {',
    // Traced light uses premultiplied source-over. Leave enough coverage for the brightest emitted channel
    // so that adding the glass or a neighbouring ray behind it cannot clip one channel and shift the hue.
    '    vec3 e = col * f;',
    '    float peak = max(e.r, max(e.g, e.b));',
    '    float cover = clamp(exp(-x * x * 18.0) * uCore * uLevel * 1.4, 0.0, 1.0) * uOcc * f;',
    '    gl_FragColor = vec4(e / max(1.0, peak), max(cover, min(1.0, peak)));',
    '  } else gl_FragColor = lightOut(col * f, uColor * vCol, min(k * uInkK, uInkMax) * f);',
    '}'].join('\n');

  // the schematic light envelope: a soft tube of revolution, bright at its silhouette
  var ENV_V = [
    'attribute float aS; attribute float aSrc;',
    'uniform float uNCol; uniform vec3 uCols[4];',
    'varying vec3 vW; varying vec3 vN; varying float vS; varying vec3 vCol;',
    'void main() {',
    '  vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; vN = normalize(mat3(modelMatrix) * normal); vS = aS;',
    '  vCol = uNCol > 0.5 ? uCols[int(mod(aSrc + 0.5, uNCol))] : vec3(1.0);',
    '  gl_Position = projectionMatrix * viewMatrix * w;',
    '}'].join('\n');
  var ENV_F = [COMMON,
    'uniform vec3 uColor; uniform float uLevel, uPulse[' + MAX_PULSES + '], uGlassA, uGlassB, uInkK, uInkMax;',
    'varying vec3 vW; varying vec3 vN; varying float vS; varying vec3 vCol;',
    'void main() {',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  float nv = abs(dot(normalize(vN), e));',
    '  float rim = pow(1.0 - nv, 2.2);',
    '  float pulse = 0.0;',
    '  for (int i = 0; i < ' + MAX_PULSES + '; i++) { float d = (vS - uPulse[i]) / 0.05; pulse += exp(-d * d); }',
    '  float drift = 0.75 + 0.25 * sin(vS * 23.0 - uTime * 1.3) * sin(vS * 7.0 + uTime * 0.4);',
    '  float inGlass = smoothstep(uGlassA - 0.01, uGlassA + 0.02, vS) * (1.0 - smoothstep(uGlassB - 0.02, uGlassB + 0.01, vS));',
    '  float ends = smoothstep(0.0, 0.05, vS) * (1.0 - smoothstep(0.985, 1.0, vS));',
    '  float endOn = 1.0 - 0.85 * pow(abs(dot(e, uAxis)), 3.0);',
    '  float k = ((0.03 + rim * 0.35) * drift * (1.0 - 0.5 * inGlass) + pulse * (0.06 + rim * 0.4) * (0.5 + 0.7 * uActivity)) * endOn;',
    '  float kk = k * ends * uLevel * fogK(vW) * uFade;',
    '  gl_FragColor = lightOut(uColor * vCol * kk, uColor * vCol, min(kk * uInkK, uInkMax));',
    '}'].join('\n');

  // billboards: glows, dust, comets, reticles
  var BILL_V = [
    'attribute vec2 aCorner; attribute vec4 aSeed; attribute vec3 aStretch;',
    'uniform float uSize, uSpread, uMode;',
    'uniform vec3 uBox;',
    'varying vec2 vC; varying float vA; varying vec4 vSeed; varying vec3 vW;',
    COMMON,
    'void main() {',
    '  vec3 p = position;',
    '  float a = 1.0;',
    '  if (uMode > 0.5 && uMode < 1.5) {',  // dust: drift inside a box around the bench
    '    vec3 ph = aSeed.xyz * 6.2831;',
    '    p += vec3(sin(uTime * 0.07 + ph.x), sin(uTime * 0.05 + ph.y), sin(uTime * 0.06 + ph.z)) * uBox * 0.06;',
    '    a = 0.45 + 0.55 * sin(uTime * (0.6 + aSeed.w) + ph.x);',
    '  }',
    '  vec4 w = modelMatrix * vec4(p, 1.0);',
    '  vW = w.xyz;',
    '  vec4 mv = viewMatrix * w;',
    '  vec2 c = aCorner;',
    '  float size = uSize * (0.6 + aSeed.w * 0.8);',
    '  if (uMode > 2.5) {',  // comet: stretched along its (view-space) direction
    '    vec3 sd = (viewMatrix * vec4(aStretch, 0.0)).xyz;',
    '    vec2 dir = length(sd.xy) > 1e-5 ? normalize(sd.xy) : vec2(1.0, 0.0);',
    '    vec2 nrm = vec2(-dir.y, dir.x);',
    '    mv.xy += dir * c.x * size * uSpread + nrm * c.y * size;',
    '  } else {',
    '    mv.xy += c * size;',
    '  }',
    '  vC = c; vA = a; vSeed = aSeed;',
    '  gl_Position = projectionMatrix * mv;',
    '}'].join('\n');
  var BILL_F = [COMMON,
    'uniform vec3 uColor; uniform float uLevel, uMode, uInkK, uInkMax;',
    'varying vec2 vC; varying float vA; varying vec4 vSeed; varying vec3 vW;',
    'void main() {',
    '  float r = length(vC);',
    '  float k;',
    '  if (uMode > 3.5) {',   // reticle ring with ticks
    '    float ring = exp(-pow((r - 0.62) / 0.035, 2.0));',
    '    float ang = atan(vC.y, vC.x) + uTime * 0.4;',
    '    float ticks = step(0.85, abs(sin(ang * 2.0))) * exp(-pow((r - 0.8) / 0.06, 2.0));',
    '    k = (ring * 0.9 + ticks * 0.8) * (0.85 + 0.15 * sin(uTime * 3.0));',
    '  } else if (uMode > 2.5) {',
    '    float tail = smoothstep(-1.0, 0.8, vC.x) * (1.0 - smoothstep(0.8, 1.0, vC.x));',
    '    k = exp(-vC.y * vC.y * 10.0) * tail * tail;',
    '  } else {',
    '    k = exp(-r * r * 5.0) + exp(-r * r * 40.0) * 1.5;',
    '    k *= 1.0 - smoothstep(0.85, 1.0, r);',
    '  }',
    '  float near = 1.0;',
    '  if (uMode > 0.5 && uMode < 1.5) {',  // dust catches the light near the beam
    '    vec3 d = vW - uCenter; float lat = length(d - uAxis * dot(d, uAxis));',
    '    near = 0.18 + 1.4 * exp(-lat * lat / (uFocusR * uFocusR * 0.35)) * (0.5 + 0.8 * uActivity);',
    '  }',
    '  float kk = k * vA * uLevel * near * fogK(vW) * uFade;',
    '  gl_FragColor = lightOut(uColor * kk, uColor, min(kk * uInkK, uInkMax));',
    '}'].join('\n');

  // ------------------------------------------------------------------------------------------------ helpers
  function shader(uniforms, v, f, opts) {
    opts = opts || {};
    var m = new T.ShaderMaterial({
      uniforms: uniforms, vertexShader: v, fragmentShader: f,
      transparent: !!opts.transparent, depthWrite: opts.depthWrite !== undefined ? opts.depthWrite : !opts.transparent,
      depthTest: opts.depthTest !== undefined ? opts.depthTest : true,
      side: opts.side !== undefined ? opts.side : T.DoubleSide
    });
    // a light: premultiplied "over", which adds (alpha 0) on the dark stage and lays ink (alpha = coverage) on paper
    if (opts.light) { m.blending = NORMAL; m.premultipliedAlpha = true; m.transparent = true; m.depthWrite = false; }
    m.toneMapped = false;
    return m;
  }
  function merge(shared, own) {
    var u = {};
    Object.keys(shared).forEach(function (k) { u[k] = shared[k]; });
    Object.keys(own || {}).forEach(function (k) { u[k] = own[k]; });
    return u;
  }
  function color(rgb) { return new T.Vector3(rgb[0], rgb[1], rgb[2]); }
  // a light's colour on the stage in the theme now applied (live-theme.js): its hue kept, its value as the stage needs
  function themeInk(rgb) { return window.LiveTheme ? window.LiveTheme.ink(rgb) : rgb.slice(); }
  function hexOf(rgb) {
    return (Math.round(clamp(rgb[0], 0, 1) * 255) << 16) | (Math.round(clamp(rgb[1], 0, 1) * 255) << 8) | Math.round(clamp(rgb[2], 0, 1) * 255);
  }

  // an axis-aligned (in the bench frame) box as a BufferGeometry with flat normals
  function boxGeometry(center, a, s, l, ha, hs, hl) {
    var pos = [], nor = [], idx = [];
    var axes = [[a, s, l, ha, hs, hl], [s, l, a, hs, hl, ha], [l, a, s, hl, ha, hs]];
    axes.forEach(function (ax) {
      [1, -1].forEach(function (sign) {
        var n = ax[0].clone().multiplyScalar(sign);
        var c = center.clone().addScaledVector(ax[0], sign * ax[3]);
        var u = ax[1].clone().multiplyScalar(ax[4]), v = ax[2].clone().multiplyScalar(ax[5] * sign);
        var base = pos.length / 3;
        [[-1, -1], [1, -1], [1, 1], [-1, 1]].forEach(function (q) {
          var p = c.clone().addScaledVector(u, q[0]).addScaledVector(v, q[1]);
          pos.push(p.x, p.y, p.z); nor.push(n.x, n.y, n.z);
        });
        idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
      });
    });
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
    g.setAttribute('normal', new T.Float32BufferAttribute(nor, 3));
    g.setIndex(idx);
    return g;
  }
  function quadGeometry(center, u, v) {
    var pos = [], nor = [];
    var n = new T.Vector3().crossVectors(u, v).normalize();
    [[-1, -1], [1, -1], [1, 1], [-1, 1]].forEach(function (q) {
      var p = center.clone().addScaledVector(u, q[0]).addScaledVector(v, q[1]);
      pos.push(p.x, p.y, p.z); nor.push(n.x, n.y, n.z);
    });
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
    g.setAttribute('normal', new T.Float32BufferAttribute(nor, 3));
    g.setIndex([0, 1, 2, 0, 2, 3]);
    return g;
  }
  function cylinder(from, to, radius, segs, open, thetaLen) {
    var dir = to.clone().sub(from), len = dir.length();
    var g = new T.CylinderGeometry(radius, radius, len, segs || 24, 1, !!open, 0, thetaLen || Math.PI * 2);
    var m = new T.Mesh(g);
    m.position.copy(from).addScaledVector(dir, 0.5);
    m.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), dir.normalize());
    return m;
  }
  // ribbon geometry from polylines: [{points: [Vector3...], width, seed}], s = axial parameter of each point
  function ribbonGeometry(lines, sOf) {
    var pos = [], dir = [], side = [], ss = [], ww = [], seed = [], src = [], idx = [];
    lines.forEach(function (ln) {
      var p = ln.points;
      for (var i = 0; i + 1 < p.length; i++) {
        var a = p[i], b = p[i + 1];
        var d = b.clone().sub(a);
        if (d.lengthSq() < 1e-10) continue;
        var ext = d.clone().multiplyScalar(0);
        var a2 = a.clone().sub(ext), b2 = b.clone().add(ext);
        var base = pos.length / 3;
        [[a2, -1, sOf(a)], [a2, 1, sOf(a)], [b2, 1, sOf(b)], [b2, -1, sOf(b)]].forEach(function (q) {
          pos.push(q[0].x, q[0].y, q[0].z); dir.push(d.x, d.y, d.z); side.push(q[1]); ss.push(q[2]);
          ww.push(ln.width); seed.push(ln.seed || 0); src.push(ln.src || 0);
        });
        idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
      }
    });
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
    g.setAttribute('aDir', new T.Float32BufferAttribute(dir, 3));
    g.setAttribute('aSide', new T.Float32BufferAttribute(side, 1));
    g.setAttribute('aS', new T.Float32BufferAttribute(ss, 1));
    g.setAttribute('aW', new T.Float32BufferAttribute(ww, 1));
    g.setAttribute('aSeed', new T.Float32BufferAttribute(seed, 1));
    g.setAttribute('aSrc', new T.Float32BufferAttribute(src, 1));
    g.setIndex(idx);
    return g;
  }
  // N billboards; positions given (or zeros), each with 4 corners
  function billboardGeometry(n, posFn) {
    var pos = new Float32Array(n * 12), cor = new Float32Array(n * 8), sd = new Float32Array(n * 16),
      st = new Float32Array(n * 12), idx = new Uint32Array(n * 6);
    var corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
    for (var i = 0; i < n; i++) {
      var p = posFn ? posFn(i) : [0, 0, 0];
      var s = [Math.random(), Math.random(), Math.random(), Math.random()];
      for (var k = 0; k < 4; k++) {
        var j = i * 4 + k;
        pos[j * 3] = p[0]; pos[j * 3 + 1] = p[1]; pos[j * 3 + 2] = p[2];
        cor[j * 2] = corners[k][0]; cor[j * 2 + 1] = corners[k][1];
        sd[j * 4] = s[0]; sd[j * 4 + 1] = s[1]; sd[j * 4 + 2] = s[2]; sd[j * 4 + 3] = s[3];
        st[j * 3] = 1;
      }
      idx.set([i * 4, i * 4 + 1, i * 4 + 2, i * 4, i * 4 + 2, i * 4 + 3], i * 6);
    }
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.BufferAttribute(pos, 3));
    g.setAttribute('aCorner', new T.BufferAttribute(cor, 2));
    g.setAttribute('aSeed', new T.BufferAttribute(sd, 4));
    g.setAttribute('aStretch', new T.BufferAttribute(st, 3));
    g.setIndex(new T.BufferAttribute(idx, 1));
    return g;
  }
  function setBillboard(g, i, p, stretch) {
    var pos = g.attributes.position.array, st = g.attributes.aStretch.array;
    for (var k = 0; k < 4; k++) {
      var j = (i * 4 + k) * 3;
      pos[j] = p.x; pos[j + 1] = p.y; pos[j + 2] = p.z;
      if (stretch) { st[j] = stretch.x; st[j + 1] = stretch.y; st[j + 2] = stretch.z; }
    }
  }

  // ------------------------------------------------------------------------------------------------ Stage
  // a renderer that draws nothing, for a browser without WebGL
  function nullRenderer() {
    var c = document.createElement('canvas');
    function nop() {}
    return { domElement: c, setClearColor: nop, setPixelRatio: nop, setSize: nop, render: nop, compile: nop,
             compileAsync: function () { return Promise.resolve(); }, dispose: nop, getContext: function () { return null; },
             info: { render: {}, memory: {} }, capabilities: {}, outputColorSpace: null, toneMapping: null };
  }
  function Stage(container) {
    this.container = container;
    var r;
    try {
      r = new T.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    } catch (e) {
      // no WebGL (a disabled GPU, a remote desktop, an old driver): the page keeps every panel and says why the stage
      // is empty (live.js) instead of stopping as a black page
      r = nullRenderer();
      this.noGL = true;
    }
    r.outputColorSpace = T.SRGBColorSpace;
    r.toneMapping = T.NoToneMapping;
    r.setClearColor(0x020306, 1);   // (the theme's backdrop once applied, below)
    r.domElement.className = 'stage-canvas';
    container.appendChild(r.domElement);
    this.renderer = r;
    this.quality = 1;
    this.scene = new T.Scene();
    this.camera = new T.PerspectiveCamera(34, 1, 0.5, 20000);
    this.camera.up.set(0, 0, 1);
    this.U = {
      uTime: { value: 0 }, uActivity: { value: 0 }, uSweep: { value: -1e4 }, uSweepW: { value: 8 },
      uFocus: { value: 0 }, uFocusR: { value: 20 }, uFade: { value: 1 }, uFogD: { value: 600 },
      uAxis: { value: new T.Vector3(1, 0, 0) }, uFocusP: { value: new T.Vector3() },
      uCenter: { value: new T.Vector3() }, uHorizon: { value: new T.Vector3(0.028, 0.040, 0.056) },
      uLift: { value: new T.Vector3(0, 0, 1) }, uSideV: { value: new T.Vector3(0, -1, 0) },
      // the theme (applyTheme): every material of every bench shares these uniform objects, so one assignment
      // re-colours them all
      uPaper: { value: 0 }, uZenith: { value: new T.Vector3() }, uFloorCol: { value: new T.Vector3() },
      uMetalRim: { value: new T.Vector3() }, uEdgeCol: { value: new T.Vector3() }, uGlassTint: { value: new T.Vector3() },
      uGlassRim: { value: new T.Vector3() }, uSensorCol: { value: new T.Vector3() }, uSensorFrame: { value: new T.Vector3() }
    };
    // theme colours a material takes as its own colour (uColor), shared the same way
    this.TH = {
      metal: { value: new T.Vector3() }, metalDark: { value: new T.Vector3() }, metalAccent: { value: new T.Vector3() },
      line: { value: new T.Vector3() }, lineFaint: { value: new T.Vector3() }, lineBarrel: { value: new T.Vector3() },
      reticle: { value: new T.Vector3() }, dust: { value: new T.Vector3() },
      // outline strengths (applyTheme): on the dark stage a face's rim is quieter than the glass between the faces
      // and the barrel's outline bounds the frosted edge band; on paper they stay as they were (paired renders
      // showed no reliable preference there)
      lineA: { value: 0.26 }, barrelA: { value: 0.2 }
    };
    this.pulses = [];   // axial parameters 0..1 (beyond: inactive)
    this.pulseU = { value: new Float32Array(MAX_PULSES).fill(-9) };
    this.model = null;
    this.models = [];   // every bench built and not yet disposed (the page keeps several ready): each takes a theme
    this.buildBackground();
    this.applyTheme(window.LiveTheme ? window.LiveTheme.get() : null);
    this.resize();
    var self = this;
    window.addEventListener('resize', function () { self.resize(); });
  }

  // the theme, in place: uniforms only (no program is compiled again; the camera, the bench on stage, the benches kept
  // ready and their state stay). th: LiveTheme.get() (its colours come from live.css, the single source)
  Stage.prototype.applyTheme = function (th) {
    if (!th || !th.stage) return;
    var st = th.stage, U = this.U, TH = this.TH;
    this.theme = th;
    function set(u, rgb) { u.value.set(rgb[0], rgb[1], rgb[2]); }
    U.uPaper.value = st.paper ? 1 : 0;
    TH.lineA.value = st.paper ? 0.5 : 0.26;
    TH.barrelA.value = st.paper ? 0.07 : 0.2;
    set(U.uZenith, st.zenith); set(U.uHorizon, st.horizon); set(U.uFloorCol, st.floor); set(U.uMetalRim, st.metalRim);
    set(U.uEdgeCol, st.edge); set(U.uGlassTint, st.glass); set(U.uGlassRim, st.glassRim); set(U.uSensorCol, st.sensor);
    set(U.uSensorFrame, st.sensorFrame);
    set(TH.metal, st.metal); set(TH.metalDark, st.metalDark); set(TH.metalAccent, st.metalAccent);
    set(TH.reticle, st.reticle); set(TH.dust, st.dust);
    // the outlines: the faint ones (and the barrels') a little cooler and dimmer than a face's rim
    var ln = st.line;
    set(TH.line, ln);
    set(TH.lineFaint, [ln[0] * 0.887, ln[1] * 0.930, ln[2]]);
    set(TH.lineBarrel, [ln[0] * 0.806, ln[1] * 0.814, ln[2] * 0.9]);
    if (this.bgU) set(this.bgU.uGlowCol, st.glow);
    this.renderer.setClearColor(hexOf(st.zenith), 1);
    var self = this;
    this.models.forEach(function (m) { m.retheme(self); });
  };
  Stage.prototype.paper = function () { return this.U.uPaper.value > 0.5; };

  Stage.prototype.setQuality = function (q) {
    this.quality = q;
    this.resize();
  };
  Stage.prototype.resize = function () {
    var w = this.container.clientWidth || window.innerWidth, h = this.container.clientHeight || window.innerHeight;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75) * this.quality);
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = w + 'px';
    this.renderer.domElement.style.height = h + 'px';
    this.camera.aspect = w / Math.max(h, 1);
    this.camera.updateProjectionMatrix();
    this.rect = null;
  };

  Stage.prototype.buildBackground = function () {
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3));
    this.bgU = merge(this.U, {
      uInvVP: { value: new T.Matrix4() },
      uSide: { value: new T.Vector3(0, -1, 0) }, uGlowCol: { value: new T.Vector3(0.4, 0.7, 0.9) }
    });
    var m = shader(this.bgU, BG_V, BG_F, { depthWrite: false, depthTest: false });
    var mesh = new T.Mesh(g, m);
    mesh.frustumCulled = false;
    mesh.renderOrder = -100;
    this.scene.add(mesh);
  };

  Stage.prototype.setModel = function (model) {
    if (this.model === model) return;
    if (this.model) this.scene.remove(this.model.group);
    this.model = model;
    if (!model) return;
    this.scene.add(model.group);
    var f = model.frame;
    this.U.uAxis.value.copy(f.axis);
    this.U.uCenter.value.copy(f.center);
    this.U.uFogD.value = f.length * 2.6;
    this.U.uFocusR.value = f.radius;
    this.U.uSweepW.value = f.length * 0.035;
    this.U.uLift.value.copy(f.lift);
    this.U.uSideV.value.copy(f.side);
    this.bgU.uSide.value.copy(f.side);
    this.camera.near = f.length * 0.004;
    this.camera.far = f.length * 60;
    this.camera.updateProjectionMatrix();
  };

  // a world point on screen: CSS px in the viewport (the page's overlay coordinates); visible when in front of the camera
  // and inside the canvas. Uses the camera as last posed (call after the frame's pose is applied, e.g. after render).
  // compile the shader programs a bench needs before it goes on stage (in parallel where the browser supports it), so
  // the first frame that shows it, e.g. the first traced result, does not stop for a compile; resolves with the model
  Stage.prototype.precompile = function (model) {
    var r = this.renderer;
    if (typeof r.compileAsync !== 'function') return Promise.resolve(model);
    try {
      return r.compileAsync(model.group, this.camera, this.scene).then(function () { return model; }, function () { return model; });
    } catch (e) { return Promise.resolve(model); }
  };

  Stage.prototype.toScreen = function (v) {
    var cam = this.camera;
    cam.updateMatrixWorld();
    var p = this._proj || (this._proj = new T.Vector3());
    p.copy(v).applyMatrix4(cam.matrixWorldInverse);
    var front = p.z < 0;
    p.applyMatrix4(cam.projectionMatrix);
    var r = this.rect || this.measure();
    var x = r.left + (p.x + 1) / 2 * r.width, y = r.top + (1 - p.y) / 2 * r.height;
    return { x: x, y: y, visible: front && x >= r.left && x <= r.left + r.width && y >= r.top && y <= r.top + r.height };
  };
  // the canvas's box in the viewport (CSS px), cached per resize and frame
  Stage.prototype.measure = function () {
    var b = this.renderer.domElement.getBoundingClientRect();
    this.rect = { left: b.left, top: b.top, width: b.width || 1, height: b.height || 1 };
    return this.rect;
  };

  Stage.prototype.addPulse = function () {
    this.pulses.push({ s: -0.03, v: 0.42 + Math.random() * 0.12 });
    if (this.pulses.length > MAX_PULSES) this.pulses.shift();
  };

  Stage.prototype.render = function (t, dt) {
    var U = this.U;
    U.uTime.value = t;
    var arr = this.pulseU.value;
    for (var i = 0; i < MAX_PULSES; i++) arr[i] = -9;
    var self = this;
    this.pulses = this.pulses.filter(function (p) { p.s += p.v * dt * (0.8 + 0.6 * U.uActivity.value); return p.s < 1.15; });
    this.pulses.forEach(function (p, k) { arr[k] = p.s; });
    var cam = this.camera;
    cam.updateMatrixWorld();
    this.bgU.uInvVP.value.multiplyMatrices(cam.matrixWorld, cam.projectionMatrixInverse);
    if (this.model) this.model.update(t, dt, cam, self);
    this.renderer.render(this.scene, cam);
    this.measure();
  };

  // ------------------------------------------------------------------------------------------------ Model
  // One scene document as a bench: built once per snapshot, disposed when evicted from the page's LRU.
  // new Model(stage, doc) builds at once; Model.build(stage, doc) builds step by step between frames (a promise)
  function Model(stage, doc, deferred) {
    this.stage = stage;
    this.doc = doc;
    this.group = new T.Group();
    this.disposables = [];
    this.outlines = [];
    this.frameCount = 0;
    this.lastCam = new T.Vector3(1e9, 0, 0);
    this.state = { schem: 0, traced: 0, head: 0, spot: 0, hint: 0, srcLevel: 0, burst: 0 };
    // the schematic light's colours (one per source, cycled): the featured stream's wavelengths, set by setLight
    this.lightCols = { value: [new T.Vector3(1, 0.86, 0.62), new T.Vector3(1, 0.86, 0.62), new T.Vector3(1, 0.86, 0.62), new T.Vector3(1, 0.86, 0.62)] };
    this.lightN = { value: 1 };
    this.lightGain = 1;
    this.lightKey = '';
    this.lightRGBs = null;
    this.focus = null;      // {point, radius} of the edit on air (the director sets it), for anchors()
    this.tints = [];        // catalogue parts' colours: [{u, rgb}] (their shade depends on the theme)
    if (stage && stage.models) stage.models.push(this);
    if (deferred) return;
    for (var i = 0; i < BUILD_STEPS.length; i++) this[BUILD_STEPS[i]]();
  }
  var BUILD_STEPS = ['computeFrame', 'buildParts', 'buildBench', 'buildSchematic', 'buildTraced', 'buildAmbient'];
  Model.build = function (stage, doc) {
    var m = new Model(stage, doc, true), i = 0;
    return new Promise(function (resolve, reject) {
      function step() {
        try {
          m[BUILD_STEPS[i++]]();
          if (BUILD_STEPS[i] === 'buildBench') m[BUILD_STEPS[i++]]();   // two small steps run together
        } catch (e) { m.dispose(); reject(e); return; }
        if (i < BUILD_STEPS.length) setTimeout(step, 0); else resolve(m);
      }
      step();
    });
  };

  Model.prototype.track = function (o) {
    if (o.geometry) this.disposables.push(o.geometry);
    if (o.material) this.disposables.push(o.material);
    return o;
  };
  // the bench's geometry and materials go. One material per shader program stays with the stage (never disposed), so
  // the program stays compiled for the next bench (disposing a program's last user deletes it, and the next bench
  // that needs it would compile it again, mid-show); every other material is disposed, so the renderer forgets it
  Model.prototype.dispose = function () {
    var self = this;
    if (this.stage && this.stage.models) this.stage.models = this.stage.models.filter(function (m) { return m !== self; });
    var keep = this.stage && (this.stage.keepers || (this.stage.keepers = new Map()));
    this.disposables.forEach(function (d) {
      if (!d || typeof d.dispose !== 'function') return;
      if (d.isMaterial && keep) {
        var key = programKey(d);
        if (!keep.has(key)) { keep.set(key, d); return; }
        if (keep.get(key) === d) return;
      }
      d.dispose();
    });
    this.disposables = [];
  };
  // what makes three.js compile a separate program for a material (a superset: a few more keepers, never fewer). A
  // theme never changes any of it (it sets uniforms only)
  function programKey(m) {
    return [m.type, m.vertexShader || '', m.fragmentShader || '', m.side, m.blending, m.premultipliedAlpha, m.transparent,
      m.depthWrite, m.depthTest, m.vertexColors, JSON.stringify(m.defines || null), m.wireframe].join('|');
  }
  // the theme on this bench's own colours (the stage's shared uniforms carry the rest): the catalogue parts, the
  // traced light, the spots and the light colours (set again on the next setLight)
  var PART_SHADE = [0.45, 0.85];   // a catalogue part's class colour, darkened on the dark stage, near whole on paper
  function tracedColor(rgb, paper) {
    // pure spectral colours stay luminous on the dark stage (each channel's floor lifted a little); either way the
    // stage's contrast is reached with the hue kept
    return themeInk(paper ? rgb : rgb.map(function (c) { return c * 0.8 + 0.16; }));
  }
  Model.prototype.retheme = function (stage) {
    var paper = stage.paper();
    this.tints.forEach(function (t) {
      var k = PART_SHADE[paper ? 1 : 0];
      t.u.value.set(t.rgb[0] * k, t.rgb[1] * k, t.rgb[2] * k);
    });
    (this.tracedGroups || []).forEach(function (g) { var c = tracedColor(g.rgb, paper); g.color.set(c[0], c[1], c[2]); });
    this.spotColors();
    this.lightKey = '';
    this.setLight(this.lightRGBs);
  };
  Model.prototype.add = function (mesh, order) {
    if (order !== undefined) mesh.renderOrder = order;
    this.track(mesh);
    this.group.add(mesh);
    return mesh;
  };

  Model.prototype.computeFrame = function () {
    var doc = this.doc;
    var cf = doc.camera_frame || {};
    var axis = v3(cf.axis || doc.main_axis || [1, 0, 0]).normalize();
    // a run's frame can lean a few degrees toward its beams; the bench stands on the design axes, so snap to the
    // nearest principal axis when the lean is small (one bench for preview and result)
    var best = [[1, 0, 0], [0, 1, 0], [0, 0, 1]].map(function (e) { return v3(e); })
      .map(function (e) { return e.multiplyScalar(e.dot(axis) < 0 ? -1 : 1); })
      .sort(function (p, q) { return q.dot(axis) - p.dot(axis); })[0];
    if (best.dot(axis) > Math.cos(12 * Math.PI / 180)) axis = best;
    var lift = v3(cf.lift || [0, 0, 1]);
    lift.addScaledVector(axis, -lift.dot(axis));
    if (lift.lengthSq() < 1e-6) lift = Math.abs(axis.z) < 0.9 ? v3([0, 0, 1]) : v3([0, 1, 0]);
    lift.normalize();
    var bestL = [[0, 0, 1], [0, 1, 0], [1, 0, 0]].map(function (e) { return v3(e); })
      .map(function (e) { return e.multiplyScalar(e.dot(lift) < 0 ? -1 : 1); })
      .sort(function (p, q) { return q.dot(lift) - p.dot(lift); })[0];
    if (bestL.dot(lift) > Math.cos(12 * Math.PI / 180) && Math.abs(bestL.dot(axis)) < 1e-6) lift = bestL;
    var side = new T.Vector3().crossVectors(axis, lift).normalize();
    var fb = doc.focus_bounds || doc.bounds;
    var center = v3(fb.min_mm).add(v3(fb.max_mm)).multiplyScalar(0.5);
    var self = this;
    this.sources = [];
    this.planes = [];
    this.optics = [];
    this.surfaces = {};
    this.members = [];
    var minLift = Infinity, minAx = Infinity, maxAx = -Infinity, maxLat = 0;
    doc.parts.forEach(function (p) {
      var bmin = v3(p.bounds.min_mm), bmax = v3(p.bounds.max_mm);
      var c = bmin.clone().add(bmax).multiplyScalar(0.5);
      var pos = p.facts && p.facts.position_mm ? v3(p.facts.position_mm) : c.clone();
      var entry = { part: p, center: c, pos: pos, min: bmin, max: bmax, size: bmax.clone().sub(bmin) };
      [bmin, bmax].forEach(function (b) {
        minLift = Math.min(minLift, b.dot(lift));
        minAx = Math.min(minAx, b.dot(axis)); maxAx = Math.max(maxAx, b.dot(axis));
      });
      var mats = {};
      p.meshes.forEach(function (m) { mats[m.material] = true; });
      if (p.class === 'SOURCE' || mats.source_emitter) self.sources.push(entry);
      else if (/PLANE|DETECTOR|SCREEN|CAMERA/.test(p.class) || mats.plane_target_absorbing) self.planes.push(entry);
      else if (mats.optic_glass) self.optics.push(entry);
      if (mats.optic_glass) {
        var lat = Math.max(Math.abs(entry.size.dot(side)), Math.abs(entry.size.dot(lift))) / 2;
        maxLat = Math.max(maxLat, lat);
      }
    });
    if (!maxLat) maxLat = Math.max(v3(fb.size_mm).length() * 0.1, 1);
    var axStart = minAx, axEnd = maxAx;
    if (this.sources.length) axStart = Math.min.apply(null, this.sources.map(function (s) { return s.pos.dot(axis); }));
    this.planes.sort(function (a, b) { return a.center.dot(axis) - b.center.dot(axis); });
    this.image = this.planes.length ? this.planes[this.planes.length - 1] : null;
    if (this.image) axEnd = this.image.center.dot(axis);
    var length = Math.max(axEnd - axStart, maxLat * 2, 1);
    // the bench centre: on the optical axis line through the focus centre, midway from the sources to the image
    var axisPoint = center.clone().addScaledVector(axis, (axStart + axEnd) / 2 - center.dot(axis));
    this.frame = {
      axis: axis, side: side, lift: lift, center: axisPoint, length: length, radius: maxLat,
      axStart: axStart, axEnd: axEnd, floor: minLift - maxLat * 1.15,
      fov: doc.camera_fov_deg || 30
    };
  };
  // a point on the optical axis at axial coordinate x (through the frame centre)
  Model.prototype.onAxis = function (x) {
    var f = this.frame;
    return f.center.clone().addScaledVector(f.axis, x - f.center.dot(f.axis));
  };
  Model.prototype.axial = function (p) { return p.dot(this.frame.axis); };
  Model.prototype.sOf = function (p) {
    var f = this.frame;
    return (p.dot(f.axis) - f.axStart) / Math.max(f.axEnd - f.axStart, 1e-6);
  };

  Model.prototype.buildBench = function () {
    var f = this.frame, U = this.stage.U, self = this;
    var a = f.axis, s = f.side, l = f.lift, R = f.radius, L = f.length;
    // optical table: a large plane under the bench, faded into the dark
    var floorC = f.center.clone().addScaledVector(l, f.floor - f.center.dot(l));
    this.floorU = merge(U, {
      uSide2: { value: s.clone() }, uLightCol: { value: new T.Vector3(1.0, 0.85, 0.6) },
      uPitch: { value: Math.max(25, Math.pow(10, Math.round(Math.log10(L / 6)))) * (L > 600 ? 1 : 1) },
      uAxStart: { value: f.axStart }, uAxEnd: { value: f.axEnd }, uBeamW: { value: R * 0.9 }, uLight: { value: 0 }
    });
    var floor = new T.Mesh(quadGeometry(floorC, a.clone().multiplyScalar(L * 14), s.clone().multiplyScalar(L * 14)),
      shader(this.floorU, WORLD_V, FLOOR_F, { side: T.DoubleSide }));
    this.add(floor, -50);
    // rail along the axis, carriers and posts under each element
    var TH = this.stage.TH;
    var metal = function (u) {
      return shader(merge(U, { uColor: u, uKey: { value: new T.Vector3(-0.35, -0.45, 0.82).normalize() } }), WORLD_V, METAL_F);
    };
    this.metalMat = metal(TH.metal);
    this.darkMat = metal(TH.metalDark);
    this.accentMat = metal(TH.metalAccent);
    this.disposables.push(this.metalMat, this.darkMat, this.accentMat);
    var railH = R * 0.22, railW = R * 0.38;
    var railTop = f.floor + R * 0.32;
    var railA = f.axStart - L * 0.12, railB = f.axEnd + L * 0.1;
    var railC = this.onAxis((railA + railB) / 2).addScaledVector(l, railTop - railH / 2 - f.center.dot(l));
    var rail = new T.Mesh(boxGeometry(railC, a, s, l, (railB - railA) / 2, railW / 2, railH / 2), this.metalMat);
    this.group.add(rail); this.disposables.push(rail.geometry);
    // points on the hardware as drawn (the rail's top face, between its grooves): what a legibility check samples
    this.benchMarks = [0.2, 0.35, 0.5, 0.65, 0.8].map(function (u) {
      return self.onAxis(railA + (railB - railA) * u).addScaledVector(l, railTop - f.center.dot(l));
    });
    // the rail's dovetail groove highlight: two thin strips
    [-1, 1].forEach(function (k) {
      var c = railC.clone().addScaledVector(s, k * railW * 0.32).addScaledVector(l, railH / 2 + 0.05);
      var strip = new T.Mesh(boxGeometry(c, a, s, l, (railB - railA) / 2, R * 0.012, R * 0.01), self.accentMat);
      self.group.add(strip); self.disposables.push(strip.geometry);
    });
    var base = railC.clone().addScaledVector(l, -railH / 2 - (railTop - railH - f.floor) / 2);
    var plinth = new T.Mesh(boxGeometry(base, a, s, l, (railB - railA) / 2 - R * 0.1, railW * 0.3, (railTop - railH - f.floor) / 2), this.darkMat);
    this.group.add(plinth); this.disposables.push(plinth.geometry);

    function post(x, topLift, radius) {
      var p0 = self.onAxis(x).addScaledVector(l, railTop - f.center.dot(l));
      var p1 = self.onAxis(x).addScaledVector(l, topLift - f.center.dot(l));
      if (p1.clone().sub(p0).dot(l) < R * 0.05) return;
      var m = cylinder(p0, p1, radius, 20);
      m.material = self.metalMat;
      self.group.add(m); self.disposables.push(m.geometry);
      var car = new T.Mesh(boxGeometry(p0.clone().addScaledVector(l, R * 0.06), a, s, l, radius * 1.6, railW * 0.62, R * 0.06), self.darkMat);
      self.group.add(car); self.disposables.push(car.geometry);
    }
    // optics: a pad under each member on a slim cradle bar, the cradle on two posts (one for a short part)
    this.optics.forEach(function (o) {
      var groups = self.membersOf(o);
      var lowest = Infinity;
      groups.forEach(function (g) { lowest = Math.min(lowest, g.center.dot(l) - g.radius); });
      var cradleTop = lowest - R * 0.07;
      groups.forEach(function (g) {
        var c = self.onAxis(g.axial);
        var top = c.dot(l) - g.radius, h = Math.max(top - cradleTop, R * 0.02);
        var pc = self.onAxis(g.axial).addScaledVector(l, (top - h / 2) - f.center.dot(l));
        var pad = new T.Mesh(boxGeometry(pc, a, s, l, Math.min(Math.max(g.halfLen * 0.6, R * 0.05), R * 0.14), R * 0.13, h / 2), self.accentMat);
        self.group.add(pad); self.disposables.push(pad.geometry);
      });
      var x0 = groups[0].axial - groups[0].halfLen, x1 = groups[groups.length - 1].axial + groups[groups.length - 1].halfLen;
      var barC = self.onAxis((x0 + x1) / 2).addScaledVector(l, cradleTop - R * 0.03 - f.center.dot(l));
      var bar = new T.Mesh(boxGeometry(barC, a, s, l, (x1 - x0) / 2, R * 0.16, R * 0.03), self.metalMat);
      self.group.add(bar); self.disposables.push(bar.geometry);
      var postTop = cradleTop - R * 0.06;
      if (x1 - x0 > R * 1.5) { post(x0 + (x1 - x0) * 0.2, postTop, R * 0.08); post(x0 + (x1 - x0) * 0.8, postTop, R * 0.08); }
      else post((x0 + x1) / 2, postTop, R * 0.08);
    });
    if (this.sources.length) {
      var lowest = this.sources.reduce(function (m, x) { return x.pos.dot(l) < m.pos.dot(l) ? x : m; });
      post(lowest.pos.dot(a) - R * 0.2, lowest.min.dot(l), R * 0.08);
    }
    // the image plane: a sensor housing
    if (this.image) {
      var im = this.image, c = im.center;
      var hu = Math.abs(im.size.dot(s)) / 2, hv = Math.abs(im.size.dot(l)) / 2;
      var depth = R * 0.18;
      var housing = new T.Mesh(boxGeometry(c.clone().addScaledVector(a, depth / 2 + R * 0.01), a, s, l, depth / 2, hu * 1.12, hv * 1.12), this.darkMat);
      this.group.add(housing); this.disposables.push(housing.geometry);
      post(c.dot(a) + depth / 2, c.dot(l) - hv * 1.12, R * 0.12);
    }
  };

  // lens members (or the whole part when it has no members) with their axial centre and radius
  Model.prototype.membersOf = function (o) {
    var out = [], self = this, a = this.frame.axis;
    var bySurf = {};
    (o.part.surfaces || []).forEach(function (s) { bySurf[s.surface_id] = s; });
    var groups = {};
    (o.part.meshes || []).forEach(function (m) {
      if (m.material !== 'optic_glass' || !m.surface) return;
      var info = self.surfaces[o.part.id + '/' + m.surface];
      if (!info) return;
      var key = (bySurf[m.surface] && bySurf[m.surface].member_id) || o.part.id;
      (groups[key] = groups[key] || []).push(info);
    });
    Object.keys(groups).forEach(function (k) {
      var g = groups[k];
      var lo = Math.min.apply(null, g.map(function (x) { return x.axial; }));
      var hi = Math.max.apply(null, g.map(function (x) { return x.axial; }));
      var r = Math.max.apply(null, g.map(function (x) { return x.radius; }));
      out.push({ id: k, part: o.part.id, axial: (lo + hi) / 2, halfLen: (hi - lo) / 2, radius: r, surfaces: g,
        center: self.onAxis((lo + hi) / 2) });
    });
    if (!out.length) {
      var lat = Math.max(Math.abs(o.size.dot(this.frame.side)), Math.abs(o.size.dot(this.frame.lift))) / 2;
      out.push({ id: o.part.id, part: o.part.id, axial: o.center.dot(a), halfLen: o.size.dot(a) / 2, radius: lat, surfaces: [], center: o.center.clone() });
    }
    out.sort(function (x, y) { return x.axial - y.axial; });
    return out;
  };

  Model.prototype.buildParts = function () {
    var self = this, U = this.stage.U, f = this.frame;
    var key = new T.Vector3().addScaledVector(f.lift, 0.8).addScaledVector(f.side, 0.45).addScaledVector(f.axis, -0.4).normalize();
    var glassU = merge(U, { uKey: { value: key }, uUp: { value: f.lift.clone() }, uBody: { value: 0.07 }, uEdge: { value: 0.0 },
      uLevel: { value: 1 } });
    var edgeU = merge(U, { uRim: { value: new T.Vector3(0.45, 0.62, 0.78) }, uKey: { value: key }, uLevel: { value: 1 } });
    var glassMat = shader(glassU, WORLD_V, GLASS_F, { transparent: true, depthWrite: false });
    var edgeMat = shader(edgeU, WORLD_V, EDGE_F, { transparent: true, depthWrite: false });
    this.disposables.push(glassMat, edgeMat);
    // face rims (where a face meets its edge) glint, quieter than the glass between them; the barrel's own outline
    // (no surface) bounds the edge band
    var TH = this.stage.TH;
    this.lineU = merge(U, { uColor: TH.line, uAlpha: TH.lineA, uGlint: { value: 1 } });
    var lineMat = shader(this.lineU, LINE_V, LINE_F, { light: true });
    this.faintLineU = merge(U, { uColor: TH.lineFaint, uAlpha: { value: 0.16 }, uGlint: { value: 1 } });
    var faintMat = shader(this.faintLineU, LINE_V, LINE_F, { light: true });
    this.barrelLineU = merge(U, { uColor: TH.lineBarrel, uAlpha: TH.barrelA, uGlint: { value: 1 } });
    var barrelMat = shader(this.barrelLineU, LINE_V, LINE_F, { light: true });
    this.disposables.push(lineMat, faintMat, barrelMat);
    this.srcU = merge(U, { uColor: { value: new T.Vector3(1.0, 0.75, 0.4) }, uLevel: { value: 0.5 } });
    var emitMat = shader(this.srcU, WORLD_V, EMIT_F);
    this.disposables.push(emitMat);

    this.doc.parts.forEach(function (p) {
      p.meshes.forEach(function (m) {
        var geo = new T.BufferGeometry();
        var pos = b64(m.positions, Float32Array);
        geo.setAttribute('position', new T.BufferAttribute(pos, 3));
        geo.setIndex(new T.BufferAttribute(b64(m.indices, Uint32Array), 1));
        if (m.normals) geo.setAttribute('normal', new T.BufferAttribute(b64(m.normals, Float32Array), 3));
        else geo.computeVertexNormals();
        var mat = null, order = 0;
        if (m.material === 'optic_glass') {
          mat = glassMat; order = 10;
          geo.computeBoundingBox();
          var bb = geo.boundingBox, c = bb.getCenter(new T.Vector3()), sz = bb.getSize(new T.Vector3());
          var rad = Math.max(Math.abs(sz.dot(f.side)), Math.abs(sz.dot(f.lift))) / 2;
          if (m.surface) self.surfaces[p.id + '/' + m.surface] = { id: m.surface, part: p.id, center: c, axial: c.dot(f.axis), radius: rad };
        } else if (m.material === 'optic_edge') { mat = edgeMat; order = 9; }
        else if (m.material === 'optic_rim' || m.material === 'aperture_outline') { geo.dispose(); return; }
        else if (m.material === 'source_emitter') { mat = emitMat; order = 1; }
        else if (/^plane_/.test(m.material)) {
          mat = self.sensorMaterial(p);
          order = 1;
        } else if (/^footprint_/.test(m.material)) { geo.dispose(); return; }
        else {
          var tint = m.rgb || [0.3, 0.3, 0.3], tk = PART_SHADE[self.stage.paper() ? 1 : 0];
          var tu = { value: color(tint.map(function (c) { return c * tk; })) };
          self.tints.push({ u: tu, rgb: tint });
          mat = shader(merge(U, { uColor: tu, uKey: { value: key } }), WORLD_V, METAL_F,
            { transparent: m.alpha < 1, depthWrite: m.alpha >= 1 });
          self.disposables.push(mat);
        }
        var mesh = new T.Mesh(geo, mat);
        mesh.renderOrder = order;
        self.disposables.push(geo);
        self.group.add(mesh);
      });
      (p.outlines || []).forEach(function (o) {
        var pts = b64(o.points, Float32Array), sides = b64(o.sides, Float32Array), feat = b64(o.feature, Uint8Array);
        var geo = new T.BufferGeometry();
        geo.setAttribute('position', new T.BufferAttribute(new Float32Array(pts.length), 3).setUsage(DYNAMIC_DRAW));
        var line = new T.LineSegments(geo, o.faint ? faintMat : o.surface ? lineMat : barrelMat);
        line.frustumCulled = false;
        line.renderOrder = 11;
        self.disposables.push(geo);
        self.group.add(line);
        self.outlines.push({ line: line, points: pts, normals: sides, feature: feat });
      });
    });
    // members per optic for the director and the change locator
    this.optics.forEach(function (o) { self.members = self.members.concat(self.membersOf(o)); });
    this.members.sort(function (x, y) { return x.axial - y.axial; });
    var surfList = Object.keys(this.surfaces).map(function (k) { return self.surfaces[k]; });
    surfList.sort(function (x, y) { return x.axial - y.axial; });
    this.surfaceList = surfList;
  };

  Model.prototype.sensorMaterial = function (p) {
    var f = this.frame, U = this.stage.U;
    var bmin = v3(p.bounds.min_mm), bmax = v3(p.bounds.max_mm), size = bmax.clone().sub(bmin);
    var spots = [], cols = [];
    for (var i = 0; i < MAX_SPOTS; i++) { spots.push(new T.Vector3()); cols.push(new T.Vector3()); }
    this.sensorU = merge(U, {
      uU: { value: f.side.clone() }, uV: { value: f.lift.clone() }, uC: { value: bmin.clone().add(bmax).multiplyScalar(0.5) },
      uHalfU: { value: Math.max(Math.abs(size.dot(f.side)) / 2, 1) }, uHalfV: { value: Math.max(Math.abs(size.dot(f.lift)) / 2, 1) },
      uSpot: { value: spots }, uSpotCol: { value: cols }, uSpotN: { value: 0 }, uSpotLevel: { value: 0 },
      uHint: { value: 0 }, uHintP: { value: bmin.clone().add(bmax).multiplyScalar(0.5) }, uHintCol: { value: new T.Vector3(1.0, 0.8, 0.55) }
    });
    var m = shader(this.sensorU, WORLD_V, SENSOR_F);
    this.disposables.push(m);
    return m;
  };

  // ---------------------------------------------------------------- schematic light (before a result exists)
  Model.prototype.buildSchematic = function () {
    var f = this.frame, self = this, U = this.stage.U;
    this.schematicLines = [];
    if (!this.sources.length || !this.surfaceList.length) { this.envelopes = null; return; }
    var a = f.axis, s = f.side, l = f.lift;
    var first = this.surfaceList[0], last = this.surfaceList[this.surfaceList.length - 1];
    var xF = first.axial, xB = last.axial;
    var xI = this.image ? this.image.center.dot(a) : f.axEnd;
    var halfPlane = this.image ? Math.min(Math.abs(this.image.size.dot(s)), Math.abs(this.image.size.dot(l))) / 2 : f.radius;
    var frontC = this.onAxis(xF);
    var geoPos = [], geoNor = [], geoS = [], geoSrc = [], idx = [];
    var RING = 36, STEPS = 46;
    this.glassS = [this.sOf(frontC), this.sOf(this.onAxis(xB))];
    this.envMarks = [];
    this.sources.forEach(function (src, si) {
      var p0 = src.pos.clone();
      var x0 = p0.dot(a);
      var lat0 = p0.clone().sub(self.onAxis(x0));          // lateral offset of the source
      var tanT = lat0.length() / Math.max(xF - x0, 1e-6);
      var dirLat = lat0.length() > 1e-6 ? lat0.clone().normalize() : new T.Vector3();
      var hImg = Math.min(tanT * (xI - xF) * 0.62, halfPlane * 0.88);
      var latI = dirLat.clone().multiplyScalar(-hImg);
      var r0 = Math.max(Math.min(src.size.dot(s), src.size.dot(l)) * 0.35, f.radius * 0.03);
      var rF = first.radius * 0.8, rB = last.radius * 0.72, rI = f.radius * 0.018;
      // stations: [x, lateral centre, radius]
      var st = [[x0, lat0, r0], [xF, new T.Vector3(), rF], [xB, latI.clone().multiplyScalar((xB - xF) / Math.max(xI - xF, 1e-6) * 0.5), rB], [xI, latI, rI]];
      function at(x) {
        for (var k = 0; k + 1 < st.length; k++) {
          if (x <= st[k + 1][0] || k + 2 === st.length) {
            var u = clamp((x - st[k][0]) / Math.max(st[k + 1][0] - st[k][0], 1e-6), 0, 1);
            var w = k === 1 ? smooth(u) : u;   // inside the glass: a smooth bend; outside: straight cones
            return { c: self.onAxis(x).add(st[k][1].clone().lerp(st[k + 1][1], w)), r: st[k][2] + (st[k + 1][2] - st[k][2]) * w };
          }
        }
      }
      var xs = [];
      for (var i = 0; i <= STEPS; i++) {
        var u = i / STEPS;
        // denser near the stations
        var x;
        if (u < 0.25) x = x0 + (xF - x0) * (u / 0.25);
        else if (u < 0.6) x = xF + (xB - xF) * ((u - 0.25) / 0.35);
        else x = xB + (xI - xB) * ((u - 0.6) / 0.4);
        xs.push(x);
      }
      var base = geoPos.length / 3;
      xs.forEach(function (x, i) {
        var q = at(x);
        var sv = self.sOf(q.c);
        for (var j = 0; j <= RING; j++) {
          var ang = j / RING * Math.PI * 2;
          var n = s.clone().multiplyScalar(Math.cos(ang)).addScaledVector(l, Math.sin(ang));
          var p = q.c.clone().addScaledVector(n, q.r);
          geoPos.push(p.x, p.y, p.z); geoNor.push(n.x, n.y, n.z); geoS.push(sv); geoSrc.push(si);
          if (i > 0 && j < RING) {
            var A = base + (i - 1) * (RING + 1) + j, B = A + 1, C = base + i * (RING + 1) + j, D = C + 1;
            idx.push(A, C, B, B, C, D);
          }
        }
      });
      // a few broad schematic rays inside each envelope
      var fan = [[0, 0]];
      for (var k = 0; k < 4; k++) fan.push([Math.cos(k * Math.PI / 2 + 0.4 + si), Math.sin(k * Math.PI / 2 + 0.4 + si)]);
      fan.forEach(function (fp, fi) {
        var pts = xs.filter(function (_, i) { return i % 2 === 0 || i === xs.length - 1; }).map(function (x) {
          var q = at(x);
          return q.c.clone().addScaledVector(s, fp[0] * q.r * 0.66).addScaledVector(l, fp[1] * q.r * 0.66);
        });
        self.schematicLines.push({ points: pts, width: fi === 0 ? f.radius * 0.05 : f.radius * 0.07, seed: Math.random(), src: si });
      });
      self.envMarks.push(latI.clone().add(self.onAxis(xI)));
    });
    this.schemNorm = 1 / Math.sqrt(Math.max(this.sources.length, 1));
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(geoPos, 3));
    g.setAttribute('normal', new T.Float32BufferAttribute(geoNor, 3));
    g.setAttribute('aS', new T.Float32BufferAttribute(geoS, 1));
    g.setAttribute('aSrc', new T.Float32BufferAttribute(geoSrc, 1));
    g.setIndex(idx);
    // (on paper the schematic light is a translucent band: its ink never covers more than uInkMax, well below the
    // traced light's full ink)
    this.envU = merge(U, { uColor: { value: new T.Vector3(1.0, 1.0, 1.0) }, uLevel: { value: 0 }, uPulse: this.stage.pulseU,
      uGlassA: { value: this.glassS[0] }, uGlassB: { value: this.glassS[1] }, uCols: this.lightCols, uNCol: this.lightN,
      uInkK: { value: 1.5 }, uInkMax: { value: 0.2 } });
    var env = new T.Mesh(g, shader(this.envU, ENV_V, ENV_F, { light: true }));
    this.add(env, 20);
    this.schemU = merge(U, { uColor: { value: new T.Vector3(1.0, 1.0, 1.0) }, uLevel: { value: 0 }, uHead: { value: 2 },
      uCore: { value: 0.22 }, uHalo: { value: 0.16 }, uPulse: this.stage.pulseU, uFlow: { value: 1 }, uWidth: { value: 1 }, uSoft: { value: 0.45 },
      uCols: this.lightCols, uNCol: this.lightN, uNest: { value: 0 }, uWhite: { value: 1 }, uInkK: { value: 1.8 }, uInkMax: { value: 0.35 }, uOcc: { value: 0 } });
    var rays = new T.Mesh(ribbonGeometry(this.schematicLines, function (p) { return self.sOf(p); }),
      shader(this.schemU, RIBBON_V, RIBBON_F, { light: true }));
    rays.frustumCulled = false;
    this.add(rays, 21);
    if (this.sensorU && this.envMarks.length) {
      var hint = new T.Vector3();
      this.envMarks.forEach(function (m) { hint.add(m); });
      this.sensorU.uHintP.value.copy(hint.multiplyScalar(1 / this.envMarks.length));
    }
  };

  // ---------------------------------------------------------------- traced light (a current result only)
  Model.prototype.buildTraced = function () {
    var self = this, U = this.stage.U, f = this.frame;
    this.tracedGroups = [];
    this.spots = [];
    var beams = this.doc.beams || [];
    if (!beams.length) return;
    var imgX = this.image ? this.image.center.dot(f.axis) : null;
    var tol = f.radius * 0.02;
    var paper = this.stage.paper();
    // beams that travel together (an achromat's F, d and C) are drawn on their own paths, one over another: each one's
    // stroke is nested in the one below it, longest wavelength widest and lowest, so every wavelength shows as a rim
    // around the next and all of them meet at their spots. Only the stroke's width differs, never a ray's position; a
    // beam alone keeps the plain stroke.
    var drawn = beams.filter(function (b) {
      return (b.runs || []).some(function (r) {
        var role = r.role || 'PRIMARY';
        return r.points && r.points.length >= 2 && (role === 'PRIMARY' || role === 'PUPIL' || role === 'DESIGN_AXIS');
      });
    });
    var nm = function (b) { return typeof b.wavelength_nm === 'number' ? b.wavelength_nm : -Infinity; };
    var order = drawn.map(function (b, i) { return { b: b, i: i }; }).sort(function (a, c) {
      return nm(c.b) - nm(a.b) || a.i - c.i;
    }).map(function (e) { return e.b; });
    var step = order.length > 1 ? Math.min(RIM, RIM_ALL / (order.length - 1)) : 0;
    beams.forEach(function (b) {
      var rank = Math.max(0, order.indexOf(b)), nest = order.length > 1 ? RIM_TOP + step * (order.length - 1 - rank) : 0;
      var layer = rank * 0.01;   // draw order among the traced beams: the widest first
      var over = rank > 0 ? 0.35 : 1;   // a beam over another keeps a faint halo, so the rims below keep their hue
      var white = order.length > 1 ? 0 : 1;
      var primary = [], pupil = [];
      var ends = [];
      (b.runs || []).forEach(function (r) {
        if (!r.points || r.points.length < 2) return;
        var role = r.role || 'PRIMARY';
        if (role !== 'PRIMARY' && role !== 'PUPIL' && role !== 'DESIGN_AXIS') return;
        var pts = r.points.map(v3);
        var line = { points: pts, width: role === 'PUPIL' ? f.radius * 0.012 : f.radius * 0.026, seed: Math.random() };
        (role === 'PUPIL' ? pupil : primary).push(line);
        var end = pts[pts.length - 1];
        if (imgX !== null && Math.abs(end.dot(f.axis) - imgX) < tol) ends.push({ p: end, primary: role !== 'PUPIL' });
      });
      var rgb = b.rgb || [1, 1, 1];
      var col = color(tracedColor(rgb, paper));
      var uP = merge(U, { uColor: { value: col }, uLevel: { value: 0 }, uHead: { value: 0 }, uCore: { value: 1.1 }, uHalo: { value: 0.32 * over },
        uPulse: self.stage.pulseU, uFlow: { value: 0.5 }, uWidth: { value: 1 }, uSoft: { value: 0.35 }, uCols: self.lightCols, uNCol: { value: 0 },
        uNest: { value: nest }, uWhite: { value: white }, uInkK: { value: 1 }, uInkMax: { value: 1 }, uOcc: { value: 0.9 } });
      var uQ = merge(U, { uColor: { value: col }, uLevel: { value: 0 }, uHead: { value: 0 }, uCore: { value: 0.7 }, uHalo: { value: 0.12 * over },
        uPulse: self.stage.pulseU, uFlow: { value: 0.5 }, uWidth: { value: 1 }, uSoft: { value: 0.5 }, uCols: self.lightCols, uNCol: { value: 0 },
        uNest: { value: nest }, uWhite: { value: white }, uInkK: { value: 1 }, uInkMax: { value: 0.9 }, uOcc: { value: 0.6 } });
      var sOf = function (p) { return self.sOf(p); };
      var meshes = [];
      if (primary.length) {
        var mp = new T.Mesh(ribbonGeometry(primary, sOf), shader(uP, RIBBON_V, RIBBON_F, { light: true }));
        mp.frustumCulled = false; self.add(mp, 23 + layer); meshes.push(mp);
      }
      if (pupil.length) {
        var mq = new T.Mesh(ribbonGeometry(pupil, sOf), shader(uQ, RIBBON_V, RIBBON_F, { light: true }));
        mq.frustumCulled = false; self.add(mq, 22 + layer); meshes.push(mq);
      }
      self.tracedGroups.push({ beam: b, uP: uP, uQ: uQ, color: col, rgb: rgb, nest: nest, meshes: meshes });
      if (ends.length) {
        var pr = ends.filter(function (e) { return e.primary; });
        var c = new T.Vector3();
        (pr.length ? pr : ends).forEach(function (e) { c.add(e.p); });
        c.multiplyScalar(1 / (pr.length || ends.length));
        self.spots.push({ beam: b.id, source: b.facts && b.facts.source_element_id, center: c, color: col, rgb: rgb,
          points: ends.map(function (e) { return e.p; }), wavelength: b.wavelength_nm });
      }
    });
    this.spotColors();
    if (this.sensorU) {
      var su = this.sensorU;
      this.spots.slice(0, MAX_SPOTS).forEach(function (sp, i) { su.uSpot.value[i].copy(sp.center); });
      su.uSpotN.value = Math.min(this.spots.length, MAX_SPOTS);
    }
    // reticles and star glows at the spots
    if (this.spots.length) {
      var n = this.spots.length;
      this.spotU = merge(U, { uColor: { value: this.spots[0].color.clone() }, uLevel: { value: 0 }, uSize: { value: f.radius * 0.08 },
        uSpread: { value: 1 }, uMode: { value: 2 }, uBox: { value: new T.Vector3() }, uInkK: { value: 0.8 }, uInkMax: { value: 0.85 } });
      var gl = billboardGeometry(n, function (i) { var c = self.spots[i].center.clone().addScaledVector(f.axis, -0.2); return [c.x, c.y, c.z]; });
      var glow = new T.Mesh(gl, shader(this.spotU, BILL_V, BILL_F, { light: true }));
      glow.frustumCulled = false; this.add(glow, 30);
      this.retU = merge(U, { uColor: this.stage.TH.reticle, uLevel: { value: 0 }, uSize: { value: f.radius * 0.11 },
        uSpread: { value: 1 }, uMode: { value: 4 }, uBox: { value: new T.Vector3() }, uInkK: { value: 1 }, uInkMax: { value: 0.9 } });
      var rg = billboardGeometry(n, function (i) { var c = self.spots[i].center.clone().addScaledVector(f.axis, -0.3); return [c.x, c.y, c.z]; });
      var ret = new T.Mesh(rg, shader(this.retU, BILL_V, BILL_F, { light: true }));
      ret.frustumCulled = false; this.add(ret, 31);
    }
  };
  Model.prototype.hasTraced = function () { return this.tracedGroups.length > 0; };
  // the spots' colours on the image plane and in their glow: their beam's colour as the theme draws it
  Model.prototype.spotColors = function () {
    var su = this.sensorU;
    if (su) (this.spots || []).slice(0, MAX_SPOTS).forEach(function (sp, i) { su.uSpotCol.value[i].copy(sp.color); });
    if (this.spotU && this.spots.length) this.spotU.uColor.value.copy(this.spots[0].color);
  };

  // the featured stream's light colours: display colours of its wavelengths ([[r, g, b]...], the Engine's beam mapping)
  // or none (a neutral warm white). Schematic light is a softer, less saturated version on the dark stage, levelled for
  // brightness; on paper it is the wavelength's own ink (drawn translucent: see buildSchematic).
  var NEUTRAL = [1.0, 0.86, 0.62];
  function softLight(rgb) { return rgb.map(function (c) { return c * 0.74 + 0.26; }); }
  function lum(c) { return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; }
  Model.prototype.setLight = function (rgbs) {
    var key = JSON.stringify(rgbs || null);
    if (key === this.lightKey) return;
    this.lightKey = key;
    this.lightRGBs = rgbs || null;
    var paper = this.stage.paper();
    var raw = rgbs && rgbs.length ? rgbs.slice(0, 4) : [NEUTRAL];
    var soft = raw.map(paper ? themeInk : softLight);
    var self = this;
    soft.forEach(function (c, i) { self.lightCols.value[i].set(c[0], c[1], c[2]); });
    this.lightN.value = soft.length;
    var mean = [0, 0, 0];
    soft.forEach(function (c) { mean[0] += c[0] / soft.length; mean[1] += c[1] / soft.length; mean[2] += c[2] / soft.length; });
    this.lightGain = paper ? 1 : clamp(0.85 / Math.max(lum(mean), 0.05), 0.85, 1.7);
    var hot = new T.Vector3(mean[0], mean[1], mean[2]);
    if (this.srcU) this.srcU.uColor.value.copy(hot);
    if (this.srcGlowU) this.srcGlowU.uColor.value.copy(hot);
    if (this.floorU) this.floorU.uLightCol.value.copy(hot);
    if (this.sensorU) this.sensorU.uHintCol.value.copy(hot);
    if (this.cometU) {
      if (paper) this.cometU.uColor.value.copy(hot);
      else this.cometU.uColor.value.set(mean[0] * 0.6 + 0.4, mean[1] * 0.6 + 0.4, mean[2] * 0.6 + 0.4);
    }
  };

  // ---------------------------------------------------------------- ambient: dust, source glows, comets
  Model.prototype.buildAmbient = function () {
    var f = this.frame, U = this.stage.U, self = this;
    var L = f.length, R = f.radius;
    var box = new T.Vector3(L * 0.75, R * 2.4, R * 1.6);
    var N = 520;
    var dust = billboardGeometry(N, function () {
      var p = f.center.clone().addScaledVector(f.axis, (Math.random() - 0.5) * 2 * box.x)
        .addScaledVector(f.side, (Math.random() - 0.5) * 2 * box.y).addScaledVector(f.lift, (Math.random() - 0.4) * 2 * box.z);
      return [p.x, p.y, p.z];
    });
    this.dustU = merge(U, { uColor: this.stage.TH.dust, uLevel: { value: 0.28 }, uSize: { value: R * 0.018 },
      uSpread: { value: 1 }, uMode: { value: 1 }, uBox: { value: box }, uInkK: { value: 1.5 }, uInkMax: { value: 0.35 } });
    var dm = new T.Mesh(dust, shader(this.dustU, BILL_V, BILL_F, { light: true }));
    dm.frustumCulled = false;
    this.add(dm, 40);
    // source glows
    if (this.sources.length) {
      this.srcGlowU = merge(U, { uColor: { value: new T.Vector3(1.0, 0.8, 0.55) }, uLevel: { value: 0.6 }, uSize: { value: R * 0.22 },
        uSpread: { value: 1 }, uMode: { value: 2 }, uBox: { value: new T.Vector3() }, uInkK: { value: 0.8 }, uInkMax: { value: 0.45 } });
      var sg = billboardGeometry(this.sources.length, function (i) {
        var p = self.sources[i].pos.clone().addScaledVector(f.axis, R * 0.02); return [p.x, p.y, p.z];
      });
      var sm = new T.Mesh(sg, shader(this.srcGlowU, BILL_V, BILL_F, { light: true }));
      sm.frustumCulled = false; this.add(sm, 41);
    }
    // comets: CPU-driven sparks that run along the light (schematic or traced paths)
    this.cometN = 48;
    this.comets = [];
    this.cometGeo = billboardGeometry(this.cometN, function () { return [0, 0, -1e6]; });
    this.cometU = merge(U, { uColor: { value: new T.Vector3(1.0, 0.9, 0.7) }, uLevel: { value: 0.9 }, uSize: { value: R * 0.03 },
      uSpread: { value: 5 }, uMode: { value: 3 }, uBox: { value: new T.Vector3() }, uInkK: { value: 0.9 }, uInkMax: { value: 0.7 } });
    var cm = new T.Mesh(this.cometGeo, shader(this.cometU, BILL_V, BILL_F, { light: true }));
    cm.frustumCulled = false;
    this.add(cm, 42);
  };

  // spawn sparks along the current light paths (count: how many)
  Model.prototype.spawnComets = function (count) {
    var paths = this.state.traced > 0.5 && this.tracedPaths ? this.tracedPaths : this.schematicLines;
    if (!paths || !paths.length) return;
    for (var i = 0; i < count; i++) {
      if (this.comets.length >= this.cometN) this.comets.shift();
      var p = paths[Math.floor(Math.random() * paths.length)];
      this.comets.push({ path: p.points, u: 0, v: 0.25 + Math.random() * 0.25, delay: Math.random() * 0.4 });
    }
  };
  function pathPoint(pts, u, out, dir) {
    var n = pts.length - 1;
    var x = clamp(u, 0, 1) * n, i = Math.min(Math.floor(x), n - 1), t = x - i;
    out.copy(pts[i]).lerp(pts[i + 1], t);
    dir.copy(pts[i + 1]).sub(pts[i]);
  }

  // per-frame update: outlines' silhouettes, light levels, comets
  Model.prototype.update = function (t, dt, cam, stage) {
    this.frameCount++;
    var moved = cam.position.distanceToSquared(this.lastCam) > Math.pow(this.frame.length * 0.0005, 2);
    if (moved && (this.frameCount % 2 === 0 || this.outlines.length < 6)) { this.updateOutlines(cam); this.lastCam.copy(cam.position); }
    var st = this.state;
    if (this.envU) {
      this.envU.uLevel.value = st.schem * 0.30 * this.schemNorm * this.lightGain;
      this.schemU.uLevel.value = st.schem * 0.45 * this.schemNorm * this.lightGain;
    }
    var self = this;
    this.tracedGroups.forEach(function (g) {
      g.uP.uLevel.value = st.traced; g.uQ.uLevel.value = st.traced * 0.85;
      g.uP.uHead.value = st.head; g.uQ.uHead.value = st.head - 0.01;
    });
    if (this.sensorU) {
      this.sensorU.uSpotLevel.value = st.spot;
      this.sensorU.uHint.value = st.hint;
    }
    if (this.spotU) {
      this.spotU.uLevel.value = st.spot * (1.2 + 2.5 * st.burst);
      this.spotU.uSize.value = this.frame.radius * (0.08 + 0.22 * st.burst);
      this.retU.uLevel.value = st.spot * 0.8;
    }
    if (this.srcU) this.srcU.uLevel.value = st.srcLevel;
    if (this.srcGlowU) this.srcGlowU.uLevel.value = 0.25 + 0.6 * st.srcLevel;
    if (this.floorU) this.floorU.uLight.value = Math.max(st.schem * 0.6, st.traced);
    // comets
    var g = this.cometGeo, tmp = new T.Vector3(), dir = new T.Vector3(), far = new T.Vector3(0, 0, -1e6);
    for (var i = 0; i < this.cometN; i++) {
      var c = this.comets[i];
      if (!c) { setBillboard(g, i, far); continue; }
      if (c.delay > 0) { c.delay -= dt; setBillboard(g, i, far); continue; }
      c.u += dt * c.v * (0.7 + 0.6 * stage.U.uActivity.value);
      if (c.u >= 1) { setBillboard(g, i, far); continue; }
      pathPoint(c.path, c.u, tmp, dir);
      setBillboard(g, i, tmp, dir);
    }
    this.comets = this.comets.filter(function (c) { return c.u < 1; });
    g.attributes.position.needsUpdate = true;
    g.attributes.aStretch.needsUpdate = true;
    if (this.tracedGroups.length && !this.tracedPaths) {
      this.tracedPaths = [];
      this.doc.beams.forEach(function (b) {
        (b.runs || []).forEach(function (r) { if (r.role === 'PRIMARY' && r.points.length > 1) self.tracedPaths.push({ points: r.points.map(v3) }); });
      });
    }
  };

  Model.prototype.updateOutlines = function (cam) {
    var eye = cam.position;
    this.outlines.forEach(function (o) {
      var attribute = o.line.geometry.attributes.position, out = attribute.array, count = 0, p = o.points, n = o.normals;
      for (var k = 0; k < o.feature.length; k++) {
        var i = k * 6, keep = o.feature[k] === 1;
        if (!keep) {
          var vx = eye.x - p[i], vy = eye.y - p[i + 1], vz = eye.z - p[i + 2];
          var a = n[i] * vx + n[i + 1] * vy + n[i + 2] * vz, b = n[i + 3] * vx + n[i + 4] * vy + n[i + 5] * vz;
          keep = (a < 0) !== (b < 0);
        }
        if (keep) {
          for (var j = 0; j < 6; j++) out[count + j] = p[i + j];
          count += 6;
        }
      }
      o.line.geometry.setDrawRange(0, count / 3);
      // upload only the kept segments (a large design has ~150k candidate edges, a few thousand drawn)
      if (count > 0) {
        if (attribute.addUpdateRange) attribute.addUpdateRange(0, count);
        attribute.needsUpdate = true;
      }
    });
  };

  // where a change lands: targets are ids from the stream's edit record (instance, observation, model, member ids);
  // a set_optical_model_value path /surfaces/N/ narrows a member to its Nth surface.
  Model.prototype.locate = function (targets, ops) {
    var self = this, pts = [], surfaces = [];
    (targets || []).forEach(function (id) {
      var hit = false;
      self.doc.parts.forEach(function (p) {
        var model = p.facts && p.facts.optical_model_id;
        if (p.id === id || model === id) {
          pts.push(v3(p.bounds.min_mm).add(v3(p.bounds.max_mm)).multiplyScalar(0.5));
          hit = true;
          return;
        }
        var prefixes = [p.id + '-'].concat(model ? [model + '-'] : []);
        prefixes.forEach(function (pre) {
          if (hit || id.indexOf(pre) !== 0) return;
          var member = id.slice(pre.length);
          var mem = self.members.filter(function (m) { return m.part === p.id && m.id === member; })[0];
          if (!mem) return;
          hit = true;
          var idx = null;
          (ops || []).forEach(function (op) {
            if (op && op.model_id === id && typeof op.path === 'string') {
              var mm = /^\/surfaces\/(\d+)\//.exec(op.path);
              if (mm) idx = parseInt(mm[1], 10);
            }
          });
          var memSurf = (p.surfaces || []).filter(function (s) { return s.member_id === member; });
          if (idx !== null && memSurf[idx] && self.surfaces[p.id + '/' + memSurf[idx].surface_id]) {
            var si = self.surfaces[p.id + '/' + memSurf[idx].surface_id];
            pts.push(si.center.clone()); surfaces.push(si);
          } else pts.push(mem.center.clone());
        });
      });
    });
    if (!pts.length) return null;
    var c = new T.Vector3();
    pts.forEach(function (p) { c.add(p); });
    c.multiplyScalar(1 / pts.length);
    var r = this.frame.radius * 0.9;
    pts.forEach(function (p) { r = Math.max(r, p.distanceTo(c) + self.frame.radius * 0.4); });
    return { point: c, radius: r, surfaces: surfaces, count: pts.length };
  };

  // a surface's or part's numbers for action tags (radius, axial position)
  Model.prototype.describe = function (modelId, index) {
    var out = null, self = this;
    this.doc.parts.forEach(function (p) {
      var model = p.facts && p.facts.optical_model_id;
      [p.id + '-'].concat(model ? [model + '-'] : []).forEach(function (pre) {
        if (out || modelId.indexOf(pre) !== 0) return;
        var member = modelId.slice(pre.length);
        var memSurf = (p.surfaces || []).filter(function (s) { return s.member_id === member; });
        if (memSurf[index]) out = { surface: memSurf[index].surface_id, radius_mm: memSurf[index].radius_mm };
      });
    });
    return out;
  };
  // screen anchors for the page's flows: lens centre, image-plane centre (the spot centroid once traced), first source,
  // the edited element of the attempt on air (set by the director's onAttempt) or null. World-space Vector3s (copies).
  Model.prototype.anchors = function () {
    var f = this.frame, ms = this.members;
    var lens = ms.length ? this.onAxis((ms[0].axial + ms[ms.length - 1].axial) / 2) : f.center.clone();
    var image;
    if (this.spots && this.spots.length && this.hasTraced()) {
      image = new T.Vector3();
      this.spots.forEach(function (s) { image.add(s.center); });
      image.multiplyScalar(1 / this.spots.length);
    } else image = this.image ? this.image.center.clone() : this.onAxis(f.axEnd);
    var source = this.sources.length ? this.sources[0].pos.clone() : this.onAxis(f.axStart);
    return { lens: lens, image: image, source: source, focus: this.focus ? this.focus.point.clone() : null };
  };
  // points that bound the whole bench as drawn (every part's box, the rail ends at table height): the HOME fit
  Model.prototype.extentPoints = function () {
    if (this._extent) return this._extent;
    var f = this.frame, out = [];
    this.doc.parts.forEach(function (p) {
      var a = p.bounds.min_mm, b = p.bounds.max_mm;
      for (var i = 0; i < 8; i++) out.push(new T.Vector3(i & 1 ? b[0] : a[0], i & 2 ? b[1] : a[1], i & 4 ? b[2] : a[2]));
    });
    var R = f.radius, floorAt = f.floor - f.center.dot(f.lift);
    [f.axStart - f.length * 0.12, f.axEnd + f.length * 0.1].forEach(function (x) {
      [-1, 1].forEach(function (k) {
        out.push(this.onAxis(x).addScaledVector(f.lift, floorAt + R * 0.3).addScaledVector(f.side, k * R * 0.2));
      }, this);
    }, this);
    this._extent = out;
    return out;
  };
  Model.prototype.partPosition = function (id) {
    var p = this.doc.parts.filter(function (x) { return x.id === id; })[0];
    return p && p.facts && p.facts.position_mm ? p.facts.position_mm : null;
  };

  window.LiveScene = { Stage: Stage, Model: Model, prepare: prepare, MAX_PULSES: MAX_PULSES };
})();
