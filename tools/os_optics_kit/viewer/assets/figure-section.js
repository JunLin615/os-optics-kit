/* Adapt Engine optical sections to figure geometry, in the section's own frame.
 * Every [t,z] point is already placed and oriented by the Engine, including
 * compound members. Drawing coordinates are [z,-t] with the same scale in mm. */
(function (scope) {
  'use strict';

  function bounds(paths) {
    const box = [Infinity, Infinity, -Infinity, -Infinity];
    for (const path of paths) for (const [x, y] of path) {
      box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y);
      box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y);
    }
    return box;
  }

  function prepare(doc, locale = 'en') {
    const zh = /^zh/i.test(locale);
    function check(ok, en, cn) { if (!ok) throw new Error(zh ? cn : en); }
    const wrapped = Array.isArray(doc?.sections);
    check(!wrapped || doc.sections.length === 1,
      'Choose one optical section.', '请先选取一个光学截面。');
    const sec = wrapped ? doc.sections[0] : doc;
    check(sec?.schema === 'opensci.optical_section' && sec.schema_version === '1.0',
      'Expected an opensci.optical_section 1.0 document.', '请选择 opensci.optical_section 1.0 截面。');
    check(sec.length_unit === 'mm' && ['XZ', 'YZ'].includes(sec.plane),
      'Expected an XZ or YZ section in millimetres.', '请选择以毫米为单位的 XZ 或 YZ 截面。');
    const invalid = () => check(false, 'Incomplete optical section data.', '截面数据不完整。');
    function list(v) {
      if (v == null) return [];
      if (!Array.isArray(v)) invalid();
      return v;
    }
    function point(p) {
      check(Array.isArray(p) && p.length === 2 && p.every(Number.isFinite),
        'Invalid section coordinates.', '截面坐标无效。');
      return [p[1], -p[0]];
    }
    function line(points, minimum = 2) {
      if (!Array.isArray(points) || points.length < minimum) invalid();
      return points.map(point);
    }

    const optics = [], paths = [];
    function add(o, elementId, memberId, caption) {
      if (!elementId || typeof elementId !== 'string') invalid();
      const geometry = [...o.profiles, ...o.lines, ...o.symbol, o.ticks];
      if (o.axis) geometry.push(o.axis);
      o.box = bounds(geometry);
      if (!o.box.every(Number.isFinite)) return; // The cut missed this body.
      o.id = o.partId = 'item-' + (optics.length + 1);
      o.key = [elementId, memberId || elementId];
      o.caption = String(caption || memberId || elementId).replace(/[\x00-\x1f\x7f]/g, ' ').slice(0, 26);
      o.pos = [(o.box[0] + o.box[2]) / 2, (o.box[1] + o.box[3]) / 2];
      optics.push(o);
      paths.push([o.box.slice(0, 2), o.box.slice(2)]);
    }
    for (const e of list(sec.elements)) {
      if (!e) invalid();
      // Each medium is its own polygon. A cemented interface, a stepped rim
      // or a concave face must not be reconstructed from an outer hull.
      const profiles = list(e.media).map(m => line(m?.polygon, 3));
      for (const plate of [e.substrate, e.plate]) if (plate) {
        const pieces = list(plate.polygons);
        for (const p of pieces.length ? pieces : [plate.polygon]) profiles.push(line(p, 3));
      }
      const lines = [], ticks = [], symbol = list(e.symbol).map(p => line(p));
      for (const surface of list(e.surfaces)) {
        if (!surface) invalid();
        for (const seg of list(surface.segments)) lines.push(line(seg?.points));
        for (const p of list(surface.clear_aperture_ticks)) ticks.push(point(p));
      }
      const kind = e.model_kind;
      const o = { type: e.plate ? 'filter' : 'glass', profiles, lines, ticks, symbol, modelKind: kind };
      if (kind === 'APERTURE_STOP') {
        // When the opening reaches the outline only its two ticks are present.
        // Joining them across the clear aperture would draw an opaque bar.
        o.type = 'stop';
      } else if (kind === 'IDEAL_THIN_LENS' || kind === 'TABULATED_THIN_LENS') {
        const pts = lines.flat().sort((a, b) => a[1] - b[1]);
        if (pts.length < 2) invalid();
        o.type = 'thin'; o.axis = [pts[0], pts.at(-1)];
      } else if (e.substrate && profiles.length === 1 && e.surfaces?.length === 1 && lines.length) {
        const s = e.surfaces[0];
        o.type = s.role === 'REFLECT' ? 'mirror' : s.role === 'SPLIT' ? 'splitter' : 'filter';
        // The middle of a face can be absent, at a hole or outside its surface domain.
        o.faces = lines.every((seg, i) => !i || seg[0].every((v, j) => v === lines[i - 1].at(-1)[j])) ?
          [lines.flat()] : lines;
      }
      add(o, e.element_id, e.member_id, e.label);
    }
    for (const em of list(sec.emitters)) {
      const outline = line(em?.outline);
      add({ type: 'emitter', lines: [outline.concat([outline[0]])], profiles: [], ticks: [], symbol: [] },
        em.element_id, null, em.label);
    }
    for (const plane of list(sec.observation_planes)) {
      if (!Array.isArray(plane?.t_mm) || plane.t_mm.length !== 2) invalid();
      const axis = plane.t_mm.map(t => point([t, plane.z_mm]));
      add({ type: 'plane', axis, profiles: [], lines: [], ticks: [], symbol: [] }, plane.observation_id);
    }

    // A path and its source are separate identities. The factory's pupil_fans
    // contains counts only. All drawable samples come from the section itself.
    const groups = new Map(), rays = [];
    for (const r of list(sec.rays)) {
      if (!r || typeof r.path_id !== 'string' || !r.path_id) invalid();
      if (r.role != null && r.role !== 'CHIEF' && r.role !== 'PUPIL') invalid();
      const lambda = r.wavelength_nm ?? null, source = r.source_element_id ?? null;
      if (source !== null && typeof source !== 'string') invalid();
      if (lambda !== null && !(Number.isFinite(lambda) && lambda > 0)) invalid();
      if (!Array.isArray(r.points)) invalid();
      // A chief reference after an obstruction is an axis, not transmitted light.
      const end = r.reference_from;
      if (end != null && (!Number.isInteger(end) || end < 0 || end >= r.points.length)) invalid();
      const pts = end == null ? r.points : r.points.slice(0, end + 1);
      if (pts.length < 2) continue;
      const xy = line(pts), start = xy[0];
      const next = xy.find(p => p[0] !== start[0] || p[1] !== start[1]);
      if (!next) continue;
      const key = JSON.stringify([source, r.path_id, lambda, r.display_role || 'PRIMARY']);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({ row: r, points: pts, xy, start, next });
      paths.push(xy);
    }
    for (const group of groups.values()) {
      const chiefs = group.filter(p => p.row.role === 'CHIEF' || (p.row.role == null && p.row.ray_index === 0));
      check(chiefs.length <= 1, 'Ambiguous chief ray in section.', '同一条路径含有多条主光线。');
      const ref = chiefs[0] || group[0];
      const dx = ref.next[0] - ref.start[0], dy = ref.next[1] - ref.start[1];
      // A point emitter can give every sample the same starting point.
      const side = p => dx * (p[1] - ref.start[1]) - dy * (p[0] - ref.start[0]);
      group.sort((a, b) => side(a.start) - side(b.start) || side(a.next) - side(b.next));
      // Unlabelled fans have no declared chief. Use an actual middle sample
      // for the drawing centre, never an average or an inferred trajectory.
      const mid = chiefs[0] || group[Math.floor(group.length / 2)], others = group.filter(p => p !== mid);
      const r = mid.row, sourceId = r.source_element_id ?? null, pathId = r.path_id;
      const projectedAngle = Math.atan2(mid.start[1] - mid.next[1], mid.next[0] - mid.start[0]) * 180 / Math.PI;
      const field = sourceId != null && doc.angles?.[sourceId];
      const angle = Number.isFinite(field) ? field : projectedAngle;
      const parent = r.parent_path_id ?? (r.from_source === false ? true : null);
      rays.push({ id: 'ray-' + (rays.length + 1), entry: sourceId || pathId, sourceId, pathId, parent,
        lambda: r.wavelength_nm ?? null, angle, projectedAngle, sampled: !chiefs.length,
        role: chiefs.length ? 'CHIEF' : 'SAMPLE', displayRole: r.display_role || 'PRIMARY',
        chief: mid.xy, pupils: others.map(p => p.xy),
        main: { points: mid.points }, pupilRuns: others.map(p => ({ points: p.points })) });
    }
    const wave = [...new Set(rays.map(r => r.lambda).filter(Number.isFinite))].sort((a, b) => a - b);
    const box = bounds(paths), w = box[2] - box[0], h = box[3] - box[1];
    check(Number.isFinite(w + h) && Math.max(w, h) > 0,
      'No drawable geometry in this section.', '此截面中没有可绘制的几何数据。');
    // A single plane or a pure axial ray also needs a non-degenerate viewport.
    if (!w) { box[0] -= h / 2; box[2] += h / 2; }
    if (!h) { box[1] -= w / 4; box[3] += w / 4; }
    const pl = { name: sec.plane, normal: sec.plane === 'XZ' ? 'Y' : 'X', offset: 0,
      horizontal: 'Z', vertical: sec.plane[0] };
    return { k: 'import', nativeSection: true, pl, wave, box, optics, rays, excluded: list(sec.excluded),
      reference: sec.reference_element_id };
  }

  scope.OSOFigureSection = { prepare };
})(typeof window === 'object' ? window : typeof module === 'object' ? module.exports : globalThis);
