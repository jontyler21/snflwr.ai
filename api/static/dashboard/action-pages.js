// action-pages.js — CSP-safe controller for emailed action pages:
//   - GET /api/parental-consent/verify  (data-page="coppa-consent")
//   - GET /api/parental-consent/voice/verify  (data-page="voice-consent")
//   - GET /verify-email                 (data-page="verify-email")
//   - GET /reset-password               (data-page="reset-password")
//
// Zero innerHTML — uses safe DOM construction matching dashboard/core/dom.js.

import { describeField, pointToField, setPageTitle } from './core/a11y.js';
import { el } from './core/dom.js';

function statusBox(kind, text) {
  const cls = kind === 'success' ? 'msg-success' : kind === 'error' ? 'msg-error' : 'msg-info';
  return el('div', { class: cls, role: kind === 'error' ? 'alert' : 'status', text });
}

/** Replaces the page. A screen reader goes on at the new heading, unless a form takes it. */
function renderCard({ title, subtitle, bodyNodes }) {
  const root = document.getElementById('action-root');
  if (!root) return;
  root.textContent = '';
  setPageTitle(title, 'snflwr.ai');

  const heading = el('h1', { tabindex: '-1', text: title });
  const page = el('div', { class: 'login-page' });
  const card = el('div', { class: 'login-card action-page-card' });

  const brand = el('div', { class: 'login-logo' }, [
    el('img', { src: '/dashboard/static/icon.png', alt: 'snflwr.ai', class: 'logo-icon' }),
    heading,
    el('p', { text: subtitle }),
  ]);

  card.appendChild(brand);
  bodyNodes.forEach((n) => card.appendChild(n));
  page.appendChild(card);
  root.appendChild(page);
  heading.focus();
}

// What differs between consent to a profile and to speaking (core/voice_input.py).
const PROFILE_CONSENT = {
  url: '/api/parental-consent/verify',
  title: 'Parental Consent',
  subtitle: 'Complete COPPA verification to activate your child profile',
  confirm:
    'I confirm that I am the parent or legal guardian and grant verifiable parental consent under COPPA for my child to use snflwr.ai.',
  button: 'Confirm Parental Consent',
  doneTitle: 'Consent Verified',
  doneSubtitle: 'Your child profile is now active',
};
const VOICE_CONSENT = {
  url: '/api/parental-consent/voice/verify',
  title: 'Speaking to the Tutor',
  subtitle: 'May your child speak instead of typing?',
  confirm:
    'I confirm that I am the parent or legal guardian and consent to my child speaking to the tutor as described above.',
  button: 'Allow Speaking',
  doneTitle: 'Speaking Is On',
  doneSubtitle: 'You can turn it off at any time',
};

function voiceNotice(notice) {
  return el('ul', { class: 'modal-list' }, notice.what_happens.map((text) => el('li', { text })));
}

