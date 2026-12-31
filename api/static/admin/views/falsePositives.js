// views/falsePositives.js — Admin False Positive review queue.

import { apiJson, session } from '../core/api.js';
import { clear, el, emptyStateEl, fmtTime, loadingEl, tableArea } from '../core/dom.js';
import { toast } from '../components/toast.js';

export async function renderFalsePositives(main) {
  let items = [];

  async function load() {
    clear(main);
    main.appendChild(loadingEl('Loading false positive reports…'));
    try {
      const data = await apiJson('GET', '/api/admin/false-positives');
      items = data.false_positives || [];
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', load);
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load false positive reports: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);
    main.appendChild(
      el('div', { class: 'page-header' }, [
        el('h2', { text: 'False Positives' }),
        el('p', {
          class: 'page-desc',
          text: `${items.length} unreviewed ${items.length === 1 ? 'report' : 'reports'} submitted by parents and educators`,
        }),
      ])
    );

    const cardBody = el('div', { class: 'card-body compact' });
    if (items.length === 0) {
      cardBody.appendChild(emptyStateEl('✅', 'No pending false positive reports.'));
    } else {
      const tbody = el('tbody');
      items.forEach((fp) => {
        const fpId = fp.id != null ? fp.id : fp.report_id;
        const reviewBtn = el('button', {
          class: 'btn btn-sm btn-primary',
          type: 'button',
          text: 'Mark Reviewed',
          'aria-label': `Mark Reviewed: ${fp.block_reason || 'report'}, ${fmtTime(fp.created_at || fp.timestamp)}`,
        });
        reviewBtn.addEventListener('click', async () => {
          reviewBtn.disabled = true;
          reviewBtn.textContent = 'Saving…';
          try {
            await apiJson('PATCH', '/api/admin/false-positives/' + encodeURIComponent(String(fpId)), {
              reviewed_by: session.email || session.adminId || 'admin',
            });
            toast('Marked as reviewed', 'success');
            items = items.filter((r) => (r.id != null ? r.id : r.report_id) !== fpId);
            draw();
          } catch (err) {
            toast(err.message || 'Update failed', 'error');
            reviewBtn.disabled = false;
            reviewBtn.textContent = 'Mark Reviewed';
          }
        });

        tbody.appendChild(
          el('tr', {}, [
            el('td', { class: 'cell-sub', text: fmtTime(fp.created_at || fp.timestamp) }),
            el('td', { class: 'cell-mono', text: fp.profile_id || '—' }),
            el('td', { class: 'cell-name', text: fp.block_reason || '—' }),
            el('td', { class: 'cell-sub', text: fp.message_text || '—' }),
            el('td', { class: 'cell-sub', text: fp.educator_note || '—' }),
            el('td', {}, [el('div', { class: 'td-actions' }, [reviewBtn])]),
          ])
        );
      });

      cardBody.appendChild(
        tableArea('False positive reports',
          el('table', {}, [
            el('thead', {}, [
              el('tr', {}, [
                el('th', { text: 'Reported' }),
                el('th', { text: 'Profile' }),
                el('th', { text: 'Reason' }),
                el('th', { text: 'Blocked Message' }),
                el('th', { text: 'Note' }),
                el('th', { text: 'Action' }),
              ]),
            ]),
            tbody,
          ])
        )
      );
    }

    main.appendChild(el('div', { class: 'card' }, [cardBody]));
  }

  await load();
}
