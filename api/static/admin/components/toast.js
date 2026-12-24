// components/toast.js — Accessible toast notifications for Admin Dashboard.

import { el } from '../core/dom.js';

let container = null;

function ensureContainer() {
  if (container && document.body.contains(container)) return container;
  container = el('div', { class: 'toast-container', role: 'status', 'aria-live': 'polite' });
  document.body.appendChild(container);
  return container;
}

export function toast(message, kind = 'success') {
  const normalized = kind === true || kind === 'error' ? 'error' : 'success';
  const node = el('div', {
    class: 'toast toast-' + normalized,
    text: String(message || ''),
  });
  ensureContainer().appendChild(node);
  setTimeout(() => node.remove(), 4000);
}

// Children were deleted, and maybe not yet the chat page's own copy of their chats.
export function toastDeleted(response, message) {
  if (response && response.chats_removed === false) {
    toast(message + '. The chat page still has the chats; see Dashboard.', 'error');
  } else {
    toast(message, 'success');
  }
}
