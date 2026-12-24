/* The command center's design-tree browser (view --live --tree, #143): a requirement's tree, summary first.

   A popover (#dtree, a non-modal dialog styled like the version tree) toggled by the TREE button; the workspace
   layout docks it as a column. What it shows, top down (live-tree.css):
     - the requirement as the root: its name, its statement (cut to a few lines, the whole text one press away) and
       one status line (solutions, milestones, the chosen solution). The workspace-wide tree of an earlier kit has no
       requirement record: its root is "History". The whole-workspace scope shows one root per requirement, folded
       except the current one;
     - under it its solutions: title or name, status (in progress, abandoned with its reason, chosen), node and
       milestone counts, last activity, the newest target metrics (pass or fail where the data says so) and the runs in
       progress. A solution that starts from a node of another solution hangs under that solution, at that node when it
       is on screen ("from b1·3"). The chosen solution's path is highlighted; an abandoned solution is dimmed and its
       nodes are folded until asked for;
     - under a solution its milestones, oldest first; the nodes between two milestones are one row ("12 nodes") that
       opens in place, so a tree of thousands of nodes draws a row for what a person reads, never one per node;
     - a node the tree's records assign to no solution goes to one folded group at the end.
   A node row shows its label (<solution>·<ordinal>), its message, who wrote it (this conversation or another) and
   when; selecting it (click, Enter or Space) pins it and shows its detail: label, solution, marks, whether it was
   recorded automatically, its render source and run status, its full id, and a link that opens it in the classic
   inspection page (/audit?node=<id>): inside this page when it is embedded (live-inspect.js), in a new tab standalone.
   Selection is read-only: it changes only this page (never a branch ref or HEAD) and stays on its node as new commits
   arrive. Rows that open are buttons with aria-expanded; the arrow keys move over buttons and nodes alike.

   "This conversation only" narrows every tree to the nodes this conversation wrote and their ancestors on the same
   solution. The filter is the page's: document.documentElement.dataset.conversationOnly is "1" while it is on, and an
   "oso:conversation-only" CustomEvent on document ({on, conversation, lineage}) announces a change. The tree reads
   both, and its own small toggle (shown when the page named a conversation) sets the same value and fires the same
   event. What is on is always read from the attribute after the event: a page that cannot do what the toggle asked
   (live.js setOnly) answers with its own event and puts the attribute back, inside the toggle's own dispatch.

   Data. A tree without solution records or marks (every tree of an earlier kit) reads the same: the server derives
   its solutions and labels (tree_source.py), and a server that sends none of the new fields still draws (a node's
   solution is then the branch of its commit, and every node is a milestone).

   Updates come on the page's one SSE stream (/api/events, event "tree", passed in by live.js through
   window.OSOpticsTree.message): {kind: "events", from_seq, tree_seq} adds the new nodes (fetched after from_seq);
   a from_seq other than the page's tree_seq (dropped messages), {kind: "resync"} (a journal rotation, a seq gap, a
   ref or HEAD move that made earlier nodes reachable again, a reset, an unreadable read, or the viewer now showing
   the tree of another requirement: the current one), a hello naming another tree or tree_seq, or a reconnect
   (window.OSOpticsTree.connected) re-reads the authoritative state (/api/tree/state and every page of
   /api/tree/nodes): nodes are kept by node id, so a re-read never duplicates an entry.

   Scoped (window.OSOpticsTree.scope({mode, design, session, lineage}), from live.js scopeTo: the host named a
   requirement or a conversation): the tree is the scope's own, read from /api/tree/scope (tree_source.ScopedTrees) in
   groups: 'design' the requirement's whole tree (".os-optics/designs/<id>"); 'conversation' the nodes the conversation
   committed; 'workspace' every requirement's tree, then the workspace's own tree as "History". Every node request
   names its group's store and the scope, and Inspect opens /audit?node=<id>@<design> for a requirement's node. A
   change of scope key starts over: nodes, refs, HEAD, selection, what was opened, the open popover, the detail and
   its links all go, the remembered node is the new key's (sessionStorage per key), and an answer to a request made
   under the previous key is dropped (T.gen). The scope's tree is re-read when a cheap probe (?probe=1: its
   fingerprint, which a commit, a mark, a solution record, the requirement's record and a run that starts or ends all
   change) differs, on any tree event and every PROBE_MS. */
