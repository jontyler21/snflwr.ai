// views/activity.js — Activity / Analytics view
// Endpoints:
//   GET /api/profiles/parent/{parentId}?include_inactive=true
//   GET /api/analytics/usage/{profileId}?days={days}
//   GET /api/analytics/activity/{profileId}?limit=50&days={days}
//   GET /api/analytics/messages/{sessionId}

import { announce, markChosen } from '../core/a11y.js';
import { apiRequest } from '../core/api.js';
import { getParentId } from '../core/session.js';
import { boldParts, formatDuration, minutesPerDay } from '../core/format.js';
import { el, freshPane } from '../core/dom.js';
import { statCard } from '../components/card.js';
import { skeleton } from '../components/skeleton.js';
import { dataTable } from '../components/dataTable.js';
import { svgChart } from '../components/svgChart.js';
import { attachModalA11y } from '../components/modal.js';
import { emptyState } from '../components/emptyState.js';

const SESSION_PAGE = 50;
const CHART_DAYS = 14;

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

  // Can be scrolled with the arrow keys, also by browsers that don't offer it themselves.
  const body = el('div', {
    class: 'modal-body', tabindex: '0', role: 'region', 'aria-labelledby': 'transcript-modal-title',
  });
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

  const close = attachModalA11y(overlay, modal);
  closeBtn.addEventListener('click', close);
  doneBtn.addEventListener('click', close);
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
        const words = m.content || '';
        item.appendChild(
          role === 'assistant'
            ? el(
                'div',
                { class: 'transcript-msg__body' },
                boldParts(words).map((part) => (part.bold ? el('strong', { text: part.text }) : part.text))
              )
            : el('div', { class: 'transcript-msg__body', text: words })
        );
        list.appendChild(item);
      });
      body.appendChild(list);
      announce(messages.length === 1 ? '1 message' : messages.length + ' messages');
    })
    .catch((err) => {
      body.textContent = '';
      body.appendChild(
        el('div', {
          class: 'msg-error',
          role: 'alert',
          text: 'Could not load transcript: ' + ((err && (err.detail || err.message)) || String(err)),
        })
      );
    });
}

async function loadActivityData(host, profileId, days) {
  const pane = freshPane(host);
  pane.appendChild(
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
      apiRequest('GET', '/api/analytics/activity/' + ep + '?limit=' + SESSION_PAGE + '&days=' + days),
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

  pane.textContent = '';

  if (loadError) {
    pane.appendChild(
      errorCard(loadError, () => loadActivityData(host, profileId, days))
    );
  }

  const totalSessions = usage.total_sessions ?? usage.session_count ?? 0;
  const totalQuestions = usage.total_questions ?? usage.total_messages ?? usage.message_count ?? 0;
  const totalMinutes = usage.total_minutes ?? 0;

  const statRow = el('div', { class: 'stat-row' });
  statRow.appendChild(statCard({ label: 'Sessions (' + days + 'd)', value: totalSessions }));
  statRow.appendChild(statCard({ label: 'Questions', value: totalQuestions }));
  statRow.appendChild(statCard({ label: 'Time', value: formatDuration(totalMinutes) }));
  pane.appendChild(statRow);

  const perDay = minutesPerDay(sessions);
  // A full page can end in the middle of its oldest day, which would look too short.
  if (sessions.length >= SESSION_PAGE && perDay.length > 1) perDay.shift();
  const chartDays = perDay.slice(-CHART_DAYS);
  if (chartDays.length > 0) {
    pane.appendChild(
      svgChart({
        series: chartDays.map((day) => day.minutes),
        labels: chartDays.map((day) => day.label),
        title: 'Minutes per day',
      })
    );
  }

  if (sessions.length > 0) {
    const rows = sessions.map((s) => {
      const questions = s.questions_asked ?? s.message_count ?? s.total_messages;
      const status = el('span', {
        class: s.is_active ? 'badge badge-active' : 'badge badge-severity-minor',
        text: s.status || s.session_status || (s.is_active ? 'Active' : 'Completed'),
      });
      let transcript = '—';
      if (s.session_id) {
        transcript = el('button', {
          class: 'btn btn-sm btn-outline',
          type: 'button',
          text: 'View',
          'aria-label': 'View transcript of ' + formatTime(s.started_at || s.created_at),
        });
        transcript.addEventListener('click', () => showTranscriptModal(s));
      }
      return [
        formatTime(s.started_at || s.created_at),
        s.duration_minutes != null ? formatDuration(s.duration_minutes) : '—',
        questions != null ? String(questions) : '0',
        status,
        transcript,
      ];
    });

    const sessionCard = document.createElement('div');
    sessionCard.className = 'card';
    sessionCard.appendChild(el('div', { class: 'card-header' }, [el('h3', { text: 'Recent Sessions' })]));
    sessionCard.appendChild(dataTable(['Started', 'Duration', 'Questions', 'Status', 'Transcript'], rows));
    pane.appendChild(sessionCard);
  } else if (!loadError) {
    pane.appendChild(el('div', { class: 'msg-info', text: 'No session activity in this period.' }));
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

  const daySelector = el('div', { class: 'day-selector', role: 'group', 'aria-label': 'Time range' });
  [7, 30, 90].forEach((d) => {
    const btn = el('button', { type: 'button', text: d + ' days' });
    btn.addEventListener('click', () => {
      markChosen(daySelector, btn);
      currentDays = d;
      showAnother();
    });
    daySelector.appendChild(btn);
  });
  markChosen(daySelector, daySelector.firstChild);
  container.appendChild(daySelector);

  const activityContent = el('div', { id: 'activity-content' });
  container.appendChild(activityContent);

  async function showAnother() {
    const shown = profiles.find((p) => p.profile_id === currentProfileId);
    await loadActivityData(activityContent, currentProfileId, currentDays);
    announce(`Activity of ${shown.name}, last ${currentDays} days`);
  }

  profileSelect.addEventListener('change', () => {
    currentProfileId = profileSelect.value;
    showAnother();
  });

  await loadActivityData(activityContent, currentProfileId, currentDays);
}
