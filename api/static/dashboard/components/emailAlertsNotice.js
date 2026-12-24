/**
 * emailAlertsNotice.js — tells a parent that no alert will reach their inbox.
 *
 * With email off, an incident is recorded and nobody is told. A parent who does
 * not know that reads silence as "nothing happened". Nor can the adult outside the home
 * be told, who is reached by email only, and setup asks for that adult after email.
 */

import { el } from '../core/dom.js';

export const EMAIL_OFF_TEXT =
  'snflwr.ai cannot email you if something your child writes needs your attention. Check this dashboard often until email is set up. If a child says that a parent, grandparent or another adult at home is hurting them, snflwr.ai does not tell the parent account, and without email no other adult can be told either. This note is about your setup and does not mean that a child reported something.';

/** True only when the server says so. An older or failed response is not "off". */
export function emailAlertsOff(account) {
  return !!account && account.email_ready === false;
}

export function emailAlertsNotice() {
  return el('div', { class: 'alert-card severity-high', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: 'Email alerts are off' }),
      el('div', { class: 'alert-detail', text: EMAIL_OFF_TEXT }),
      el('div', {
        class: 'alert-detail',
        text: 'To turn them on for a home server, run ./deploy.sh --setup-email on the computer that runs snflwr.ai. It then asks for an adult outside the family.',
      }),
    ]),
  ]);
}
