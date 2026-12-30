/**
 * updateNotice.js — tells the parent who runs snflwr.ai that a newer version is out.
 *
 * The server sends it to administrators only (api/routes/auth.py, core/release_notice.py).
 */

import { el } from '../core/dom.js';

export function updateNoticeTitle(newer) {
  return (newer.security ? 'Security update: ' : '') + `snflwr.ai ${newer.version} is out`;
}

export function updateNoticeText(newer) {
  return newer.security
    ? `It fixes a security problem in ${newer.installed}, the version that runs here. Update as soon as you can, and make a backup first.`
    : `This computer runs ${newer.installed}. Make a backup before you update.`;
}

export function updateNotice(newer) {
  const link = (href, text) => el('a', { href, target: '_blank', rel: 'noopener noreferrer', text });
  return el('div', {
    class: 'alert-card ' + (newer.security ? 'severity-high' : 'severity-low'),
    role: 'status',
  }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: updateNoticeTitle(newer) }),
      el('div', { class: 'alert-detail', text: updateNoticeText(newer) }),
      el('div', { class: 'alert-detail' }, [
        link(newer.notes_url, 'What is new'),
        ' · ',
        link(newer.guide_url, 'How to update'),
      ]),
    ]),
  ]);
}