(function () {
  'use strict';

  var STORE_KEY = 'os_optics_tree_node', HISTORY = '~', PROBE_MS = 2000, SCOPES = ['design', 'conversation', 'workspace'];
  // rows drawn at once for an opened group of nodes (the rest: "Show N earlier nodes"), metrics on a solution's row,
  // and the deepest indent drawn
  var FOLD_PAGE = 200, METRICS_SHOWN = 3, MAX_DEPTH = 8, STATEMENT_SHORT = 140;
  var T = {
    enabled: null, seq: null, nodes: Object.create(null), refs: {}, head: null, resyncing: false, again: false,
    buffer: [], selected: null, opened: false, detail: null, detailFor: null, key: '',
    // scoped: scope {mode, design, session, lineage} (null: the workspace's own tree, as before), its key, the groups
    // read for it ([{store, design, title, historical, listed, refs, head, nodes, requirement, solutions, ...}]),
    // their fingerprint, the selected node's group, and the generation every answer is checked against
    scope: null, scopeKey: '', groups: null, fingerprint: null, store: null, gen: 0, probing: false, stale: false,
    // unscoped: what /api/tree/state says of the tree's requirement and solutions
    info: null, infoBusy: false, infoAgain: false,
    // what the viewer opened or closed (row key -> true | false; absent: the row's default), how many pages of an
    // opened group are drawn, a node to bring on screen at the next draw, and the conversation (with the
    // conversations it was rewound from) an "oso:conversation-only" event named
    open: Object.create(null), pages: Object.create(null), reveal: null, conv: null, convLineage: []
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
  function plural(n, one, many) { return LT(n === 1 ? one : many, { n: n }); }
  // a recorded time in the viewer's own zone: "12-18 21:16" (the year too when it is another one)
  function when(t) {
    var d = typeof t === 'string' ? new Date(t) : null;
    if (!d || isNaN(d.getTime())) return '';
    var p = function (n) { return (n < 10 ? '0' : '') + n; };
    var s = p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
    return d.getFullYear() === new Date().getFullYear() ? s : d.getFullYear() + '-' + s;
  }
  function figure(v) {
    if (typeof v !== 'number' || !isFinite(v)) return null;
    var a = Math.abs(v);
    if (a !== 0 && (a < 0.001 || a >= 1e6)) return v.toExponential(2);
    return String(Number(v.toPrecision(4)));
  }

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
  // unscoped: the store of the tree the viewer opened (the current requirement's, else the workspace's own)
  function baseStore() {
    var R = T.info && T.info.requirement;
    return R && typeof R.id === 'string' && R.id ? R.id : HISTORY;
  }
  // whether what the panel shows holds node `id` (of `store`: a requirement id or '~'; null: any group)
  function holds(id, store) {
    if (!id || T.enabled !== true) return false;
    var any = store === undefined || store === null;
    if (T.scope) {
      if (!any) { var G = groupOf(store); return !!(G && nodeOf(G, id)); }
      return (T.groups || []).some(function (g) { return !!nodeOf(g, id); });
    }
    return (any || store === baseStore()) && !!T.nodes[id];
  }
  function auditHref(id, store) {
    if (!store && !T.scope) store = baseStore();
    // with the scope key: the server answers the Inspect page of a node only under a scope that shows it
    return '/audit?node=' + encodeURIComponent(id) + (store && store !== HISTORY ? '@' + encodeURIComponent(store) : '') +
      (T.scope ? '&' + scopeQuery() : '');
  }
  // what a tree's document says of its requirement and solutions ({requirement, solutions, chosen, running, ...}),
  // as the group's own fields; a server that says none leaves them null and the solutions are read from the nodes
  function about(doc) {
    doc = doc || {};
    return { requirement: doc.requirement && typeof doc.requirement === 'object' ? doc.requirement : null,
             solutions: Array.isArray(doc.solutions) ? doc.solutions.filter(function (s) { return s && typeof s.name === 'string'; }) : null,
             chosen: typeof doc.chosen === 'string' ? doc.chosen : null,
             running: typeof doc.running === 'number' ? doc.running : 0,
             truncated: !!doc.truncated, nodeCount: typeof doc.node_count === 'number' ? doc.node_count : null };
  }
  // a tree larger than its document: the milestones the solutions list that are not among the nodes sent still get
  // their row (label, message, time and marks are in the solution's own entry)
  function extras(solutions, nodes) {
    var out = Object.create(null);
    (solutions || []).forEach(function (s) {
      (Array.isArray(s.milestones) ? s.milestones : []).forEach(function (m) {
        if (!m || typeof m.node_id !== 'string' || nodes[m.node_id]) return;
        var at = typeof m.label === 'string' ? m.label.lastIndexOf('·') : -1;
        out[m.node_id] = { node_id: m.node_id, parents: [], message: m.message || null, t: m.t || null, solution: s.name,
                           ordinal: at >= 0 ? Number(m.label.slice(at + 1)) || null : null, label: m.label || null,
                           milestone: true, marks: Array.isArray(m.marks) ? m.marks : ['milestone'], auto: false,
                           conversations: [], metrics: null, partial: true };
      });
    });
    return out;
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
        var G = about(g);
        G.store = g.store; G.design = g.design || null; G.title = g.title || null; G.historical = !!g.historical;
        G.listed = !!g.listed; G.refs = g.refs || {}; G.head = g.head || null; G.seq = g.tree_seq; G.nodes = nodes;
        G.more = G.truncated && !G.listed ? extras(G.solutions, nodes) : Object.create(null);
        return G;
      });
      T.nodes = Object.create(null);
      T.groups.forEach(function (g) { for (var id in g.nodes) T.nodes[id] = g.nodes[id]; });
      T.seq = T.groups.reduce(function (n, g) { return n + (g.seq || 0); }, 0);
      if (T.selected && !(groupOf(T.store) && nodeOf(groupOf(T.store), T.selected))) {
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
  // a cheap look at the scope's fingerprint: a re-read only when it moved. Unscoped, the nodes come with the stream;
  // what the open panel says of its solutions (their status, the runs in progress) is read again instead. A closed
  // panel draws nothing: it reads nothing either (every run start and end would re-read the whole scope), and reads
  // the scope again when it opens
  function probe() {
    if (!T.scope) { if (T.opened && T.enabled === true && T.seq !== null && !T.resyncing && !document.hidden) refreshInfo(); return; }
    if (T.probing || T.resyncing || T.enabled !== true || document.hidden) return;
    if (!T.opened) { T.stale = true; return; }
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
        T.info = about(st);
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
  // unscoped: the solutions' own facts (status, title, metrics, runs in progress) after new nodes arrived; the nodes
  // themselves are on screen already (each names its solution)
  function refreshInfo() {
    if (T.scope) return;
    if (T.infoBusy) { T.infoAgain = true; return; }
    T.infoBusy = true;
    T.infoAgain = false;
    var gen = T.gen;
    var done = function () { T.infoBusy = false; if (gen === T.gen && T.infoAgain) refreshInfo(); };
    fetchJSON('/api/tree/state').then(function (st) {
      if (gen === T.gen && !T.scope) { T.info = about(st); changed(); }
      done();
    }, done);
  }
  function message(m) {
    if (!m || typeof m !== 'object') return;
    if (T.scope) { if (T.groups === null) scopedResync(); else probe(); return; }   // the scope's tree has its own read
    if (T.resyncing || T.seq === null) { T.buffer.push(m); if (T.seq === null && !T.resyncing) resync(); return; }
    if (m.kind === 'hello') { if (m.tree_seq !== T.seq || (m.store && m.store !== baseStore())) resync(); return; }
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
      refreshInfo();
    }).catch(function () { if (gen === T.gen) resync(); });
    changed();
  }

  // a group of the tree: the workspace's own tree unscoped, else one group of the scope
  function groups() {
    if (T.scope) return T.groups || [];
    var I = T.info || about(null);
    return [{ store: null, nodes: T.nodes, more: Object.create(null), refs: T.refs, head: T.head, listed: false,
              historical: !I.requirement, title: null, requirement: I.requirement, solutions: I.solutions,
              chosen: I.chosen, running: I.running, truncated: false, nodeCount: null }];
  }
  function nodeOf(G, id) { return G.nodes[id] || (G.more && G.more[id]) || null; }
  // the nodes a group shows: every node its document lists (the server lists the reachable ones); unscoped, where
  // nodes are added as they arrive, the ones still reachable from a branch or HEAD
  function shown(G) {
    var ids = Object.keys(G.nodes);
    if (T.scope || G.listed) return ids.concat(Object.keys(G.more || {}));
    var on = Object.create(null);
    var tips = Object.keys(G.refs).map(function (b) { return G.refs[b]; });
    if (G.head && G.head.node_id) tips.push(G.head.node_id);
    tips.forEach(function (tip) {
      var stack = [tip];
      while (stack.length) {
        var id = stack.pop();
        if (on[id] || !G.nodes[id]) continue;
        on[id] = true;
        (G.nodes[id].parents || []).forEach(function (p) { stack.push(p); });
      }
    });
    return ids.filter(function (id) { return on[id]; });
  }
  // a node's solution: what the tree's records say; from a server that says nothing, the branch of its commit
  function solutionOf(n) {
    if (typeof n.solution === 'string' && n.solution) return n.solution;
    return n.solution === undefined && typeof n.commit_branch === 'string' && n.commit_branch ? n.commit_branch : null;
  }
  function isMilestone(n) { return n.milestone !== false || (Array.isArray(n.marks) && n.marks.length > 0); }
  function byAge(G) {
    return function (a, b) {
      var x = nodeOf(G, a), y = nodeOf(G, b);
      var ox = typeof x.ordinal === 'number' ? x.ordinal : null, oy = typeof y.ordinal === 'number' ? y.ordinal : null;
      if (ox !== null && oy !== null && ox !== oy) return ox - oy;
      var sx = typeof x.seq === 'number' ? x.seq : 0, sy = typeof y.seq === 'number' ? y.seq : 0;
      return sx - sy || ((x.t || '') < (y.t || '') ? -1 : (x.t || '') > (y.t || '') ? 1 : 0) || (a < b ? -1 : a > b ? 1 : 0);
    };
  }

  // ------------------------------------------------------------------------------------------------ the filter
  // the conversation of the page (and the conversations it was rewound from): the scope's, else the one the page
  // announced with the filter (the workspace's own tree is shown unscoped: its conversation comes with the event)
  function mine() {
    if (T.scope && T.scope.session) return [T.scope.session].concat(T.scope.lineage || []);
    return T.conv ? [T.conv].concat(T.convLineage) : [];
  }
  function filterOn() { return document.documentElement.getAttribute('data-conversation-only') === '1'; }
  function setFilter(on) {
    if (on) document.documentElement.setAttribute('data-conversation-only', '1');
    else document.documentElement.removeAttribute('data-conversation-only');
    var own = mine();
    var detail = { on: !!on, conversation: own[0] || null, lineage: own.slice(1) };
    document.dispatchEvent(new CustomEvent('oso:conversation-only', { detail: detail }));
  }
  document.addEventListener('oso:conversation-only', function (e) {
    var d = e && e.detail;
    if (d && 'conversation' in d) {   // the page's word on whose conversation this is (null: none is open here)
      T.conv = typeof d.conversation === 'string' && d.conversation ? d.conversation : null;
      T.convLineage = T.conv && Array.isArray(d.lineage) ? d.lineage.filter(function (x) { return typeof x === 'string' && x && x !== T.conv; }) : [];
    }
    T.key = '';
    render();
  });
  // the value itself, should a page set it without the event
  if (window.MutationObserver) {
    new MutationObserver(function () { render(); })
      .observe(document.documentElement, { attributes: true, attributeFilter: ['data-conversation-only'] });
  }
  // the nodes a conversation wrote, and their ancestors on the same solution
  function narrowed(G, ids, own) {
    var keep = Object.create(null);
    ids.forEach(function (id) {
      var n = nodeOf(G, id);
      if (!(n.conversations || []).some(function (c) { return own.indexOf(c) >= 0; })) return;
      var s = solutionOf(n), at = id;
      while (at && !keep[at]) {
        var m = nodeOf(G, at);
        if (!m || (at !== id && solutionOf(m) !== s)) break;
        keep[at] = true;
        at = (m.parents || [])[0];
      }
    });
    return ids.filter(function (id) { return keep[id]; });
  }

  // ------------------------------------------------------------------------------------------------ rows
  function isOpen(key, byDefault) { return key in T.open ? T.open[key] : byDefault; }
  function ident(G) { return G.store === null ? '' : G.store; }
  // The rows of one group, top down: {k: 'root' | 'sol' | 'node' | 'fold' | 'page' | 'earlier' | 'loose', ...}.
  // Only what is on screen becomes a row: a closed group of nodes is one row whatever it holds.
  function rowsOf(G, out, single) {
    var own = mine(), narrow = filterOn() && own.length > 0;
    var all = shown(G), ids = narrow ? narrowed(G, all, own) : all;
    var partial = narrow || G.listed;          // the rows are a part of the tree: its counts are the rows' own
    var S = ident(G), by = Object.create(null), loose = [], cmp = byAge(G);
    ids.forEach(function (id) {
      var s = solutionOf(nodeOf(G, id));
      if (s === null) loose.push(id); else (by[s] || (by[s] = [])).push(id);
    });
    Object.keys(by).forEach(function (s) { by[s].sort(cmp); });
    loose.sort(cmp);
    // the solutions: the tree's own list first (oldest first), then the ones only the nodes name
    var meta = Object.create(null), names = [];
    (G.solutions || []).forEach(function (s) {
      meta[s.name] = s;
      if (!partial || by[s.name]) names.push(s.name);
    });
    Object.keys(by).filter(function (s) { return !meta[s]; }).sort(function (a, b) { return cmp(by[a][0], by[b][0]); })
      .forEach(function (s) { names.push(s); });
    var known = Object.create(null);
    names.forEach(function (s) { known[s] = true; });
    // where a solution starts: the node its record names, else (no record read) its first node's parent in another one
    var from = Object.create(null), kids = Object.create(null), top = [];
    names.forEach(function (s) {
      var m = meta[s], f = null;
      if (m && m.from && typeof m.from.node === 'string') f = { node: m.from.node, solution: m.from.solution || null };
      else if ((!m || m.from === undefined) && by[s]) {
        var p = (nodeOf(G, by[s][0]).parents || [])[0], pn = p ? nodeOf(G, p) : null, ps = pn ? solutionOf(pn) : null;
        if (ps !== null && ps !== s) f = { node: p, solution: ps };
      }
      from[s] = f && f.solution && f.solution !== s && known[f.solution] ? f : null;
    });
    names.forEach(function (s) {   // a start that loops back on itself hangs from the requirement
      var seen = Object.create(null), at = s;
      while (at && from[at]) { if (seen[at]) { from[s] = null; break; } seen[at] = true; at = from[at].solution; }
    });
    names.forEach(function (s) { if (from[s]) (kids[from[s].solution] || (kids[from[s].solution] = [])).push(s); else top.push(s); });
    // the chosen solution's path: it, the solutions it descends from, and their nodes up to where the next one starts
    var chosen = G.chosen && known[G.chosen] ? G.chosen : names.filter(function (s) { return meta[s] && meta[s].status === 'chosen'; })[0] || null;
    var path = Object.create(null);
    for (var c = chosen, upTo = Infinity; c; c = from[c] ? from[c].solution : null) {
      path[c] = upTo;
      var a = from[c] ? nodeOf(G, from[c].node) : null;
      upTo = a && typeof a.ordinal === 'number' ? a.ordinal : 0;
    }
    // a node to bring on screen: its root, its solution and the solutions that one hangs from are opened
    var reveal = T.reveal && T.reveal.store === G.store && ids.indexOf(T.reveal.id) >= 0 ? T.reveal.id : null;
    if (reveal) {
      T.open['r|' + S] = true;
      var rs = solutionOf(nodeOf(G, reveal));
      if (rs === null) T.open['u|' + S] = true;
      for (var hop = 0; rs && hop < 64; hop++) { T.open['s|' + S + '|' + rs] = true; rs = from[rs] ? from[rs].solution : null; }
    }

    var milestones = 0, running = G.running || 0;
    names.forEach(function (s) {
      milestones += partial || !G.truncated || !meta[s] ? (by[s] || []).filter(function (id) { return isMilestone(nodeOf(G, id)); }).length
        : meta[s].milestone_count || 0;
      running += meta[s] && Array.isArray(meta[s].running) ? meta[s].running.length : 0;
    });
    var total = partial || !G.truncated || G.nodeCount === null ? ids.length : G.nodeCount;
    var current = !!(T.scope && T.scope.mode === 'workspace' && T.scope.design && G.store === T.scope.design);
    var rootOpen = isOpen('r|' + S, single || current || !(T.scope && T.scope.mode === 'workspace'));
    var R = G.requirement;
    out.push({ k: 'root', key: 'r|' + S, store: G.store, open: rootOpen, historical: !R,
               name: R ? R.name || G.title || null : null, statement: R ? R.statement || null : null,
               all: isOpen('t|' + S, false), solutions: names.length, milestones: milestones, nodes: total,
               chosen: chosen ? (meta[chosen] && meta[chosen].title) || chosen : null, running: running,
               current: current, narrow: narrow });
    var counts = { nodes: total, solutions: names.length, all: all.length };
    if (!rootOpen) return counts;

    function label(id) { var n = nodeOf(G, id); return n && n.label ? n.label : null; }
    function nodeRow(id, depth, s) {
      var n = nodeOf(G, id);
      out.push({ k: 'node', key: 'n|' + S + '|' + id, store: G.store, id: id, depth: depth, n: n,
                 onpath: s !== null && s in path && (typeof n.ordinal !== 'number' || n.ordinal <= path[s]) });
    }
    function solution(s, depth) {
      var m = meta[s] || {}, list = by[s] || [], status = m.status || 'active';
      var open = isOpen('s|' + S + '|' + s, status !== 'abandoned');
      var counted = partial || !G.truncated || typeof m.nodes !== 'number';
      var last = list.length ? nodeOf(G, list[list.length - 1]) : null;
      out.push({ k: 'sol', key: 's|' + S + '|' + s, store: G.store, name: s, depth: depth, open: open,
                 title: m.title || null, status: status, reason: m.reason || null, has: list.length > 0,
                 from: from[s] ? { label: label(from[s].node), solution: (meta[from[s].solution] || {}).title || from[s].solution } : null,
                 nodes: counted ? list.length : m.nodes,
                 milestones: counted ? list.filter(function (id) { return isMilestone(nodeOf(G, id)); }).length : m.milestone_count || 0,
                 last: partial || !m.last ? (last ? last.t : null) : m.last.t,
                 metrics: m.metrics && Array.isArray(m.metrics.items) ? m.metrics.items : [],
                 running: Array.isArray(m.running) ? m.running.length : 0, onpath: s in path, chosen: s === chosen });
      var hang = (kids[s] || []).slice(), hung = Object.create(null);
      function hangAt(at) {   // the solutions that start at one of these nodes
        hang.forEach(function (c) {
          if (!hung[c] && at.indexOf(from[c].node) >= 0) { hung[c] = true; solution(c, depth + 1); }
        });
      }
      if (open) {
        // a tree larger than its document: the solution's earlier nodes are counted, not listed; the count stands
        // where they would be, after the earlier milestones the solution's own entry still names
        var missing = counted ? 0 : m.nodes - list.length;
        var earlier = function () {
          if (missing > 0) out.push({ k: 'earlier', key: 'e|' + S + '|' + s, depth: depth + 1, count: missing });
          missing = 0;
        };
        var run = [];
        var flush = function () {
          if (!run.length) return;
          var part = run, key = 'f|' + S + '|' + s + '|' + part[0];
          run = [];
          if (reveal && part.indexOf(reveal) >= 0) {
            T.open[key] = true;
            T.pages[key] = Math.max(T.pages[key] || 1, Math.ceil((part.length - part.indexOf(reveal)) / FOLD_PAGE));
          }
          var isopen = isOpen(key, false);
          out.push({ k: 'fold', key: key, depth: depth + 1, count: part.length, open: isopen, onpath: s in path && path[s] === Infinity });
          if (!isopen) { hangAt(part); return; }
          var from0 = Math.max(0, part.length - FOLD_PAGE * (T.pages[key] || 1));   // its newest nodes first on screen
          if (from0 > 0) { out.push({ k: 'page', key: 'p|' + key, fold: key, depth: depth + 1, count: from0 }); hangAt(part.slice(0, from0)); }
          part.slice(from0).forEach(function (id) { nodeRow(id, depth + 1, s); hangAt([id]); });
        };
        list.forEach(function (id) {
          var n = nodeOf(G, id);
          if (!n.partial) earlier();
          if (!isMilestone(n)) { run.push(id); return; }
          flush();
          nodeRow(id, depth + 1, s);
          hangAt([id]);
        });
        flush();
        earlier();
      }
      hang.forEach(function (c) { if (!hung[c]) { hung[c] = true; solution(c, depth + 1); } });   // its start is not on screen
    }
    top.forEach(function (s) { solution(s, 1); });
    if (loose.length) {
      var lopen = isOpen('u|' + S, false);
      out.push({ k: 'loose', key: 'u|' + S, depth: 1, count: loose.length, open: lopen });
      if (lopen) {
        var lkey = 'u|' + S, lfrom = Math.max(0, loose.length - FOLD_PAGE * (T.pages[lkey] || 1));
        if (lfrom > 0) out.push({ k: 'page', key: 'p|' + lkey, fold: lkey, depth: 1, count: lfrom });
        loose.slice(lfrom).forEach(function (id) { nodeRow(id, 2, null); });
      }
    }
    return counts;
  }

  // ------------------------------------------------------------------------------------------------ view
  var btn = $('treebtn'), root = $('dtree');
  var head, titleEl, metaEl, toolsEl, filterBtn, list, detailEl, emptyEl, emptyText, emptyWhy, widenBtn, unfilterBtn;
  // why a scope's tree is empty: a node is a finished run or a saved milestone
  var EMPTY_WHY = {
    design: 'This requirement has no node yet. A node appears when a run finishes with a result, or when the assistant saves a milestone.',
    conversation: 'This conversation has written no node yet. A node appears when a run finishes with a result, or when the assistant saves a milestone.',
    workspace: 'No requirement of this workspace has a node yet.'
  };
  var NARROW_WHY = 'This conversation has written no node here yet. The other conversations of this requirement have.';
  function renderEmpty(narrowedOut) {
    if (!emptyEl) return;
    emptyText.textContent = LT('No nodes yet');
    var mode = T.scope ? T.scope.mode : null;
    emptyWhy.textContent = narrowedOut ? LT(NARROW_WHY) : mode && EMPTY_WHY[mode] ? LT(EMPTY_WHY[mode]) : '';
    widenBtn.textContent = LT('Show the whole workspace');
    widenBtn.hidden = !!narrowedOut || !(api.widen && mode && mode !== 'workspace');
    unfilterBtn.textContent = LT('Show every conversation');
    unfilterBtn.hidden = !narrowedOut;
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
    toolsEl = el('div', 'rt-tools');
    toolsEl.hidden = true;
    filterBtn = el('button', 'rt-filter');
    filterBtn.type = 'button';
    filterBtn.setAttribute('aria-pressed', 'false');
    filterBtn.addEventListener('click', function () { setFilter(!filterOn()); });
    toolsEl.appendChild(filterBtn);
    list = el('ul', 'vt-tree dt-tree rt-tree');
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
    unfilterBtn = el('button', 'dt-all rt-unfilter');
    unfilterBtn.type = 'button';
    unfilterBtn.hidden = true;
    unfilterBtn.addEventListener('click', function () { setFilter(false); });
    emptyEl.appendChild(emptyText);
    emptyEl.appendChild(emptyWhy);
    emptyEl.appendChild(widenBtn);
    emptyEl.appendChild(unfilterBtn);
    detailEl = el('div', 'dt-detail');
    detailEl.setAttribute('role', 'status');
    detailEl.hidden = true;
    root.appendChild(head);
    root.appendChild(toolsEl);
    root.appendChild(list);
    root.appendChild(emptyEl);
    root.appendChild(detailEl);
  }

  // what a node row says of the node: what was said when it was marked (a run's node a commit made a milestone keeps
  // that commit's words on its mark), else its own message
  function noteOf(n) { return typeof n.note === 'string' && n.note ? n.note : n.message || null; }
  function score(n) {
    var m = n.metrics;
    if (!m) return { text: '', cls: '' };
    // (a run without targets: computed, nothing to meet or miss)
    if (!m.items) return { text: LT.word('done'), cls: 'neutral', title: LT('Computation finished') + ' · ' + LT('no acceptance target set') };
    // (metrics nobody judged against a target, such as an analysis' own numbers, are no "0 of N")
    if (!m.met && !m.unmet && !m.indeterminate) return { text: '', cls: '' };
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
  // every row the arrow keys stop at: the buttons that open a row, and the nodes
  function items() { return list ? Array.prototype.slice.call(list.querySelectorAll('.rt-nav, [role=treeitem]')) : []; }
  function focusRow(row) {
    if (!row) return;
    items().forEach(function (r) { r.tabIndex = -1; });
    row.tabIndex = 0;
    row.focus();
  }
  // the scope's name in the tree's header ('' unscoped)
  // (the conversation's own scope is what a conversation without a requirement gets: the page shows the filter on)
  var SCOPE_LABEL = { design: 'Current requirement', conversation: 'This conversation only', workspace: 'Whole workspace' };
  var STATUS_TEXT = { active: 'In progress', abandoned: 'Abandoned', chosen: 'Chosen' };
  var MARK_TEXT = { milestone: 'Milestone', delivery: 'Delivered' };
  // who wrote a node: this conversation, another one, or several
  function writers(n) {
    var roots = n.conversations || [], own = mine();
    if (!roots.length) return null;
    var isMine = roots.some(function (r) { return own.indexOf(r) >= 0; });
    var others = roots.filter(function (r) { return own.indexOf(r) < 0; });
    var text = isMine ? (others.length ? LT('this conversation and {n} more', { n: others.length }) : LT('this conversation'))
      : roots.length > 1 ? plural(roots.length, '{n} conversation', '{n} conversations') : LT('another conversation');
    return { text: text, mine: isMine, title: roots.join(', ') };
  }
  function caret(open) { var c = el('span', 'rt-caret'); c.setAttribute('aria-hidden', 'true'); c.textContent = open ? '▾' : '▸'; return c; }
  function opener(r, cls) {
    var b = el('button', 'rt-nav ' + cls);
    b.type = 'button';
    b.tabIndex = -1;
    b.setAttribute('aria-expanded', r.open ? 'true' : 'false');
    b.setAttribute('data-key', r.key);
    b.setAttribute('data-toggle', r.key);
    b.appendChild(caret(r.open));
    return b;
  }
  function depthOf(r) { return String(Math.min(r.depth || 0, MAX_DEPTH)); }
  function draw(r) {
    var li, b, line;
    if (r.k === 'root') {
      li = el('li', 'rt-root dt-group' + (r.historical ? ' rt-history' : '') + (r.current ? ' rt-current' : ''));
      li.setAttribute('role', 'none');
      if (r.store !== null) li.setAttribute('data-store', r.store);
      b = opener(r, 'rt-head');
      b.appendChild(el('span', 'rt-name', r.historical ? LT('History') : r.name || LT('Untitled requirement')));
      li.appendChild(b);
      var text = r.historical ? LT('Designs saved in this workspace before requirements were recorded.') : r.statement;
      var more = null;
      if (text && r.open) {
        var st = el('p', 'rt-statement' + (r.all ? ' rt-all' : ''), text);
        st.title = text;
        li.appendChild(st);
        // "Show all" whenever the clamp cuts the statement: a long or many-line one at once, any other once it is
        // measured on screen (fitStatements: a Chinese statement fills three lines in a third of the characters)
        more = el('button', 'rt-more', r.all ? LT('Show less') : LT('Show all'));
        more.type = 'button';
        more.setAttribute('aria-expanded', r.all ? 'true' : 'false');
        more.setAttribute('data-toggle', 't|' + (r.store === null ? '' : r.store));
        if (!r.all && text.length <= STATEMENT_SHORT && text.indexOf('\n') < 0) {
          more.hidden = true;
          more.setAttribute('data-fit', '1');
        }
      }
      var bits = [];
      if (r.solutions) bits.push(plural(r.solutions, '{n} solution', '{n} solutions'));
      if (r.milestones) bits.push(plural(r.milestones, '{n} milestone', '{n} milestones'));
      if (!r.nodes && !r.bare) bits.push(LT('No nodes yet'));   // (a tree that is empty altogether says so below)
      if (r.chosen) bits.push(LT('Chosen: {name}', { name: r.chosen }));
      var foot = el('div', 'rt-foot'), status = el('div', 'rt-status', bits.join(' · '));
      if (r.running) status.appendChild(el('span', 'rt-live', plural(r.running, 'In progress · {n} run', 'In progress · {n} runs')));
      foot.appendChild(status);
      if (more) foot.appendChild(more);
      li.appendChild(foot);
      return li;
    }
    if (r.k === 'sol') {
      li = el('li', 'rt-sol rt-' + r.status + (r.onpath ? ' rt-onpath' : '') + (r.chosen ? ' rt-chosen' : ''));
      li.setAttribute('role', 'none');
      li.setAttribute('data-solution', r.name);
      li.setAttribute('data-status', r.status);
      li.setAttribute('data-d', depthOf(r));
      if (r.store !== null) li.setAttribute('data-store', r.store);
      b = opener(r, 'rt-head');
      b.appendChild(el('span', 'rt-name', r.title || r.name));
      if (r.title) b.appendChild(el('span', 'rt-code', r.name));
      // an active solution with runs under way says so in its badge; any other status keeps its own
      var live = r.running ? plural(r.running, 'In progress · {n} run', 'In progress · {n} runs') : '';
      if (r.status !== 'active' || !live) b.appendChild(el('b', 'rt-badge rt-b-' + r.status, LT(STATUS_TEXT[r.status] || r.status)));
      if (live) b.appendChild(el('b', 'rt-badge rt-live', live));
      li.appendChild(b);
      var meta = el('div', 'rt-meta');
      if (r.from) meta.appendChild(el('span', 'rt-from', LT('from {label}', { label: r.from.label || r.from.solution })));
      meta.appendChild(el('span', 'rt-count', r.nodes ? plural(r.nodes, '{n} node', '{n} nodes') + ' · ' +
        plural(r.milestones, '{n} milestone', '{n} milestones') : LT('No nodes yet')));
      if (r.last && when(r.last)) { var at = el('span', 'rt-when', when(r.last)); at.title = LT('Last activity {when}', { when: r.last }); meta.appendChild(at); }
      li.appendChild(meta);
      if (r.status === 'abandoned' && r.reason) li.appendChild(el('div', 'rt-reason', LT('Reason: {reason}', { reason: r.reason })));
      if (r.metrics.length) {
        var box = el('div', 'rt-metrics');
        r.metrics.slice(0, METRICS_SHOWN).forEach(function (m) {
          var v = figure(m.value), pass = m.status === 'PASS', fail = m.status === 'FAIL';
          var chip = el('span', 'rt-metric' + (pass ? ' met' : fail ? ' bad' : ''),
                        (m.id || m.metric || '') + (v !== null ? ' ' + v + (m.unit ? ' ' + m.unit : '') : '') + (pass ? ' ✓' : fail ? ' ✗' : ''));
          chip.title = (m.id || m.metric || '') + (pass ? ' · ' + LT('target met') : fail ? ' · ' + LT('target not met') : '');
          box.appendChild(chip);
        });
        if (r.metrics.length > METRICS_SHOWN) box.appendChild(el('span', 'rt-metric rt-rest', LT('+{n} more', { n: r.metrics.length - METRICS_SHOWN })));
        li.appendChild(box);
      }
      return li;
    }
    if (r.k === 'fold' || r.k === 'loose') {
      li = el('li', 'rt-fold' + (r.k === 'loose' ? ' rt-loose' : '') + (r.onpath ? ' rt-onpath' : ''));
      li.setAttribute('role', 'none');
      li.setAttribute('data-d', depthOf(r));
      b = opener(r, 'rt-foldbtn');
      b.appendChild(el('span', null, r.k === 'loose' ? plural(r.count, 'Not part of a solution: {n} node', 'Not part of a solution: {n} nodes')
        : plural(r.count, '{n} node', '{n} nodes')));
      li.appendChild(b);
      return li;
    }
    if (r.k === 'page') {
      li = el('li', 'rt-fold rt-page');
      li.setAttribute('role', 'none');
      li.setAttribute('data-d', depthOf(r));
      b = el('button', 'rt-nav rt-foldbtn', plural(r.count, 'Show {n} earlier node', 'Show {n} earlier nodes'));
      b.type = 'button';
      b.tabIndex = -1;
      b.setAttribute('data-key', r.key);
      b.setAttribute('data-page', r.fold);
      li.appendChild(b);
      return li;
    }
    if (r.k === 'earlier') {
      li = el('li', 'rt-earlier', plural(r.count, '{n} earlier node is not listed here', '{n} earlier nodes are not listed here'));
      li.setAttribute('role', 'none');
      li.setAttribute('data-d', depthOf(r));
      return li;
    }
    var n = r.n, store = r.store;
    var sel = r.id === T.selected && (!T.scope || store === T.store);
    li = el('li', 'vt-row dt-row rt-node' + (sel ? ' sel' : '') + (isMilestone(n) ? ' rt-ms' : '') + (r.onpath ? ' rt-onpath' : ''));
    li.setAttribute('role', 'treeitem');
    li.setAttribute('aria-level', String((r.depth || 0) + 1));
    li.setAttribute('aria-selected', sel ? 'true' : 'false');
    li.setAttribute('data-node', r.id);
    li.setAttribute('data-key', r.key);
    li.setAttribute('data-d', depthOf(r));
    if (store !== null) li.setAttribute('data-store', store);
    li.tabIndex = -1;
    line = el('div', 'vt-line');
    // the label; a node no solution holds has none: its message stands alone (its id is in its detail)
    if (n.label) line.appendChild(el('span', 'vt-id rt-label', n.label));
    var said = noteOf(n);
    if (!n.label && !said) line.appendChild(el('span', 'vt-id rt-label', short(r.id)));
    if ((n.marks || []).indexOf('delivery') >= 0) line.appendChild(el('b', 'rt-badge rt-b-delivery', LT('Delivered')));
    var sc = score(n);
    if (sc.text) { var sm = el('span', 'vt-score ' + sc.cls, sc.text); sm.title = sc.title || ''; line.appendChild(sm); }
    if (said) { var nt = el('span', 'vt-note', said); nt.title = said; line.appendChild(nt); }
    else if (n.auto === true) line.appendChild(el('span', 'vt-note rt-quiet', LT('automatic record')));   // a run's own node
    var a = el('a', 'vt-audit', '↗');
    var named = n.label || short(r.id);
    inspectLink(a, auditHref(r.id, store));
    a.tabIndex = -1;
    a.title = LT('Inspect node {id}', { id: named });
    a.setAttribute('aria-label', LT('Inspect node {id}', { id: named }));
    line.appendChild(a);
    li.appendChild(line);
    var who = writers(n), at2 = when(n.t);
    if (who || at2) {
      var sub = el('div', 'rt-sub');
      if (who) { var w = el('span', 'rt-conv' + (who.mine ? ' mine' : ''), who.text); w.title = who.title; sub.appendChild(w); }
      if (at2) sub.appendChild(el('span', 'rt-when', at2));
      li.appendChild(sub);
    }
    return li;
  }
  // what a row says, as the part of the render key that changes when the row must be drawn again
  function sign(r) {
    if (r.k !== 'node') return r;
    var n = r.n;
    return [r.key, r.depth, r.onpath, n.label, noteOf(n), n.t, n.marks, n.milestone, n.metrics, n.conversations];
  }
  function render() {
    if (!root || !T.opened) return;
    var gs = groups(), rows = [], solutions = 0, count = 0, all = 0;
    // the whole-workspace scope: the workspace's own tree gets a root only when it holds something
    var listedGroups = gs.filter(function (G) {
      return !(T.scope && T.scope.mode === 'workspace' && G.historical && gs.length > 1 && !Object.keys(G.nodes).length);
    });
    listedGroups.forEach(function (G) {
      var c = rowsOf(G, rows, listedGroups.length === 1);
      solutions += c.solutions; count += c.nodes; all += c.all;
    });
    T.reveal = null;
    rows.forEach(function (r) { if (r.k === 'root') r.bare = count === 0; });
    var own = mine(), narrow = filterOn() && own.length > 0;
    var meta = (T.scope ? LT(SCOPE_LABEL[T.scope.mode]) + ' · ' : '') +
      plural(solutions, '{n} solution', '{n} solutions') + ' · ' + plural(count, '{n} node', '{n} nodes');
    var key = JSON.stringify([meta, T.selected, T.store, LT.lang(), narrow, own, rows.map(sign)]);
    toolsEl.hidden = !own.length;
    filterBtn.textContent = LT('This conversation only');
    filterBtn.setAttribute('aria-pressed', narrow ? 'true' : 'false');
    filterBtn.classList.toggle('on', narrow);
    if (key !== T.key) {
      T.key = key;
      metaEl.textContent = meta;
      var active = document.activeElement;
      var had = active && list.contains(active) && active.getAttribute ? active.getAttribute('data-key') : null;
      var frag = document.createDocumentFragment();
      rows.forEach(function (r) { frag.appendChild(draw(r)); });
      list.innerHTML = '';
      list.appendChild(frag);
      fitStatements();
      emptyEl.hidden = count > 0;
      renderEmpty(narrow && count === 0 && all > 0);
      var stop = (had && list.querySelector('[data-key="' + cssq(had) + '"]')) ||
        list.querySelector('.dt-row.sel') || items()[0];
      if (stop) stop.tabIndex = 0;
      if (had && stop) stop.focus();
    }
    renderDetail();
  }
  // a statement the clamp cuts offers "Show all", one that fits does not (measured: the panel is on screen)
  function fitStatements() {
    if (!list || !T.opened) return;
    Array.prototype.forEach.call(list.querySelectorAll('.rt-more[data-fit]'), function (m) {
      var li = m.closest('.rt-root'), st = li && li.querySelector('.rt-statement');
      m.hidden = !(st && st.scrollHeight > st.clientHeight + 1);
    });
  }
  window.addEventListener('resize', fitStatements);
  function renderDetail() {
    if (!detailEl) return;
    var id = T.selected, G = T.scope ? groupOf(T.store) : groups()[0];
    var n = id && G ? nodeOf(G, id) : null;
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
    // drawn again on every render: a link or button of the detail that has the keyboard keeps it (its equal in the
    // new detail), so the focus Inspect's Back gives back, or a keyboard user's place, is not lost to a redraw
    var act = document.activeElement, keep = act && act !== detailEl && detailEl.contains(act)
      ? [act.tagName, act.className, act.getAttribute('href'), act.textContent] : null;
    detailEl.innerHTML = '';
    var d = T.detail, full = d && !d.error && d.summary ? d.summary : n;   // the node's own summary once it is read
    var top = el('div', 'dt-d-h');
    top.appendChild(el('span', 'vt-id', full.label || n.label || short(id)));
    top.appendChild(el('span', 'vt-note', noteOf(n) || ''));
    detailEl.appendChild(top);
    // its place in the tree: solution, marks, and whether a run recorded it or somebody saved it (lines of their own
    // class: the render source below stays the detail's first .dt-d-info)
    var s = solutionOf(full), place = el('div', 'rt-d-line rt-d-place');
    var sm = s !== null ? (G.solutions || []).filter(function (x) { return x.name === s; })[0] : null;
    var parts = [s !== null ? LT('Solution: {name}', { name: sm && sm.title ? sm.title + ' (' + s + ')' : s }) : LT('Not part of a solution')];
    (Array.isArray(full.marks) ? full.marks : []).forEach(function (m) { parts.push(LT(MARK_TEXT[m] || m)); });
    place.textContent = parts.join(' · ');
    place.setAttribute('data-solution', s === null ? '' : s);
    place.setAttribute('data-marks', (Array.isArray(full.marks) ? full.marks : []).join(' '));
    detailEl.appendChild(place);
    if (typeof full.auto === 'boolean') {
      var how = el('div', 'rt-d-line rt-d-auto', LT(full.auto ? 'Recorded automatically when a run finished' : 'Saved on purpose'));
      how.setAttribute('data-auto', full.auto ? '1' : '0');
      detailEl.appendChild(how);
    }
    var info = el('div', 'dt-d-info');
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
      var roots = (d.provenance && d.provenance.conversations) || [], own = mine();
      var who = el('div', 'dt-d-info', roots.length ? LT('Committed by {who}', { who: roots.map(function (r) {
        return own.indexOf(r) >= 0 ? LT('this conversation') : LT('another conversation') + ' ' + String(r).slice(0, 12);
      }).join(', ') }) : LT('No recorded conversation'));
      who.setAttribute('data-conversation', roots.length ? (roots.some(function (r) { return own.indexOf(r) >= 0; }) ? 'own' : 'other') : 'none');
      detailEl.appendChild(who);
    }
    var hash = el('div', 'rt-d-line rt-d-id');
    hash.appendChild(el('span', null, LT('Full id') + ' '));
    hash.appendChild(el('code', 'rt-hash', id));
    detailEl.appendChild(hash);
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
    if (keep) {
      var twins = Array.prototype.filter.call(detailEl.querySelectorAll(keep[0]), function (x) {
        return x.className === keep[1] && x.getAttribute('href') === keep[2];
      });
      var same = twins.filter(function (x) { return x.textContent === keep[3]; })[0] || twins[0];
      if (same) { try { same.focus({ preventScroll: true }); } catch (e) { /* not focusable */ } }
    }
  }
  // select node `id` (of group `store` when scoped: else the first group holding it); `show`: bring its row on screen
  // (its root, its solution and the group of nodes holding it open)
  function select(id, store, show) {
    if (!id) return;
    if (T.scope) {
      var G = store !== undefined && store !== null ? groupOf(store) : null;
      if (!G) G = (T.groups || []).filter(function (g) { return !!nodeOf(g, id); })[0] || null;
      if (!G || !nodeOf(G, id)) return;
      T.store = G.store;
    } else if (!T.nodes[id]) return;
    T.selected = id;
    try { window.sessionStorage.setItem(storeKey(), T.scope ? id + '@' + T.store : id); } catch (e) { /* private mode */ }
    T.detailFor = null;
    if (show) T.reveal = { id: id, store: T.scope ? T.store : null };
    render();
  }
  function open() {
    if (!root || T.enabled !== true) return;
    T.opened = true;
    if (T.scope && T.stale) { T.stale = false; scopedResync(); }   // what changed while it was closed
    root.hidden = false;
    T.key = '';
    if (T.selected) T.reveal = { id: T.selected, store: T.scope ? T.store : null };   // the remembered node, on screen
    changed();
    var target = list.querySelector('.dt-row.sel') ||
      (T.selected && list.querySelector('[data-node="' + cssq(T.selected) + '"]')) || items()[0];
    if (target) focusRow(target); else root.focus();
  }
  function close(returnFocus) {
    if (!root || !T.opened) return;
    T.opened = false;
    root.hidden = true;
    changed();
    if (returnFocus && btn) btn.focus();
  }
  function toggle(key) {
    var b = list.querySelector('[data-toggle="' + cssq(key) + '"]');
    T.open[key] = !(b && b.getAttribute('aria-expanded') === 'true');
    render();
  }
  if (btn) btn.addEventListener('click', function () { if (T.opened) close(true); else open(); });
  if (root) {
    root.addEventListener('click', function (e) {
      var t = e.target;
      if (t.closest && t.closest('a')) return;
      var page = t.closest && t.closest('[data-page]');
      if (page) { var fold = page.getAttribute('data-page'); T.pages[fold] = (T.pages[fold] || 1) + 1; render(); return; }
      var opens = t.closest && t.closest('[data-toggle]');
      if (opens) { toggle(opens.getAttribute('data-toggle')); return; }
      var row = t.closest && t.closest('[role=treeitem]');
      if (row) { focusRow(row); select(row.getAttribute('data-node'), row.getAttribute('data-store')); }
    });
    root.addEventListener('keydown', function (e) {
      var key = e.key, rows = items();
      if (key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); return; }
      var row = e.target && e.target.closest ? e.target.closest('.rt-nav, [role=treeitem]') : null;
      if (!row) return;
      var i = rows.indexOf(row), handled = true, expanded = e.target === row ? row.getAttribute('aria-expanded') : null;
      if (key === 'ArrowDown') focusRow(rows[Math.min(i + 1, rows.length - 1)]);
      else if (key === 'ArrowUp') focusRow(rows[Math.max(i - 1, 0)]);
      else if (key === 'Home') focusRow(rows[0]);
      else if (key === 'End') focusRow(rows[rows.length - 1]);
      else if (key === 'ArrowRight' && expanded === 'false') toggle(row.getAttribute('data-toggle'));
      else if (key === 'ArrowLeft' && expanded === 'true') toggle(row.getAttribute('data-toggle'));
      else if ((key === 'Enter' || key === ' ') && e.target === row && row.getAttribute('role') === 'treeitem') select(row.getAttribute('data-node'), row.getAttribute('data-store'));
      else handled = false;   // Enter and Space on a button are its click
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
    T.buffer = []; T.resyncing = false; T.again = false; T.probing = false; T.info = null; T.infoBusy = false; T.infoAgain = false;
    T.stale = false;
    T.detail = null; T.detailFor = null; T.key = ''; T.open = Object.create(null); T.pages = Object.create(null); T.reveal = null;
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
    // a node the panel does not show (another requirement's, outside the scope) opens nothing: false
    select: function (id, store) {
      if (!holds(id, store)) return false;
      if (!T.opened) open();
      select(id, store, true);
      return true;
    },
    open: open,
    close: close,
    scope: scope,
    state: function () {
      return { enabled: T.enabled, seq: T.seq, nodes: Object.keys(T.nodes).length, refs: T.refs, selected: T.selected,
               store: T.store, scope: T.scope ? T.scope.mode : null, design: T.scope ? T.scope.design : null,
               filter: filterOn() && mine().length > 0, opened: T.opened, stale: T.stale,
               groups: (T.groups || []).map(function (g) { return { store: g.store, title: g.title, historical: g.historical,
                                                                     nodes: Object.keys(g.nodes).length }; }) };
    }
  };
})();
