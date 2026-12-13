// "All yt-dlp options" dialog (docs/spec/03-ux.md, Phase 6, ADR-0008): the whole catalog from
// yt-dlp's own parser, searchable, with typed inputs, chips for the chosen options, a raw-flags
// box checked live by the server, and named presets. Loaded on first open, with the catalog.

import { ApiError } from './api.js';
import { h, icon } from './ui.js';

const PRESETS = 'ldlp:presets';
const e = {}; // elements
let dialog = null;
let catalog = null;
let entries = []; // {opt, row, text}
const byFlag = new Map();
let state = { chips: [], raw: '', override: false };
let report = () => {};
let lastCheck = null;
let seq = 0;
let timer = 0;

// --- shell-like splitting ----------------------------------------------------------------------

/** Split like a POSIX shell: quotes, backslash escapes. Throws on an unclosed quote. */
export function split(text) {
  const out = [];
  let cur = '';
  let any = false;
  let quote = '';
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (quote === "'") {
      if (c === "'") quote = '';
      else cur += c;
    } else if (quote === '"') {
      if (c === '"') quote = '';
      else if (c === '\\' && '"\\$`'.includes(text[i + 1] ?? '')) cur += text[++i];
      else cur += c;
    } else if (c === "'" || c === '"') {
      quote = c;
      any = true;
    } else if (c === '\\' && i + 1 < text.length) {
      cur += text[++i];
      any = true;
    } else if (/\s/.test(c)) {
      if (any || cur) out.push(cur);
      cur = '';
      any = false;
    } else {
      cur += c;
    }
  }
  if (quote) throw new Error(`A ${quote === '"' ? 'double' : 'single'} quote isn’t closed.`);
  if (any || cur) out.push(cur);
  return out;
}

