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
    'uniform float uTime, uActivity, uSweep, uSweepW, uFocus, uFocusR, uFade, uFogD, uPaper, uPlacement;',
    'uniform vec3 uTable, uStudio;',
    'uniform vec3 uAxis, uFocusP, uCenter, uHorizon, uZenith, uLift, uSideV;',
    'uniform vec3 uFloorCol, uMetalRim, uEdgeCol, uGlassTint, uGlassRim, uSensorCol, uSensorFrame;',
    'float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }',
    'float tableLevel(vec3 w) {',
    '  vec3 d = (w - uCenter) / max(0.001, uFogD);',
    '  return mix(1.0, smoothstep(0.08, 0.92, exp(-dot(d, d))), uTable.x);',
    '}',
    // Only the table and its contact shadows can blend into the backdrop.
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

  // The hole radius and its chamfer live in table coordinates. Filter both before
  // they fall below a pixel, so orbiting the stage does not flash a grid of dots.
  var FLOOR_F = [COMMON,
    'uniform vec3 uLightCol; uniform float uPitch, uRasterScale, uAxStart, uAxEnd, uBeamW, uLight, uStraight;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  vec2 xy = vec2(dot(vW - uCenter, uAxis), dot(vW - uCenter, uSideV));',
    '  vec2 g = xy / uPitch, cell = fract(g + 0.5) - 0.5;',
    '  float r = length(cell), fw = max(0.48 * fwidth(r), 0.0001);',
    // Resolve a dark bore before it falls below one pixel in a small pane.
    // This changes coverage of the table only. Apertures on the bench stay exact.
    '  float pitch = length(fwidth(g));',
    '  float small = smoothstep(0.012, 0.044, pitch) * (1.0 - uPaper);',
    // Adaptive rendering samples a smaller buffer on a busy machine. Resolve
    // the grid at its displayed pitch, but filter each edge in raster pixels.
    '  float scale = clamp(uRasterScale, 0.55, 1.0);',
    '  float vis = 1.0 - smoothstep(mix(0.068, 0.098, small), mix(0.156, 0.165, small), pitch * scale);',
    '  float bore = mix(0.066, 0.102, small) + 0.038 * (1.0 - scale);',
    '  float hole = 1.0 - smoothstep(bore - fw, bore + fw, r);',
    '  float edge = 1.0 - smoothstep(bore + 0.021 - fw, bore + 0.021 + fw, r);',
    '  float lip = clamp(dot(cell, vec2(0.57, -0.82)) * 12.0, -1.0, 1.0);',
    '  float graze = 1.0 - abs(dot(e, uLift));',
    '  vec2 st = xy / max(uFogD * 0.34, 0.001);',
    // A broad, cool softbox falls across the length of the table. The dark stage
    // has a graphite finish. The paper stage grades into the horizon without grey corners.
    '  vec2 b = st - vec2(-0.35, -0.16);',
    '  float pool = exp(-dot(b, b * vec2(1.6, 3.8)));',
    '  vec3 col = uFloorCol + mix(vec3(0.025, 0.030, 0.036), vec3(0.025, 0.022, 0.016), uPaper) * pool;',
    '  col += vec3(0.009, 0.011, 0.014) * graze * graze * (1.0 - uPaper);',
    '  col += (hash(gl_FragCoord.xy) - 0.5) * 0.007;',
    '  col += vis * uTable.y * mix(1.0, 1.100, small) * ((edge - hole) * (0.057 * lip - 0.031 * uPaper) - hole * mix(0.062, 0.114, uPaper));',
    // A faint indirect reflection only where the source and receiver share a line.
    '  float x = dot(vW, uAxis);',
    '  float along = smoothstep(uAxStart - uBeamW, uAxStart + uBeamW, x) * (1.0 - smoothstep(uAxEnd, uAxEnd + uBeamW, x));',
    '  float glint = exp(-xy.y * xy.y / (uBeamW * uBeamW * 1.8)) * along * uStraight;',
    '  col = put(col, uLightCol, glint * (0.015 + 0.015 * uActivity) * uLight * uStudio.z);',
    '  vec3 farCol = mix(bgCol(-e), uZenith, uPaper * smoothstep(0.0, 0.18, abs(dot(e, uLift))));',
    '  gl_FragColor = vec4(faded(mix(farCol, col, tableLevel(vW))), 1.0);',
    '}'].join('\n');

  // Contact patches for the feet and wider penumbras under the glass share a
  // single mesh. Local distances in blur widths keep the ends of long shadows soft.
  var CONTACT_V = [
    'attribute vec3 patchSize; varying vec3 vW, vPatch; varying vec2 vLocal;',
    'void main() {',
    '  vW = position; vPatch = patchSize; vLocal = uv;',
    '  gl_Position = projectionMatrix * viewMatrix * vec4(position, 1.0);',
    '}'].join('\n');
  var CONTACT_F = [COMMON,
    'varying vec3 vW, vPatch; varying vec2 vLocal;',
    'void main() {',
    '  vec2 d = max(abs(vLocal) - vPatch.xy, vec2(0.0));',
    '  float a = max(0.0, exp(-3.8 * dot(d, d)) - 0.023);',
    '  a *= uTable.z * tableLevel(vW) * uFade * abs(vPatch.z) * mix(1.0, 0.56, uPaper);',
    '  if (vPatch.z < 0.0) a *= uPlacement;',
    '  gl_FragColor = vec4(mix(vec3(0.006,0.010,0.017),vec3(0.10,0.17,0.26),uPaper), a);',
    '}'].join('\n');

  // Environment reflection in the bench frame, shared by the stainless shafts,
  // anodised carriers and emitter barrels. No cubemap or extra rendering pass.
  var METAL_FINISH = [
    'vec3 metalFinish(vec3 base, vec3 n, vec3 e, vec3 w, vec3 key) {',
    '  if (dot(n, e) < 0.0) n = -n;',
    '  vec3 r = reflect(-e, n);',
    '  vec3 p = vec3(dot(r, uAxis), dot(r, uSideV), dot(r, uLift));',
    '  float up = max(0.0, dot(n, uLift));',
    '  float facing = clamp(dot(n, e), 0.0, 1.0);',
    '  float fres = pow(1.0 - facing, 3.0);',
    '  float soft = smoothstep(-0.55, 0.80, dot(n, key));',
    '  float sky = smoothstep(-0.25, 0.8, p.z);',
    '  vec3 col = base * (0.40 + 0.24 * soft + 0.23 * sky + 0.17 * up + 0.13 * facing);',
    // Long, diffused strip lights keep small turned parts legible at low resolution.
    '  float strip = 1.0 - smoothstep(0.06, 0.46, abs(p.x + 0.55 * p.y + 0.20 * p.z + 0.12));',
    '  float back = 1.0 - smoothstep(0.01, 0.15, abs(p.y - 0.22 * p.z + 0.32));',
    '  float glint = pow(max(0.0, dot(r, key)), 14.0);',
    '  float shine = (0.54 * strip + 0.26 * back + 0.44 * glint) * (1.0 - 0.80 * up);',
    '  col += (0.14 + 0.89 * base) * vec3(0.84, 0.93, 1.0) * shine;',
    '  col += uMetalRim * (0.48 * fres + 0.20 * back);',
    // Directional fine grain is only resolved in a close inspection.
    '  vec2 t = vec2(dot(w, uAxis) + 0.57 * dot(w, uSideV), dot(w, uLift));',
    '  t = mix(t * vec2(0.7, 11.0), vec2(t.x * 0.4, dot(w, uSideV) * 10.0), up);',
    '  col += (hash(floor(t)) - 0.5) * (1.0 - smoothstep(0.7, 4.0, length(fwidth(t)))) * 0.025;',
    '  return col;',
    '}'].join('\n');

  var METAL_F = [COMMON, METAL_FINISH,
    'uniform vec3 uColor, uKey;',
    '#ifdef RAIL_SCALE',
    'uniform vec3 uRail;',
    '#endif',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  vec3 col = metalFinish(uColor, normalize(vN), e, vW, uKey);',
    // Only the upper land carries an etched metric scale. Suppress ticks once
    // their pitch is too small to resolve, keeping distant views stable.
    '#ifdef RAIL_SCALE',
    '  float mm = dot(vW, uAxis) - uRail.x, fw = max(fwidth(mm), 0.0001);',
    '  float y = dot(vW - uCenter, uSideV) / uRail.z;',
    '  float tick = abs(fract(mm + 0.5) - 0.5);',
    '  float major = 1.0 - step(0.5, mod(floor(mm + 0.5), 5.0));',
    '  float ink = 1.0 - smoothstep(0.090 - 0.55 * fw, 0.090 + 0.55 * fw, tick);',
    '  ink *= smoothstep(0.53 - 0.38 * major, 0.62 - 0.38 * major, y) * (1.0 - smoothstep(0.20, 0.55, fw));',
    '  if (abs(dot(vW, uLift) - uRail.y) < uRail.z * 0.001) {',
    '    col *= 0.95 + 0.035 * y - 0.52 * ink;',
    '  }',
    '#endif',
    '  gl_FragColor = vec4(faded(col), uPlacement);',
    '}'].join('\n');

  // The studio is analytic. A reflected direction plus the surface point in units of
  // the optic's radius places its light cards at a finite distance. The cards have
  // a gradient even in a flat mirror and bend with the actual normals of a lens.
  var OPTIC = [COMMON,
    'float opticSweep(vec3 p) {',
    '  float sd = dot(p, uAxis) + dot(p - uCenter, normalize(uLift - uSideV)) * 1.1;',
    '  float t = (sd - uSweep) / (uSweepW * 0.55);',
    '  return exp(-t * t) * (0.55 + 0.45 * uActivity);',
    '}',
    'float opticFocus(vec3 p) {',
    '  vec3 d = p - uFocusP;',
    '  return uFocus * exp(-dot(d, d) / (uFocusR * uFocusR));',
    '}',
    'float lobe(float t) { return exp(-t * t); }'].join('\n');

  var GLASS_F = [OPTIC,
    'uniform vec3 uFaceC, uCoat;',
    'uniform float uInvR, uMirror, uReflect, uTint, uDepth, uLevel, uPrism;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 n = normalize(vN), e = normalize(cameraPosition - vW);',
    '  float nv = min(1.0, abs(dot(n, e)));',
    '  vec3 q = (vW - uFaceC) * uInvR;',
    '  vec3 r = reflect(-e, n);',
    '  float y = dot(r, uLift), x = dot(r, uSideV), z = dot(r, uAxis);',
    '  float v = dot(q, uLift);',
    '  float u = mix(dot(q, uSideV), dot(q, cross(n, uLift)), max(uPrism, max(uMirror, uTint)));',
    '  float h = y - x * 0.24 + z * 0.15 + v * 0.58 + u * 0.40;',
    '  h = mix(h, 0.48 * h + v * 0.69 + u * 0.47, max(uPrism, uTint));',
    '  float sky = smoothstep(-0.77, 0.65, h);',
    '  float key = lobe((h - 0.28) * 5.5) * (0.61 + 0.39 * smoothstep(-0.7, 0.68, z - u));',
    '  float strip = lobe((h - 0.415) * 27.0);',
    '  float fill = lobe((y + x * 0.17 - z * 0.34 + v * 0.62 + u * 0.48 + 0.52) * 10.5);',
    '  float side = lobe((x - 0.18 * z + 0.55 * u - 0.84) * 12.0) * smoothstep(-0.38, 0.42, y);',
    '  float soft = (1.0 - nv) * (1.0 - nv);',
    '  float fres = soft * soft * (1.0 - nv);',
    '  float sweep = opticSweep(vW), focus = opticFocus(vW);',
    '  float light = clamp(key * 0.94 + strip * 0.41 + fill * 0.45 + side * 0.42, 0.0, 1.0);',
    '  vec3 white = vec3(0.96, 0.99, 1.0);',
    '  vec3 warm = vec3(1.0, 0.72, 0.36);',
    // A mirror returns the studio instead of the scene behind the substrate.
    '  if (uMirror > 0.5) {',
    '    vec3 offset = (uFaceC - uCenter) / max(uFogD, 0.001);',
    '    float t = v * 0.84 + u * 0.36 + h * 0.46 + dot(offset, uAxis + uSideV * 0.35);',
    '    vec3 silver = mix(vec3(0.11, 0.22, 0.33), vec3(0.53, 0.70, 0.79), smoothstep(-1.0, 0.5, t));',
    '    silver = mix(silver, vec3(0.09, 0.17, 0.23), 0.68 * lobe((t + 0.03) * 4.2));',
    '    float card = lobe((t - 0.32) * 4.2) + lobe((t + 0.53) * 6.5) * 0.61;',
    '    silver = mix(silver, white, clamp(uStudio.y * card * 0.65 + 0.15 * sweep + fres * 0.42, 0.0, 0.82));',
    '    gl_FragColor = vec4(faded(mix(silver, warm, focus * 0.55)), 1.0);',
    '    return;',
    '  }',
    // Dielectric front and back interfaces. Keep reflected and transmitted light
    // bounded under repeated alpha compositing, also for a deep stack of lenses.
    '  vec3 film = mix(vec3(0.37, 0.88, 0.78), vec3(0.64, 0.51, 0.94), smoothstep(0.05, 0.76, soft));',
    '  float nearEdge = smoothstep(0.74, 1.0, length(q));',
    '  vec3 body = mix(uGlassTint, uGlassRim, 0.04 + 0.24 * soft + 0.26 * fres);',
    '  body *= (0.44 + 0.78 * sky) * (1.0 - 0.43 * nearEdge);',
    '  body = mix(body, uCoat * (0.34 + 0.67 * sky + 0.12 * uPaper), uTint);',
    '  float front = smoothstep(-0.12, 0.12, dot(n, e));',
    '  float spec = uStudio.x * light * uReflect * (0.61 + 0.31 * front + 0.05 * soft) + 0.23 * sweep;',
    '  vec3 col = mix(body, mix(white, film, 0.28), clamp(spec + fres * 0.35, 0.0, 0.94));',
    '  float rim = smoothstep(0.983, 1.0, length(q));',
    '  col = mix(col, white, rim * (0.20 + 0.38 * sky) * (1.0 - uPrism));',
    '  col = mix(col, warm, focus * (0.32 + 0.45 * soft));',
    '  float a = 0.14 + 0.13 * uDepth + 0.22 * soft + 0.24 * fres + 0.41 * uTint + 0.20 * nearEdge;',
    '  a += spec * 0.57 + focus * 0.22 + 0.24 * rim;',
    '  gl_FragColor = vec4(faded(col), min(a, 0.94) * uLevel);',
    '}'].join('\n');

  // Ground walls and the annuli outside the clear apertures. The far wall
  // contributes less through the body. A mirror backing is opaque.
  var EDGE_F = [OPTIC,
    'uniform vec3 uKey;',
    'uniform vec3 uWallN; uniform float uBacking, uBand, uMid, uSpan, uPlate;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 n = normalize(vN), e = normalize(cameraPosition - vW);',
    '  float face = dot(n, e), nv = min(1.0, abs(face));',
    '  float fres = pow(1.0 - nv, 3.0);',
    '  float sky = 0.5 + 0.5 * dot(n, uLift);',
    '  float lit = smoothstep(-0.6, 0.95, dot(n, uKey));',
    '  vec3 r = reflect(-e, n);',
    '  float h = dot(r, uLift) - dot(r, uSideV) * 0.21;',
    '  float spec = 0.68 * lobe((h - 0.51) * 5.5) + 0.24 * lobe((h + 0.72) * 7.5);',
    '  float sweep = opticSweep(vW), focus = opticFocus(vW);',
    '  float grain = hash(gl_FragCoord.xy) - 0.5;',
    '  vec3 low = mix(uEdgeCol, uGlassRim, mix(0.06, 0.81, uPaper));',
    '  vec3 high = mix(uEdgeCol, uGlassRim, mix(0.42, 0.07, uPaper));',
    '  vec3 frost = mix(low, high, 0.63 * lit + 0.37 * sky);',
    '  frost *= 1.0 - uBacking * 0.35;',
    '  vec3 col = mix(frost, vec3(0.81, 0.95, 1.0), spec * (0.58 + 0.14 * uBacking) + 0.26 * fres);',
    '  col += grain * 0.027 + 0.11 * sweep;',
    '  col = mix(col, vec3(1.0, 0.74, 0.39), focus * 0.48);',
    '  float a = mix(0.27, 0.72, smoothstep(-0.15, 0.15, face)) + 0.15 * fres;',
    // A filter's substrate combines the wall and a clear rear plate in one mesh.
    '  float rear = smoothstep(0.90, 0.99, abs(dot(n, uWallN)));',
    '  a *= 1.0 - 0.84 * uPlate * rear;',
    // A narrow satin bevel on the two measured ends. Fade it at subpixel widths.
    '  float t = (dot(vW, uWallN) - uMid) * uSpan;',
    '  float w = max(fwidth(t), 0.001);',
    '  float end = abs(t);',
    '  float lip = smoothstep(0.955 - w, 1.0, end) * (1.0 - smoothstep(0.16, 0.94, w));',
    '  float roll = smoothstep(0.56, 0.98, end);',
    '  col *= 1.0 - (0.32 * roll + 0.11 * t) * (1.0 - rear);',
    '  col = mix(col, vec3(0.76, 0.92, 1.0), lip * (0.22 + 0.35 * lit) * (1.0 - rear));',
    '  gl_FragColor = vec4(faded(col), mix(a * uBand, 1.0, uBacking));',
    '}'].join('\n');

  // Blackened diaphragm. Shade the inside and outside bevels of round stops
  // without filling the opening or changing any of the engine's triangles.
  var STOP_F = [OPTIC,
    'uniform vec3 uFaceC;',
    'uniform float uInvR, uHole;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 q = (vW - uFaceC) * uInvR;',
    '  vec3 n = normalize(vN), e = normalize(cameraPosition - vW);',
    '  float r = length(q), dr = max(fwidth(r), 1e-5);',
    '  float tilt = dot(q, uLift) - 0.47 * dot(q, uSideV);',
    '  float lit = 0.55 + 0.42 * tilt;',
    '  float rim = min(abs(r - uHole), abs(1.0 - r));',
    '  float edge = uHole < 0.0 ? 0.0 : 1.0 - smoothstep(0.003, 0.007 + dr, rim);',
    '  float bevel = edge * (0.18 + 0.65 * (r - uHole < 1.0 - r ? 1.0 - lit : lit));',
    '  float shine = lobe((tilt + 0.15 + 0.35 * dot(e, uLift)) * 3.5);',
    '  float graze = pow(1.0 - min(1.0, abs(dot(n, e))), 3.0);',
    '  vec3 col = vec3(0.063, 0.082, 0.112) * (0.62 + 0.58 * lit + shine * 0.45);',
    '  col += (hash(gl_FragCoord.xy) - 0.5) * 0.011 + 0.08 * graze;',
    '  col = mix(col, vec3(0.47, 0.62, 0.72), bevel + 0.15 * opticSweep(vW));',
    '  gl_FragColor = vec4(faded(mix(col, vec3(0.92, 0.57, 0.22), 0.45 * opticFocus(vW))), 1.0);',
    '}'].join('\n');

  var LINE_V = [
    'varying vec3 vW;',
    'void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }'
  ].join('\n');
  // Composite outlines with coverage on both stages so coincident rims cannot
  // add up to white, even when many interfaces share a line of sight.
  var LINE_F = [OPTIC,
    'uniform vec3 uColor;',
    'uniform float uAlpha;',
    'varying vec3 vW;',
    'void main() {',
    '  vec3 d = vW - uCenter;',
    '  float ang = atan(dot(d, uLift), dot(d, uSideV));',
    '  float key = 0.5 + 0.5 * cos(ang - 2.25 - 0.35 * sin(uTime * 0.21));',
    '  float glint = pow(key, 6.0) + 0.51 * pow(1.0 - key, 11.0);',
    '  float k = uAlpha * (0.35 + 1.22 * glint + 0.62 * opticSweep(vW));',
    '  float focus = opticFocus(vW);',
    '  vec3 warm = mix(vec3(1.0, 0.8, 0.45), vec3(0.66, 0.36, 0.04), uPaper);',
    '  vec3 col = mix(uColor, warm, focus);',
    '  float a = min(0.78, k + 0.5 * focus) * uFade;',
    '  gl_FragColor = vec4(col * a, a);',
    '}'].join('\n');

  // a source: the emitting face (toward the bench) burns hot (on paper: in its light's ink), the rest of the body is
  // hardware
  var EMIT_F = [COMMON, METAL_FINISH,
    'uniform vec3 uColor, uEmitDir; uniform float uLevel;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  vec3 n = normalize(vN);',
    '  float nv = abs(dot(n, e));',
    '  float front = smoothstep(0.55, 0.9, dot(n, uEmitDir));',
    '  vec3 hot = uPaper < 0.5 ? mix(uColor * 0.75, vec3(1.0, 0.97, 0.9), pow(nv, 2.0)) * (0.8 + 0.5 * uLevel + 0.25 * uActivity)',
    '    : mix(uColor, mix(uColor, vec3(1.0), 0.4), pow(nv, 2.0) * (0.3 + 0.4 * uLevel));',
    '  vec3 key = normalize(0.80 * uLift + 0.45 * uSideV - 0.40 * uAxis);',
    '  vec3 body = metalFinish(vec3(0.17, 0.21, 0.26), n, e, vW, key);',
    '  gl_FragColor = vec4(faded(mix(body, hot, front)), 1.0);',
    '}'].join('\n');

  var SENSOR_F = [COMMON,
    'uniform vec3 uU, uV, uC, uSpot[' + MAX_SPOTS + '], uSpotCol[' + MAX_SPOTS + '], uHintCol;',
    'uniform float uHalfU, uHalfV, uSpotN, uSpotRadius[' + MAX_SPOTS + '], uSpotLevel[' + MAX_SPOTS + '], uHint;',
    'uniform vec3 uHintP, uPlaneN; uniform float uDisc, uProbe;',
    'varying vec3 vW; varying vec3 vN;',
    'void main() {',
    '  vec3 d = vW - uC;',
    '  float x = dot(d, uU), y = dot(d, uV);',
    '  float edge = mix(min(uHalfU - abs(x), uHalfV - abs(y)), uHalfU - length(vec2(x, y)), uDisc);',
    '  float fw = max(fwidth(edge), 1e-5);',
    '  vec2 cell = vec2(x, y) * (5.0 / uHalfU);',
    '  vec2 w = max(fwidth(cell), vec2(1e-5));',
    '  vec2 gp = abs(fract(cell + 0.5) - 0.5) / w;',
    '  vec2 rules = (1.0 - smoothstep(vec2(0.0), vec2(1.1), gp)) * (1.0 - smoothstep(vec2(0.14), vec2(0.38), w));',
    '  float grid = max(rules.x, rules.y);',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  float nv = min(1.0, abs(dot(uPlaneN, e)));',
    '  float h = 0.46 * y / uHalfV + 0.23 * x / uHalfU + dot(reflect(-e, uPlaneN), uLift);',
    '  float shine = exp(-15.0 * h * h);',
    '  vec3 col = mix(uSensorCol, uSensorFrame, 0.14 * (1.0 - nv) + 0.065 * grid);',
    '  col = mix(col, mix(vec3(0.26, 0.50, 0.66), vec3(1.0), uPaper), shine * mix(0.18, 0.26, uPaper));',
    // The contact strip follows the disc or rectangle, independent of bench orientation.
    '  float band = max(0.016 * min(uHalfU, uHalfV), 0.7 * fw);',
    '  float rim = 1.0 - smoothstep(band, band + fw, edge);',
    '  float contact = 1.0 - smoothstep(band, 0.085 * min(uHalfU, uHalfV) + band, edge);',
    '  col *= 1.0 - 0.19 * contact;',
    '  col = mix(col, uSensorFrame, rim * (0.55 + 0.28 * shine));',
    '  vec3 fp = vW - uFocusP;',
    // an edited image plane: its face warms and its frame lights up while the attempt computes
    '  float fk = uFocus * exp(-dot(fp, fp) / (uFocusR * uFocusR));',
    '  vec3 warm = mix(vec3(1.0, 0.82, 0.48), vec3(0.72, 0.42, 0.08), uPaper);',
    '  col = put(col, warm, fk * (0.10 + grid * 0.25));',
    '  col = put(col, mix(vec3(1.0, 0.85, 0.55), vec3(0.66, 0.36, 0.04), uPaper), fk * (1.0 - smoothstep(0.0, fw * 6.0, edge)) * 0.9);',
    // Measuring grids transmit the scene behind them. A light mark retains its contrast.
    '  col = mix(col, uSensorFrame, uProbe * grid * mix(0.52, 0.06, uPaper));',
    '  vec3 plate = col;',
    '  float hr = length(vW - uHintP);',
    '  col = put(col, uHintCol, uHint * (exp(-hr * hr / (uHalfU * uHalfU * 0.03)) * 0.35 + exp(-hr * hr / (uHalfU * uHalfU * 0.003)) * 0.25) * (0.7 + 0.3 * sin(uTime * 1.7)));',
    '  float halfPx = 0.5 * max(length(dFdx(vW)), length(dFdy(vW)));',
    '  for (int i = 0; i < ' + MAX_SPOTS + '; i++) {',
    '    if (float(i) >= uSpotN) break;',
    '    float r2 = dot(vW - uSpot[i], vW - uSpot[i]);',
    // A spot can also be the broad footprint of an expanded beam.
    '    float rad = max(uSpotRadius[i], 0.016 * min(uHalfU, uHalfV));',
    '    float blur = rad * rad + halfPx * halfPx;',
    '    float dotK = 0.73 * exp(-1.65 * r2 / blur) + 0.19 * exp(-0.38 * r2 / blur);',
    '    float coverage = 1.0 - exp(-1.4 * uSpotLevel[i] * dotK);',
    '    col = mix(col, uSpotCol[i], coverage);',
    '  }',
    '  float alpha = 0.035 + 0.16 * grid + 0.32 * rim + 0.30 * fk + 2.5 * distance(plate, col);',
    '  gl_FragColor = vec4(faded(col), mix(1.0, min(1.0, alpha), uProbe) * uPlacement);',
    '}'].join('\n');

  // The pending sketch and the measured paths share the camera-facing quads. The
  // latter have a thin screen-space core. Only the soft light around it follows
  // the spread of the sampled pupil. No optical coordinate is displaced.
  var RIBBON_V = [
    'attribute vec3 aDir; attribute vec4 aJoint; attribute float aSide, aS, aW, aSeed, aSrc;',
    'attribute vec3 aVariance, aCovariance, aVarD, aCovD; attribute vec4 aStack; attribute vec4 aStation;',
    'uniform float uViewH, uNCol, uKind; uniform vec3 uCols[4];',
    'varying vec4 vStroke, vStack; varying vec3 vCol; varying vec4 vProgress;',
    'varying vec4 vPupil, vSpan, vCut; varying vec2 vMiter;',
    'void main() {',
    '  vec4 w = modelMatrix * vec4(position, 1.0);',
    '  vec4 clip = projectionMatrix * viewMatrix * w;',
    '  vec3 off = cross(aDir, cameraPosition - w.xyz);',
    '  off /= max(length(off), 1.e-6);',
    '  vProgress = vec4(aS, aStation.yzw); vStack = aStack;',
    '  vPupil = vec4(0.0); vSpan = vec4(aS, aS, 1.0, 1.0);',
    '  vCut = vec4(0.0); vMiter = vec2(0.0);',
    '  vCol = vec3(1.0);',
    '  if (uKind < 0.5) {',
    '    w.xyz += off * aSide * max(aW, length(cameraPosition - w.xyz) * 0.0018);',
    '    vStroke = vec4(aSide, aSeed, 0.0, 0.0);',
    '    if (uNCol > 0.5) vCol = uCols[int(mod(aSrc + 0.5, uNCol))];',
    '    gl_Position = projectionMatrix * viewMatrix * w; return;',
    '  }',
    '  vec4 delta = projectionMatrix * viewMatrix * vec4(aDir, 0.0);',
    '  vec2 axis = clip.w * delta.xy - clip.xy * delta.w;',
    '  float aspect = projectionMatrix[1][1] / projectionMatrix[0][0];',
    '  axis.x *= aspect;',
    // The two screen-space strips meet on the same projected bisector at a fold.
    // Work in isotropic pixels, including when viewed through the long edge of a phone.
    '  vec2 forward = axis / max(length(axis), 1.e-6);',
    '  vec2 perp = vec2(-forward.y, forward.x);',
    '  vec4 adjacent = projectionMatrix * viewMatrix * vec4(aJoint.xyz, 0.0);',
    '  vec2 tangent = clip.w * adjacent.xy - clip.xy * adjacent.w;',
    '  tangent.x *= aspect;',
    '  tangent /= max(length(tangent), 1.e-6);',
    '  float focal = 0.5 * uViewH * projectionMatrix[1][1];',
    '  float variance = dot(off * off, aVariance) + 2.0 * dot(off * off.yzx, aCovariance);',
    '  float scale = clamp(uViewH / 850.0, 0.82, 1.85);',
    // Sideways distance is measured in the image plane. Its world-space
    // normal is orthogonal to both the chief and eye rays, also off axis.
    '  float fit = 1.0 / max(length((viewMatrix * vec4(off, 0.0)).xy), 0.1);',
    '  float radiusW = sqrt(max(0.0, 2.0 * variance)) * focal * fit;',
    '  if (aVarD.x >= 0.0) {',
    '    float deltaVar = dot(off * off, aVarD) + 2.0 * dot(off * off.yzx, aCovD);',
    '    float factor = focal * fit / scale;',
    '    vPupil = vec4(2.0 * variance, 2.0 * deltaVar, aStation.x, factor);',
    '  }',
    '  float otherW = clip.w + (1.0 - 2.0 * aStation.x) * delta.w;',
    // A close-up can put one endpoint behind the eye. In that case do the
    // extrusion in homogeneous coordinates: no reciprocal of a negative or
    // near-zero depth, no inverted miter. Clip the quad in the normal GL path.
    '  float nearW = projectionMatrix[3][2] / (projectionMatrix[2][2] - 1.0);',
    '  if (min(clip.w, otherW) <= nearW) {',
    '    float halfW = uKind > 1.5 ? 10.0 * scale * clip.w + 1.25 * radiusW : 2.75 * scale * clip.w;',
    '    float offset = aSide * halfW;',
    '    clip.xy += vec2(perp.x / aspect, perp.y) * (2.0 * offset / uViewH);',
    '    float toEnd = (1.0 - aStation.x) * focal * length(axis) / max(nearW, otherW);',
    '    vStroke = vec4(offset / scale, 0.0, 1000.0 * clip.w, toEnd);',
    '    vSpan.zw = vec2(-1.0); gl_Position = clip; return;',
    '  }',
    '  float spread = radiusW / clip.w;',
    '  float side = aSide * (uKind > 1.5 ? 10.0 * scale + spread * 1.25 : 2.75 * scale);',
    '  float span = 0.5 * uViewH * length(axis) / max(1.e-6, abs(clip.w * otherW));',
    // Each side extends to the shared seam. Bound grazing or reversed projections
    // and never let the inside corner pull the edge past a neighbouring station.
    '  float bend = dot(forward, tangent);',
    '  float reach = -side * dot(tangent, perp) / max(0.16, 1.0 + bend);',
    '  float inward = 1.0 - 2.0 * aStation.x;',
    '  reach = inward * min(inward * reach, 0.45 * span);',
    '  float slopeAtEnd = reach * scale / side;',
    '  if (aStation.x < 0.5) vMiter.x = slopeAtEnd; else vMiter.y = -slopeAtEnd;',
    // Use the pupil footprint projected on the reflecting surface to roll each
    // outer corner round its real tangent. In particular a mirror seen edge-on
    // must not leave a long spike of light behind it.
    '  if (bend < 0.99999) {',
    '    float tilt = 0.0, height = 1.0;',
    '    if (variance > 1.e-12) {',
    '      vec2 slope = clip.xy * vec2(aspect, 1.0) / max(1.e-6, clip.w * projectionMatrix[1][1]);',
    '      vec3 t = vec3(forward, dot(forward, slope)) * mat3(viewMatrix) / fit;',
    '      vec3 qt = t * aVariance + t.yzx * aCovariance + t.zxy * aCovariance.zxy;',
    '      tilt = -dot(off, qt) / variance;',
    '      height = sqrt(max(0.0, dot(t, qt) / variance - tilt * tilt));',
    '    }',
    // Seen exactly edge-on the ellipse is a line. Keep its smoothing band
    // smaller than a screen pixel as the user zooms in on the mirror.
    '    float edge = 0.88 * scale / max(spread, 7.0 * scale);',
    '    vec2 cut = vec2(inward * tilt, 1.0 / scale) * smoothstep(0.0, 0.06, 1.0 - bend) / max(edge, height);',
    '    if (aStation.x < 0.5) vCut.xy = cut; else vCut.zw = cut;',
    '  }',
    '  vec2 xy = perp * side + forward * reach;',
    '  clip.xy += vec2(xy.x / aspect, xy.y) * (2.0 * clip.w / uViewH);',
    // Screen distances to the actual endpoints, before the strip was extended.
    '  vStroke = vec4(side / scale, spread / scale, aStation.x * span + reach, (1.0 - aStation.x) * span - reach) * clip.w;',
    '  vec4 ends = vec4(aS, aJoint.w, clip.w, otherW);',
    '  vSpan = aStation.x < 0.5 ? ends : ends.yxwz;',
    '  gl_Position = clip;',
    '}'].join('\n');
  var RIBBON_F = [COMMON,
    'uniform float uPreviewFront, uPreviewFill;',
    'uniform vec3 uLines, uBody, uAccent; uniform float uChroma;',
    'uniform vec3 uColor; uniform float uKind, uLevel, uHead, uNest, uGain, uExposure, uPulse[' + MAX_PULSES + '];',
    'varying vec4 vStroke, vStack; varying vec3 vCol; varying vec4 vProgress;',
    'varying vec4 vPupil, vSpan, vCut; varying vec2 vMiter;',
    'void main() {',
    '  vec4 stroke = vStroke * gl_FragCoord.w;',
    // Mitering a corner skews each quad. Recover the original 3D station from
    // the axial pixel distances and both clip depths so the front stays square.
    '  vec2 skew = vMiter * stroke.x;',
    '  vec2 transition = max(vec2(5.0 + 4.0 * stroke.y), 2.0 * abs(skew));',
    '  vec2 straight = smoothstep(vec2(0.0), transition, stroke.zw - skew);',
    '  vec2 along = max(stroke.zw - skew * (1.0 - straight), vec2(0.0)) * max(vSpan.zw, vec2(0.0));',
    '  float station = vSpan.z < 0.0 ? vProgress.z : along.x / max(1.e-8, along.x + along.y);',
    '  float s = mix(vSpan.x, vSpan.y, station), tail = uHead - s;',
    '  float foot = clamp(fwidth(stroke.x), 0.35, 1.5);',
    '  float edge = clamp(fwidth(s), 0.0001, 0.008);',
    '  if (uLevel < 0.001 || tail < 0.0) discard;',
    '  float pulse = 0.0;',
    '  for (int i = 0; i < ' + MAX_PULSES + '; i++) {',
    '    if (uPulse[i] < -1.0) break;',
    '    float d = (s - uPulse[i]) / 0.035; pulse += exp(-d * d);',
    '  }',
    '  if (uKind < 0.5) {',
    '    float x2 = vStroke.x * vStroke.x;',
    '    float flow = 0.5 + 0.5 * sin(s * 9.0 - uTime * 1.6 + abs(vStroke.y) * 6.28);',
    '    float k = (0.22 * exp(-18.0 * x2) + 0.16 * exp(-2.5 * x2)) * uLevel * uFade;',
    // Progress messages can arrive together. Let them brighten the preview once,
    // then reduce the per-source weight where every field enters the same aperture.
    '    float flash = 1.0 - exp(-pulse);',
    '    float join = smoothstep(uPreviewFront - 0.11, uPreviewFront + 0.01, s);',
    '    k *= (0.85 + 0.15 * flow + flash * (0.39 + 0.24 * uActivity)) * mix(1.0, uPreviewFill, join);',
    '    if (uPaper > 0.5) gl_FragColor = lightOut(vec3(0.0), vCol, min(1.8 * k, 0.35));',
    '    else {',
    '      float air = (1.0 - uPreviewFill) * (1.0 - join);',
    '      float emphasis = mix(1.0, vStroke.y < 0.0 ? 3.25 : 0.68, air);',
    '      vec3 tint = mix(vCol, vec3(1.0, 0.93, 0.82), 0.48 * air);',
    '      float alpha = 1.0 - exp(-k * emphasis);',
    '      gl_FragColor = vec4(tint * alpha, alpha * 0.90);',
    '    }',
    '    return;',
    '  }',
    '  bool mainRay = uKind > 1.5;',
    '  vec2 turn = max(vec2(0.0), vCut.xz * stroke.x - vCut.yw * stroke.zw);',
    '  float x2 = stroke.x * stroke.x + dot(turn, turn), x = sqrt(x2);',
    '  float t = vPupil.z, px = vPupil.w * gl_FragCoord.w;',
    '  float r = px * sqrt(max(0.0, vPupil.x - t * (1.0 - t) * vPupil.y));',
    '  float change = px * sqrt(max(0.0, vPupil.y));',
    // A uniform pencil, or a chief without an associated pupil, has no waist.
    '  float waist = smoothstep(0.6, 2.4, change) * exp(-0.95 * r * r) * uBody.z;',
    '  float gate = smoothstep(0.0, edge + 0.003, tail);',
    '  float head = exp(-tail * tail * 2500.0);',
    '  float nearEnd = min(abs(stroke.z), abs(stroke.w));',
    '  float contact = vProgress.w * exp(-nearEnd * nearEnd / 54.0);',
    // Simultaneous common segments may have several identical samples.
    // Wait for the last contributor before showing the combined hue.
    '  float mixK = dot(vStack.rgb, vStack.rgb) > 0.0 ? smoothstep(0.0, 0.014, tail + vProgress.x - vProgress.y) : 0.0;',
    // Local brightness and contour are independent. As an aperture opens,
    // weight the pupil and its silhouette more than a constant-width centre.
    '  float sampled = vPupil.w > 0.0 ? 1.0 : 0.0;',
    '  float spread = uNest * (1.0 - mixK) * mix(1.0, smoothstep(0.0, 1.48, r), sampled);',
    '  float aperture = smoothstep(0.18, 3.7, r);',
    '  float sigma = mainRay ? 0.46 * uLines.y : 0.33;',
    '  float d = max(0.0, x - spread);',
    '  float core = exp(-0.5 * d * d / (sigma * sigma + foot * foot / 12.0));',
    '  float aura = exp(-x2 * 0.42) * uAccent.x;',
    '  float air = exp(-1.42 * x2 / (r * r + 0.68)) * sampled * uBody.x;',
    '  float rim = exp(-1.32 * (x - r) * (x - r)) * smoothstep(0.8, 3.5, r) * uBody.y;',
    // In a close-up let the measured spot take over the soft volume at its
    // receiver. The chief and the individual pupil samples end exactly on it.
    '  if (vProgress.z < 0.0) {',
    '    float handoff = smoothstep(9.0, 32.0, r) * (1.0 - smoothstep(0.0, max(1.0, 0.86 * r), stroke.w));',
    '    air *= 1.0 - handoff; rim *= 1.0 - handoff;',
    '  }',
    '  float load = uLevel * uFade * gate * (1.0 + uAccent.z * (0.5 * pulse + 1.15 * head));',
    '  float energy = mix(uExposure, 1.0, mixK);',
    '  vec3 tint = mix(uColor, vStack.rgb * mix(1.0, 0.53, uPaper), mixK);',
    '  tint = clamp(mix(vec3(dot(tint, vec3(0.2126,0.7152,0.0722))), tint, uChroma), 0.0, 1.0);',
    '  float flux = uGain * uLines.z * (0.28 * core + 0.019 * aura);',
    '  if (mainRay) {',
    '    float glint = contact * exp(-x2 / 14.0) * uAccent.y;',
    '    float flank = smoothstep(0.0, 1.95, spread);',
    // Coaxial colours need enough intensity in their shared centre, too.
    '    float bundled = (1.0 - smoothstep(0.72, 0.99, uGain)) * (1.0 - mixK);',
    '    float axis = mix(2.25 - (1.22 - 0.39 * bundled) * aperture, 2.65, flank);',
    // On dark backgrounds, resampling a stack of pale soft strokes washes
    // the outer bands into the central one. Give each band a steeper edge
    // with a more opaque, less white centre. Leave mixed sources alone.
    '    float bands = bundled * step(1.0, uExposure) * (1.0 - uPaper);',
    '    core *= mix(1.0, core, bands);',
    '    flux = (uLines.x * axis + 0.73 * waist) * core * (1.0 + bands);',
    '    flux += uGain * (0.135 * aura + 0.31 * air + 0.135 * rim + 0.50 * glint);',
    '    float hot = 0.38 - 0.15 * aperture + 0.083 * bundled + 0.21 * waist + 0.29 * contact * uAccent.y;',
    '    hot += uAccent.z * (0.35 * head + 0.08 * pulse);',
    '    hot *= 1.0 - 0.70 * bands;',
    '    tint = mix(tint, vec3(1.0), min(hot * core, 0.78) * (1.0 - uPaper) * (1.0 - 0.5 * flank));',
    '  } else tint *= 1.0 - 0.20 * (1.0 - mixK) * (1.0 - uPaper);',
    '  if (uPaper > 0.5) {',
    '    flux = mainRay ? ((3.45 - 1.73 * aperture) * uLines.x + 0.66 * waist) * core +',
    '      0.16 * air + 0.093 * rim + 0.048 * aura + 0.15 * contact * uAccent.y * core : 0.38 * uGain * uLines.z * core;',
    // Neutral light on white paper needs a cool edge and a white centre.
    '    float white = mainRay ? mixK * smoothstep(0.80, 0.97, min(vStack.r, min(vStack.g, vStack.b))) : 0.0;',
    '    float flank = exp(-2.3 * (x - 1.25) * (x - 1.25));',
    '    tint = mix(tint * 0.90, mix(vec3(0.21, 0.30, 0.41), vec3(1.0), core), white);',
    '    flux += white * 1.65 * flank;',
    '  }',
    '  load *= 1.0 - smoothstep(0.0, 1.0, vProgress.z > 0.0 ? station : 0.0);',
    '  float alpha = 1.0 - exp(-flux * load * vStack.a * energy);',
    '  float transmission = (1.0 - energy) * (1.0 - uPaper);',
    // With premultiplied source-over, the strongest emitted channel needs
    // at least its own coverage, even for neighbouring, partially shared rays.
    '  float peak = max(tint.r, max(tint.g, tint.b));',
    '  float cover = max(peak, 1.0 - 0.42 * transmission);',
    '  gl_FragColor = vec4(tint * alpha, alpha * cover);',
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
    'uniform vec3 uColor; uniform float uLevel, uPulse[' + MAX_PULSES + '], uGlassA, uGlassB, uInkK, uInkMax, uPreviewFill;',
    'varying vec3 vW; varying vec3 vN; varying float vS; varying vec3 vCol;',
    'void main() {',
    '  vec3 e = normalize(cameraPosition - vW);',
    '  float nv = abs(dot(normalize(vN), e));',
    '  float rim = pow(1.0 - nv, 2.2);',
    '  float pulse = 0.0;',
    '  for (int i = 0; i < ' + MAX_PULSES + '; i++) {',
    '    if (uPulse[i] < -1.0) break;',
    '    float d = (vS - uPulse[i]) / 0.05; pulse += exp(-d * d);',
    '  }',
    '  float flash = 1.0 - exp(-pulse);',
    '  float drift = 0.82 + 0.14 * sin(vS * 23.0 - uTime * 1.3) * sin(vS * 7.0 + uTime * 0.4);',
    '  float inGlass = smoothstep(uGlassA - 0.02, uGlassA + 0.02, vS) * (1.0 - smoothstep(uGlassB - 0.02, uGlassB + 0.01, vS));',
    '  float join = smoothstep(uGlassA - 0.11, uGlassA + 0.01, vS);',
    '  float ends = smoothstep(0.0, 0.05, vS) * (1.0 - smoothstep(0.965, 1.0, vS));',
    '  float endOn = 1.0 - 0.85 * pow(abs(dot(e, uAxis)), 3.0);',
    '  float k = (0.052 + rim * 0.31) * (drift + flash * (0.37 + 0.32 * uActivity));',
    '  k *= (1.0 - 0.48 * inGlass) * mix(1.0, uPreviewFill, join) * endOn * ends * uLevel * uFade;',
    '  vec3 tint = uColor * vCol;',
    '  if (uPaper > 0.5) gl_FragColor = lightOut(vec3(0.0), tint, min(k * uInkK, uInkMax));',
    '  else {',
    '    float air = (1.0 - uPreviewFill) * (1.0 - join);',
    '    tint = mix(tint, vec3(1.0, 0.93, 0.82), 0.32 * air);',
    '    float alpha = 1.0 - exp(-k * (1.0 + 0.60 * air));',
    '    gl_FragColor = vec4(tint * alpha, alpha * 0.90);',
    '  }',
    '}'].join('\n');

  // billboards: glows, dust, comets, reticles
  var BILL_V = [
    'attribute vec2 aCorner; attribute vec4 aSeed; attribute vec3 aStretch; attribute vec4 aSpot;',
    'uniform float uSize, uSpread, uMode, uViewH;',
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
    '  if (uMode < 0.5 || uMode > 3.5) a = uMode < 0.5 ? aSpot.a : min(aSpot.a, 1.0);',
    '  vec2 c = aCorner;',
    '  float size = uSize * (0.6 + aSeed.w * 0.8);',
    '  if (uMode < 0.5 || uMode > 3.5) {',
    '    float px = -2.0 * mv.z / (uViewH * projectionMatrix[1][1]);',
    '    size = clamp(uSize, px * 4.5, px * 13.0);',
    '  }',
    // A plane's depth is affine in screen coordinates. Match its slope in
    // clip space and keep the marker inside its receiver at grazing angles.
    // aStretch holds the face normal instead of a velocity in these modes.
    '  float bias = 0.0;',
    '  if (uMode < 0.5 || uMode > 3.5) {',
    '    vec3 n = mat3(modelViewMatrix) * aStretch;',
    '    float h = dot(n, mv.xyz);',
    '    size *= min(1.0, abs(h) / max(0.14 * length(mv.xyz), 0.00001));',
    '    float slope = (dot(n.xy, c) * sign(h) + 0.01) * size / max(abs(h), 0.00001);',
    '    bias = projectionMatrix[3].z * slope + 0.000001 * mv.z;',
    '  }',
    '  if (uMode > 2.5 && uMode < 3.5) {',  // comet: stretched along its (view-space) direction
    '    vec3 sd = (viewMatrix * vec4(aStretch, 0.0)).xyz;',
    '    vec2 dir = length(sd.xy) > 1e-5 ? normalize(sd.xy) : vec2(1.0, 0.0);',
    '    vec2 nrm = vec2(-dir.y, dir.x);',
    '    mv.xy += dir * c.x * size * uSpread + nrm * c.y * size;',
    '  } else {',
    '    mv.xy += c * size;',
    '  }',
    '  vC = c; vA = a; vSeed = uMode < 0.5 ? aSpot : aSeed;',
    '  gl_Position = projectionMatrix * mv;',
    '  gl_Position.z += bias;',
    '}'].join('\n');
  var BILL_F = [COMMON,
    'uniform vec3 uColor; uniform float uLevel, uMode, uInkK, uInkMax;',
    'varying vec2 vC; varying float vA; varying vec4 vSeed; varying vec3 vW;',
    'void main() {',
    '  float r = length(vC);',
    '  float k;',
    '  if (uMode > 3.5) {',   // reticle ring with ticks
    '    float line = max(0.035, fwidth(r) * 0.47);',
    '    float r0 = (r - 0.71) / line;',
    '    float ring = exp(-r0 * r0);',
    '    float ang = atan(vC.y, vC.x) + uTime * 0.4;',
    '    float r1 = (r - 0.84) / line;',
    '    float ticks = step(0.90, abs(sin(ang * 2.0))) * exp(-r1 * r1);',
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
    '  float kk = k * vA * uLevel * near * uFade;',
    '  vec3 col = uMode < 0.5 ? vSeed.rgb : uColor;',
    '  if (uMode < 0.5 || uMode > 3.5) {',
    // A neutral spot on a pale screen can have almost no local contrast.
    // Keep the core and outline sub-pixel filtered and independent of zoom.
    '    if (uMode < 0.5 && uPaper > 0.5) {',
    '      float dp = r / max(1.e-5, length(vec2(dFdx(vC.x), dFdy(vC.x))));',
    '      float mark = 1.0 - smoothstep(1.15, 1.95, dp);',
    '      float pin = 1.0 - smoothstep(0.45, 1.15, dp);',
    '      float neutral = 1.0 - smoothstep(0.08, 0.36, max(col.r,max(col.g,col.b)) - min(col.r,min(col.g,col.b)));',
    '      float strength = mark * mix(0.53, 1.0, neutral);',
    '      col = mix(col, mix(0.25 * col, vec3(1.0), pin), strength);',
    '      kk += 3.7 * strength * vA * uLevel * uFade;',
    '    }',
    '    float a = 1.0 - exp(-kk);',
    '    gl_FragColor = vec4(col * a, a * mix(0.80, 1.0, uPaper)); return;',
    '  }',
    '  gl_FragColor = lightOut(col * kk, col, min(kk * uInkK, uInkMax));',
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

  // Static hardware is built once per model. One indexed mesh per finish keeps
  // the number of draws independent of the number of posts, rings and screws.
  function hardwareBatch() {
    var pos = [], nor = [], idx = [];
    function link(i, j) { idx.push(i, i + 1, j, j, i + 1, j + 1); }
    function vertex(p, n) { pos.push(p.x, p.y, p.z); nor.push(n.x, n.y, n.z); }
    function box(c, u, v, w, x, y, z) {
      var axes = [u, v, w], dims = [x, y, z];
      for (var i = 0; i < 3; i++) {
        var j = (i + 1) % 3, k = (i + 2) % 3;
        for (var sign = -1; sign <= 1; sign += 2) {
          var n = axes[i].clone().multiplyScalar(sign), b = c.clone().addScaledVector(n, dims[i]);
          link(pos.length / 3, pos.length / 3 + 2);
          for (var q = 0; q < 4; q++) {
            vertex(b.clone().addScaledVector(axes[j], q & 1 ? dims[j] : -dims[j])
              .addScaledVector(axes[k], q & 2 ? dims[k] : -dims[k]), n);
          }
        }
      }
    }
    // Extrude a convex, counterclockwise top face towards the bench.
    function plate(top, up, depth) {
      var down = up.clone().negate(), base = pos.length / 3, n = top.length;
      var bottom = top.map(function (p) { return p.clone().addScaledVector(down, depth); });
      top.forEach(function (p) { vertex(p, up); });
      bottom.forEach(function (p) { vertex(p, down); });
      for (var i = 1; i < n - 1; i++) {
        idx.push(base, base + i, base + i + 1, base + n, base + n + i + 1, base + n + i);
      }
      top.forEach(function (p, j) {
        var k = (j + 1) % n, normal = top[k].clone().sub(p).cross(up).normalize();
        link(pos.length / 3, pos.length / 3 + 2);
        vertex(p, normal); vertex(bottom[j], normal);
        vertex(top[k], normal); vertex(bottom[k], normal);
      });
    }
    // Turn a profile [distance along shaft, radius] about any world-space axis.
    // Duplicate the ring at each shoulder so the lighting breaks at machined edges.
    function turn(c, axis, profile, count) {
      count = count || 20;
      var e = Math.abs(axis.z) < 0.9 ? v3([0, 0, 1]) : v3([0, 1, 0]);
      var u = e.cross(axis).normalize(), v = new T.Vector3().crossVectors(axis, u);
      var dirs = [];
      for (var i = 0; i < count; i++) {
        var t = 2 * Math.PI * i / count;
        dirs.push(u.clone().multiplyScalar(Math.cos(t)).addScaledVector(v, Math.sin(t)));
      }
      var point = new T.Vector3(), normal = new T.Vector3();
      for (var j = 1; j < profile.length; j++) {
        var lo = profile[j - 1], hi = profile[j];
        var x = hi[0] - lo[0], y = hi[1] - lo[1], base = pos.length / 3;
        if (!x && !y) continue;
        var inv = 1 / Math.hypot(x, y);
        for (var k = 0; k < count; k++) {
          var dir = dirs[k];
          normal.copy(dir).multiplyScalar(x * inv).addScaledVector(axis, -y * inv);
          vertex(point.copy(c).addScaledVector(axis, lo[0]).addScaledVector(dir, lo[1]), normal);
          vertex(point.copy(c).addScaledVector(axis, hi[0]).addScaledVector(dir, hi[1]), normal);
          var first = base + 2 * k, next = base + 2 * ((k + 1) % count);
          if (lo[1]) idx.push(first, first + 1, next);
          if (hi[1]) idx.push(next, first + 1, next + 1);
        }
      }
    }
    function shaft(c, axis, z0, z1, r, bevel, count) {
      var b = Math.min(bevel || 0, r * 0.4, (z1 - z0) * 0.4);
      if (z1 <= z0) return;
      turn(c, axis, [[z0, 0], [z0, r - b], [z0 + b, r], [z1 - b, r], [z1, r - b], [z1, 0]], count);
    }
    function geometry() {
      if (!idx.length) return null;
      var g = new T.BufferGeometry();
      g.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
      g.setAttribute('normal', new T.Float32BufferAttribute(nor, 3));
      g.setIndex(idx);
      return g;
    }
    return { box: box, plate: plate, turn: turn, shaft: shaft, geometry: geometry };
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
  // One progress value per vertex occurrence. A folded path can revisit the very same world point later.
  function ribbonGeometry(lines) {
    var pos = [], dir = [], joint = [], side = [], ss = [], ww = [], seed = [], src = [], idx = [];
    var variance = [], covariance = [], varD = [], covD = [], stack = [], station = [];
    lines.forEach(function (ln) {
      var p = ln.points;
      var bridge = ln.parent && ln.parent.terminalJoin;
      var incoming = bridge && bridge.start === p[0] ? bridge.incoming : null;
      var next = 0;
      for (var i = 0; i + 1 < p.length; i++) {
        var a = p[i], b = p[i + 1];
        var share = ln.stack && ln.stack[i];
        var freeEnd = ln.freeEnd && i === p.length - 2 && ln.lastHit < ln.s[i + 1];
        var received = !ln.pupil && !ln.terminalJoin && ln.lastHit === ln.s[i + 1] && ln.lastHit === ln.s[p.length - 1];
        var d = b.clone().sub(a);
        if (d.lengthSq() < 1e-10) continue;
        var base = pos.length / 3;
        next = Math.max(next, i + 2);
        while (next < p.length && p[next].distanceToSquared(b) < 1e-10) next++;
        var following = p[next] || (ln.terminalJoin && ln.terminalJoin.next);
        var outgoing = following ? following.clone().sub(b) : d;
        [[a, -1, ln.s[i]], [a, 1, ln.s[i]], [b, 1, ln.s[i + 1]], [b, -1, ln.s[i + 1]]].forEach(function (q) {
          var neighbour = q[0] === a ? incoming || d : outgoing;
          joint.push(neighbour.x, neighbour.y, neighbour.z, ln.s[q[0] === a ? i + 1 : i]);
          pos.push(q[0].x, q[0].y, q[0].z); dir.push(d.x, d.y, d.z); side.push(q[1]); ss.push(q[2]);
          ww.push(ln.width); seed.push(ln.seed || 0); src.push(ln.src || 0);
          var section = ln.moments && ln.moments[i];
          var m = section && (q[0] === a ? section.start : section.end);
          var md = section && section.delta;
          varD.push(md ? md[0] : -1, md ? md[1] : 0, md ? md[2] : 0);
          covD.push(md ? md[3] : 0, md ? md[4] : 0, md ? md[5] : 0);
          variance.push(m ? m[0] : 0, m ? m[1] : 0, m ? m[2] : 0);
          covariance.push(m ? m[3] : 0, m ? m[4] : 0, m ? m[5] : 0);
          var start = q[0] === a;
          // z < 0 is a receiver. Only an unmeasured continuation ramps from 0 to 1.
          station.push(start ? 0 : 1, share ? (start ? share.start : share.end) : 0, received ? -1 : !start && freeEnd ? 1 : 0,
            ln.contacts && ln.contacts[start ? i : i + 1] ? 1 : 0);
          var mix = share && share.mix;
          stack.push(mix ? mix[0] : 0, mix ? mix[1] : 0, mix ? mix[2] : 0, share ? 1 / share.count : 1);
        });
        idx.push(base, base + 1, base + 2, base, base + 2, base + 3);
        incoming = d;
      }
    });
    var g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
    g.setAttribute('aDir', new T.Float32BufferAttribute(dir, 3));
    g.setAttribute('aJoint', new T.Float32BufferAttribute(joint, 4));
    g.setAttribute('aSide', new T.Float32BufferAttribute(side, 1));
    g.setAttribute('aS', new T.Float32BufferAttribute(ss, 1));
    g.setAttribute('aW', new T.Float32BufferAttribute(ww, 1));
    g.setAttribute('aSeed', new T.Float32BufferAttribute(seed, 1));
    g.setAttribute('aSrc', new T.Float32BufferAttribute(src, 1));
    g.setIndex(idx);
    g.setAttribute('aStation', new T.Float32BufferAttribute(station, 4));
    g.setAttribute('aVariance', new T.Float32BufferAttribute(variance, 3));
    g.setAttribute('aCovariance', new T.Float32BufferAttribute(covariance, 3));
    g.setAttribute('aVarD', new T.Float32BufferAttribute(varD, 3));
    g.setAttribute('aCovD', new T.Float32BufferAttribute(covD, 3));
    g.setAttribute('aStack', new T.Float32BufferAttribute(stack, 4));
    return g;
  }
  // N billboards; positions given (or zeros), each with 4 corners
  function billboardGeometry(n, posFn, signal) {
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
    g.setAttribute('aSpot', signal || g.attributes.aSeed);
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
  // The table in live-appearance.json changes uniforms only. No theme, model or camera is rebuilt.
  // Every channel is a relative gain (1 = neutral). A bad or incomplete profile changes nothing.
  var appearanceControls = {
    axis: [0.15, 2.0, 0.01],
    axisWidth: [0.45, 1.65, 0.01],
    pupil: [0, 2.5, 0.01],
    body: [0, 2.5, 0.01],
    rim: [0, 2.5, 0.01],
    focus: [0, 2.5, 0.01],
    halo: [0, 2.0, 0.01],
    contact: [0, 2.5, 0.01],
    pulse: [0, 2.0, 0.01],
    saturation: [0.5, 1.45, 0.01],
    tableFade: [0, 1, 0.01],
    tableContrast: [0, 1.8, 0.01],
    shadow: [0, 1.8, 0.01],
    glass: [0, 1.8, 0.01],
    mirror: [0, 1.8, 0.01],
    bounce: [0, 1.8, 0.01]
  };
  var appearanceKeys = Object.keys(appearanceControls);
  appearanceKeys.forEach(function (k) { Object.freeze(appearanceControls[k]); });
  Object.freeze(appearanceControls);
  function validateAppearance(p) {
    if (!p || p.version !== 1 || Object.keys(p).length !== 3) return false;
    return ['dark', 'light'].every(function (theme) {
      var row = p[theme];
      return row && typeof row === 'object' && Object.keys(row).length === appearanceKeys.length &&
        appearanceKeys.every(function (k) {
          var v = row[k], r = appearanceControls[k];
          return Number.isFinite(v) && v >= r[0] && v <= r[1];
        });
    });
  }
  function applyAppearance(stage) {
    var row = stage.appearance[stage.paper() ? 'light' : 'dark'], U = stage.U;
    U.uLines.value.set(row.axis, row.axisWidth, row.pupil);
    U.uBody.value.set(row.body, row.rim, row.focus);
    U.uAccent.value.set(row.halo, row.contact, row.pulse);
    U.uChroma.value = row.saturation;
    U.uTable.value.set(row.tableFade, row.tableContrast, row.shadow);
    U.uStudio.value.set(row.glass, row.mirror, row.bounce);
  }
  Stage.prototype.setAppearance = function (p) {
    if (!validateAppearance(p)) return false;
    this.appearance = { version: 1, dark: Object.assign({}, p.dark), light: Object.assign({}, p.light) };
    applyAppearance(this);
    return true;
  };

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
      uViewH: { value: 1 }, uRasterScale: { value: 1 },
      uTable: { value: new T.Vector3(0, 1, 1) }, uStudio: { value: new T.Vector3(1, 1, 1) },
      uLines: { value: new T.Vector3(1, 1, 1) }, uBody: { value: new T.Vector3(1, 1, 1) },
      uAccent: { value: new T.Vector3(1, 1, 1) }, uChroma: { value: 1 },
      uTime: { value: 0 }, uActivity: { value: 0 }, uSweep: { value: -1e4 }, uSweepW: { value: 8 },
      uFocus: { value: 0 }, uFocusR: { value: 20 }, uFade: { value: 1 }, uPlacement: { value: 1 }, uFogD: { value: 600 },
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
      lineA: { value: 0.23 }, barrelA: { value: 0.17 }
    };
    this.pulses = [];   // fractions of the longest displayed path (beyond: inactive)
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
    if (this.appearance) applyAppearance(this);
    TH.lineA.value = st.paper ? 0.22 : 0.23;
    TH.barrelA.value = st.paper ? 0.15 : 0.17;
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
    this.U.uViewH.value = h;
    this.U.uRasterScale.value = Math.min(window.devicePixelRatio || 1, 1.75) * this.quality;
    this.renderer.setPixelRatio(this.U.uRasterScale.value);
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
    var previous = this.model;
    if (previous) this.scene.remove(previous.group);
    this.model = model;
    if (!model) return;
    // Hand off only the preview light of the same project. Never borrow another
    // design's traced paths, target brightness or state of completion.
    var before = previous && previous.doc.identity, after = model.doc.identity;
    var continued = before && after && before.geometry_preview_only && !after.geometry_preview_only &&
      before.project_hash && before.project_hash === after.project_hash;
    if (continued) {
      model.state.schem = previous.state.schem;
      model.state.srcLevel = previous.state.srcLevel;
    }
    var reveal = continued && previous.deferredScreens &&
      !(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    model.receiverFade.value = reveal ? 0 : 1;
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
    this.camera.far = Math.max(f.length, f.fullLength || 0) * 60;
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
    this.receiverFade = { value: 1 };
    this.disposables = [];
    this.outlines = [];
    this.benchOnly = [];    // what the `bench` style adds to the optics: hardware, table, source bodies and glows
    this.style = 'bench';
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
  // 'optical': the optics, stops, light, planes and modelled equipment alone; 'bench': on a laboratory bench. Only what
  // is drawn changes, never the scene's data; the camera fits the new view (or keeps a held one: Camera.updateFit)
  Model.prototype.setStyle = function (style) {
    if (style === this.style) return;
    this.style = style;
    this.benchOnly.forEach(function (o) { o.visible = style === 'bench'; });
    this._extent = null;
    this._fitId = 0;
  };
  // a source no Project gives a housing: the Engine marks where its light starts with an emitter body
  function markerOnly(p) {
    return p.meshes.length > 0 && p.meshes.every(function (m) { return /^(source_emitter$|footprint_)/.test(m.material); });
  }
  // the theme on this bench's own colours (the stage's shared uniforms carry the rest): the catalogue parts, the
  // traced light, the spots and the light colours (set again on the next setLight)
  var PART_SHADE = [0.45, 0.85];   // a catalogue part's class colour, darkened on the dark stage, near whole on paper
  function tracedColor(rgb, paper) {
    // pure spectral colours stay luminous on the dark stage (each channel's floor lifted a little); either way the
    // stage's contrast is reached with the hue kept
    return themeInk(paper ? rgb.map(function (c) { return c * 0.82; }) : rgb.map(function (c) { return c * 0.86 + 0.14; }));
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

  function visibleRun(r) {
    var role = r.role || 'PRIMARY';
    return r.points && r.points.length >= 2 && (role === 'PRIMARY' || role === 'PUPIL' || role === 'DESIGN_AXIS');
  }

  function planeData(p, reading) {
    var facts = p.facts || {}, lo = v3(p.bounds.min_mm), hi = v3(p.bounds.max_mm);
    var face = p.meshes.find(function (m) { return /^plane_/.test(m.material) && m.normals; });
    return { part: p, min: lo, max: hi, size: hi.clone().sub(lo),
      target: p.class === 'TARGET_PLANE' || facts.plane_kind === 'TARGET' || !!(facts.target_ids && facts.target_ids.length) ||
        !!(reading && reading.target_ids && reading.target_ids.length),
      face: face, reading: reading || {}, drawables: [],
      center: reading && reading.origin_mm ? v3(reading.origin_mm) :
        facts.position_mm ? v3(facts.position_mm) : lo.clone().add(hi).multiplyScalar(0.5),
      normal: reading && reading.normal ? v3(reading.normal).normalize() :
        face ? v3(b64(face.normals, Float32Array)).normalize() : null,
      footprints: new Set((facts.footprints || []).map(function (fp) { return fp.path_id; })) };
  }

  // A finite detector can have a tilted or offset aperture. The world box alone would also admit a
  // vertex on a separate, coplanar mask. These are display vertices (rounded), never measurement data.
  function insideFace(u, point) {
    var d = point.clone().sub(u.uC.value), tol = 0.001; // mm, accommodates rounded trace vertices
    if (Math.abs(d.dot(u.uPlaneN.value)) > tol) return false;
    var x = d.dot(u.uU.value), y = d.dot(u.uV.value);
    return u.uDisc.value ? Math.hypot(x, y) <= u.uHalfU.value + tol :
      Math.abs(x) <= u.uHalfU.value + tol && Math.abs(y) <= u.uHalfV.value + tol;
  }

  function onPlane(sensor, p) {
    var lo = sensor.min, hi = sensor.max, tol = 0.001; // mm, covers scene rounding
    return p.x >= lo.x - tol && p.x <= hi.x + tol && p.y >= lo.y - tol && p.y <= hi.y + tol &&
      p.z >= lo.z - tol && p.z <= hi.z + tol &&
      (sensor.uniforms ? insideFace(sensor.uniforms, p) :
        !sensor.normal || Math.abs(p.dot(sensor.normal) - sensor.center.dot(sensor.normal)) <= tol);
  }

  // Keep targets and unconfirmed planes. Only drop an observation whose recorded footprint belongs solely to
  // hidden secondary runs. One beam can contain both a primary incident leg and a secondary transmitted leg.
  function secondaryOnly(sensor, byId) {
    var p = sensor.part;
    if (p.class !== 'OBSERVATION_PLANE' || p.sku || sensor.target || !sensor.footprints.size) return false;
    var hit = false, visible = false, point = new T.Vector3();
    sensor.footprints.forEach(function (id) {
      var b = byId.get(id);
      if (!b || visible) return;
      (b.runs || []).forEach(function (r) {
        if (!r.points || !r.points.some(function (p) { return onPlane(sensor, point.fromArray(p)); })) return;
        if (visibleRun(r)) visible = true;
        if (r.role === 'SECONDARY' || r.role === 'SECONDARY_PUPIL') hit = true;
      });
    });
    return hit && !visible;
  }

  Model.prototype.computeFrame = function () {
    var doc = this.doc;
    var cf = doc.camera_frame || {};
    var axis = v3(cf.axis || doc.main_axis || [1, 0, 0]).normalize();
    // The camera frame can follow the *mean illumination* of a wide-field objective. A single aligned image
    // plane gives us the actual bench axis even when every field in the result is on the same side of it.
    var folded = false, detector = null, objective = null;
    var byId = new Map(), planes = this.planeData = new Map(), active = this.activePlanes = new Set();
    var sided = this.sidedParts = [];
    var mirrors = this.mirrorGroups = new Map(Object.entries((doc.mirror_sides || {}).parts || {}));
    var readings = new Map();
    (doc.receivers || []).forEach(function (r) { readings.set(r.id, r); });
    (doc.beams || []).forEach(function (b) { byId.set(b.id, b); });
    doc.parts.forEach(function (p) {
      if (mirrors.has(p.id) || (p.facts && p.facts.mirror_facets && p.facts.mirror_facets.length) ||
          (p.surfaces || []).some(function (s) { return s.reflective_side; })) sided.push(p);
      if (p.class === 'MIRROR' || p.meshes.some(function (m) { return /^(mirror|splitter)_/.test(m.material); })) folded = true;
      // A camera housing, stop or screen body can coexist with its own observation.
      // Only the actual plane is a receiver; hardware never competes for its ID.
      if (/^(OBSERVATION|TARGET)_PLANE$/.test(p.class) || p.meshes.some(function (m) { return /^plane_/.test(m.material); })) {
        var sensor = planeData(p, readings.get(p.id));
        planes.set(p.id, sensor);
        if (!secondaryOnly(sensor, byId)) { active.add(p.id); detector = sensor; }
      }
      if (!objective && p.facts && p.facts.position_mm && p.meshes.some(function (m) { return m.material === 'optic_glass'; })) {
        objective = v3(p.facts.position_mm);
      }
    });
    // Never infer purpose from a part name or an aperture shape. Dedicated
    // targets, catalogued devices and a sole observation remain visible.
    var candidates = this.ambiguousScreens = new Set();
    if (folded) planes.forEach(function (plane, id) {
      var p = plane.part;
      if (p.class === 'OBSERVATION_PLANE' && !p.sku && !plane.target) candidates.add(id);
    });
    if (candidates.size < 2) candidates.clear();
    this.deferredScreens = !!(candidates.size && doc.identity && doc.identity.geometry_preview_only && !byId.size);
    if (this.deferredScreens) candidates.forEach(function (id) { active.delete(id); });
    var origin = null;
    if (!folded && active.size === 1 && detector.normal && objective) {
      var imagePos = detector.center, optical = imagePos.clone().sub(objective).normalize();
      if (optical.dot(axis) > 0.8 && Math.abs(detector.normal.dot(optical)) > 0.9999) {
        axis = optical; origin = imagePos;
      }
    }
    // a run's frame can lean a few degrees toward its beams; the bench stands on the design axes, so snap to the
    // nearest principal axis when the lean is small (one bench for preview and result)
    var best = [[1, 0, 0], [0, 1, 0], [0, 0, 1]].map(function (e) { return v3(e); })
      .map(function (e) { return e.multiplyScalar(e.dot(axis) < 0 ? -1 : 1); })
      .sort(function (p, q) { return q.dot(axis) - p.dot(axis); })[0];
    if (!origin && best.dot(axis) > Math.cos(12 * Math.PI / 180)) axis = best;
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
    var low = new T.Vector3(Infinity, Infinity, Infinity), high = new T.Vector3(-Infinity, -Infinity, -Infinity);
    // A turn can be present without a mirror mesh (e.g. an assembly design axis). The spatial envelope, not
    // the source-to-sensor projection or the total travel distance, sets the fog, clipping and table scale.
    var point = new T.Vector3(), delta = new T.Vector3(), minLift = Infinity;
    var exits = new Map(), misses = [], remote = this.remoteEnds = new Map();
    planes.forEach(function (sensor) {
      (sensor.reading.sampled_exits || []).forEach(function (id) { exits.set(id, sensor); });
    });
    function include(p) {
      minLift = Math.min(minLift, p.dot(lift));
      low.min(p); high.max(p);
    }
    (doc.beams || []).forEach(function (beam) {
      var exit = exits.get(beam.id);
      (beam.runs || []).forEach(function (r) {
        if (!visibleRun(r)) return;
        // The camera axis can bisect a right-angle prism: both legs then project forward. Compare
        // neighbouring nonzero legs of the same chief ray (a turn over 60 degrees), never separate
        // field inputs or marginal rays of a wide-field objective.
        var previous = null;
        r.points.forEach(function (p, i) {
          if (!folded && i && r.role !== 'PUPIL') {
            delta.fromArray(p).sub(point);
            if (delta.lengthSq() > 1e-10) {
              delta.normalize();
              if (delta.dot(axis) < 0.1 || (previous && delta.dot(previous) < 0.5)) folded = true;
              if (!previous) previous = new T.Vector3();
              previous.copy(delta);
            }
          }
          point.fromArray(p);
          // An escaped sample can end at a recorded crossing of the infinite plane. Only
          // defer an unambiguous final vertex outside its finite box, never a bend or a pupil.
          if (exit && exit.normal && exit.face && beam.runs.length === 1 && r.role === 'PRIMARY' &&
              i === r.points.length - 1 && Math.abs(point.dot(exit.normal) - exit.center.dot(exit.normal)) <= 0.001 &&
              !onPlane(exit, point)) {
            misses.push({ id: beam.id, point: point.clone() });
          } else include(point);
        });
      });
    });
    var self = this;
    this.sources = [];
    this.planes = [];
    this.sensors = [];
    this.optics = [];
    this.surfaces = {};
    this.members = [];
    var minAx = Infinity, maxAx = -Infinity, maxLat = 0;
    var liftSpan = new T.Vector3(Math.abs(lift.x), Math.abs(lift.y), Math.abs(lift.z));
    doc.parts.forEach(function (p) {
      if (planes.has(p.id) && !active.has(p.id)) return;
      var bmin = v3(p.bounds.min_mm), bmax = v3(p.bounds.max_mm);
      low.min(bmin); high.max(bmax);
      var c = bmin.clone().add(bmax).multiplyScalar(0.5);
      var pos = p.facts && p.facts.position_mm ? v3(p.facts.position_mm) : c.clone();
      var entry = { part: p, center: c, pos: pos, min: bmin, max: bmax, size: bmax.clone().sub(bmin) };
      [bmin, bmax].forEach(function (b) {
        minAx = Math.min(minAx, b.dot(axis)); maxAx = Math.max(maxAx, b.dot(axis));
      });
      minLift = Math.min(minLift, c.dot(lift) - entry.size.dot(liftSpan) / 2);
      var mats = {};
      p.meshes.forEach(function (m) { mats[m.material] = true; });
      if (p.class === 'SOURCE' || mats.source_emitter) self.sources.push(entry);
      else if (active.has(p.id)) self.planes.push(entry);
      else if (mats.optic_glass) self.optics.push(entry);
      if (folded && (mats.thin_lens || mats.optic_glass || mats.mirror_face || mats.splitter_face)) {
        maxLat = Math.max(maxLat, (p.facts && p.facts.diameter_mm || entry.size.dot(liftSpan)) / 2);
      } else if (mats.optic_glass) {
        var lat = Math.max(Math.abs(entry.size.dot(side)), Math.abs(entry.size.dot(lift))) / 2;
        maxLat = Math.max(maxLat, lat);
      }
    });
    var axStart = minAx, axEnd = maxAx;
    if (this.sources.length) axStart = Math.min.apply(null, this.sources.map(function (s) { return s.pos.dot(axis); }));
    this.planes.sort(function (a, b) { return a.center.dot(axis) - b.center.dot(axis); });
    // The camera's axis, part names, drawing order and which masks are visible have no bearing on
    // the receiver's identity. Multiple targets stay peers until the viewer chooses one by ID.
    this.receivers = Array.from(planes.values()).sort(function (a, b) {
      if (a.target !== b.target) return a.target ? -1 : 1;
      return a.part.id < b.part.id ? -1 : a.part.id > b.part.id ? 1 : 0;
    });
    var targets = this.receivers.filter(function (r) { return r.target; });
    this.autoPlane = targets.length === 1 ? targets[0] : planes.size === 1 ? this.receivers[0] : null;
    this.image = this.autoPlane;
    this.planeId = null;   // explicit choice; null follows the design
    this.onlyPlane = false;
    this.previewMode = 'all';
    this.previewPath = null;
    if (this.image) axEnd = this.image.center.dot(axis);
    // Use the same reference for every miss, independent of beam order. Keep ordinary
    // spill in frame. A remote miss still belongs to the drawn path and the explicit wide fit.
    var fullLength;
    if (misses.length) {
      var mid = low.clone().lerp(high, 0.5), limit = 2 * Math.max(low.distanceTo(high), 1);
      var allLow = low.clone(), allHigh = high.clone();
      misses.forEach(function (end) {
        allLow.min(end.point); allHigh.max(end.point);
        if (folded && end.point.distanceTo(mid) > limit) remote.set(end.id, end.point);
        else include(end.point);
      });
      if (remote.size) fullLength = allLow.distanceTo(allHigh);
    }
    if (!maxLat) {
      var span = v3(fb.size_mm).length();
      if (remote.size) span = Math.min(span, low.distanceTo(high));
      maxLat = Math.max(span * 0.1, 1);
    }
    var length = Math.max(folded ? low.distanceTo(high) : axEnd - axStart, maxLat * 2, 1);
    // the bench centre: on the optical axis line through the focus centre, midway from the sources to the image
    var center = origin || v3(fb.min_mm).add(v3(fb.max_mm)).multiplyScalar(0.5);
    var axisPoint = folded ? low.clone().add(high).multiplyScalar(0.5) :
      center.clone().addScaledVector(axis, (axStart + axEnd) / 2 - center.dot(axis));
    this.frame = {
      axis: axis, side: side, lift: lift, center: axisPoint, length: length, radius: maxLat, folded: folded,
      axStart: axStart, axEnd: axEnd, floor: minLift - maxLat * 1.15, fullLength: fullLength,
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

  // Use the same observation set for placement, framing and traced light.
  function showPart(model, part) {
    return part.class !== 'OBSERVATION_PLANE' || model.activePlanes.has(part.id);
  }

  Model.prototype.buildBench = function () {
    var f = this.frame, U = this.stage.U, TH = this.stage.TH, self = this;
    var a = f.axis, s = f.side, l = f.lift, R = f.radius, L = f.length;
    var steel = hardwareBatch(), black = hardwareBatch(), bright = hardwareBatch();
    var bounds = this.benchBounds = [], marks = this.benchMarks = [], first = this.group.children.length;
    var parts = this.doc.parts.filter(function (p) { return showPart(self, p); }), supported = /^(optic_glass|thin_lens|mirror_face|filter_face|splitter_face|polarization_plane|attenuator_plane|faraday_plane|grating_face)$/;
    function at(p, dir, amount) { return p.clone().addScaledVector(dir, amount); }
    function level(p, z) { return at(p, l, z - p.dot(l)); }
    function center(p) { return v3(p.bounds.min_mm).add(v3(p.bounds.max_mm)).multiplyScalar(0.5); }
    // Look at the real transverse displacement, including parallel, separate
    // source paths. A single rail is credible only if all its feet sit on it.
    var straight = !f.folded && f.axEnd > f.axStart && !parts.some(function (p) {
      var point = center(p);
      return Math.abs(point.dot(s) - f.center.dot(s)) > R * 0.085;
    });
    var floorC = level(f.center, f.floor);
    this.floorU = merge(U, {
      uLightCol: { value: new T.Vector3(1.0, 0.85, 0.6) }, uStraight: { value: straight ? 1 : 0 },
      uPitch: { value: clamp(25, L / 32, L / 13) },
      uAxStart: { value: f.axStart }, uAxEnd: { value: f.axEnd }, uBeamW: { value: R * 0.9 }, uLight: { value: 0 }
    });
    var floor = new T.Mesh(quadGeometry(floorC, a.clone().multiplyScalar(L * 14), s.clone().multiplyScalar(L * 14)),
      shader(this.floorU, WORLD_V, FLOOR_F, { side: T.DoubleSide }));
    this.add(floor, -50);

    var shadowPos = [], patch = [], uv = [], indices = [], placingScreens = false;
    function shadow(c, u, v, x, y, blur, opacity) {
      var start = shadowPos.length / 3, base = level(c, f.floor);
      for (var i = 0; i < 4; i++) {
        var du = (i & 1 ? 1 : -1) * (x + blur), dv = (i & 2 ? 1 : -1) * (y + blur);
        var p = at(base, u, du).addScaledVector(v, dv);
        shadowPos.push(p.x, p.y, p.z);
        patch.push(x / blur, y / blur, placingScreens ? -opacity : opacity);
        uv.push(du / blur, dv / blur);
      }
      indices.push(start, start + 1, start + 2, start + 2, start + 1, start + 3);
    }

    // The narrow dovetail sits on two steps. Leave the sides dark and carry
    // the satin finish on the upper land between the two recessed grooves.
    var railTop = f.floor;
    if (straight) {
      var left = f.axStart - R * 0.76, right = f.axEnd + R * 0.60;
      this.sources.forEach(function (src) { left = Math.min(left, 2 * src.center.dot(a) - src.pos.dot(a) - R * 0.4); });
      var half = (right - left) / 2, rc = level(this.onAxis((left + right) / 2), f.floor);
      var section = clamp(L / 27, R, 2.05 * R);
      function rail(z, h, w, y, mat) {
        mat.box(at(rc, l, R * (z + h / 2)).addScaledVector(s, y * section), a, s, l, half, w * section, R * h / 2);
      }
      rail(0, 0.048, 0.225, 0, black);
      rail(0.048, 0.065, 0.182, 0, black);
      rail(0.113, 0.045, 0.228, 0, black);
      rail(0.158, 0.012, 0.142, 0, steel);
      [-1, 1].forEach(function (k) {
        rail(0.158, 0.012, 0.023, 0.202 * k, black);
        var end = at(rc, a, k * half);
        bounds.push(at(end, s, 0.235 * section), at(end, s, -0.235 * section));
      });
      railTop += R * 0.17;
      shadow(rc, a, s, half, section * 0.215, R * 0.19, 0.58);
      shadow(at(rc, s, -R * 0.13), a, s, half, section * 0.22, R * 0.67, 0.24);
      [0.20, 0.35, 0.50, 0.65, 0.80].forEach(function (u) {
        marks.push(level(self.onAxis(left + (right - left) * u), railTop));
      });
    }

    // A slotted foot, post holder with a radial lock and a telescoping shaft.
    // Keep the head at the requested world position even on a folded path.
    function post(head, size) {
      var foot = level(head, railTop), height = head.dot(l) - railTop;
      var r = Math.min(size, height * 0.90);
      if (!(r > 0)) return;
      var x = r * 0.27, y = r * 0.40, h = r * 0.12;
      black.box(at(foot, l, h * 0.48), a, s, l, x, y, h * 0.48);
      black.box(at(foot, l, h * 0.98), a, s, l, x * 0.94, y * 0.95, h * 0.12);
      [-1, 1].forEach(function (k) {
        var hole = at(foot, s, y * 0.73 * k);
        steel.shaft(hole, l, h * 1.1, h * 1.32, r * 0.052, 0, 12);
        black.shaft(hole, l, h * 1.32, h * 1.34, r * 0.028, 0, 6);
        bounds.push(at(foot, s, k * y));
      });
      var z = height * 0.50;
      black.shaft(foot, l, h, z, r * 0.191, r * 0.021);
      black.shaft(foot, l, z, z + r * 0.050, r * 0.164, r * 0.010);
      bright.shaft(foot, l, z + r * 0.05, height, r * 0.116, r * 0.008);
      black.shaft(foot, l, height - r * 0.075, height, r * 0.147, r * 0.015);
      var lock = at(foot, l, z - r * 0.132);
      steel.shaft(lock, s, r * 0.16, r * 0.282, r * 0.049, 0, 12);
      bright.shaft(lock, s, r * 0.230, r * 0.302, r * 0.080, r * 0.010, 16);
      black.shaft(lock, s, r * 0.302, r * 0.304, r * 0.034, 0, 6);
      if (!straight) {
        marks.push(at(foot, l, z * 0.5 + height * 0.5).addScaledVector(s, r * 0.116));
        shadow(foot, a, s, x, y, r * 0.23, 0.60);
      }
      var cast = at(foot, a, 0.14 * height).addScaledVector(s, -0.18 * height);
      shadow(cast, a, s, r * 0.20, r * 0.25, r * 0.74, 0.28);
    }

    // Use the edge meshes to locate the bottoms of compound objective members.
    // A vertex position on a curved face can be several millimetres from its rim.
    function cradle(edges) {
      var pads = [], bottom = Infinity, low = Infinity, high = -Infinity;
      edges.forEach(function (edge) {
        var points = b64(edge.positions, Float32Array), p = new T.Vector3();
        var xmin = Infinity, xmax = -Infinity, zmin = Infinity, ymin = Infinity, ymax = -Infinity;
        for (var i = 0; i < points.length; i += 3) {
          p.fromArray(points, i);
          var x = p.dot(a), y = p.dot(s);
          xmin = Math.min(xmin, x); xmax = Math.max(xmax, x);
          ymin = Math.min(ymin, y); ymax = Math.max(ymax, y); zmin = Math.min(zmin, p.dot(l));
        }
        if (!(xmax >= xmin)) return;
        low = Math.min(low, xmin); high = Math.max(high, xmax); bottom = Math.min(bottom, zmin);
        pads.push({ x: (xmin + xmax) / 2, y: (ymin + ymax) / 2, z: zmin, half: (xmax - xmin) / 2 });
      });
      if (!pads.length) return;
      var top = bottom - 0.065 * R, half = (high - low) / 2;
      var base = a.clone().multiplyScalar((low + high) / 2).addScaledVector(s, pads[0].y).addScaledVector(l, top);
      pads.forEach(function (pad) {
        var c = at(base, a, pad.x - base.dot(a)).addScaledVector(s, pad.y - pads[0].y);
        var h = pad.z - top, x = clamp(pad.half * 0.61, R * 0.023, R * 0.10);
        black.box(at(c, l, h / 2), a, s, l, x, R * 0.108, h / 2);
        steel.box(at(c, l, h - R * 0.011), a, s, l, x * 1.08, R * 0.134, R * 0.013);
      });
      black.box(at(base, l, -R * 0.038), a, s, l, half, R * 0.171, R * 0.038);
      steel.box(at(base, l, -R * 0.084), a, s, l, half, R * 0.136, R * 0.008);
      (half > R * 0.72 ? [-0.64, 0.64] : [0]).forEach(function (k) {
        post(at(base, a, k * half).addScaledVector(l, -R * 0.092), 0.92 * R);
      });
      shadow(base, a, s, half, R * 0.44, R * 1.12, 0.31);
    }

    // Imported prisms may have a triangulated face at any angle to the beam.
    // Fit a recessed seat to the convex hull of the actual lowest vertices.
    function prismSeat(p) {
      var bottom = Infinity, pts = [], v = l.clone().cross(a), eps = R * 1e-5;
      p.meshes.forEach(function (mesh) {
        if (mesh.material !== 'optic_glass') return;
        var data = b64(mesh.positions, Float32Array), q = new T.Vector3();
        for (var i = 0; i < data.length; i += 3) {
          q.fromArray(data, i);
          var z = q.dot(l);
          if (z > bottom + eps) continue;
          if (z < bottom - eps) pts.length = 0;
          bottom = Math.min(bottom, z);
          pts.push({ x: q.dot(a), y: q.dot(v), z: z });
        }
      });
      if (!pts.length) return;
      pts = pts.filter(function (q) { return q.z <= bottom + eps; })
        .sort(function (u, w) { return u.x - w.x || u.y - w.y; });
      function chain(points) {
        var edge = [];
        points.forEach(function (q) {
          while (edge.length >= 2) {
            var u = edge[edge.length - 2], w = edge[edge.length - 1];
            if ((w.x - u.x) * (q.y - u.y) - (w.y - u.y) * (q.x - u.x) > eps * eps) break;
            edge.pop();
          }
          edge.push(q);
        });
        edge.pop();
        return edge;
      }
      var hull = pts.length === 1 ? pts : chain(pts).concat(chain(pts.reverse()));
      var c = new T.Vector3();
      var rim = hull.map(function (q) {
        var point = a.clone().multiplyScalar(q.x).addScaledVector(v, q.y).addScaledVector(l, bottom);
        c.add(point);
        return point;
      });
      c.multiplyScalar(1 / rim.length);
      if (rim.length < 3) {
        // A tilted prism touches the bench plane along an edge or at a point.
        black.shaft(c, l, -R * 0.065, 0, R * 0.19, R * 0.01);
        post(at(c, l, -R * 0.065), R * 0.85);
        return;
      }
      var r = R;
      rim.forEach(function (q, i) {
        var outward = rim[(i + 1) % rim.length].clone().sub(q).cross(l).normalize();
        r = Math.min(r, 2.3 * outward.dot(q.clone().sub(c)));
      });
      function layer(finish, inset, z, thickness) {
        finish.plate(rim.map(function (q) {
          return q.clone().lerp(c, inset).addScaledVector(l, -r * z);
        }), l, r * thickness);
      }
      // A thin bond line keeps the metal clear of the transparent glass face.
      layer(black, 0.095, 0.002, 0.023);
      layer(bright, 0.025, 0.025, 0.022);
      layer(black, 0.044, 0.047, 0.068);
      post(at(c, l, -0.115 * r), 0.95 * r);
      shadow(c, a, s, r * 0.57, r * 0.46, r * 0.95, 0.28);
    }

    // A retaining ring outside a round clear aperture, aligned with the face
    // normal, leaves both sight lines open (including non-absorbing probes).
    function mount(p) {
      if (p.class === 'PRISM' || (p.facts && p.facts.optical_role === 'prism')) { prismSeat(p); return; }
      var face = p.meshes.find(function (m) { return supported.test(m.material) || /^plane_/.test(m.material); }) ||
        p.meshes.find(function (m) { return m.material === 'stop_plate'; });
      if (!face) return;
      var edges = p.meshes.filter(function (m) { return m.material === 'optic_edge' && !m.surface; });
      if (edges.length > 1) { cradle(edges); return; }
      var c = center(p), dims = v3(p.bounds.max_mm).sub(v3(p.bounds.min_mm));
      var n = face.normals ? v3(b64(face.normals, Float32Array)).normalize() : a;
      var upright = n.lengthSq() > 0 && Math.abs(n.dot(l)) < 0.01;
      var b = new T.Vector3().crossVectors(n, l).normalize();
      var hv = (Math.abs(l.x) * dims.x + Math.abs(l.y) * dims.y + Math.abs(l.z) * dims.z) / 2;
      var radius = p.facts && p.facts.diameter_mm ? p.facts.diameter_mm / 2 : hv;
      if (edges.length && upright) {
        // Single powered lenses have asymmetric sags. Centre the band on the
        // cylindrical edge itself instead of the bounding box of both faces.
        var pts = b64(edges[0].positions, Float32Array), pnt = new T.Vector3();
        var lo = Infinity, hi = -Infinity;
        for (var i = 0; i < pts.length; i += 3) {
          var d0 = pnt.fromArray(pts, i).dot(n);
          lo = Math.min(lo, d0); hi = Math.max(hi, d0);
        }
        if (hi >= lo) c.addScaledVector(n, (lo + hi) / 2 - c.dot(n));
      }
      var vertices = b64(face.positions, Float32Array);
      var disc = upright && radius > 0 && (edges.length || vertices.length > 36);
      var r = clamp(radius, 0.72 * R, 1.12 * R);
      if (disc) {
        var d = radius * 0.077, inner = radius * 0.997, outer = radius + r * 0.060;
        black.turn(c, n, [[-d, inner], [-d, outer - 0.18 * d], [-d * 0.82, outer],
          [d * 0.82, outer], [d, outer - 0.18 * d], [d, inner], [-d, inner]], 56);
        steel.turn(c, n, [[d * 0.39, outer], [d * 0.44, outer + r * 0.007],
          [d * 0.61, outer + r * 0.007], [d * 0.66, outer]], 56);
        hv = outer;
      }
      var foot = at(c, l, -hv);
      if (/^plane_/.test(face.material) && vertices.length === 12) {
        // Sensor corners encode the roll angle. A world-aligned backing block
        // can obscure a rotated or transmissive receiver.
        var start = v3(vertices);
        var u = new T.Vector3().fromArray(vertices, 3).sub(start);
        var v = new T.Vector3().fromArray(vertices, 9).sub(start);
        var hu = u.length() / 2, hh = v.length() / 2, t = Math.min(hu, hh) * 0.05;
        c = start.addScaledVector(u, 0.5).addScaledVector(v, 0.5);
        u.normalize(); v.normalize();
        [-1, 1].forEach(function (k) {
          black.box(at(c, u, k * (hu + t)), u, v, n, t, hh + 2 * t, 2 * t);
          black.box(at(c, v, k * (hh + t)), u, v, n, hu, t, 2 * t);
        });
        foot = Math.abs(u.dot(l)) > Math.abs(v.dot(l)) ? at(c, u, -Math.sign(u.dot(l)) * (hu + 2 * t)) :
          at(c, v, -Math.sign(v.dot(l)) * (hh + 2 * t));
      }
      black.box(foot, upright ? n : a, upright ? b : s, l, r * 0.11, r * 0.18, r * 0.052);
      post(at(foot, l, -0.052 * r), r);
      shadow(at(c, a, 0.22 * R).addScaledVector(s, -0.26 * R), upright ? n : a, upright ? b : s,
        r * 0.06, r * 0.48, r * 0.89, 0.32);
    }
    var pending = [];
    parts.forEach(function (p) {
      if (self.ambiguousScreens.has(p.id)) pending.push(p);
      else mount(p);
    });

    // Co-located wavelengths share a physical barrel. A fan of field angles
    // uses a common rear yoke, so a new wavelength never adds a row of posts.
    var emitters = [];
    this.sources.forEach(function (src) {
      var dir = src.pos.clone().sub(src.center), len = dir.length();
      var mesh = src.part.meshes.find(function (m) { return m.material === 'source_emitter'; });
      if (!mesh || !(len > 0)) return;
      dir.normalize();
      var points = b64(mesh.positions, Float32Array);
      if (points.length <= 72) {
        // The engine also supplies rectangular emitter plates. Retain their
        // cross-section and put the support under the existing plate.
        var drop = (Math.abs(l.x) * src.size.x + Math.abs(l.y) * src.size.y + Math.abs(l.z) * src.size.z) / 2;
        post(at(src.center, l, -drop), R * 0.78);
        return;
      }
      var edge = v3(points).sub(src.center);
      var r = edge.addScaledVector(dir, -edge.dot(dir)).length();
      if (!(r > 0) || emitters.some(function (q) { return q.c.distanceTo(src.center) < r * 0.12; })) return;
      var c = src.center, t = Math.min(r, len);
      var shell = Math.max(r * 1.045, Math.min(len * 0.66, 0.145 * R));
      black.shaft(c, dir, -len - t * 0.03, -len + t * 0.39, shell * 1.06, t * 0.046, 28);
      steel.shaft(c, dir, -len + t * 0.39, -len + t * 0.52, shell, t * 0.018, 28);
      black.shaft(c, dir, -len + t * 0.52, len - t * 0.30, shell * 0.97, t * 0.04, 28);
      steel.shaft(c, dir, len - t * 0.30, len - t * 0.12, shell, t * 0.024, 28);
      emitters.push({ c: c, rear: at(c, dir, -len + t * 0.18), r: shell });
    });
    emitters.sort(function (x, y) { return x.c.dot(l) - y.c.dot(l); });
    emitters.forEach(function (q, i) {
      var prev = emitters[i - 1], arm = prev && q.rear.clone().sub(prev.rear);
      if (arm && arm.dot(l) > 0.5 * arm.length() && arm.length() < q.r * 6 && Math.abs(arm.dot(s)) < q.r) {
        black.shaft(prev.rear, arm.clone().normalize(), 0, arm.length(), q.r * 0.45, 0, 16);
      } else {
        post(at(q.rear, l, -q.r * 0.955), clamp(q.r * 3.4, R * 0.79, R));
      }
      shadow(q.c, a, s, q.r, q.r * 0.45, 0.75 * R, 0.18);
    });

    var key = l.clone().multiplyScalar(0.8).addScaledVector(s, 0.45).addScaledVector(a, -0.4).normalize();
    function finish(batch, tint) {
      var geo = batch.geometry();
      if (!geo) return;
      var mat = shader(merge(U, { uColor: tint, uKey: { value: key } }), WORLD_V, METAL_F);
      if (placingScreens) {
        mat.uniforms.uPlacement = self.receiverFade;
        mat.transparent = true; mat.forceSinglePass = true;
      } else if (batch === steel && straight) {
        mat.defines.RAIL_SCALE = 1;
        mat.uniforms.uRail = { value: new T.Vector3(left, railTop, section * 0.142) };
      }
      self.add(new T.Mesh(geo, mat));
    }
    finish(steel, TH.metal); finish(black, TH.metalDark); finish(bright, TH.metalAccent);
    if (pending.length) {
      placingScreens = true;
      steel = hardwareBatch(); black = hardwareBatch(); bright = hardwareBatch();
      pending.forEach(mount);
      finish(steel, TH.metal); finish(black, TH.metalDark); finish(bright, TH.metalAccent);
    }
    if (indices.length) {
      var patches = new T.BufferGeometry();
      patches.setAttribute('position', new T.Float32BufferAttribute(shadowPos, 3));
      patches.setAttribute('patchSize', new T.Float32BufferAttribute(patch, 3));
      patches.setAttribute('uv', new T.Float32BufferAttribute(uv, 2));
      patches.setIndex(indices);
      var contact = shader(merge(U, { uPlacement: self.receiverFade }), CONTACT_V, CONTACT_F, { transparent: true });
      // A whole pixel of slope bias can lift the floor shadow through a thin
      // rail when the adaptive renderer reduces the drawing buffer.
      contact.polygonOffset = true; contact.polygonOffsetFactor = -0.25; contact.polygonOffsetUnits = -1;
      contact.forceSinglePass = true;
      this.add(new T.Mesh(patches, contact), -40);
    }
    this.benchOnly = this.benchOnly.concat(this.group.children.slice(first));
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
    // Measure each closed wall along its own axis, also for tilted plates.
    // A substrate starts with its back face. A generated edge wall starts
    // with a pair of vertices on opposite ends of the same radial normal.
    var rims = {}, screens = [];
    function ground(m, geo, surface) {
      var plate = m.material === 'mirror_substrate' || m.material === 'optic_substrate';
      var rim = m.material === 'optic_rim' || m.material === 'aperture_outline';
      var backing = m.material === 'mirror_substrate' || !!(rim && surface && surface.role === 'REFLECT');
      if (rim && rims[backing]) return rims[backing];
      var pos = geo.attributes.position, norm = geo.attributes.normal, dir = new T.Vector3(), tmp = new T.Vector3();
      if (plate) dir.fromBufferAttribute(norm, 0).normalize();
      else if (!rim && !m.surface && pos.count >= 8 &&
          tmp.fromBufferAttribute(norm, 0).dot(dir.fromBufferAttribute(norm, 1)) > 0.999) {
        dir.fromBufferAttribute(pos, 1).sub(tmp.fromBufferAttribute(pos, 0)).normalize();
      } else dir.set(0, 0, 0);
      var lo = 0, hi = 0;
      if (dir.lengthSq()) {
        lo = hi = tmp.fromBufferAttribute(pos, 0).dot(dir);
        for (var i = 1; i < pos.count; i++) {
          var x = tmp.fromBufferAttribute(pos, i).dot(dir);
          lo = Math.min(lo, x); hi = Math.max(hi, x);
        }
      }
      var mat = shader(merge(U, {
        uKey: { value: key }, uBacking: { value: backing ? 1 : 0 }, uBand: { value: rim ? 0.75 : 1 },
        uWallN: { value: dir }, uMid: { value: (hi + lo) * 0.5 }, uSpan: { value: hi - lo > 1e-5 ? 2 / (hi - lo) : 0 },
        uPlate: { value: plate ? 1 : 0 }
      }), WORLD_V, EDGE_F, { transparent: !backing, depthWrite: backing });
      mat.forceSinglePass = rim || !dir.lengthSq();
      if (rim) rims[backing] = mat;
      self.disposables.push(mat);
      return mat;
    }
    function polished(m, geo, surface, prism) {
      var finish = m.finish || {}, ior = finish.ior || 1.52, mirror = m.material === 'mirror_face';
      var coat = surface && surface.coating_kind, ar = coat === 'ANTI_REFLECTION';
      var tint = clamp((finish.tint || 0) * 3.3, 0, 0.95);
      if (m.material === 'thin_lens') tint *= 0.33;
      var rgb = coat === 'NEUTRAL_DENSITY' ? [0.26, 0.35, 0.43] : m.rgb;
      var base = (ior - 1) / (ior + 1);
      geo.computeBoundingSphere();
      var r = Math.max(geo.boundingSphere.radius, 1e-5);
      var u = merge(U, {
        uFaceC: { value: geo.boundingSphere.center }, uInvR: { value: 1 / r }, uMirror: { value: mirror ? 1 : 0 },
        uReflect: { value: clamp(0.7 + 7 * base * base, 0.8, 1.22) * (ar ? 0.88 : 1) },
        uCoat: { value: color(rgb || [0.58, 0.81, 0.94]) }, uTint: { value: tint },
        uDepth: { value: prism ? 1 : Math.min((finish.thickness_mm || 0) / r, 1) }, uPrism: { value: prism ? 1 : 0 },
        uLevel: { value: m.material === 'optic_glass' && m.alpha < 0.2 ? 0.4 : 1 }
      });
      var mat = shader(u, WORLD_V, GLASS_F, { transparent: !mirror, depthWrite: mirror });
      // At grazing incidence the back of a curved interface can overlap its
      // front. Draw back first to avoid alternating triangle bands in profile.
      if (!surface || surface.radius_mm || surface.aspheric_coefficients || surface.odd_aspheric_coefficients) mat.forceSinglePass = false;
      self.disposables.push(mat);
      return mat;
    }
    // face rims (where a face meets its edge) glint, quieter than the glass between them; the barrel's own outline
    // (no surface) bounds the edge band
    var TH = this.stage.TH;
    this.lineU = merge(U, { uColor: TH.line, uAlpha: TH.lineA });
    var lineMat = shader(this.lineU, LINE_V, LINE_F, { light: true });
    this.faintLineU = merge(U, { uColor: TH.lineFaint, uAlpha: { value: 0.10 } });
    var faintMat = shader(this.faintLineU, LINE_V, LINE_F, { light: true });
    this.barrelLineU = merge(U, { uColor: TH.lineBarrel, uAlpha: TH.barrelA });
    var barrelMat = shader(this.barrelLineU, LINE_V, LINE_F, { light: true });
    var facetMat = shader(merge(U, { uColor: TH.line, uAlpha: { value: 0.52 } }), LINE_V, LINE_F, { light: true });
    this.disposables.push(lineMat, faintMat, barrelMat, facetMat);
    this.srcU = merge(U, { uColor: { value: new T.Vector3(1.0, 0.75, 0.4) }, uLevel: { value: 0.5 } });

    this.doc.parts.forEach(function (p) {
      if (!showPart(self, p)) return;
      var receiver = self.planeData.get(p.id);
      var surfaces = {}, prism = p.class === 'PRISM' || (p.facts && p.facts.optical_role === 'prism');
      (p.surfaces || []).forEach(function (s) { surfaces[s.surface_id] = s; });
      p.meshes.forEach(function (m) {
        var surface = surfaces[m.surface];
        var geo = new T.BufferGeometry();
        var pos = b64(m.positions, Float32Array);
        geo.setAttribute('position', new T.BufferAttribute(pos, 3));
        geo.setIndex(new T.BufferAttribute(b64(m.indices, Uint32Array), 1));
        if (m.normals) geo.setAttribute('normal', new T.BufferAttribute(b64(m.normals, Float32Array), 3));
        else geo.computeVertexNormals();
        var mat = null, order = 0;
        if (m.material === 'optic_glass') {
          mat = polished(m, geo, surface, prism); order = 10;
          geo.computeBoundingBox();
          var bb = geo.boundingBox, c = bb.getCenter(new T.Vector3()), sz = bb.getSize(new T.Vector3());
          var rad = Math.max(Math.abs(sz.dot(f.side)), Math.abs(sz.dot(f.lift))) / 2;
          if (m.surface) self.surfaces[p.id + '/' + m.surface] = { id: m.surface, part: p.id, center: c, axial: c.dot(f.axis), radius: rad };
        } else if (m.material === 'optic_substrate' || m.material === 'optic_edge' || m.material === 'mirror_substrate' ||
          m.material === 'optic_rim' || m.material === 'aperture_outline') {
          mat = ground(m, geo, surface); order = 10;
        } else if (m.material === 'stop_plate') {
          geo.computeBoundingSphere();
          var r = Math.max(geo.boundingSphere.radius, 1e-5);
          var hole = surface && surface.clear_radius_mm && !surface.aperture_center_mm ? surface.clear_radius_mm / r : -1;
          mat = shader(merge(U, { uFaceC: { value: geo.boundingSphere.center }, uInvR: { value: 1 / r },
            uHole: { value: hole } }), WORLD_V, STOP_F);
          self.disposables.push(mat);
        } else if (m.material === 'mirror_face' || /^(thin_lens|filter_face|splitter_face)$/.test(m.material) ||
          (m.finish && m.finish.transmission > 0)) {
          mat = polished(m, geo, surface, prism); order = 10;
        } else if (m.material === 'source_emitter') {
          var origin = v3(p.bounds.min_mm).add(v3(p.bounds.max_mm)).multiplyScalar(0.5);
          var aim = p.facts && p.facts.position_mm ? v3(p.facts.position_mm).sub(origin) : f.axis;
          mat = shader(merge(self.srcU, { uEmitDir: { value: aim.lengthSq() ? aim.normalize() : f.axis } }), WORLD_V, EMIT_F);
          self.disposables.push(mat); order = 1;
        } else if (/^plane_/.test(m.material)) {
          mat = self.sensorMaterial(p, geo);
          screens.push({ facts: p.facts || {}, mat: mat });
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
        if (receiver) receiver.drawables.push(mesh);
        if (m.material === 'source_emitter') self.benchOnly.push(mesh);
      });
      var marker = markerOnly(p);
      (p.outlines || []).forEach(function (o) {
        var pts = b64(o.points, Float32Array), sides = b64(o.sides, Float32Array), feat = b64(o.feature, Uint8Array);
        var geo = new T.BufferGeometry();
        geo.setAttribute('position', new T.BufferAttribute(new Float32Array(pts.length), 3).setUsage(DYNAMIC_DRAW));
        var line = new T.LineSegments(geo, o.faint ? faintMat : prism ? facetMat : o.surface ? lineMat : barrelMat);
        line.frustumCulled = false;
        line.renderOrder = 11;
        self.disposables.push(geo);
        self.group.add(line);
        if (receiver) receiver.drawables.push(line);
        if (marker) self.benchOnly.push(line);
        self.outlines.push({ line: line, points: pts, normals: sides, feature: feat });
      });
    });
    markThroughPlanes(this.doc, screens);
    // members per optic for the director and the change locator
    this.optics.forEach(function (o) { self.members = self.members.concat(self.membersOf(o)); });
    this.members.sort(function (x, y) { return x.axial - y.axial; });
    var surfList = Object.keys(this.surfaces).map(function (k) { return self.surfaces[k]; });
    surfList.sort(function (x, y) { return x.axial - y.axial; });
    this.surfaceList = surfList;
  };

  // Only a measured pass-through is transparent. A non-absorbing target can
  // also be the final screen of a folded path, or one of several outputs.
  function markThroughPlanes(doc, screens) {
    if (screens.length < 2 || !screens.some(function (face) { return face.facts.absorbing_extent === 'NONE'; })) return;
    var point = new T.Vector3();
    (doc.beams || []).forEach(function (beam) {
      if (!beam.id) return;
      var faces = screens.filter(function (face) {
        return (face.facts.footprints || []).some(function (fp) { return fp.path_id === beam.id; });
      });
      if (!faces.length) return;
      (beam.runs || []).forEach(function (run) {
        if (run.role !== 'PRIMARY' || !run.points) return;
        var hits = new Map(), last = -1;
        run.points.forEach(function (p, i) {
          if (!i) return;
          faces.forEach(function (face) {
            if (insideFace(face.mat.uniforms, point.fromArray(p))) { hits.set(face, i); last = i; }
          });
        });
        hits.forEach(function (i, face) {
          if (i === last) face.terminal = true;
          else face.through = true;
        });
      });
    });
    screens.forEach(function (face) {
      if (!face.through || face.terminal || face.facts.absorbing_extent !== 'NONE') return;
      face.mat.uniforms.uProbe.value = 1;
      face.mat.transparent = true;
      face.mat.depthWrite = false;
    });
  }

  Model.prototype.sensorMaterial = function (p, geo) {
    var U = this.stage.U;
    // The engine emits either a disc fan (centre and perimeter) or the four
    // corners of a rectangle. Its footprints sit above the plane, outside it.
    var a = geo.attributes.position, disc = a.count > 4;
    var c = new T.Vector3().fromBufferAttribute(a, 0);
    var n = new T.Vector3().fromBufferAttribute(geo.attributes.normal, 0).normalize();
    var u = new T.Vector3().fromBufferAttribute(a, 1).sub(c);
    var v = new T.Vector3().crossVectors(n, u);
    if (!disc) {
      v.fromBufferAttribute(a, 3).sub(c).multiplyScalar(0.5);
      c.add(u.multiplyScalar(0.5)).add(v);
    }
    var hu = Math.max(u.length(), 1e-5), hv = Math.max(v.length(), 1e-5);
    var spots = [], cols = [];
    for (var i = 0; i < MAX_SPOTS; i++) { spots.push(new T.Vector3()); cols.push(new T.Vector3()); }
    this.sensorU = merge(U, {
      uU: { value: u.normalize() }, uV: { value: v.normalize() }, uC: { value: c }, uProbe: { value: 0 },
      uHalfU: { value: hu }, uHalfV: { value: hv }, uPlaneN: { value: n }, uDisc: { value: disc ? 1 : 0 },
      uSpot: { value: spots }, uSpotCol: { value: cols }, uSpotN: { value: 0 },
      uSpotRadius: { value: new Float32Array(MAX_SPOTS) }, uSpotLevel: { value: new Float32Array(MAX_SPOTS) },
      uHint: { value: 0 }, uHintP: { value: c.clone() }, uHintCol: { value: new T.Vector3(1.0, 0.8, 0.55) }
    });
    if (this.activePlanes.has(p.id)) {
      this.sensors.push(Object.assign({}, this.planeData.get(p.id), { uniforms: this.sensorU, spots: [] }));
    }
    var m = shader(this.sensorU, WORLD_V, SENSOR_F);
    if (this.ambiguousScreens.has(p.id)) {
      this.sensorU.uPlacement = this.receiverFade;
      m.transparent = true; m.forceSinglePass = true;
    }
    this.disposables.push(m);
    return m;
  };

  // ---------------------------------------------------------------- schematic light (before a result exists)
  Model.prototype.buildSchematic = function () {
    var f = this.frame, self = this, U = this.stage.U;
    this.schematicLines = [];
    // There is no straight, rotationally symmetric envelope on a folded bench. Keep the source glow there
    // until a trace is available, without implying a shortcut from the source through unrelated surfaces.
    if (f.folded || !this.sources.length || !this.surfaceList.length) { this.envelopes = null; return; }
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
        self.schematicLines.push({ points: pts, s: pts.map(function (p) { return self.sOf(p); }),
          // A signed phase distinguishes the axis from the four soft guides without another attribute.
          width: fi === 0 ? f.radius * 0.05 : f.radius * 0.07, seed: fi ? Math.random() : -Math.random(), src: si });
      });
      self.envMarks.push(latI.clone().add(self.onAxis(xI)));
    });
    // Independent shafts need less compensation than their common entrance.
    // The preview shaders apply this factor a second time at the aperture.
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
      uPreviewFill: { value: this.schemNorm }, uInkK: { value: 1.5 }, uInkMax: { value: 0.2 } });
    var env = new T.Mesh(g, shader(this.envU, ENV_V, ENV_F, { light: true }));
    this.add(env, 20);
    this.schemU = merge(U, { uLevel: { value: 0 }, uHead: { value: 2 }, uKind: { value: 0 },
      uPreviewFront: this.envU.uGlassA, uPreviewFill: this.envU.uPreviewFill,
      uColor: { value: new T.Vector3(1, 1, 1) }, uNest: { value: 0 }, uGain: { value: 1 }, uExposure: { value: 1 },
      uPulse: this.stage.pulseU, uCols: this.lightCols, uNCol: this.lightN });
    var rays = new T.Mesh(ribbonGeometry(this.schematicLines),
      shader(this.schemU, RIBBON_V, RIBBON_F, { light: true }));
    rays.frustumCulled = false;
    this.add(rays, 21);
    this.envelopeMesh = env; this.sketchMesh = rays;
    if (this.sensorU && this.envMarks.length) {
      var hint = new T.Vector3();
      this.envMarks.forEach(function (m) { hint.add(m); });
      this.sensorU.uHintP.value.copy(hint.multiplyScalar(1 / this.envMarks.length));
    }
  };

  // ---------------------------------------------------------------- traced light (a current result only)
  // A splitter's incident beam may continue past the split. Join the child to the matching *vertex* on the
  // declared parent path, never to an unrelated ray crossing it. Pupil rays can arrive in a different order.
  function branchPoint(paths, start, pupil) {
    var best = null, error = Infinity;
    paths.forEach(function (path) {
      if (path.pupil !== pupil) return;
      path.points.forEach(function (p, i) {
        var d = p.distanceToSquared(start);
        if (d < error) { error = d; best = { parent: path, offset: path.s[i] }; }
      });
    });
    if (!best && pupil) return branchPoint(paths, start, false);
    // A simplified polyline can omit a collinear split vertex. Project only onto the declared parent's
    // segments, and only if no vertex agrees to scene precision (positions in the document are rounded).
    if (best && error > 1e-8) {
      var v = new T.Vector3(), q = new T.Vector3();
      paths.forEach(function (path) {
        if (path.pupil !== pupil) return;
        for (var i = 1; i < path.points.length; i++) {
          var a = path.points[i - 1];
          v.copy(path.points[i]).sub(a);
          var t = clamp(q.copy(start).sub(a).dot(v) / Math.max(v.lengthSq(), 1e-12), 0, 1);
          var d = q.copy(a).addScaledVector(v, t).distanceToSquared(start);
          if (d < error) { error = d; best = { parent: path, offset: path.s[i - 1] + v.length() * t }; }
        }
      });
    }
    return best;
  }

  // Geometric travel in mm, built once per result. All sources start at zero. A single scale keeps a
  // common prefix in sync even when its branches, wavelengths or individual pupil rays have different lengths.
  function tracePaths(beams) {
    var byId = new Map(), built = new Map(), paths = new Map(), longest = 0;
    beams.forEach(function (b) { byId.set(b.id, b); });
    function visit(b) {
      if (built.has(b)) return built.get(b);
      var lines = [];
      built.set(b, lines);
      var parent = b.facts && b.facts.parent_path_id != null && byId.get(b.facts.parent_path_id);
      var incident = parent && visit(parent);
      (b.runs || []).forEach(function (r) {
        if (!visibleRun(r)) return;
        var pts = r.points.map(v3), pupil = r.role === 'PUPIL';
        var split = incident && branchPoint(incident, pts[0], pupil);
        var s = [split ? split.offset : 0];
        for (var i = 1; i < pts.length; i++) s.push(s[i - 1] + pts[i].distanceTo(pts[i - 1]));
        longest = Math.max(longest, s[s.length - 1]);
        var line = { points: pts, s: s, pupil: pupil, beam: b.id, parent: split && split.parent };
        // One visible continuation at a declared terminal split is a single stroke.
        // A through ray, unrelated crossing or multiple outputs retain separate joins.
        var par = line.parent;
        if (par && par.pupil === pupil && par.points[par.points.length - 1].equals(pts[0]) &&
            split.offset === par.s[par.s.length - 1]) {
          var before = par.points.length - 2, after = 1;
          while (before >= 0 && par.points[before].distanceToSquared(pts[0]) < 1e-10) before--;
          while (after < pts.length && pts[after].distanceToSquared(pts[0]) < 1e-10) after++;
          if (before >= 0 && after < pts.length) {
            par.terminalJoin = par.terminalJoin === undefined ?
              { start: pts[0], incoming: pts[0].clone().sub(par.points[before]), next: pts[after] } : null;
          }
        }
        lines.push(line);
        paths.set(r, line);
      });
      return lines;
    }
    beams.forEach(visit);
    paths.forEach(function (p) {
      for (var i = 0; i < p.s.length; i++) p.s[i] /= longest || 1;
    });
    return paths;
  }

  // A non-absorbing target can be an intermediate vertex. Match the actual plane, footprint and finite
  // bounds instead of comparing the last point with the axial coordinate of the most distant sensor.
  function sensorHits(sensor, beam, lines, color, spots) {
    if (sensor.footprints.size && !sensor.footprints.has(beam.id)) return;
    var crossings = [];
    lines.forEach(function (line) {
      var crossing = 0;
      for (var i = 1; i < line.points.length; i++) {
        var p = line.points[i];
        if (!onPlane(sensor, p)) continue;
        // Several coplanar monitors can give the polyline a zero-length segment at
        // exactly the same displayed point. A later return through space remains a
        // separate visit. Never deduplicate different paths or spectral lines.
        if (i > 1 && p.equals(line.points[i - 1])) continue;
        if (!crossings[crossing]) crossings[crossing] = [];
        crossings[crossing++].push({ point: p, s: line.s[i], chief: !line.pupil });
        line.lastHit = Math.max(line.lastHit || 0, line.s[i]);
        if (!line.received) line.received = new Map();
        line.received.set(sensor.part.id, line.s[i]);
        if (beam.facts && beam.facts.termination === 'ESCAPED' && sensor.part.facts &&
            sensor.part.facts.absorbing_extent === 'NONE' && i === line.points.length - 2) line.freeEnd = true;
      }
    });
    crossings.forEach(function (hits, index) {
      var chief = hits.filter(function (h) { return h.chief; });
      var focus = chief.length ? chief : hits;
      var center = new T.Vector3(), arrival = Infinity;
      focus.forEach(function (h) { center.add(h.point); arrival = Math.min(arrival, h.s); });
      var spot = { beam: beam.id, source: beam.facts && beam.facts.source_element_id, sensor: sensor.part.id,
        center: center.multiplyScalar(1 / focus.length), arrival: arrival, level: 0, color: color, rgb: beam.rgb,
        points: hits.map(function (h) { return h.point; }), wavelength: beam.wavelength_nm };
      spot.slot = spots.length;
      spot.crossing = index;
      spots.push(spot);
      sensor.spots.push(spot);
    });
  }


  // Retain every reported spot, including repeated source paths. Only the small
  // display halo is shared between samples at the same detector resolution.
  // Per-spot positions and arrivals, and the analysis in the results panel, stay exact.
  function prepareMarks(sensor) {
    var u = sensor.uniforms, marks = sensor.marks = [];
    var pitch = Math.min(u.uHalfU.value, u.uHalfV.value) * 0.003;
    var cells = new Map(), v = new T.Vector3();
    var fp = new Map();
    ((sensor.part.facts || {}).footprints || []).forEach(function (f) {
      if (f.beam_radius_u_mm > 0 && f.beam_radius_v_mm > 0) {
        fp.set(f.path_id + '/' + (f.crossing_index || 0), Math.sqrt(f.beam_radius_u_mm * f.beam_radius_v_mm));
      }
    });
    sensor.spots.forEach(function (sp) {
      v.copy(sp.center).sub(u.uC.value);
      var x = Math.round(v.dot(u.uU.value) / pitch), y = Math.round(v.dot(u.uV.value) / pitch);
      var key = x + '/' + y, mark = cells.get(key);
      if (!mark) {
        mark = { samples: [], color: new T.Vector3(), index: marks.length };
        cells.set(key, mark);
        marks.push(mark);
      }
      sp.radius = fp.get(sp.beam + '/' + sp.crossing) || 0;
      mark.samples.push(sp);
    });
    marks.forEach(function (mark) {
      var counts = new Map();
      mark.samples.forEach(function (sp) {
        counts.set(sp.displayPath, (counts.get(sp.displayPath) || 0) + 1);
      });
      mark.samples.forEach(function (sp) { sp.share = 1 / counts.get(sp.displayPath); });
    });
    // For a dense grid the per-spot sprites cover every hit. Never give an
    // arbitrary prefix of the sensor's records an additional layer of light.
    u.uSpotN.value = marks.length <= MAX_SPOTS ? marks.length : 0;
  }

  function syncMarks(sensor, signal) {
    var u = sensor.uniforms;
    sensor.marks.forEach(function (m) {
      var total = 0, peak = 0, r2 = 0, rgb = m.color.set(0, 0, 0);
      m.samples.forEach(function (sp) {
        if (!sp.level) return;
        var c = sp.rgb || [1, 1, 1], w = sp.share * sp.level;
        rgb.x += w * c[0] * c[0];
        rgb.y += w * c[1] * c[1];
        rgb.z += w * c[2] * c[2];
        total += w;
        r2 += w * sp.radius * sp.radius;
        peak = Math.max(peak, sp.level);
      });
      var k = 1 / Math.max(total, 1e-8);
      if (total && m.samples.length === 1) rgb.copy(m.samples[0].color);
      else if (total) {
        var scale = 1 / Math.max(rgb.x, rgb.y, rgb.z, 1e-7);
        var spectral = [Math.sqrt(rgb.x * scale), Math.sqrt(rgb.y * scale), Math.sqrt(rgb.z * scale)];
        rgb.fromArray(tracedColor(spectral, u.uPaper.value > 0.5));
      }
      if (m.index < u.uSpotN.value) {
        var center = m.samples.find(function (sp) { return sp.level; }) || m.samples[0];
        u.uSpot.value[m.index].copy(center.center);
        u.uSpotCol.value[m.index].copy(rgb);
        u.uSpotRadius.value[m.index] = Math.sqrt(r2 * k);
        u.uSpotLevel.value[m.index] = peak;
      }
      var norm = Math.min(1, peak * k);
      m.samples.forEach(function (sp) {
        var alpha = sp.level ? sp.glow * norm * sp.share : 0;
        for (var j = 0; j < 4; j++) signal.setXYZW(sp.slot * 4 + j, rgb.x, rgb.y, rgb.z, alpha);
      });
    });
  }

  // The same pupil samples must be present at both ends. Interpolating two
  // positive radii erases any focus BETWEEN interfaces. For a pupil offset
  // u(t) = (1-t) u0 + t u1 its second moment is exactly
  // (1-t) M0 + t M1 - t (1-t) M(u1-u0). Project it in the current view on the GPU.
  function pupilMoments(line, pupils) {
    function accumulate(m, x, y, z) {
      m[0] += x*x; m[1] += y*y; m[2] += z*z;
      m[3] += x*y; m[4] += y*z; m[5] += z*x;
    }
    var sections = [];
    for (var i = 0; i + 1 < line.points.length; i++) {
      var a = line.points[i], b = line.points[i + 1];
      var start = [0,0,0,0,0,0], end = [0,0,0,0,0,0], delta = [0,0,0,0,0,0], n = 0;
      for (var j = 0; j < pupils.length; j++) {
        var p = pupils[j].points[i], q = pupils[j].points[i + 1];
        if (!p || !q) continue;
        var x = p.x - a.x, y = p.y - a.y, z = p.z - a.z;
        var u = q.x - b.x, v = q.y - b.y, w = q.z - b.z;
        accumulate(start, x, y, z); accumulate(end, u, v, w); accumulate(delta, u-x, v-y, w-z);
        n++;
      }
      if (n < 3) { sections.push(null); continue; }
      for (var k = 0; k < 6; k++) { start[k] /= n; end[k] /= n; delta[k] /= n; }
      sections.push({ start: start, end: end, delta: delta });
    }
    return sections;
  }

  // Some display paths repeat for different reports of the same trace. Share the
  // GPU ribbons only on an exact match. Keep the document, arrivals and detector
  // hits separate: two paths from one source need not share a footprint record.
  function sameRuns(left, right, paths) {
    if (left.length !== right.length) return false;
    return left.every(function (r, i) {
      var other = right[i], a = paths.get(r), b = paths.get(other);
      return r.role === other.role && a.s[0] === b.s[0] && a.points.length === b.points.length &&
        a.points.every(function (v, j) { return v.equals(b.points[j]); });
    });
  }

  // Keep a compact spectral edge for wavelengths emitted along the same chief
  // ray. Independent inputs that physically merge share a display colour instead.
  // Only exactly matching directed segments participate; no tolerance can
  // collapse nearby paths, displace a vertex or move a measured spot.
  function traceStyles(beams, paths) {
    var styles = new Map(), origins = new Map(), spans = new Map(), bundles = new Map(), copies = new Map();
    beams.forEach(function (b) {
      var runs = (b.runs || []).filter(function (r) { return paths.has(r); });
      var first = runs.find(function (r) { return !paths.get(r).pupil; });
      var source = b.facts && b.facts.source_element_id;
      var nm = b.wavelength_nm || 0;
      var key = first ? first.points[0].join(',') + '/' + first.points[1].join(',') : b.id;
      if (first && source) {
        var fingerprint = JSON.stringify([source, nm, b.rgb, b.facts.termination, key, runs.length]);
        var other = copies.get(fingerprint);
        if (other && sameRuns(other.runs, runs, paths)) {
          var original = styles.get(other.beam);
          styles.set(b, { colors: original.colors, family: original.family, copy: other.beam });
          return;
        }
        if (!other) copies.set(fingerprint, { runs: runs, beam: b });
      }
      if (!origins.has(key)) origins.set(key, new Set());
      var colors = origins.get(key);
      if (first) colors.add(nm);
      // Nearby parallel launches may share a pupil but differ by a small lateral
      // colour shift. Limit their combined exposure, without snapping their paths.
      var family = null;
      if (first) {
        var p = paths.get(first).points;
        var direction = p[1].clone().sub(p[0]).normalize();
        var bucket = direction.toArray().map(function (x) { return Math.round(x * 1000); }).join(',');
        if (!bundles.has(bucket)) bundles.set(bucket, []);
        var list = bundles.get(bucket);
        family = list.find(function (f) { return f.start.distanceToSquared(p[0]) <= f.limit; });
        if (!family) {
          var radius2 = 0;
          runs.forEach(function (r) {
            if (paths.get(r).pupil) radius2 = Math.max(radius2, paths.get(r).points[0].distanceToSquared(p[0]));
          });
          family = { start: p[0], limit: radius2 * 0.01, colors: new Set(), sources: new Set() };
          list.push(family);
        }
        family.colors.add(nm); family.sources.add(source);
      }
      styles.set(b, { colors: colors, family: family });
      runs.forEach(function (r) {
        var line = paths.get(r), prev = '';
        line.stack = [];
        r.points.forEach(function (p, i) {
          var next = p.join(',');
          if (i) {
            var edge = (r.role || 'PRIMARY') + '/' + prev + '/' + next;
            var span = spans.get(edge);
            if (!span) {
              span = { source: source, colors: new Map(), count: 0, start: 0, end: 0 };
              spans.set(edge, span);
            }
            span.combined = span.combined || span.source !== source;
            span.infrared = span.infrared || (nm > 780 || nm < 380);
            span.colors.set(nm, b.rgb || [1, 1, 1]);
            span.start = Math.max(span.start, line.s[i - 1]);
            span.end = Math.max(span.end, line.s[i]);
            span.count++;
            line.stack.push(span);
          }
          prev = next;
        });
      });
    });
    spans.forEach(function (s) {
      if (s.combined && !s.infrared && s.colors.size > 1) {
        // An approximation for display in RGB, not a power measurement. Keep UV
        // and infrared false colours separate from visible-light mixtures.
        var rgb = [0, 0, 0];
        s.colors.forEach(function (c) { for (var i = 0; i < 3; i++) rgb[i] += c[i] * c[i]; });
        var peak = Math.max(rgb[0], rgb[1], rgb[2], 1e-6);
        s.mix = rgb.map(function (x) { return Math.sqrt(x / peak); });
      } else s.count /= s.colors.size;
      delete s.colors;
    });
    styles.forEach(function (s, b) {
      var colors = Array.from(s.colors).sort(function (a, b) { return b - a; });
      var rank = Math.max(0, colors.indexOf(b.wavelength_nm || 0));
      var family = s.family, visible = family && Array.from(family.colors).every(function (nm) { return nm >= 380 && nm <= 780; });
      var overlap = visible && family.sources.size > 1 ? family.colors.size : 1;
      s.gain = 1 / Math.sqrt(Math.max(1, colors.length, overlap));
      s.exposure = 1 / overlap;
      s.nest = Math.max(0, colors.length - rank - 1) * Math.min(1.07, 2.14 / Math.max(1, colors.length - 1));
      if (overlap > 1) s.nest = 0;
      s.layer = overlap > 1 ? 0.5 - Math.min(1, b.wavelength_nm / 1000) * 0.5 : 0.5 * rank / Math.max(1, colors.length);
    });
    return styles;
  }


  Model.prototype.buildTraced = function () {
    var self = this, U = this.stage.U, f = this.frame;
    this.tracedGroups = [];
    this.tracedPaths = [];
    this.spots = [];
    var beams = this.doc.beams || [];
    if (!beams.length) { this.updateReceiver(); return; }
    var paper = this.stage.paper();
    var paths = tracePaths(beams);
    var styles = traceStyles(beams, paths);
    beams.forEach(function (b) {
      var style = styles.get(b);
      var nest = style.nest, layer = style.layer;
      var primary = [], pupil = [];
      (b.runs || []).forEach(function (r) {
        var line = paths.get(r);
        if (!line) return;
        line.width = line.pupil ? f.radius * 0.012 : f.radius * 0.026;
        line.seed = Math.random();
        if (!line.pupil) {
          line.contacts = line.points.map(function (p, i, pts) {
            if (!i) return true;
            if (i === pts.length - 1) return false;
            var a = p.clone().sub(pts[i - 1]), b = pts[i + 1].clone().sub(p);
            return a.dot(b) < 0.79 * Math.sqrt(a.lengthSq() * b.lengthSq());
          });
        }
        (line.pupil ? pupil : primary).push(line);
        if (!line.pupil) self.tracedPaths.push(line);
      });
      if (primary.length === 1 && pupil.length >= 3) primary[0].moments = pupilMoments(primary[0], pupil);
      var rgb = b.rgb || [1, 1, 1];
      var col = color(tracedColor(rgb, paper));
      var shared = merge(U, { uColor: { value: col }, uGain: { value: style.gain }, uExposure: { value: style.exposure },
        uPreviewFront: { value: 0 }, uPreviewFill: { value: 1 },
        uPulse: self.stage.pulseU, uCols: self.lightCols, uNCol: { value: 0 } });
      var uP = merge(shared, { uKind: { value: 2 }, uLevel: { value: 0 }, uHead: { value: 0 }, uNest: { value: nest } });
      var uQ = merge(shared, { uKind: { value: 1 }, uLevel: { value: 0 }, uHead: { value: 0 }, uNest: { value: 0 } });
      var lines = primary.concat(pupil);
      var before = self.spots.length;
      self.sensors.forEach(function (sensor) { sensorHits(sensor, b, lines, col, self.spots); });
      for (var i = before; i < self.spots.length; i++) self.spots[i].displayPath = (style.copy || b).id;
      var meshes = [];
      if (primary.length && !style.copy) {
        var mp = new T.Mesh(ribbonGeometry(primary), shader(uP, RIBBON_V, RIBBON_F, { light: true }));
        mp.frustumCulled = false; self.add(mp, 23 + layer); meshes.push(mp);
      }
      if (pupil.length && !style.copy) {
        var mq = new T.Mesh(ribbonGeometry(pupil), shader(uQ, RIBBON_V, RIBBON_F, { light: true }));
        mq.frustumCulled = false; self.add(mq, 22 + layer); meshes.push(mq);
      }
      lines.forEach(function (line) {
        // The packed attributes now own this data. Keep only path geometry for camera motion.
        line.stack = line.contacts = line.moments = null;
      });
      self.tracedGroups.push({ beam: b, displayPath: (style.copy || b).id, uP: uP, uQ: uQ,
        color: col, rgb: rgb, nest: nest, meshes: meshes });
    });
    this.sensors.forEach(prepareMarks);
    this.updateReceiver();
    // reticles and star glows at the spots
    if (this.spots.length) {
      var n = this.spots.length;
      var signal = this.spotSignal = new T.BufferAttribute(new Float32Array(n * 4 * 4), 4).setUsage(DYNAMIC_DRAW);
      function markers() {
        var g = billboardGeometry(n, null, signal);
        self.spots.forEach(function (sp, i) {
          var plane = self.planeData.get(sp.sensor);
          setBillboard(g, i, sp.center, plane && plane.normal || f.axis);
        });
        return g;
      }
      this.spotU = merge(U, { uColor: { value: this.spots[0].color.clone() }, uLevel: { value: 0 }, uSize: { value: f.radius * 0.08 },
        uSpread: { value: 1 }, uMode: { value: 0 }, uBox: { value: new T.Vector3() }, uInkK: { value: 0.8 }, uInkMax: { value: 0.85 } });
      var gl = markers();
      var glow = new T.Mesh(gl, shader(this.spotU, BILL_V, BILL_F, { light: true }));
      glow.frustumCulled = false; this.add(glow, 30);
      this.retU = merge(U, { uColor: this.stage.TH.reticle, uLevel: { value: 0 }, uSize: { value: f.radius * 0.11 },
        uSpread: { value: 1 }, uMode: { value: 4 }, uBox: { value: new T.Vector3() }, uInkK: { value: 1 }, uInkMax: { value: 0.9 } });
      var rg = markers();
      var ret = new T.Mesh(rg, shader(this.retU, BILL_V, BILL_F, { light: true }));
      ret.frustumCulled = false; this.add(ret, 31);
      this.spotColors();
    }
  };
  Model.prototype.hasTraced = function () { return this.tracedGroups.length > 0; };

  // Receiver selection affects drawing only. A preview may hide a secondary or defer a virtual
  // observation; even then an explicit choice can show its finite reference outline without a trace.
  Model.prototype.selectPlane = function (id) {
    if (id != null && !this.planeData.has(id)) return false;
    this.showCounted = !!id;
    this.counted = null;
    if (this.countedLayer) this.countedLayer.visible = false;
    this.planeId = id == null ? null : id;
    this.image = id == null ? this.autoPlane : this.planeData.get(id);
    if (!this.image) this.onlyPlane = false;
    this.previewMode = 'all';
    this.previewPath = null;
    this.updateReceiver();
    this.markReceiver();
    return true;
  };

  // Reuse the spot vertex shader's plane depth and fixed pixel scale. Equal dots are
  // independent of the preview paths, their animation, brightness and camera cues.
  Model.prototype.plotCounted = function (uv) {
    var r = this.image, u = v3(r.reading.u_axis), v = v3(r.reading.v_axis);
    if (!this.countedLayer) {
      var frag = [
        'uniform float uPaper; varying vec2 vC;',
        'void main() {',
        '  float d = length(vC);',
        '  vec3 ink = mix(vec3(1.0, 0.41, 0.76), vec3(0.75, 0.0, 0.37), uPaper);',
        '  gl_FragColor = vec4(ink, 1.0 - smoothstep(0.36, 0.62, d));',
        '}'].join('\n');
      var mat = shader(merge(this.stage.U, { uMode: { value: 5 }, uSize: { value: 0 } }),
        BILL_V, frag, { transparent: true });
      this.countedLayer = this.add(new T.Mesh(billboardGeometry(128), mat), 33);
      this.countedLayer.frustumCulled = false;
      this.countedLayer.visible = false;
    }
    var g = this.countedLayer.geometry;
    uv.forEach(function (xy, i) {
      setBillboard(g, i, r.center.clone().addScaledVector(u, xy[0]).addScaledVector(v, xy[1]), r.normal);
    });
    g.attributes.position.needsUpdate = g.attributes.aStretch.needsUpdate = true;
    g.setDrawRange(0, 6 * uv.length);
  };

  Model.prototype.isolatePlane = function (on) {
    if (on && !this.image) return false;
    this.onlyPlane = !!on;
    this.updateReceiver();
    return true;
  };

  // The actual aperture can be tilted or offset. Measure its reach from the
  // observation origin along a unit vector in the plane, including virtual outlines.
  Model.prototype.planeExtent = function (direction) {
    var r = this.image;
    if (!r || !r.face) return 0;
    var points = b64(r.face.positions, Float32Array), q = new T.Vector3(), extent = 0;
    for (var i = 0; i < points.length; i += 3) {
      extent = Math.max(extent, q.fromArray(points, i).sub(r.center).dot(direction));
    }
    return extent;
  };

  Model.prototype.markReceiver = function () {
    var receiver = this.planeId != null && this.image;
    var face = receiver && receiver.face;
    if (this.planeOutline) this.planeOutline.visible = false;
    if (!face) return;
    // The Engine emits rectangles as four corners and discs as a centre followed by the rim.
    var points = b64(face.positions, Float32Array);
    if (!this.planeOutline) {
      this.planeOutline = this.add(new T.Line(new T.BufferGeometry(), new T.LineBasicMaterial({
        color: 0x14afb8, depthTest: false, depthWrite: false, transparent: true, opacity: 0.92
      })), 32);
      this.planeOutline.frustumCulled = false;
    }
    var outline = this.planeOutline, g = outline.geometry, start = points.length > 12 ? 3 : 0;
    var count = (points.length - start) / 3 + 1;
    var a = g.attributes.position;
    if (!a || a.count < count) {
      if (a) g.dispose();
      a = new T.BufferAttribute(new Float32Array(3 * count), 3);
      g.setAttribute('position', a);
    }
    a.array.set(points.subarray(start));
    a.array.set(points.subarray(start, start + 3), (count - 1) * 3);
    a.needsUpdate = true;
    g.setDrawRange(0, count);
    outline.visible = true;
  };

  // Isolate the displayed paths that reach this receiver, or one chosen path plus its ancestors.
  // No intersections are reconstructed from line extensions. Duplicated display geometry is shared.
  Model.prototype.selectPreview = function (mode, id) {
    if (mode !== 'all' && mode !== 'plane' && mode !== 'path') return false;
    if (mode !== 'all' && (!this.image || !this.previewBeams.size)) return false;
    if (mode === 'path' && !this.previewBeams.has(id)) return false;
    this.previewMode = mode;
    this.previewPath = mode === 'path' ? id : null;
    this.updateReceiver();
    return true;
  };

  Model.prototype.updateReceiver = function () {
    var receiver = this.image, id = receiver && receiver.part.id, path = this.previewPath;
    var filtered = this.previewMode !== 'all', selected = this.previewBeams = new Set();
    var isolated = this.onlyPlane;
    this.receivers.forEach(function (r) {
      r.drawables.forEach(function (o) { o.visible = !isolated || r === receiver; });
    });
    var center = new T.Vector3(), n = 0;
    (this.spots || []).forEach(function (sp) {
      var here = sp.sensor === id;
      if (here) selected.add(sp.beam);
      var keep = here && (path == null || sp.beam === path);
      sp.muted = (isolated && !here) || (filtered && !keep);
      if (keep) { center.add(sp.center); n++; }
    });
    // This arithmetic mean locates a display cue only. Orthogonally remove scene-coordinate
    // rounding in the normal direction without replacing the transverse offset by the design centre.
    if (n) {
      center.multiplyScalar(1 / n);
      var normal = receiver.normal;
      if (normal) center.addScaledVector(normal, receiver.center.dot(normal) - center.dot(normal));
    }
    this.previewCenter = n ? center : null;
    this.previewCount = n;
    var groups = this.tracedGroups || [], keep = new Set(), visible = new Set();
    if (filtered) {
      var byId = new Map();
      groups.forEach(function (g) { byId.set(g.beam.id, g); });
      (path == null ? selected : [path]).forEach(function (key) {
        var g = byId.get(key);
        while (g && !keep.has(g.beam.id)) {
          keep.add(g.beam.id);
          visible.add(g.displayPath);
          g = g.beam.facts && byId.get(g.beam.facts.parent_path_id);
        }
      });
    }
    groups.forEach(function (g) { g.muted = filtered && !visible.has(g.beam.id); });
    this.previewPaths = filtered ? this.tracedPaths.filter(function (p) { return keep.has(p.beam); }) : this.tracedPaths;
    this.followPaths = (this.previewPaths || []).filter(function (p) {
      return receiver ? p.received && p.received.has(id) : p.lastHit !== undefined;
    });
    // The overview camera may still follow the entire bench. An unhit receiver gets its own
    // geometric reference and never borrows a different screen's terminal point.
    if (!receiver && !this.followPaths.length) this.followPaths = this.previewPaths || [];
    if (this.comets) this.comets.length = 0;
  };
  // the spots' colours on the image plane and in their glow: their beam's colour as the theme draws it
  Model.prototype.spotColors = function () {
    var signal = this.spotSignal;
    if (!signal) return;
    this.sensors.forEach(function (sensor) { syncMarks(sensor, signal); });
    signal.needsUpdate = true;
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
      this.benchOnly.push(sm);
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
    var traced = this.state.traced > 0;
    var paths = traced ? this.previewPaths : this.schematicLines;
    if (!paths || !paths.length) return;
    for (var i = 0; i < count; i++) {
      if (this.comets.length >= this.cometN) this.comets.shift();
      var p = paths[Math.floor(Math.random() * paths.length)];
      this.comets.push({ path: p, traced: traced, end: p.s[p.s.length - 1],
        u: 0, v: 0.25 + Math.random() * 0.25, delay: Math.random() * 0.4 });
    }
  };
  function pathPoint(path, u, out, dir) {
    while (path.parent && u < path.s[0]) path = path.parent;
    var pts = path.points, s = path.s, i = 0;
    while (i + 2 < pts.length && u >= s[i + 1]) i++;
    var t = clamp((u - s[i]) / Math.max(s[i + 1] - s[i], 1e-12), 0, 1);
    out.copy(pts[i]).lerp(pts[i + 1], t);
    if (dir) dir.copy(pts[i + 1]).sub(pts[i]);
  }

  // The camera follows the centre of the arriving branches. A short symmetric window eases its aim around
  // corners. The actual light and sparks always follow the exact polyline, including the incident leg.
  Model.prototype.revealTarget = function (s) {
    var paths = this.followPaths, center = new T.Vector3(), p = new T.Vector3();
    if (!paths || !paths.length) return this.image ? this.image.center.clone() : this.frame.center.clone();
    var receiver = this.image;
    paths.forEach(function (path) {
      var end = receiver ? path.received.get(receiver.part.id) : path.lastHit;
      for (var i = -3; i <= 3; i++) {
        pathPoint(path, Math.min(end == null ? 1 : end, s + i * 0.025), p);
        center.addScaledVector(p, 4 - Math.abs(i));
      }
    });
    return center.multiplyScalar(1 / (16 * paths.length));
  };

  // per-frame update: outlines' silhouettes, light levels, comets
  Model.prototype.update = function (t, dt, cam, stage) {
    this.frameCount++;
    if (this.receiverFade.value < 1) this.receiverFade.value = Math.min(1, this.receiverFade.value + dt * 3.4);
    var moved = cam.position.distanceToSquared(this.lastCam) > Math.pow(this.frame.length * 0.0005, 2);
    if (moved && (this.frameCount % 2 === 0 || this.outlines.length < 6)) { this.updateOutlines(cam); this.lastCam.copy(cam.position); }
    var st = this.state;
    if (this.envU) {
      this.envelopeMesh.visible = this.sketchMesh.visible = st.schem > 0.001;
      var preview = st.schem * this.schemNorm * this.lightGain;
      this.envU.uLevel.value = preview * (0.30 + 0.10 * (1 - this.schemNorm));
      this.schemU.uLevel.value = preview * (0.45 + 0.18 * (1 - this.schemNorm));
    }
    this.tracedGroups.forEach(function (g) {
      var visible = st.traced > 0.001 && !g.muted;
      if (visible !== g.on) {
        g.on = visible;
        g.meshes.forEach(function (mesh) { mesh.visible = visible; });
      }
      g.uP.uLevel.value = st.traced; g.uQ.uLevel.value = st.traced * 0.85;
      g.uP.uHead.value = g.uQ.uHead.value = st.head;
    });
    var marksChanged = false;
    if (this.spotU) {
      this.spots.forEach(function (sp) {
        // Only the final arrival gets the page's burst. Earlier sensors brighten once at their own arrival.
        var early = smooth((Math.min(st.head, 1) - sp.arrival) / 0.035);
        var level = sp.muted || st.head < sp.arrival ? 0 : Math.max(st.spot, st.traced * early);
        var glow = level * (1 + (sp.arrival > 0.965 ? st.burst : 3 * early * (1 - early)));
        if (glow === sp.glow && sp.level === level) return;
        sp.glow = glow; sp.level = level;
        marksChanged = true;
      });
      if (marksChanged) this.spotColors();
      this.spotU.uLevel.value = 0.64;
      this.spotU.uSize.value = this.frame.radius * 0.11;
      this.retU.uLevel.value = 0.32;
    }
    var receiver = this.image;
    this.sensors.forEach(function (sensor) {
      var su = sensor.uniforms;
      su.uHint.value = receiver && receiver.part.id === sensor.part.id && sensor.spots.length ? st.hint : 0;
    });
    if (this.srcU) this.srcU.uLevel.value = st.srcLevel;
    if (this.srcGlowU) this.srcGlowU.uLevel.value = 0.25 + 0.6 * st.srcLevel;
    if (this.floorU) this.floorU.uLight.value = this.frame.folded ? 0 : Math.max(st.schem * 0.6, st.traced);
    // comets
    var g = this.cometGeo, tmp = new T.Vector3(), dir = new T.Vector3(), far = new T.Vector3(0, 0, -1e6);
    for (var i = 0; i < this.cometN; i++) {
      var c = this.comets[i];
      if (!c) { setBillboard(g, i, far); continue; }
      if (c.traced !== (st.traced > 0)) { c.u = c.end; setBillboard(g, i, far); continue; }
      if (c.delay > 0) { c.delay -= dt; setBillboard(g, i, far); continue; }
      c.u += dt * c.v * (0.7 + 0.6 * stage.U.uActivity.value);
      if (c.u >= c.end || c.traced && c.u > st.head) { setBillboard(g, i, far); continue; }
      pathPoint(c.path, c.u, tmp, dir);
      setBillboard(g, i, tmp, dir);
    }
    this.comets = this.comets.filter(function (c) { return c.u < c.end; });
    g.attributes.position.needsUpdate = true;
    g.attributes.aStretch.needsUpdate = true;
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
  // Screen anchors for the page's flows: lens centre, selected receiver (null for an overview), first source,
  // the edited element of the attempt on air (set by the director's onAttempt) or null. World-space Vector3s (copies).
  Model.prototype.anchors = function () {
    var f = this.frame, ms = this.members;
    var lens = ms.length ? this.onAxis((ms[0].axial + ms[ms.length - 1].axial) / 2) : f.center.clone();
    var image = this.image ? (this.previewCenter || this.image.center).clone() : null;
    var source = this.sources.length ? this.sources[0].pos.clone() : this.onAxis(f.axStart);
    return { lens: lens, image: image, source: source, focus: this.focus ? this.focus.point.clone() : null };
  };
  // The HOME fit includes every part's box, light paths and any rails. A requested
  // wide shot also fits the remote crossings left out of the automatic view.
  Model.prototype.extentPoints = function (wide) {
    var remote = this.remoteEnds;
    if (wide && remote.size) return this.extentPoints().concat(Array.from(remote.values()));
    if (this._extent) return this._extent;
    var f = this.frame, out = [], active = this.activePlanes, bench = this.style === 'bench';
    this.doc.parts.forEach(function (p) {
      if (p.class === 'OBSERVATION_PLANE' && !active.has(p.id) || !bench && markerOnly(p)) return;
      var a = p.bounds.min_mm, b = p.bounds.max_mm;
      for (var i = 0; i < 8; i++) out.push(new T.Vector3(i & 1 ? b[0] : a[0], i & 2 ? b[1] : a[1], i & 4 ? b[2] : a[2]));
    });
    if (bench) out = out.concat(this.benchBounds);
    else this.sources.forEach(function (src) { out.push(src.pos); });   // where the drawn light starts
    if (f.folded) (this.tracedPaths || []).forEach(function (path) {
      var count = path.points.length - (remote.has(path.beam) ? 1 : 0);
      for (var i = 0; i < count; i++) out.push(path.points[i]);
    });
    this._extent = out;
    return out;
  };
  Model.prototype.partPosition = function (id) {
    var p = this.doc.parts.filter(function (x) { return x.id === id; })[0];
    return p && p.facts && p.facts.position_mm ? p.facts.position_mm : null;
  };

  window.LiveScene = { Stage: Stage, Model: Model, prepare: prepare, MAX_PULSES: MAX_PULSES,
    appearanceControls: appearanceControls, validateAppearance: validateAppearance };
})();
