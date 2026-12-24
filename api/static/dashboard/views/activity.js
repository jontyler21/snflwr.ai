// views/activity.js — Activity / Analytics view
// Endpoints:
//   GET /api/profiles/parent/{parentId}?include_inactive=true
//   GET /api/analytics/usage/{profileId}?days={days}
//   GET /api/analytics/activity/{profileId}?limit=50&days={days}
//   GET /api/analytics/messages/{sessionId}

import { apiRequest } from '../core/api.js';
import { getParentId } from '../core/session.js';
import { formatDuration } from '../core/format.js';
import { el } from '../core/dom.js';
import { statCard } from '../components/card.js';
import { skeleton } from '../components/skeleton.js';
import { svgChart } from '../components/svgChart.js';
import { emptyState } from '../components/emptyState.js';

function formatTime(iso) {
  if (!iso) return '—';
  try {
    const d = new Date(iso);
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch (_) { return String(iso); }
}

function errorCard(message, onRetry) {
  const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
  retryBtn.addEventListener('click', onRetry);
  return el('div', { class: 'error-card', role: 'alert' }, [
    el('div', { class: 'error-card__text', text: message }),
    retryBtn,
  ]);
}

function showTranscriptModal(session) {
  const previouslyFocused = document.activeElement;
  const overlay = el('div', { class: 'modal-overlay' });
  const modal = el('div', {
    class: 'modal transcript-modal',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'transcript-modal-title',
  });

  const header = el('div', { class: 'modal-header' });
  header.appendChild(
    el('h3', {
      id: 'transcript-modal-title',
      text: 'Session Transcript · ' + formatTime(session.started_at || session.created_at),
    })
  );
  const closeBtn = el('button', {
    class: 'btn-icon modal-close',
    type: 'button',
    'aria-label': 'Close transcript',
    text: '×',
  });
  header.appendChild(closeBtn);

  const body = el('div', { class: 'modal-body' });
  body.appendChild(
    el('div', { class: 'loading' }, [
      el('span', { class: 'spinner' }),
      document.createTextNode(' Loading conversation...'),
    ])
  );

  const footer = el('div', { class: 'modal-footer' });
  const doneBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Close' });
  footer.appendChild(doneBtn);

  modal.appendChild(header);
  modal.appendChild(body);
  modal.appendChild(footer);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);

  function close() {
    document.removeEventListener('keydown', onKey);
    overlay.remove();
    if (previouslyFocused && typeof previouslyFocused.focus === 'function') {
      previouslyFocused.focus();
    }
  }
  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
      return;
    }
    if (e.key === 'Tab') {
      const focusables = Array.from(
        modal.querySelectorAll('button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')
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
  }

  closeBtn.addEventListener('click', close);
  doneBtn.addEventListener('click', close);
  overlay.addEventListener('click', (e) => { if (e.target === overlay) close(); });
  document.addEventListener('keydown', onKey);
  closeBtn.focus();

  apiRequest('GET', '/api/analytics/messages/' + encodeURIComponent(session.session_id))
    .then((data) => {
      body.textContent = '';
      const messages = (data && data.messages) || [];
      if (messages.length === 0) {
        body.appendChild(el('div', { class: 'msg-info', text: 'No stored messages for this session.' }));
        return;
      }
      const list = el('div', { class: 'transcript-list' });
      messages.forEach((m) => {
        const role = String(m.role || 'user').toLowerCase();
        // "system" messages were sent by the chat page itself, not typed by the child.
        const author = { assistant: 'snflwr.ai Tutor', system: 'Chat page (automatic)' }[role] || 'Student';
        const item = el('div', {
          class: 'transcript-msg transcript-msg--' + (role === 'assistant' ? 'assistant' : 'user'),
        });
        const meta = el('div', { class: 'transcript-msg__meta' }, [
          el('strong', { text: author }),
          el('span', { text: formatTime(m.timestamp) }),
        ]);
        if (m.safety_filtered) {
          meta.appendChild(el('span', { class: 'badge badge-severity-major', text: 'Filtered' }));
        }
        item.appendChild(meta);
        item.appendChild(el('div', { class: 'transcript-msg__body', text: m.content || '' }));
        list.appendChild(item);
      });
      body.appendChild(list);
    })
    .catch((err) => {
      body.textContent = '';
      body.appendChild(
        el('div', {
          class: 'msg-error',
          text: 'Could not load transcript: ' + ((err && (err.detail || err.message)) || String(err)),
        })
      );
    });
}

