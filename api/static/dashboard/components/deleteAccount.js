// components/deleteAccount.js
//
// Lets a parent delete their own account with all its children. The dialog says exactly
// what goes and what stays for a while, and offers each child's data to keep first.
//
// Endpoints:
//   GET  /api/profiles/parent/{parentId}?include_inactive=true
//   GET  /api/profiles/{profileId}/export (exportProfile.js)
//   POST /api/auth/delete-account

import { pointToField } from '../core/a11y.js';
import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { notDeletedYet } from './deletionNotice.js';
import { exportProfile } from './exportProfile.js';
import { attachModalA11y } from './modal.js';

export const ADMINISTRATOR_TEXT =
  "This account runs snflwr.ai, so it can't be deleted here. You can still delete everything " +
  'about a child: use Delete All Data on the Children page.';

function listNames(names) {
  if (names.length < 2) return names.join('');
  return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
}

/** The first sentence of the dialog. Inactive profiles are named too: they go as well. */
export function whoGoes(profiles) {
  if (profiles.length === 0) return 'This deletes your account. There are no children in it.';
  return 'This deletes your account and everything about ' + listNames(profiles.map((p) => p.name)) + '.';
}

/** What is deleted, one line for the children and one for the parent. */
export function whatGoes(profiles) {
  const own = 'Your name, email address, password and settings. You are signed out on every device.';
  if (profiles.length === 0) return [own];
  const one = profiles.length === 1;
  const who = one ? 'Your child' : 'Your children';
  return [
    who + "'s " + (one ? 'profile' : 'profiles') + ', chats, study notes, safety records, alerts, ' +
      'learning activity, consent records and ' + (one ? 'chat login' : 'chat logins') + '. ' +
      who + " can't use the tutor any more.",
    own,
  ];
}

/** What is left for a while, with the periods this server is set to. */
export function whatStays(account) {
  const days = account.kept_days_after_deletion;
  const lines = [
    'A log of who did what, for up to ' + days.log + ' days. It holds ID numbers and no names.',
    'Log files, for about ' + days.log_files + ' days.',
    'Backup copies, for up to ' + days.backups + ' days.',
  ];
  if (account.at_a_school) {
    lines.push(
      'Students that the school added for itself. They belong to the school and are not in your account.'
    );
  }
  return lines;
}

/** What the parent reads after the deletion, by the server's answer. */
export function accountDeletedLines(answer, email) {
  const left = notDeletedYet(answer);
  return [
    left.length === 0
      ? 'Your account and everything in it were deleted for good.'
      : 'Your account was deleted.',
    ...left,
    answer && answer.email_sent
      ? 'We sent a confirmation to ' + email + '.'
      : 'We could not send you a confirmation by email.',
  ];
}

function list(lines) {
  return el('ul', { class: 'delete-account-list' }, lines.map((text) => el('li', { text })));
}

function exportRow(profile) {
  const button = el('button', {
    class: 'btn btn-sm btn-outline',
    type: 'button',
    text: 'Export Data',
    'aria-label': "Export " + profile.name + "'s data",
  });
  button.addEventListener('click', () => {
    button.disabled = true;
    exportProfile(profile.profile_id, profile.name).finally(() => { button.disabled = false; });
  });
  return el('div', { class: 'delete-account-child' }, [el('span', { text: profile.name }), button]);
}

