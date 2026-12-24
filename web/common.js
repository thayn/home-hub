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

  // ------------------------------------------------------------ voice input
  // Tap a mic button, speak, pause: the hub turns the audio into text on its own CPU
  // (/api/voice/transcribe) and the page gets the text. Speech is judged against the
  // room's background noise (measured first), so a quiet mic still counts as speech.
  // The browser only offers the mic on https pages.
  const V = {
    MAX_MS: 15000,        // hard cap
    SILENCE_MS: 2000,     // pause this long after speaking = done
    MIN_SPEECH_MS: 2500,  // never stop sooner than this after you start talking
    CALIBRATE_MS: 350,    // listen to the room before judging
    OVER_NOISE: 2.2,      // speech = this much louder than the room
    MIN_RMS: 0.006,
  };
  let voiceOn = null;     // null = not asked yet
  let listening = null;   // the one active recording, on any page

  async function voiceReady() {
    if (voiceOn === null) {
      const canRecord = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia
                                && typeof MediaRecorder !== 'undefined');
      const r = canRecord ? await api('/api/voice/status') : { ok: false };
      voiceOn = Boolean(r.ok && r.data && r.data.enabled);
    }
    return voiceOn;
  }

  function tone(freq, ms) {  // earcons: high = listening, low = done
    try {
      const c = new (window.AudioContext || window.webkitAudioContext)();
      const o = c.createOscillator(), g = c.createGain();
      o.frequency.value = freq; g.gain.value = 0.08;
      o.connect(g); g.connect(c.destination); o.start();
      setTimeout(() => { o.stop(); c.close(); }, ms);
    } catch (e) { /* no audio output: fine */ }
  }

  // attachVoice({ button, level, input, onText }): shows the button when voice works,
  // and calls onText(text) with what was said. `level` is an optional bar element.
  function attachVoice({ button, level, input, onText }) {
    const idle = input ? input.placeholder : '';
    voiceReady().then((ok) => { button.hidden = !ok; });
    button.addEventListener('click', () => {
      if (listening && listening.button === button) listening.stop();
      else start();
    });

    async function start() {
      if (listening) listening.stop();
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia(
          { audio: { autoGainControl: true, noiseSuppression: true, echoCancellation: true } });
      } catch (e) {
        toast(e.name === 'NotAllowedError' ? 'The microphone isn’t allowed on this screen.'
                                           : 'Couldn’t open the microphone.');
        return;
      }
      tone(880, 120);
      button.classList.add('on');
      if (input) input.placeholder = 'Listening… just pause when you’re done';
      if (level) level.hidden = false;
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const an = ctx.createAnalyser(); an.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Float32Array(an.fftSize);
      const chunks = [];
      const rec = new MediaRecorder(stream);
      rec.ondataavailable = (ev) => { if (ev.data.size) chunks.push(ev.data); };
      let heard = false, firstSpeech = 0, quietSince = performance.now();
      let noise = 0, noiseN = 0, smooth = 0, stopped = false;
      const started = performance.now();

      const stop = () => {
        if (stopped) return;
        stopped = true; listening = null;
        if (rec.state !== 'inactive') rec.stop();
        stream.getTracks().forEach((t) => t.stop());
        ctx.close();
        tone(440, 120);
        button.classList.remove('on');
        if (level) level.hidden = true;
      };
      listening = { button, stop };

      (function watch() {
        if (stopped) return;
        an.getFloatTimeDomainData(buf);
        let sum = 0; for (const v of buf) sum += v * v;
        const rms = Math.sqrt(sum / buf.length);
        if (level && level.firstChild) level.firstChild.style.width = Math.min(100, rms * 500) + '%';
        const now = performance.now();
        smooth = smooth * 0.7 + rms * 0.3;        // ride over gaps between syllables
        if (now - started < V.CALIBRATE_MS) {      // the room before you speak
          noise += rms; noiseN += 1;
          requestAnimationFrame(watch); return;
        }
        const floor = noiseN ? noise / noiseN : 0;
        if (smooth > Math.max(floor * V.OVER_NOISE, V.MIN_RMS)) {
          if (!heard) { heard = true; firstSpeech = now; }
          quietSince = now;
        }
        const longEnough = heard && now - firstSpeech > V.MIN_SPEECH_MS;
        if ((longEnough && now - quietSince > V.SILENCE_MS) || now - started > V.MAX_MS) { stop(); return; }
        requestAnimationFrame(watch);
      })();

      rec.onstop = async () => {
        const blob = new Blob(chunks, { type: rec.mimeType || 'audio/webm' });
        if (!heard || blob.size < 1000) {
          if (input) input.placeholder = idle;
          toast('Didn’t hear anything — tap the mic and try again.');
          return;
        }
        button.classList.add('busy'); button.disabled = true;
        if (input) input.placeholder = 'Working out what you said…';
        let r;
        try {
          const res = await fetch('/api/voice/transcribe',
            { method: 'POST', headers: { 'Content-Type': blob.type.split(';')[0] }, body: blob });
          r = { ok: res.ok, data: await res.json().catch(() => null) };
        } catch (e) { r = { ok: false, data: null }; }
        button.classList.remove('busy'); button.disabled = false;
        if (input) input.placeholder = idle;
        if (!r.ok) { toast((r.data && r.data.detail) || 'Couldn’t make that out.'); return; }
        if (!r.data.text) { toast('Didn’t catch that — try again?'); return; }
        onText(r.data.text);
      };
      rec.start();
    }
  }

  document.addEventListener('DOMContentLoaded', renderPill);
  // ---- Colour. People's colours come from household.toml; these make the soft
  // versions used for tiles and page tints (opaque, so stacked tints don't muddy).
  function rgb(hex) {
    const n = parseInt(String(hex || '#475569').replace('#', ''), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function pastel(hex, strength = 0.2) {   // the colour mixed into white
    const [r, g, b] = rgb(hex);
    const m = (c) => Math.round(255 - (255 - c) * strength);
    return `rgb(${m(r)}, ${m(g)}, ${m(b)})`;
  }
  // Initial badges for who an event is for: [{name, color}], "All" when empty.
  function badges(people, familyColor = '#475569') {
    const box = el('span', 'badges');
    const list = people.length ? people.slice(0, 4) : [{ name: 'All', color: familyColor, all: true }];
    for (const p of list) {
      const b = el('span', 'bd', p.all ? 'All' : (p.name || '?').charAt(0).toUpperCase());
      if (p.all) b.style.fontSize = '12px';
      b.style.background = p.color;
      box.append(b);
    }
    return box;
  }
  // A two-tone event tile.
  // One person: their colour and its tint. Several: the time block is striped in each
  // person's colour over a neutral tint, so a shared event doesn't read as one person's.
  function tile({ time, title, sub, color, people = [], small = false, tag = 'div' }) {
    const t = el(tag, 'tile' + (small ? ' small' : ''));
    if (tag === 'button') t.type = 'button';
    if (people.length > 1) {
      const cols = people.slice(0, 4).map((p) => p.color);
      const step = 100 / cols.length;
      t.style.setProperty('--c', `linear-gradient(to bottom, ${cols.map((c, i) =>
        `${c} ${i * step}%, ${c} ${(i + 1) * step}%`).join(', ')})`);
      t.style.setProperty('--p', '#F1ECE4');
    } else {
      t.style.setProperty('--c', color);
      t.style.setProperty('--p', pastel(color, 0.2));
    }
    const r = el('span', 'tr'), w = el('span', 'tw');
    w.append(el('div', 'tt', title));
    if (sub) w.append(el('div', 'ts', sub));
    r.append(w, badges(people));
    t.append(el('span', 'tl', time), r);
    return t;
  }
  // A person's view tints the page; the family view keeps it warm and neutral.
  function tintPage(color) {
    document.body.style.backgroundColor = color ? pastel(color, 0.14) : '';
  }

  return { el, money, pay, api, unlock, lock, getSession, toast, attachVoice, pastel, badges, tile, tintPage };
})();
