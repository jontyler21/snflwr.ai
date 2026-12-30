// views/login.js — Admin sign-in view (preserves #login-email, #login-pass, #login-btn).

import { api, session } from '../core/api.js';
import { clear, el } from '../core/dom.js';
import { showErr } from '../components/modal.js';

export function renderLogin(root, { onAuthenticated }) {
  clear(root);

  const errBox = el('div', { id: 'login-error' });
  const emailInput = el('input', {
    type: 'email',
    id: 'login-email',
    placeholder: 'admin@example.com',
    autocomplete: 'username',
    required: true,
  });
  const passInput = el('input', {
    type: 'password',
    id: 'login-pass',
    placeholder: 'Enter password',
    autocomplete: 'current-password',
    required: true,
  });
  const submitBtn = el('button', {
    class: 'btn btn-primary btn-full',
    id: 'login-btn',
    type: 'submit',
    text: 'Sign In',
  });

  const form = el('form', { novalidate: true }, [
    errBox,
    el('div', { class: 'form-group' }, [
      el('label', { for: 'login-email', text: 'Email Address' }),
      emailInput,
    ]),
    el('div', { class: 'form-group' }, [
      el('label', { for: 'login-pass', text: 'Password' }),
      passInput,
    ]),
    submitBtn,
  ]);

  const card = el('main', { class: 'login-card' }, [
    el('div', { class: 'login-brand' }, [
      el('img', { class: 'icon', src: '/admin/static/icon.png', alt: '' }),
      el('h1', { text: 'snflwr.ai' }),
      el('div', { class: 'subtitle', text: 'Admin Dashboard' }),
    ]),
    form,
    el('div', { class: 'login-footer-link' }, [
      el('a', { href: '/dashboard', text: 'Parent Dashboard →' }),
    ]),
  ]);

  root.appendChild(el('div', { class: 'login-page' }, [card]));
  emailInput.focus();

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    clear(errBox);
    const email = emailInput.value.trim();
    const password = passInput.value;
    if (!email || !password) {
      showErr(errBox, 'Please enter both email and password.', email ? passInput : emailInput);
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = 'Signing in…';
    try {
      const res = await api('POST', '/api/admin/login', { email, password });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        showErr(errBox, data.detail || 'Sign in failed.');
        submitBtn.disabled = false;
        submitBtn.textContent = 'Sign In';
        return;
      }
      const adminId =
        (data.session && (data.session.parent_id || data.session.user_id)) || '';
      session.set({ token: data.token, adminId, email });
      if (typeof onAuthenticated === 'function') onAuthenticated();
    } catch (err) {
      showErr(errBox, err.message || 'Sign in failed.');
      submitBtn.disabled = false;
      submitBtn.textContent = 'Sign In';
    }
  });
}