/** Quote an argument for display in the raw box or a chip. */
const quote = (arg) => (arg === '' || /[\s'"\\$`]/.test(arg) ? `'${arg.replace(/'/g, "'\\''")}'` : arg);

// --- api ----------------------------------------------------------------------------------------

async function fetchJson(path, init) {
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    throw new ApiError({ code: 'offline', message: "Couldn't reach lightweight-dlp.", detail: String(err) });
  }
  if (!res.ok) {
    let body = null;
    try {
      body = await res.json();
    } catch {
      // not JSON
    }
    throw new ApiError(body?.error ?? { message: `HTTP ${res.status}` }, res.status);
  }
  return res.json();
}

const loadCatalog = () => fetchJson('/api/options/catalog'); // revalidated with its ETag
const validate = (argv, override) =>
  fetchJson('/api/options/validate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ argv, override_format: override }),
    cache: 'no-store',
  });

// --- the argument list --------------------------------------------------------------------------

function argv() {
  const args = state.chips.flatMap((chip) => [chip.flag, ...chip.values]);
  return [...args, ...split(state.raw)];
}

function say(node, text, kind = '') {
  node.textContent = text;
  node.className = `meta note${kind ? ` is-${kind}` : ''}`;
}

/** Check the current options with the server (debounced while typing). */
function check(delay = 300) {
  clearTimeout(timer);
  let args;
  try {
    args = argv();
  } catch (err) {
    lastCheck = { ok: false, errors: [{ flag: null, message: err.message }], notes: [], warnings: [] };
    showCheck([]);
    return;
  }
  if (!args.length) {
    lastCheck = null;
    showCheck(args);
    return;
  }
  say(e.status, 'Checking…');
  const mine = ++seq;
  timer = setTimeout(async () => {
    try {
      const result = await validate(args, state.override);
      if (mine !== seq) return;
      lastCheck = result;
    } catch (err) {
      if (mine !== seq) return;
      lastCheck = { ok: false, errors: [{ flag: null, message: err.message }], notes: [], warnings: [] };
    }
    showCheck(args);
  }, delay);
}

function showCheck(args) {
  const c = lastCheck;
  const bad = new Set((c?.errors || []).map((err) => err.flag));
  for (const chip of e.chips.children) chip.classList.toggle('is-error', bad.has(chip.dataset.flag));
  e.problems.replaceChildren(
    ...(c?.errors || []).map((err) => h('li', { class: 'is-error' }, err.flag ? h('code', {}, err.flag) : null, err.flag ? ' — ' : null, err.message)),
    ...(c?.notes || []).map((note) => h('li', { class: 'is-warn' }, note)),
    ...(c?.warnings || []).map((w) => h('li', { class: 'is-warn' }, `yt-dlp: ${w}`)),
  );
  if (!args.length) say(e.status, 'No options set: downloads use the choices on the page.');
  else if (c?.ok) say(e.status, `${plural(args.filter((a) => a.startsWith('-')).length, 'option')} — all allowed.`, 'ok');
  else if (c) say(e.status, 'Fix these before downloading:', 'error');
  publish(args);
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

function publish(args) {
  report({ ...state, argv: args, check: lastCheck });
}

// --- chips --------------------------------------------------------------------------------------

function renderChips() {
  e.chips.replaceChildren(
    ...state.chips.map((chip, i) =>
      h(
        'li',
        { class: 'chip', 'data-flag': chip.flag },
        h('code', {}, [chip.flag, ...chip.values.map(quote)].join(' ')),
        h('button', { class: 'btn btn-ghost btn-small', type: 'button', 'data-remove': String(i), 'aria-label': `Remove ${chip.flag}` }, icon('x')),
      ),
    ),
  );
  e.chipsEmpty.hidden = state.chips.length > 0;
}

function addChip(flag, values) {
  state.chips.push({ flag, values });
  renderChips();
  check(0);
}

// --- the catalog list ---------------------------------------------------------------------------

function control(opt) {
  if (opt.denied) return h('p', { class: 'meta reason' }, `Turned off here: ${opt.reason}`);
  const add = h('button', { class: 'btn btn-small', type: opt.takes_value ? 'submit' : 'button', 'data-add': opt.flag, 'aria-label': `Add ${opt.flag}` }, 'Add');
  if (!opt.takes_value) return h('div', { class: 'row' }, add);
  const names = (opt.metavar || 'VALUE').split(' ');
  const inputs = Array.from({ length: opt.nargs }, (_, i) => {
    const label = `${opt.flag} ${names[i] || names.at(-1)}`;
    if (opt.type === 'choice') {
      return h('select', { 'aria-label': label }, ...opt.choices.map((c) => h('option', { value: c }, c)));
    }
    const number = opt.type === 'int' || opt.type === 'float';
    return h('input', {
      class: 'input',
      type: number ? 'number' : 'text',
      step: opt.type === 'float' ? 'any' : null,
      placeholder: names[i] || names.at(-1),
      'aria-label': label,
      autocomplete: 'off',
      spellcheck: 'false',
    });
  });
  return h('form', { class: 'row', 'data-flag': opt.flag, novalidate: true }, ...inputs, add);
}

function buildList() {
  const frag = document.createDocumentFragment();
  for (const group of catalog.groups) {
    const items = group.options.map((opt) => {
      const row = h(
        'li',
        { class: `cat-item${opt.denied ? ' is-denied' : ''}` },
        h('div', { class: 'cat-flags' }, h('code', {}, opt.flags.join(', ')), opt.metavar ? h('span', { class: 'meta' }, ` ${opt.metavar}`) : null, opt.hidden ? h('span', { class: 'meta' }, ' (deprecated)') : null),
        h('p', { class: 'meta cat-help' }, opt.help),
        control(opt),
      );
      const text = `${opt.flags.join(' ')} ${opt.metavar || ''} ${opt.help}`.toLowerCase();
      entries.push({ opt, row, text });
      byFlag.set(opt.flag, opt);
      return row;
    });
    const list = h('ul', { class: 'cat-list' }, ...items);
    const section = h('section', { class: 'cat-group' }, h('h3', { class: 'set-title' }, group.title), list);
    group.section = section;
    group.rows = items;
    frag.append(section);
  }
  e.list.replaceChildren(frag);
}

/** Show the options matching every word of the search (flags, value names, help). */
export function search(query) {
  const started = performance.now();
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  let shown = 0;
  for (const entry of entries) {
    const match = words.every((w) => entry.text.includes(w));
    entry.row.hidden = !match;
    if (match) shown += 1;
  }
  for (const group of catalog.groups) group.section.hidden = group.rows.every((row) => row.hidden);
  e.found.textContent = words.length ? `${plural(shown, 'option')} found` : `${plural(entries.length, 'option')}`;
  const ms = performance.now() - started;
  e.list.dataset.searchMs = ms.toFixed(2);
  return ms;
}

// --- presets ------------------------------------------------------------------------------------

function presets() {
  try {
    return JSON.parse(localStorage.getItem(PRESETS) || '{}');
  } catch {
    return {};
  }
}

function storePresets(all) {
  try {
    localStorage.setItem(PRESETS, JSON.stringify(all));
    return true;
  } catch {
    return false;
  }
}

function renderPresets(selected = '') {
  const names = Object.keys(presets()).sort((a, b) => a.localeCompare(b));
  e.presetPick.replaceChildren(h('option', { value: '' }, names.length ? 'Choose a preset…' : 'No presets yet'), ...names.map((n) => h('option', { value: n, selected: n === selected }, n)));
  e.presetLoad.disabled = e.presetDelete.disabled = !names.length;
}

function savePreset() {
  const name = e.presetName.value.trim();
  if (!name) {
    say(e.presetStatus, 'Give the preset a name first.', 'warn');
    e.presetName.focus();
    return;
  }
  const all = presets();
  all[name] = { chips: state.chips, raw: state.raw, override: state.override };
  if (!storePresets(all)) {
    say(e.presetStatus, 'The browser didn’t let the page save it.', 'error');
    return;
  }
  e.presetName.value = '';
  renderPresets(name);
  say(e.presetStatus, `Saved “${name}”.`, 'ok');
}

function loadPreset() {
  const name = e.presetPick.value;
  const preset = presets()[name];
  if (!preset) return;
  apply({ chips: preset.chips || [], raw: preset.raw || '', override: !!preset.override });
  say(e.presetStatus, `Loaded “${name}”.`, 'ok');
}

function deletePreset() {
  const name = e.presetPick.value;
  if (!name || !confirm(`Delete the preset “${name}”?`)) return;
  const all = presets();
  delete all[name];
  storePresets(all);
  renderPresets();
  say(e.presetStatus, `Deleted “${name}”.`, 'ok');
}

function apply(next) {
  state = { chips: next.chips.map((c) => ({ flag: c.flag, values: [...c.values] })), raw: next.raw, override: next.override };
  e.raw.value = state.raw;
  e.override.checked = state.override;
  renderChips();
  check(0);
}

// --- building -----------------------------------------------------------------------------------

function build() {
  e.close = h('button', { class: 'btn btn-ghost btn-small', type: 'button', 'aria-label': 'Close' }, icon('x'));
  e.chips = h('ul', { class: 'chips', 'aria-label': 'Chosen options' });
  e.chipsEmpty = h('p', { class: 'meta' }, 'Nothing chosen yet: add options from the list below.');
  e.raw = h('textarea', { id: 'o-raw', class: 'input raw', rows: '2', spellcheck: 'false', autocomplete: 'off', placeholder: "--embed-chapters --parse-metadata 'title:%(artist)s - %(title)s'" });
  e.override = h('input', { type: 'checkbox' });
  e.status = h('p', { class: 'meta note', 'aria-live': 'polite' });
  e.problems = h('ul', { class: 'problems' });
  e.search = h('input', { id: 'o-search', class: 'input', type: 'search', autocomplete: 'off', spellcheck: 'false', placeholder: 'Search, e.g. “subtitle” or “--embed”' });
  e.found = h('p', { class: 'meta', 'aria-live': 'polite' });
  e.list = h('div', { class: 'cat' }, h('p', { class: 'meta' }, 'Loading the options…'));
  e.presetPick = h('select', { 'aria-label': 'Saved presets' });
  e.presetLoad = h('button', { class: 'btn btn-small', type: 'button' }, 'Load');
  e.presetDelete = h('button', { class: 'btn btn-small btn-ghost', type: 'button' }, 'Delete');
  e.presetName = h('input', { class: 'input', type: 'text', autocomplete: 'off', placeholder: 'Preset name', 'aria-label': 'Preset name' });
  e.presetSave = h('button', { class: 'btn btn-small', type: 'submit' }, 'Save as preset');
  e.presetStatus = h('p', { class: 'meta note', 'aria-live': 'polite' });
  e.reset = h('button', { class: 'btn btn-small btn-ghost', type: 'button' }, 'Reset');
  e.done = h('button', { class: 'btn btn-small', type: 'button' }, 'Done');

  dialog = h(
    'dialog',
    { class: 'dialog dialog-wide', 'aria-labelledby': 'o-heading' },
    h('div', { class: 'dialog-head' }, h('h2', { id: 'o-heading', class: 'title' }, 'All yt-dlp options'), e.close),
    h(
      'div',
      { class: 'dialog-body stack' },
      h(
        'section',
        { class: 'set-section stack-s', 'aria-labelledby': 'o-chosen' },
        h('h3', { id: 'o-chosen', class: 'set-title' }, 'Chosen options'),
        e.chips,
        e.chipsEmpty,
        h('label', { for: 'o-raw' }, 'More flags, typed like on the command line'),
        e.raw,
        h('label', { class: 'check' }, e.override, h('span', {}, 'Let advanced options override the format ', h('span', { class: 'meta' }, '— otherwise the format chosen on the page wins over -f, -x and the like'))),
        e.status,
        e.problems,
        h('div', { class: 'actions' }, e.done, e.reset),
      ),
      h(
        'section',
        { class: 'set-section stack-s', 'aria-labelledby': 'o-presets' },
        h('h3', { id: 'o-presets', class: 'set-title' }, 'Presets'),
        h('div', { class: 'row' }, e.presetPick, e.presetLoad, e.presetDelete),
        h('form', { class: 'row', novalidate: true, 'data-preset': '' }, e.presetName, e.presetSave),
        e.presetStatus,
      ),
      h(
        'section',
        { class: 'set-section stack-s', 'aria-labelledby': 'o-all' },
        h('h3', { id: 'o-all', class: 'set-title' }, 'Every option'),
        h('label', { for: 'o-search', class: 'sr-only' }, 'Search the options'),
        e.search,
        e.found,
        e.list,
      ),
    ),
  );
  document.body.append(dialog);

  e.close.addEventListener('click', () => dialog.close());
  e.done.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (ev) => {
    if (ev.target === dialog) dialog.close(); // a click on the backdrop
  });
  e.raw.addEventListener('input', () => {
    state.raw = e.raw.value;
    check();
  });
  e.override.addEventListener('change', () => {
    state.override = e.override.checked;
    check(0);
  });
  e.chips.addEventListener('click', (ev) => {
    const button = ev.target.closest('[data-remove]');
    if (!button) return;
    state.chips.splice(Number(button.dataset.remove), 1);
    renderChips();
    check(0);
    (e.chips.querySelector('button') || e.search).focus();
  });
  e.search.addEventListener('input', () => search(e.search.value));
  e.list.addEventListener('click', (ev) => {
    const button = ev.target.closest('[data-add]');
    if (button && button.type !== 'submit') addChip(button.dataset.add, []); // forms submit below
  });
  e.list.addEventListener('submit', (ev) => {
    ev.preventDefault();
    addFromForm(ev.target);
  });
  e.presetLoad.addEventListener('click', loadPreset);
  e.presetDelete.addEventListener('click', deletePreset);
  dialog.querySelector('[data-preset]').addEventListener('submit', (ev) => {
    ev.preventDefault();
    savePreset();
  });
  e.reset.addEventListener('click', () => {
    apply({ chips: [], raw: '', override: false });
    say(e.presetStatus, '');
  });
}

function addFromForm(form) {
  const fields = [...form.querySelectorAll('input, select')];
  const empty = fields.find((f) => f.value.trim() === '');
  if (empty) {
    empty.focus();
    return;
  }
  addChip(form.dataset.flag, fields.map((f) => f.value));
  for (const f of fields) if (f.tagName === 'INPUT') f.value = '';
}

/** Open the dialog with the current advanced options; `onChange` gets every update. */
export async function open(current, onChange) {
  if (!dialog) build();
  report = onChange;
  if (!dialog.open) {
    apply({ chips: current.chips || [], raw: current.raw || '', override: !!current.override });
    renderPresets();
    dialog.showModal();
  }
  e.search.focus({ preventScroll: true });
  dialog.scrollTop = 0; // the chosen options first; the list is one Tab away
  if (catalog) return;
  try {
    catalog = await loadCatalog();
  } catch (err) {
    e.list.replaceChildren(h('p', { class: 'meta note is-error' }, `Couldn’t load the options: ${err.message}`));
    return;
  }
  buildList();
  dialog.scrollTop = 0;
  e.search.placeholder = `Search ${catalog.count} options of yt-dlp ${catalog.version}`;
  search(e.search.value);
}

export const option = (flag) => byFlag.get(flag);
