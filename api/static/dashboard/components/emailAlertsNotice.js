/**
 * emailAlertsNotice.js — tells a parent that no alert will reach their inbox.
 *
 * With email off, an incident is recorded and nobody is told. A parent who does
 * not know that reads silence as "nothing happened". Nor can the adult outside the home
 * be told, who is reached by email only, and setup asks for that adult after email.
 *
 * The same goes while the mail server can't be used. The server tries it regularly,
 * whether or not there is an alert (utils/email_health.py).
 */

import { el } from '../core/dom.js';
import { setupCommand } from '../core/setupCommand.js';

export const EMAIL_OFF_TEXT =
  'snflwr.ai cannot email you if something your child writes needs your attention. Check this dashboard often until email is set up. If a child says that a parent, grandparent or another adult at home is hurting them, snflwr.ai does not tell the parent account, and without email no other adult can be told either. This note is about your setup and does not mean that a child reported something.';

/** True only when the server says so. An older or failed response is not "off". */
export function emailAlertsOff(account) {
  return !!account && account.email_ready === false;
}

const REASONS = {
  certificate: "The email server's security certificate could not be verified, so snflwr.ai does not send anything through it.",
  sign_in: 'The email server did not accept the user name and password.',
  connection: 'snflwr.ai could not connect to the email server.',
};

export const EMAIL_FAILING_TEXT =
  'Until this is fixed, no alert reaches you by email, and no other adult is told by email either. Check this dashboard often. This note is about the email server and does not mean that a child reported something.';

/** Why emails can't go out right now, or '' when nothing is known to be wrong. */
export function emailFailingReason(account) {
  if (!account || !account.email_problem || account.email_ready === false) return '';
  return REASONS[account.email_problem] || REASONS.connection;
}

function notice(title, details) {
  return el('div', { class: 'alert-card severity-high', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: title }),
      ...details.map((text) => el('div', { class: 'alert-detail', text })),
    ]),
  ]);
}

export function emailAlertsNotice(account) {
  return notice('Email alerts are off', [
    EMAIL_OFF_TEXT,
    `To turn them on for a home server, run ${setupCommand(account)} --setup-email on the computer that runs snflwr.ai. It then asks for an adult outside the family.`,
  ]);
}

export function emailFailingNotice(account) {
  return notice('Email alerts are not going out', [
    emailFailingReason(account) + ' ' + EMAIL_FAILING_TEXT,
    `On a home server, run ${setupCommand(account)} --setup-email on the computer that runs snflwr.ai to check the settings. At a school, tell the person who runs snflwr.ai. This note goes away within 20 minutes after email works again.`,
  ]);
}
