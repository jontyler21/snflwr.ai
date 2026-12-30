/**
 * pausedNotice.js — tells a parent that the tutor is paused for all students.
 *
 * Whoever runs snflwr.ai pauses it on the admin dashboard (core/pause.py). The same for every
 * family, so it says nothing about a child.
 */

import { el } from '../core/dom.js';

export const PAUSED_TITLE = 'The tutor is paused for all students';

export function pausedText(account) {
  const who = account.role === 'admin'
    ? 'You can open it again on the Overview of the admin dashboard.'
    : 'The person who runs snflwr.ai for you opens it again.';
  return 'It answers no questions until then. Children see the help lines, their messages are still checked, and alerts still reach you. ' + who;
}

export function pausedNotice(account) {
  return el('div', { class: 'alert-card severity-low', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: PAUSED_TITLE }),
      el('div', { class: 'alert-detail', text: pausedText(account) }),
    ]),
  ]);
}
