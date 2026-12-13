// Boot and the primary flow: link → probe → choose → download → progress → done.

import * as api from './api.js';
import * as more from './more.js';
import * as save from './save.js';
import { audioKind, go, isBusy, loadPrefs, onChange, savePrefs, state } from './state.js';
import * as ui from './ui.js';

const { el } = ui;

const ctx = {
  text: '', // the link as entered (last probed)
  probe: null, // the probe response
  type: 'audio',
  container: 'mp4',
  selected: { audio: null, video: null }, // chosen option id per type
  run: 0, // increases with every download attempt and cancel; stale callbacks compare it
  job: null,
  stream: null,
  handle: null,
  mode: 'picker',
  option: null,
  abort: null,
  steps: [],
  step: 'info',
  timer: 0,
  tenth: -1,
};

onChange((next) => ui.show(next));

// --- probing ------------------------------------------------------------------------------------

let probeSeq = 0;
let probeAbort = null;
let pl = null; // playlist.js, loaded with the first playlist (Phase 7)

async function startProbe(text, playlist = false) {
  text = text.trim();
  if (!text || isBusy()) return;
  probeAbort?.abort();
  probeAbort = new AbortController();
  const seq = ++probeSeq;
  ctx.text = text;
  ctx.probe = null;
  el.url.value = text;
  ui.clearLog();
  if (!go('probing')) return;
  const listOnly = /[?&]list=/.test(text) && !/[?&]v=|youtu\.be\//.test(text);
  ui.linkStatus('probing', playlist || listOnly ? 'Getting the playlist…' : null);
  ui.log(`Getting ${playlist ? 'playlist' : 'video'} info: ${text}`);
  try {
    const probe = await api.probe(text, null, probeAbort.signal, playlist);
    if (probe.kind === 'playlist') pl ??= await import('./playlist.js');
    if (seq !== probeSeq) return;
    showProbe(probe);
  } catch (err) {
    if (err.name === 'AbortError' || seq !== probeSeq) return;
    ui.linkStatus(null);
    fail(err, err.code === 'invalid_url' ? () => (el.url.focus(), el.url.select()) : () => startProbe(ctx.text, playlist));
  }
}

function showProbe(probe) {
  ctx.probe = probe;
  const list = probe.kind === 'playlist' ? probe.playlist : null;
  const prefs = loadPrefs();
  ctx.container = probe.containers.includes(prefs.container) ? prefs.container : probe.containers[0];
  ctx.selected = { audio: pickAudio(probe.audio, prefs.audio), video: null };
  const wanted = probe[prefs.type]?.length ? prefs.type : probe.audio.length ? 'audio' : 'video';
  ctx.type = wanted;

  const cleaned = probe.canonical_url !== ctx.text;
  ui.linkStatus('ok', list ? 'Playlist:' : cleaned ? 'Cleaned:' : 'Link:', ui.shortLink(probe.canonical_url));
  if (cleaned && !list) el.linkStatus.lastChild.append(' (removed playlist & tracking parts)');
  ui.media(probe.meta, list ? `${list.count} item${list.count === 1 ? '' : 's'}` : null);
  const hint = probe.playlist_hint;
  el.plHint.hidden = !hint;
  el.plHintText.textContent = hint?.is_mix ? 'Part of an auto-generated mix' : 'Part of a playlist';
  el.plOpen.textContent = hint?.is_mix ? 'Download the mix instead (~50 items)' : 'Download playlist instead';
  el.pl.hidden = !list;
  if (list) pl.render(probe, () => state() === 'ready' && renderFormats());
  ui.languages(probe.languages, probe.lang);
  more.clearTrim(!!list);
  if (list) ui.log(`Found the playlist “${probe.meta.title}” — ${list.count} items`);
  else ui.log(`Found “${probe.meta.title}” — ${probe.audio.length} audio and ${probe.video.length} video options`);
  for (const warning of probe.warnings) ui.log(warning, 'warning');

  go('ready');
  renderFormats();
  ui.checkedFormat()?.focus();
}

function pickAudio(options, kind) {
  const match = options.find((o) => audioKind(o) === kind) || options.find((o) => o.best) || options[0];
  return match?.id ?? null;
}

