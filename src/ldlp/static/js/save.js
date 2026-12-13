// Saving the finished file (ADR-0007): the File System Access path and the download fallback.

import { readError } from './api.js';

const TYPES = {
  opus: 'audio/ogg',
  ogg: 'audio/ogg',
  m4a: 'audio/mp4',
  mp3: 'audio/mpeg',
  flac: 'audio/flac',
  wav: 'audio/wav',
  aac: 'audio/aac',
  mp4: 'video/mp4',
  mkv: 'video/x-matroska',
  webm: 'video/webm',
  zip: 'application/zip',
};

/** Is the save dialog available up front (Chromium on a secure origin)? */
export const canPick = () => typeof window.showSaveFilePicker === 'function' && window.isSecureContext;

/** A file or folder name that is valid on Windows, from a title. */
export function baseName(title) {
  let base = String(title || '')
    .replace(/[\u0000-\u001f\u007f]/g, '')
    .replace(/[<>:"/\\|?*]/g, '_')
    .replace(/\s+/g, ' ')
    .trim();
  if (base.length > 120) base = base.slice(0, 120).trim();
  return base.replace(/[. ]+$/, '') || 'download';
}

/** A file name that is valid on Windows, from the title and the option's extension. */
export const fileName = (title, ext) => `${baseName(title)}.${ext}`;

/**
 * Open the save dialog. Must be called synchronously from the click handler (it needs the
 * click's user activation). Resolves to {handle}, {cancelled: true}, or {fallback: reason}.
 */
export async function pick(name, ext) {
  const mime = TYPES[ext] || 'application/octet-stream';
  try {
    const handle = await window.showSaveFilePicker({
      suggestedName: name,
      types: [{ description: `${ext.toUpperCase()} file`, accept: { [mime]: [`.${ext}`] } }],
    });
    return { handle };
  } catch (err) {
    if (err.name === 'AbortError') return { cancelled: true };
    return { fallback: `${err.name}: ${err.message}` };
  }
}

/** Is the folder picker available (Chromium on a secure origin)? For playlists (Phase 7). */
export const canPickDir = () => typeof window.showDirectoryPicker === 'function' && window.isSecureContext;

/** Open the folder picker; like pick(), from the click handler. */
export async function pickDir() {
  try {
    return { handle: await window.showDirectoryPicker({ id: 'ldlp-playlist', mode: 'readwrite', startIn: 'downloads' }) };
  } catch (err) {
    if (err.name === 'AbortError') return { cancelled: true };
    return { fallback: `${err.name}: ${err.message}` };
  }
}

/** Stream the file into the chosen handle; `onBytes(written, total)` reports progress. */
export async function writeTo(handle, url, onBytes, signal) {
  const res = await fetch(url, { cache: 'no-store', signal });
  if (!res.ok || !res.body) throw await readError(res);
  const total = Number(res.headers.get('Content-Length')) || null;
  const writable = await handle.createWritable();
  let written = 0;
  const counter = new TransformStream({
    transform(chunk, controller) {
      written += chunk.byteLength;
      onBytes(written, total);
      controller.enqueue(chunk);
    },
  });
  await res.body.pipeThrough(counter).pipeTo(writable, { signal });
  return written;
}

/** Remove the empty file the save dialog created, after a cancel or an error. */
export async function discard(handle) {
  try {
    if (handle?.remove && (await handle.getFile()).size === 0) await handle.remove();
  } catch {
    // not supported, or the file is in use: leave it
  }
}

/** The fallback: let the browser download the file (its own save dialog appears). */
export function download(url) {
  const a = document.createElement('a');
  a.href = url;
  a.download = '';
  a.hidden = true;
  document.body.append(a);
  a.click();
  a.remove();
}
