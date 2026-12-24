/**
 * safetyContactNotice.js — tells a parent that nobody outside the family is named.
 *
 * A report about somebody in the family or at home is held back from the parent
 * account. Without that person, no adult hears of it. The words are the same for
 * every family and say nothing about whether a report was made.
 */

import { el } from '../core/dom.js';

export const NO_CONTACT_TEXT =
  'If a child says that someone in the family or at home is hurting them, snflwr.ai does not tell the parent account, because that could put the child at risk. Nobody else is named, so no adult would be told. This note is about your setup and does not mean that a child reported something.';

/** True only when the server says so, and only where an email could be sent. */
export function safetyContactMissing(account) {
  return !!account && account.email_ready === true && account.safety_contact_ready === false;
}

export function safetyContactNotice() {
  return el('div', { class: 'alert-card severity-medium', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: 'Name an adult outside the family' }),
      el('div', { class: 'alert-detail', text: NO_CONTACT_TEXT }),
      el('div', {
        class: 'alert-detail',
        text: 'To name someone, such as a school counselor, run ./deploy.sh --setup-safety-contact on a home server, or ask whoever runs snflwr.ai to set SAFETY_CONTACT_EMAIL.',
      }),
    ]),
  ]);
}
