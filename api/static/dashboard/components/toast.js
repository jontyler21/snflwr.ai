// components/toast.js — transient, non-blocking notifications.
// Replaces native alert(): alert() blocks the page (and browser automation),
// and looks out of place in a styled SPA. Toasts go away by themselves, so a
// screen reader is told through the live regions of core/a11y.js, which stay.

import { announce, readingTime } from '../core/a11y.js';

export function showToast(message, type = 'error') {
  const text = String(message);
  const toast = document.createElement('div');
  toast.className = 'toast toast-' + type;
  toast.textContent = text;
  document.body.appendChild(toast);
  announce(text, { urgent: type === 'error' });

  // Animate in on the next frame so the transition runs.
  requestAnimationFrame(() => toast.classList.add('toast-show'));

  setTimeout(() => {
    toast.classList.remove('toast-show');
    setTimeout(() => toast.remove(), 300);
  }, readingTime(text));

  return toast;
}
