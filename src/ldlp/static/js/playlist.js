// Playlists (Phase 7; docs/spec/03-ux.md → Playlist). Loaded when a playlist is probed: the item
// selection (checkboxes and a range), the delivery into a folder (Chromium) or as a streamed ZIP
// (fallback), and the per-item status while the items download.

import * as api from './api.js';
import * as save from './save.js';
import { go } from './state.js';
import * as ui from './ui.js';

const { el, h, icon } = ui;

let probe = null;
let chosen = new Set();
let changed = () => {};
const view = { range: null, msg: null, count: null, boxes: new Map() };

// --- selection ----------------------------------------------------------------------------------

/** "1-10, 15, 40-" → the item numbers (1…max); null when the text isn't a list of ranges. */
export function parseRange(text, max) {
  const out = new Set();
  for (const part of text.split(',').map((p) => p.trim()).filter(Boolean)) {
    const m = /^(\d+)\s*(?:(-)\s*(\d+)?)?$/.exec(part);
    if (!m) return null;
    const from = Number(m[1]);
    const to = m[3] ? Number(m[3]) : m[2] ? max : from;
    if (from < 1 || to < from) return null;
    for (let i = from; i <= Math.min(to, max); i += 1) out.add(i);
  }
  return out;
}

/** The item numbers as compact ranges: "1-10,15". */
export function formatRange(numbers) {
  const sorted = [...numbers].sort((a, b) => a - b);
  const parts = [];
  for (let i = 0; i < sorted.length; i += 1) {
    let j = i;
    while (j + 1 < sorted.length && sorted[j + 1] === sorted[j] + 1) j += 1;
    parts.push(j > i ? `${sorted[i]}-${sorted[j]}` : String(sorted[i]));
    i = j;
  }
  return parts.join(',');
}

const all = () => new Set(Array.from({ length: probe.playlist.count }, (_, i) => i + 1));

function sync(fromRange = false) {
  for (const [index, box] of view.boxes) box.checked = chosen.has(index);
  if (!fromRange) {
    view.range.value = chosen.size === probe.playlist.count ? `1-${probe.playlist.count}` : formatRange(chosen);
    view.msg.textContent = '';
  }
  view.count.textContent = `${chosen.size} of ${probe.playlist.count} selected`;
  changed();
}

/** Show a probed playlist's items, all selected. `onChange` runs when the selection changes. */
export function render(next, onChange) {
  probe = next;
  changed = onChange;
  chosen = all();
  const pl = probe.playlist;
  view.boxes.clear();
  view.range = h('input', {
    id: 'pl-range',
    class: 'input input-short',
    type: 'text',
    inputmode: 'numeric',
    autocomplete: 'off',
    spellcheck: 'false',
    'aria-describedby': 'pl-range-msg',
  });
  view.msg = h('span', { id: 'pl-range-msg', class: 'meta note is-error', 'aria-live': 'polite' });
  view.count = h('span', { class: 'meta pl-count' });
  const button = (label, pick) => {
    const b = h('button', { class: 'btn btn-small', type: 'button' }, label);
    b.addEventListener('click', () => {
      chosen = pick();
      sync();
    });
    return b;
  };
  const list = h(
    'ol',
    { class: 'pl-list', 'aria-label': 'Items' },
    ...pl.items.map((item) => {
      const box = h('input', { type: 'checkbox', value: item.index, checked: true });
      view.boxes.set(item.index, box);
      return h(
        'li',
        {},
        h(
          'label',
          { class: 'pl-item' },
          box,
          h('span', { class: 'pl-num' }, String(item.index)),
          h('span', { class: 'pl-title' }, item.title || item.id || `Item ${item.index}`),
          h('span', { class: 'meta pl-dur' }, item.duration ? ui.clock(item.duration) : ''),
        ),
      );
    }),
  );
  const notes = [
    pl.is_mix && 'Auto-generated mix (~50 items): YouTube makes it for you, it never ends.',
    pl.total > pl.count && `Only the first ${pl.count} of ${pl.total} items can be downloaded here.`,
  ].filter(Boolean);
  el.pl.replaceChildren(
    h(
      'div',
      { class: 'pl-tools' },
      h('label', { for: 'pl-range' }, 'Items'),
      view.range,
      button('All', all),
      button('None', () => new Set()),
      view.count,
    ),
    view.msg,
    ...notes.map((n) => h('p', { class: 'meta' }, n)),
    list,
  );
  if (pl.count > pl.items.length) {
    el.pl.append(h('p', { class: 'meta' }, `…and ${pl.count - pl.items.length} more: choose them with the range above, like ${pl.items.length + 1}-${pl.count}.`));
  }
  list.addEventListener('change', (e) => {
    const index = Number(e.target.value);
    if (e.target.checked) chosen.add(index);
    else chosen.delete(index);
    sync();
  });
  view.range.addEventListener('input', () => {
    const parsed = parseRange(view.range.value, probe.playlist.count);
    view.msg.textContent = parsed ? '' : 'Use item numbers and ranges, like 1-10, 15.';
    if (!parsed) return;
    chosen = parsed;
    sync(true);
  });
  sync();
}

