// components/safetySetup.js
//
// The "your child is now protected" moment. Shown immediately after a child
// profile is created (views/children.js) or when completing COPPA consent from
// Overview / Children cards. Closes two real launch steps:
//   1. confirms WHERE crisis alerts reach the parent (live stored notification_email), and
//   2. for under-13 children, kicks off verifiable parental consent (COPPA) via
//      POST /api/parental-consent/request — the real email flow, not a checkbox.
//
// No innerHTML / raw html anywhere — everything is built with the el() helper
// and safe DOM construction, matching this codebase's strict XSS posture.

import { apiRequest } from '../core/api.js';
import { el } from '../core/dom.js';
import { getEmail } from '../core/session.js';
import { setupCommand } from '../core/setupCommand.js';
import { askedAgainText } from './chatLogin.js';

const SVG_NS = 'http://www.w3.org/2000/svg';

const ALERT_TRIGGERS = [
  { sev: 'crisis', label: 'Self-harm or crisis', note: 'You are notified immediately, with 988 resources.' },
  { sev: 'attention', label: 'Bullying or violence', note: 'Flagged for your review on the dashboard.' },
  { sev: 'attention', label: 'Age-inappropriate content', note: 'Blocked, then surfaced to you.' },
];

// The same words for every family. They must not hint at whether a report was made.
export const HELD_BACK_TEXT =
  'Not every report reaches you. If a child writes that a parent, grandparent or another adult at ' +
  'home may be hurting them, or it is unclear who did, snflwr.ai leaves it out of this account, because ' +
  'telling could put a child at risk. That includes about half of the reports about other people, ' +
  'such as a coach or an uncle. The child sees help lines. This is the same for every family.';

export function maskEmail(email) {
  const [user, domain] = String(email || '').split('@');
  if (!user || !domain) return email || '';
  const head = user.length <= 2 ? user[0] : user.slice(0, 2);
  return `${head}${'•'.repeat(Math.max(1, user.length - 2))}@${domain}`;
}

/** Where alerts go, or why they cannot be sent yet. */
export function emailNote(email, emailReady) {
  if (!email) return 'No email on file — add one in Settings.';
  if (!emailReady) {
    return 'The computer that runs snflwr.ai cannot send email yet (it is not set up). Alerts still appear in this dashboard.';
  }
  return maskEmail(email);
}

/** Where to open the link of the email. Many parents read their email on a phone. */
export function linkNote(account) {
  if (account && account.links_open_only_here) {
    return ' The link opens only on the computer that runs snflwr.ai, so read the email there.';
  }
  if (account && account.links_open_only_at_home) {
    return ' The link opens only at home, on a device that has been set up for snflwr.ai, such as this one.';
  }
  return '';
}

/** What the parent of an under-13 child has to do next. */
export function consentNote({ childName, email, emailReady, account }) {
  if (!emailReady) {
    return (
      `${childName} is under 13, so we need your consent by email, and email is not set up on the ` +
      'computer that runs snflwr.ai. Set up email there (on a home server, run ' +
      `${setupCommand(account)} --setup-email), then come back to this step. ${childName} can chat once you have confirmed.`
    );
  }
  return (
    `Because ${childName} is under 13, COPPA requires your verifiable consent before they can chat. ` +
    `Click below to email the consent form${email ? ' to ' + maskEmail(email) : ''}.${linkNote(account)} ` +
    `After you confirm, make ${childName}'s chat login on the Children page.`
  );
}

function svg(viewBox, className) {
  const node = document.createElementNS(SVG_NS, 'svg');
  node.setAttribute('viewBox', viewBox);
  node.setAttribute('fill', 'none');
  node.setAttribute('aria-hidden', 'true');
  if (className) node.setAttribute('class', className);
  return node;
}
function path(d, attrs = {}) {
  const p = document.createElementNS(SVG_NS, 'path');
  p.setAttribute('d', d);
  for (const [k, v] of Object.entries(attrs)) p.setAttribute(k, v);
  return p;
}
function shieldSvg() {
  const s = svg('0 0 24 24', 'sfx-shield-svg');
  s.appendChild(path('M12 2.5 4.5 5.6v5.2c0 4.4 3 8.5 7.5 9.7 4.5-1.2 7.5-5.3 7.5-9.7V5.6L12 2.5Z', {
    fill: 'currentColor', 'fill-opacity': '0.12', stroke: 'currentColor', 'stroke-width': '1.5',
  }));
  s.appendChild(path('M8.6 12.2l2.3 2.3 4.5-4.7', {
    class: 'sfx-shield-check', stroke: 'currentColor', 'stroke-width': '2',
    'stroke-linecap': 'round', 'stroke-linejoin': 'round',
  }));
  return s;
}
function mailIcon() {
  const s = svg('0 0 24 24', 'sfx-ic');
  const r = document.createElementNS(SVG_NS, 'rect');
  Object.entries({
    x: '3', y: '5', width: '18', height: '14', rx: '2.5',
    stroke: 'currentColor', 'stroke-width': '1.7',
  }).forEach(([k, v]) => r.setAttribute(k, v));
  s.appendChild(r);
  s.appendChild(path('m4 7 8 6 8-6', { stroke: 'currentColor', 'stroke-width': '1.7', 'stroke-linecap': 'round' }));
  return s;
}
function checkIcon() {
  const s = svg('0 0 24 24', 'sfx-mini-check');
  s.appendChild(path('m5 12.5 4 4 10-10', {
    stroke: 'currentColor', 'stroke-width': '2.2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
  }));
  return s;
}

