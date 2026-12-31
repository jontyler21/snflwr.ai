// components/toast.js — Accessible toast notifications for Admin Dashboard.

import { el } from '../core/dom.js';
import { announce, readingTime } from '/dashboard/static/core/a11y.js';

let container = null;

function ensureContainer() {
  if (container && document.body.contains(container)) return container;
  container = el('div', { class: 'toast-container' });
  document.body.appendChild(container);
  return container;
}

export function toast(message, kind = 'success') {
  const normalized = kind === true || kind === 'error' ? 'error' : 'success';
  const text = String(message || '');
  const node = el('div', { class: 'toast toast-' + normalized, text });
  ensureContainer().appendChild(node);
  announce(text, { urgent: normalized === 'error' });
  setTimeout(() => node.remove(), readingTime(text));
}

// Children were deleted, and maybe not yet the chat page's own copy of their chats.
export function toastDeleted(response, message) {
  if (response && response.chats_removed === false) {
    toast(message + '. The chat page still has the chats; see Dashboard.', 'error');
  } else {
    toast(message, 'success');
  }
}