export const count = () => chosen.size;

/** Estimated bytes of the selected items for an option (its kbps × their known durations). */
export function estimate(option) {
  const durations = probe.playlist.durations;
  let seconds = 0;
  for (const index of chosen) seconds += durations[index - 1] || 0;
  return option?.kbps && seconds ? option.kbps * 125 * seconds : null;
}

const titleOf = (index) => {
  const item = probe.playlist.items[index - 1];
  return item?.title || item?.id || `Item ${index}`;
};

// --- downloading --------------------------------------------------------------------------------

function saveError(err) {
  return { code: 'save_failed', message: "Couldn't write a file into the folder.", hint: 'Check the folder and try again.', detail: `${err.name}: ${err.message}` };
}

/**
 * Download the selected items. Runs inside the click/submit handler: the folder picker needs that
 * activation, so it is the first thing awaited. `hk` gives main.js's shared pieces.
 */
export async function download(option, extra, hk) {
  const { ctx } = hk;
  const items = [...chosen].sort((a, b) => a - b);
  if (!items.length) {
    view.range.focus();
    return;
  }
  const run = ++ctx.run;
  hk.remember(option);
  Object.assign(ctx, { option, job: null, handle: null, stream: null });
  let mode = save.canPickDir() ? 'folder' : 'zip';
  let dir = null;
  if (mode === 'folder') {
    if (!go('saving')) return;
    el.downloadText.textContent = 'Choose a folder…';
    const result = await save.pickDir();
    if (run !== ctx.run) return;
    if (result.cancelled) {
      hk.backToReady();
      return;
    }
    if (result.fallback) {
      mode = 'zip';
      ui.log(`Folder picker unavailable (${result.fallback}); the browser saves a ZIP instead.`, 'warning');
    } else {
      dir = result.handle;
    }
  }

  if (!go('working')) return;
  const title = probe.meta.title || 'Playlist';
  el.workTitle.textContent = title;
  ui.steps([], null);
  ui.bar(null);
  ui.stats('');
  ui.status('Starting');
  startList(items);
  el.cancel.focus();
  ui.log(`Playlist: ${items.length} items as ${option.label} (${option.id}), ${mode === 'folder' ? 'into a folder' : 'as a ZIP'}`);

  const body = { probe_id: probe.probe_id, option_id: option.id, options: { ...extra.options, items } };
  if (extra.options.argv) ui.log(`yt-dlp options: ${extra.options.argv.join(' ')}`);
  let job;
  try {
    try {
      job = await api.createJob(body);
    } catch (err) {
      if (err.code !== 'probe_expired') throw err;
      ui.log('The playlist info expired; getting it again.');
      probe = ctx.probe = await api.probe(probe.canonical_url, null, undefined, true);
      body.probe_id = probe.probe_id;
      job = await api.createJob(body);
    }
  } catch (err) {
    if (run === ctx.run) hk.failJob(err);
    return;
  }
  if (run !== ctx.run) {
    api.deleteJob(job.job_id); // cancelled while the job was being created
    return;
  }
  ctx.job = job;
  const st = { run, mode, title, folder: null, queue: [], writing: false, ready: false, delivered: false, finished: false, saved: 0, bytes: 0, done: 0, failed: [], total: items.length, current: 0 };
  ctx.abort = new AbortController();
  if (dir) {
    try {
      st.folder = await dir.getDirectoryHandle(save.baseName(title), { create: true });
    } catch (err) {
      if (run === ctx.run) hk.failJob(saveError(err));
      return;
    }
  } else {
    save.download(job.zip_url); // the browser's own download starts now and grows item by item
  }
  ctx.stream = api.follow(job, (type, data) => {
    if (run === ctx.run) onEvent(st, type, data, hk);
  });
}

function onEvent(st, type, data, hk) {
  switch (type) {
    case 'item':
      onItem(st, data, hk);
      break;
    case 'progress':
      if (data.item) {
        const pct = data.pct ?? 0;
        ui.bar(((st.done + st.failed.length + pct / 100) / st.total) * 100);
      }
      break;
    case 'log':
      ui.log(data.msg, data.level);
      break;
    case 'ready':
      st.ready = true;
      if (st.mode === 'zip') ui.status('Finishing the ZIP');
      check(st, hk);
      break;
    case 'delivered':
      st.ready = st.delivered = true;
      check(st, hk);
      break;
    case 'state':
      if (data.state === 'expired') hk.failJob({ code: 'expired', message: 'The files are no longer available.', hint: 'Start the download again.' });
      break;
    case 'error':
      hk.failJob(data);
      break;
    case 'cancelled':
      ui.log('The download was cancelled.');
      hk.backToReady();
      break;
    case 'snapshot':
      for (const item of data.items || []) onItem(st, { ...item, file_url: `/api/jobs/${hk.ctx.job.job_id}/items/${item.index}/file` }, hk);
      if (data.state === 'error' && data.error) hk.failJob(data.error);
      else if (data.state === 'cancelled') hk.backToReady();
      else if (data.state === 'expired') onEvent(st, 'state', data, hk);
      else if (data.state === 'delivered') onEvent(st, 'delivered', {}, hk);
      else if (data.state === 'ready') onEvent(st, 'ready', {}, hk);
      break;
    case 'lost':
      hk.failJob(data);
      break;
  }
}

