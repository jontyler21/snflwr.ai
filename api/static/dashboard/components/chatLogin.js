// components/chatLogin.js
//
// Makes a child's chat login, or a new password for it, and shows it once.
// When it cannot be made, shows what the parent has to do instead.

import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { attachModalA11y } from './modal.js';
import { showToast } from './toast.js';

/** The chat page saves what a child writes, so there is no login before consent. */
export function waitsForConsent(profile) {
  return profile.age < 13 && !profile.parental_consent_verified;
}

/** Why a parent who consented already is asked again, or '' when they never did. */
export function askedAgainText(profile) {
  return waitsForConsent(profile) && profile.consent_was_for_older_notice
    ? `The consent email has changed since you consented for ${profile.name}. The chat stays ` +
      'closed until you read what is new and consent again. Nothing was deleted.'
    : '';
}

/** The login as plain text, for the clipboard. */
export function loginText(name, login) {
  return [
    `${name}'s snflwr.ai chat login`,
    `Open: ${login.chat_url}`,
    `Email: ${login.sign_in_name}`,
    `Password: ${login.password}`,
  ].join('\n');
}

/** What the new password did to devices that were already signed in. */
export function signOutText(name, login) {
  return login.signed_out
    ? `${name} is now signed out on every device.`
    : `The old password no longer works, but a device that is already signed in as ${name} ` +
      'can stay signed in for up to four weeks. To end that, open the chat on that device and sign out.';
}

function loginRow(label, value) {
  return el('div', { class: 'login-row' }, [
    el('dt', { text: label }),
    el('dd', { text: value }),
  ]);
}

function loginDetails(name, login) {
  const nodes = [
    el('p', {
      text: `Write this down for ${name}. The password is shown only now. You can make a new one here at any time.`,
    }),
    el('dl', { class: 'chat-credentials' }, [
      loginRow('Open', login.chat_url),
      loginRow('Email', login.sign_in_name),
      loginRow('Password', login.password),
    ]),
    el('p', {
      class: 'hint',
      text:
        'The password is three words with no spaces. The email is only a sign-in name and cannot ' +
        `receive mail. Young children: sign in for ${name} once and the device stays signed in for about four weeks.`,
    }),
  ];
  if (login.signed_out !== null) {
    nodes.unshift(el('p', { class: 'msg-info', text: signOutText(name, login) }));
  }
  if (login.chat_url_this_computer) {
    nodes.push(el('p', {
      class: 'hint',
      text: `On the computer that runs snflwr.ai, open ${login.chat_url_this_computer} instead.`,
    }));
  }
  return nodes;
}

/**
 * @param {object} opts
 * @param {object} opts.profile  needs profile_id and name
 * @param {string} [opts.doneText]
 * @param {function} opts.onDone  called when the parent closes the card
 */
export function showChatLogin({ profile, doneText = 'Done', onDone }) {
  const name = profile.name || 'your child';
  const overlay = el('div', { class: 'modal-overlay' });
  const modal = el('div', {
    class: 'modal',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'chat-login-title',
    tabindex: '-1',
  });
  const body = el('div', { class: 'modal-body', 'aria-live': 'polite' });
  const footer = el('div', { class: 'modal-footer' });
  modal.appendChild(el('div', { class: 'modal-header' }, [
    el('h3', { id: 'chat-login-title', text: `${name}'s chat login` }),
  ]));
  modal.appendChild(body);
  modal.appendChild(footer);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);

  const close = attachModalA11y(overlay, modal, onDone, { keepOnOutsideClick: true });
  const doneBtn = el('button', { class: 'btn btn-primary', type: 'button', text: doneText });
  doneBtn.addEventListener('click', close);

  function show(nodes, extraButton) {
    body.replaceChildren(...nodes);
    footer.replaceChildren(...(extraButton ? [extraButton, doneBtn] : [doneBtn]));
    doneBtn.focus();
  }

  function request() {
    body.replaceChildren(el('p', { text: 'Making the login…' }));
    footer.replaceChildren();
    modal.focus();
    apiRequest('POST', '/api/profiles/' + encodeURIComponent(profile.profile_id) + '/chat-login')
      .then((login) => {
        const copyBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Copy' });
        copyBtn.addEventListener('click', () => {
          // Browsers allow this only on HTTPS and on localhost.
          Promise.resolve(navigator.clipboard && navigator.clipboard.writeText(loginText(name, login)))
            .then(() => navigator.clipboard
              ? showToast('Copied', 'success')
              : showToast('This browser cannot copy here. Please write it down.', 'error'))
            .catch(() => showToast('Could not copy. Please write it down.', 'error'));
        });
        show(loginDetails(name, login), copyBtn);
      })
      .catch((err) => {
        const retryBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Try Again' });
        retryBtn.addEventListener('click', request);
        show([
          el('div', {
            class: 'msg-error',
            role: 'alert',
            text: `${name} cannot sign in to the chat yet. ` +
              ((err && (err.detail || err.message)) || 'The login could not be made.'),
          }),
          el('p', {
            class: 'hint',
            text: `${name}'s profile is saved. You can make the login later with "Create Chat Login" on the Children page.`,
          }),
        ], retryBtn);
      });
  }

  request();
}
