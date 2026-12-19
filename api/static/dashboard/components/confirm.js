// components/confirm.js — accessible non-blocking confirmation dialog.
// Removes the global Enter-to-confirm footgun (so Enter activates whichever
// button actually has focus), focuses Cancel by default on danger dialogs,
// traps Tab focus inside the modal, and restores focus to the trigger on close.

import { el } from '../core/dom.js';

let dialogSeq = 0;

export function confirmDialog({
  title = 'Are you sure?',
  message = '',
  confirmText = 'Confirm',
  cancelText = 'Cancel',
  danger = false,
} = {}) {
  return new Promise((resolve) => {
    const previousFocus = document.activeElement;
    dialogSeq += 1;
    const titleId = 'confirm-title-' + dialogSeq;
    const descId = 'confirm-desc-' + dialogSeq;

    const overlay = el('div', { class: 'modal-overlay' });
    const modal = el('div', {
      class: 'modal modal-sm',
      role: 'alertdialog',
      'aria-modal': 'true',
      'aria-labelledby': titleId,
      'aria-describedby': descId,
    });

    const header = el('div', { class: 'modal-header' }, [
      el('h3', { id: titleId, text: title }),
    ]);
    const body = el('div', { class: 'modal-body' }, [
      el('p', { id: descId, text: message }),
    ]);

    const footer = el('div', { class: 'modal-footer' });
    const cancelBtn = el('button', {
      class: 'btn btn-outline',
      type: 'button',
      text: cancelText,
    });
    const confirmBtn = el('button', {
      class: 'btn ' + (danger ? 'btn-danger' : 'btn-primary'),
      type: 'button',
      text: confirmText,
    });
    footer.appendChild(cancelBtn);
    footer.appendChild(confirmBtn);

    modal.appendChild(header);
    modal.appendChild(body);
    modal.appendChild(footer);
    overlay.appendChild(modal);
    document.body.appendChild(overlay);

    const focusables = [cancelBtn, confirmBtn];

    function cleanup(result) {
      overlay.remove();
      document.removeEventListener('keydown', onKey);
      if (previousFocus && typeof previousFocus.focus === 'function') {
        previousFocus.focus();
      }
      resolve(result);
    }

    function onKey(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        cleanup(false);
        return;
      }
      if (e.key === 'Tab') {
        const idx = focusables.indexOf(document.activeElement);
        e.preventDefault();
        const nextIdx = e.shiftKey
          ? (idx <= 0 ? focusables.length - 1 : idx - 1)
          : (idx + 1) % focusables.length;
        focusables[nextIdx].focus();
      }
    }

    cancelBtn.addEventListener('click', () => cleanup(false));
    confirmBtn.addEventListener('click', () => cleanup(true));
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) cleanup(false);
    });
    document.addEventListener('keydown', onKey);

    // Focus Cancel on destructive dialogs so accidental Enter never deletes data.
    (danger ? cancelBtn : confirmBtn).focus();
  });
}
