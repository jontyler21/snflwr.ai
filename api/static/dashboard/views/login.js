// views/login.js — Auth entry view (First-Run Setup, Sign In, Create Account, Forgot Password)
// Does NOT use apiRequest (no token yet); calls public auth/setup endpoints directly.

import { setSession } from '../core/session.js';
import { describeField, pointToField } from '../core/a11y.js';
import { el } from '../core/dom.js';

function statusBox(kind, text) {
  const cls = kind === 'success' ? 'msg-success' : kind === 'error' ? 'msg-error' : 'msg-info';
  return el('div', { class: cls, role: kind === 'error' ? 'alert' : 'status', text });
}

function formatDetail(detail, fallback) {
  if (!detail) return fallback;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const msgs = detail.map((item) => (item && item.msg) || String(item)).filter(Boolean);
    if (msgs.length) return msgs.join('; ');
  }
  return fallback;
}

function inputGroup({ id, label, type = 'text', autocomplete, placeholder, hint, required = true }) {
  const group = el('div', { class: 'form-group' });
  group.appendChild(el('label', { for: id, text: label }));
  const input = document.createElement('input');
  input.type = type;
  input.id = id;
  if (required) input.required = true;
  if (autocomplete) input.autocomplete = autocomplete;
  if (placeholder) input.placeholder = placeholder;
  group.appendChild(input);
  if (hint) {
    const note = el('div', { class: 'hint', text: hint });
    group.appendChild(note);
    describeField(input, note);
  }
  return { group, input };
}

function completeLogin(data, emailOrUser) {
  const parentId =
    (data && data.session && data.session.parent_id) ||
    (data && (data.parent_id || data.user_id)) ||
    '';
  setSession({
    token: data.token,
    parentId,
    email: (data && data.session && data.session.email) || emailOrUser,
  });
  document.dispatchEvent(new CustomEvent('sf:login', { bubbles: true }));
}

