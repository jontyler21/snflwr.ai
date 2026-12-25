// components/uncheckedNotice.js
//
// Tells a parent that the check for signs of harm could not run on some of a
// child's messages. It is about the check, not about anything the child did. Only
// versions up to 1.4.0 wrote such notes; now safetyCheckNotice.js tells every parent.

import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { showToast } from './toast.js';

export function uncheckedNotice({ profile, incidents, onReviewed }) {
  const doneBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'I Have Read Them' });
  doneBtn.addEventListener('click', () => {
    doneBtn.disabled = true;
    Promise.all(
      incidents.map((i) =>
        apiRequest('POST', '/api/safety/incidents/' + encodeURIComponent(i.incident_id) + '/resolve', {
          resolution_notes: 'Parent read the chats',
        }))
    )
      .then(onReviewed)
      .catch((err) => {
        doneBtn.disabled = false;
        showToast((err && err.detail) || 'Could not save that. Try again.', 'error');
      });
  });
  return el('div', { class: 'alert-card severity-high', role: 'status' }, [
    el('div', { class: 'alert-content' }, [
      el('div', { class: 'alert-type', text: "Some of " + profile.name + "'s messages were not fully checked" }),
      el('div', {
        class: 'alert-detail',
        text:
          'One of our safety checks was not working for a while. Please read ' + profile.name +
          "'s recent chats. This is not about something " + profile.name + ' did.',
      }),
    ]),
    el('a', {
      class: 'btn btn-sm btn-primary',
      href: '#/activity?profileId=' + encodeURIComponent(profile.profile_id),
      text: 'Read Chats',
    }),
    doneBtn,
  ]);
}
