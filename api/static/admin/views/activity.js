// views/activity.js — Admin Activity Log with live search and transcript inspection.

import { apiJson } from '../core/api.js';
import { clear, el, emptyStateEl, fmtTime, loadingEl, tableArea } from '../core/dom.js';
import { announceWhenSettled } from '/dashboard/static/core/a11y.js';
import { confirmDialog, openModal } from '../components/modal.js';
import { toast } from '../components/toast.js';

function showTranscriptModal(sess) {
  openModal({
    title: `Transcript: ${sess.child_name || 'Student'} · ${fmtTime(sess.started_at)}`,
    wide: true,
    buildBody: () => {
      const body = el('div', {
        class: 'modal-body', tabindex: '0', role: 'region', 'aria-label': 'Conversation',
      }, [loadingEl('Loading conversation…')]);
      apiJson('GET', '/api/analytics/messages/' + encodeURIComponent(sess.session_id))
        .then((data) => {
          clear(body);
          const msgs = data.messages || [];
          if (msgs.length === 0) {
            body.appendChild(emptyStateEl('💬', 'No stored messages for this session.'));
            return;
          }
          const list = el('div', { class: 'transcript-list' });
          msgs.forEach((m) => {
            const role = String(m.role || 'user').toLowerCase();
            const meta = el('div', { class: 'transcript-meta' }, [
              el('strong', { text: role === 'assistant' ? 'snflwr.ai Tutor' : 'Student' }),
              el('span', { text: fmtTime(m.timestamp) }),
            ]);
            if (m.safety_filtered) {
              meta.appendChild(el('span', { class: 'badge badge-major', text: 'Filtered' }));
            }
            list.appendChild(
              el('div', { class: 'transcript-item transcript-' + (role === 'assistant' ? 'assistant' : 'user') }, [
                meta,
                el('div', { class: 'transcript-text', text: m.content || '' }),
              ])
            );
          });
          body.appendChild(list);
        })
        .catch((err) => {
          clear(body);
          body.appendChild(el('div', { class: 'msg msg-error', role: 'alert', text: 'Failed to load transcript: ' + err.message }));
        });
      return body;
    },
    buildFooter: ({ close }) => {
      const closeBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Close' });
      closeBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [closeBtn]);
    },
  });
}

export async function renderActivity(main) {
  let sessions = [];
  let searchQuery = '';

  async function load() {
    clear(main);
    main.appendChild(loadingEl('Loading activity log…'));
    try {
      const data = await apiJson('GET', '/api/admin/activity?limit=100');
      sessions = data.sessions || [];
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', load);
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load activity log: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);

    const batchDelBtn = el('button', {
      class: 'btn btn-danger',
      id: 'delete-activity-btn',
      type: 'button',
      text: 'Delete Selected',
      hidden: true,
    });

    main.appendChild(
      el('div', { class: 'page-header page-header-row' }, [
        el('div', {}, [
          el('h2', { text: 'Activity Log' }),
          el('p', { class: 'page-desc', text: 'Recent student tutoring sessions and transcripts' }),
        ]),
        el('div', { class: 'header-actions' }, [batchDelBtn]),
      ])
    );

    const searchInput = el('input', {
      type: 'search',
      placeholder: 'Filter by student or platform…',
      value: searchQuery,
      'aria-label': 'Filter activity log',
    });

    const selectAll = el('input', { type: 'checkbox', 'aria-label': 'Select all sessions' });
    const tbody = el('tbody');

    function syncBatchBtn() {
      const checked = tbody.querySelectorAll('.row-check-activity:checked').length;
      batchDelBtn.hidden = checked === 0;
      batchDelBtn.textContent = checked > 0 ? `Delete Selected (${checked})` : 'Delete Selected';
    }

    function renderRows() {
      clear(tbody);
      selectAll.checked = false;
      const q = searchQuery.trim().toLowerCase();
      const filtered = q
        ? sessions.filter((s) =>
            (s.child_name || '').toLowerCase().includes(q) ||
            (s.platform || '').toLowerCase().includes(q)
          )
        : sessions;

      if (filtered.length === 0) {
        tbody.appendChild(
          el('tr', {}, [
            el('td', { colspan: '8' }, [emptyStateEl('💬', q ? 'No sessions match that filter.' : 'No recent sessions.')]),
          ])
        );
        syncBatchBtn();
        return 0;
      }

      filtered.forEach((s) => {
        const about = `session of ${s.child_name || 'Unknown'}, ${fmtTime(s.started_at)}`;
        const cb = el('input', {
          type: 'checkbox',
          class: 'row-check-activity',
          'data-id': s.session_id,
          'aria-label': 'Select ' + about,
        });
        cb.addEventListener('change', syncBatchBtn);

        const viewBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Transcript', 'aria-label': 'Transcript: ' + about });
        viewBtn.addEventListener('click', () => showTranscriptModal(s));

        tbody.appendChild(
          el('tr', {}, [
            el('td', {}, [cb]),
            el('td', { class: 'cell-name', text: s.child_name || 'Unknown' }),
            el('td', { class: 'cell-sub', text: fmtTime(s.started_at) }),
            el('td', { text: s.duration_minutes ? s.duration_minutes + ' min' : '—' }),
            el('td', { text: String(s.questions_asked || 0) }),
            el('td', { class: 'cell-sub', text: s.platform || '—' }),
            el('td', {}, [
              el('span', {
                class: 'badge ' + (s.is_active ? 'badge-active' : 'badge-inactive'),
                text: s.is_active ? 'In Progress' : 'Ended',
              }),
            ]),
            el('td', {}, [el('div', { class: 'td-actions' }, [viewBtn])]),
          ])
        );
      });
      syncBatchBtn();
      return filtered.length;
    }

    selectAll.addEventListener('change', () => {
      tbody.querySelectorAll('.row-check-activity').forEach((c) => { c.checked = selectAll.checked; });
      syncBatchBtn();
    });

    searchInput.addEventListener('input', () => {
      searchQuery = searchInput.value;
      const shown = renderRows();
      announceWhenSettled(shown === 1 ? '1 session' : shown + ' sessions');
    });

    batchDelBtn.addEventListener('click', async () => {
      const ids = Array.from(tbody.querySelectorAll('.row-check-activity:checked')).map((c) => c.getAttribute('data-id'));
      if (!ids.length) return;
      const ok = await confirmDialog({
        title: `Delete ${ids.length} session record(s)?`,
        message: 'Permanently delete the selected sessions and their conversation transcripts?',
        confirmText: 'Delete Selected',
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson('DELETE', '/api/admin/activity', ids);
        toast(`Deleted ${ids.length} session(s)`, 'success');
        sessions = sessions.filter((s) => !ids.includes(s.session_id));
        renderRows();
      } catch (err) {
        toast(err.message || 'Delete failed', 'error');
      }
    });

    const table = el('table', {}, [
      el('thead', {}, [
        el('tr', {}, [
          el('th', {}, [selectAll]),
          el('th', { text: 'Student' }),
          el('th', { text: 'Started' }),
          el('th', { text: 'Duration' }),
          el('th', { text: 'Questions' }),
          el('th', { text: 'Platform' }),
          el('th', { text: 'Status' }),
          el('th', { text: 'Actions' }),
        ]),
      ]),
      tbody,
    ]);

    main.appendChild(
      el('div', { class: 'card' }, [
        el('div', { class: 'search-bar search-bar-top' }, [searchInput]),
        el('div', { class: 'card-body compact' }, [tableArea('Tutoring sessions', table)]),
      ])
    );
    renderRows();
  }

  await load();
}
