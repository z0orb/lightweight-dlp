// Settings dialog (docs/spec/03-ux.md → Settings, Phase 5): versions, yt-dlp updates, cookies,
// proxy. Loaded on first open, so the first page load stays small (NFR-P3).

import * as api from './api.js';
import { h, icon } from './ui.js';

const e = {}; // elements
let dialog = null;
let info = null;
let report = () => {};
let following = false;

// --- formatting ---------------------------------------------------------------------------------

function ago(seconds) {
  const s = Math.max(0, Date.now() / 1000 - seconds);
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} minutes ago`;
  if (s < 2 * 86400) return `${Math.round(s / 3600)} hours ago`;
  return `${Math.round(s / 86400)} days ago`;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

function say(node, text, kind = '') {
  node.textContent = text;
  node.className = `meta note${kind ? ` is-${kind}` : ''}`;
}

const button = (text, attrs = {}, iconName = null) => h('button', { class: 'btn', type: 'button', ...attrs }, iconName ? icon(iconName) : null, text);

function section(id, title, ...children) {
  return h('section', { id: `set-${id}`, class: 'set-section stack-s', 'aria-labelledby': `set-${id}-title` }, h('h3', { id: `set-${id}-title`, class: 'set-title' }, title), ...children);
}

// --- building -----------------------------------------------------------------------------------

function build() {
  e.versions = h('dl', { class: 'kv' });

  e.updStatus = h('p', { class: 'meta note', 'aria-live': 'polite' });
  e.channels = h(
    'fieldset',
    { class: 'seg seg-small' },
    h('legend', {}, 'Channel'),
    h(
      'div',
      { class: 'seg-items' },
      ...[
        ['stable', 'Stable (recommended)'],
        ['nightly', 'Nightly (newest fixes)'],
      ].map(([value, label]) => h('label', {}, h('input', { type: 'radio', name: 'channel', value }), h('span', {}, label))),
    ),
  );
  e.update = button('Update yt-dlp', {}, 'download');
  e.reset = button('Reset to bundled version');
  e.updLog = h('pre', { class: 'log', tabindex: '0', 'aria-label': 'Update log', hidden: true });

  e.cookieStatus = h('p', { class: 'meta note', 'aria-live': 'polite' });
  e.cookieFile = h('input', { type: 'file', accept: '.txt,text/plain', class: 'sr-only' });
  e.cookieUpload = h('label', { class: 'btn file-btn' }, e.cookieFile, icon('link'), 'Upload cookies.txt');
  e.cookieDelete = button('Delete', {}, 'x');

  e.proxy = h('input', { id: 'set-proxy-input', type: 'text', inputmode: 'url', autocomplete: 'off', spellcheck: 'false', placeholder: 'socks5://host:1080', class: 'input' });
  e.proxySave = h('button', { class: 'btn', type: 'submit' }, 'Save');
  e.proxyTest = button('Test');
  e.proxyStatus = h('p', { class: 'meta note', 'aria-live': 'polite' });
  e.proxyForm = h(
    'form',
    { class: 'stack-s', novalidate: true },
    h('label', { for: 'set-proxy-input' }, 'Proxy address'),
    h('div', { class: 'row' }, e.proxy, e.proxySave, e.proxyTest),
  );

  e.pot = h('p', { class: 'meta' });
  e.close = h('button', { class: 'btn btn-ghost btn-small', type: 'button', 'aria-label': 'Close settings' }, icon('x'));

  dialog = h(
    'dialog',
    { class: 'dialog', 'aria-labelledby': 'set-heading' },
    h('div', { class: 'dialog-head' }, h('h2', { id: 'set-heading', class: 'title' }, 'Settings'), e.close),
    h(
      'div',
      { class: 'dialog-body stack' },
      section('versions', 'Versions', e.versions),
      section(
        'ytdlp',
        'yt-dlp updates',
        e.updStatus,
        e.channels,
        h('div', { class: 'actions' }, e.update, e.reset),
        e.updLog,
      ),
      section(
        'cookies',
        'Cookies',
        e.cookieStatus,
        h('div', { class: 'actions' }, e.cookieUpload, e.cookieDelete),
        h('p', { class: 'meta' }, 'Cookies let yt-dlp act as a signed-in YouTube user, for age-restricted videos and bot checks. Use a throwaway Google account, not your own: export its youtube.com cookies in Netscape format (cookies.txt) from a private window. The file stays on the server and is never shown again.'),
      ),
      section(
        'proxy',
        'Proxy',
        e.proxyForm,
        e.proxyStatus,
        h('p', { class: 'meta' }, 'For geo-blocked videos or when YouTube blocks the server’s address. Leave empty and save for no proxy.'),
      ),
      section('pot', 'PO-token provider', e.pot),
    ),
  );
  document.body.append(dialog);

  e.close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (ev) => {
    if (ev.target === dialog) dialog.close(); // a click on the backdrop
  });
  e.channels.addEventListener('change', (ev) => setChannel(ev.target.value));
  e.update.addEventListener('click', () => runUpdater(() => api.startUpdate(checkedChannel())));
  e.reset.addEventListener('click', () => {
    if (confirm('Go back to the yt-dlp version that came with the app? The server restarts.')) runUpdater(api.resetYtdlp);
  });
  e.cookieFile.addEventListener('change', uploadCookies);
  e.cookieDelete.addEventListener('click', deleteCookies);
  e.proxyForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    saveProxy();
  });
  e.proxyTest.addEventListener('click', testProxy);
}

// --- rendering ----------------------------------------------------------------------------------

function render() {
  const v = info.versions;
  const rows = [
    ['lightweight-dlp', v.app],
    ['yt-dlp', `${v.ytdlp}${v.ytdlp_source === 'updated' ? ' (updated in the app)' : ' (bundled)'}`],
    ['ffmpeg', v.ffmpeg || 'not found'],
    ['Deno', v.deno || 'not found'],
    ['Python', v.python],
  ];
  e.versions.replaceChildren(...rows.flatMap(([k, val]) => [h('dt', {}, k), h('dd', {}, val)]));

  const y = info.ytdlp;
  for (const input of e.channels.querySelectorAll('input')) input.checked = input.value === y.channel;
  e.reset.hidden = v.ytdlp_source !== 'updated' && y.pending !== 'update';
  if (!following) renderUpdateStatus();

  const c = info.cookies;
  if (c.present) {
    const parts = [`Cookies file uploaded ${c.uploaded_at ? ago(c.uploaded_at) : ''}`.trim()];
    if (c.count != null) parts.push(plural(c.count, 'cookie'));
    say(e.cookieStatus, parts.join(' · ') + (c.youtube === false ? ' · no YouTube cookies in it' : ''), c.youtube === false ? 'warn' : 'ok');
  } else {
    say(e.cookieStatus, 'No cookies file. Downloads run signed out.');
  }
  e.cookieDelete.hidden = !c.present;

  const s = info.settings;
  e.proxy.value = s.proxy || '';
  const locked = s.proxy_source === 'env';
  e.proxy.disabled = e.proxySave.disabled = locked;
  if (locked) say(e.proxyStatus, 'Set by LDLP_PROXY on the server; change it there.');

  const pot = info.pot;
  e.pot.textContent = pot.url
    ? `On: ${pot.url}${pot.plugin ? ` (plugin ${pot.plugin})` : ' — the plugin is missing from this install'}.`
    : 'Off. Mainly useful on a server whose address YouTube blocks; see the deploy notes (compose profile “pot”).';
}

function renderUpdateStatus() {
  const y = info.ytdlp;
  const target = y.latest[y.channel];
  if (y.pending === 'update' || y.pending === 'reset') {
    say(e.updStatus, info.auto_restart ? 'A change is waiting for the server to restart.' : 'Installed: restart the server to use it.', 'warn');
  } else if (y.checking) {
    say(e.updStatus, 'Checking for updates…');
  } else if (y.available) {
    say(e.updStatus, `Update available: ${target}`, 'ok');
  } else if (y.check_error && !target) {
    say(e.updStatus, `Couldn’t check for updates: ${y.check_error}`, 'warn');
  } else if (target) {
    say(e.updStatus, `Up to date (${y.channel} ${target})${y.checked_at ? `, checked ${ago(y.checked_at)}` : ''}.`);
  } else {
    say(e.updStatus, '');
  }
  e.update.disabled = false;
}

async function refresh() {
  try {
    info = await api.system();
  } catch (err) {
    say(e.updStatus, err.message, 'error');
    return null;
  }
  render();
  report(info);
  if (info.ytdlp.checking) setTimeout(() => dialog.open && !following && refresh(), 3000);
  if (!following && ['running', 'installed', 'restarting'].includes(info.updater.state)) follow(0, info.boot_id);
  return info;
}

// --- yt-dlp updates -----------------------------------------------------------------------------

const checkedChannel = () => e.channels.querySelector('input:checked')?.value || 'stable';

async function setChannel(channel) {
  try {
    await api.putSettings({ channel });
    await refresh();
  } catch (err) {
    say(e.updStatus, err.hint || err.message, 'error');
  }
}

async function runUpdater(start) {
  e.updLog.replaceChildren();
  e.updLog.hidden = false;
  e.update.disabled = e.reset.disabled = true;
  try {
    await start();
  } catch (err) {
    say(e.updStatus, `${err.message} ${err.hint || ''}`.trim(), 'error');
    e.update.disabled = e.reset.disabled = false;
    return;
  }
  follow(0, info.boot_id);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Poll the updater's log until it ends; after a restart, wait for the new server. */
async function follow(after, bootId) {
  if (following) return;
  following = true;
  if (after === 0) e.updLog.replaceChildren();
  e.updLog.hidden = false;
  e.update.disabled = e.reset.disabled = true;
  let run = null;
  try {
    for (;;) {
      try {
        run = await api.updateLog(after);
      } catch {
        run = { state: 'restarting', lines: [], next: after }; // the server is already gone
      }
      for (const line of run.lines) e.updLog.append(h('div', { class: line.startsWith('ERROR') ? 'error' : null }, line));
      e.updLog.scrollTop = e.updLog.scrollHeight;
      after = run.next;
      if (run.state === 'running') say(e.updStatus, run.action === 'reset' ? 'Resetting…' : 'Installing…');
      else if (run.state === 'installed') say(e.updStatus, info.auto_restart ? `Installed ${run.version || ''}. Restarting once no download is running…` : `Installed ${run.version || ''}. Restart the server to use it.`, 'ok');
      else if (run.state === 'restarting') {
        say(e.updStatus, 'Restarting the server…');
        await waitForRestart(bootId);
        return;
      } else break;
      if (run.state === 'installed' && !info.auto_restart) break;
      await sleep(700);
    }
    if (run.state === 'failed') say(e.updStatus, `${run.error?.message || 'The update failed.'} ${run.error?.hint || ''}`.trim(), 'error');
    else if (run.state === 'unchanged') say(e.updStatus, run.lines.at(-1) || 'Nothing to change.', 'ok');
    await refresh();
  } finally {
    following = false;
    e.update.disabled = e.reset.disabled = false;
  }
}

async function waitForRestart(bootId) {
  for (let i = 0; i < 120; i += 1) {
    await sleep(1000);
    let next;
    try {
      next = await api.system();
    } catch {
      continue; // still restarting
    }
    if (next.boot_id === bootId) continue;
    info = next;
    following = false;
    render();
    report(info);
    say(e.updStatus, `The server restarted. yt-dlp ${info.versions.ytdlp} (${info.versions.ytdlp_source === 'updated' ? 'updated in the app' : 'bundled'}) is in use.`, 'ok');
    e.updLog.append(h('div', {}, `Server restarted with yt-dlp ${info.versions.ytdlp}.`));
    return;
  }
  say(e.updStatus, 'The server hasn’t come back yet. Check Docker Desktop, then reload the page.', 'error');
}

// --- cookies ------------------------------------------------------------------------------------

async function uploadCookies() {
  const file = e.cookieFile.files[0];
  e.cookieFile.value = '';
  if (!file) return;
  say(e.cookieStatus, 'Uploading…');
  try {
    const c = await api.putCookies(file);
    await refresh();
    say(e.cookieStatus, `Saved ${plural(c.count, 'cookie')}${c.youtube ? '' : ' · no YouTube cookies in it, so YouTube won’t see them'}. Probes and downloads use it from now on.`, c.youtube ? 'ok' : 'warn');
  } catch (err) {
    say(e.cookieStatus, `${err.message} ${err.hint || ''}`.trim(), 'error');
  }
}

async function deleteCookies() {
  if (!confirm('Delete the cookies file from the server?')) return;
  try {
    await api.deleteCookies();
    await refresh();
    say(e.cookieStatus, 'Cookies file deleted.', 'ok');
    e.cookieFile.focus();
  } catch (err) {
    say(e.cookieStatus, err.message, 'error');
  }
}

// --- proxy --------------------------------------------------------------------------------------

async function saveProxy() {
  try {
    const s = await api.putSettings({ proxy: e.proxy.value.trim() || null });
    e.proxy.value = s.proxy || '';
    say(e.proxyStatus, s.proxy ? 'Proxy saved: probes and downloads use it from now on.' : 'No proxy: connecting directly.', 'ok');
    await refresh();
  } catch (err) {
    say(e.proxyStatus, `${err.message} ${err.hint || ''}`.trim(), 'error');
  }
}

async function testProxy() {
  const value = e.proxy.value.trim();
  if (!value) {
    say(e.proxyStatus, 'Enter a proxy address first.', 'warn');
    e.proxy.focus();
    return;
  }
  say(e.proxyStatus, 'Testing: reaching YouTube through the proxy…');
  e.proxyTest.disabled = true;
  try {
    const r = await api.proxyTest(value);
    if (r.ok) say(e.proxyStatus, `The proxy works: YouTube answered in ${r.ms} ms.`, 'ok');
    else say(e.proxyStatus, `The proxy doesn’t work: ${r.message}`, 'error');
  } catch (err) {
    say(e.proxyStatus, `${err.message} ${err.hint || ''}`.trim(), 'error');
  } finally {
    e.proxyTest.disabled = false;
  }
}

// --- opening ------------------------------------------------------------------------------------

const FOCUS = { cookies: () => e.cookieFile, proxy: () => e.proxy, ytdlp: () => e.update };

/** Open the dialog, optionally at a section ("ytdlp", "cookies", "proxy"). */
export async function open(sectionName, onInfo) {
  if (!dialog) build();
  if (onInfo) report = onInfo;
  if (!dialog.open) {
    say(e.proxyStatus, ''); // notes from the last visit are stale
    dialog.showModal();
  }
  const target = FOCUS[sectionName];
  if (target) {
    document.getElementById(`set-${sectionName}`).scrollIntoView({ block: 'start' });
    target().focus();
  } else {
    e.close.focus();
  }
  await refresh();
}
