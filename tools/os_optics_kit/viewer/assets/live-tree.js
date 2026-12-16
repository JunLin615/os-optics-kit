/* The command center's design-tree browser (view --live --tree, #143).

   A popover (#dtree, a non-modal dialog styled like the version tree) toggled by the TREE button: the workspace
   design tree's branches and nodes as a role=tree (roots first, children by commit order) with branch and HEAD
   badges, each node's metrics score and message; selecting a node (click, Enter or Space) pins it and shows its
   render source and run status, with a link that opens the same node in the classic inspection page
   (/audit?node=<id>): inside this page when it is embedded (live-inspect.js), in a new tab standalone. Selection is read-only: it changes only this page (never a branch ref or HEAD) and stays on its
   node as new commits arrive.

   Updates come on the page's one SSE stream (/api/events, event "tree", passed in by live.js through
   window.OSOpticsTree.message): {kind: "events", from_seq, tree_seq} adds the new nodes (fetched after from_seq);
   a from_seq other than the page's tree_seq (dropped messages), {kind: "resync"} (a journal rotation, a seq gap, a
   ref or HEAD move that made earlier nodes reachable again, a reset or an unreadable read), a hello naming another
   tree_seq, or a reconnect (window.OSOpticsTree.connected) re-reads the authoritative state (/api/tree/state and every
   page of /api/tree/nodes): nodes are kept by node id, so a re-read never duplicates an entry. */
