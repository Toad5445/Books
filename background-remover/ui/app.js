/* Background Remover front end. Talks to app.py through window.pywebview.api. */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;
  const el = {
    stage: $('stage'), empty: $('empty'), view: $('view'), frame: $('frame'),
    before: $('img-before'), after: $('img-after'), scan: $('scan'),
    top: $('stage-top'), chip: $('file-chip'), baSeg: $('ba-seg'), clear: $('clear'),
    name: $('name'), folder: $('folder'), folderName: $('folder-name'),
    go: $('go'), goLabel: $('go-label'), goKbd: $('go-kbd'),
    dot: $('dot'), statusText: $('status-text'), statusRight: $('status-right'),
    confirm: $('confirm'), confirmText: $('confirm-text'),
    menu: $('menu'), menuBtn: $('menu-btn'), iconPick: $('icon-pick'), brand: $('brand-mark'),
    themeSeg: $('theme-seg'),
  };

  const state = {
    api: null,
    picture: null,      // {name, width, height, size}
    hasResult: false,
    savedName: null,
    busy: false,
    engine: 'loading',  // loading | ready | failed
    device: '',
    updateReady: false,
    lastSaved: null,
  };

  // ---------- helpers ----------
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const icon = (id) => `<svg><use href="#${id}"/></svg>`;

  function cleanName(s) {
    s = s.replace(/[<>:"/\\|?*\x00-\x1f]/g, '').trim().replace(/\.+$/, '');
    return s.toLowerCase().endsWith('.png') ? s.slice(0, -4).trim() : s;
  }

  function setRadio(group, attr, value) {
    group.querySelectorAll('[role="radio"]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset[attr] === value)));
  }

  // ---------- status bar ----------
  function setStatus(kind, text) {
    el.dot.className = 'dot ' + (kind || '');
    el.statusText.textContent = text;
    el.statusText.className = kind === 'bad' ? 'err' : '';
  }

  function readyStatus() {
    if (state.engine === 'loading') setStatus('busy', 'Loading the model…');
    else if (state.engine === 'failed') setStatus('bad', 'The model couldn’t start. Options → Open log file');
    else setStatus('ok', `Ready · ${state.device}`);
  }

  function renderRight() {
    const parts = [];
    if (state.lastSaved) {
      parts.push(`<span class="saved ok-text">Saved ${esc(state.lastSaved.file)} → ${esc(state.lastSaved.folder)}</span>
        <button class="inline" data-act="reveal">Show in folder ${icon('i-out')}</button>`);
    }
    if (state.updateReady) {
      if (parts.length) parts.push('<span class="sep">|</span>');
      parts.push(`<span>Update installed</span><button class="inline" data-act="restart">Restart</button>`);
    }
    el.statusRight.innerHTML = parts.join('');
  }

  el.statusRight.addEventListener('click', (e) => {
    const act = e.target.closest('button')?.dataset.act;
    if (act === 'reveal') state.api.show_in_folder();
    if (act === 'restart') state.api.restart();
  });

  // ---------- main button ----------
  function renderButton() {
    const name = cleanName(el.name.value);
    el.go.classList.toggle('busy', state.busy);
    el.goKbd.hidden = true;
    if (state.busy) {
      el.go.disabled = true;
      el.goLabel.textContent = 'Removing background';
      return;
    }
    if (!state.picture) {
      el.go.disabled = false;
      el.goLabel.textContent = 'Choose a picture';
      return;
    }
    if (state.hasResult && name === state.savedName) {
      el.go.disabled = true;
      el.goLabel.textContent = 'Saved';
      return;
    }
    el.go.disabled = state.engine === 'failed' || !name;
    el.goLabel.textContent = state.hasResult ? 'Save with this name' : 'Remove background';
    el.goKbd.hidden = false;
  }

  // ---------- picture ----------
  function layout() {
    if (!state.picture) return;
    const r = el.view.getBoundingClientRect();
    const availW = r.width - 56, availH = r.height - 56 - 28;
    const { width: w, height: h } = state.picture;
    const k = Math.min(1, availW / w, availH / h);
    el.frame.style.width = Math.max(1, Math.floor(w * k)) + 'px';
    el.frame.style.height = Math.max(1, Math.floor(h * k)) + 'px';
  }
  new ResizeObserver(layout).observe(el.stage);

  function showPicture(info) {
    if (!info) return;
    if (info.error) { setStatus('bad', info.error); return; }
    state.picture = info;
    state.hasResult = false;
    state.savedName = null;
    state.lastSaved = null;
    hideConfirm();
    el.before.src = info.preview;
    el.after.hidden = true;
    el.after.removeAttribute('src');
    el.baSeg.hidden = true;
    el.chip.innerHTML = `<b>${esc(info.name)}</b>&nbsp;&nbsp;${info.width} × ${info.height}&nbsp;&nbsp;${esc(info.size)}`;
    el.chip.title = info.name;
    el.empty.hidden = true;
    el.view.hidden = false;
    el.top.hidden = false;
    el.stage.classList.remove('is-empty');
    el.stage.classList.add('has-picture');
    el.frame.style.animation = 'none'; void el.frame.offsetWidth; el.frame.style.animation = '';
    layout();
    el.name.disabled = false;
    el.name.placeholder = 'Name the new picture';
    el.name.value = info.default_name;
    el.name.focus();
    el.name.setSelectionRange(el.name.value.length, el.name.value.length);
    readyStatus();
    renderRight();
    renderButton();
  }

  function clearPicture() {
    if (state.busy) return;
    state.picture = null;
    state.hasResult = false;
    state.savedName = null;
    hideConfirm();
    el.view.hidden = true;
    el.top.hidden = true;
    el.empty.hidden = false;
    el.stage.classList.add('is-empty');
    el.stage.classList.remove('has-picture');
    el.name.value = '';
    el.name.disabled = true;
    el.name.placeholder = 'Choose a picture first';
    state.api && state.api.clear();
    readyStatus();
    renderButton();
  }

  function showResult(preview) {
    state.hasResult = true;
    el.after.classList.remove('show-before');
    el.after.classList.add('wipe-start');
    el.after.hidden = false;
    el.after.onload = () => {
      void el.after.offsetWidth;
      el.after.classList.remove('wipe-start');   // sweeps in from the right, like the wand
    };
    el.after.src = preview;
    el.baSeg.hidden = false;
    setRadio(el.baSeg, 'show', 'after');
  }

  el.baSeg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    setRadio(el.baSeg, 'show', b.dataset.show);
    el.after.classList.toggle('show-before', b.dataset.show === 'before');
  });

  // ---------- actions ----------
  async function browse() {
    if (state.busy || !state.api) return;
    const info = await state.api.browse();
    if (info) showPicture(info);
  }

  let timer = null;
  async function go(overwrite = false) {
    if (!state.api || state.busy) return;
    if (!state.picture) return browse();
    if (el.go.disabled && !overwrite) return;
    const name = cleanName(el.name.value);
    if (!name) { el.name.focus(); return; }
    hideConfirm();

    const needsModel = !state.hasResult;
    if (needsModel) {
      state.busy = true;
      renderButton();
      el.frame.classList.add('working');
      el.scan.hidden = false;
      const t0 = performance.now();
      const tick = () => {
        const s = ((performance.now() - t0) / 1000).toFixed(1);
        setStatus('busy', state.engine === 'loading' ? `Loading the model… ${s}s` : `Removing background · ${s}s`);
      };
      tick();
      timer = setInterval(tick, 100);
    }

    let res;
    try {
      res = await state.api.remove(name, overwrite);
    } catch (err) {
      res = { status: 'error', message: String(err) };
    }
    clearInterval(timer);
    state.busy = false;
    el.frame.classList.remove('working');
    el.scan.hidden = true;

    if (res.status === 'exists') {
      showConfirm(res.file, res.folder);
    } else if (res.status === 'saved') {
      if (res.preview) showResult(res.preview);
      state.savedName = name;
      state.lastSaved = { file: res.file, folder: res.folder };
      if (res.seconds != null) setStatus('ok', `Done in ${res.seconds.toFixed(1)}s · ${state.device}`);
      else readyStatus();
      renderRight();
    } else {
      setStatus('bad', res.message || 'Something went wrong.');
    }
    renderButton();
  }

  function showConfirm(file, folder) {
    el.confirmText.innerHTML = `<b>${esc(file)}</b> already exists in ${esc(folder)}.`;
    el.confirm.hidden = false;
    $('confirm-yes').focus();
  }
  function hideConfirm() { el.confirm.hidden = true; }
  $('confirm-yes').addEventListener('click', () => go(true));
  $('confirm-no').addEventListener('click', () => { hideConfirm(); el.name.focus(); el.name.select(); });

  el.go.addEventListener('click', () => go());
  $('browse').addEventListener('click', (e) => { e.stopPropagation(); browse(); });
  el.stage.addEventListener('click', (e) => { if (!state.picture && !e.target.closest('button')) browse(); });
  el.clear.addEventListener('click', clearPicture);
  el.name.addEventListener('input', () => { renderButton(); if (!el.confirm.hidden) hideConfirm(); });

  el.folder.addEventListener('click', async () => {
    const f = await state.api.change_folder();
    if (f) setFolder(f);
  });
  function setFolder(f) {
    el.folderName.textContent = f.name;
    el.folder.title = f.path;
  }

  // ---------- keyboard ----------
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.target.closest('.pop') && !(e.target.tagName === 'BUTTON' && e.target !== el.go)) {
      e.preventDefault();
      if (!el.confirm.hidden) go(true); else go();
    } else if (e.key === 'Escape') {
      if (!el.menu.hidden) closeMenu();
      else if (!el.confirm.hidden) hideConfirm();
      else clearPicture();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
      e.preventDefault();
      browse();
    }
  });

  // ---------- drag and drop, paste ----------
  // app.py receives dropped files with their real path. If it doesn't answer
  // quickly, the file is read here and sent over instead.
  let dragDepth = 0;
  let dropAnswered = false;
  const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes('Files');
  window.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); if (++dragDepth === 1 && !state.busy) document.body.classList.add('dragging'); });
  window.addEventListener('dragleave', (e) => { if (!hasFiles(e)) return; if (--dragDepth <= 0) { dragDepth = 0; document.body.classList.remove('dragging'); } });
  window.addEventListener('dragover', (e) => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = state.busy ? 'none' : 'copy'; });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    document.body.classList.remove('dragging');
    if (state.busy || !state.api) return;
    const file = Array.from(e.dataTransfer?.files || [])[0];
    if (!file) return;
    dropAnswered = false;
    setTimeout(() => { if (!dropAnswered) sendFile(file); }, 900);
  });

  function sendFile(file) {
    setStatus('busy', `Opening ${file.name}…`);
    const reader = new FileReader();
    reader.onload = async () => showPicture(await state.api.load_data(file.name, reader.result));
    reader.onerror = () => setStatus('bad', 'Couldn’t read that file.');
    reader.readAsDataURL(file);
  }

  document.addEventListener('paste', (e) => {
    if (state.busy || !state.api) return;
    const item = Array.from(e.clipboardData?.items || []).find((i) => i.kind === 'file' && i.type.startsWith('image/'));
    if (!item) return;
    e.preventDefault();
    const f = item.getAsFile();
    const ext = (f.type.split('/')[1] || 'png').replace('jpeg', 'jpg');
    sendFile(new File([f], f.name && f.name !== 'image.png' ? f.name : `pasted.${ext}`, { type: f.type }));
  });

  // ---------- theme, menu, icons ----------
  const darkQuery = matchMedia('(prefers-color-scheme: dark)');
  function applyTheme(pref) {
    root.dataset.pref = pref;
    const dark = pref === 'dark' || (pref === 'auto' && darkQuery.matches);
    root.dataset.theme = dark ? 'dark' : 'light';
    setRadio(el.themeSeg, 'themePref', pref);
  }
  darkQuery.addEventListener('change', () => { if (root.dataset.pref === 'auto') applyTheme('auto'); });
  el.themeSeg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    applyTheme(b.dataset.themePref);
    state.api && state.api.set_theme(b.dataset.themePref);
  });

  function openMenu() { el.menu.hidden = false; el.menuBtn.setAttribute('aria-expanded', 'true'); }
  function closeMenu() { el.menu.hidden = true; el.menuBtn.setAttribute('aria-expanded', 'false'); }
  el.menuBtn.addEventListener('click', (e) => { e.stopPropagation(); el.menu.hidden ? openMenu() : closeMenu(); });
  document.addEventListener('click', (e) => { if (!el.menu.hidden && !e.target.closest('#menu')) closeMenu(); });
  $('open-log').addEventListener('click', () => { closeMenu(); state.api.open_log(); });

  function renderIcons(icons, current) {
    el.iconPick.innerHTML = icons.map((i) =>
      `<button role="radio" data-icon="${i.key}" aria-checked="${i.key === current}"><img src="${i.src}" alt="">${esc(i.label)}</button>`).join('');
    const cur = icons.find((i) => i.key === current);
    if (cur) el.brand.src = cur.src;
    el.iconPick.onclick = async (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      setRadio(el.iconPick, 'icon', b.dataset.icon);
      el.brand.src = b.querySelector('img').src;
      const res = await state.api.set_icon(b.dataset.icon);
      setStatus(res.ok ? 'ok' : 'bad', res.message);
    };
  }

  // ---------- called from app.py ----------
  window.bgr = {
    dropStarted() { dropAnswered = true; setStatus('busy', 'Opening…'); },
    loaded(info) { dropAnswered = true; showPicture(info); },
  };

  // ---------- start ----------
  let started = false;
  async function start() {
    if (started) return;
    started = true;
    state.api = window.pywebview.api;
    const s = await state.api.init();
    applyTheme(s.theme);
    setFolder(s.folder);
    renderIcons(s.icons, s.icon);
    readyStatus();
    renderButton();

    state.api.check_updates().then((u) => {
      if (u && u.changed) { state.updateReady = true; renderRight(); }
    });
    const e = await state.api.engine_status();
    state.engine = e.ok ? 'ready' : 'failed';
    state.device = e.device || '';
    if (!state.busy) readyStatus();
    renderButton();
  }

  el.stage.classList.add('is-empty');
  applyTheme(root.dataset.pref || 'auto');
  renderButton();
  window.addEventListener('pywebviewready', start);
  if (window.pywebview && window.pywebview.api && window.pywebview.api.init) start();
})();
