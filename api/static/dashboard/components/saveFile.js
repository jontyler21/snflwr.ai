/**
 * saveFile.js — Give the parent a file to keep.
 */

// Safari on an iPhone first asks whether to download, and reads the file only after the
// answer. If the file is gone by then the download fails, so it is kept for a while.
const KEEP_FILE_MS = 60_000;

/**
 * @param {Blob} blob
 * @param {string} filename
 */
export function saveFile(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), KEEP_FILE_MS);
}
