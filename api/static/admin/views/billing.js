// views/billing.js — Admin Billing view (strict CSP, preserves all #billing-* E2E contracts).

import { api } from '../core/api.js';
import { clear, el, loadingEl } from '../core/dom.js';
import { pointToField } from '/dashboard/static/core/a11y.js';
import { toast } from '../components/toast.js';

function billingStateCopy(s) {
  switch (s) {
    case 'active': return { cls: 'msg-success', title: 'Subscription active' };
    case 'trialing': return { cls: 'msg-success', title: 'Free trial active' };
    case 'grace': return { cls: 'msg-warning', title: 'Payment issue — access continues for now' };
    case 'expired': return { cls: 'msg-error', title: 'Subscription expired' };
    default: return { cls: 'msg', title: 'No active subscription' };
  }
}

async function openUrlFromEndpoint(path, btn) {
  if (btn) btn.disabled = true;
  try {
    const res = await api('GET', path);
    const data = await res.json();
    if (data && data.url) {
      window.open(data.url, '_blank', 'noopener,noreferrer');
    } else {
      toast('Not configured yet — ask the operator.', 'error');
    }
  } catch (_) {
    toast("Couldn't reach billing. Try again.", 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderNotConfigured(main) {
  clear(main);
  main.appendChild(
    el('div', { id: 'billing-view' }, [
      el('div', { class: 'page-header' }, [el('h2', { text: 'Billing' })]),
      el('div', { class: 'card billing-card msg' }, [
        el('div', {
          id: 'billing-status',
          class: 'billing-status-title',
          text: "Billing isn't set up on this server yet.",
        }),
        el('div', {
          class: 'billing-meta',
          text: 'A subscription becomes available once the operator configures the license server.',
        }),
      ]),
    ])
  );
}

export async function renderBilling(main) {
  clear(main);
  main.appendChild(loadingEl('Loading billing status…'));

  let data = null;
  try {
    const res = await api('GET', '/api/billing/status');
    if (res.status === 503) {
      renderNotConfigured(main);
      return;
    }
    if (!res.ok) throw new Error('Status ' + res.status);
    data = await res.json();
  } catch (_) {
    clear(main);
    const retryBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Retry' });
    retryBtn.addEventListener('click', () => renderBilling(main));
    main.appendChild(
      el('div', { id: 'billing-view' }, [
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: "Couldn't load billing status." }),
          retryBtn,
        ]),
      ])
    );
    return;
  }

  if (!data || data.configured === false) {
    renderNotConfigured(main);
    return;
  }

  const state = data.state || 'unlicensed';
  const copy = billingStateCopy(state);

  const statusCardChildren = [
    el('div', { id: 'billing-status', class: 'billing-status-title', text: copy.title }),
  ];
  if (data.plan) {
    statusCardChildren.push(el('div', { class: 'billing-meta', text: 'Plan: ' + data.plan }));
  }
  if (data.exp) {
    const when = new Date(data.exp * 1000).toLocaleDateString();
    statusCardChildren.push(el('div', { class: 'billing-meta', text: 'Renews/expires: ' + when }));
  }

  const actionsEl = el('div', { class: 'billing-actions' });

  const makeSubscribeBtn = () => {
    const btn = el('button', {
      class: 'btn btn-primary',
      id: 'billing-subscribe',
      type: 'button',
      text: 'Subscribe / Start free trial',
    });
    btn.addEventListener('click', () => openUrlFromEndpoint('/api/billing/checkout-url', btn));
    return btn;
  };

  const makeManageBtn = () => {
    const btn = el('button', {
      class: 'btn btn-outline',
      id: 'billing-manage',
      type: 'button',
      text: 'Manage subscription',
    });
    btn.addEventListener('click', () => openUrlFromEndpoint('/api/billing/portal-url', btn));
    return btn;
  };

  if (state === 'active' || state === 'trialing') {
    actionsEl.appendChild(makeManageBtn());
  } else if (state === 'grace') {
    actionsEl.appendChild(makeManageBtn());
    actionsEl.appendChild(makeSubscribeBtn());
  } else {
    actionsEl.appendChild(makeSubscribeBtn());

    const emailInput = el('input', {
      type: 'email',
      id: 'billing-signin-email',
      placeholder: 'billing email',
      'aria-label': 'Billing email',
      autocomplete: 'email',
    });
    const startBtn = el('button', {
      class: 'btn btn-outline',
      id: 'billing-signin-start',
      type: 'button',
      text: 'Send code',
    });
    const codeInput = el('input', {
      type: 'text',
      id: 'billing-signin-code',
      placeholder: '6-digit code',
      'aria-label': '6-digit code',
      autocomplete: 'one-time-code',
      inputmode: 'numeric',
    });
    const verifyBtn = el('button', {
      class: 'btn btn-primary',
      id: 'billing-signin-verify',
      type: 'button',
      text: 'Verify',
    });
    const codeRow = el('div', { class: 'billing-code-row', id: 'billing-code-row', hidden: true }, [
      codeInput,
      verifyBtn,
    ]);
    const errDiv = el('div', { class: 'msg msg-error', id: 'billing-signin-error', role: 'alert', hidden: true });

    const showBillingErr = (msg, input) => {
      errDiv.textContent = msg;
      errDiv.hidden = false;
      if (input) pointToField(input, errDiv);
    };

    startBtn.addEventListener('click', async () => {
      const email = emailInput.value.trim();
      if (!email) { showBillingErr('Enter your billing email.', emailInput); return; }
      errDiv.hidden = true;
      startBtn.disabled = true;
      startBtn.textContent = 'Sending…';
      try {
        const res = await api('POST', '/api/billing/signin/start', { email });
        if (!res.ok) {
          const d = await res.json().catch(() => ({}));
          showBillingErr(d.detail || 'Could not send code.');
        } else {
          codeRow.hidden = false;
          codeInput.focus();
        }
      } catch (_) {
        showBillingErr('Could not reach billing service.');
      } finally {
        startBtn.disabled = false;
        startBtn.textContent = 'Send code';
      }
    });

    verifyBtn.addEventListener('click', async () => {
      const email = emailInput.value.trim();
      const code = codeInput.value.trim();
      if (!code) { showBillingErr('Enter the 6-digit code.', codeInput); return; }
      errDiv.hidden = true;
      verifyBtn.disabled = true;
      verifyBtn.textContent = 'Verifying…';
      try {
        const res = await api('POST', '/api/billing/signin/verify', { email, code });
        const d = await res.json().catch(() => ({}));
        if (!res.ok) {
          showBillingErr(d.detail || 'Invalid or expired code.');
          verifyBtn.disabled = false;
          verifyBtn.textContent = 'Verify';
          return;
        }
        toast('Subscription linked', 'success');
        await renderBilling(main);
      } catch (_) {
        showBillingErr('Could not verify code.');
        verifyBtn.disabled = false;
        verifyBtn.textContent = 'Verify';
      }
    });

    actionsEl.appendChild(
      el('div', { class: 'billing-signin' }, [
        el('div', {
          class: 'billing-signin-label',
          text: 'Already subscribed? Sign in to link this device:',
        }),
        el('div', { class: 'billing-signin-row' }, [emailInput, startBtn]),
        codeRow,
        errDiv,
      ])
    );
  }

  clear(main);
  main.appendChild(
    el('div', { id: 'billing-view' }, [
      el('div', { class: 'page-header' }, [
        el('h2', { text: 'Billing' }),
        el('p', { class: 'page-desc', text: 'Manage your snflwr.ai subscription.' }),
      ]),
      el('div', { class: 'card billing-card ' + copy.cls }, statusCardChildren),
      actionsEl,
    ])
  );
}
