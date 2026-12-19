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
