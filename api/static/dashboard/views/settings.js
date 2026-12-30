// views/settings.js — Account settings view
// Account info, notification-email management, password change, billing, logout, deletion.

import { getEmail, getParentId } from '../core/session.js';
import { describeField, pointToField } from '../core/a11y.js';
import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { card } from '../components/card.js';
import { deleteAccountSection } from '../components/deleteAccount.js';
import { renderDisclosuresBody } from '../components/disclosures.js';
import { showToast } from '../components/toast.js';

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function field({ id, label, type = 'text', autocomplete, hint, value }) {
  const group = el('div', { class: 'form-group' });
  group.appendChild(el('label', { for: id, text: label }));
  const input = document.createElement('input');
  input.type = type;
  input.id = id;
  if (autocomplete) input.autocomplete = autocomplete;
  if (value) input.value = value;
  group.appendChild(input);
  if (hint) {
    const note = el('p', { class: 'settings-hint', text: hint });
    group.appendChild(note);
    describeField(input, note);
  }
  return { group, input };
}

function statusLine(id) {
  return el('p', { id, class: 'settings-hint', 'aria-live': 'polite', text: '' });
}
function setStatus(node, text, kind) {
  node.classList.remove('is-error', 'is-success');
  node.textContent = text;
  if (kind) node.classList.add(kind);
}
function rejectField(node, text, input) {
  setStatus(node, text, 'is-error');
  pointToField(input, node);
}