(function () {
  'use strict';

  var STORE_KEY = 'os_optics_tree_node';
  var T = {
    enabled: null, seq: null, nodes: Object.create(null), refs: {}, head: null, resyncing: false, again: false,
    buffer: [], selected: null, opened: false, detail: null, detailFor: null, key: ''
  };
  try { T.selected = window.sessionStorage.getItem(STORE_KEY) || null; } catch (e) { T.selected = null; }

  // the Live page's strings (live-i18n.js); English when it is absent
  var LT = window.LT || (function () {
    var f = function (t, v) { return String(t).replace(/\{(\w+)\}/g, function (m, k) { return v && k in v ? v[k] : m; }); };
    f.word = function (w) { return w; }; f.lang = function () { return 'en'; }; f.onChange = function () {}; return f;
  })();
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function fetchJSON(url) {
    return fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) { var err = new Error('HTTP ' + r.status); err.status = r.status; throw err; }
      return r.json();
    });
  }
  function short(id) { return String(id || '').slice(0, 12); }
  // an Inspect link (live-inspect.js): embedded, it opens the audit page inside this page (no new window); standalone,
  // in a new tab as before
  function inspectLink(a, url) {
    if (window.OSOpticsInspect) { window.OSOpticsInspect.link(a, url); return; }
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
  }
  function cssq(s) { return String(s).replace(/["\\]/g, '\\$&'); }

  // ------------------------------------------------------------------------------------------------ data
  // every page: by commit seq, and by offset among the nodes no commit added (listed first)
  function loadNodes(after, acc, offset) {
    offset = offset || 0;
    return fetchJSON('/api/tree/nodes?limit=1000&after_seq=' + after + '&offset=' + offset).then(function (page) {
      var all = acc.concat(page.nodes || []);
      var nextAfter = page.next_after_seq, nextOffset = page.next_offset || 0;
      if (page.more && (nextAfter > after || (nextAfter === after && nextOffset > offset))) {
        return loadNodes(nextAfter, all, nextAfter === after ? nextOffset : 0);
      }
      return { page: page, nodes: all };
    });
  }
  function merge(list) {
    (list || []).forEach(function (n) { if (n && typeof n.node_id === 'string') T.nodes[n.node_id] = n; });
  }
  function resync() {
    if (T.resyncing) { T.again = true; return; }
    T.resyncing = true;
    T.again = false;
    fetchJSON('/api/tree/state').then(function (st) {
      return loadNodes(0, []).then(function (got) {
        T.enabled = true;
        T.nodes = Object.create(null);
        merge(got.nodes);
        T.refs = got.page.refs || st.refs || {};
        T.head = got.page.head || st.head || null;
        T.seq = typeof got.page.tree_seq === 'number' ? got.page.tree_seq : st.tree_seq;
        T.resyncing = false;
        var buffered = T.buffer;
        T.buffer = [];
        buffered.forEach(message);
        if (T.again) resync();
        changed();
      });
    }).catch(function (e) {
      T.resyncing = false;
      if (e && e.status === 404) { T.enabled = false; changed(); return; }   // no --tree: no browser
      setTimeout(resync, 2000);
    });
  }
  function message(m) {
    if (!m || typeof m !== 'object') return;
    if (T.resyncing || T.seq === null) { T.buffer.push(m); if (T.seq === null && !T.resyncing) resync(); return; }
    if (m.kind === 'hello') { if (m.tree_seq !== T.seq) resync(); return; }
    if (m.kind === 'resync') { resync(); return; }
    if (m.kind !== 'events') return;
    if (typeof m.tree_seq === 'number' && m.tree_seq <= T.seq) return;          // already read (a re-read was newer)
    if (m.from_seq !== T.seq) { resync(); return; }                              // dropped messages: re-read
    T.seq = m.tree_seq;
    if (m.refs) T.refs = m.refs;
    if (m.head) T.head = m.head;
    var from = m.from_seq;
    fetchJSON('/api/tree/nodes?limit=1000&after_seq=' + from).then(function (page) {
      merge(page.nodes);
      if (page.more) resync();
      changed();
    }).catch(function () { resync(); });
    changed();
  }

  // nodes reachable from the branches and HEAD, with the refs naming each
  function visible() {
    var on = Object.create(null), labels = Object.create(null);
    var tips = Object.keys(T.refs).sort().map(function (b) { return [b, T.refs[b]]; });
    if (T.head && T.head.node_id) tips.push(['HEAD', T.head.node_id]);
    tips.forEach(function (tip) {
      (labels[tip[1]] || (labels[tip[1]] = [])).push(tip[0]);
      var stack = [tip[1]];
      while (stack.length) {
        var id = stack.pop();
        if (on[id] || !T.nodes[id]) continue;
        on[id] = true;
        (T.nodes[id].parents || []).forEach(function (p) { stack.push(p); });
      }
    });
    return { on: on, labels: labels };
  }
  // tree order: roots first, children by commit seq (then time); a merge appears under its first parent
  function order(on) {
    var ids = Object.keys(on), kids = Object.create(null), roots = [];
    var key = function (id) { var n = T.nodes[id]; return [typeof n.seq === 'number' ? n.seq : 0, n.t || '', id]; };
    var cmp = function (a, b) {
      var x = key(a), y = key(b);
      return x[0] - y[0] || (x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : 0) || (x[2] < y[2] ? -1 : 1);
    };
    ids.forEach(function (id) {
      var p = (T.nodes[id].parents || [])[0];
      if (p && on[p]) (kids[p] || (kids[p] = [])).push(id); else roots.push(id);
    });
    var out = [], seen = Object.create(null);
    var walk = function (id, depth, last, guides) {
      if (seen[id]) return;
      seen[id] = true;
      out.push({ id: id, depth: depth, last: last, guides: guides });
      var ch = (kids[id] || []).sort(cmp);
      var g = depth >= 1 ? guides.concat([!last]) : [];
      ch.forEach(function (c, i) { walk(c, depth + 1, i === ch.length - 1, g); });
    };
    roots.sort(cmp).forEach(function (r, i) { walk(r, 0, i === roots.length - 1, []); });
    return out;
  }

  // ------------------------------------------------------------------------------------------------ view
  var btn = $('treebtn'), root = $('dtree');
  var head, titleEl, metaEl, list, detailEl, emptyEl;
  if (root) {
    root.innerHTML = '';
    root.tabIndex = -1;
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-label', LT('Design tree'));
    head = el('div', 'vt-h');
    titleEl = el('span', 'vt-title', LT('Design tree'));
    metaEl = el('span', 'vt-meta');
    head.appendChild(titleEl);
    head.appendChild(metaEl);
    list = el('ul', 'vt-tree dt-tree');
    list.setAttribute('role', 'tree');
    list.setAttribute('aria-label', LT('Design-tree nodes'));
    emptyEl = el('p', 'vt-empty', LT('No nodes yet'));
    emptyEl.hidden = true;
    detailEl = el('div', 'dt-detail');
    detailEl.setAttribute('role', 'status');
    detailEl.hidden = true;
    root.appendChild(head);
    root.appendChild(list);
    root.appendChild(emptyEl);
    root.appendChild(detailEl);
  }

  function score(n) {
    var m = n.metrics;
    if (!m) return { text: '', cls: '' };
    if (!m.items) return { text: '✓', cls: 'met' };
    return { text: m.met + '/' + m.items, cls: m.met === m.items ? 'met' : 'unmet' };
  }
  var wasEnabled = null;
  function changed() {
    if (T.enabled !== wasEnabled) {
      wasEnabled = T.enabled;
      // the command center draws an attempt's node link (◆) only while the tree is enabled
      if (api.onEnabled) { try { api.onEnabled(T.enabled === true); } catch (e) { /* the page goes on */ } }
    }
    if (btn) {
      btn.hidden = T.enabled !== true;
      btn.setAttribute('aria-expanded', T.opened ? 'true' : 'false');
      btn.classList.toggle('on', T.opened);
    }
    render();
  }
  function items() { return list ? Array.prototype.slice.call(list.querySelectorAll('[role=treeitem]')) : []; }
  function focusRow(row) {
    if (!row) return;
    items().forEach(function (r) { r.tabIndex = -1; });
    row.tabIndex = 0;
    row.focus();
  }
  function render() {
    if (!root || !T.opened) return;
    var vis = visible(), rows = order(vis.on);
    var branches = Object.keys(T.refs).length;
    var meta = LT(branches === 1 ? '{n} branch' : '{n} branches', { n: branches }) + ' · ' +
      LT(rows.length === 1 ? '{n} node' : '{n} nodes', { n: rows.length }) + ' · seq ' + (T.seq === null ? '–' : T.seq);
    var key = JSON.stringify([meta, T.selected, rows.map(function (r) {
      return [r.id, r.depth, r.last, r.guides, vis.labels[r.id] || []];
    })]);
    if (key !== T.key) {
      T.key = key;
      metaEl.textContent = meta;
      var had = root.contains(document.activeElement) && document.activeElement.getAttribute
        ? document.activeElement.getAttribute('data-node') : null;
      list.innerHTML = '';
      emptyEl.hidden = rows.length > 0;
      rows.forEach(function (r) {
        var n = T.nodes[r.id];
        var li = el('li', 'vt-row dt-row' + (r.id === T.selected ? ' sel' : ''));
        li.setAttribute('role', 'treeitem');
        li.setAttribute('aria-level', String(r.depth + 1));
        li.setAttribute('aria-selected', r.id === T.selected ? 'true' : 'false');
        li.setAttribute('data-node', r.id);
        li.tabIndex = -1;
        var line = el('div', 'vt-line');
        var g = '';
        for (var j = 0; j < r.depth - 1; j++) g += r.guides[j] ? '│ ' : '  ';
        if (r.depth > 0) g += r.last ? '└─' : '├─';
        if (g) { var gs = el('span', 'vt-g', g); gs.setAttribute('aria-hidden', 'true'); line.appendChild(gs); }
        line.appendChild(el('span', 'vt-id', short(r.id)));
        (vis.labels[r.id] || []).forEach(function (name) {
          line.appendChild(el('b', 'vt-b ' + (name === 'HEAD' ? 'air' : 'cur'), name));
        });
        var sc = score(n);
        if (sc.text) line.appendChild(el('span', 'vt-score ' + sc.cls, sc.text));
        if (n.message) { var nt = el('span', 'vt-note', n.message); nt.title = n.message; line.appendChild(nt); }
        var a = el('a', 'vt-audit', '↗');
        inspectLink(a, '/audit?node=' + encodeURIComponent(r.id));
        a.tabIndex = -1;
        a.title = LT('Inspect node {id}', { id: short(r.id) });
        a.setAttribute('aria-label', LT('Inspect node {id}', { id: short(r.id) }));
        line.appendChild(a);
        li.appendChild(line);
        list.appendChild(li);
      });
      var stop = (had && list.querySelector('[data-node="' + cssq(had) + '"]')) ||
        list.querySelector('.dt-row.sel') || items()[items().length - 1];
      if (stop) stop.tabIndex = 0;
      if (had && stop) stop.focus();
    }
    renderDetail();
  }
  function renderDetail() {
    if (!detailEl) return;
    var id = T.selected, n = id ? T.nodes[id] : null;
    detailEl.hidden = !n;
    if (!n) return;
    if (T.detailFor !== id) {
      T.detailFor = id;
      T.detail = null;
      fetchJSON('/api/tree/node/' + encodeURIComponent(id)).then(function (doc) {
        if (T.detailFor === id) { T.detail = doc; renderDetail(); }
      }).catch(function () { if (T.detailFor === id) { T.detail = { error: true }; renderDetail(); } });
    }
    detailEl.innerHTML = '';
    var top = el('div', 'dt-d-h');
    top.appendChild(el('span', 'vt-id', short(id)));
    top.appendChild(el('span', 'vt-note', n.message || ''));
    detailEl.appendChild(top);
    var d = T.detail, info = el('div', 'dt-d-info');
    if (!d) info.textContent = LT('Resolving render source…');
    else if (d.error) info.textContent = LT('This node cannot be read now.');
    else {
      var render = d.render || {}, run = d.run_status || {};
      info.textContent = LT('Shown as {what}', { what: LT(render.label || render.source || '?') }) +
        (run.state && run.state !== 'none' ? ' · ' + LT('run {state}', { state: LT.word(run.state) }) : '') +
        ((run.attempts || []).length ? ' · ' + LT(run.attempts.length > 1 ? '{n} linked attempts' : '{n} linked attempt', { n: run.attempts.length }) : '');
      info.setAttribute('data-source', render.source || '');
    }
    detailEl.appendChild(info);
    var acts = el('div', 'dt-d-acts');
    var a = el('a', 'dt-open', LT('Inspect') + ' ↗');
    inspectLink(a, '/audit?node=' + encodeURIComponent(id));
    acts.appendChild(a);
    ((d && d.run_status && d.run_status.attempts) || []).forEach(function (x) {
      if (!x.attempt_key) return;
      var l = el('a', 'vt-audit', x.attempt_key + ' ↗');
      inspectLink(l, '/audit?stream=' + encodeURIComponent(x.attempt_key));
      l.title = LT('Audit attempt {key} ({status})', { key: x.attempt_key, status: LT.word(x.status || '') });
      acts.appendChild(l);
    });
    detailEl.appendChild(acts);
  }
  function select(id) {
    if (!id || !T.nodes[id]) return;
    T.selected = id;
    try { window.sessionStorage.setItem(STORE_KEY, id); } catch (e) { /* private mode */ }
    T.detailFor = null;
    render();
  }
  function open() {
    if (!root || T.enabled !== true) return;
    T.opened = true;
    root.hidden = false;
    T.key = '';
    changed();
    var target = (T.selected && list.querySelector('[data-node="' + cssq(T.selected) + '"]')) || items()[items().length - 1];
    if (target) focusRow(target); else root.focus();
  }
  function close(returnFocus) {
    if (!root || !T.opened) return;
    T.opened = false;
    root.hidden = true;
    changed();
    if (returnFocus && btn) btn.focus();
  }
  if (btn) btn.addEventListener('click', function () { if (T.opened) close(true); else open(); });
  if (root) {
    root.addEventListener('click', function (e) {
      var t = e.target;
      if (t.closest && t.closest('a')) return;
      var row = t.closest && t.closest('[role=treeitem]');
      if (row) { focusRow(row); select(row.getAttribute('data-node')); }
    });
    root.addEventListener('keydown', function (e) {
      var key = e.key, rows = items();
      if (key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); return; }
      var row = e.target && e.target.closest ? e.target.closest('[role=treeitem]') : null;
      if (!row) return;
      var i = rows.indexOf(row), handled = true;
      if (key === 'ArrowDown') focusRow(rows[Math.min(i + 1, rows.length - 1)]);
      else if (key === 'ArrowUp') focusRow(rows[Math.max(i - 1, 0)]);
      else if (key === 'Home') focusRow(rows[0]);
      else if (key === 'End') focusRow(rows[rows.length - 1]);
      else if ((key === 'Enter' || key === ' ') && e.target === row) select(row.getAttribute('data-node'));
      else handled = false;
      if (handled) { e.preventDefault(); e.stopPropagation(); }
    });
    document.addEventListener('pointerdown', function (e) {
      if (!T.opened || root.contains(e.target) || (btn && btn.contains(e.target))) return;
      // the workspace layout docks the tree as a column beside the stage (live-workspace.css): it covers nothing, so a
      // press elsewhere (orbiting the stage, a tab, a fold) leaves it open; TREE and Escape (in the tree) close it
      if (document.documentElement.getAttribute('data-os-optics-layout') === 'workspace') return;
      close(false);
    }, true);
  }

  // a language switch: the fixed labels, then the open view drawn again
  LT.onChange(function () {
    if (!root) return;
    root.setAttribute('aria-label', LT('Design tree'));
    titleEl.textContent = LT('Design tree');
    list.setAttribute('aria-label', LT('Design-tree nodes'));
    emptyEl.textContent = LT('No nodes yet');
    T.key = '';
    render();
    renderDetail();
  });
  var api = window.OSOpticsTree = {
    onEnabled: null,
    enabled: function () { return T.enabled === true; },
    message: message,
    connected: function () { resync(); },
    select: function (id) { if (!T.opened) open(); select(id); },
    open: open,
    close: close,
    state: function () {
      return { enabled: T.enabled, seq: T.seq, nodes: Object.keys(T.nodes).length, refs: T.refs, selected: T.selected };
    }
  };
})();
