// components/pauseCard.js — pause the tutor for all students, and open it again.
//
// Only the tutor stops: messages are still checked and alerts still go out (core/pause.py).

import { apiJson } from '../core/api.js';
import { clear, el, fmtTime } from '../core/dom.js';
import { confirmDialog } from './modal.js';
import { toast } from './toast.js';

export const WHAT_A_PAUSE_DOES =
  'No student gets answers from the tutor until you open it again. They read that it is paused for everybody, with the help lines. Each message is still checked, and alerts still go out.';

export function pauseText(since) {
  return since
    ? `The tutor is paused for all students since ${fmtTime(since)}. Messages are still checked, and alerts still go out.`
    : 'If something looks wrong, you can pause the tutor for everybody at once.';
}

export function pauseCard() {
  const card = el('div', { id: 'pause-card' });

  function show({ since }, { focus = false } = {}) {
    clear(card);
    const btn = el('button', {
      class: 'btn btn-sm ' + (since ? 'btn-primary' : 'btn-danger'), type: 'button',
      text: since ? 'Open the tutor again' : 'Pause for all students',
    });
    btn.addEventListener('click', () => change(btn, !since));
    card.appendChild(
      el('div', {
        class: 'msg msg-row ' + (since ? 'msg-warning' : 'msg-info'), role: since ? 'alert' : 'status',
      }, [el('span', { text: pauseText(since) }), btn])
    );
    if (focus) btn.focus();
  }

  async function change(btn, paused) {
    if (paused) {
      const sure = await confirmDialog({
        title: 'Pause the tutor for all students?',
        message: WHAT_A_PAUSE_DOES,
        confirmText: 'Pause for all students',
        danger: true,
      });
      if (!sure) return;
    }
    btn.disabled = true;
    try {
      show(await apiJson('PUT', '/api/admin/pause', { paused }), { focus: true });
      toast(paused ? 'The tutor is paused' : 'The tutor is open again', 'success');
    } catch (err) {
      btn.disabled = false;
      toast(err.message || 'That did not work', 'error');
    }
  }

  async function load() {
    try {
      show(await apiJson('GET', '/api/admin/pause'));
    } catch (err) {
      clear(card);
      const again = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Check again' });
      again.addEventListener('click', load);
      card.appendChild(
        el('div', { class: 'msg msg-warning msg-row', role: 'alert' }, [
          el('span', { text: 'Could not check whether the tutor is paused: ' + err.message }), again,
        ])
      );
    }
  }

  load();
  return card;
}
