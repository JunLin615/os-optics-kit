/* OS Optics Live: the compact settings menu (Appearance and Language) for a narrow standalone window.
 *
 * Above 900 px the top bar has room for the full controls (the language button and the appearance select, live.js);
 * at 900 px or less they step aside for the case tabs and a gear button (#prefsbtn) opens this small menu instead
 * (#prefsmenu: System, Light, Dark; English, 简体中文). It sets the same stored choices through the same in-place code
 * paths as the full controls (prefs.js: OSOPrefs.theme.set, OSOPrefs.locale.set), so a choice holds after a reload
 * and on the classic page, and nothing reloads: the camera, the case on air, the selected design node and every open
 * panel stay as they are. Which of the two forms shows is CSS's choice (live.css); this only fills and runs the menu.
 *
 * Embedded (the workbench decides the appearance and the language), the button stays hidden and the menu is never
 * opened, as the full controls are.
 *
 * Keyboard: the button opens the menu (Enter, Space, ArrowDown: first item; ArrowUp: last). In the menu ArrowDown and
 * ArrowUp move (wrapping), Home and End jump, Enter and Space choose (the menu stays open, so both can be set), Escape
 * closes it and returns focus to the button, Tab closes it and moves on from the button. A click outside closes it.
 * The page's single-key shortcuts (A, D, H, F, Escape) belong to the menu while it has focus.
 */
(function () {
  'use strict';
  var P = window.OSOPrefs, LT = window.LT;
  var btn = document.getElementById('prefsbtn'), menu = document.getElementById('prefsmenu');
  if (!btn || !menu || !P || !LT || P.embedded()) return;
  var items = Array.prototype.slice.call(menu.querySelectorAll('[role="menuitemradio"]'));
  if (!items.length) return;
  btn.hidden = false;

  function current(kind) { return kind === 'theme' ? P.theme.pref() : LT.lang(); }
  function sync() {
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      it.setAttribute('aria-checked', current(it.getAttribute('data-pref')) === it.getAttribute('data-value') ? 'true' : 'false');
    }
  }
  function isOpen() { return !menu.hidden; }
  function shown(el) { return el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden'; }
  // under the button, its right edge at the button's, kept inside the window
  function place() {
    var r = btn.getBoundingClientRect();
    var vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
    var w = menu.offsetWidth, h = menu.offsetHeight;
    var left = Math.max(8, Math.min(r.right - w, vw - 8 - w));
    var top = r.bottom + 6;
    if (top + h > vh - 8) top = Math.max(8, vh - 8 - h);
    menu.style.left = Math.round(left) + 'px';
    menu.style.top = Math.round(top) + 'px';
  }
  function focusItem(i) { items[(i + items.length) % items.length].focus(); }
  function open(at) {
    if (!shown(btn)) return;
    sync();
    menu.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    place();
    focusItem(at === 'last' ? items.length - 1 : 0);
  }
  function close(returnFocus) {
    if (!isOpen()) return;
    menu.hidden = true;
    btn.setAttribute('aria-expanded', 'false');
    if (returnFocus) btn.focus();
  }
  function choose(it) {
    var v = it.getAttribute('data-value');
    if (it.getAttribute('data-pref') === 'theme') P.theme.set(v); else P.locale.set(v);
    sync();
    if (isOpen()) place();   // the labels' language may have changed the menu's width
  }

  btn.addEventListener('click', function () { if (isOpen()) close(false); else open('first'); });
  btn.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      open(e.key === 'ArrowUp' ? 'last' : 'first');
    } else if (e.key === 'Escape' && isOpen()) {
      e.preventDefault();
      close(true);
    }
  });
  menu.addEventListener('click', function (e) {
    var it = e.target && e.target.closest ? e.target.closest('[role="menuitemradio"]') : null;
    if (it && menu.contains(it)) choose(it);
  });
  menu.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var i = items.indexOf(document.activeElement);
    switch (e.key) {
      case 'ArrowDown': focusItem(i + 1); break;
      case 'ArrowUp': focusItem(i < 0 ? -1 : i - 1); break;
      case 'Home': focusItem(0); break;
      case 'End': focusItem(items.length - 1); break;
      case 'Escape': close(true); break;
      case 'Enter': case ' ': if (i >= 0) choose(items[i]); break;
      case 'Tab':
        // closes, and the browser moves focus on from the button (forward or back)
        close(false);
        btn.focus();
        return;
      default: break;   // any other key: kept from the page's shortcuts while the menu has focus
    }
    e.preventDefault();
  });
  // a press anywhere else closes it (focus goes where the press sends it); so does focus leaving it
  document.addEventListener('pointerdown', function (e) {
    if (isOpen() && !menu.contains(e.target) && !btn.contains(e.target)) close(false);
  }, true);
  document.addEventListener('focusin', function (e) {
    if (isOpen() && !menu.contains(e.target) && e.target !== btn) close(false);
  });
  // wider than the compact form (the full controls are back) or resized: closed, or placed again
  window.addEventListener('resize', function () {
    if (!isOpen()) return;
    if (!shown(btn)) close(false); else place();
  });
  P.onChange(function () {
    if (document.documentElement.getAttribute('data-host-prefs') === '1') close(false);
    sync();
    if (isOpen()) place();
  });
  sync();
})();
