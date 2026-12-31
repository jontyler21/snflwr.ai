// views/safety.js — Admin Safety Alerts view with Show Acknowledged toggle.

import { apiJson } from '../core/api.js';
import { clear, el, emptyStateEl, fmtTime, loadingEl } from '../core/dom.js';
import { confirmDialog } from '../components/modal.js';
import { toast } from '../components/toast.js';
import { showIncidentsModal } from './students.js';

export async function renderSafety(main, { onPendingCountChanged }) {
  let includeAcknowledged = false;
  let alerts = [];

  async function loadAlerts() {
    clear(main);
    main.appendChild(loadingEl('Loading safety alerts…'));
    try {
      const qs = includeAcknowledged ? '?include_acknowledged=true&limit=200' : '?limit=200';
      const data = await apiJson('GET', '/api/admin/alerts/all' + qs);
      alerts = data.alerts || [];
      const pendingCount = alerts.filter((a) => !a.acknowledged).length;
      if (typeof onPendingCountChanged === 'function') onPendingCountChanged(pendingCount);
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', loadAlerts);
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load safety alerts: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);

    const toggleCheck = el('input', {
      type: 'checkbox',
      id: 'show-acked-alerts',
      checked: includeAcknowledged,
    });
    toggleCheck.addEventListener('change', () => {
      includeAcknowledged = toggleCheck.checked;
      loadAlerts();
    });

    const toggleLabel = el('label', { class: 'toggle-check', for: 'show-acked-alerts' }, [
      toggleCheck,
      document.createTextNode('Show acknowledged'),
    ]);

    const batchDelBtn = el('button', {
      class: 'btn btn-danger',
      id: 'delete-alerts-btn',
      type: 'button',
      text: 'Delete Selected',
      hidden: true,
    });

    const pendingCount = alerts.filter((a) => !a.acknowledged).length;

    main.appendChild(
      el('div', { class: 'page-header page-header-row' }, [
        el('div', {}, [
          el('h2', { text: 'Safety Alerts' }),
          el('p', {
            class: 'page-desc',
            text: includeAcknowledged
              ? `${alerts.length} total ${alerts.length === 1 ? 'alert' : 'alerts'} (${pendingCount} pending)`
              : `${pendingCount} unacknowledged ${pendingCount === 1 ? 'alert' : 'alerts'}`,
          }),
        ]),
        el('div', { class: 'header-actions' }, [toggleLabel, batchDelBtn]),
      ])
    );

    const listBody = el('div', { class: 'card-body compact' });

    function syncBatchBtn() {
      const checked = listBody.querySelectorAll('.row-check-alert:checked').length;
      batchDelBtn.hidden = checked === 0;
      batchDelBtn.textContent = checked > 0 ? `Delete Selected (${checked})` : 'Delete Selected';
    }

    if (alerts.length === 0) {
      listBody.appendChild(emptyStateEl('✅', 'No safety alerts to review.'));
    } else {
      alerts.forEach((al) => {
        const sev = String(al.severity || 'medium').toLowerCase();
        const sevMark = sev === 'major' ? 'high' : (sev === 'minor' ? 'low' : sev);
        const about = `${al.alert_type || 'Safety Alert'}, ${al.child_name || 'Unknown'}, ${fmtTime(al.timestamp)}`;
        const cb = el('input', {
          type: 'checkbox',
          class: 'row-check-alert',
          'data-id': String(al.alert_id),
          'aria-label': 'Select alert: ' + about,
        });
        cb.addEventListener('change', syncBatchBtn);

        const bodyNodes = [
          el('div', { class: 'alert-title' }, [
            el('h3', { text: al.alert_type || 'Safety Alert' }),
            document.createTextNode(' '),
            el('span', { class: 'badge badge-' + sev, text: sev }),
            al.acknowledged
              ? el('span', { class: 'badge badge-active badge-spacer', text: 'Acknowledged' })
              : null,
          ]),
          el('div', { class: 'alert-meta' }, [
            el('span', { text: 'Student: ' + (al.child_name || 'Unknown') }),
            el('span', { text: 'Parent: ' + (al.parent_name || al.parent_email || '—') }),
            el('span', { text: fmtTime(al.timestamp) }),
          ]),
        ];

        if (al.message) {
          bodyNodes.push(el('div', { class: 'alert-message', text: al.message }));
        }
        if (al.content_snippet) {
          bodyNodes.push(el('div', { class: 'alert-snippet', text: '“' + al.content_snippet + '”' }));
        }

        const actions = el('div', { class: 'alert-actions' });

        if (!al.acknowledged) {
          const ackBtn = el('button', { class: 'btn btn-sm btn-primary', type: 'button', text: 'Acknowledge', 'aria-label': 'Acknowledge: ' + about });
          ackBtn.addEventListener('click', async () => {
            ackBtn.disabled = true;
            ackBtn.textContent = 'Saving…';
            try {
              await apiJson('POST', '/api/safety/alerts/' + encodeURIComponent(String(al.alert_id)) + '/acknowledge');
              toast('Alert acknowledged', 'success');
              if (includeAcknowledged) {
                al.acknowledged = true;
              } else {
                alerts = alerts.filter((item) => String(item.alert_id) !== String(al.alert_id));
              }
              const remaining = alerts.filter((a) => !a.acknowledged).length;
              if (typeof onPendingCountChanged === 'function') onPendingCountChanged(remaining);
              draw();
            } catch (err) {
              toast(err.message || 'Could not acknowledge alert', 'error');
              ackBtn.disabled = false;
              ackBtn.textContent = 'Acknowledge';
            }
          });
          actions.appendChild(ackBtn);
        }

        if (al.profile_id) {
          const incBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Incidents', 'aria-label': 'Incidents of ' + (al.child_name || 'Unknown') });
          incBtn.addEventListener('click', () => showIncidentsModal(al.profile_id, al.child_name));
          actions.appendChild(incBtn);
        }

        listBody.appendChild(
          el('div', { class: 'alert-item' }, [
            cb,
            el('div', { class: 'alert-severity-mark sev-' + sevMark }),
            el('div', { class: 'alert-body' }, bodyNodes),
            actions,
          ])
        );
      });
    }

    batchDelBtn.addEventListener('click', async () => {
      const ids = Array.from(listBody.querySelectorAll('.row-check-alert:checked'))
        .map((c) => Number(c.getAttribute('data-id')))
        .filter((n) => !isNaN(n));
      if (!ids.length) return;
      const ok = await confirmDialog({
        title: `Delete ${ids.length} alert(s)?`,
        message: 'Permanently delete the selected safety alerts? This cannot be undone.',
        confirmText: 'Delete Selected',
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson('DELETE', '/api/admin/alerts', ids);
        toast(`Deleted ${ids.length} alert(s)`, 'success');
        alerts = alerts.filter((a) => !ids.includes(Number(a.alert_id)));
        const remaining = alerts.filter((a) => !a.acknowledged).length;
        if (typeof onPendingCountChanged === 'function') onPendingCountChanged(remaining);
        draw();
      } catch (err) {
        toast(err.message || 'Delete failed', 'error');
      }
    });

    main.appendChild(el('div', { class: 'card' }, [listBody]));
  }

  await loadAlerts();
}
