// views/overview.js — Admin Dashboard Overview view.

import { apiJson } from '../core/api.js';
import { clear, el, loadingEl } from '../core/dom.js';

function statCard({ accent, icon, value, label, onClick }) {
  const card = el(
    onClick ? 'button' : 'div',
    {
      class: 'stat-card accent-' + accent + (onClick ? ' stat-card-btn' : ''),
      type: onClick ? 'button' : null,
    },
    [
      el('div', { class: 'stat-icon', 'aria-hidden': 'true', text: icon }),
      el('div', { class: 'stat-value', text: String(value != null ? value : 0) }),
      el('div', { class: 'stat-label', text: label }),
    ]
  );
  if (onClick) card.addEventListener('click', onClick);
  return card;
}

function quickLink({ bg, icon, title, sub, onClick }) {
  const btn = el('button', { class: 'quick-link', type: 'button' }, [
    el('div', { class: 'ql-icon bg-' + bg, 'aria-hidden': 'true', text: icon }),
    el('div', {}, [
      el('div', { class: 'ql-text', text: title }),
      el('div', { class: 'ql-sub', text: sub }),
    ]),
  ]);
  btn.addEventListener('click', onClick);
  return btn;
}

export async function renderOverview(main, { navigate, onStatsLoaded }) {
  clear(main);
  main.appendChild(loadingEl('Loading dashboard…'));

  let stats = {};
  try {
    stats = (await apiJson('GET', '/api/admin/stats')) || {};
  } catch (err) {
    clear(main);
    const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
    retryBtn.addEventListener('click', () => renderOverview(main, { navigate, onStatsLoaded }));
    main.appendChild(
      el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
        el('span', { text: 'Failed to load dashboard stats: ' + err.message }),
        retryBtn,
      ])
    );
    return;
  }

  if (typeof onStatsLoaded === 'function') onStatsLoaded(stats);
  clear(main);

  main.appendChild(
    el('div', { class: 'page-header' }, [
      el('h2', { text: 'Admin Overview' }),
      el('p', { class: 'page-desc', text: 'System health, families, and safety monitoring' }),
    ])
  );

  main.appendChild(
    el('div', { class: 'stat-grid' }, [
      statCard({ accent: 'amber', icon: '👥', value: stats.total_parents, label: 'Parent Accounts', onClick: () => navigate('users') }),
      statCard({ accent: 'emerald', icon: '🎓', value: stats.active_children, label: 'Active Students', onClick: () => navigate('students') }),
      statCard({ accent: 'red', icon: '🛡️', value: stats.pending_alerts, label: 'Pending Alerts', onClick: () => navigate('safety') }),
      statCard({ accent: 'blue', icon: '📈', value: stats.recent_sessions, label: 'Sessions (7d)', onClick: () => navigate('activity') }),
      statCard({ accent: 'violet', icon: '📋', value: stats.total_incidents, label: 'Total Incidents', onClick: () => navigate('safety') }),
    ])
  );

  const actionsGrid = el('div', { class: 'quick-grid' }, [
    quickLink({
      bg: 'amber', icon: '🏠', title: 'Manage Parents & Families',
      sub: 'Provision families or add parent accounts',
      onClick: () => navigate('users'),
    }),
    quickLink({
      bg: 'emerald', icon: '🎓', title: 'Manage Students',
      sub: 'Add students, bulk import rosters, verify COPPA',
      onClick: () => navigate('students'),
    }),
    quickLink({
      bg: 'red', icon: '🛡️', title: 'Review Safety Alerts',
      sub: stats.pending_alerts
        ? `${stats.pending_alerts} pending ${stats.pending_alerts === 1 ? 'alert' : 'alerts'}`
        : 'All caught up',
      onClick: () => navigate('safety'),
    }),
    quickLink({
      bg: 'violet', icon: '🔎', title: 'False Positives',
      sub: 'Review parent & educator block appeals',
      onClick: () => navigate('false-positives'),
    }),
    quickLink({
      bg: 'blue', icon: '🔒', title: 'System Audit Log',
      sub: 'Inspect administrative and security events',
      onClick: () => navigate('audit'),
    }),
  ]);

  main.appendChild(
    el('div', { class: 'card' }, [
      el('div', { class: 'card-header' }, [el('h3', { text: 'Quick Actions' })]),
      el('div', { class: 'card-body' }, [actionsGrid]),
    ])
  );
}
