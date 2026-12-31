// components/updateBanner.js — a newer version of snflwr.ai, and the daily check for it.
//
// The server looks once a day (core/release_notice.py). This page only shows what it found.

import { apiJson } from '../core/api.js';
import { clear, el, fmtTime } from '../core/dom.js';
import { toast } from './toast.js';

export function updateTitle(newer) {
  return (newer.security ? 'Security update: ' : '') + `snflwr.ai ${newer.version} is out.`;
}

export function updateText(newer) {
  const why = newer.security
    ? ` It fixes a security problem in ${newer.installed}, the version that runs here. Update as soon as you can.`
    : ` This computer runs ${newer.installed}.`;
  return why + ' Make a backup first.';
}

/** What the daily check does, and what GitHub learns from it. */
export const CHECK_TEXT =
  'Once a day, snflwr.ai reads the public list of its releases on GitHub. When a newer version is out, it shows a note here and emails ADMIN_EMAIL once. It sends nothing about you, your school or a child. GitHub sees the internet address of this computer, as every website does. Without the internet, nothing happens.';
export const LOCKED_TEXT = 'It is switched off in the settings file (UPDATE_CHECK_ENABLED=false).';

function link(href, text) {
  return el('a', { href, target: '_blank', rel: 'noopener noreferrer', text });
}

export function updateBanner() {
  const banner = el('div', {});
  apiJson('GET', '/api/admin/updates/notice')
    .then(({ newer }) => {
      if (!newer) return;
      banner.appendChild(
        el('div', {
          class: 'msg msg-row ' + (newer.security ? 'msg-warning' : 'msg-info'),
          role: newer.security ? 'alert' : 'status',
        }, [
          el('span', {}, [el('strong', { text: updateTitle(newer) }), updateText(newer)]),
          el('span', {}, [
            link(newer.notes_url, 'What is new'), ' · ', link(newer.guide_url, 'How to update'),
          ]),
        ])
      );
    })
    .catch(() => {}); // the Updates page says what is wrong
  return banner;
}

export function updateCheckCard() {
  const body = el('div', { class: 'card-body' });
  const card = el('div', { class: 'card', id: 'update-check-card' }, [
    el('div', { class: 'card-header' }, [el('h3', { text: 'Tell me when a new version is out' })]),
    body,
  ]);

  function show(state) {
    clear(body);
    const box = el('input', {
      type: 'checkbox', id: 'update-check', checked: state.on, disabled: !state.may_be_switched,
      'aria-describedby': 'update-check-text',
    });
    box.addEventListener('change', async () => {
      box.disabled = true;
      try {
        show(await apiJson('PUT', '/api/admin/updates/notice', { on: box.checked }));
        toast(box.checked ? 'snflwr.ai looks once a day' : 'snflwr.ai no longer looks for new versions', 'success');
        document.getElementById('update-check')?.focus();
      } catch (err) {
        box.checked = !box.checked;
        box.disabled = false;
        toast(err.message || 'That did not work', 'error');
      }
    });
    body.appendChild(
      el('div', { class: 'form-group checkbox-group' }, [
        box, el('label', { for: 'update-check', text: 'Look once a day' }),
      ])
    );
    const last = state.checked_at ? ` Last looked ${fmtTime(state.checked_at)}.` : '';
    body.appendChild(
      el('p', {
        class: 'cell-sub', id: 'update-check-text',
        text: CHECK_TEXT + (state.may_be_switched ? last : ' ' + LOCKED_TEXT),
      })
    );
  }

  apiJson('GET', '/api/admin/updates/notice')
    .then(show)
    .catch((err) => {
      body.appendChild(el('p', { text: 'Could not load this setting: ' + err.message }));
    });
  return card;
}
