/* Live broadcast: loads a bench's scene document off the page's main thread. Fetches /api/live/.../scene, parses the
   JSON and decodes the base64 mesh and outline data (a large design carries ~14 MB of it), then posts the document
   back with the decoded bytes transferred, not copied. Messages: in {id, url}; out {id, doc} or {id, error, status}. */
'use strict';
var FIELDS = { meshes: ['positions', 'indices', 'normals'], outlines: ['points', 'sides', 'feature'] };
var NATIVE_B64 = typeof Uint8Array.fromBase64 === 'function';
function bytesOf(s) {
  if (NATIVE_B64) return Uint8Array.fromBase64(s);
  var bin = atob(s), bytes = new Uint8Array(bin.length);
  for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes;
}
self.onmessage = function (e) {
  var id = e.data && e.data.id, url = e.data && e.data.url;
  if (typeof url !== 'string' || url.charAt(0) !== '/') return;
  fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (r) {
    if (!r.ok) { var err = new Error('HTTP ' + r.status); err.status = r.status; throw err; }
    return r.json();
  }).then(function (doc) {
    var moved = [];
    (doc.parts || []).forEach(function (p) {
      Object.keys(FIELDS).forEach(function (kind) {
        (p[kind] || []).forEach(function (o) {
          FIELDS[kind].forEach(function (f) {
            if (typeof o[f] !== 'string') return;
            o[f] = bytesOf(o[f]);
            moved.push(o[f].buffer);
          });
        });
      });
    });
    self.postMessage({ id: id, doc: doc }, moved);
  }).catch(function (err) {
    self.postMessage({ id: id, error: String((err && err.message) || err), status: (err && err.status) || 0 });
  });
};