/** The rows for the current type; video rows adapted to the chosen container. */
function currentOptions() {
  const rows = adaptRows();
  // A playlist's sizes cover the selected items.
  return ctx.probe.kind === 'playlist' ? rows.map((row) => ({ ...row, size: pl.estimate(row) })) : rows;
}

function adaptRows() {
  if (ctx.type === 'audio') return ctx.probe.audio;
  return ctx.probe.video.map((row) => {
    if (ctx.container === 'mp4' || !row.alt || row.id.startsWith('v:best:')) return row;
    const alt = row.alt[ctx.container];
    const id = row.id.replace(/:[^:]+$/, `:${ctx.container}`);
    if (!alt) return { ...row, id, detail: `Not available as ${ctx.container === 'webm' ? 'WebM' : ctx.container.toUpperCase()}`, size: null, disabled: true };
    return { ...row, ...alt, id, ext: ctx.container };
  });
}

function renderFormats() {
  for (const input of el.formatForm.elements.type) {
    input.checked = input.value === ctx.type;
    input.disabled = !ctx.probe[input.value].length;
  }
  ui.containers(ctx.probe.containers, ctx.container, ctx.type === 'video');
  el.langRow.hidden = ctx.probe.languages.length < 2;
  const options = currentOptions();
  let id = ctx.selected[ctx.type];
  if (!options.some((o) => o.id === id && !o.disabled)) {
    id = (options.find((o) => o.best && !o.disabled) || options.find((o) => !o.disabled))?.id ?? null;
  }
  ctx.selected[ctx.type] = id;
  ui.rows(options, id);
  more.setType(ctx.type); // updates the Download label through onMoreChange
}

const selectedOption = () => currentOptions().find((o) => o.id === ctx.selected[ctx.type] && !o.disabled);

/** The Download label, with the size scaled down by a trim. */
function labelDownload() {
  if (!ctx.probe || !['ready', 'error'].includes(state())) return;
  const option = selectedOption();
  if (ctx.probe.kind === 'playlist') {
    const n = pl.count();
    const bytes = pl.estimate(option);
    el.downloadText.textContent = `Download ${n} item${n === 1 ? '' : 's'}${bytes ? ` · ~${ui.size(bytes)}` : ''}`;
    el.download.disabled = !option || !n;
    return;
  }
  const f = more.sizeFactor(ctx.probe.meta.duration);
  ui.downloadLabel(ctx.type, option && f < 1 && option.size != null ? { ...option, size: option.size * f, size_estimated: true } : option);
}

async function changeLang(lang) {
  const seq = ++probeSeq;
  el.lang.disabled = true;
  try {
    const probe = await api.probe(ctx.probe.canonical_url, lang);
    if (seq !== probeSeq || state() !== 'ready') return;
    ctx.probe = probe;
    ctx.selected.audio = pickAudio(probe.audio, loadPrefs().audio);
    renderFormats();
  } catch (err) {
    if (seq === probeSeq) ui.log(`Couldn't switch the language: ${err.message}`, 'error');
  } finally {
    el.lang.disabled = false;
  }
}

// --- downloading --------------------------------------------------------------------------------

function stepsFor(option) {
  const convert = !option.id.startsWith('v:best:'); // tags/cover art, conversion or merging
  return ['info', 'download', convert && 'convert', 'save'].filter(Boolean);
}

