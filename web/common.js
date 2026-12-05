// Shared helpers for the hub pages. Framework-free on purpose (2 GB panel).
// All text that comes from calendars, lists or people goes in via textContent.
'use strict';

const Hub = (() => {
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  };

  const money = (cents) => '$' + (cents / 100).toFixed(2);
  const pay = (c) => (c.pay_type === 'money' ? money(c.amount) : `${c.amount} ★`);

  // ---------------------------------------------------------------- session
  // The token lives in sessionStorage so it survives moving between pages; the
  // server enforces the 3-minute idle timeout, the client just mirrors it.
  const TTL_MS = 180 * 1000;
  const KEY = 'hub.session';

  function getSession() {
    try {
      const s = JSON.parse(sessionStorage.getItem(KEY) || 'null');
      if (s && Date.now() < s.expires) return s;
    } catch (e) { /* storage unavailable: just no session */ }
    clearSession();
    return null;
  }
  function saveSession(token, person, name) {
    try {
      sessionStorage.setItem(KEY, JSON.stringify({ token, person, name, expires: Date.now() + TTL_MS }));
    } catch (e) { /* ignore */ }
    renderPill();
  }
  function touchSession() {
    const s = getSession();
    if (s) saveSession(s.token, s.person, s.name);
  }
  function clearSession() {
    try { sessionStorage.removeItem(KEY); } catch (e) { /* ignore */ }
    renderPill();
  }
  async function lock() {
    const s = getSession();
    clearSession();
    if (s) await fetch('/api/auth/lock', { method: 'POST', headers: { 'X-Hub-Session': s.token } });
  }

  // ------------------------------------------------------------------- api
  // api() adds the session header. With {parent: true}, a 401 opens the
  // pattern pad and retries once after a successful unlock.
  async function api(path, { method = 'GET', body, parent = false } = {}) {
    const send = () => {
      const headers = {};
      const s = getSession();
      if (s) headers['X-Hub-Session'] = s.token;
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      return fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    };
    let r = await send();
    if (r.status === 401 && parent) {
      clearSession();
      if (!(await unlock())) return { ok: false, status: 401, cancelled: true, data: null };
      r = await send();
    }
    if (r.ok && parent) touchSession();
    let data = null;
    try { data = await r.json(); } catch (e) { /* empty body */ }
    return { ok: r.ok, status: r.status, data };
  }

  // ---------------------------------------------------------------- toast
  function toast(msg) {
    let t = document.getElementById('hub-toast');
    if (!t) {
      t = el('div', 'hub-toast'); t.id = 'hub-toast'; t.setAttribute('role', 'status');
      document.body.append(t);
    }
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.remove('show'), 3500);
  }

  // ---------------------------------------------------------- unlocked pill
  function renderPill() {
    let p = document.getElementById('hub-pill');
    const s = (() => { try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch (e) { return null; } })();
    const live = s && Date.now() < s.expires;
    if (!live) { if (p) p.remove(); return; }
    if (!p) {
      p = el('button', 'hub-pill'); p.id = 'hub-pill'; p.type = 'button';
      p.addEventListener('click', () => { lock(); toast('Locked'); });
      document.body.append(p);
    }
    p.replaceChildren(lockIcon(), document.createTextNode(`${s.name} unlocked · tap to lock`));
  }
  function lockIcon() {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('width', '22'); svg.setAttribute('height', '22');
    svg.setAttribute('aria-hidden', 'true');
    const rect = document.createElementNS(ns, 'rect');
    for (const [k, v] of Object.entries({ x: 5, y: 11, width: 14, height: 10, rx: 2 })) rect.setAttribute(k, v);
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', 'M8 11V8a4 4 0 0 1 7.5-2');
    for (const n of [rect, path]) {
      n.setAttribute('fill', 'none'); n.setAttribute('stroke', 'currentColor'); n.setAttribute('stroke-width', '2');
      n.setAttribute('stroke-linecap', 'round'); svg.append(n);
    }
    return svg;
  }
  setInterval(renderPill, 5000);  // drops the pill when the session idles out

  // ------------------------------------------------------------ pattern pad
  // Dots 0-8, left-to-right, top-to-bottom. Resolves true once unlocked.
  let padOpen = null;
  function unlock() {
    if (padOpen) return padOpen;
    padOpen = new Promise((resolve) => buildPad(resolve)).finally(() => { padOpen = null; });
    return padOpen;
  }

  async function buildPad(resolve) {
    const r = await fetch('/api/auth/parents');
    const parents = r.ok ? (await r.json()).parents.filter((p) => p.has_pattern) : [];
    const overlay = el('div', 'pad-overlay');
    overlay.setAttribute('role', 'dialog'); overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', 'Parent unlock');
    const box = el('div', 'pad-box');
    const title = el('div', 'pad-title', 'Parent unlock');
    const msg = el('div', 'pad-msg', parents.length ? 'Who’s unlocking?' : 'No parent pattern is set up yet.');
    const who = el('div', 'pad-who');
    let person = parents.length === 1 ? parents[0] : null;

    const close = (ok) => { overlay.remove(); resolve(ok); };
    for (const p of parents) {
      const b = el('button', 'pad-person', p.name); b.type = 'button';
      b.addEventListener('click', () => {
        person = p;
        for (const x of who.children) x.setAttribute('aria-pressed', String(x === b));
        msg.textContent = `Draw ${p.name}’s pattern`;
      });
      b.setAttribute('aria-pressed', String(person === p));
      who.append(b);
    }
    if (person) msg.textContent = `Draw ${person.name}’s pattern`;

    const grid = el('div', 'pad-grid');
    const dots = [];
    for (let i = 0; i < 9; i++) {
      const d = el('div', 'pad-dot'); d.dataset.i = String(i);
      dots.push(d); grid.append(d);
    }
    const svgNS = 'http://www.w3.org/2000/svg';
    const lines = document.createElementNS(svgNS, 'svg');
    lines.setAttribute('class', 'pad-lines'); lines.setAttribute('aria-hidden', 'true');
    grid.append(lines);

    const cancel = el('button', 'pad-cancel', 'Cancel'); cancel.type = 'button';
    cancel.addEventListener('click', () => close(false));
    box.append(title, msg, who, grid, cancel);
    overlay.append(box);
    document.body.append(overlay);

    // Drawing: pointer down on a dot starts; moving over dots adds them.
    let path = [];
    let drawing = false;
    const center = (i) => {
      const g = grid.getBoundingClientRect(); const b = dots[i].getBoundingClientRect();
      return [b.left - g.left + b.width / 2, b.top - g.top + b.height / 2];
    };
    const redraw = (tail) => {
      lines.replaceChildren();
      const pts = path.map(center);
      if (tail) pts.push(tail);
      if (pts.length < 2) return;
      const pl = document.createElementNS(svgNS, 'polyline');
      pl.setAttribute('points', pts.map((p) => p.join(',')).join(' '));
      lines.append(pl);
    };
    const hit = (x, y) => {
      for (let i = 0; i < 9; i++) {
        const b = dots[i].getBoundingClientRect();
        const cx = b.left + b.width / 2; const cy = b.top + b.height / 2;
        if (Math.hypot(x - cx, y - cy) < b.width * 0.75) return i;
      }
      return -1;
    };
    const add = (i) => {
      if (i < 0 || path.includes(i)) return;
      // Passing straight over an unused middle dot picks it up, like a phone.
      if (path.length) {
        const a = path[path.length - 1];
        const mid = (a + i) / 2;
        const [ar, ac, br, bc] = [Math.floor(a / 3), a % 3, Math.floor(i / 3), i % 3];
        if (Number.isInteger(mid) && (ar + br) % 2 === 0 && (ac + bc) % 2 === 0 && !path.includes(mid)) {
          path.push(mid); dots[mid].classList.add('on');
        }
      }
      path.push(i); dots[i].classList.add('on');
    };
    const reset = () => { path = []; dots.forEach((d) => d.classList.remove('on', 'bad')); redraw(); };

    grid.addEventListener('pointerdown', (e) => {
      if (!person) { msg.textContent = 'Tap who’s unlocking first'; return; }
      reset(); drawing = true; grid.setPointerCapture(e.pointerId);
      add(hit(e.clientX, e.clientY)); redraw();
    });
    grid.addEventListener('pointermove', (e) => {
      if (!drawing) return;
      add(hit(e.clientX, e.clientY));
      const g = grid.getBoundingClientRect();
      redraw([e.clientX - g.left, e.clientY - g.top]);
    });
    const finish = async () => {
      if (!drawing) return;
      drawing = false; redraw();
      if (path.length < 4) { msg.textContent = 'Use at least 4 dots'; setTimeout(reset, 500); return; }
      const res = await fetch('/api/auth/unlock', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ person: person.id, pattern: path }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        saveSession(data.token, person.id, person.name);
        close(true);
      } else {
        dots.forEach((d) => { if (d.classList.contains('on')) d.classList.add('bad'); });
        msg.textContent = data.detail || 'That didn’t match';
        setTimeout(reset, 700);
      }
    };
    grid.addEventListener('pointerup', finish);
    grid.addEventListener('pointercancel', () => { drawing = false; reset(); });
  }

  document.addEventListener('DOMContentLoaded', renderPill);
  return { el, money, pay, api, unlock, lock, getSession, toast };
})();
