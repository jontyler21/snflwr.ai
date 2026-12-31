// app.js — Admin Dashboard SPA entry point with hash routing and strict CSP.

import { api, session } from './core/api.js';
import { clear, el } from './core/dom.js';
import { announce, keepPlace, prepareAnnouncements, setPageTitle } from '/dashboard/static/core/a11y.js';
import { renderLogin } from './views/login.js';
import { renderOverview } from './views/overview.js';
import { renderUsers } from './views/users.js';
import { renderStudents } from './views/students.js';
import { renderSafety } from './views/safety.js';
import { renderFalsePositives } from './views/falsePositives.js';
import { renderActivity } from './views/activity.js';
import { renderAudit } from './views/audit.js';
import { renderBilling } from './views/billing.js';
import { renderPolicy } from './views/policy.js';
import { renderUpdates } from './views/updates.js';

const VIEWS = {
  overview: renderOverview,
  users: renderUsers,
  students: renderStudents,
  safety: renderSafety,
  'false-positives': renderFalsePositives,
  activity: renderActivity,
  audit: renderAudit,
  billing: renderBilling,
  policy: renderPolicy,
  updates: renderUpdates,
};

const NAV_SECTIONS = [
  {
    label: 'Main',
    items: [
      { id: 'overview', icon: '🏠', label: 'Dashboard' },
      { id: 'users', icon: '👥', label: 'Parents' },
      { id: 'students', icon: '🎓', label: 'Students' },
    ],
  },
  {
    label: 'Monitoring',
    items: [
      { id: 'safety', icon: '🛡️', label: 'Safety Alerts', hasBadge: true },
      { id: 'false-positives', icon: '🔎', label: 'False Positives' },
      { id: 'activity', icon: '📈', label: 'Activity Log' },
      { id: 'audit', icon: '🔒', label: 'System Log' },
    ],
  },
  {
    label: 'System',
    items: [
      { id: 'policy', icon: '📄', label: 'Privacy Policy' },
      { id: 'updates', icon: '🔄', label: 'Updates' },
      { id: 'billing', icon: '💳', label: 'Billing' },
    ],
  },
];

const SITE = 'snflwr.ai Admin Dashboard';
const PAGE_NAMES = Object.fromEntries(
  NAV_SECTIONS.flatMap((section) => section.items.map((item) => [item.id, item.label]))
);

const app = document.getElementById('app');
let shellMounted = false;
let mainEl = null;
let safetyBadgeEl = null;