/**
 * Show the safety-notification and COPPA consent setup modal.
 * @param {object} opts
 * @param {object} opts.profile  the create-profile response or profile object
 * @param {function} opts.onDone called when the parent finishes the step
 */
export function showSafetySetup({ profile, onDone }) {
  const previouslyFocused = document.activeElement;
  const av = (profile && profile.age_verification) || {};
  const childName = (profile && profile.name) || 'your child';
  const profileId = profile && profile.profile_id;
  const childAge = av.age != null ? av.age : (profile && profile.age);
  const underThirteen =
    !!av.is_under_13 ||
    !!av.requires_consent ||
    (typeof childAge === 'number' && childAge < 13 && !profile.parental_consent_verified);

  let activeEmail = getEmail() || '';
  let emailReady = true; // until the server says otherwise
  let account = null;

  const overlay = el('div', { class: 'modal-overlay sfx-overlay' });
  const modal = el('div', {
    class: 'modal sfx-modal',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'sfx-title',
  });

  function trapTab(e) {
    if (e.key !== 'Tab') return;
    const focusables = Array.from(
      modal.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])')
    );
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  const close = (completed) => {
    document.removeEventListener('keydown', onKey);
    overlay.remove();
    if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
      previouslyFocused.focus();
    }
    if (completed && typeof onDone === 'function') onDone();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      close(true);
    } else {
      trapTab(e);
    }
  };
  document.addEventListener('keydown', onKey);

  // ---- Close button (explicit escape affordance) ---------------------------
  const closeBtn = el('button', {
    class: 'btn-icon sfx-close',
    type: 'button',
    'aria-label': 'Close',
    text: '×',
  });
  closeBtn.addEventListener('click', () => close(true));
  modal.appendChild(closeBtn);

  // ---- Hero ----------------------------------------------------------------
  const hero = el('div', { class: 'sfx-hero' });
  const badge = el('div', { class: 'sfx-shield' });
  badge.appendChild(shieldSvg());
  hero.appendChild(badge);
  hero.appendChild(el('p', {
    class: 'sfx-eyebrow',
    text: underThirteen
      ? 'COPPA Parental Consent'
      : (profile && profile.age_verification ? 'Profile created' : 'Safety & alerts'),
  }));
  hero.appendChild(el('h3', {
    id: 'sfx-title',
    class: 'sfx-title',
    text: underThirteen
      ? `Complete consent for ${childName}`
      : `${childName} is protected`,
  }));
  const subEl = el('p', {
    class: 'sfx-sub',
    text: underThirteen
      ? askedAgainText(profile) || `${childName}'s profile is saved, and safety filtering is ready. Send yourself the consent email to open the chat.`
      : 'Every message is checked by the safety pipeline. Confirm where we reach you if something needs your attention.',
  });
  hero.appendChild(subEl);
  modal.appendChild(hero);

  const body = el('div', { class: 'sfx-body' });

  // ---- Row 1: notification email (live-updated from /api/auth/account) -----
  const emailRow = el('div', { class: 'sfx-row', 'data-reveal': '1' });
  const emailIcon = el('div', { class: 'sfx-row-icon sfx-ic-safe' });
  emailIcon.appendChild(mailIcon());
  emailRow.appendChild(emailIcon);
  const emailMain = el('div', { class: 'sfx-row-main' });
  const emailTitleEl = el('div', { class: 'sfx-row-title', text: 'Alerts & consent links reach you here' });
  emailMain.appendChild(emailTitleEl);
  const emailNoteEl = el('div', {
    class: 'sfx-row-note',
    text: emailNote(activeEmail, emailReady),
  });
  emailMain.appendChild(emailNoteEl);
  emailRow.appendChild(emailMain);
  body.appendChild(emailRow);

  // ---- Row 2: transparency -------------------------------------------------
  const triggers = el('div', { class: 'sfx-triggers', 'data-reveal': '2' });
  triggers.appendChild(el('div', { class: 'sfx-triggers-head', text: "What we'll tell you about" }));
  ALERT_TRIGGERS.forEach((t) => {
    const chip = el('div', { class: `sfx-trigger sfx-sev-${t.sev}` });
    chip.appendChild(el('span', { class: 'sfx-dot' }));
    const tx = el('div', { class: 'sfx-trigger-text' });
    tx.appendChild(el('span', { class: 'sfx-trigger-label', text: t.label }));
    tx.appendChild(el('span', { class: 'sfx-trigger-note', text: t.note }));
    chip.appendChild(tx);
    triggers.appendChild(chip);
  });
  triggers.appendChild(el('p', { class: 'sfx-held-back', text: HELD_BACK_TEXT }));
  body.appendChild(triggers);

  // ---- Row 3: COPPA consent (under-13 only) --------------------------------
  let consentNoteEl = null;
  let sendBtn = null;
  let doneBtn = null;
  if (underThirteen) {
    const consent = el('div', { class: 'sfx-consent', 'data-reveal': '3' });
    consent.appendChild(el('div', { class: 'sfx-consent-head', text: askedAgainText(profile) ? 'Read what is new, then consent' : 'One more step — parental consent' }));
    consentNoteEl = el('div', {
      class: 'sfx-consent-note',
      text: consentNote({ childName, email: activeEmail, emailReady }),
    });
    consent.appendChild(consentNoteEl);
    const learn = el('div', { class: 'sfx-legal' });
    learn.appendChild(el('a', {
      class: 'sfx-legal-link',
      href: 'https://www.ftc.gov/legal-library/browse/rules/childrens-online-privacy-protection-rule-coppa',
      target: '_blank',
      rel: 'noopener noreferrer',
      text: 'What COPPA requires ↗',
    }));
    consent.appendChild(learn);
    const statusEl = el('div', { class: 'sfx-consent-status', role: 'status' });
    sendBtn = el('button', { class: 'btn btn-primary sfx-consent-btn', type: 'button', text: 'Send consent email' });
    sendBtn.addEventListener('click', () => {
      if (!activeEmail) {
        statusEl.className = 'sfx-consent-status is-err';
        statusEl.replaceChildren(el('span', {
          text: 'No notification email on file — add one in Settings first.',
        }));
        return;
      }
      sendBtn.disabled = true;
      sendBtn.textContent = 'Sending…';
      statusEl.className = 'sfx-consent-status';
      statusEl.replaceChildren();
      apiRequest('POST', '/api/parental-consent/request', {
        profile_id: profileId,
        parent_email: activeEmail,
      })
        .then(() => {
          consent.classList.add('is-sent');
          statusEl.className = 'sfx-consent-status is-ok';
          statusEl.replaceChildren(
            checkIcon(),
            el('span', { text: `Consent link sent to ${maskEmail(activeEmail)}. Open it to activate ${childName}.${linkNote(account)}` }),
          );
          sendBtn.textContent = 'Resend consent email';
          sendBtn.disabled = false;
          if (doneBtn) doneBtn.textContent = 'Done — I’ll check my inbox';
        })
        .catch((err) => {
          statusEl.className = 'sfx-consent-status is-err';
          statusEl.replaceChildren(el('span', {
            text: (err && (err.detail || err.message)) ||
              'Could not send — check the email in Settings and try again.',
          }));
          sendBtn.textContent = 'Try again';
          sendBtn.disabled = false;
        });
    });
    consent.appendChild(sendBtn);
    consent.appendChild(statusEl);
    body.appendChild(consent);
  }

  // Pull stored notification_email from server so email changes in Settings are honored.
  apiRequest('GET', '/api/auth/account')
    .then((acct) => {
      account = acct;
      const stored = acct && (acct.notification_email || acct.sign_in_email);
      if (stored) activeEmail = stored;
      emailReady = !(acct && acct.email_ready === false);
      emailNoteEl.textContent = emailNote(activeEmail, emailReady);
      if (!emailReady) {
        emailTitleEl.textContent = 'Email is not set up yet';
        subEl.textContent = underThirteen
          ? `${childName}'s profile is saved, but chat stays closed until you consent by email.`
          : 'Every message is checked by the safety pipeline. Check this dashboard for alerts until email is set up.';
      }
      if (consentNoteEl) {
        consentNoteEl.textContent = consentNote({ childName, email: activeEmail, emailReady, account: acct });
        if (!emailReady) {
          sendBtn.remove(); // it could only fail
          doneBtn.focus({ preventScroll: true });
        }
      }
    })
    .catch(() => { /* keep session fallback */ });

  modal.appendChild(body);

  // ---- Footer --------------------------------------------------------------
  const footer = el('div', { class: 'sfx-footer' });
  doneBtn = el('button', {
    class: underThirteen ? 'btn btn-outline sfx-done' : 'btn btn-primary sfx-done',
    type: 'button',
    text: underThirteen ? 'I’ll finish later' : "Done — we're set",
  });
  doneBtn.addEventListener('click', () => close(true));
  footer.appendChild(doneBtn);
  modal.appendChild(footer);

  overlay.appendChild(modal);
  overlay.addEventListener('click', (e) => { if (e.target === overlay) close(true); });
  document.body.appendChild(overlay);

  requestAnimationFrame(() => modal.classList.add('is-in'));
  const primaryFocus = modal.querySelector('.sfx-consent-btn') || doneBtn;
  // On a phone the button is below the screen. The dialog has to open at its heading.
  primaryFocus.focus({ preventScroll: true });
}