/** Start the download. Runs inside the click/submit handler: the save dialog needs that activation. */
async function startDownload() {
  if (!['ready', 'error'].includes(state()) || !ctx.probe) return;
  const option = selectedOption();
  if (!option) return;
  const extra = more.payload();
  if (extra.error) {
    extra.focus.focus();
    return;
  }
  if (ctx.probe.kind === 'playlist') {
    pl.download(option, extra, hooks); // opens the folder picker first, inside this click
    return;
  }
  const ext = more.ext(option.ext); // "zip" for several files; null when only the server knows
  const run = ++ctx.run;
  remember(option);
  Object.assign(ctx, { option, job: null, handle: null, stream: null, mode: save.canPick() && ext ? 'picker' : 'fallback' });

  if (ctx.mode === 'picker') {
    if (!go('saving')) return;
    el.downloadText.textContent = 'Choose where to save…';
    const result = await save.pick(save.fileName(more.name(ctx.probe.meta), ext), ext);
    if (run !== ctx.run) return;
    if (result.cancelled) {
      go('ready');
      renderFormats();
      el.download.focus();
      return;
    }
    if (result.fallback) {
      ctx.mode = 'fallback';
      ui.log(`Save dialog unavailable (${result.fallback}); the browser asks when the file is ready.`, 'warning');
    } else {
      ctx.handle = result.handle;
    }
  }

  if (!go('working')) return;
  ctx.steps = stepsFor(option);
  ctx.tenth = -1;
  el.workTitle.textContent = ctx.probe.meta.title;
  setStep('info', 'Starting');
  ui.bar(null);
  ui.stats('');
  ui.log(`Download: ${option.label} (${option.id})`);
  el.cancel.focus();

  const body = { probe_id: ctx.probe.probe_id, option_id: option.id, options: extra.options };
  if (ctx.probe.lang && !option.id.startsWith('a:orig:')) body.options.lang = ctx.probe.lang;
  if (extra.options.argv) ui.log(`yt-dlp options: ${extra.options.argv.join(' ')}`);
  let job;
  try {
    try {
      job = await api.createJob(body);
    } catch (err) {
      if (err.code !== 'probe_expired') throw err;
      ui.log('The video info expired; the server fetches it again.');
      delete body.probe_id;
      body.url = ctx.probe.canonical_url;
      job = await api.createJob(body);
    }
  } catch (err) {
    if (run === ctx.run) failJob(err);
    return;
  }
  if (run !== ctx.run) {
    api.deleteJob(job.job_id); // cancelled while the job was being created
    return;
  }
  ctx.job = job;
  ctx.stream = api.follow(job, (type, data) => {
    if (run === ctx.run) onEvent(type, data);
  });
}

function setStep(step, label) {
  if (!ctx.steps.includes(step)) ctx.steps.splice(ctx.steps.indexOf('save'), 0, step);
  ctx.step = step;
  ui.steps(ctx.steps, step);
  ui.status(label);
  ui.announce(label);
  clearInterval(ctx.timer);
  ui.stats('');
  if (step === 'convert') {
    const started = Date.now();
    const tick = () => ui.stats(`Elapsed ${ui.clock((Date.now() - started) / 1000)}`);
    tick();
    ctx.timer = setInterval(tick, 1000);
  }
}

const STEP_OF_STAGE = { queued: 'info', preparing: 'info', downloading: 'download', processing: 'convert' };

function onEvent(type, data) {
  switch (type) {
    case 'stage':
      if (STEP_OF_STAGE[data.stage]) {
        setStep(STEP_OF_STAGE[data.stage], data.label);
        ui.bar(null);
      }
      break;
    case 'state':
      if (data.state === 'expired') failJob({ code: 'expired', message: 'The file is no longer available.', hint: 'Start the download again.' });
      break;
    case 'progress': {
      ui.bar(data.pct);
      ui.downloadStats(data);
      const tenth = data.pct == null ? -1 : Math.floor(data.pct / 10);
      if (tenth > ctx.tenth) {
        ctx.tenth = tenth;
        ui.announce(`${tenth * 10}%`);
      }
      break;
    }
    case 'log':
      ui.log(data.msg, data.level);
      break;
    case 'ready':
      transfer(data);
      break;
    case 'delivered':
      if (ctx.mode === 'fallback' && state() === 'transferring') finish(ctx.ready.filename, ctx.ready.size);
      break;
    case 'error':
      failJob(data);
      break;
    case 'cancelled':
      ui.log('The download was cancelled.');
      backToReady();
      break;
    case 'snapshot':
      if (data.state === 'error' && data.error) failJob(data.error);
      else if (data.state === 'cancelled') backToReady();
      else if (data.state === 'expired') onEvent('state', data);
      else if (data.state === 'delivered' && ctx.mode === 'fallback') onEvent('delivered', {});
      break;
    case 'lost':
      failJob(data);
      break;
  }
}