function currentViewFromHash() {
  const raw = String(location.hash || '').replace(/^#\/?/, '').split('?')[0].trim();
  return VIEWS[raw] ? raw : 'overview';
}

function setAlertBadge(count) {
  if (!safetyBadgeEl) return;
  const n = Number(count) || 0;
  safetyBadgeEl.textContent = String(n);
  safetyBadgeEl.setAttribute('aria-label', n === 1 ? '1 pending alert' : n + ' pending alerts');
  safetyBadgeEl.hidden = n <= 0;
}

function updateActiveNav(viewId) {
  document.querySelectorAll('.nav-item[data-v]').forEach((btn) => {
    const isActive = btn.getAttribute('data-v') === viewId;
    btn.classList.toggle('active', isActive);
    if (isActive) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  });
}

function navigate(viewId) {
  const target = VIEWS[viewId] ? viewId : 'overview';
  const nextHash = '#/' + target;
  if (location.hash !== nextHash) {
    location.hash = nextHash;
  } else {
    renderCurrentView();
  }
}

async function logout() {
  if (session.token) {
    api('POST', '/api/auth/logout').catch(() => {});
  }
  session.clear();
  shellMounted = false;
  mainEl = null;
  safetyBadgeEl = null;
  if (location.hash) {
    history.replaceState(null, '', location.pathname);
  }
  renderApp();
}

function mountShell() {
  clear(app);
  const email = session.email || 'Admin';
  const initial = email[0].toUpperCase();

  const skipLink = el('a', {
    class: 'skip-link',
    href: '#main',
    text: 'Skip to main content',
  });

  const nav = el('nav', { class: 'sidebar-nav', 'aria-label': 'Admin navigation' });
  safetyBadgeEl = null;

  NAV_SECTIONS.forEach((sec) => {
    const secEl = el('div', { class: 'nav-section' }, [
      el('div', { class: 'nav-section-label', text: sec.label }),
    ]);
    sec.items.forEach((item) => {
      const children = [
        el('span', { class: 'nav-icon', 'aria-hidden': 'true', text: item.icon }),
        el('span', { class: 'nav-text', text: item.label }),
      ];
      if (item.hasBadge) {
        safetyBadgeEl = el('span', {
          class: 'nav-badge',
          hidden: true,
          text: '0',
        });
        children.push(safetyBadgeEl);
      }
      const btn = el('button', {
        class: 'nav-item',
        type: 'button',
        'data-v': item.id,
        title: item.label,
      }, children);
      btn.addEventListener('click', () => navigate(item.id));
      secEl.appendChild(btn);
    });
    nav.appendChild(secEl);
  });

  const logoutBtn = el('button', {
    class: 'btn-logout',
    id: 'btn-logout',
    type: 'button',
    title: 'Sign Out',
  }, [
    el('span', { class: 'logout-icon', 'aria-hidden': 'true', text: '↪' }),
    el('span', { class: 'logout-text', text: ' Sign Out' }),
  ]);
  logoutBtn.addEventListener('click', logout);

  const sidebar = el('aside', { class: 'sidebar' }, [
    el('div', { class: 'sidebar-brand' }, [
      el('div', { class: 'brand-row' }, [
        el('img', { class: 'brand-icon', src: '/admin/static/icon.png', alt: '' }),
        el('h1', { class: 'brand-name', text: 'snflwr.ai' }),
      ]),
      el('div', { class: 'brand-badge', text: 'Admin Panel' }),
    ]),
    nav,
    el('div', { class: 'sidebar-footer' }, [
      el('div', { class: 'sidebar-user' }, [
        el('div', { class: 'user-avatar', 'aria-hidden': 'true', text: initial }),
        el('span', { class: 'user-email', text: email }),
      ]),
      logoutBtn,
    ]),
  ]);

  mainEl = el('main', { class: 'main', id: 'main', tabindex: '-1' });
  // The page address is the router's, so following the link natively would load
  // Overview. Move focus instead.
  skipLink.addEventListener('click', (e) => {
    e.preventDefault();
    mainEl.focus();
  });
  app.appendChild(skipLink);
  app.appendChild(el('div', { class: 'layout' }, [sidebar, mainEl]));
  shellMounted = true;
}

function showLogin() {
  shellMounted = false;
  setPageTitle('Sign In', SITE);
  renderLogin(app, { onAuthenticated: renderApp });
}

async function renderCurrentView() {
  if (!session.token) {
    showLogin();
    return;
  }
  if (!shellMounted) mountShell();
  const viewId = currentViewFromHash();
  updateActiveNav(viewId);
  setPageTitle(PAGE_NAMES[viewId], SITE);

  // Each visit gets its own pane. A view that is still loading when the admin
  // moves on finishes into its own detached pane, not over the page now shown.
  const pane = el('div');
  mainEl.replaceChildren(pane);

  const viewFn = VIEWS[viewId] || renderOverview;
  await viewFn(pane, {
    navigate,
    onStatsLoaded: (stats) => {
      if (stats && stats.pending_alerts != null) setAlertBadge(stats.pending_alerts);
    },
    onPendingCountChanged: setAlertBadge,
  });
  // The browser loads no new page here, so nothing else tells that it changed.
  if (pane.isConnected) announce(PAGE_NAMES[viewId] + ' page');
}

function renderApp() {
  if (!session.token) {
    showLogin();
    return;
  }
  if (!shellMounted) mountShell();
  renderCurrentView();
}

window.addEventListener('hashchange', () => {
  if (session.token) renderCurrentView();
});

window.addEventListener('sf-admin:expired', showLogin);

prepareAnnouncements();
keepPlace();
renderApp();
