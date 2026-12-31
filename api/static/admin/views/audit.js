// views/audit.js — Admin System Audit Log view with live filtering.

import { apiJson } from '../core/api.js';
import { clear, el, emptyStateEl, fmtTime, loadingEl, tableArea } from '../core/dom.js';
import { announceWhenSettled } from '/dashboard/static/core/a11y.js';

export async function renderAudit(main) {
  let entries = [];
  let searchQuery = '';

  async function load() {
    clear(main);
    main.appendChild(loadingEl('Loading system log…'));
    try {
      const data = await apiJson('GET', '/api/admin/audit-log?limit=100');
      entries = data.entries || [];
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', load);
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load system log: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);
    main.appendChild(
      el('div', { class: 'page-header' }, [
        el('h2', { text: 'System Log' }),
        el('p', { class: 'page-desc', text: 'Audit trail of admin and system actions' }),
      ])
    );

    const searchInput = el('input', {
      type: 'search',
      placeholder: 'Filter by action, user, role, or details…',
      value: searchQuery,
      'aria-label': 'Filter audit log',
    });
    const tbody = el('tbody');

    function renderRows() {
      clear(tbody);
      const q = searchQuery.trim().toLowerCase();
      const filtered = q
        ? entries.filter((e) =>
            (e.action || '').toLowerCase().includes(q) ||
            (e.user_id || '').toLowerCase().includes(q) ||
            (e.user_type || '').toLowerCase().includes(q) ||
            (e.details || '').toLowerCase().includes(q)
          )
        : entries;

      if (filtered.length === 0) {
        tbody.appendChild(
          el('tr', {}, [
            el('td', { colspan: '6' }, [emptyStateEl('🔒', q ? 'No log entries match that filter.' : 'No log entries yet.')]),
          ])
        );
        return 0;
      }

      filtered.forEach((e) => {
        tbody.appendChild(
          el('tr', {}, [
            el('td', { class: 'cell-sub', text: fmtTime(e.timestamp) }),
            el('td', { class: 'cell-mono', text: String(e.user_id || '').slice(0, 16) }),
            el('td', { class: 'cell-sub', text: e.user_type || '—' }),
            el('td', { class: 'cell-name', text: e.action || '—' }),
            el('td', { class: 'cell-sub', text: e.details || '—' }),
            el('td', {}, [
              el('span', {
                class: 'badge ' + (e.success ? 'badge-active' : 'badge-critical'),
                text: e.success ? 'OK' : 'Failed',
              }),
            ]),
          ])
        );
      });
      return filtered.length;
    }

    searchInput.addEventListener('input', () => {
      searchQuery = searchInput.value;
      const shown = renderRows();
      announceWhenSettled(shown === 1 ? '1 log entry' : shown + ' log entries');
    });

    const table = el('table', {}, [
      el('thead', {}, [
        el('tr', {}, [
          el('th', { text: 'Time' }),
          el('th', { text: 'User' }),
          el('th', { text: 'Role' }),
          el('th', { text: 'Action' }),
          el('th', { text: 'Details' }),
          el('th', { text: 'Result' }),
        ]),
      ]),
      tbody,
    ]);

    main.appendChild(
      el('div', { class: 'card' }, [
        el('div', { class: 'search-bar search-bar-top' }, [searchInput]),
        el('div', { class: 'card-body compact' }, [tableArea('System log', table)]),
      ])
    );
    renderRows();
  }

  await load();
}
