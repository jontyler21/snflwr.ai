/**
 * policyNotice.js — a change of the privacy policy, until the parent confirms that they read it.
 *
 * Everybody with an account gets the same (core/policy_notice.py).
 */

import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { showToast } from './toast.js';
import { dayText } from './deletionNotice.js';

/** `today` as '2027-01-05', on the parent's own calendar. */
export function policyTitle(change, today = new Date().toLocaleDateString('en-CA')) {
  const verb = change.takes_effect > today ? 'changes' : 'changed';
  return `The privacy policy ${verb} on ` + dayText(change.takes_effect);
}

/** One card for each change. `policy_url` is null when no address is set. */
export function policyNotices(account, onRead) {
  return ((account && account.policy_changes) || []).map((change) => policyNotice(change, account.policy_url, onRead));
}

function policyNotice(change, policyUrl, onRead) {
  const title = policyTitle(change);
  const read = el('button', {
    class: 'btn btn-sm btn-outline', type: 'button', text: 'I have read this',
    'aria-label': 'I have read this: ' + title,
  });
  read.addEventListener('click', () => {
    read.disabled = true;
    apiRequest('POST', '/api/auth/policy-changes/' + encodeURIComponent(change.change_id) + '/read')
      .then(onRead)
      .catch((err) => {
        read.disabled = false;
        showToast((err && err.detail) || 'Could not save that. Try again.', 'error');
      });
  });
  return el('div', { class: 'alert-card severity-medium', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('h3', { class: 'alert-type', text: title }),
      el('div', { class: 'alert-detail keep-lines', text: change.what }),
      ...(policyUrl ? [el('div', { class: 'alert-detail' }, [
        el('a', { href: policyUrl, target: '_blank', rel: 'noopener noreferrer', text: 'Read the whole policy' }),
      ])] : []),
    ]),
    read,
  ]);
}
