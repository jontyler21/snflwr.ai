/**
 * nav.js — Responsive navigation component.
 *
 * Renders:
 *   - .sidebar > .sidebar-header + nav on >=768 px
 *   - .nav-bottom for mobile
 * Supports in-place active-state updates (`setNavActive`) so keyboard focus
 * is preserved across route changes, plus live safety alert badges.
 */

import { el } from '../core/dom.js';

const NAV_ITEMS = [
  { view: 'overview', icon: '🏠', label: 'Overview' },
  { view: 'safety', icon: '🛡️', label: 'Safety' },
  { view: 'activity', icon: '📊', label: 'Activity' },
  { view: 'children', icon: '👦', label: 'Children' },
  { view: 'vault', icon: '📓', label: 'Study Vault' },
  { view: 'settings', icon: '⚙️', label: 'Settings' },
];

function buildItems(currentView, onNavigate, mobile) {
  return NAV_ITEMS.map(({ view, icon, label }) => {
    const isActive = view === currentView;

    const btnAttrs = {
      class: 'nav-item' + (isActive ? ' active' : ''),
      type: 'button',
      'data-view': view,
    };
    if (isActive) {
      btnAttrs['aria-current'] = 'page';
    }

    const iconEl = el('span', { class: 'nav-icon', 'aria-hidden': 'true' }, [icon]);
    const labelEl = mobile
      ? el('span', { class: 'nav-text' }, [label])
      : el('span', {}, [label]);

    const children = [iconEl, labelEl];
    if (view === 'safety') {
      const badge = el('span', {
        class: 'nav-badge is-hidden',
        'data-safety-badge': 'true',
        'aria-label': '0 pending safety alerts',
        text: '0',
      });
      children.push(badge);
    }

    const btn = el('button', btnAttrs, children);
    btn.addEventListener('click', () => onNavigate(view));
    return btn;
  });
}

export function setNavActive(wrapper, currentView) {
  if (!wrapper) return;
  wrapper.querySelectorAll('.nav-item[data-view]').forEach((btn) => {
    const active = btn.getAttribute('data-view') === currentView;
    btn.classList.toggle('active', active);
    if (active) {
      btn.setAttribute('aria-current', 'page');
    } else {
      btn.removeAttribute('aria-current');
    }
  });
}

export function setNavSafetyBadge(wrapper, count) {
  if (!wrapper) return;
  const n = Math.max(0, Number(count) || 0);
  wrapper.querySelectorAll('[data-safety-badge]').forEach((badge) => {
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.setAttribute(
      'aria-label',
      n === 1 ? '1 pending safety alert' : n + ' pending safety alerts'
    );
    badge.classList.toggle('is-hidden', n === 0);
  });
}

export function renderNav(currentView, onNavigate) {
  const brandIcon = el('img', {
    src: '/dashboard/static/icon.png',
    alt: '',
    'aria-hidden': 'true',
    class: 'sidebar-logo',
  });
  const brandText = el('div', { class: 'sidebar-brand-text' }, [
    el('h1', { text: 'snflwr.ai' }),
    el('p', { text: 'Parent Portal' }),
  ]);
  const sidebarHeader = el('div', { class: 'sidebar-header' }, [brandIcon, brandText]);

  const sidebarNav = el('nav', { 'aria-label': 'Main navigation' }, [
    el('div', { class: 'sidebar-nav' }, buildItems(currentView, onNavigate, false)),
  ]);
  const sidebar = el('aside', { class: 'sidebar' }, [sidebarHeader, sidebarNav]);

  const bottomNav = el(
    'nav',
    {
      class: 'nav-bottom',
      'aria-label': 'Mobile navigation',
    },
    buildItems(currentView, onNavigate, true)
  );

  return el('div', { class: 'nav-wrapper' }, [sidebar, bottomNav]);
}
