/**
 * safetyContactNotice.js — tells a parent that no adult outside the family would be told.
 *
 * A report about a parent, a grandparent or another adult at home is held back from
 * the parent account. Without that person, no adult hears of it. The words are the same for
 * every family and say nothing about whether a report was made.
 */

import { el } from '../core/dom.js';
import { setupCommand } from '../core/setupCommand.js';

export const NO_CONTACT_TEXT =
  'If a child says that a parent, grandparent or another adult at home is hurting them, snflwr.ai does not tell the parent account, because that could put the child at risk. The same happens to about half of the reports about other people, such as a coach or an uncle, because it is often unclear who did it. Nobody else is named, so no adult would be told about any of these. This note is about your setup and does not mean that a child reported something.';
export const HAS_ACCOUNT_TEXT =
  'If a child says that a parent, grandparent or another adult at home is hurting them, snflwr.ai does not tell any parent account, because that could put the child at risk. The same happens to about half of the reports about other people, such as a coach or an uncle, because it is often unclear who did it. The adult who was named has an account here, so they would not be told either. This note is about your setup and does not mean that a child reported something.';
export const UNCONFIRMED_TEXT =
  'The adult outside the family who was named has not confirmed their email address yet, so nobody knows whether they would get an email from snflwr.ai. That person hears about it when a child says that a parent, grandparent or another adult at home is hurting them, because snflwr.ai does not tell any parent account then. This note is about your setup and does not mean that a child reported something.';

/** True only when the server says so, and only where an email could be sent. */
export function safetyContactMissing(account) {
  return !!account && account.email_ready === true && account.safety_contact_ready === false;
}

export function safetyContactText(account) {
  if (account.safety_contact_unconfirmed === true) return UNCONFIRMED_TEXT;
  return account.safety_contact_has_account === true ? HAS_ACCOUNT_TEXT : NO_CONTACT_TEXT;
}

export function safetyContactTitle(account) {
  return account.safety_contact_unconfirmed === true
    ? 'Confirm the adult outside the family'
    : 'Name an adult outside the family';
}

export function safetyContactWhatToDo(account) {
  return account.safety_contact_unconfirmed === true
    ? `snflwr.ai emailed them a code. Ask them for it. Whoever runs snflwr.ai types it on the admin page, or with ${setupCommand(account)} --confirm-safety-contact on a home server.`
    : `To name someone who has no account here, such as a school counselor, run ${setupCommand(account)} --setup-safety-contact on a home server, or ask whoever runs snflwr.ai to set SAFETY_CONTACT_EMAIL.`;
}

export function safetyContactNotice(account) {
  return el('div', { class: 'alert-card severity-medium', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: safetyContactTitle(account) }),
      el('div', { class: 'alert-detail', text: safetyContactText(account) }),
      el('div', { class: 'alert-detail', text: safetyContactWhatToDo(account) }),
    ]),
  ]);
}