// --- the item list ------------------------------------------------------------------------------

const rows = new Map();

function startList(items) {
  rows.clear();
  el.items.replaceChildren(
    ...items.map((index) => {
      const row = h('li', { class: 'item is-queued' }, h('span', { class: 'item-mark', 'aria-hidden': 'true' }), h('span', { class: 'item-num' }, String(index)), h('span', { class: 'item-title' }, titleOf(index)), h('span', { class: 'meta item-state' }, 'Waiting'));
      rows.set(index, { row, state: 'queued' });
      return row;
    }),
  );
  el.items.hidden = false;
}

function setRow(index, state, text) {
  const entry = rows.get(index);
  if (!entry) return;
  entry.state = state;
  const { row } = entry;
  row.className = `item is-${state}`;
  row.children[0].replaceChildren(state === 'done' ? icon('check') : state === 'error' ? icon('x') : '');
  row.children[3].textContent = text;
  if (state === 'active' && el.items.scrollHeight > el.items.clientHeight) {
    el.items.scrollTop = row.offsetTop - el.items.offsetTop - el.items.clientHeight / 3;
  }
}

function onItem(st, data, hk) {
  const entry = rows.get(data.index);
  if (!entry || ['done', 'error'].includes(entry.state)) return;
  const position = [...rows.keys()].indexOf(data.index) + 1;
  switch (data.state) {
    case 'preparing':
    case 'downloading':
    case 'processing':
      if (entry.state === 'ready') return;
      setRow(data.index, 'active', data.label || 'Working');
      ui.status(`Item ${position} of ${st.total}: ${data.label || 'Working'}`);
      if (data.state === 'preparing') ui.bar(((st.done + st.failed.length) / st.total) * 100);
      break;
    case 'ready':
      if (entry.state === 'ready') return;
      st.done += 1;
      setRow(data.index, 'ready', st.mode === 'folder' ? 'Saving…' : 'Adding to the ZIP…');
      if (st.mode === 'folder') {
        st.queue.push(data);
        pump(st, hk);
      }
      progressed(st);
      break;
    case 'delivered':
      if (st.mode === 'zip') setRow(data.index, 'done', 'In the ZIP');
      break;
    case 'error': {
      const message = data.error?.message || 'Failed';
      st.failed.push({ index: data.index, message });
      setRow(data.index, 'error', message);
      ui.log(`Item ${data.index} failed: ${message}${data.error?.detail ? ` (${data.error.detail})` : ''}`, 'error');
      progressed(st);
      break;
    }
  }
}

function progressed(st) {
  const finished = st.done + st.failed.length;
  ui.bar((finished / st.total) * 100);
  ui.stats([`${st.done} of ${st.total} downloaded`, st.failed.length && `${st.failed.length} failed`].filter(Boolean).join(' · '));
  ui.announce(`${finished} of ${st.total} items done`);
}

/** Folder delivery: write each ready item into the folder, one at a time. */
async function pump(st, hk) {
  if (st.writing) return;
  st.writing = true;
  try {
    while (st.queue.length && st.run === hk.ctx.run) {
      const item = st.queue[0];
      const file = await st.folder.getFileHandle(item.filename, { create: true });
      const written = await save.writeTo(file, item.file_url, () => {}, hk.ctx.abort.signal);
      st.queue.shift();
      st.saved += 1;
      st.bytes += written;
      setRow(item.index, 'done', `Saved · ${ui.size(written)}`);
    }
  } catch (err) {
    st.writing = false;
    if (st.run !== hk.ctx.run || err.name === 'AbortError') return;
    hk.failJob(err instanceof api.ApiError ? err : saveError(err));
    return;
  }
  st.writing = false;
  check(st, hk);
}

function check(st, hk) {
  if (st.finished || st.run !== hk.ctx.run) return;
  const complete = st.mode === 'folder' ? st.ready && !st.queue.length && !st.writing : st.delivered;
  if (!complete) return;
  st.finished = true;
  const where = st.mode === 'folder' ? save.baseName(st.title) : hk.ctx.job.suggested_name;
  hk.finish(where, st.mode === 'folder' ? st.bytes : null, `${st.done} item${st.done === 1 ? '' : 's'}`);
  el.doneFile.textContent = `${st.done} of ${st.total} items ${st.mode === 'folder' ? `saved to the folder “${where}”${st.bytes ? ` · ${ui.size(st.bytes)}` : ''}` : `in ${where}`}`;
  if (st.failed.length) {
    el.doneFailed.replaceChildren(h('li', { class: 'meta' }, `${st.failed.length} failed:`), ...st.failed.map((f) => h('li', {}, icon('x'), h('span', {}, `${f.index} · ${titleOf(f.index)} — ${f.message}`))));
    el.doneFailed.hidden = false;
  }
  if (st.mode === 'folder') api.deleteJob(hk.ctx.job.job_id);
}
