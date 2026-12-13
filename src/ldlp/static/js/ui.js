// Rendering: one function per piece of the screen. No state lives here except DOM references.

const $ = (id) => document.getElementById(id);
export const el = {
  linkForm: $('link-form'),
  url: $('url'),
  probeBar: $('probe-bar'),
  linkStatus: $('link-status'),
  recent: $('recent'),
  recentList: $('recent-list'),
  recentClear: $('recent-clear'),
  ready: $('ready'),
  thumb: $('thumb'),
  mediaTitle: $('media-title'),
  mediaMeta: $('media-meta'),
  plHint: $('pl-hint'),
  plHintText: $('pl-hint-text'),
  plOpen: $('pl-open'),
  pl: $('pl'),
  formatForm: $('format-form'),
  langRow: $('lang-row'),
  lang: $('lang'),
  containerSeg: $('container-seg'),
  containers: $('containers'),
  rows: $('rows'),
  more: $('more'),
  rowsMore: $('rows-more'),
  download: $('download'),
  downloadText: $('download-text'),
  work: $('work'),
  workTitle: $('work-title'),
  steps: $('steps'),
  bar: $('bar'),
  barFill: $('bar-fill'),
  workStatus: $('work-status'),
  workStats: $('work-stats'),
  announce: $('announce'),
  items: $('items'),
  cancel: $('cancel'),
  done: $('done'),
  doneFile: $('done-file'),
  doneFailed: $('done-failed'),
  again: $('again'),
  error: $('error'),
  errMsg: $('err-msg'),
  errHint: $('err-hint'),
  retry: $('retry'),
  errCopy: $('err-copy'),
  details: $('details'),
  log: $('log'),
  copyLog: $('copy-log'),
  bookmarklet: $('bookmarklet'),
  settingsOpen: $('settings-open'),
  settingsDot: $('settings-dot'),
  errSettings: $('err-settings'),
};

/** Build an element: h('span', {class: 'x'}, 'text', child…). */
export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === false || value == null) continue;
    if (key === 'class') node.className = value;
    else if (value === true) node.setAttribute(key, '');
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c != null && c !== false));
  return node;
}

export function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}

// --- formatting ---------------------------------------------------------------------------------

export function size(bytes) {
  if (bytes == null) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let n = bytes;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  const digits = i < 2 ? 0 : n < 10 ? (i === 2 ? 1 : 2) : n < 100 ? 1 : 0;
  return `${n.toFixed(digits)} ${units[i]}`;
}

export const optionSize = (opt) => (opt.size == null ? '' : `${opt.size_estimated ? '~' : ''}${size(opt.size)}`);

export function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const hh = Math.floor(s / 3600);
  const mm = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return hh ? `${hh}:${String(mm).padStart(2, '0')}:${ss}` : `${mm}:${ss}`;
}

