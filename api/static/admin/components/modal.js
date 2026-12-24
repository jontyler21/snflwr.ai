// components/modal.js — Accessible dialog, confirm, and form field builders.

import { el, GRADES, normalizeGradeValue } from '../core/dom.js';

let modalSeq = 0;

// With `dismissible: false` only the footer closes the dialog, for content that is
// lost when it closes.
export function openModal({ title, wide = false, dismissible = true, buildBody, buildFooter }) {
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
    el('h3', { id: titleId, text: title }),
    dismissible && closeBtn,
  ]);
  modal.appendChild(header);

  function close() {
    document.removeEventListener('keydown', onKey);
    overlay.remove();
    if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
      previouslyFocused.focus();
    }
  }

  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      if (dismissible) close();
      return;
    }
    if (e.key === 'Tab') {
      const focusables = Array.from(
        modal.querySelectorAll(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
      );
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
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
  if (firstInput) firstInput.focus();
  else closeBtn.focus();

  return { overlay, modal, close };
}

export function confirmDialog({ title, message, confirmText = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val, close) => {
      if (settled) return;
      settled = true;
      close();
      resolve(val);
    };
    const { modal, close } = openModal({
      title,
      buildBody: () => el('div', { class: 'modal-body' }, [
        el('p', { class: 'confirm-message', text: message }),
      ]),
      buildFooter: ({ close: doClose }) => {
        const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
        const okBtn = el('button', {
          class: 'btn ' + (danger ? 'btn-danger' : 'btn-primary'),
          type: 'button',
          text: confirmText,
        });
        cancelBtn.addEventListener('click', () => finish(false, doClose));
        okBtn.addEventListener('click', () => finish(true, doClose));
        return el('div', { class: 'modal-footer' }, [cancelBtn, okBtn]);
      },
    });
    // Default focus on Cancel for destructive confirms so accidental Enter is safe.
    if (danger) {
      const cancelBtn = modal.querySelector('.modal-footer .btn-outline');
      if (cancelBtn) cancelBtn.focus();
    }
    const origClose = close;
    modal.closest('.modal-overlay').addEventListener('click', (e) => {
      if (e.target === modal.closest('.modal-overlay')) finish(false, origClose);
    });
  });
}

export function mkInput(labelText, type, id, value = '', attrs = {}) {
  const input = el('input', { type, id, value, ...attrs });
  return el('div', { class: 'form-group' }, [
    el('label', { for: id, text: labelText }),
    input,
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

export function showErr(container, message) {
  container.textContent = '';
  container.appendChild(el('div', { class: 'msg msg-error', role: 'alert', text: message }));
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
