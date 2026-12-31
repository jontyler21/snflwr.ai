// components/supportReport.js — a report for support that the administrator reads first.
//
// snflwr.ai sends it nowhere (core/support_report.py). What is copied or saved is what
// stands in the box, with their changes.

import { apiJson } from '../core/api.js';
import { clear, el, loadingEl } from '../core/dom.js';
import { openModal } from './modal.js';
import { toast } from './toast.js';

export const EXPLANATION =
  'snflwr.ai sends this nowhere. Read it, write what happened, change or delete anything you like, and then send it yourself. It has no names, addresses or passwords, and nothing a child wrote.';

// Safari on an iPhone reads the file only after it has asked whether to download it.
const KEEP_FILE_MS = 60_000;

function save(text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  const link = el('a', { href: url, download: 'snflwr-support-report.txt' });
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), KEEP_FILE_MS);
}

async function copy(box) {
  try {
    await navigator.clipboard.writeText(box.value);
    toast('The report is copied', 'success');
  } catch {
    // Browsers have no clipboard on a page without https.
    box.focus();
    box.select();
    toast('Press Ctrl+C or Cmd+C to copy it');
  }
}

export function openSupportReport() {
  const box = el('textarea', {
    id: 'support-report-text', class: 'report-text', rows: '18', spellcheck: 'false', disabled: true,
    'aria-describedby': 'support-report-explained',
  });
  const state = el('div', {}, [loadingEl('Making the report…')]);
  const copyBtn = el('button', { class: 'btn btn-primary', type: 'button', text: 'Copy', disabled: true });
  const saveBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Save as a file', disabled: true });
  copyBtn.addEventListener('click', () => copy(box));
  saveBtn.addEventListener('click', () => save(box.value));

  openModal({
    title: 'Support report',
    wide: true,
    dismissible: false, // what they wrote in the box would be lost
    buildBody: () => el('div', { class: 'modal-body' }, [
      el('p', { id: 'support-report-explained', text: EXPLANATION }),
      state,
      el('div', { class: 'form-group' }, [
        el('label', { for: 'support-report-text', text: 'The report' }), box,
      ]),
    ]),
    buildFooter: ({ close }) => {
      const closeBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Close' });
      closeBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [closeBtn, saveBtn, copyBtn]);
    },
  });

  apiJson('GET', '/api/admin/support-report')
    .then(({ text }) => {
      clear(state);
      box.value = text;
      [box, copyBtn, saveBtn].forEach((part) => { part.disabled = false; });
      box.focus();
      box.setSelectionRange(0, 0);
      box.scrollTop = 0;
    })
    .catch((err) => {
      clear(state);
      state.appendChild(
        el('div', { class: 'msg msg-error', role: 'alert', text: 'Could not make the report: ' + err.message })
      );
    });
}