function showDialog(account, profiles) {
  const overlay = el('div', { class: 'modal-overlay' });
  const closeBtn = el('button', {
    class: 'btn-icon modal-close', type: 'button', 'aria-label': 'Close', text: '×',
  });
  const password = el('input', {
    type: 'password', id: 'delete-account-password', autocomplete: 'current-password',
  });
  const errorBox = el('div', { id: 'delete-account-error' });
  const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
  const deleteBtn = el('button', {
    class: 'btn btn-danger', type: 'submit', text: 'Delete account permanently',
  });

  const body = el('div', { class: 'modal-body delete-account' }, [
    el('p', { id: 'delete-account-who', text: whoGoes(profiles) + " This can't be undone." }),
  ]);
  if (profiles.length > 0) {
    body.appendChild(el('h4', { text: 'First, save what you want to keep' }));
    profiles.forEach((profile) => body.appendChild(exportRow(profile)));
  }
  body.appendChild(el('h4', { text: 'What is deleted' }));
  body.appendChild(list(whatGoes(profiles)));
  body.appendChild(el('h4', { text: 'What is left for a while' }));
  body.appendChild(list(whatStays(account)));
  body.appendChild(
    el('div', { class: 'form-group' }, [
      el('label', { for: 'delete-account-password', text: 'Your password' }),
      password,
    ])
  );
  body.appendChild(errorBox);

  const form = el('form', { novalidate: '' }, [
    body,
    el('div', { class: 'modal-footer' }, [cancelBtn, deleteBtn]),
  ]);
  const modal = el('div', {
    class: 'modal', role: 'dialog', 'aria-modal': 'true',
    'aria-labelledby': 'delete-account-title', 'aria-describedby': 'delete-account-who',
  }, [
    el('div', { class: 'modal-header' }, [
      el('h3', { id: 'delete-account-title', text: 'Delete your account?' }),
      closeBtn,
    ]),
    form,
  ]);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);

  const close = attachModalA11y(overlay, modal);
  closeBtn.addEventListener('click', close);
  cancelBtn.addEventListener('click', close);
  // Not the password: a phone would scroll past what the parent has to read first.
  closeBtn.focus();

  function showError(text) {
    errorBox.replaceChildren(el('div', { class: 'msg-error', role: 'alert', text }));
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    errorBox.textContent = '';
    if (!password.value) {
      showError('Type your password to delete the account.');
      pointToField(password, errorBox);
      return;
    }
    deleteBtn.disabled = true;
    deleteBtn.textContent = 'Deleting…';
    apiRequest('POST', '/api/auth/delete-account', { password: password.value })
      .then((answer) => {
        document.dispatchEvent(new CustomEvent('sf:account-deleted', {
          detail: { lines: accountDeletedLines(answer, account.notification_email) },
        }));
      })
      .catch((err) => {
        showError((err && err.detail) || 'The answer did not arrive. Reload the page to see whether the account is still there.');
        password.value = '';
        password.focus();
        deleteBtn.disabled = false;
        deleteBtn.textContent = 'Delete account permanently';
      });
  });
}

/** The "Delete Account" part of Settings. `account` is null when it could not be read. */
export function deleteAccountSection(account, parentId) {
  const section = el('div', { class: 'settings-section' });
  if (!account) {
    section.appendChild(
      el('p', { text: "Your account could not be read, so it can't be deleted right now. Reload the page to try again." })
    );
    return section;
  }
  if (!account.can_delete) {
    section.appendChild(el('p', { id: 'delete-account-refused', text: ADMINISTRATOR_TEXT }));
    return section;
  }
  const button = el('button', {
    id: 'delete-account-btn', class: 'btn btn-danger', type: 'button', text: 'Delete Account…',
  });
  const status = el('p', { class: 'settings-hint is-error', 'aria-live': 'polite' });
  button.addEventListener('click', () => {
    button.disabled = true;
    status.textContent = '';
    apiRequest('GET', '/api/profiles/parent/' + encodeURIComponent(parentId) + '?include_inactive=true')
      .then((data) => {
        button.disabled = false;
        // The parent may have opened another page meanwhile.
        if (button.isConnected) showDialog(account, data.profiles);
      })
      .catch(() => {
        button.disabled = false;
        // Without the names, the dialog could not say what goes.
        status.textContent = 'Could not load the children in your account. Please try again.';
      });
  });
  section.appendChild(
    el('p', { text: 'Delete your account and everything about the children in it, for good. You see what goes before you decide.' })
  );
  section.appendChild(button);
  section.appendChild(status);
  return section;
}
