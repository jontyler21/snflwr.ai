// components/modal.js

import { trapTab } from '../core/a11y.js';

const openModals = new Set();

/**
 * Close what belongs to the page being left. A card that cannot be shown again
 * stays until the parent closes it, unless `all` is set (signing out).
 */
export function closeModals({ all = false } = {}) {
  for (const modal of [...openModals]) {
    if (all || !modal.keepOnOutsideClick) modal.dismiss();
  }
}

/**
 * Keyboard and focus handling for a modal. Returns its close function.
 * `keepOnOutsideClick` is for a modal whose content cannot be shown again.
 */
export function attachModalA11y(overlay, modal, onClose, { keepOnOutsideClick = false } = {}) {
  const previouslyFocused = document.activeElement;
  // Without onClose or focus: the page they refer to is gone.
  function dismiss() {
    openModals.delete(entry);
    document.removeEventListener('keydown', onKey);
    overlay.remove();
  }
  const entry = { keepOnOutsideClick, dismiss };
  function close() {
    dismiss();
    if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
      previouslyFocused.focus();
    }
    if (typeof onClose === 'function') onClose();
  }
  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
      return;
    }
    trapTab(e, modal);
  }
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay && !keepOnOutsideClick) close();
  });
  document.addEventListener('keydown', onKey);
  openModals.add(entry);
  return close;
}