async function transfer(ready) {
  ctx.ready = ready;
  const run = ctx.run;
  if (!go('transferring')) return;
  setStep('save', 'Saving to your device');
  ui.log(`Ready: ${ready.filename} (${ui.size(ready.size)})`);
  if (ctx.mode === 'fallback') {
    ui.bar(null);
    ui.stats('Your browser asks where to save the file.');
    save.download(ready.file_url);
    return;
  }
  ui.bar(0);
  ctx.abort = new AbortController();
  try {
    const written = await save.writeTo(
      ctx.handle,
      ready.file_url,
      (bytes, total) => {
        const all = total || ready.size;
        ui.bar(all ? (bytes / all) * 100 : null);
        ui.downloadStats({ bytes, total: all });
      },
      ctx.abort.signal,
    );
    if (run !== ctx.run) return;
    finish(ctx.handle.name, written);
    api.deleteJob(ctx.job.job_id);
  } catch (err) {
    if (run !== ctx.run || err.name === 'AbortError') return;
    failJob(err instanceof api.ApiError ? err : { code: 'save_failed', message: "Couldn't write the file.", hint: 'Check the folder and try again.', detail: `${err.name}: ${err.message}` });
  }
}

/** Remember the choices for next time (saved when a download starts). */
function remember(option) {
  savePrefs({ ...(ctx.type === 'audio' ? { type: 'audio', audio: audioKind(option) } : { type: 'video', container: ctx.container }), ...more.prefs() });
}

function finish(name, bytes, what) {
  stopJob();
  ui.done(name, bytes);
  ui.log(`Saved: ${name}`);
  addRecent({
    title: ctx.probe.meta.title || ctx.probe.canonical_url,
    label: [ctx.option?.label, what].filter(Boolean).join(' · '),
    url: ctx.probe.canonical_url,
    playlist: ctx.probe.kind === 'playlist',
    type: ctx.type,
    at: Date.now(),
  });
  go('done');
  el.again.focus();
}

// What playlist.js needs from here.
const hooks = { ctx, remember, finish, backToReady: () => backToReady(), failJob: (err) => failJob(err) };

// --- recent downloads (Phase 7): the last 10, kept in this browser ---------------------------------

const RECENT = 'ldlp:recent';

function recentList() {
  try {
    const list = JSON.parse(localStorage.getItem(RECENT) || '[]');
    return Array.isArray(list) ? list.filter((e) => e && typeof e.url === 'string').slice(0, 10) : [];
  } catch {
    return [];
  }
}

function addRecent(entry) {
  const list = [entry, ...recentList().filter((e) => e.url !== entry.url || !!e.playlist !== entry.playlist)].slice(0, 10);
  try {
    localStorage.setItem(RECENT, JSON.stringify(list));
  } catch {
    // storage disabled
  }
  ui.recent(list);
}

function stopJob() {
  clearInterval(ctx.timer);
  ctx.stream?.close();
  ctx.stream = null;
}

function backToReady() {
  ctx.run += 1;
  stopJob();
  ctx.abort?.abort();
  save.discard(ctx.handle);
  go('ready');
  renderFormats();
  el.download.focus();
}

async function cancelJob() {
  if (!['working', 'transferring'].includes(state())) return;
  const job = ctx.job;
  ui.log('Cancelled.');
  backToReady();
  if (job) await api.deleteJob(job.job_id);
}

function failJob(err) {
  ctx.run += 1;
  stopJob();
  ctx.abort?.abort();
  save.discard(ctx.handle);
  if (ctx.job) api.deleteJob(ctx.job.job_id);
  fail(err, startDownload);
}

// --- errors -------------------------------------------------------------------------------------

let retryAction = null;

function fail(err, retry) {
  retryAction = retry;
  ui.error(err);
  ui.log(`${err.code ?? 'error'}: ${err.message}`, 'error');
  if (err.detail) ui.log(err.detail, 'error');
  go('error');
  el.details.hidden = false;
  el.details.open = true;
  el.retry.focus();
}

// --- settings (Phase 5): the dialog's module loads on first use -------------------------------------

let settings = null;

async function openSettings(section) {
  try {
    settings ??= await import('./settings.js');
  } catch (err) {
    ui.log(`Couldn't open the settings: ${err.message}`, 'error');
    return;
  }
  settings.open(section, (info) => ui.updateDot(info.ytdlp.available));
}

