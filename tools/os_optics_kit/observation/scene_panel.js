/* Controls for an offline observation selection. Only the embedded, recorded subset changes visibility. */
(() => {
  "use strict";
  function start() {
    const v = window.__opensciViewer, side = document.querySelector("#main aside");
    if (!v || !side || !v.doc.observation) return;
    const d = v.doc.observation, hits = d.items;
    const make = (tag, text) => {
      const node = document.createElement(tag);
      if (text !== undefined) node.textContent = text;
      return node;
    };
    const sheet = make("style", [
      "#obs-selection{display:grid;gap:7px;overflow-wrap:anywhere;border-bottom:1px solid var(--line);padding-bottom:10px}",
      "#obs-selection h2{margin:2px 0;color:var(--ink)}",
      "#obs-selection select{width:100%;max-width:100%;min-width:0;min-height:30px;font:inherit;",
      "border:1px solid var(--line);background:var(--control);color:var(--ink);border-radius:4px;padding:4px}",
      "#obs-selection .obs-caption{color:var(--muted);font-size:12px;line-height:1.4}",
      "#obs-selection .obs-actions{display:flex;flex-wrap:wrap;gap:5px}",
      "#obs-selection .obs-note{color:var(--warn-ink);background:var(--warn-bg);padding:6px 8px;border-radius:4px}",
      ".obs-hit-label{display:none!important}",
      "#obs-selection details{font-size:12px}#obs-selection summary{cursor:pointer}",
      "#obs-selection details button{margin:4px 0 3px}",
      "@media(max-width:760px){#obs-selection{gap:5px}#obs-selection select{min-height:34px}}"
    ].join(""));
    document.head.append(sheet);
    const box = make("section");
    box.id = "obs-selection";
    side.prepend(box);
    const head = make("h2"), count = make("div"), detail = make("div"), hint = make("div"), notice = make("div");
    const family = make("select"), sample = make("select"), actions = make("div"), events = make("details");
    hint.className = detail.className = "obs-caption";
    detail.setAttribute("aria-live", "polite");
    notice.className = "obs-note";
    family.id = "obs-class";
    sample.id = "obs-sample";
    actions.className = "obs-actions";
    box.append(head, count, family, sample, detail, events, actions, notice, hint);
    const labels = {
      one_each: ["One reflection per group", "两组各一次"], other_odd: ["Other odd pairs", "其他双奇数阶"],
      x_only: ["Odd X only", "仅 X 奇数"], y_only: ["Odd Y only", "仅 Y 奇数"],
      even: ["Even pair", "双偶数阶"], zero: ["No reflection", "零反射"],
      bypass: ["Bypass", "绕行"], other: ["Other", "其他"], unknown: ["Unclassified", "未分类"]
    };
    const zh = () => document.documentElement.lang.startsWith("zh");
    const tr = (en, cn) => zh() ? cn : en;
    const label = key => Object.hasOwn(labels, key) ? tr(...labels[key]) : key;
    const xyz = a => a.map(x => Number(x.toPrecision(6))).join(", ");
    const vector = a => v.camera.position.clone().fromArray(a);
    const grouped = [...new Set(hits.map(h => h.class))];
    const visible = i => (!family.value || hits[i].class === family.value) &&
      (!sample.value || i === Number(sample.value));
    const isPath = hit => hit.points_mm.length > 0;
    const reflectionCount = hit => hit.events.filter(e => e.kind === "reflection").length;
    const reflections = hit => {
      const n = reflectionCount(hit);
      return tr(n + (n === 1 ? " reflection" : " reflections"), "反射 " + n + " 次");
    };
    const normals = d.normal && d.up;
    const frame = sign => {
      const b = v.focusBox.clone();
      if (d.receiver_outline?.length) b.setFromPoints(d.receiver_outline.map(vector));
      v.markView("receiver");
      v.useCamera(v.orthographic);
      v.frame(vector(d.normal).multiplyScalar(sign), vector(d.up), b);
    };
    function zoomEvents(h) {
      const b = v.focusBox.clone().setFromPoints(h.events.map(e => vector(e.point_mm)));
      const span = b.getSize(vector([0, 0, 0])).length();
      b.expandByScalar(span ? span * .4 : v.radius * .025);
      const dir = v.currentDirection(), up = v.camera.up.clone();
      v.markView(null);
      v.useCamera(v.orthographic);
      v.frame(dir, up, b);
    }
    v.markerObjects.forEach(({mesh, labelEl}) => {
      if (labelEl) labelEl.classList.add("obs-hit-label");
      if (normals) mesh.quaternion.setFromUnitVectors(vector([0, 1, 0]), vector(d.normal).normalize());
    });
    function refresh() {
      const group = hits.filter((_, i) => visible(i));
      const paths = group.filter(isPath);
      v.beamObjects.forEach(g => {
        const child = g.children.find(c => c.userData.beamId);
        if (!child) return;
        g.visible = v.mode !== "spaced" && visible(Number(child.userData.beamId.slice("sample-".length)));
        // The native viewer nests coincident beams by colour. These samples have
        // different trajectories. Use the same line weight for every class.
        const width = paths.length > 12 ? 1.6 : paths.length > 1 ? 2.2 : 3;
        for (const c of g.children) {
          c.material.linewidth = c.userData.casing ? width + 1 : c.material.dashed ? width * .7 : width;
        }
      });
      v.markerObjects.forEach(({mesh}, i) => mesh.scale.setScalar(visible(i) ? (group.length === 1 ? .36 : .22) : 0));
      v.requestRender();
      events.replaceChildren();
      events.hidden = true;
      if (group.length === 1) {
        const h = group[0];
        const refs = isPath(h) ? reflections(h) : tr("Hit only", "仅有落点");
        detail.textContent = [h.source_id, "#" + h.sample_index, h.wavelength_nm + " nm", refs,
          "(" + xyz(h.point_mm) + ") mm"].join(" · ");
        if (h.events.length) {
          events.hidden = false;
          events.append(make("summary", tr("Recorded interactions", "查看交互顺序")));
          const b = make("button", tr("Zoom to interactions", "放大交互位置"));
          b.type = "button";
          b.addEventListener("click", () => zoomEvents(h));
          events.append(b);
          for (const e of h.events) events.append(make("div",
            [e.surface_id, e.event, "(" + xyz(e.point_mm) + ") mm"].join(" · ")));
        }
      } else {
        detail.textContent = tr("Shown paths · " + paths.length, "显示 " + paths.length + " 条路径");
        const n = group.length - paths.length;
        if (n) detail.textContent += tr(" · Hits only · " + n, "，另有 " + n + " 个落点");
      }
      const notes = [];
      if (d.history_truncated) notes.push(tr("History was capped.", "历史记录有截断。"));
      if (d.coverage === "representatives") notes.push(tr("Recorded examples only.", "仅保留了代表样本。"));
      if (d.unresolved_crossings) notes.push(tr("Some crossings lack filter evidence.", "部分交点缺少筛选依据。"));
      if (!hits.length) notes.push(tr("No displayable hits in this selection.", "当前选择没有可显示的落点。"));
      if (paths.length < group.length) notes.push(tr("Only hits are drawn where path coordinates were not recorded.",
        "缺少路径坐标的样本仅显示落点。"));
      const limits = d.scope.recorded_limits;
      if (limits.planes?.[d.observation_id]?.power_complete === false) {
        notes.push(tr("Power at this receiver is incomplete.", "该面功率记录不完整。"));
      }
      if (limits.global_terminated_out_of_model_W) notes.push(tr("Some power left the model. Its destination is unknown.",
        "部分功率超出模型范围，去向未知。"));
      notice.textContent = notes.join(" ");
      notice.hidden = !notes.length;
    }
    function chooseSamples(keep) {
      const prior = sample.value;
      sample.replaceChildren(new Option(tr("All examples", "全部样例"), ""));
      hits.forEach((h, i) => {
        if (!family.value || h.class === family.value) {
          const n = isPath(h) ? reflections(h) : tr("Point", "点");
          sample.add(new Option((i + 1) + " · #" + h.sample_index + " · " + h.wavelength_nm + " nm · " + n, i));
        }
      });
      if (keep) sample.value = prior;
      sample.disabled = !hits.length;
      refresh();
    }
    function translate() {
      // PRIMARY is the renderer's solid-line role. Presence in this selection
      // says nothing about which interactions constitute the intended signal.
      const legend = document.querySelector("#beam-legend label span:last-child");
      if (legend) legend.textContent = tr("Recorded paths", "已记录路径");
      const axis = document.querySelector('[data-view="beam_axis"]');
      if (axis) {
        axis.hidden = !d.shown_paths;
        axis.textContent = tr("First path axis", "首路径轴");
      }
      head.textContent = tr("Receiver", "接收面") + " · " + d.observation_id;
      family.setAttribute("aria-label", tr("Path class", "路径类别"));
      sample.setAttribute("aria-label", tr("Displayed example", "显示样例"));
      count.textContent = tr(d.counted_crossings + " counted · " + d.matched_crossings + " matched",
        "计入 " + d.counted_crossings + " 次 · 匹配 " + d.matched_crossings + " 次");
      const prior = family.value;
      family.replaceChildren(new Option(tr("All shown classes", "全部显示类别"), ""));
      for (const key of grouped) {
        const n = hits.filter(h => h.class === key).length;
        family.add(new Option(label(key) + " · " + n + " / " + d.classes[key], key));
      }
      family.value = prior;
      family.disabled = !hits.length;
      actions.replaceChildren();
      if (normals) for (const sign of [1, -1]) {
        const b = make("button", tr("View from ", "从") + (sign === 1 ? "+n" : "−n") + tr("", " 侧看"));
        b.type = "button";
        b.addEventListener("click", () => frame(sign));
        actions.append(b);
      }
      const reset = make("button", tr("Whole scene", "全景"));
      reset.type = "button";
      reset.addEventListener("click", () => v.setView("iso"));
      actions.append(reset);
      hint.textContent = (d.geometry === "verified_run" ? tr("Verified run geometry. ", "已核对运行几何。")
        : tr("Reference planes only. ", "仅显示几何参考面。")) +
        tr("Classes show examples / matches. Colours denote classes. Symbols and counts do not measure power.",
           "各类显示样例数 / 匹配数。线色区分类别。标记大小和显示数量不代表功率。");
      chooseSamples(true);
    }
    family.addEventListener("change", () => chooseSamples(false));
    sample.addEventListener("change", refresh);
    document.querySelectorAll("#reset, #modes button").forEach(b => b.addEventListener("click", refresh));
    new MutationObserver(translate).observe(document.documentElement, {attributes: true, attributeFilter: ["lang"]});
    translate();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once:true});
  else start();
})();
