// UI state machine (docs/spec/03-ux.md → Screen states) and preferences.

const NEXT = {
  idle: ['probing'],
  probing: ['probing', 'ready', 'error', 'idle'],
  ready: ['probing', 'saving', 'working', 'idle'],
  saving: ['ready', 'working', 'error'],
  working: ['transferring', 'done', 'error', 'ready'],
  transferring: ['done', 'error', 'ready'],
  done: ['probing', 'idle'],
  error: ['probing', 'saving', 'working', 'ready', 'idle'],
};

let current = 'idle';
const listeners = [];

export const state = () => current;

/** Is a download running (the page must not start another one or re-probe)? */
export const isBusy = () => current === 'saving' || current === 'working' || current === 'transferring';

/** Move to `next`; refused (and logged) when the machine doesn't allow it. */
export function go(next) {
  if (!NEXT[current].includes(next)) {
    console.warn(`state: ${current} → ${next} refused`);
    return false;
  }
  const previous = current;
  current = next;
  for (const fn of listeners) fn(next, previous);
  return true;
}

export const onChange = (fn) => listeners.push(fn);

// --- preferences (localStorage) ----------------------------------------------------------------

const KEY = 'ldlp:prefs';
const DEFAULTS = { type: 'audio', audio: 'best', container: 'mp4' };

export function loadPrefs() {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') };
  } catch {
    return { ...DEFAULTS };
  }
}

export function savePrefs(patch) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...loadPrefs(), ...patch }));
  } catch {
    // storage disabled: preferences just aren't remembered
  }
}

/** The kind of an audio option, as remembered: "best", "orig:m4a" or "mp3:320". */
export function audioKind(option) {
  if (option.best) return 'best';
  const [, family, rest] = option.id.split(':');
  return family === 'orig' ? `orig:${option.ext}` : `${family}:${rest}`;
}
