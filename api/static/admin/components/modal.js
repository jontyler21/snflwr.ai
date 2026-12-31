// components/modal.js — Accessible dialog, confirm, and form field builders.

import { el, GRADES, normalizeGradeValue } from '../core/dom.js';
import { describeField, pointToField, trapTab } from '/dashboard/static/core/a11y.js';

let modalSeq = 0;

// With `dismissible: false` only the footer closes the dialog, for content that is
// lost when it closes. With `startAtTop` the focus starts at the title, for a dialog with
// something to read before its first field. `onClose` runs however the dialog closes.
export function openModal({
  title, wide = false, dismissible = true, startAtTop = false, onClose, buildBody, buildFooter,
}) {
  const previouslyFocused = document.activeElement;
  const titleId = 'admin-modal-title-' + (++modalSeq);

  const overlay = el('div', { class: 'modal-overlay' });
  const modal = el('div', {
    class: 'modal' + (wide ? ' modal-wide' : ''),
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': titleId,
  });

  const closeBtn = el('button', {
    class: 'btn-icon',
    type: 'button',
    'aria-label': 'Close dialog',
    text: '×',
  });
  const header = el('div', { class: 'modal-header' }, [
    el('h3', { id: titleId, tabindex: '-1', text: title }),
    dismissible && closeBtn,
  ]);
  modal.appendChild(header);

  function close() {
    document.removeEventListener('keydown', onKey);
    overlay.remove();
    if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
      previouslyFocused.focus();
    }
    if (onClose) onClose();
  }

  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      if (dismissible) close();
      return;
    }
    trapTab(e, modal);
  }

  if (typeof buildBody === 'function') {
    const bodyEl = buildBody({ close, modal });
    if (bodyEl) modal.appendChild(bodyEl);
  }
  if (typeof buildFooter === 'function') {
    const footerEl = buildFooter({ close, modal });
    if (footerEl) modal.appendChild(footerEl);
  }

  overlay.appendChild(modal);
  document.body.appendChild(overlay);

  closeBtn.addEventListener('click', close);
  overlay.addEventListener('click', (e) => { if (dismissible && e.target === overlay) close(); });
  document.addEventListener('keydown', onKey);

  const firstInput = modal.querySelector('input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not(.btn-icon)');
  if (startAtTop) modal.querySelector('h3').focus();
  else if (firstInput) firstInput.focus();
  else closeBtn.focus();

  return { overlay, modal, close };
}

export function confirmDialog({ title, message, confirmText = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    let answer = false;
    const { modal } = openModal({
      title,
      onClose: () => resolve(answer),
      buildBody: () => el('div', { class: 'modal-body' }, [
        el('p', { id: 'confirm-message', class: 'confirm-message', text: message }),
      ]),
      buildFooter: ({ close }) => {
        const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
        const okBtn = el('button', {
          class: 'btn ' + (danger ? 'btn-danger' : 'btn-primary'),
          type: 'button',
          text: confirmText,
        });
        cancelBtn.addEventListener('click', close);
        okBtn.addEventListener('click', () => {
          answer = true;
          close();
        });
        return el('div', { class: 'modal-footer' }, [cancelBtn, okBtn]);
      },
    });
    modal.setAttribute('role', 'alertdialog');
    modal.setAttribute('aria-describedby', 'confirm-message');
    // Default focus on Cancel for destructive confirms so accidental Enter is safe.
    if (danger) modal.querySelector('.modal-footer .btn-outline').focus();
  });
}

/** `hint` is shown under the field and read together with it. */
export function mkInput(labelText, type, id, value = '', { hint, ...attrs } = {}) {
  const input = el('input', { type, id, value, ...attrs });
  const note = hint && el('div', { class: 'hint', text: hint });
  if (note) describeField(input, note);
  return el('div', { class: 'form-group' }, [
    el('label', { for: id, text: labelText }),
    input,
    note,
  ]);
}

export function mkGradeSelect(labelText, id, selected = '') {
  const select = el('select', { id });
  const norm = normalizeGradeValue(selected);
  GRADES.forEach(({ v, l }) => {
    const opt = el('option', { value: v, text: l });
    if (v === norm) opt.selected = true;
    select.appendChild(opt);
  });
  return el('div', { class: 'form-group' }, [
    el('label', { for: id, text: labelText }),
    select,
  ]);
}

/** Shows what is wrong, and goes to the field it is about when there is one. */
export function showErr(container, message, input) {
  container.textContent = '';
  container.appendChild(el('div', { class: 'msg msg-error', role: 'alert', text: message }));
  if (input) {
    container.id ||= 'form-error';
    pointToField(input, container);
  }
}

export function paginationBar({ total, limit, offset, onPage }) {
  if (total <= limit) return null;
  const start = offset + 1;
  const end = Math.min(offset + limit, total);
  const prevBtn = el('button', {
    class: 'btn btn-sm btn-outline',
    type: 'button',
    text: '← Previous',
    disabled: offset <= 0,
  });
  const nextBtn = el('button', {
    class: 'btn btn-sm btn-outline',
    type: 'button',
    text: 'Next →',
    disabled: offset + limit >= total,
  });
  prevBtn.addEventListener('click', () => onPage(Math.max(0, offset - limit)));
  nextBtn.addEventListener('click', () => onPage(offset + limit));
  return el('div', { class: 'pagination-bar' }, [
    el('span', { class: 'cell-sub', text: `Showing ${start}–${end} of ${total}` }),
    el('div', { class: 'td-actions' }, [prevBtn, nextBtn]),
  ]);
}
