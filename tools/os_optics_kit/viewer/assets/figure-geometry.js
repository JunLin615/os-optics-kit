/* Orthographic, millimetre sections of a Kit viewer scene. The renderer consumes
 * paper-independent curves. A section is an intersection with the optical solids;
 * a projected pupil sample is a recorded ray, not a ray solved on that section. */
(function (scope) {
  'use strict';

  // The viewer rounds ray positions to 4 decimal places and stores world vertices
  // as float32. Keep the tolerance for ray planarity separate from mesh welding.
  const TRACE_MM = 0.00011;
  const CHORD_MM = 0.002; // The Engine's mesh follows a curved surface within this distance.
  const AXES = 'XYZ';
  const CLASSES = new Set([
    'SOURCE', 'LENS', 'OPTICAL_UNIT', 'WINDOW', 'APERTURE', 'FILTER', 'MIRROR',
    'BEAMSPLITTER', 'WAVEPLATE', 'POLARIZER', 'DETECTOR', 'OTHER_OPTICAL', 'TARGET_PLANE', 'OBSERVATION_PLANE'
  ]);
  const FACES = new Map([
    ['mirror_face', 'mirror'], ['filter_face', 'filter'], ['splitter_face', 'splitter'],
    ['polarization_plane', 'polarization'], ['attenuator_plane', 'filter'], ['grating_face', 'grating'],
    ['faraday_plane', 'rotator']
  ]);
  const MATERIALS = new Set([
    ...FACES.keys(), 'optic_glass', 'optic_rim', 'aperture_outline', 'optic_edge', 'thin_lens',
    'mirror_substrate', 'optic_substrate', 'waveplate_body', 'polarizer_body', 'stop_plate',
    'grating_body', 'faraday_body'
  ]);
  const isReceiver = m => /^plane_(?:target|observation)(?:_absorbing)?$/.test(m);
  // An element marker shows where a part without a declared shape stands. It is no body to cut.
  const decoration = m => m.startsWith('footprint_') || m === 'polarization_axis' || m === 'grating_rule' ||
    m === 'element_marker';
  const vec3 = p => Array.isArray(p) && p.length === 3 && p.every(Number.isFinite);
  const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
  const clamp = t => Math.max(0, Math.min(1, t));
  const clean = s => Array.from(String(s ?? '').replace(/[\x00-\x1f\x7f\ufffe\uffff]/g, ' ')).slice(0, 80).join('');
  const identifier = s => typeof s === 'string' && s.trim().length > 0;

  function checkFor(locale) {
    const chinese = /^zh(?:[-_]|$)/i.test(locale);
    return (condition, en, zh) => {
      if (!condition) throw new Error(chinese ? zh : en);
    };
  }

  function pointDistance(p, a, b) {
    const dx = b[0] - a[0], dy = b[1] - a[1], length2 = dx * dx + dy * dy;
    const t = length2 ? clamp(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2) : 0;
    return Math.hypot(p[0] - a[0] - dx * t, p[1] - a[1] - dy * t);
  }

  const newBox = () => [Infinity, Infinity, -Infinity, -Infinity];
  function extend(box, points) {
    for (const [x, y] of points) {
      box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y);
      box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y);
    }
    return box;
  }

  // live-scene prepares the same geometry in place. The caller may hold an
  // untouched scene, a prepared scene, or a mixture while decoding is in flight.
  function unpack(data, Type, check, name) {
    let bytes;
    try {
      if (typeof data === 'string') {
        bytes = Uint8Array.fromBase64 ? Uint8Array.fromBase64(data) :
          Uint8Array.from(atob(data), c => c.charCodeAt(0));
      } else if (ArrayBuffer.isView(data)) {
        bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
      } else if (data instanceof ArrayBuffer) {
        bytes = new Uint8Array(data);
      }
    } catch { /* Report the same localised geometry error for every decoder. */ }
    check(bytes?.byteLength && bytes.byteLength % 12 === 0,
      'Invalid triangle mesh encoding on ' + name + '.', name + ' 的网格顶点或三角形编码不完整。');
    if (bytes.byteOffset % 4) bytes = new Uint8Array(bytes);
    return new Type(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
  }

  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const sub = (a, b) => a.map((v, i) => v - b[i]);
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  function unit(a) {
    const norm = Math.hypot(...a);
    return a.map(v => v / norm);
  }

  // This fallback is for a measured plane, not an arbitrary camera projection.
  // A single straight ray has infinitely many meridional planes. Never pick one
  // from its pupil fan or from unrelated mechanical geometry.
  function oblique(scene, centres, check) {
    const beams = scene.beams.filter(b => b.runs.some(r => r?.role === 'PRIMARY'));
    const traces = beams.map(b => b.runs.find(r => r?.role === 'PRIMARY').points);
    const points = traces.flat();
    const mean = [0, 0, 0];
    for (const p of points) for (let j = 0; j < 3; j++) mean[j] += p[j] / points.length;
    const centred = points.map(p => sub(p, mean));
    const first = centred.reduce((a, b) => dot(a, a) >= dot(b, b) ? a : b);
    const along = unit(first);
    let transverse = [0, 0, 0];
    for (const p of centred) {
      const v = cross(along, p);
      if (dot(v, v) > dot(transverse, transverse)) transverse = v;
    }
    const extent = Math.hypot(...first), width = Math.hypot(...transverse);
    check(Number.isFinite(extent) && Number.isFinite(width) && width > Math.max(8 * TRACE_MM, extent * 1e-8),
      'Too little transverse separation to determine a unique oblique section from the chief rays.',
      '主光线近似共线，无法唯一确定斜截面。');

    // Refine the normal using all chief vertices. The well-separated triangle
    // above defines a local frame in which only the small out-of-plane residual
    // is fitted. The fit never moves a ray. Check each vertex individually.
    const pole = unit(transverse), across = cross(pole, along);
    let xx = 0, yy = 0, xy = 0, xz = 0, yz = 0;
    for (const p of centred) {
      const x = dot(along, p), y = dot(across, p), z = dot(pole, p);
      xx += x * x; yy += y * y; xy += x * y; xz += x * z; yz += y * z;
    }
    const det = xx * yy - xy * xy;
    check(Number.isFinite(det) && det > xx * yy * 1e-12,
      'Unstable oblique section.', '斜截面方向不稳定。');
    const a = (xz * yy - yz * xy) / det, b = (yz * xx - xz * xy) / det;
    let n = unit(pole.map((r, j) => r - a * along[j] - b * across[j]));
    // Resolve the normal's sign in world axes, including equal-component ties.
    const peak = Math.max(...n.map(Math.abs));
    if (n.find(x => Math.abs(x) >= peak - 1e-8) < 0) n = n.map(x => -x);
    let low = Infinity, high = -Infinity;
    for (const p of points) {
      const z = dot(n, p);
      low = Math.min(low, z); high = Math.max(high, z);
    }
    const offset = (low + high) / 2;
    check(Number.isFinite(offset) && (high - low) / 2 <= TRACE_MM &&
          centres.every(p => Math.abs(dot(n, p) - offset) <= TRACE_MM),
      'Chief rays and lens centres do not share one plane. The 3D view shows this system.',
      '主光线与镜组中心未共面，不能绘制为同一截面。可用三维视图查看。');

    // Prefer an axial through-ray in a lens stack. In a folded path use the
    // entrance direction. Break ties by beam ID instead of viewer order.
    let entrance, bestLength = 0, axial = false, key = '';
    traces.forEach((line, i) => {
      if (beams[i].facts.parent_path_id) return;
      let delta = sub(line.at(-1), line[0]), length = Math.hypot(...delta);
      const straight = length > TRACE_MM && line.every(p => {
        const q = sub(p, line[0]);
        return dot(q, delta) >= 0 && dot(q, delta) <= length * length + TRACE_MM * length &&
          Math.hypot(...cross(q, delta)) <= 2 * TRACE_MM * length;
      });
      if (axial && !straight) return;
      if (!straight) {
        const p = line.find(p => Math.hypot(...sub(p, line[0])) > TRACE_MM);
        if (!p) return;
        delta = sub(p, line[0]); length = Math.hypot(...delta);
      }
      const rank = Math.round(length / TRACE_MM);
      if (!entrance || straight !== axial || rank > bestLength || (rank === bestLength && beams[i].id < key)) {
        entrance = delta; bestLength = rank; key = beams[i].id; axial = straight;
      }
    });
    const v = unit(cross(n, entrance || along)), u = cross(v, n);
    check(vec3(u) && vec3(v), 'No stable in-plane direction.', '无法确定稳定的面内方向。');
    // u × v = n. The world coordinate of a point (x,y) in the paper-space
    // section is x*u - y*v + offset*n. All three coordinates are millimetres.
    return {name: 'UV', normal: 'N', horizontal: 'U', vertical: 'V',
      basis: {u, v, n}, offset, xy: p => [dot(p, u), -dot(p, v)]};
  }

  function inspect(scene, locale = 'en') {
    const check = checkFor(locale);
    check(scene?.schema === 'opensci.local_viewer.scene' && String(scene.schema_version) === '1.0',
      'Open a Kit viewer scene (version 1.0).', '请打开 Kit 查看器场景（1.0 版）。');
    check(scene.length_unit === 'mm', 'The scene must use millimetres.', '需要以毫米为单位的场景。');
    check(Array.isArray(scene.parts) && scene.parts.length, 'No elements in this scene.', '场景中缺少元件。');
    check(Array.isArray(scene.beams) && scene.beams.length,
      'No traced rays. Evaluate the project first.', '请先运行光线追迹，再制作截面图。');
    const ids = new Set(), centres = [], cylinders = new Set();
    for (const part of scene.parts) {
      const name = clean(part?.id);
      check(identifier(part?.id) && !ids.has(part.id),
        'Each element needs a unique ID.', '每个元件都需要独立的标识。');
      ids.add(part.id);
      check(CLASSES.has(part.class),
        'Unsupported element ' + name + ' (' + clean(part.class) + ').',
        '暂不支持元件 ' + name + '（' + clean(part.class) + '）。');
      if (part.class === 'SOURCE') continue;
      check(vec3(part.facts?.position_mm) && Array.isArray(part.meshes) && part.meshes.length,
        'Missing position or mesh on ' + name + '.', name + ' 缺少坐标或三角网格。');
      if (part.class === 'LENS' || part.class === 'OPTICAL_UNIT') centres.push(part.facts.position_mm);
      const surfaces = part.surfaces ?? [], known = new Set();
      check(Array.isArray(surfaces), 'Invalid surfaces on ' + name + '.', name + ' 的面记录无效。');
      for (const face of surfaces) {
        check(identifier(face?.surface_id) && !known.has(face.surface_id),
          'A surface ID is missing or duplicated on ' + name + '.', name + ' 有缺失或重复的面标识。');
        known.add(face.surface_id);
        if (/^[XYZ]$/.test(face.cylinder_axis)) cylinders.add(AXES.indexOf(face.cylinder_axis));
      }
      for (const mesh of part.meshes) {
        const mat = mesh?.material;
        check(typeof mat === 'string' && (MATERIALS.has(mat) || isReceiver(mat) || decoration(mat)),
          'Unsupported mesh on ' + name + ' (' + clean(mat) + ').',
          name + ' 的网格类型暂不支持（' + clean(mat) + '）。');
      }
    }

    const low = [Infinity, Infinity, Infinity], high = low.map(v => -v);
    let count = 0;
    for (const beam of scene.beams) {
      check(identifier(beam?.id) && Array.isArray(beam.runs),
        'Incomplete beam record.', '光束记录不完整。');
      const primary = beam.runs.filter(r => r?.role === 'PRIMARY');
      if (!primary.length) continue;
      const name = clean(beam.id);
      check(primary.length === 1 && identifier(beam.facts?.source_element_id) &&
            Number.isFinite(beam.wavelength_nm) && beam.wavelength_nm > 0,
        'Need a unique chief ray, source and wavelength on ' + name + '.',
        name + ' 需要一条明确的主光线、光源标识和波长。');
      for (const r of beam.runs) {
        if (r?.role !== 'PRIMARY' && r?.role !== 'PUPIL') continue;
        check(Array.isArray(r.points) && r.points.length >= (r.role === 'PRIMARY' ? 2 : 1) && r.points.every(vec3),
          'Invalid ray coordinates on ' + name + '.', name + ' 的光线坐标无效。');
      }
      for (const p of primary[0].points) {
        count++;
        for (let j = 0; j < 3; j++) {
          low[j] = Math.min(low[j], p[j]);
          high[j] = Math.max(high[j], p[j]);
        }
      }
    }
    const spans = high.map((v, j) => v - low[j]);
    check(count && Math.max(...spans) > TRACE_MM,
      'Missing chief ray or no resolvable path length.', '缺少主光线或有效的传播行程。');

    // Every recorded chief vertex must be on one plane. Do not project a fold
    // from a second optical level into apparent contact with a first-level part.
    const planes = [];
    for (const coord of [2, 1, 0]) {
      if (spans[coord] > TRACE_MM) continue;
      const mid = (low[coord] + high[coord]) * 0.5;
      if (centres.some(p => Math.abs(p[coord] - mid) > TRACE_MM)) continue;
      // Component positions retain more decimals than the rounded trace. Snap to
      // a common lens centre only if it agrees with the entire ray section.
      const centre = centres[0]?.[coord];
      const offset = centre != null && centres.every(p => Math.abs(p[coord] - centre) < 1e-6) &&
        Math.max(Math.abs(low[coord] - centre), Math.abs(high[coord] - centre)) <= TRACE_MM ? centre : mid;
      const dims = [0, 1, 2].filter(j => j !== coord);
      const name = dims.map(i => AXES[i]).join('');
      const [u, v] = dims.sort((a, b) => spans[b] - spans[a]);
      // A bench layout is seen from above (+Z). With Y along the page, X points down it:
      // X up would be the view from below, the mirror image of the bench.
      const up = coord === 2 && u === 1 ? -1 : 1;
      const pl = {name, u, v, up, coord, offset, normal: AXES[coord], horizontal: AXES[u],
        vertical: (up < 0 ? '-' : '') + AXES[v], xy: p => [p[u], -up * p[v]]};
      if (cylinders.size === 1 && cylinders.has(coord)) planes.unshift(pl);
      else planes.push(pl);
    }
    if (!planes.length) planes.push(oblique(scene, centres, check));
    return planes;
  }

  // Intersect triangles, never the projected outline of a lens. Adjacent
  // triangles sharing a seam use the same 2D vertex in paths() below.
  function slice(mesh, pl, check, name) {
    let xyz = unpack(mesh.positions, Float32Array, check, name);
    const indices = unpack(mesh.indices, Uint32Array, check, name);
    for (let i = 0; i < xyz.length; i++) {
      if (!Number.isFinite(xyz[i])) check(false, 'Non-finite mesh vertex on ' + name + '.', name + ' 的网格顶点无效。');
    }
    let {u, v, coord} = pl;
    const {basis, offset, up = 1} = pl;
    let eps = Math.max(1e-7, Math.abs(offset) * 7e-8);
    if (basis) {
      // Rotate the already-world-space vertices once per mesh without mutating
      // the viewer's shared buffers or changing physical distances.
      const local = new Float64Array(xyz.length);
      for (let i = 0; i < xyz.length; i += 3) {
        const x = xyz[i], y = xyz[i + 1], z = xyz[i + 2];
        local[i] = x * basis.u[0] + y * basis.u[1] + z * basis.u[2];
        local[i + 1] = x * basis.v[0] + y * basis.v[1] + z * basis.v[2];
        local[i + 2] = x * basis.n[0] + y * basis.n[1] + z * basis.n[2];
        eps = Math.max(eps, 7e-8 * Math.max(Math.abs(x), Math.abs(y), Math.abs(z)));
      }
      xyz = local; u = 0; v = 1; coord = 2;
    }
    const edges = [];
    for (let i = 0; i < indices.length; i += 3) {
      const a = indices[i] * 3, b = indices[i + 1] * 3, c = indices[i + 2] * 3;
      if (a >= xyz.length || b >= xyz.length || c >= xyz.length) {
        check(false, 'Mesh index out of range on ' + name + '.', name + ' 的网格索引越界。');
      }
      const da = xyz[a + coord] - offset, db = xyz[b + coord] - offset, dc = xyz[c + coord] - offset;
      if (Math.min(da, db, dc) > eps || Math.max(da, db, dc) < -eps) continue;
      const points = [];
      function intersect(j, k, s, t) {
        if (Math.abs(s) <= eps) {
          points.push([xyz[j + u], -up * xyz[j + v]]);
        } else if (Math.abs(t) > eps && s * t < 0) {
          const f = s / (s - t);
          points.push([xyz[j + u] + f * (xyz[k + u] - xyz[j + u]),
            -up * (xyz[j + v] + f * (xyz[k + v] - xyz[j + v]))]);
        }
      }
      intersect(a, b, da, db); intersect(b, c, db, dc); intersect(c, a, dc, da);
      if (points.length === 2 && dist(points[0], points[1]) > 1e-8) edges.push(points);
    }
    return edges;
  }

  // Weld seam duplicates, including neighbours across a quantisation boundary.
  // Stop at branches: two disconnected profiles must never be joined by a chord.
  function paths(edges, eps) {
    const bins = new Map(), points = [], neighbours = [];
    function vertex(p) {
      const x = Math.floor(p[0] / eps), y = Math.floor(p[1] / eps);
      for (let i = -1; i <= 1; i++) {
        for (let j = -1; j <= 1; j++) {
          const bucket = bins.get((x + i) + ',' + (y + j));
          if (bucket) for (const id of bucket) if (dist(p, points[id]) <= eps) return id;
        }
      }
      const key = x + ',' + y, id = points.length;
      if (!bins.has(key)) bins.set(key, []);
      bins.get(key).push(id);
      points.push(p);
      neighbours.push(new Set());
      return id;
    }
    for (const edge of edges) {
      const a = vertex(edge[0]), b = vertex(edge[1]);
      if (a !== b) { neighbours[a].add(b); neighbours[b].add(a); }
    }
    const degree = neighbours.map(ns => ns.size), lines = [];
    function walk(i) {
      while (neighbours[i].size) {
        const line = [points[i]];
        let a = i;
        do {
          const b = neighbours[a].values().next().value;
          neighbours[a].delete(b);
          neighbours[b].delete(a);
          line.push(points[b]); a = b;
        } while (degree[a] === 2 && neighbours[a].size);
        lines.push(line);
      }
    }
    degree.forEach((n, i) => { if (n !== 2) walk(i); });
    for (let i = 0; i < degree.length; i++) walk(i);
    return lines;
  }

  function flatAxis(points, eps, check, name) {
    const b = extend(newBox(), points);
    const dim = b[2] - b[0] > b[3] - b[1] ? 0 : 1;
    let lo = points[0], hi = points[0];
    for (const p of points) {
      if (p[dim] < lo[dim]) lo = p;
      if (p[dim] > hi[dim]) hi = p;
    }
    check(hi && dist(hi, lo) > eps && points.every(p => pointDistance(p, lo, hi) <= eps),
      'No single flat section on ' + name + '.', name + ' 不能表示为单一平面截线。');
    return [lo, hi];
  }

  function surfaceGroups(part, pl, check) {
    const surfaces = new Map((part.surfaces || []).map(s => [s.surface_id, s]));
    const groups = new Map(), crossed = new Set();
    let member = part.id;
    for (const mesh of part.meshes) {
      if (decoration(mesh.material)) continue;
      const surface = surfaces.get(mesh.surface);
      if (surface?.member_id) member = surface.member_id;
      // Body walls in a viewer optical unit immediately follow their own faces.
      // Keep untagged walls separate from the refractive profile vertices.
      const edges = slice(mesh, pl, check, clean(part.id));
      if (!edges.length) continue;
      if (surface && mesh.material !== 'optic_edge' && mesh.material !== 'optic_rim' &&
          mesh.material !== 'aperture_outline') crossed.add(surface.surface_id);
      if (!groups.has(member)) groups.set(member, []);
      groups.get(member).push({material: mesh.material, surface, edges});
    }
    for (const surface of surfaces.values()) {
      // A stop may be just a prescription entry with no physical plate.
      if (surface.role === 'APERTURE_STOP' && !part.meshes.some(m => m.surface === surface.surface_id)) continue;
      const name = clean(part.id) + ' / ' + clean(surface.surface_id);
      check(crossed.has(surface.surface_id), 'No section of surface ' + name + '. The 3D view shows this system.',
        '没有切到光学表面 ' + name + '。可用三维视图查看。');
    }
    return groups;
  }

  function glass(obj, section, surfaces, eps, check, name, oblique) {
    const byFace = new Map();
    for (const mesh of section) {
      if (!mesh.surface) continue;
      if (!byFace.has(mesh.surface)) byFace.set(mesh.surface, []);
      byFace.get(mesh.surface).push(...mesh.edges);
    }
    // The surface table, not the order of mesh primitives, defines the media.
    const order = surfaces.filter(s => byFace.has(s));
    check(order.length >= 2, 'Incomplete refractive pair on ' + name + '.', name + ' 的折射面不完整。');
    obj.type = 'glass';
    obj.lines = paths(section.filter(m => !m.surface && m.material === 'optic_edge').flatMap(m => m.edges), eps);
    const wallPoints = obj.lines.flat();
    for (const face of order) {
      // Near a vertex fan a tilted cut can produce many tiny but distinct
      // segments. Preserve their topology before trying a wider seam weld.
      let curves = paths(byFace.get(face), oblique ? 1e-7 : eps);
      if (oblique && curves.length !== 1) curves = paths(byFace.get(face), eps);
      check(curves.length === 1 && dist(curves[0][0], curves[0].at(-1)) > eps,
        'A disconnected face cannot be filled on ' + name + '.', name + ' 的镜面轮廓不连续，不能可靠填充。');
      const curve = curves[0], a = curve[0], b = curve.at(-1);
      if (Math.abs(a[1] - b[1]) > eps ? a[1] > b[1] : a[0] > b[0]) curve.reverse();
      obj.surfaces.push(curve);
    }
    for (let j = 1; j < order.length; j++) {
      // A multi-surface element may contain a real air space. Never shade it.
      if (order[j - 1].medium_after === 'AIR' || order[j].medium_before === 'AIR') continue;
      const a = obj.surfaces[j - 1], b = obj.surfaces[j];
      // At a stepped edge on a cemented doublet each adjoining glass can
      // occupy a different radius. Use the actual edge-wall endpoints.
      const cuts = [[0, 0], [a.length - 1, b.length - 1]];
      for (const [n, cut] of cuts.entries()) {
        const limits = [a, b].map((curve, k) => {
          const at = cut[k], next = at + (n === 0 ? 1 : -1);
          const outer = curve[at], inner = curve[next];
          const candidates = wallPoints.filter(p => pointDistance(p, outer, inner) <= eps);
          return {outer, inner, candidates};
        });
        for (const [i, side] of limits.entries()) {
          const opposite = limits[1 - i].outer;
          if (dist(side.outer, side.inner) <= eps) continue;
          // Only trim a declared outer edge that meets the opposite wall.
          if (!side.candidates.some(p => dist(p, side.inner) <= eps)) continue;
          if (Math.abs(side.inner[0] - side.outer[0]) > eps) continue;
          if (Math.abs(side.inner[1] - opposite[1]) <= eps) cut[i] += n === 0 ? 1 : -1;
        }
      }
      obj.profiles.push(a.slice(cuts[0][0], cuts[1][0] + 1).concat(b.slice(cuts[0][1], cuts[1][1] + 1).reverse()));
    }
    check(obj.profiles.length, 'No glass volume on ' + name + '.', name + ' 没有可确认的玻璃截面。');
  }

  // The front of a plate, ordered along its width and split only where the surface has an opening.
  // A triangulated region with holes can leave a cut in fragments that end within the mesh tolerance.
  function pieces(edges, eps) {
    const whole = paths(edges, eps);
    if (whole.length < 2) return whole;
    const points = edges.flat(), far = p => points.reduce((a, b) => dist(a, p) >= dist(b, p) ? a : b);
    const a = far(points[0]), b = far(a), length = dist(a, b);
    const across = p => ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / length;
    const runs = [];
    for (const edge of edges.map(e => e.slice().sort((l, r) => across(l) - across(r)))
      .sort((l, r) => across(l[0]) - across(r[0]))) {
      const last = runs.at(-1);
      if (!last || across(edge[0]) - last.end > CHORD_MM) runs.push({end: across(edge[1]), points: edge});
      else { last.points.push(...edge); last.end = Math.max(last.end, across(edge[1])); }
    }
    return runs.map(run => run.points.sort((l, r) => across(l) - across(r))
      .filter((p, i, all) => !i || dist(p, all[i - 1]) > eps)).filter(line => line.length > 1);
  }

  // A hole goes through the element. Each piece of the front keeps the part of the body behind it, cut
  // straight back from the rim of the hole. Null when the body is not a simple plate.
  function pierced(front, back) {
    const a = front[0][0], b = front.at(-1).at(-1), length = dist(a, b);
    const across = p => ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / length;
    if (across(back[0]) > across(back.at(-1))) back.reverse();
    function behind(p) {
      const s = across(p), found = [];
      for (let i = 1; i < back.length; i++) {
        const u = across(back[i - 1]), v = across(back[i]);
        if (u === v || Math.min(u, v) > s || Math.max(u, v) <= s) continue;
        const t = (s - u) / (v - u);
        found.push({i, at: [0, 1].map(k => back[i - 1][k] + t * (back[i][k] - back[i - 1][k]))});
      }
      return found.length === 1 ? found[0] : null;
    }
    const cuts = front.map((line, i) => [i ? behind(line[0]) : {i: 1, at: back[0]},
      i + 1 < front.length ? behind(line.at(-1)) : {i: back.length - 1, at: back.at(-1)}]);
    if (!cuts.every(c => c[0] && c[1] && c[0].i <= c[1].i)) return null;
    return front.map((line, i) => {
      const [from, to] = cuts[i];
      return line.concat([to.at], back.slice(from.i, to.i).reverse(), [from.at]);
    });
  }

  function component(part, member, section, pl, check) {
    const name = clean(member), points = section.flatMap(m => m.edges.flat());
    const box = extend(newBox(), points);
    const eps = Math.max(2e-6, ...box.map(v => Math.abs(v) * 1.3e-7));
    const obj = {key: [part.id, String(member)], caption: name.slice(0, 26),
      pos: pl.xy(part.facts.position_mm), label: part.label, box, surfaces: [], lines: [], profiles: []};
    const face = section.find(m => FACES.has(m.material));
    const thin = section.find(m => m.material === 'thin_lens');
    const receiver = section.find(m => isReceiver(m.material));
    const stop = section.find(m => m.material === 'stop_plate');
    const surfaces = (part.surfaces || []).filter(s => (s.member_id || part.id) === member);
    if (part.facts.optical_role === 'prism') {
      const loops = paths(section.flatMap(m => m.edges), eps);
      check(loops.length === 1 && loops[0].length >= 4 && dist(loops[0][0], loops[0].at(-1)) <= eps,
        'Prism ' + name + ' does not form a closed outline.', '棱镜 ' + name + ' 未形成闭合轮廓。');
      obj.type = 'prism';
      const ring = loops[0].slice(0, -1);
      obj.profiles = [ring.filter((p, i) =>
        pointDistance(p, ring[(i + ring.length - 1) % ring.length], ring[(i + 1) % ring.length]) > eps)];
      check(obj.profiles[0].length >= 3, 'Degenerate prism outline.', '棱镜截面退化。');
    } else if (receiver) {
      obj.type = 'plane';
      obj.axis = flatAxis(receiver.edges.flat(), eps, check, name);
    } else if (stop) {
      obj.type = 'stop';
      obj.lines = paths(stop.edges, eps);
    } else if (thin) {
      obj.axis = flatAxis(points, eps, check, name);
      obj.f = thin.surface?.focal_length_mm;
      // Arrows on a lens symbol assert optical power. Leave an unlabelled
      // phase surface as a line instead of assigning it a sign.
      const powerTolerance = pl.basis ? Math.max(eps, TRACE_MM) : eps;
      obj.type = Number.isFinite(obj.f) && obj.f !== 0 &&
        Math.abs(obj.axis[0][0] - obj.axis[1][0]) <= powerTolerance ? 'thin' : 'plane';
    } else if (face && surfaces.length <= 1) {
      obj.type = face.material === 'polarization_plane' ? part.class.toLowerCase() : FACES.get(face.material);
      const active = pieces(face.edges, eps);
      obj.faces = active;
      const body = section.filter(m => !m.surface);
      const back = paths(body.flatMap(m => m.edges), eps);
      if (back.length) {
        // Follow both physical contours. A convex hull would flatten a curved
        // coated mirror or bridge a cut-out. The polarization axis is decorative. A block with all its
        // sides, such as a deflector, is its own outline.
        const block = back.length === 1 && dist(back[0][0], back[0].at(-1)) <= eps;
        const front = pieces(section.filter(m => m.surface).flatMap(m => m.edges), eps);
        const solid = block ? [back[0].slice(0, -1)] : front.length > 1 && back.length === 1 ? pierced(front, back[0]) : null;
        check(solid || (front.length === 1 && back.length === 1),
          'Incomplete plate on ' + name + '.', name + ' 的片体轮廓不完整。');
        const a = front[0], b = back[0];
        if (!solid && dist(a[0], b[0]) < dist(a[0], b.at(-1))) b.reverse();
        obj.profiles = solid || [a.concat(b)];
      } else {
        // A modulator or a single reflective surface has no substrate in
        // the scene. Retrace the face so closing the path adds no material.
        obj.profiles = active.map(line => line.concat(line.slice().reverse()));
      }
    } else {
      glass(obj, section, surfaces, eps, check, name, !!pl.basis);
    }
    return obj;
  }

  function readRays(scene, pl, check) {
    const rays = [], unique = new Map();
    for (const beam of scene.beams) {
      const main = beam.runs.find(r => r?.role === 'PRIMARY');
      if (!main) continue;
      const normal = p => pl.basis ? dot(pl.basis.n, p) : p[pl.coord];
      check(main.points.every(p => Math.abs(normal(p) - pl.offset) <= TRACE_MM),
        'A chief ray leaves this section.', '主光线超出所选截面。');
      const samples = beam.runs.filter(r => r?.role === 'PUPIL');
      const entry = beam.facts.source_element_id, parent = beam.facts.parent_path_id;
      const key = JSON.stringify([entry, parent, beam.wavelength_nm, main.points, samples.map(r => r.points)]);
      if (unique.has(key)) {
        unique.get(key).sourceIds.push(beam.id);
        continue;
      }
      const chief = main.points.map(pl.xy);
      const stations = chief.map(() => ({distanceMm: 0, incoming: null, outgoing: null, hits: []}));
      let first = -1;
      for (let i = 1; i < chief.length; i++) {
        const a = chief[i - 1], b = chief[i], length = dist(a, b);
        stations[i].distanceMm = stations[i - 1].distanceMm + length;
        if (!length) continue;
        if (first === -1) first = i - 1;
        // Canvas y is inverted. Direction vectors stay in physical (u,v).
        const direction = [(b[0] - a[0]) / length, (a[1] - b[1]) / length];
        stations[i - 1].outgoing = direction;
        stations[i].incoming = direction;
      }
      check(first >= 0, 'No in-plane ray direction on ' + clean(beam.id) + '.',
        clean(beam.id) + ' 缺少有效的面内传播方向。');
      const axis = stations[first].outgoing;
      const angle = Math.atan2(axis[1], axis[0]) * 180 / Math.PI;
      const projected = samples.map(run => ({run, line: run.points.map(pl.xy)}));
      // A point source has no positional spread at the first station. Use
      // the first plane with resolvable spread, keeping each sampled path intact.
      let pair = [];
      if (projected.length >= 2) {
        for (let j = first; j < chief.length; j++) {
          const dir = stations[j].incoming || stations[j].outgoing;
          if (!dir) continue;
          const at = projected.filter(p => p.line[j] && p.line.length > 1);
          if (at.length < 2) break;
          const rank = p => dir[0] * (p.line[j][1] - chief[j][1]) + dir[1] * (p.line[j][0] - chief[j][0]);
          at.sort((a, b) => rank(a) - rank(b));
          if (rank(at.at(-1)) - rank(at[0]) > 1e-7) { pair = at; break; }
        }
      }
      const ray = {id: 'ray-' + (rays.length + 1), sourceId: beam.id, sourceIds: [beam.id], entry, parent,
        lambda: beam.wavelength_nm, angle, main, chief, stations,
        pupils: pair.map(p => p.line), pupilRuns: pair.map(p => p.run)};
      unique.set(key, ray);
      rays.push(ray);
    }
    return rays;
  }

  function contacts(o) {
    if (o.faces) return o.faces;
    if (o.axis) return [o.axis];
    if (o.type === 'prism') return o.profiles.map(p => p.concat([p[0]]));
    return o.type === 'stop' ? o.lines : o.surfaces;
  }

  function touches(point, lines, tolerance) {
    return lines.some(path => path.some((v, i) => i && pointDistance(point, path[i - 1], v) <= tolerance));
  }

  function prepare(scene, plane, locale = 'en') {
    const check = checkFor(locale);
    // Re-resolve even when a cached plane was passed. A live scene can change
    // between choosing a plane and drawing it.
    const pl = inspect(scene, locale).find(p => {
      if (p.name !== plane?.name || !Number.isFinite(plane.offset) || Math.abs(p.offset - plane.offset) > TRACE_MM) {
        return false;
      }
      // Two rotated systems can have the same signed offset. A cached UV
      // section must still address the original basis in the updated scene.
      return !p.basis || ['u', 'v', 'n'].every(k => vec3(plane.basis?.[k]) &&
        Math.hypot(...sub(plane.basis[k], p.basis[k])) < 1e-7);
    });
    check(pl, 'Choose a valid section of this scene.', '请选择当前场景的有效截面。');
    const rays = readRays(scene, pl, check), optics = [], omitted = [], box = newBox();
    for (const ray of rays) {
      extend(box, ray.chief);
      if (ray.pupils.length) { extend(box, ray.pupils[0]); extend(box, ray.pupils.at(-1)); }
    }
    for (const part of scene.parts) {
      if (part.class === 'SOURCE') continue;
      if (part.meshes.every(m => decoration(m.material))) { omitted.push(part.id); continue; }
      const groups = surfaceGroups(part, pl, check);
      const observer = part.class === 'OBSERVATION_PLANE';
      check(groups.size || observer, 'This plane misses ' + clean(part.id) + '.',
        '当前截面未切到 ' + clean(part.id) + '。');
      for (const [member, section] of groups) {
        const obj = component(part, member, section, pl, check);
        const lines = contacts(obj), fp = part.facts.footprints;
        // A secondary path may share an ID with its primary. Require an actual vertex of a
        // drawn ray on the bounded measuring plane, not its extension. The chief ray of a
        // telescope ends at the central obstruction while the rays around it go on.
        if (observer && Array.isArray(fp) && fp.length &&
            !rays.some(r => fp.some(f => r.sourceIds.includes(f.path_id)) &&
              [r.chief, ...r.pupils].some(line => line.some(p => touches(p, lines, TRACE_MM))))) { omitted.push(part.id); continue; }
        obj.id = 'item-' + (optics.length + 1);
        obj.partId = obj.id;
        optics.push(obj);
        extend(box, [[obj.box[0], obj.box[1]], [obj.box[2], obj.box[3]]]);
        const weld = pl.basis ? Math.max(...obj.box.map(v => Math.abs(v) * 1.3e-7)) : 0;
        // The section of a curved face is a polyline within the mesh's chord tolerance of the traced surface.
        const curved = obj.surfaces.length || obj.faces?.some(line => line.length > 2);
        const tol = (curved ? CHORD_MM : 0) + TRACE_MM + weld;
        for (const r of rays) {
          for (const [i, p] of r.chief.entries()) {
            if (p[0] < obj.box[0] - tol || p[0] > obj.box[2] + tol ||
                p[1] < obj.box[1] - tol || p[1] > obj.box[3] + tol) continue;
            if (touches(p, lines, tol)) r.stations[i].hits.push(obj.key);
          }
        }
      }
    }
    // Passing an aperture or the mathematical extension of a monitor can
    // insert a straight waypoint. A real turn, however, needs a finite surface.
    const byPath = new Map();
    for (const ray of rays) for (const id of ray.sourceIds) byPath.set(id, ray);
    for (const ray of rays) {
      const parent = byPath.get(ray.parent);
      if (parent) {
        // A child starts at a recorded split, not the closest point of a
        // projected line. Do not infer an incident direction for a missing leg.
        const i = parent.chief.findIndex(p => dist(p, ray.chief[0]) <= TRACE_MM);
        check(i >= 0, 'Branch ' + clean(ray.sourceId) + ' has no recorded split on its parent.',
          clean(ray.sourceId) + ' 的分支起点与上游光路不吻合。');
        ray.parentStation = i;
      }
      for (let i = 1; i + 1 < ray.chief.length; i++) {
        const station = ray.stations[i];
        if (station.hits.length || !station.incoming || !station.outgoing) continue;
        const gap = pointDistance(ray.chief[i], ray.chief[i - 1], ray.chief[i + 1]);
        check(gap <= 2 * TRACE_MM, 'A bend on ' + clean(ray.sourceId) + ' misses the section surfaces.',
          clean(ray.sourceId) + ' 的光线转折点与当前截面中的光学表面不吻合。');
      }
    }
    const width = box[2] - box[0], height = box[3] - box[1];
    check(optics.length && width > TRACE_MM && height > TRACE_MM && box.every(Number.isFinite),
      'No optical section with a finite area.', '未找到具有有效宽高的光学截面。');
    const wave = [...new Set(rays.map(r => r.lambda))].sort((a, b) => a - b);
    return {k: 'import', pl, optics, omitted, rays, wave, box};
  }

  function paired(a, b, locale = 'en') {
    // The two cuts of an axial design share a scale, length and axis height.
    // A plane that cannot be paired is still available on its own.
    if (!a?.box || !b?.box || a.pl.basis || b.pl.basis || a.pl.u !== b.pl.u ||
        a.pl.v !== b.pl.coord || a.pl.coord !== b.pl.v) return null;
    if (a.rays.length !== b.rays.length || !a.rays.every((r, i) => r.main === b.rays[i].main)) return null;
    const rows = [a, b].sort((l, r) => l.pl.name < r.pl.name ? -1 : 1);
    const wave = rows[0].wave.filter(n => rows[1].wave.includes(n));
    const left = Math.min(a.box[0], b.box[0]), right = Math.max(a.box[2], b.box[2]);
    const centres = rows.map((r, i) => -r.pl.up * rows[1 - i].pl.offset);
    const half = Math.max(...rows.flatMap((r, i) => [centres[i] - r.box[1], r.box[3] - centres[i]]));
    if (!wave.length || !(right - left > TRACE_MM && half > TRACE_MM && half / (right - left) < 0.83)) return null;
    const sides = rows.map((r, i) => ({...r, box: [left, centres[i] - half, right, centres[i] + half]}));
    const pl = {name: rows.map(r => r.pl.name).join('+'), horizontal: a.pl.horizontal,
      vertical: rows.map(r => r.pl.vertical).join(/^zh/i.test(locale) ? '、' : ', '), paired: true};
    const optics = rows.flatMap(row => row.optics.map(o => ({...o, section: row.pl.name})));
    return {k: 'import-pair', pl, optics, sides, rays: rows.flatMap(r => r.rays), wave};
  }

  const api = {inspect, prepare, paired};
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (scope) scope.OSOFigureGeometry = api;
})(typeof window === 'undefined' ? null : window);