function eta(seconds) {
  if (seconds == null) return '';
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s left`;
  const m = Math.floor(seconds / 60);
  return m < 60 ? `${m} min ${Math.round(seconds % 60)} s left` : `${Math.floor(m / 60)} h ${m % 60} min left`;
}

/** "youtube.com/watch?v=…" for display. */
export const shortLink = (url) => url.replace(/^https?:\/\//, '').replace(/^www\./, '');

// --- sections -----------------------------------------------------------------------------------

const SECTIONS = {
  idle: [],
  probing: [],
  ready: ['ready'],
  saving: ['ready'],
  working: ['work'],
  transferring: ['work'],
  done: ['done'],
  error: ['error'],
};

const LOG_STATES = ['working', 'transferring', 'done', 'error'];

export function show(state) {
  const visible = SECTIONS[state];
  for (const name of ['ready', 'work', 'done', 'error']) el[name].hidden = !visible.includes(name);
  el.probeBar.hidden = state !== 'probing';
  el.recent.hidden = state !== 'idle' || !el.recentList.firstChild;
  if (!['working', 'transferring'].includes(state)) el.items.hidden = true;
  el.details.hidden = !LOG_STATES.includes(state) || !el.log.firstChild;
  el.download.disabled = state === 'saving';
}

export function linkStatus(kind, text, code) {
  el.linkStatus.replaceChildren();
  if (!kind) return;
  if (kind === 'probing') {
    el.linkStatus.append(text || 'Getting video info…');
    return;
  }
  el.linkStatus.append(icon('check'), h('span', {}, `${text} `, h('code', {}, code)));
}

// --- ready --------------------------------------------------------------------------------------

export function media(meta, count) {
  el.mediaTitle.textContent = meta.title || 'Untitled';
  el.mediaMeta.textContent = [meta.channel, count, meta.duration ? clock(meta.duration) : null]
    .filter(Boolean)
    .join(' · ');
  el.thumb.hidden = !meta.thumbnail;
  if (meta.thumbnail) el.thumb.src = meta.thumbnail;
  else el.thumb.removeAttribute('src');
}

export function languages(list, current) {
  el.langRow.hidden = list.length < 2;
  el.lang.replaceChildren(
    ...list.map((l) => h('option', { value: l.code, selected: l.code === current }, l.original ? `${l.label} (original)` : l.label)),
  );
}

const CONTAINER_LABELS = { mp4: 'MP4 (plays everywhere)', mkv: 'MKV', webm: 'WebM' };

export function containers(list, current, visible) {
  el.containerSeg.hidden = !visible || list.length < 2;
  el.containers.replaceChildren(
    ...list.map((c) =>
      h('label', {}, h('input', { type: 'radio', name: 'container', value: c, checked: c === current }), h('span', {}, CONTAINER_LABELS[c] || c.toUpperCase())),
    ),
  );
}

/** Render the option rows; `options` are already adapted to the chosen container. */
export function rows(options, selectedId) {
  const row = (opt) =>
    h(
      'label',
      { class: 'opt' },
      h('input', { type: 'radio', name: 'format', value: opt.id, checked: opt.id === selectedId, disabled: opt.disabled }),
      h(
        'span',
        { class: 'opt-body' },
        h('span', { class: 'dot' }),
        h('span', { class: 'opt-label' }, opt.label, opt.best ? h('span', { class: 'badge' }, icon('star'), 'Best quality') : null),
        h('span', { class: 'opt-size' }, optionSize(opt)),
        h('span', { class: 'opt-detail' }, opt.detail),
      ),
    );
  const primary = options.filter((o) => o.group !== 'more');
  const more = options.filter((o) => o.group === 'more');
  el.rows.replaceChildren(...primary.map(row));
  el.rowsMore.replaceChildren(...more.map(row));
  el.more.hidden = more.length === 0;
  if (more.some((o) => o.id === selectedId)) el.more.open = true;
}

export const checkedFormat = () => el.formatForm.querySelector('input[name="format"]:checked');

export function downloadLabel(type, opt) {
  const sizeText = opt ? optionSize(opt) : '';
  el.downloadText.textContent = `Download ${type}${sizeText ? ` · ${sizeText}` : ''}`;
  el.download.disabled = !opt;
}

// --- working ------------------------------------------------------------------------------------

const STEP_LABELS = { info: 'Getting info', download: 'Downloading', convert: 'Converting', save: 'Saving' };

export function steps(list, current) {
  el.steps.hidden = !list.length;
  const at = list.indexOf(current);
  el.steps.replaceChildren(
    ...list.map((s, i) => {
      const status = i < at ? 'done' : i === at ? 'current' : 'todo';
      return h(
        'li',
        { class: `step is-${status}`, 'aria-current': status === 'current' ? 'step' : null },
        status === 'done' ? icon('check') : null,
        STEP_LABELS[s],
        status === 'done' ? h('span', { class: 'sr-only' }, ' (done)') : null,
      );
    }),
  );
}

/** Set the bar: a percentage, or null for an indeterminate bar. */
export function bar(pct) {
  const indeterminate = pct == null;
  el.bar.classList.toggle('is-indeterminate', indeterminate);
  el.barFill.style.width = indeterminate ? '' : `${Math.min(100, Math.max(0, pct))}%`;
  if (indeterminate) el.bar.removeAttribute('aria-valuenow');
  else el.bar.setAttribute('aria-valuenow', String(Math.round(pct)));
}

export function status(text) {
  el.workStatus.textContent = text;
}

export function stats(text) {
  el.workStats.textContent = text;
}

export function downloadStats({ bytes, total, speed, eta: left }) {
  const parts = [];
  if (bytes != null) parts.push(total ? `${size(bytes)} / ${size(total)}` : size(bytes));
  if (speed) parts.push(`${size(speed)}/s`);
  if (left != null) parts.push(eta(left));
  stats(parts.join(' · '));
}

let lastAnnounced = '';
export function announce(text) {
  if (text === lastAnnounced) return;
  lastAnnounced = text;
  el.announce.textContent = text;
}

// --- done / error -------------------------------------------------------------------------------

export function done(name, bytes) {
  el.doneFile.textContent = [name, bytes != null ? size(bytes) : null].filter(Boolean).join(' · ');
  el.doneFailed.hidden = true;
}

// --- recent downloads (Phase 7) ------------------------------------------------------------------

function ago(ms) {
  const min = Math.round((Date.now() - ms) / 60000);
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  if (min < 1440) return `${Math.round(min / 60)} h ago`;
  const days = Math.round(min / 1440);
  return days < 8 ? `${days} day${days === 1 ? '' : 's'} ago` : new Date(ms).toLocaleDateString();
}

export function recent(list) {
  el.recentList.replaceChildren(
    ...list.map((entry, i) =>
      h(
        'li',
        {},
        h(
          'button',
          { class: 'recent-item', type: 'button', 'data-i': i, title: `Get “${entry.title}” again` },
          icon(entry.playlist ? 'list' : entry.type === 'video' ? 'video' : 'music'),
          h('span', { class: 'recent-text' }, h('span', { class: 'recent-title' }, entry.title), h('span', { class: 'meta' }, [entry.label, ago(entry.at)].filter(Boolean).join(' · '))),
        ),
      ),
    ),
  );
}

// Errors that a setting can fix link straight to its section of the Settings dialog.
const SETTINGS_FOR = {
  bot_check: ['cookies', 'Open cookie settings'],
  age_restricted: ['cookies', 'Open cookie settings'],
  geo_blocked: ['proxy', 'Open proxy settings'],
};

export function error(err) {
  el.errMsg.textContent = err.message || 'Something went wrong.';
  el.errHint.textContent = err.hint || '';
  el.errHint.hidden = !err.hint;
  const [section, label] = SETTINGS_FOR[err.code] || [];
  el.errSettings.hidden = !section;
  el.errSettings.dataset.section = section || '';
  if (label) el.errSettings.lastChild.textContent = label;
}

export function updateDot(available) {
  el.settingsDot.hidden = !available;
  el.settingsOpen.title = available ? 'A yt-dlp update is available' : '';
}

// --- details log --------------------------------------------------------------------------------

const MAX_LINES = 200;

export function log(msg, level = 'info') {
  const stick = el.log.scrollTop + el.log.clientHeight >= el.log.scrollHeight - 8;
  const prefix = level === 'warning' ? 'WARNING: ' : level === 'error' ? 'ERROR: ' : '';
  el.log.append(h('div', { class: level === 'warning' ? 'warn' : level === 'error' ? 'error' : null }, prefix + msg));
  while (el.log.childElementCount > MAX_LINES) el.log.firstElementChild.remove();
  if (stick) el.log.scrollTop = el.log.scrollHeight;
}

export function clearLog() {
  el.log.replaceChildren();
  el.details.hidden = true;
  el.details.open = false;
}

export const logText = () => [...el.log.children].map((line) => line.textContent).join('\n');

export async function copyLog(button) {
  const text = logText();
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    // no clipboard access (plain http on another host): select the text instead
    el.details.open = true;
    getSelection().selectAllChildren(el.log);
  }
  const label = button.lastChild;
  const before = label.textContent;
  label.textContent = ok ? 'Copied' : 'Press Ctrl+C';
  setTimeout(() => (label.textContent = before), 1500);
}