export async function render(container) {
  container.textContent = '';

  container.appendChild(
    el('div', { class: 'page-header' }, [
      el('h2', { text: 'Settings' }),
      el('p', { text: 'Manage your account and preferences' }),
    ])
  );

  const parentId = getParentId();

  let account = null;
  try {
    account = await apiRequest('GET', '/api/auth/account');
  } catch (_) {
    account = null;
  }
  const signInEmail = (account && account.sign_in_email) || getEmail();
  let currentNotif = (account && account.notification_email) || getEmail();

  // --- Account info card ---
  const accountBody = el('div', { class: 'settings-section' });
  accountBody.appendChild(
    el('div', { class: 'settings-row' }, [
      el('span', { class: 'settings-label', text: 'Sign-in email' }),
      el('span', { class: 'settings-value', text: signInEmail || '—' }),
    ])
  );

  const idValueWrap = el('span', { class: 'settings-id-row' }, [
    el('span', { class: 'settings-value', text: parentId || '—' }),
  ]);
  if (parentId && navigator.clipboard) {
    const copyBtn = el('button', {
      class: 'btn btn-sm btn-outline',
      type: 'button',
      text: 'Copy',
      'aria-label': 'Copy account ID',
    });
    copyBtn.addEventListener('click', () => {
      navigator.clipboard.writeText(parentId)
        .then(() => showToast('Account ID copied', 'success'))
        .catch(() => showToast('Could not copy account ID', 'error'));
    });
    idValueWrap.appendChild(copyBtn);
  }
  accountBody.appendChild(
    el('div', { class: 'settings-row' }, [
      el('span', { class: 'settings-label', text: 'Account ID' }),
      idValueWrap,
    ])
  );
  container.appendChild(card({ title: 'Account', body: accountBody }));

  // --- Notification email card (semantic <form> so Enter submits) ---
  const emailBody = el('div', { class: 'settings-section' });
  emailBody.appendChild(
    el('p', {
      text: 'Safety alerts and account notifications are delivered to this address.',
    })
  );
  const emailForm = el('form', { class: 'settings-form', novalidate: '' });
  const emailFld = field({
    id: 'settings-notif-email',
    label: 'Notification email',
    type: 'email',
    autocomplete: 'email',
    value: currentNotif,
    hint: 'We send a code to a new address. It is used only after you type the code here.',
  });
  const emailPassFld = field({
    id: 'settings-email-pass',
    label: 'Your password',
    type: 'password',
    autocomplete: 'current-password',
    hint: 'The one you sign in with here.',
  });
  const emailMsg = statusLine('settings-email-status');
  const emailBtn = el('button', {
    class: 'btn btn-primary',
    type: 'submit',
    text: 'Send code',
  });
  emailForm.appendChild(emailFld.group);
  emailForm.appendChild(emailPassFld.group);
  emailForm.appendChild(emailBtn);
  emailForm.appendChild(emailMsg);
  emailForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const next = emailFld.input.value.trim();
    if (!EMAIL_RE.test(next)) {
      rejectField(emailMsg, 'Please enter a valid email address.', emailFld.input);
      return;
    }
    if (next === currentNotif) {
      rejectField(emailMsg, 'That is already your notification email.', emailFld.input);
      return;
    }
    const password = emailPassFld.input.value;
    if (!password) {
      rejectField(emailMsg, 'Please enter your password.', emailPassFld.input);
      return;
    }
    emailBtn.disabled = true;
    setStatus(emailMsg, 'Sending…');
    apiRequest('POST', '/api/auth/change-email', { new_email: next, password })
      .then(() => {
        emailPassFld.input.value = '';
        askedFor = next;
        codeForm.hidden = false;
        codeFld.input.value = '';
        setStatus(codeMsg, '');
        setStatus(emailMsg, 'We sent a code to ' + next + '. Alerts go to the old address until you type it.');
        codeFld.input.focus();
      })
      .catch((err) => {
        setStatus(
          emailMsg,
          (err && err.detail) || 'Could not update email. Please try again.',
          'is-error'
        );
      })
      .finally(() => {
        emailBtn.disabled = false;
      });
  });
  emailBody.appendChild(emailForm);

  let askedFor = '';
  const codeForm = el('form', { class: 'settings-form', novalidate: '' });
  codeForm.hidden = true;
  const codeFld = field({
    id: 'settings-email-code',
    label: 'Code from the email',
    autocomplete: 'one-time-code',
  });
  codeFld.input.maxLength = 40;
  codeFld.input.placeholder = 'ABCD-2345';
  codeFld.input.setAttribute('autocapitalize', 'characters');
  codeFld.input.spellcheck = false;
  const codeMsg = statusLine('settings-code-status');
  const codeBtn = el('button', { class: 'btn btn-primary', type: 'submit', text: 'Confirm address' });
  codeForm.appendChild(codeFld.group);
  codeForm.appendChild(codeBtn);
  codeForm.appendChild(codeMsg);
  codeForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const code = codeFld.input.value.trim();
    if (!code) {
      rejectField(codeMsg, 'Please type the code from the email.', codeFld.input);
      return;
    }
    codeBtn.disabled = true;
    setStatus(codeMsg, 'Checking…');
    apiRequest('POST', '/api/auth/change-email/confirm', { new_email: askedFor, code })
      .then((data) => {
        currentNotif = data.email;
        emailFld.input.value = data.email;
        codeForm.hidden = true;
        setStatus(emailMsg, 'Notification email updated.', 'is-success');
      })
      .catch((err) => {
        setStatus(
          codeMsg,
          (err && err.detail) || 'Could not check the code. Please try again.',
          'is-error'
        );
      })
      .finally(() => {
        codeBtn.disabled = false;
      });
  });
  emailBody.appendChild(codeForm);
  container.appendChild(card({ title: 'Notification Email', body: emailBody }));

  // --- Password card (semantic <form> so Enter submits) ---
  const passBody = el('div', { class: 'settings-section' });
  passBody.appendChild(
    el('p', { text: 'Change the password you use to sign in.' })
  );
  const passForm = el('form', { class: 'settings-form', novalidate: '' });
  const curFld = field({
    id: 'settings-cur-pass',
    label: 'Current password',
    type: 'password',
    autocomplete: 'current-password',
  });
  const newFld = field({
    id: 'settings-new-pass',
    label: 'New password',
    type: 'password',
    autocomplete: 'new-password',
    hint: 'At least 8 characters, with upper- and lower-case letters, a number, and a symbol.',
  });
  const confFld = field({
    id: 'settings-conf-pass',
    label: 'Confirm new password',
    type: 'password',
    autocomplete: 'new-password',
  });
  const passMsg = statusLine('settings-pass-status');
  const passBtn = el('button', {
    class: 'btn btn-primary',
    type: 'submit',
    text: 'Change password',
  });
  passForm.appendChild(curFld.group);
  passForm.appendChild(newFld.group);
  passForm.appendChild(confFld.group);
  passForm.appendChild(passBtn);
  passForm.appendChild(passMsg);
  passForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const cur = curFld.input.value;
    const nw = newFld.input.value;
    const cf = confFld.input.value;
    if (!cur || !nw || !cf) {
      const empty = [curFld, newFld, confFld].find((fld) => !fld.input.value);
      rejectField(passMsg, 'Please fill in all three fields.', empty.input);
      return;
    }
    if (nw !== cf) {
      rejectField(passMsg, 'New passwords do not match.', confFld.input);
      return;
    }
    passBtn.disabled = true;
    setStatus(passMsg, 'Saving…');
    apiRequest('POST', '/api/auth/change-password', {
      current_password: cur,
      new_password: nw,
      verify_password: cf,
    })
      .then(() => {
        setStatus(passMsg, 'Password changed. Signing you out…', 'is-success');
        curFld.input.value = newFld.input.value = confFld.input.value = '';
        setTimeout(() => {
          passBtn.dispatchEvent(new CustomEvent('sf:logout', { bubbles: true }));
        }, 1400);
      })
      .catch((err) => {
        setStatus(
          passMsg,
          (err && err.detail) || 'Could not change password. Please try again.',
          'is-error'
        );
        passBtn.disabled = false;
      });
  });
  passBody.appendChild(passForm);
  container.appendChild(card({ title: 'Password', body: passBody }));

  // --- Billing card ---
  // Only where there is something to manage: most homes have no subscription.
  if (account && account.can_manage_billing) {
    const billingBody = el('div', { class: 'settings-section' });
    billingBody.appendChild(
      el('p', { text: 'Manage your subscription, payment methods, and billing history.' })
    );
    const billingMsg = el('p', { class: 'settings-hint', 'aria-live': 'polite', text: '' });
    const billingBtn = el('button', {
      class: 'btn btn-outline',
      type: 'button',
      text: 'Manage Billing →',
    });
    billingBtn.addEventListener('click', () => {
      billingBtn.disabled = true;
      billingMsg.textContent = '';
      apiRequest('GET', '/api/billing/portal-url')
        .then((data) => {
          const url = data && data.url;
          if (url) {
            window.open(url, '_blank', 'noopener,noreferrer');
          } else {
            billingMsg.textContent = 'Billing portal is not configured on this server.';
          }
        })
        .catch((err) => {
          if (err && err.status === 403) {
            billingMsg.textContent = 'Subscription and billing are managed by your site administrator.';
          } else {
            billingMsg.textContent = 'Could not open the billing portal. Please try again later.';
          }
        })
        .finally(() => {
          billingBtn.disabled = false;
        });
    });
    billingBody.appendChild(billingBtn);
    billingBody.appendChild(billingMsg);
    container.appendChild(card({ title: 'Billing', body: billingBody }));
  }

  // --- Safety & disclosures card ---
  container.appendChild(
    card({ title: 'Safety & Disclosures', body: renderDisclosuresBody() })
  );

  // --- Sign out card ---
  const signOutBody = el('div', { class: 'settings-section' });
  signOutBody.appendChild(
    el('p', { text: 'Sign out of your account on this device.' })
  );
  const logoutBtn = el('button', {
    id: 'settings-logout-btn',
    class: 'btn btn-danger',
    type: 'button',
    text: 'Sign Out',
  });
  signOutBody.appendChild(logoutBtn);
  container.appendChild(card({ title: 'Sign Out', body: signOutBody }));

  // --- Delete account card ---
  container.appendChild(
    card({ title: 'Delete Account', body: deleteAccountSection(account, parentId) })
  );

  logoutBtn.addEventListener('click', () => {
    logoutBtn.dispatchEvent(new CustomEvent('sf:logout', { bubbles: true }));
  });
}
