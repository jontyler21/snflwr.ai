/**
 * safetyCheckNotice.js — tells every parent that one of the safety checks is behind.
 *
 * The model that reads each message for signs of harm can be busy or down. Messages are
 * then kept and read later (safety/unchecked.py), and until then those that may be about
 * the child's own life are missing from the saved chats. The note is the same for every
 * family and says so: a parent must not take it for news about their own child.
 */

import { el } from '../core/dom.js';

export const SAFETY_CHECK_TEXT =
  'One of the safety checks is not answering right now, so alerts can come late. snflwr.ai keeps every message and checks it again by itself. Until then, some of the newest messages are missing under Activity. Every family that uses this snflwr.ai sees this note. It does not mean that a child reported something.';

/** True only when the server says so. An older or failed response is not "behind". */
export function safetyCheckBehind(account) {
  return !!account && account.safety_check_behind === true;
}

export function safetyCheckNotice() {
  return el('div', { class: 'alert-card severity-high', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: 'A safety check is running late' }),
      el('div', { class: 'alert-detail', text: SAFETY_CHECK_TEXT }),
      el('div', {
        class: 'alert-detail',
        text: 'If this note stays for hours, restart snflwr.ai on a home server. At a school, tell the person who runs snflwr.ai.',
      }),
    ]),
  ]);
}