async function initConsent(kind) {
  const params = new URLSearchParams(window.location.search);
  const token = params.get('token') || '';
  const profileId = params.get('profile_id') || '';

  if (!token || !profileId) {
    renderCard({
      title: kind.title,
      subtitle: 'COPPA verifiable consent',
      bodyNodes: [
        statusBox('error', 'This consent link is missing required verification details. Please request a new consent email from your Parent Dashboard.'),
        el('div', { class: 'action-page-links' }, [
          el('a', { class: 'btn btn-primary', href: '/dashboard#/children', text: 'Go to Parent Dashboard' }),
        ]),
      ],
    });
    return;
  }

  const notice = await fetch('/api/parental-consent/voice/notice')
    .then((resp) => (resp.ok ? resp.json() : null))
    .catch(() => null);
  if (!notice && kind === VOICE_CONSENT) {
    renderCard({
      title: kind.title,
      subtitle: kind.subtitle,
      bodyNodes: [statusBox('error', 'This page could not be loaded. Please open the link again in a few minutes.')],
    });
    return;
  }

  const msgArea = el('div', { id: 'consent-msg' });
  const form = document.createElement('form');
  form.noValidate = true;
  if (kind === VOICE_CONSENT) form.appendChild(voiceNotice(notice));

  const sigGroup = el('div', { class: 'form-group' });
  sigGroup.appendChild(el('label', { for: 'consent-signature', text: 'Parent / Guardian Full Name (Electronic Signature)' }));
  const sigInput = document.createElement('input');
  sigInput.id = 'consent-signature';
  sigInput.type = 'text';
  sigInput.required = true;
  sigInput.autocomplete = 'name';
  sigInput.placeholder = 'Enter your full legal name';
  sigGroup.appendChild(sigInput);
  form.appendChild(sigGroup);

  const checkGroup = el('div', { class: 'form-group checkbox-group' });
  const checkbox = document.createElement('input');
  checkbox.id = 'consent-accept';
  checkbox.type = 'checkbox';
  const checkLabel = el('label', {
    for: 'consent-accept',
    text: kind.confirm,
  });
  checkGroup.appendChild(checkbox);
  checkGroup.appendChild(checkLabel);
  form.appendChild(checkGroup);

  // Speaking is a choice of its own, never part of the consent to the profile.
  const voiceBox = el('input', { id: 'consent-voice', type: 'checkbox' });
  if (notice && kind === PROFILE_CONSENT) {
    form.appendChild(el('div', { class: 'form-group checkbox-group' }, [
      voiceBox,
      el('label', {
        for: 'consent-voice',
        text: 'Optional: my child may also speak to the tutor instead of typing. I can turn this off at any time.',
      }),
    ]));
    form.appendChild(el('details', { class: 'form-group' }, [
      el('summary', { text: 'What happens when my child speaks?' }),
      voiceNotice(notice),
    ]));
  }

  const submitBtn = el('button', {
    class: 'btn btn-primary btn-full',
    type: 'submit',
    text: kind.button,
  });
  form.appendChild(submitBtn);

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    msgArea.textContent = '';

    const sig = sigInput.value.trim();
    if (sig.length < 2) {
      msgArea.appendChild(statusBox('error', 'Please enter your full name as your electronic signature.'));
      pointToField(sigInput, msgArea);
      return;
    }
    if (!checkbox.checked) {
      msgArea.appendChild(statusBox('error', 'Please check the box to confirm your consent.'));
      pointToField(checkbox, msgArea);
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = 'Verifying…';

    try {
      const resp = await fetch(
        kind.url + '?profile_id=' + encodeURIComponent(profileId),
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            token,
            accept_terms: true,
            electronic_signature: sig,
            allow_voice: voiceBox.checked,
          }),
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 409) {
        renderCard({
          title: 'Already Done',
          subtitle: 'This link works only once',
          bodyNodes: [
            statusBox('info', data.detail || 'This link has been used already.'),
            el('div', { class: 'action-page-links' }, [
              el('a', { class: 'btn btn-primary btn-full', href: '/dashboard#/children', text: 'Go to Parent Dashboard' }),
            ]),
          ],
        });
        return;
      }
      if (!resp.ok) {
        throw new Error(data.detail || data.message || 'Verification failed.');
      }

      renderCard({
        title: kind.doneTitle,
        subtitle: kind.doneSubtitle,
        bodyNodes: [
          statusBox('success', data.message),
          el('div', { class: 'action-page-links' }, [
            el('a', { class: 'btn btn-primary btn-full', href: '/dashboard#/children', text: 'Return to Parent Dashboard' }),
          ]),
        ],
      });
    } catch (err) {
      msgArea.appendChild(statusBox('error', err.message || 'Could not verify consent.'));
      submitBtn.disabled = false;
      submitBtn.textContent = kind.button;
      submitBtn.focus();
    }
  });

  renderCard({
    title: kind.title,
    subtitle: kind.subtitle,
    bodyNodes: [msgArea, form],
  });
}

async function initVerifyEmail() {
  const params = new URLSearchParams(window.location.search);
  const token = params.get('token') || '';

  if (!token) {
    renderCard({
      title: 'Email Verification',
      subtitle: 'snflwr.ai Account',
      bodyNodes: [
        statusBox('error', 'Missing verification token. Please use the link from your email.'),
        el('div', { class: 'action-page-links' }, [
          el('a', { class: 'btn btn-primary btn-full', href: '/dashboard', text: 'Go to Sign In' }),
        ]),
      ],
    });
    return;
  }

  renderCard({
    title: 'Verifying Email…',
    subtitle: 'Please wait a moment',
    bodyNodes: [
      el('div', { class: 'loading' }, [
        el('span', { class: 'spinner' }),
        document.createTextNode(' Confirming your email address…'),
      ]),
    ],
  });

  try {
    const resp = await fetch('/api/auth/verify-email', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || data.message || 'Email verification failed.');
    }

    renderCard({
      title: 'Email Verified',
      subtitle: 'Your account is confirmed',
      bodyNodes: [
        statusBox('success', data.message || 'Your email address has been verified.'),
        el('div', { class: 'action-page-links' }, [
          el('a', { class: 'btn btn-primary btn-full', href: '/dashboard', text: 'Sign In to Parent Dashboard' }),
        ]),
      ],
    });
  } catch (err) {
    renderCard({
      title: 'Verification Failed',
      subtitle: 'This link may have expired or already been used',
      bodyNodes: [
        statusBox('error', err.message || 'Could not verify your email address.'),
        el('div', { class: 'action-page-links' }, [
          el('a', { class: 'btn btn-outline btn-full', href: '/dashboard', text: 'Back to Sign In' }),
        ]),
      ],
    });
  }
}

