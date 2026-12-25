// components/safetyContactBanner.js — the adult who hears about reports from home.
//
// Shown until that adult has confirmed the address, while anything else keeps a
// school's tutor closed, and while the mail server can't be used. Says nothing about whether a child reported something.

import { apiJson } from '../core/api.js';
import { clear, el } from '../core/dom.js';
import { toast } from './toast.js';

const SET_IT = ' in the settings file and start snflwr.ai again.';

/** What to tell the operator, or '' when there is nothing to do here. */
export function contactText(state) {
  const closed = state.tutor_open ? '' : " Students can't use the tutor until then.";
  if (state.problem === 'unconfirmed') {
    const mail = state.sent_at
      ? `We emailed a code to ${state.address}, the adult who hears about reports of harm at home. Ask them for it and type it here.`
      : `The email with a code for ${state.address}, the adult who hears about reports of harm at home, has not gone out yet. If this stays, check the email settings.`;
    return mail + closed;
  }
  if (state.problem === 'has_account') {
    return `${state.address} has an account here, so they are not told about reports of harm at home. Name somebody without one as SAFETY_CONTACT_EMAIL${SET_IT}`;
  }
  if (state.tutor_open) return ''; // a home hears about these on the parent dashboard
  if (state.problem === 'unset') {
    return `No adult is named who hears about reports of harm at home, such as a school counselor. Put their address in SAFETY_CONTACT_EMAIL${SET_IT}${closed}`;
  }
  if (state.problem === 'no_email') {
    return `Email is off, so the adult who hears about reports of harm at home can't be told. Set SMTP_ENABLED=true and the other SMTP settings${SET_IT}${closed}`;
  }
  return '';
}

const EMAIL_PROBLEMS = {
  certificate: "the email server's security certificate could not be verified",
  sign_in: 'the email server did not accept SMTP_USERNAME and SMTP_PASSWORD',
  connection: 'snflwr.ai could not connect to the email server',
};

/** What to tell the operator while the mail server can't be used, or ''. */
export function emailText(state) {
  if (!state.email_problem) return '';
  const why = EMAIL_PROBLEMS[state.email_problem] || EMAIL_PROBLEMS.connection;
  return `No emails are going out: ${why}. Parents and the adult who hears about reports of harm at home get no alerts until this is fixed. Check the SMTP settings${SET_IT} This note goes away within 20 minutes after email works again.`;
}

export function safetyContactBanner() {
  const banner = el('div', {});

  function box(children) {
    banner.appendChild(el('div', { class: 'msg msg-warning msg-row', role: 'alert' }, children));
  }

  function button(label, type, action) {
    const btn = el('button', { class: 'btn btn-sm btn-outline', type, text: label });
    if (action) btn.addEventListener('click', () => busy(btn, action));
    return btn;
  }

  async function busy(btn, action) {
    btn.disabled = true;
    try {
      await action();
    } catch (err) {
      toast(err.message || 'That did not work', 'error');
    }
    btn.disabled = false;
  }

  function show(state) {
    clear(banner);
    const email = emailText(state);
    if (email) box([el('span', { text: email })]);
    const text = contactText(state);
    if (!text) return;
    if (state.problem !== 'unconfirmed') {
      box([el('span', { text })]);
      return;
    }
    const code = el('input', {
      class: 'code-input', type: 'text', name: 'contact-code', required: true, maxlength: '40',
      autocomplete: 'off', autocapitalize: 'characters', spellcheck: 'false',
      placeholder: 'ABCD-2345', 'aria-label': 'Code from the email',
    });
    const confirm = button('Confirm', 'submit');
    const form = el('form', { class: 'code-form' }, [
      code,
      confirm,
      button('Send again', 'button', async () => {
        show(await apiJson('POST', '/api/admin/safety-contact/send-again'));
        toast('The code is on its way', 'success');
      }),
    ]);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      busy(confirm, async () => {
        show(await apiJson('POST', '/api/admin/safety-contact/confirm', { code: code.value }));
        toast('The address is confirmed', 'success');
      });
    });
    box([el('span', { text }), form]);
  }

  async function load() {
    try {
      show(await apiJson('GET', '/api/admin/safety-contact'));
    } catch (err) {
      clear(banner);
      box([
        el('span', { text: 'Could not check who hears about reports of harm at home: ' + err.message }),
        button('Check again', 'button', load),
      ]);
    }
  }

  load();
  return banner;
}
