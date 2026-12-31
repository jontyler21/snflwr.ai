// app.js — Dashboard entry point
// Boots on DOMContentLoaded; owns auth guard, router, nav shell, and view dispatch.

import { setUnauthorizedHandler, apiRequest } from './core/api.js';
import { isAuthenticated, clearSession, getEmail } from './core/session.js';
import { parseRoute } from './core/router.js';
import { renderNav, setNavActive, setNavSafetyBadge } from './components/nav.js';
import { closeModals } from './components/modal.js';
import { renderDisclosureFooter } from './components/disclosures.js';
import { announce, keepPlace, prepareAnnouncements, setPageTitle } from './core/a11y.js';
import { el } from './core/dom.js';

import { render as renderAccountDeleted } from './views/accountDeleted.js';
import { render as renderLogin } from './views/login.js';
import { render as renderOverview } from './views/overview.js';
import { render as renderSafety } from './views/safety.js';
import { render as renderActivity } from './views/activity.js';
import { render as renderChildren } from './views/children.js';
import { render as renderVault } from './views/vault.js';
import { render as renderSettings } from './views/settings.js';

const VIEW_MAP = {
  overview: renderOverview,
  safety: renderSafety,
  activity: renderActivity,
  children: renderChildren,
  vault: renderVault,
  settings: renderSettings,
};

const SITE = 'snflwr.ai Parent Dashboard';
const PAGE_NAMES = {
  overview: 'Overview',
  safety: 'Safety',
  activity: 'Activity',
  children: 'Children',
  vault: 'Study Vault',
  settings: 'Settings',
};

let navMounted = false;
let mainEl = null;
let currentNavWrapper = null;

// ── Auth ──────────────────────────────────────────────────────────────────────

function logout() {
  // Also called when the server has refused the session. Asking again without one would
  // be refused too, and end up here for ever.
  if (isAuthenticated()) apiRequest('POST', '/api/auth/logout').catch(() => {});
  leaveDashboard();
  showLogin();
}

function leaveDashboard() {
  clearSession();
  closeModals({ all: true });
  navMounted = false;
  mainEl = null;
  currentNavWrapper = null;
  // Clear hash so signing back in to #/overview always triggers a clean transition.
  if (location.hash) {
    history.replaceState(null, '', location.pathname + location.search);
  }
}

function showLogin() {
  const appEl = document.getElementById('app');
  if (!appEl) return;
  appEl.textContent = '';
  setPageTitle('Sign In', SITE);
  renderLogin(appEl);
}

// ── Navigation ────────────────────────────────────────────────────────────────

function onNavigate(view) {
  const target = '#/' + view;
  if (location.hash === target) {
    handleRoute();
  } else {
    location.hash = target;
  }
}

function appendSidebarFooter(sidebar) {
  const sidebarFooter = el('div', { class: 'sidebar-footer' }, [
    el('div', { class: 'user-info', text: getEmail() }),
    el('button', { class: 'btn-logout', type: 'button', text: 'Sign Out' }),
  ]);
  sidebarFooter.querySelector('.btn-logout').addEventListener('click', logout);
  sidebar.appendChild(sidebarFooter);
}

function mountShell(initialView) {
  const appEl = document.getElementById('app');
  if (!appEl) return;
  appEl.textContent = '';

  const skipLink = el('a', {
    class: 'skip-link',
    href: '#main-content',
    text: 'Skip to main content',
  });
  // The page address is the router's, so following the link natively would load
  // Overview. Move focus instead.
  skipLink.addEventListener('click', (e) => {
    e.preventDefault();
    mainEl.focus();
  });
  appEl.appendChild(skipLink);

  const layout = el('div', { class: 'layout' });

  currentNavWrapper = renderNav(initialView, onNavigate);
  layout.appendChild(currentNavWrapper);

  // Main column holds the routed content and the persistent disclosure footer
  // so desktop layout never pushes the footer outside the main pane.
  const mainCol = el('div', { class: 'main-column' });
  mainEl = el('main', { class: 'main', id: 'main-content', tabindex: '-1' });
  mainCol.appendChild(mainEl);
  mainCol.appendChild(renderDisclosureFooter());
  layout.appendChild(mainCol);

  appEl.appendChild(layout);

  const sidebar = layout.querySelector('.sidebar');
  if (sidebar) appendSidebarFooter(sidebar);

  navMounted = true;
}

function updateNav(view) {
  // Update active class and aria-current IN PLACE so keyboard focus is preserved.
  setNavActive(currentNavWrapper, view);
}

// ── Route handler ─────────────────────────────────────────────────────────────

async function handleRoute() {
  if (!isAuthenticated()) {
    showLogin();
    return;
  }

  closeModals();
  const { view, params } = parseRoute(location.hash);

  if (!navMounted) {
    mountShell(view);
  } else {
    updateNav(view);
  }

  if (!mainEl) return;

  const pageName = PAGE_NAMES[view] || PAGE_NAMES.overview;
  setPageTitle(pageName, SITE);

  // Each visit gets its own pane. A view that is still loading when the parent
  // moves on finishes into its own detached pane, not over the page now shown.
  const pane = el('div');
  mainEl.replaceChildren(pane);
  pane.appendChild(
    el('div', { class: 'loading' }, [
      el('span', { class: 'spinner' }),
      document.createTextNode(' Loading...'),
    ])
  );

  const viewFn = VIEW_MAP[view] || renderOverview;

  try {
    await viewFn(pane, params);
    // The browser loads no new page here, so nothing else tells that it changed.
    if (pane.isConnected) announce(pageName + ' page');
  } catch (err) {
    pane.textContent = '';
    pane.appendChild(
      el('div', {
        class: 'msg-error',
        role: 'alert',
        text: 'Failed to load view: ' + (err.message || String(err)),
      })
    );
  }
}

// ── Boot ──────────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  prepareAnnouncements();
  keepPlace();
  setUnauthorizedHandler(logout);

  document.addEventListener('sf:logout', (e) => {
    e.stopPropagation();
    logout();
  });

  // Fired by components/deleteAccount.js. The session went with the account.
  document.addEventListener('sf:account-deleted', (e) => {
    leaveDashboard();
    setPageTitle('Account Deleted', SITE);
    const appEl = document.getElementById('app');
    if (appEl) renderAccountDeleted(appEl, e.detail.lines, showLogin);
  });

  // Fired by views/login.js after setSession() — guarantees transition even if
  // location.hash was already '#/overview'.
  document.addEventListener('sf:login', (e) => {
    e.stopPropagation();
    if (location.hash === '#/overview') {
      handleRoute();
    } else {
      location.hash = '#/overview';
    }
  });

  // Views update the live pending-alerts count in the sidebar/mobile nav.
  // They dispatch it on window, and window events never reach document listeners.
  window.addEventListener('sf:alerts-count', (e) => {
    if (e && e.detail && typeof e.detail.count === 'number') {
      setNavSafetyBadge(currentNavWrapper, e.detail.count);
    }
  });

  window.addEventListener('hashchange', handleRoute);

  if (!isAuthenticated()) {
    showLogin();
  } else {
    handleRoute();
  }
});
