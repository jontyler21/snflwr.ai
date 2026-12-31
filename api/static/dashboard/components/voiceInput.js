// components/voiceInput.js
//
// Lets a parent decide whether a child may speak to the tutor instead of typing.
// Under 13 it takes a consent by email, from 13 on it is a switch.
//   GET  /api/parental-consent/voice/children
//   GET  /api/parental-consent/voice/notice
//   POST /api/parental-consent/voice/children/{profileId}/allow
//   POST /api/parental-consent/voice/children/{profileId}/stop

import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { confirmDialog } from './confirm.js';
import { attachModalA11y } from './modal.js';
import { showToast } from './toast.js';

const URL = '/api/parental-consent/voice';

/** For whom speaking is on, or null when that can't be read. */
export function loadVoice() {
  return apiRequest('GET', URL + '/children').catch(() => null);
}

/** What a parent should know while a child may speak but can't yet, or ''. */
export function programText(name, program) {
  if (program.state === 'ready') return '';
  if (program.state === 'failed') {
    return `${name} may speak, but it doesn't work yet. The computer that runs snflwr.ai ` +
      `needs a program for it. ${program.why || ''} It tries again by itself.`;
  }
  return `${name} may speak as soon as the computer that runs snflwr.ai has downloaded the ` +
    'program for it (about 650 MB, once).';
}

function showQuestion({ profile, sentences, onDone }) {
  const name = profile.name || 'your child';
  const byEmail = profile.age < 13;
  const overlay = el('div', { class: 'modal-overlay' });
  const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
  const label = byEmail ? 'Email Me the Consent Form' : 'Allow Speaking';
  const goBtn = el('button', { class: 'btn btn-primary', type: 'button', text: label });
  const answer = el('div', { 'aria-live': 'polite' });
  const modal = el('div', {
    class: 'modal',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'voice-title',
  }, [
    el('div', { class: 'modal-header' }, [
      el('h3', { id: 'voice-title', text: `May ${name} speak to the tutor?` }),
    ]),
    el('div', { class: 'modal-body' }, [
      answer,
      el('ul', { class: 'modal-list' }, sentences.map((text) => el('li', { text }))),
      el('p', {
        class: 'hint',
        text: byEmail
          ? `${name} is under 13, so we email you a form to sign. Nothing changes until you do. ` +
            'You can turn it off here at any time.'
          : 'You can turn it off here at any time.',
      }),
    ]),
    el('div', { class: 'modal-footer' }, [cancelBtn, goBtn]),
  ]);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);
  const close = attachModalA11y(overlay, modal);
  cancelBtn.addEventListener('click', close);
  goBtn.addEventListener('click', () => {
    goBtn.disabled = true;
    answer.replaceChildren();
    apiRequest('POST', `${URL}/children/${encodeURIComponent(profile.profile_id)}/allow`)
      .then((result) => {
        close();
        showToast(
          result.status === 'email_sent'
            ? 'We sent you an email. Open it and sign the form.'
            : `${name} can now speak to the tutor`,
          'success'
        );
        onDone();
      })
      .catch((err) => {
        answer.replaceChildren(el('div', {
          class: 'msg-error',
          role: 'alert',
          text: (err && (err.detail || err.message)) || 'That did not work. Please try again.',
        }));
        goBtn.disabled = false;
      });
  });
  goBtn.focus();
}

/** The button on a child's card. */
export function voiceButton({ profile, isOn, onDone }) {
  const button = el('button', {
    class: 'btn btn-sm btn-outline',
    type: 'button',
    text: isOn ? 'Turn Off Speaking' : 'Allow Speaking',
    'aria-label': (isOn ? 'Turn Off Speaking for ' : 'Allow Speaking for ') + profile.name,
  });
  button.addEventListener('click', () => {
    if (!isOn) {
      apiRequest('GET', URL + '/notice')
        .then(({ what_happens: sentences }) => showQuestion({ profile, sentences, onDone }))
        .catch((err) => showToast((err && err.detail) || 'Please try again.', 'error'));
      return;
    }
    confirmDialog({
      title: 'Turn off speaking?',
      message: `${profile.name} types to the tutor again. No recordings were kept, so there is nothing to delete.`,
      confirmText: 'Turn Off',
    }).then((ok) => {
      if (!ok) return;
      apiRequest('POST', `${URL}/children/${encodeURIComponent(profile.profile_id)}/stop`)
        .then(() => {
          showToast(`${profile.name} types to the tutor again`, 'success');
          onDone();
        })
        .catch((err) => showToast((err && err.detail) || 'That did not work. Please try again.', 'error'));
    });
  });
  return button;
}