/** Show a dot on Settings when a newer yt-dlp is out (the server asks PyPI at most daily). */
async function checkForUpdates(retries = 3) {
  try {
    const info = await api.system();
    ui.updateDot(info.ytdlp.available);
    if (info.ytdlp.checking && retries > 0) setTimeout(() => checkForUpdates(retries - 1), 5000);
  } catch {
    // not important enough to show
  }
}

// --- all yt-dlp options (Phase 6): the dialog's module and the catalog load on first use ---------

let optionsDialog = null;

async function openOptions() {
  try {
    optionsDialog ??= await import('./options.js');
  } catch (err) {
    ui.log(`Couldn't open the options: ${err.message}`, 'error');
    return;
  }
  optionsDialog.open(more.advanced(), (next) => more.setAdvanced(next));
}

// --- input --------------------------------------------------------------------------------------

function reset() {
  ctx.run += 1;
  probeSeq += 1;
  probeAbort?.abort();
  ctx.probe = null;
  el.url.value = '';
  ui.linkStatus(null);
  ui.clearLog();
  go('idle');
  el.url.focus();
}

const isEditable = (node) =>
  node instanceof HTMLElement && (node.isContentEditable || node.matches('input:not([type=radio]):not([type=checkbox]), textarea, select'));

function boot() {
  el.linkForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = el.url.value.trim();
    if (state() === 'ready' && text === ctx.text) startDownload();
    else startProbe(text);
  });
  el.url.addEventListener('paste', () => setTimeout(() => startProbe(el.url.value), 0));
  document.addEventListener('paste', (e) => {
    if (e.target === el.url || isEditable(e.target) || isBusy() || document.querySelector('dialog[open]')) return;
    const text = e.clipboardData?.getData('text') ?? '';
    if (!text.trim()) return;
    e.preventDefault();
    startProbe(text);
  });

  el.formatForm.addEventListener('submit', (e) => {
    e.preventDefault();
    startDownload();
  });
  el.formatForm.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.type === 'radio') {
      e.preventDefault();
      startDownload();
    }
  });
  el.formatForm.addEventListener('change', (e) => {
    const { name, value } = e.target;
    if (name === 'type') {
      ctx.type = value;
      renderFormats();
    } else if (name === 'container') {
      ctx.container = value;
      renderFormats();
    } else if (name === 'format') {
      ctx.selected[ctx.type] = value;
      labelDownload();
    }
  });
  el.lang.addEventListener('change', () => changeLang(el.lang.value));

  el.cancel.addEventListener('click', cancelJob);
  el.plOpen.addEventListener('click', () => startProbe(ctx.text, true));
  ui.recent(recentList());
  el.recentList.addEventListener('click', (e) => {
    const entry = recentList()[e.target.closest('[data-i]')?.dataset.i];
    if (entry) startProbe(entry.url, entry.playlist);
  });
  el.recentClear.addEventListener('click', () => {
    try {
      localStorage.removeItem(RECENT);
    } catch {
      // storage disabled
    }
    ui.recent([]);
    ui.show(state());
    el.url.focus();
  });
  el.again.addEventListener('click', reset);
  el.retry.addEventListener('click', () => retryAction?.());
  el.copyLog.addEventListener('click', () => ui.copyLog(el.copyLog));
  el.errCopy.addEventListener('click', () => ui.copyLog(el.errCopy));
  el.settingsOpen.addEventListener('click', () => openSettings());
  more.allButton.addEventListener('click', openOptions);
  more.init(loadPrefs(), labelDownload);
  el.errSettings.addEventListener('click', () => openSettings(el.errSettings.dataset.section));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !document.querySelector('dialog[open]') && ['working', 'transferring'].includes(state()) && confirm('Cancel this download?')) cancelJob();
  });
  const bookmarklet = `javascript:location.href='${location.origin}/?url='+encodeURIComponent(location.href)`;
  el.bookmarklet.href = bookmarklet;
  el.bookmarklet.addEventListener('click', (e) => e.preventDefault());

  const params = new URLSearchParams(location.search);
  const fromUrl = params.get('url');
  if (fromUrl) {
    history.replaceState(null, '', location.pathname);
    startProbe(fromUrl);
  }
  ui.show(state());
  setTimeout(checkForUpdates, 2000);
}

boot();
