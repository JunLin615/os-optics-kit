/* One local, read-only figure of the displayed result. Nothing in the editor can change
 * the Viewer camera, choose a different run, or send messages to the outer host. */
(function () {
  'use strict';
  let studio = null;
  const preferences = () => ({
    locale: window.OSOPrefs?.locale.resolved() || 'en',
    theme: window.OSOPrefs?.theme.resolved() || 'light',
  });

  // Inspect may be one level below the page that owns the authenticated bridge.
  function downloadHost() {
    let page = window;
    for (let depth = 0; depth < 8; depth++) {
      try {
        if (typeof page.__osOpticsEmbed?.download === 'function') return page;
        if (page.parent === page || page.parent.location.origin !== location.origin) break;
        page = page.parent;
      } catch (_) { break; }
    }
    return null;
  }

  function close() {
    const current = studio;
    if (!current) return;
    studio = null;
    current.dialog.close();
    current.dialog.remove();
    if (current.previous?.isConnected) current.previous.focus({preventScroll: true});
  }

  // Keep editing the original sheet until the operator explicitly picks a
  // replacement. No extra fetches or timer: use the view's committed model.
  const key = doc => doc?.identity?.scene_content_hash || doc;
  function check() {
    if (!studio?.app || !studio.latest) return;
    const doc = studio.latest()?.scene;
    studio.app.updateAvailable(!!doc && key(doc) !== studio.key);
  }
  function open({scene, name, latest}) {
    if (studio) return;
    const dialog = document.createElement('dialog');
    const frame = document.createElement('iframe');
    const pending = document.createElement('div');
    const message = document.createElement('span');
    const cancel = document.createElement('button');
    const cn = preferences().locale.startsWith('zh');
    dialog.id = 'figure-studio';
    frame.id = 'figure-frame';
    frame.title = cn ? '光路制图' : 'Optical figure studio';
    frame.hidden = true;
    dialog.setAttribute('aria-label', frame.title);
    pending.id = 'figure-pending';
    message.setAttribute('role', 'status');
    message.textContent = cn ? '正在准备当前光路…' : 'Preparing the current optical path…';
    cancel.type = 'button';
    cancel.textContent = cn ? '返回' : 'Back';
    cancel.addEventListener('click', close);
    pending.append(message, cancel);
    dialog.addEventListener('cancel', e => { e.preventDefault(); close(); });
    dialog.addEventListener('keydown', e => {
      e.stopPropagation();
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    });
    const current = studio = {dialog, frame, previous: document.activeElement, latest, key:key(scene)};
    const refresh = () => {
      const result = current === studio && latest?.();
      if (!result?.scene || key(result.scene) === current.key) return null;
      return {...result, accept() { current.key = key(result.scene); check(); }};
    };
    const host = downloadHost();
    const save = host && ((filename, blob) => {
      if (current !== studio || host !== downloadHost()) return false;
      // The bridge checks instanceof Blob in the host page's realm.
      return host.__osOpticsEmbed.download({filename, blob: new host.Blob([blob], {type: blob.type})});
    });
    frame.addEventListener('load', () => {
      try {
        if (studio !== current) return;
        const app = frame.contentWindow.OSOFigureApp;
        if (!app) throw Error(cn ? '制图页面加载失败，请重新打开。' : 'Could not load the editor. Reopen it to retry.');
        frame.hidden = false;
        app.start({...preferences(), scene, name, save, refresh, onClose: close});
        if (studio !== current) return;
        current.app = app;
        check();
        pending.hidden = true;
        frame.focus();
      } catch (error) {
        if (studio !== current) return;
        frame.hidden = true;
        message.textContent = String(error.message || error);
        cancel.focus();
      }
    }, {once: true});
    frame.src = '/assets/figure.html';
    dialog.append(pending, frame);
    document.body.append(dialog);
    dialog.showModal();
  }

  window.OSOPrefs?.onChange(() => studio?.app?.preferences(preferences()));
  window.OSOFigure = {open, close, check};
})();
