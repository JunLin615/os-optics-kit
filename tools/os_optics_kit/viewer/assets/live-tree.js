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
   page of /api/tree/nodes): nodes are kept by node id, so a re-read never duplicates an entry.

   Scoped (window.OSOpticsTree.scope({mode, design, session, lineage}), from live.js scopeTo: the host named a design
   or a conversation): the tree is the scope's own, read from /api/tree/scope (tree_source.ScopedTrees) in groups:
   'design' the design's tree (".os-optics/designs/<id>"), its whole history; 'conversation' the nodes the
   conversation's attempts link; 'workspace' every design's tree under its title, then the workspace's own tree as
   "History (read-only)". Every node request names its group's store and the scope, and Inspect opens
   /audit?node=<id>@<design> for a design's node. A change of scope key starts over: nodes, refs, HEAD, selection, the
   open popover, the detail and its links all go, the remembered node is the new key's (sessionStorage per key), and an
   answer to a request made under the previous key is dropped (T.gen). The scope's tree is re-read when a cheap probe
   (?probe=1: its fingerprint) changes, on any tree event and every PROBE_MS. */
(function () {
  'use strict';

  var STORE_KEY = 'os_optics_tree_node', HISTORY = '~', PROBE_MS = 2000, SCOPES = ['design', 'conversation', 'workspace'];
  var T = {
    enabled: null, seq: null, nodes: Object.create(null), refs: {}, head: null, resyncing: false, again: false,
    buffer: [], selected: null, opened: false, detail: null, detailFor: null, key: '',
    // scoped: scope {mode, design, session, lineage} (null: the workspace's own tree, as before), its key, the groups
    // read for it ([{store, design, title, historical, listed, refs, head, nodes}]), their fingerprint, the selected
    // node's group, and the generation every answer is checked against
    scope: null, scopeKey: '', groups: null, fingerprint: null, store: null, gen: 0, probing: false
  };
  function storeKey() { return T.scope ? STORE_KEY + ':' + T.scopeKey : STORE_KEY; }
  function remembered() {
    try {
      var v = window.sessionStorage.getItem(storeKey()) || null;
      if (!T.scope) return { id: v, store: null };
      var at = v ? v.indexOf('@') : -1;   // node@store
      return at > 0 ? { id: v.slice(0, at), store: v.slice(at + 1) } : { id: null, store: null };
    } catch (e) { return { id: null, store: null }; }
  }
  T.selected = remembered().id;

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
  // the scope key as request parameters
  function scopeQuery() {
    var S = T.scope, q = 'scope=' + encodeURIComponent(S.mode);
    if (S.design) q += '&design=' + encodeURIComponent(S.design);
    if (S.session) q += '&session=' + encodeURIComponent(S.session);
    (S.lineage || []).forEach(function (l) { q += '&lineage=' + encodeURIComponent(l); });
    return q;
  }
  function groupOf(store) {
    if (!T.groups) return null;
    for (var i = 0; i < T.groups.length; i++) if (T.groups[i].store === store) return T.groups[i];
    return null;
  }
  function nodeQuery(store) { return '?store=' + encodeURIComponent(store) + '&' + scopeQuery(); }
  function auditHref(id, store) {
    // with the scope key: the server answers the Inspect page of a node only under a scope that shows it
    return '/audit?node=' + encodeURIComponent(id) + (store && store !== HISTORY ? '@' + encodeURIComponent(store) : '') +
      (T.scope ? '&' + scopeQuery() : '');
  }
  function scopedResync() {
    if (T.resyncing) { T.again = true; return; }
    T.resyncing = true;
    T.again = false;
    var gen = T.gen;
    fetchJSON('/api/tree/scope?' + scopeQuery()).then(function (doc) {
      if (gen !== T.gen) return;   // asked for under another scope key
      T.resyncing = false;
      T.enabled = true;
      T.fingerprint = doc.fingerprint || null;
      T.groups = (doc.groups || []).map(function (g) {
        var nodes = Object.create(null);
        (g.nodes || []).forEach(function (n) { if (n && typeof n.node_id === 'string') nodes[n.node_id] = n; });
        return { store: g.store, design: g.design || null, title: g.title || null, historical: !!g.historical,
                 listed: !!g.listed, refs: g.refs || {}, head: g.head || null, seq: g.tree_seq, nodes: nodes };
      });
      T.nodes = Object.create(null);
      T.groups.forEach(function (g) { for (var id in g.nodes) T.nodes[id] = g.nodes[id]; });
      T.seq = T.groups.reduce(function (n, g) { return n + (g.seq || 0); }, 0);
      if (T.selected && !(groupOf(T.store) && groupOf(T.store).nodes[T.selected])) {
        T.selected = null; T.store = null; T.detail = null; T.detailFor = null;   // gone from the scope
      }
      if (T.again) scopedResync();
      changed();
    }).catch(function (e) {
      if (gen !== T.gen) return;
      T.resyncing = false;
      if (e && e.status === 404) { T.enabled = false; changed(); return; }   // no --tree: no browser
      setTimeout(function () { if (gen === T.gen) scopedResync(); }, 2000);
    });
  }
  // a cheap look at the scope's fingerprint: a re-read only when it moved
  function probe() {
    if (!T.scope || T.probing || T.resyncing || T.enabled !== true || document.hidden) return;
    T.probing = true;
    var gen = T.gen;
    fetchJSON('/api/tree/scope?' + scopeQuery() + '&probe=1').then(function (doc) {
      T.probing = false;
      if (gen === T.gen && doc && doc.fingerprint !== T.fingerprint) scopedResync();
    }, function () { T.probing = false; });
  }
  setInterval(probe, PROBE_MS);
  function resync() {
    if (T.scope) { scopedResync(); return; }
    if (T.resyncing) { T.again = true; return; }
    T.resyncing = true;
    T.again = false;
    var gen = T.gen;
    fetchJSON('/api/tree/state').then(function (st) {
      return loadNodes(0, []).then(function (got) {
        if (gen !== T.gen) return;   // scoped meanwhile: this is the workspace tree's answer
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
      if (gen !== T.gen) return;
      T.resyncing = false;
      if (e && e.status === 404) { T.enabled = false; changed(); return; }   // no --tree: no browser
      setTimeout(function () { if (gen === T.gen) resync(); }, 2000);
    });
  }
  function message(m) {
    if (!m || typeof m !== 'object') return;
    if (T.scope) { if (T.groups === null) scopedResync(); else probe(); return; }   // the scope's tree has its own read
    if (T.resyncing || T.seq === null) { T.buffer.push(m); if (T.seq === null && !T.resyncing) resync(); return; }
    if (m.kind === 'hello') { if (m.tree_seq !== T.seq) resync(); return; }
    if (m.kind === 'resync') { resync(); return; }
    if (m.kind !== 'events') return;
    if (typeof m.tree_seq === 'number' && m.tree_seq <= T.seq) return;          // already read (a re-read was newer)
    if (m.from_seq !== T.seq) { resync(); return; }                              // dropped messages: re-read
    T.seq = m.tree_seq;
    if (m.refs) T.refs = m.refs;
    if (m.head) T.head = m.head;
    var from = m.from_seq, gen = T.gen;
    fetchJSON('/api/tree/nodes?limit=1000&after_seq=' + from).then(function (page) {
      if (gen !== T.gen) return;
      merge(page.nodes);
      if (page.more) resync();
      changed();
    }).catch(function () { if (gen === T.gen) resync(); });
    changed();
  }

  // a group of the tree: the workspace's own tree unscoped, else one group of the scope
  function groups() {
    return T.scope ? (T.groups || []) : [{ store: null, nodes: T.nodes, refs: T.refs, head: T.head, listed: false }];
  }
  // nodes reachable from the branches and HEAD, with the refs naming each (a listed group: every node it lists)
  function visible(G) {
    var on = Object.create(null), labels = Object.create(null);
    if (G.listed) { Object.keys(G.nodes).forEach(function (id) { on[id] = true; }); return { on: on, labels: labels }; }
    var tips = Object.keys(G.refs).sort().map(function (b) { return [b, G.refs[b]]; });
    if (G.head && G.head.node_id) tips.push(['HEAD', G.head.node_id]);
    tips.forEach(function (tip) {
      (labels[tip[1]] || (labels[tip[1]] = [])).push(tip[0]);
      var stack = [tip[1]];
      while (stack.length) {
        var id = stack.pop();
        if (on[id] || !G.nodes[id]) continue;
        on[id] = true;
        (G.nodes[id].parents || []).forEach(function (p) { stack.push(p); });
      }
    });
    return { on: on, labels: labels };
  }
  // tree order: roots first, children by commit seq (then time); a merge appears under its first parent
  function order(on, G) {
    var ids = Object.keys(on), kids = Object.create(null), roots = [];
    var key = function (id) { var n = G.nodes[id]; return [typeof n.seq === 'number' ? n.seq : 0, n.t || '', id]; };
    var cmp = function (a, b) {
      var x = key(a), y = key(b);
      return x[0] - y[0] || (x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : 0) || (x[2] < y[2] ? -1 : 1);
    };
    ids.forEach(function (id) {
      var p = (G.nodes[id].parents || [])[0];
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
  var head, titleEl, metaEl, list, detailEl, emptyEl, emptyText, emptyWhy, widenBtn;
  // why a scope's tree is empty: nodes are the milestones the assistant commits, not its runs
  var EMPTY_WHY = {
    design: 'This design has no saved milestone yet. A node appears when the assistant commits one (a baseline, an accepted change, the delivered design); runs and analyses show under the tabs without one.',
    conversation: 'This conversation has committed no milestone yet. A node appears when the assistant commits one (a baseline, an accepted change, the delivered design); runs and analyses show under the tabs without one.',
    workspace: 'No design of this workspace has a saved milestone yet.'
  };
  function renderEmpty() {
    if (!emptyEl) return;
    emptyText.textContent = LT('No nodes yet');
    var mode = T.scope ? T.scope.mode : null;
    emptyWhy.textContent = mode && EMPTY_WHY[mode] ? LT(EMPTY_WHY[mode]) : '';
    widenBtn.textContent = LT('Show the whole workspace');
    widenBtn.hidden = !(api.widen && mode && mode !== 'workspace');
  }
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
    emptyEl = el('p', 'vt-empty');
    emptyEl.hidden = true;
    emptyText = el('span', null, LT('No nodes yet'));
    emptyWhy = el('span', 'dt-why');
    widenBtn = el('button', 'dt-all');
    widenBtn.type = 'button';
    // the whole workspace, with the tree open on it (a change of scope closes the popover)
    widenBtn.addEventListener('click', function () { if (api.widen) { api.widen(); if (!T.opened) open(); } });
    emptyEl.appendChild(emptyText);
    emptyEl.appendChild(emptyWhy);
    emptyEl.appendChild(widenBtn);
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
  // the scope's name in the tree's header ('' unscoped)
  var SCOPE_LABEL = { design: 'Current design', conversation: 'This conversation', workspace: 'Whole workspace' };
  function groupTitle(G) {
    if (G.historical) return LT('History (read-only)');
    return G.title || LT('Untitled design');
  }
  function render() {
    if (!root || !T.opened) return;
    var gs = groups(), rows = [], heads = [];
    var branches = 0;
    gs.forEach(function (G) {
      var vis = visible(G), list0 = order(vis.on, G);
      branches += Object.keys(G.refs).length;
      // a group's heading: every group of the workspace and conversation scopes (one design's tree has none)
      if (T.scope && T.scope.mode !== 'design') heads.push(rows.length);
      if (T.scope && T.scope.mode !== 'design') rows.push({ group: G });
      list0.forEach(function (r) { r.G = G; r.labels = vis.labels[r.id] || []; rows.push(r); });
    });
    var count = rows.filter(function (r) { return !r.group; }).length;
    var meta = (T.scope ? LT(SCOPE_LABEL[T.scope.mode]) + ' · ' : '') +
      LT(branches === 1 ? '{n} branch' : '{n} branches', { n: branches }) + ' · ' +
      LT(count === 1 ? '{n} node' : '{n} nodes', { n: count }) + (T.scope ? '' : ' · seq ' + (T.seq === null ? '–' : T.seq));
    var key = JSON.stringify([meta, T.selected, T.store, LT.lang(), rows.map(function (r) {
      return r.group ? ['g', r.group.store, r.group.title] : [r.G.store, r.id, r.depth, r.last, r.guides, r.labels];
    })]);
    if (key !== T.key) {
      T.key = key;
      metaEl.textContent = meta;
      var had = root.contains(document.activeElement) && document.activeElement.getAttribute
        ? document.activeElement.getAttribute('data-node') : null;
      list.innerHTML = '';
      emptyEl.hidden = count > 0;
      renderEmpty();
      rows.forEach(function (r) {
        if (r.group) {
          var h = el('li', 'vt-row dt-group');
          h.setAttribute('role', 'presentation');
          h.setAttribute('data-store', r.group.store);
          var hl = el('div', 'vt-line');
          hl.appendChild(el('span', 'vt-note', groupTitle(r.group)));
          if (r.group.historical) hl.appendChild(el('b', 'vt-b', LT('read-only')));
          h.appendChild(hl);
          list.appendChild(h);
          return;
        }
        var n = r.G.nodes[r.id], store = r.G.store;
        var sel = r.id === T.selected && (!T.scope || store === T.store);
        var li = el('li', 'vt-row dt-row' + (sel ? ' sel' : ''));
        li.setAttribute('role', 'treeitem');
        li.setAttribute('aria-level', String(r.depth + 1));
        li.setAttribute('aria-selected', sel ? 'true' : 'false');
        li.setAttribute('data-node', r.id);
        if (store !== null) li.setAttribute('data-store', store);
        li.tabIndex = -1;
        var line = el('div', 'vt-line');
        var g = '';
        for (var j = 0; j < r.depth - 1; j++) g += r.guides[j] ? '│ ' : '  ';
        if (r.depth > 0) g += r.last ? '└─' : '├─';
        if (g) { var gsp = el('span', 'vt-g', g); gsp.setAttribute('aria-hidden', 'true'); line.appendChild(gsp); }
        line.appendChild(el('span', 'vt-id', short(r.id)));
        r.labels.forEach(function (name) {
          line.appendChild(el('b', 'vt-b ' + (name === 'HEAD' ? 'air' : 'cur'), name));
        });
        var sc = score(n);
        if (sc.text) line.appendChild(el('span', 'vt-score ' + sc.cls, sc.text));
        if (n.message) { var nt = el('span', 'vt-note', n.message); nt.title = n.message; line.appendChild(nt); }
        var a = el('a', 'vt-audit', '↗');
        inspectLink(a, auditHref(r.id, store));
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
    var id = T.selected, G = T.scope ? groupOf(T.store) : groups()[0];
    var n = id && G ? G.nodes[id] : null;
    detailEl.hidden = !n;
    if (!n) return;
    var store = G.store, want = (store || '') + '|' + id;
    if (T.detailFor !== want) {
      T.detailFor = want;
      T.detail = null;
      var gen = T.gen;
      fetchJSON('/api/tree/node/' + encodeURIComponent(id) + (T.scope ? nodeQuery(store) : '')).then(function (doc) {
        if (gen === T.gen && T.detailFor === want) { T.detail = doc; renderDetail(); }
      }).catch(function () { if (gen === T.gen && T.detailFor === want) { T.detail = { error: true }; renderDetail(); } });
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
    if (d && !d.error) {   // who committed the node, by its recorded provenance (never by its name or content)
      var roots = (d.provenance && d.provenance.conversations) || [], sc = T.scope;
      var mine = sc && sc.session ? [sc.session].concat(sc.lineage || []) : [];
      var who = el('div', 'dt-d-info', roots.length ? LT('Committed by {who}', { who: roots.map(function (r) {
        return mine.indexOf(r) >= 0 ? LT('this conversation') : LT('another conversation') + ' ' + String(r).slice(0, 12);
      }).join(', ') }) : LT('No recorded conversation'));
      who.setAttribute('data-conversation', roots.length ? (roots.some(function (r) { return mine.indexOf(r) >= 0; }) ? 'own' : 'other') : 'none');
      detailEl.appendChild(who);
    }
    var acts = el('div', 'dt-d-acts');
    var a = el('a', 'dt-open', LT('Inspect') + ' ↗');
    inspectLink(a, auditHref(id, store));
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
  // select node `id` (of group `store` when scoped: else the first group holding it)
  function select(id, store) {
    if (!id) return;
    if (T.scope) {
      var G = store !== undefined && store !== null ? groupOf(store) : null;
      if (!G) G = (T.groups || []).filter(function (g) { return !!g.nodes[id]; })[0] || null;
      if (!G || !G.nodes[id]) return;
      T.store = G.store;
    } else if (!T.nodes[id]) return;
    T.selected = id;
    try { window.sessionStorage.setItem(storeKey(), T.scope ? id + '@' + T.store : id); } catch (e) { /* private mode */ }
    T.detailFor = null;
    render();
  }
  function open() {
    if (!root || T.enabled !== true) return;
    T.opened = true;
    root.hidden = false;
    T.key = '';
    changed();
    var target = list.querySelector('.dt-row.sel') ||
      (T.selected && list.querySelector('[data-node="' + cssq(T.selected) + '"]')) || items()[items().length - 1];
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
      if (row) { focusRow(row); select(row.getAttribute('data-node'), row.getAttribute('data-store')); }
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
      else if ((key === 'Enter' || key === ' ') && e.target === row) select(row.getAttribute('data-node'), row.getAttribute('data-store'));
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
    renderEmpty();
    T.key = '';
    render();
    renderDetail();
  });
  // a new scope key ({mode, design, session, lineage}; null: the workspace's own tree): everything of the previous
  // one goes at once, then the new scope's tree is read
  function scope(info) {
    var next = info && SCOPES.indexOf(info.mode) >= 0
      ? { mode: info.mode, design: typeof info.design === 'string' ? info.design : null,
          session: typeof info.session === 'string' ? info.session : null,
          lineage: Array.isArray(info.lineage) ? info.lineage.filter(function (x) { return typeof x === 'string'; }) : [] }
      : null;
    var key = next ? JSON.stringify([next.mode, next.design, next.session, next.lineage]) : '';
    if (key === T.scopeKey && !!next === !!T.scope) return;
    T.gen++;
    T.scope = next;
    T.scopeKey = key;
    T.nodes = Object.create(null); T.refs = {}; T.head = null; T.seq = null; T.groups = null; T.fingerprint = null;
    T.buffer = []; T.resyncing = false; T.again = false; T.probing = false;
    T.detail = null; T.detailFor = null; T.key = '';
    var was = remembered();
    T.selected = was.id; T.store = was.store;
    if (detailEl) { detailEl.innerHTML = ''; detailEl.hidden = true; }
    if (list) list.innerHTML = '';
    if (T.opened) close(false);
    changed();
    if (T.enabled !== false) resync();
  }
  var api = window.OSOpticsTree = {
    onEnabled: null,
    widen: null,   // live.js: shows the whole workspace (the empty state offers it), null where it cannot
    enabled: function () { return T.enabled === true; },
    message: message,
    connected: function () { resync(); },
    select: function (id, store) { if (!T.opened) open(); select(id, store); },
    open: open,
    close: close,
    scope: scope,
    state: function () {
      return { enabled: T.enabled, seq: T.seq, nodes: Object.keys(T.nodes).length, refs: T.refs, selected: T.selected,
               store: T.store, scope: T.scope ? T.scope.mode : null, design: T.scope ? T.scope.design : null,
               groups: (T.groups || []).map(function (g) { return { store: g.store, title: g.title, historical: g.historical,
                                                                     nodes: Object.keys(g.nodes).length }; }) };
    }
  };
})();