async function loadActivityData(mainEl, profileId, days) {
  mainEl.textContent = '';
  mainEl.appendChild(
    el('div', { class: 'loading' }, [
      el('span', { class: 'spinner' }),
      document.createTextNode(' Loading...'),
    ])
  );

  const ep = encodeURIComponent(profileId);
  let usage = {};
  let sessions = [];
  let loadError = null;

  try {
    const [usageRes, activityRes] = await Promise.allSettled([
      apiRequest('GET', '/api/analytics/usage/' + ep + '?days=' + days),
      apiRequest('GET', '/api/analytics/activity/' + ep + '?limit=50&days=' + days),
    ]);
    if (usageRes.status === 'fulfilled' && usageRes.value) {
      usage = usageRes.value;
    } else if (usageRes.status === 'rejected') {
      loadError = (usageRes.reason && (usageRes.reason.detail || usageRes.reason.message)) || 'Could not load usage metrics.';
    }
    if (activityRes.status === 'fulfilled' && activityRes.value) {
      sessions = activityRes.value.sessions || [];
    } else if (activityRes.status === 'rejected' && !loadError) {
      loadError = (activityRes.reason && (activityRes.reason.detail || activityRes.reason.message)) || 'Could not load session history.';
    }
  } catch (err) {
    loadError = (err && (err.detail || err.message)) || 'Could not load activity data.';
  }

  mainEl.textContent = '';

  if (loadError) {
    mainEl.appendChild(
      errorCard(loadError, () => loadActivityData(mainEl, profileId, days))
    );
  }

  const totalSessions = usage.total_sessions ?? usage.session_count ?? 0;
  const totalQuestions = usage.total_questions ?? usage.total_messages ?? usage.message_count ?? 0;
  const totalMinutes = usage.total_minutes ?? 0;

  const statRow = el('div', { class: 'stat-row' });
  statRow.appendChild(statCard({ label: 'Sessions (' + days + 'd)', value: totalSessions }));
  statRow.appendChild(statCard({ label: 'Questions', value: totalQuestions }));
  statRow.appendChild(statCard({ label: 'Time', value: formatDuration(totalMinutes) }));
  mainEl.appendChild(statRow);

  const chartSessions = sessions.slice(0, 14).reverse();
  const chartSeries = chartSessions.map((s) => Number(s.duration_minutes) || 0);
  const chartLabels = chartSessions.map((s) => {
    const d = s.started_at || s.created_at;
    if (!d) return '';
    try {
      const date = new Date(d);
      return (date.getMonth() + 1) + '/' + date.getDate();
    } catch (_) { return ''; }
  });

  if (chartSeries.length > 0) {
    mainEl.appendChild(
      svgChart({
        series: chartSeries,
        labels: chartLabels,
        title: 'Session Duration (minutes)',
      })
    );
  }

  if (sessions.length > 0) {
    const tableWrap = el('div', { class: 'table-wrap' });
    const table = document.createElement('table');
    const thead = document.createElement('thead');
    const headerRow = document.createElement('tr');
    ['Started', 'Duration', 'Questions', 'Status', 'Transcript'].forEach((h) => {
      const th = document.createElement('th');
      th.textContent = h;
      headerRow.appendChild(th);
    });
    thead.appendChild(headerRow);
    table.appendChild(thead);

    const tbody = document.createElement('tbody');
    sessions.forEach((s) => {
      const tr = document.createElement('tr');
      const duration = s.duration_minutes != null ? formatDuration(s.duration_minutes) : '—';
      const questions = s.questions_asked ?? s.message_count ?? s.total_messages;
      const statusLabel = s.status || s.session_status || (s.is_active ? 'Active' : 'Completed');

      const tdStart = document.createElement('td');
      tdStart.textContent = formatTime(s.started_at || s.created_at);
      const tdDur = document.createElement('td');
      tdDur.textContent = duration;
      const tdMsg = document.createElement('td');
      tdMsg.textContent = questions != null ? String(questions) : '0';
      const tdStatus = document.createElement('td');
      tdStatus.appendChild(
        el('span', {
          class: s.is_active ? 'badge badge-active' : 'badge badge-severity-minor',
          text: statusLabel,
        })
      );
      const tdTranscript = document.createElement('td');
      if (s.session_id) {
        const viewBtn = el('button', {
          class: 'btn btn-sm btn-outline',
          type: 'button',
          text: 'View',
        });
        viewBtn.addEventListener('click', () => showTranscriptModal(s));
        tdTranscript.appendChild(viewBtn);
      } else {
        tdTranscript.textContent = '—';
      }

      tr.appendChild(tdStart);
      tr.appendChild(tdDur);
      tr.appendChild(tdMsg);
      tr.appendChild(tdStatus);
      tr.appendChild(tdTranscript);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    tableWrap.appendChild(table);

    const sessionCard = document.createElement('div');
    sessionCard.className = 'card';
    sessionCard.appendChild(el('div', { class: 'card-header' }, [el('h3', { text: 'Recent Sessions' })]));
    sessionCard.appendChild(tableWrap);
    mainEl.appendChild(sessionCard);
  } else if (!loadError) {
    mainEl.appendChild(el('div', { class: 'msg-info', text: 'No session activity in this period.' }));
  }
}

export async function render(container, params) {
  container.textContent = '';

  const header = el('div', { class: 'page-header' }, [
    el('h2', { text: 'Activity' }),
    el('p', { text: 'Usage statistics, session history, and transcripts' }),
  ]);
  container.appendChild(header);

  for (let i = 0; i < 2; i++) container.appendChild(skeleton('card'));

  const parentId = getParentId();
  let profiles = [];
  let profilesError = null;

  try {
    const data = await apiRequest(
      'GET',
      '/api/profiles/parent/' + encodeURIComponent(parentId) + '?include_inactive=true'
    );
    profiles = (data && data.profiles) || [];
  } catch (err) {
    profilesError = (err && (err.detail || err.message)) || 'Could not load child profiles.';
  }

  while (container.children.length > 1) container.removeChild(container.lastChild);

  if (profilesError) {
    container.appendChild(errorCard(profilesError, () => render(container, params)));
    return;
  }

  if (profiles.length === 0) {
    container.appendChild(
      emptyState({ icon: 'activity', text: 'No child profiles to show activity for.' })
    );
    return;
  }

  const selectedId = (params && params.profileId && profiles.some((p) => p.profile_id === params.profileId))
    ? params.profileId
    : profiles[0].profile_id;
  let currentProfileId = selectedId;
  let currentDays = 7;

  const profileSelector = el('div', { class: 'profile-selector' });
  profileSelector.appendChild(el('label', { for: 'activity-profile', text: 'Child:' }));
  const profileSelect = document.createElement('select');
  profileSelect.id = 'activity-profile';
  profiles.forEach((p) => {
    const opt = document.createElement('option');
    opt.value = p.profile_id;
    opt.textContent = p.name + (p.is_active ? '' : ' (Inactive)');
    if (p.profile_id === selectedId) opt.selected = true;
    profileSelect.appendChild(opt);
  });
  profileSelector.appendChild(profileSelect);
  container.appendChild(profileSelector);

  const daySelector = el('div', { class: 'day-selector' });
  [7, 30, 90].forEach((d) => {
    const btn = el('button', { type: 'button', text: d + ' days' });
    if (d === 7) btn.className = 'active';
    btn.addEventListener('click', () => {
      daySelector.querySelectorAll('button').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      currentDays = d;
      loadActivityData(activityContent, currentProfileId, currentDays);
    });
    daySelector.appendChild(btn);
  });
  container.appendChild(daySelector);

  const activityContent = el('div', { id: 'activity-content' });
  container.appendChild(activityContent);

  profileSelect.addEventListener('change', () => {
    currentProfileId = profileSelect.value;
    loadActivityData(activityContent, currentProfileId, currentDays);
  });

  await loadActivityData(activityContent, currentProfileId, currentDays);
}
