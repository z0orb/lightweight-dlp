// "More options" under the format list (docs/spec/03-ux.md, Phase 6) and the state of the
// "All yt-dlp options" dialog, which itself loads on first open (options.js).

const $ = (id) => document.getElementById(id);
const el = {
  opts: $('opts'),
  count: $('opts-count'),
  tags: $('o-tags'),
  trimRow: $('o-trim-row'),
  start: $('o-start'),
  end: $('o-end'),
  trimMsg: $('o-trim-msg'),
  sponsor: $('o-sponsor'),
  name: $('o-name'),
  tpl: $('o-tpl'),
  subsRow: $('o-subs-row'),
  subs: $('o-subs'),
  langs: $('o-langs'),
  split: $('o-split'),
  all: $('all-opts'),
  allCount: $('all-opts-count'),
};

// The SponsorBlock categories that aren't music (yt-dlp's names).
const SPONSOR = ['music_offtopic', 'sponsor', 'intro', 'outro', 'selfpromo'];
const TEMPLATES = {
  artist: '%(artist,uploader).60B - %(track,title,id).100B',
  channel: '%(channel,uploader).60B - %(title,id).100B',
};

let type = 'audio';
let tags = { audio: true, video: false };
let adv = { chips: [], raw: '', override: false, argv: [], check: null };
let changed = () => {};

/** "1:30", "1:02:03", "90" or "90.5" → seconds; "" → null; anything else → NaN. */
export function seconds(text) {
  const t = text.trim();
  if (!t) return null;
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(t)) return NaN;
  return t.split(':').reduce((sum, part) => sum * 60 + Number(part), 0);
}

function trim() {
  const start = seconds(el.start.value);
  const end = seconds(el.end.value);
  let msg = '';
  if (Number.isNaN(start) || Number.isNaN(end)) msg = 'Use minutes:seconds, like 1:30.';
  else if (start != null && end != null && end <= start) msg = 'The end must come after the start.';
  el.trimMsg.textContent = msg;
  el.trimMsg.className = `meta note${msg ? ' is-error' : ''}`;
  return { start, end, msg };
}

const subsOn = () => type === 'video' && el.subs.value !== '';

function langs() {
  return el.langs.value.split(/[\s,]+/).filter(Boolean).slice(0, 10);
}

function render() {
  el.tpl.hidden = el.name.value !== 'custom';
  el.subsRow.hidden = type !== 'video';
  el.langs.hidden = !subsOn();
  const t = trim();
  const n = [
    tags[type] !== (type === 'audio'),
    t.start != null || t.end != null,
    el.sponsor.checked,
    el.name.value !== '',
    subsOn(),
    el.split.checked,
    adv.argv.length > 0,
  ].filter(Boolean).length;
  el.count.textContent = n ? ` · ${n} on` : '';
  const flags = adv.argv.filter((a) => a.startsWith('-')).length;
  el.allCount.textContent = flags
    ? `${flags} option${flags === 1 ? '' : 's'} set${adv.check && !adv.check.ok ? ' — needs a fix' : ''}`
    : '';
  el.allCount.className = `meta${adv.check && !adv.check.ok ? ' is-error' : ''}`;
  changed();
}

/** Fill the controls from the saved preferences and wire them up. */
export function init(prefs, onChange) {
  const m = prefs.more || {};
  tags = { audio: m.tags_audio ?? true, video: m.tags_video ?? false };
  el.sponsor.checked = !!m.sponsor;
  el.name.value = ['artist', 'channel', 'custom'].includes(m.name) ? m.name : '';
  el.tpl.value = m.tpl || '';
  el.subs.value = ['embed', 'file'].includes(m.subs) ? m.subs : '';
  el.langs.value = m.langs || 'en';
  el.split.checked = !!m.split;
  adv = { chips: [], raw: '', override: false, argv: [], check: null, ...(prefs.adv || {}) };
  changed = onChange;
  el.tags.addEventListener('change', () => {
    tags[type] = el.tags.checked;
    render();
  });
  el.opts.addEventListener('input', render);
  el.opts.addEventListener('change', render);
  setType(type);
}

export function setType(next) {
  type = next;
  el.tags.checked = tags[type];
  render();
}

/** The More options part of a job's `options`; `{error, focus}` when something must be fixed. */
export function payload() {
  const t = trim();
  if (t.msg) {
    el.opts.open = true;
    return { error: t.msg, focus: Number.isNaN(t.start) ? el.start : el.end };
  }
  const options = { embed_meta: tags[type], embed_thumb: tags[type] };
  if (t.start != null || t.end != null) options.trim = { start: t.start, end: t.end };
  if (el.sponsor.checked) options.sponsorblock = SPONSOR;
  if (el.name.value === 'custom') {
    if (el.tpl.value.trim()) options.filename_tpl = el.tpl.value.trim();
  } else if (el.name.value) options.filename_tpl = TEMPLATES[el.name.value];
  if (subsOn()) {
    if (!langs().length) {
      el.opts.open = true;
      return { error: 'Name at least one subtitle language, like en.', focus: el.langs };
    }
    options.subtitles = { langs: langs(), mode: el.subs.value };
  }
  if (el.split.checked) options.split_chapters = true;
  if (adv.argv.length) {
    options.argv = adv.argv;
    if (adv.override) options.override_format = true;
  }
  return { options };
}

/** The extension the delivered file will have: "zip", the option's own, or null (unknown). */
export function ext(optionExt) {
  const c = adv.argv.length ? adv.check : null;
  if (el.split.checked || (subsOn() && el.subs.value === 'file') || c?.extra_files) return 'zip';
  if (c && adv.override && c.changes_format) return c.ext;
  return optionExt;
}

/** The name the save dialog suggests (the server names the file the same way). */
export function name(meta) {
  const title = meta.title || meta.id || 'download';
  if (el.name.value === 'channel' && meta.channel) return `${meta.channel} - ${title}`;
  if (el.name.value === 'artist') return `${meta.artist || meta.channel || ''} - ${meta.track || title}`.replace(/^ - /, '');
  return title;
}

/** How much of the file a trim keeps (for the size shown), 1 without a trim. */
export function sizeFactor(duration) {
  const t = trim();
  if (t.msg || !duration || (t.start == null && t.end == null)) return 1;
  const end = Math.min(t.end ?? duration, duration);
  return Math.max(0, end - (t.start ?? 0)) / duration;
}

/** What to remember (saved when a download starts; a trim belongs to one video and isn't). */
export const prefs = () => ({
  more: {
    tags_audio: tags.audio,
    tags_video: tags.video,
    sponsor: el.sponsor.checked,
    name: el.name.value,
    tpl: el.tpl.value,
    subs: el.subs.value,
    langs: el.langs.value,
    split: el.split.checked,
  },
  adv,
});

/** Forget the trim (a new video); a playlist has no trim (each item is a different video). */
export function clearTrim(playlist = false) {
  el.start.value = el.end.value = '';
  el.trimRow.hidden = playlist;
  render();
}

export const advanced = () => adv;

/** The dialog's result: chips, raw text, override, the argv and the server's check of it. */
export function setAdvanced(next) {
  adv = next;
  render();
}

export const allButton = el.all;