export function render(container) {
  container.textContent = '';

  const page = el('div', { class: 'login-page' });
  const loginCard = el('main', { class: 'login-card' });

  const logo = el('div', { class: 'login-logo' }, [
    el('img', { src: '/dashboard/static/icon.png', alt: 'snflwr.ai', class: 'logo-icon' }),
    el('h1', { text: 'snflwr.ai' }),
    el('p', { id: 'login-subtitle', text: 'Parent Dashboard' }),
  ]);

  const errBox = el('div', { id: 'login-error' });
  const bodyHost = el('div', { id: 'login-mode-host' });

  loginCard.appendChild(logo);
  loginCard.appendChild(errBox);
  loginCard.appendChild(bodyHost);
  page.appendChild(loginCard);
  container.appendChild(page);

  /** Say what is wrong, and go to the field it is about. */
  function reject(text, input) {
    errBox.replaceChildren(statusBox('error', text));
    pointToField(input, errBox);
  }

  const firstEmpty = (...fields) => fields.find((fld) => !fld.input.value.trim()).input;

  // Until the server says otherwise. The server enforces it either way.
  let registrationOpen = true;

  function setSubtitle(text) {
    const sub = document.getElementById('login-subtitle');
    if (sub) sub.textContent = text;
  }

  function showSignIn() {
    errBox.textContent = '';
    bodyHost.textContent = '';
    setSubtitle('Parent Dashboard');

    const form = el('form', { id: 'login-form', novalidate: '' });
    const emailFld = inputGroup({
      id: 'email',
      label: 'Email or Username',
      type: 'text',
      autocomplete: 'username',
      placeholder: 'parent@example.com',
    });
    const passFld = inputGroup({
      id: 'password',
      label: 'Password',
      type: 'password',
      autocomplete: 'current-password',
    });
    const btn = el('button', {
      type: 'submit',
      class: 'btn btn-primary btn-full',
      id: 'login-btn',
      text: 'Sign In',
    });

    form.appendChild(emailFld.group);
    form.appendChild(passFld.group);
    form.appendChild(btn);

    const links = el('div', { class: 'login-links' });
    const forgotBtn = el('button', {
      type: 'button',
      class: 'btn-link',
      text: 'Forgot password?',
    });
    const registerBtn = el('button', {
      type: 'button',
      class: 'btn-link',
      id: 'show-register',
      text: 'Create parent account',
    });
    forgotBtn.addEventListener('click', showForgotPassword);
    registerBtn.addEventListener('click', showRegister);
    registerBtn.hidden = !registrationOpen;
    links.appendChild(forgotBtn);
    links.appendChild(registerBtn);

    bodyHost.appendChild(form);
    bodyHost.appendChild(links);
    emailFld.input.focus();

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const email = emailFld.input.value.trim();
      const password = passFld.input.value;
      errBox.textContent = '';
      if (!email || !password) {
        reject('Please enter your email or username and password.', firstEmpty(emailFld, passFld));
        return;
      }

      btn.disabled = true;
      btn.textContent = 'Signing in…';

      fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      })
        .then((resp) => {
          if (!resp.ok) {
            return resp.json().catch(() => ({})).then((d) => {
              throw new Error(formatDetail(d.detail, 'Invalid credentials'));
            });
          }
          return resp.json();
        })
        .then((data) => completeLogin(data, email))
        .catch((err) => {
          errBox.textContent = '';
          errBox.appendChild(statusBox('error', err.message));
          btn.disabled = false;
          btn.textContent = 'Sign In';
        });
    });
  }

  function showRegister() {
    errBox.textContent = '';
    bodyHost.textContent = '';
    setSubtitle('Create Parent Account');

    const form = el('form', { id: 'register-form', novalidate: '' });
    const emailFld = inputGroup({
      id: 'reg-email',
      label: 'Email Address',
      type: 'email',
      autocomplete: 'email',
      placeholder: 'parent@example.com',
    });
    const passFld = inputGroup({
      id: 'reg-password',
      label: 'Password',
      type: 'password',
      autocomplete: 'new-password',
      hint: 'At least 8 characters with uppercase, lowercase, number, and symbol.',
    });
    const confirmFld = inputGroup({
      id: 'reg-password-confirm',
      label: 'Confirm Password',
      type: 'password',
      autocomplete: 'new-password',
    });
    const btn = el('button', {
      type: 'submit',
      class: 'btn btn-primary btn-full',
      text: 'Create Account',
    });

    form.appendChild(emailFld.group);
    form.appendChild(passFld.group);
    form.appendChild(confirmFld.group);
    form.appendChild(btn);

    const links = el('div', { class: 'login-links' });
    const backBtn = el('button', {
      type: 'button',
      class: 'btn-link',
      text: '← Back to Sign In',
    });
    backBtn.addEventListener('click', showSignIn);
    links.appendChild(backBtn);

    bodyHost.appendChild(form);
    bodyHost.appendChild(links);
    emailFld.input.focus();

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      errBox.textContent = '';
      const email = emailFld.input.value.trim();
      const password = passFld.input.value;
      const verify_password = confirmFld.input.value;

      if (!email || !password || !verify_password) {
        reject('Please fill in all fields.', firstEmpty(emailFld, passFld, confirmFld));
        return;
      }
      if (password !== verify_password) {
        reject('Passwords do not match.', confirmFld.input);
        return;
      }

      btn.disabled = true;
      btn.textContent = 'Creating account…';

      fetch('/api/auth/register', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password, verify_password }),
      })
        .then((resp) =>
          resp.json().catch(() => ({})).then((d) => {
            if (!resp.ok) throw new Error(formatDetail(d.detail, 'Registration failed'));
            return d;
          })
        )
        .then((data) => {
          if (data && data.token) {
            completeLogin(data, email);
          } else {
            showSignIn();
            errBox.appendChild(
              statusBox('success', 'Account created! Sign in with your email and password.')
            );
          }
        })
        .catch((err) => {
          errBox.textContent = '';
          errBox.appendChild(statusBox('error', err.message));
          btn.disabled = false;
          btn.textContent = 'Create Account';
        });
    });
  }

  function showForgotPassword() {
    errBox.textContent = '';
    bodyHost.textContent = '';
    setSubtitle('Reset Your Password');

    const form = el('form', { id: 'forgot-form', novalidate: '' });
    const emailFld = inputGroup({
      id: 'forgot-email',
      label: 'Account Email',
      type: 'email',
      autocomplete: 'email',
      placeholder: 'parent@example.com',
      hint: 'We will email you a link to choose a new password.',
    });
    const btn = el('button', {
      type: 'submit',
      class: 'btn btn-primary btn-full',
      text: 'Send Reset Link',
    });

    form.appendChild(emailFld.group);
    form.appendChild(btn);

    const links = el('div', { class: 'login-links' });
    const backBtn = el('button', {
      type: 'button',
      class: 'btn-link',
      text: '← Back to Sign In',
    });
    backBtn.addEventListener('click', showSignIn);
    links.appendChild(backBtn);

    bodyHost.appendChild(form);
    bodyHost.appendChild(links);
    emailFld.input.focus();

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      errBox.textContent = '';
      const email = emailFld.input.value.trim();
      if (!email) {
        reject('Please enter your email address.', emailFld.input);
        return;
      }

      btn.disabled = true;
      btn.textContent = 'Sending…';

      fetch('/api/auth/forgot-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email }),
      })
        .then((resp) =>
          resp.json().catch(() => ({})).then((d) => {
            if (!resp.ok) throw new Error(formatDetail(d.detail, 'Could not send reset email'));
            return d;
          })
        )
        .then(() => {
          errBox.textContent = '';
          errBox.appendChild(
            statusBox(
              'success',
              'If an account exists for that email, a password reset link has been sent.'
            )
          );
          btn.disabled = false;
          btn.textContent = 'Send Reset Link';
        })
        .catch((err) => {
          errBox.textContent = '';
          errBox.appendChild(statusBox('error', err.message));
          btn.disabled = false;
          btn.textContent = 'Send Reset Link';
        });
    });
  }

  function showFirstRunSetup() {
    errBox.textContent = '';
    bodyHost.textContent = '';
    setSubtitle('First-Time Setup — Create Owner Account');

    errBox.appendChild(
      statusBox('info', 'Welcome to snflwr.ai! Create the account that manages it. You sign in to the chat page with the same email address and password.')
    );

    const form = el('form', { id: 'setup-form', novalidate: '' });
    const emailFld = inputGroup({
      id: 'setup-email',
      label: 'Email Address',
      type: 'email',
      autocomplete: 'email',
      placeholder: 'parent@example.com',
    });
    const passFld = inputGroup({
      id: 'setup-password',
      label: 'Password',
      type: 'password',
      autocomplete: 'new-password',
      hint: 'At least 8 characters with uppercase, lowercase, number, and symbol.',
    });
    const confirmFld = inputGroup({
      id: 'setup-password-confirm',
      label: 'Confirm Password',
      type: 'password',
      autocomplete: 'new-password',
    });
    const btn = el('button', {
      type: 'submit',
      class: 'btn btn-primary btn-full',
      text: 'Complete Setup',
    });

    form.appendChild(emailFld.group);
    form.appendChild(passFld.group);
    form.appendChild(confirmFld.group);
    form.appendChild(btn);

    const links = el('div', { class: 'login-links' });
    const signInBtn = el('button', {
      type: 'button',
      class: 'btn-link',
      text: 'Already have an account? Sign In',
    });
    signInBtn.addEventListener('click', showSignIn);
    links.appendChild(signInBtn);

    bodyHost.appendChild(form);
    bodyHost.appendChild(links);
    emailFld.input.focus();

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      errBox.textContent = '';
      const email = emailFld.input.value.trim();
      const password = passFld.input.value;
      const verify_password = confirmFld.input.value;
      if (!email || !password || !verify_password) {
        reject('Please fill in all fields.', firstEmpty(emailFld, passFld, confirmFld));
        return;
      }
      if (password !== verify_password) {
        reject('Passwords do not match.', confirmFld.input);
        return;
      }

      btn.disabled = true;
      btn.textContent = 'Setting up…';

      fetch('/api/system/setup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password, verify_password }),
      })
        .then((resp) =>
          resp.json().catch(() => ({})).then((d) => {
            if (!resp.ok) throw new Error(formatDetail(d.detail, 'Setup failed'));
            return d;
          })
        )
        .then((data) => {
          if (data && data.token) {
            completeLogin(data, email);
          } else {
            showSignIn();
            errBox.appendChild(
              statusBox('success', 'Setup complete! Sign in with your new account.')
            );
          }
        })
        .catch((err) => {
          errBox.textContent = '';
          errBox.appendChild(statusBox('error', err.message));
          btn.disabled = false;
          btn.textContent = 'Complete Setup';
        });
    });
  }

  // Render Sign In immediately, then switch to First-Run Setup if 0 accounts exist.
  showSignIn();
  fetch('/api/system/setup-status')
    .then((r) => (r.ok ? r.json() : null))
    .then((status) => {
      if (status && status.registration_open === false) {
        registrationOpen = false;
        const registerBtn = document.getElementById('show-register');
        if (registerBtn) registerBtn.hidden = true;
      }
      if (status && (status.setup_required || status.needs_setup)) {
        showFirstRunSetup();
      }
    })
    .catch(() => {});
}