function initResetPassword() {
  const params = new URLSearchParams(window.location.search);
  const token = params.get('token') || '';

  if (!token) {
    renderCard({
      title: 'Reset Password',
      subtitle: 'snflwr.ai Account',
      bodyNodes: [
        statusBox('error', 'Missing password reset token. Please request a new reset link.'),
        el('div', { class: 'action-page-links' }, [
          el('a', { class: 'btn btn-primary btn-full', href: '/dashboard', text: 'Back to Sign In' }),
        ]),
      ],
    });
    return;
  }

  const msgArea = el('div', { id: 'reset-msg' });
  const form = document.createElement('form');
  form.noValidate = true;

  const pwGroup = el('div', { class: 'form-group' });
  pwGroup.appendChild(el('label', { for: 'reset-new-pw', text: 'New Password' }));
  const pwInput = document.createElement('input');
  pwInput.id = 'reset-new-pw';
  pwInput.type = 'password';
  pwInput.autocomplete = 'new-password';
  pwInput.required = true;
  pwGroup.appendChild(pwInput);
  const pwHint = el('div', {
    class: 'hint',
    text: 'At least 8 characters with uppercase, lowercase, number, and symbol.',
  });
  pwGroup.appendChild(pwHint);
  describeField(pwInput, pwHint);
  form.appendChild(pwGroup);

  const cfGroup = el('div', { class: 'form-group' });
  cfGroup.appendChild(el('label', { for: 'reset-confirm-pw', text: 'Confirm New Password' }));
  const cfInput = document.createElement('input');
  cfInput.id = 'reset-confirm-pw';
  cfInput.type = 'password';
  cfInput.autocomplete = 'new-password';
  cfInput.required = true;
  cfGroup.appendChild(cfInput);
  form.appendChild(cfGroup);

  const submitBtn = el('button', {
    class: 'btn btn-primary btn-full',
    type: 'submit',
    text: 'Reset Password',
  });
  form.appendChild(submitBtn);

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    msgArea.textContent = '';

    const pw = pwInput.value;
    const cf = cfInput.value;
    if (!pw || pw.length < 8) {
      msgArea.appendChild(statusBox('error', 'Password must be at least 8 characters.'));
      pointToField(pwInput, msgArea);
      return;
    }
    if (pw !== cf) {
      msgArea.appendChild(statusBox('error', 'Passwords do not match.'));
      pointToField(cfInput, msgArea);
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = 'Updating…';

    try {
      const resp = await fetch('/api/auth/reset-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          token,
          new_password: pw,
          verify_password: cf,
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || data.message || 'Password reset failed.');
      }

      renderCard({
        title: 'Password Updated',
        subtitle: 'You can now sign in with your new password',
        bodyNodes: [
          statusBox('success', data.message || 'Your password has been reset successfully.'),
          el('div', { class: 'action-page-links' }, [
            el('a', { class: 'btn btn-primary btn-full', href: '/dashboard', text: 'Sign In' }),
          ]),
        ],
      });
    } catch (err) {
      msgArea.appendChild(statusBox('error', err.message || 'Could not reset password.'));
      submitBtn.disabled = false;
      submitBtn.textContent = 'Reset Password';
      submitBtn.focus();
    }
  });

  renderCard({
    title: 'Reset Password',
    subtitle: 'Choose a new password for your parent account',
    bodyNodes: [msgArea, form],
  });
  pwInput.focus();
}

document.addEventListener('DOMContentLoaded', () => {
  const page = document.body.dataset.page;
  if (page === 'coppa-consent') initConsent(PROFILE_CONSENT);
  else if (page === 'voice-consent') initConsent(VOICE_CONSENT);
  else if (page === 'verify-email') initVerifyEmail();
  else if (page === 'reset-password') initResetPassword();
});
