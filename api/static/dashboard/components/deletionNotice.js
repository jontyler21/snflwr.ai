// components/deletionNotice.js
//
// Tells a parent what the scheduled cleanup will delete soon, and what keeps it.
// The server decides what is due and when (core/retention.py); nothing is worked
// out from dates here.

import { el } from '../core/dom.js';

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

/** '2027-01-05' as 'January 5, 2027'. Not through Date, which would show the day
 *  before to a parent west of London. */
export function dayText(isoDay) {
  const [year, month, day] = String(isoDay).split('-').map(Number);
  return MONTHS[month - 1] + ' ' + day + ', ' + year;
}

const WORDS = {
  incident: (name, item, profile) => ({
    title: item.count + (item.count === 1 ? ' safety record' : ' safety records') + ' about ' + name + ' will be deleted on ',
    detail: 'Nobody has marked them as reviewed. Open them, and press Resolve to keep them for longer.',
    action: 'Open Safety Records',
    href:
      '#/safety?profileId=' + encodeURIComponent(profile.profile_id) +
      '&profileName=' + encodeURIComponent(profile.name) + '&days=all',
  }),
  note: (name, item, profile) => ({
    title: item.count + ' of ' + name + "'s study notes will be deleted on ",
    detail: 'Notes are deleted when nobody has changed them for a long time. A note that is changed stays. Copy what you want to keep.',
    action: 'Open Study Vault',
    href: '#/vault?profile_id=' + encodeURIComponent(profile.profile_id),
  }),
  consent: (name) => ({
    title: name + "'s profile will be deleted on ",
    detail: 'It is waiting for your consent. Without it, the profile and everything in it is deleted for good.',
    action: 'Give Consent',
    href: '#/children',
  }),
};

/** What to show for the answer of GET /api/profiles/parent/{id}/upcoming-deletions. */
export function deletionNotices(upcoming, profiles) {
  const byId = new Map(profiles.map((p) => [p.profile_id, p]));
  return upcoming
    .filter((item) => byId.has(item.profile_id) && Object.hasOwn(WORDS, item.kind))
    .map((item) => {
      const profile = byId.get(item.profile_id);
      const words = WORDS[item.kind](profile.name, item, profile);
      return { ...words, title: words.title + dayText(item.delete_on) };
    });
}

/** The day a profile without consent is deleted, or '' when no day is set. */
export function consentDeadline(upcoming, profileId) {
  const item = upcoming.find((i) => i.kind === 'consent' && i.profile_id === profileId);
  return item ? dayText(item.delete_on) : '';
}

/** What is still to be deleted, by the server's answer to a deletion. */
export function notDeletedYet(answer) {
  const left = [];
  if (answer && answer.chat_account_removed === false) {
    left.push('The chat page still has a copy of the chats, which will be deleted as soon as it can be reached.');
  }
  if (answer && answer.notes_removed === false) {
    left.push('The study notes could not be deleted yet. This is tried again every night.');
  }
  return left;
}

/** What a parent is told after "Delete All Data", by the server's answer. */
export function deletedText(name, answer) {
  const left = notDeletedYet(answer);
  if (left.length === 0) return name + "'s data was permanently deleted.";
  return name + "'s profile was deleted. " + left.join(' ');
}

export function deletionNotice({ title, detail, action, href }) {
  return el('div', { class: 'alert-card severity-medium', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: title }),
      el('div', { class: 'alert-detail', text: detail }),
    ]),
    el('a', { class: 'btn btn-sm btn-outline', href, text: action }),
  ]);
}
