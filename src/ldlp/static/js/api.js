// Fetch wrappers for the JSON API (docs/spec/02-api.md) and the job event stream.

export class ApiError extends Error {
  constructor({ code = 'internal', message = 'Something went wrong.', hint = '', detail = '' } = {}, status = 0) {
    super(message);
    Object.assign(this, { code, hint, detail, status });
  }
}

const OFFLINE = {
  code: 'offline',
  message: "Couldn't reach lightweight-dlp.",
  hint: 'Check that the server is running, then try again.',
};

/** Turn a failed response into an ApiError (the API's error shape, or a generic one). */
export async function readError(res) {
  let body = null;
  try {
    body = await res.json();
  } catch {
    // not JSON
  }
  return new ApiError(
    body?.error ?? {
      code: 'internal',
      message: 'Something went wrong on the server.',
      hint: 'Open Details and copy the log.',
      detail: `HTTP ${res.status}`,
    },
    res.status,
  );
}

async function call(method, path, body, signal, raw) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: raw ?? (body ? JSON.stringify(body) : undefined),
      cache: 'no-store',
      signal,
    });
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new ApiError({ ...OFFLINE, detail: String(err) });
  }
  if (!res.ok) throw await readError(res);
  return res.status === 204 ? null : res.json();
}

/** Probe a link; `playlist` lists the playlist a video link belongs to (Phase 7). */
export const probe = (url, lang, signal, playlist) =>
  call('POST', '/api/probe', { url, ...(lang ? { lang } : {}), ...(playlist ? { playlist } : {}) }, signal);
export const createJob = (body) => call('POST', '/api/jobs', body);
export const getJob = (id) => call('GET', `/api/jobs/${id}`);
/** Cancel or discard a job; errors don't matter (the job may be gone already). */
export const deleteJob = (id) => call('DELETE', `/api/jobs/${id}`).catch(() => null);

// --- system (Settings dialog, Phase 5) -----------------------------------------------------------

export const system = () => call('GET', '/api/system');
export const putSettings = (patch) => call('PUT', '/api/system/settings', patch);
export const putCookies = (file) => call('PUT', '/api/system/cookies', null, undefined, file);
export const deleteCookies = () => call('DELETE', '/api/system/cookies');
export const startUpdate = (channel) => call('POST', '/api/system/ytdlp/update', { channel });
export const resetYtdlp = () => call('POST', '/api/system/ytdlp/reset', {});
export const updateLog = (after) => call('GET', `/api/system/ytdlp/update?after=${after}`);
export const proxyTest = (proxy) => call('POST', '/api/system/proxy-test', { proxy });

const EVENTS = ['state', 'stage', 'progress', 'log', 'item', 'ready', 'delivered', 'error', 'cancelled'];
const END_STATES = ['delivered', 'error', 'cancelled', 'expired'];

/**
 * Follow a job's events. `handle(type, data)` gets every event once, in order. The browser
 * reconnects by itself after a dropped connection (with Last-Event-ID); when the stream closes for
 * good without a final event (server restart, 404), a snapshot decides: `handle('snapshot', job)`
 * for a job that still exists (the stream is reopened while it is active), `handle('lost', error)`
 * otherwise.
 */
export function follow(job, handle) {
  let source = null;
  let lastId = 0;
  let closed = false;
  let timer = 0;
  let attempts = 0;

  const open = () => {
    source = new EventSource(job.events_url);
    for (const type of EVENTS) {
      source.addEventListener(type, (e) => {
        if (closed || !(e instanceof MessageEvent)) return; // a connection error, not a server event
        const id = Number(e.lastEventId) || 0;
        if (id && id <= lastId) return; // replayed after reopening
        if (id) lastId = id;
        attempts = 0;
        let data = {};
        try {
          data = JSON.parse(e.data);
        } catch {
          // keep {}
        }
        handle(type, data);
      });
    }
    source.onerror = (e) => {
      if (closed || e instanceof MessageEvent || source.readyState !== EventSource.CLOSED) return;
      recover();
    };
  };

  const recover = async () => {
    source?.close();
    try {
      const snapshot = await getJob(job.job_id);
      if (closed) return;
      handle('snapshot', snapshot);
      if (!closed && !END_STATES.includes(snapshot.state)) {
        timer = setTimeout(open, 1000);
      }
    } catch (err) {
      if (closed) return;
      if (err.code === 'offline' && attempts++ < 10) timer = setTimeout(recover, 2000);
      else handle('lost', err);
    }
  };

  open();
  return {
    close() {
      closed = true;
      clearTimeout(timer);
      source?.close();
    },
  };
}
