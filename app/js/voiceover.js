// Voice-over: type text, pick a voice, download it as an MP3.
// Runs on the PC's graphics card when opened from the converter, otherwise on the phone.

import { h, svg, toast } from './ui.js';
import { icons } from './icons.js';
import { applyTheme, settings } from './settings.js';
import { voiceById } from './voices.js';
import { openVoicePicker } from './views/voice-picker.js';
import { pc } from './pc.js';
import { synthesizeRaw } from './preview.js';
import { decodeWav, encodeMp3 } from './mp3.js';
import { library } from './library.js';

const KEY = 'books.voiceover';
const draft = (() => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch { return {}; } })();
const state = { text: draft.text || '', voice: draft.voice || settings.get('defaultVoice'), speed: draft.speed || 1 };
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch {} };

let result = null; // { mp3: Blob, url }

function chunks(text) {
  // Paragraphs, split into pieces of a few sentences so the phone engine copes.
  const out = [];
  for (const para of text.split(/\n+/).map((p) => p.trim()).filter(Boolean)) {
    const sentences = para.match(/[^.!?]+[.!?]+["”’)]?\s*|[^.!?]+$/g) || [para];
    let cur = '';
    for (const s of sentences) {
      if ((cur + s).length > 280 && cur) { out.push({ text: cur.trim(), gap: 0.15 }); cur = ''; }
      cur += s;
    }
    if (cur.trim()) out.push({ text: cur.trim(), gap: 0.45 });
  }
  return out;
}

async function render() {
  applyTheme();
  await library.init().catch(() => {}); // for the PC-recorded voice samples
  const onPC = await pc.detect();
  const app = document.getElementById('app');

  const area = h('textarea', { rows: 10, placeholder: 'Type or paste what you want read aloud. Blank lines make a short pause.',
    style: { minHeight: '38vh', fontSize: '17px', lineHeight: 1.5 } });
  area.value = state.text;
  const count = h('div', { class: 'small muted' });
  const drawCount = () => {
    const words = (state.text.match(/\S+/g) || []).length;
    const secs = Math.round((words / 155) * 60 / state.speed);
    count.textContent = `${words} word${words === 1 ? '' : 's'} · about ${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;
  };
  area.addEventListener('input', () => { state.text = area.value; save(); drawCount(); });
  drawCount();

  const voiceRow = h('button', { class: 'list-row', onclick: async () => {
    const v = await openVoicePicker({ current: state.voice, sampleText: state.text.slice(0, 200), title: 'Voice', confirmLabel: 'Use' });
    if (v) { state.voice = v; save(); drawVoice(); }
  } });
  const drawVoice = () => voiceRow.replaceChildren(svg(icons.voice),
    h('span', { class: 'grow' }, h('div', {}, 'Voice'), h('div', { class: 'sub' }, `${voiceById(state.voice).name} · ${voiceById(state.voice).group}`)),
    h('span', { class: 'muted small' }, 'Change ›'));
  drawVoice();

  const speedLabel = h('span', { class: 'muted small' });
  const speed = h('input', { type: 'range', class: 'slider', min: 0.7, max: 1.5, step: 0.05, value: state.speed,
    oninput: (e) => { state.speed = +e.target.value; speedLabel.textContent = `${state.speed.toFixed(2)}×`; save(); drawCount(); } });
  speedLabel.textContent = `${Number(state.speed).toFixed(2)}×`;

  const bar = h('div', { class: 'bar', hidden: true, style: { marginTop: '12px' } }, h('i', { style: { width: '0%' } }));
  const status = h('div', { class: 'small muted', style: { minHeight: '18px', marginTop: '6px' } });
  const out = h('div', { hidden: true, style: { marginTop: '16px' } });
  const go = h('button', { class: 'btn primary block', style: { marginTop: '16px' }, onclick: generate }, svg(icons.sparkle), 'Make voice-over');

  async function generate() {
    const text = state.text.trim();
    if (!text) return toast('Type something first');
    go.disabled = true;
    bar.hidden = false;
    out.hidden = true;
    const setP = (p, msg) => { bar.firstChild.style.width = `${Math.round(p * 100)}%`; status.textContent = msg; };
    try {
      let audio, sr;
      if (onPC) {
        setP(0.15, 'Your PC is recording it…');
        ({ audio, sr } = decodeWav(await pc.tts(text, state.voice, state.speed)));
      } else {
        const parts = chunks(text);
        const pieces = [];
        for (let i = 0; i < parts.length; i++) {
          setP(i / parts.length, `Recording part ${i + 1} of ${parts.length}…`);
          const r = await synthesizeRaw(state.voice, parts[i].text, state.speed, (d) => {
            if (d.status === 'loading' && d.progress > 0 && d.progress < 1) setP(0, `Getting the voice ready (first time only)… ${Math.round(d.progress * 100)}%`);
          });
          sr = r.sr;
          pieces.push(r.audio, new Float32Array(Math.round(parts[i].gap * sr)));
        }
        pieces.pop();
        audio = new Float32Array(pieces.reduce((n, p) => n + p.length, 0));
        let o = 0;
        for (const p of pieces) { audio.set(p, o); o += p.length; }
      }
      setP(0.95, 'Making the MP3…');
      const mp3 = await encodeMp3(audio, sr);
      if (result) URL.revokeObjectURL(result.url);
      result = { mp3, url: URL.createObjectURL(mp3), name: fileName(text) };
      setP(1, '');
      showResult(audio.length / sr);
    } catch (e) {
      status.textContent = '';
      toast('Couldn’t make it: ' + e.message, { bad: true });
    } finally {
      go.disabled = false;
      setTimeout(() => { bar.hidden = true; }, 400);
    }
  }

  function showResult(seconds) {
    const player = h('audio', { controls: true, src: result.url, style: { width: '100%' } });
    const canShare = !!navigator.canShare?.({ files: [new File([result.mp3], result.name, { type: 'audio/mpeg' })] });
    out.replaceChildren(
      h('div', { class: 'small muted', style: { marginBottom: '8px' } }, `${result.name} · ${Math.round(seconds)} s · ${(result.mp3.size / 1024 / 1024).toFixed(1)} MB`),
      player,
      h('div', { class: 'actions' },
        h('button', { class: 'btn primary', onclick: download }, svg(icons.download), 'Download MP3'),
        canShare ? h('button', { class: 'btn', onclick: share }, svg(icons.upload), 'Share / Save') : null));
    out.hidden = false;
    out.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  function download() {
    const a = h('a', { href: result.url, download: result.name });
    document.body.append(a);
    a.click();
    a.remove();
  }

  async function share() {
    try { await navigator.share({ files: [new File([result.mp3], result.name, { type: 'audio/mpeg' })], title: result.name }); } catch {}
  }

  app.replaceChildren(
    h('header', { class: 'topbar' },
      h('a', { class: 'icon-btn', href: './', 'aria-label': 'Back to library' }, svg(icons.back)),
      h('h1', {}, 'Voice-over')),
    h('main', { style: { maxWidth: '680px', margin: '0 auto', padding: '4px 16px calc(var(--safe-bottom) + 40px)' } },
      h('label', { class: 'field' }, area),
      count,
      h('div', { class: 'list', style: { marginTop: '14px' } },
        voiceRow,
        h('div', { class: 'list-row', style: { display: 'block' } },
          h('div', { style: { display: 'flex', justifyContent: 'space-between' } }, h('span', {}, 'Speed'), speedLabel), speed)),
      h('div', { class: 'note' }, onPC
        ? 'Made on your PC’s graphics card, so even long scripts take seconds.'
        : 'Made on this phone. The first time, it downloads the voice (about 90 MB), and longer scripts take a little while. For long ones, use this page on your PC.'),
      go, bar, status, out));
}

function fileName(text) {
  const words = text.replace(/[^\w\s-]/g, '').trim().split(/\s+/).slice(0, 5).join('-').toLowerCase();
  return `${words || 'voice-over'}.mp3`;
}

render();
