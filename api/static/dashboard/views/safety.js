// views/safety.js — Safety alerts + incidents view

import { announce, markChosen } from '../core/a11y.js';
import { apiRequest } from '../core/api.js';
import { getParentId } from '../core/session.js';
import { deriveSafetyState, formatAlertFields, formatIncidentTypeLabel, isTopicNote } from '../core/safety.js';
import { el } from '../core/dom.js';
import { renderBanner } from '../components/banner.js';
import { skeleton } from '../components/skeleton.js';
import { dataTable } from '../components/dataTable.js';
import { emptyState } from '../components/emptyState.js';
import { showToast } from '../components/toast.js';
import { loadVoice } from '../components/voiceInput.js';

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

function renderAlerts(container, alerts, profiles, onAlertAcknowledged) {
  container.textContent = '';

  if (alerts.length === 0) {
    container.appendChild(
      emptyState({ icon: 'allClear', text: 'No pending safety alerts. Everything looks good!' })
    );
    return;
  }

  alerts.forEach((al) => {
    const profileObj = profiles.find((p) => p.profile_id === al.profile_id);
    const pname = profileObj ? profileObj.name : 'Child';
    const alertId = al.alert_id || al.id || '';
    const f = formatAlertFields(al);
    const sevClass = f.isHigh ? ' severity-high' : '';

    const typeEl = el('div', { class: 'alert-type' }, [
      el('h3', { text: f.title }),
      document.createTextNode(' '),
      el('span', { class: 'badge badge-severity-' + f.severity, text: f.severity }),
    ]);
    const detailEl = el('div', { class: 'alert-detail' }, [
      el('strong', { text: pname }),
      document.createTextNode(': ' + f.detail),
    ]);
    const contentNodes = [typeEl, detailEl];
    if (f.snippet) {
      contentNodes.push(el('div', { class: 'alert-snippet', text: '“' + f.snippet + '”' }));
    }
    contentNodes.push(el('div', { class: 'alert-time', text: formatTime(f.timestamp) }));

    const ackBtn = el('button', {
      class: 'btn btn-sm btn-outline',
      type: 'button',
      text: 'Acknowledge',
      'aria-label': `Acknowledge: ${f.title}, ${pname}, ${formatTime(f.timestamp)}`,
    });

    ackBtn.addEventListener('click', () => {
      ackBtn.disabled = true;
      ackBtn.textContent = 'Saving…';
      apiRequest('POST', '/api/safety/alerts/' + encodeURIComponent(alertId) + '/acknowledge')
        .then(() => {
          showToast('Alert acknowledged', 'success');
          if (typeof onAlertAcknowledged === 'function') onAlertAcknowledged(alertId);
        })
        .catch((err) => {
          showToast((err && (err.detail || err.message)) || 'Could not acknowledge alert', 'error');
          ackBtn.disabled = false;
          ackBtn.textContent = 'Acknowledge';
        });
    });

    const alertContent = el('div', { class: 'alert-content' }, contentNodes);
    const alertCard = el('div', { class: 'alert-card' + sevClass }, [alertContent, ackBtn]);
    container.appendChild(alertCard);
  });
}

// The server deletes records long before this, so it asks for all there are.
const ALL_DAYS = 3650;
const RANGES = [7, 30, 90, ALL_DAYS];

function renderIncidents(container, profileId, profileName, firstDays) {
  container.textContent = '';

  const summaryEl = el('p', {
    id: 'incidents-summary',
    text: 'History of flagged content for this child',
  });
  const header = el('div', { class: 'page-header' }, [
    el('h2', { text: 'Safety Incidents: ' + profileName }),
    summaryEl,
  ]);

  const headerActions = el('div', { class: 'header-actions' });
  const backBtn = el('button', { class: 'btn btn-outline', type: 'button', text: '← Back to Alerts' });
  backBtn.addEventListener('click', () => {
    location.hash = '#/safety';
  });
  headerActions.appendChild(backBtn);
  header.appendChild(headerActions);
  container.appendChild(header);
  const voiceHint = el('div', { class: 'hint' });
  container.appendChild(voiceHint);
  loadVoice().then((voice) => {
    if (voice && voice.allowed.includes(profileId)) {
      voiceHint.textContent =
        `${profileName} may speak to the tutor instead of typing. Spoken words are sometimes misheard, ` +
        'so ask before you take a sentence here at its word.';
    }
  });

  let selectedDays = firstDays;
  let selectedSeverity = 'all';
  let loadedIncidents = [];
  let latestRequest = 0;

  // Filter controls: time range + severity filter
  const filtersBar = el('div', { class: 'incident-filters' });
  const dayGroup = el('div', { class: 'day-selector', role: 'group', 'aria-label': 'Time range' });
  RANGES.forEach((d) => {
    const btn = el('button', { type: 'button', text: d === ALL_DAYS ? 'All dates' : d + ' days' });
    btn.addEventListener('click', () => {
      markChosen(dayGroup, btn);
      selectedDays = d;
      fetchIncidents();
    });
    dayGroup.appendChild(btn);
  });
  markChosen(dayGroup, dayGroup.children[RANGES.indexOf(selectedDays)]);

  const sevGroup = el('div', { class: 'day-selector', role: 'group', 'aria-label': 'Severity' });
  [
    { v: 'all', l: 'All severities' },
    { v: 'critical', l: 'Critical' },
    { v: 'major', l: 'Major' },
    { v: 'minor', l: 'Minor' },
  ].forEach(({ v, l }) => {
    const btn = el('button', { type: 'button', text: l });
    btn.addEventListener('click', () => {
      markChosen(sevGroup, btn);
      selectedSeverity = v;
      drawTable();
    });
    sevGroup.appendChild(btn);
  });
  markChosen(sevGroup, sevGroup.firstChild);

  filtersBar.appendChild(dayGroup);
  filtersBar.appendChild(sevGroup);
  container.appendChild(filtersBar);

  const bodyArea = el('div', { class: 'incidents-body' });
  container.appendChild(bodyArea);

  function drawTable() {
    bodyArea.textContent = '';
    const filtered =
      selectedSeverity === 'all'
        ? loadedIncidents
        : loadedIncidents.filter((inc) => String(inc.severity || '').toLowerCase() === selectedSeverity);

    const incWord = filtered.length === 1 ? 'incident' : 'incidents';
    summaryEl.textContent =
      filtered.length + ' ' + incWord + (selectedDays === ALL_DAYS ? ' in all' : ' in the last ' + selectedDays + ' days') +
      (selectedSeverity !== 'all' ? ' (' + selectedSeverity + ')' : '');
    announce(summaryEl.textContent);

    if (filtered.length === 0) {
      bodyArea.appendChild(
        emptyState({ icon: 'allClear', text: 'No safety incidents match these filters.' })
      );
      return;
    }

    const rows = filtered.map((inc) => {
      const severity = String(inc.severity || 'medium').toLowerCase();
      const isResolved = Boolean(inc.resolved || inc.is_resolved || inc.resolved_at);
      const snippet = inc.content_snippet || inc.content || '—';
      const incType = formatIncidentTypeLabel(inc.incident_type || inc.type);

      const about = `: ${incType}, ${formatTime(inc.created_at || inc.timestamp)}`;

      const actRow = el('div', { class: 'table-actions' });

      if (!isResolved && inc.incident_id != null) {
        const resolveBtn = el('button', {
          class: 'btn btn-sm btn-outline',
          type: 'button',
          text: 'Resolve',
          'aria-label': 'Resolve' + about,
        });
        resolveBtn.addEventListener('click', () => {
          resolveBtn.disabled = true;
          resolveBtn.textContent = 'Saving…';
          apiRequest('POST', '/api/safety/incidents/' + encodeURIComponent(inc.incident_id) + '/resolve', {
            resolution_notes: 'Reviewed by parent',
          })
            .then(() => {
              inc.resolved = true;
              showToast('Incident marked as resolved', 'success');
              drawTable();
            })
            .catch((err) => {
              showToast((err && (err.detail || err.message)) || 'Could not resolve incident', 'error');
              resolveBtn.disabled = false;
              resolveBtn.textContent = 'Resolve';
            });
        });
        actRow.appendChild(resolveBtn);
      }

      const fpBtn = el('button', {
        class: 'btn btn-sm btn-outline',
        type: 'button',
        text: 'False Positive',
        'aria-label': 'False Positive' + about,
      });
      fpBtn.addEventListener('click', () => {
        fpBtn.disabled = true;
        fpBtn.textContent = 'Reporting…';
        apiRequest('POST', '/api/safety/false-positive', {
          profile_id: profileId,
          message_text: snippet,
          block_reason: incType,
          triggered_keywords: [],
          educator_note: 'Reported from Parent Dashboard',
        })
          .then(() => {
            showToast('False positive report submitted', 'success');
            fpBtn.textContent = 'Reported';
            fpBtn.setAttribute('aria-label', 'Reported' + about);
          })
          .catch((err) => {
            showToast((err && (err.detail || err.message)) || 'Could not submit report', 'error');
            fpBtn.disabled = false;
            fpBtn.textContent = 'False Positive';
          });
      });
      actRow.appendChild(fpBtn);

      return [
        formatTime(inc.created_at || inc.timestamp),
        incType,
        el('span', {
          class: 'badge badge-severity-' + severity,
          text: isTopicNote(inc) ? 'note' : severity,
        }),
        snippet,
        el('span', {
          class: isResolved ? 'badge badge-active' : 'badge badge-severity-major',
          text: isResolved ? 'Resolved' : 'Open',
        }),
        actRow,
      ];
    });
    bodyArea.appendChild(dataTable(['Time', 'Type', 'Severity', 'Content', 'Status', 'Actions'], rows));
  }

  function fetchIncidents() {
    // Only the newest request may draw, so a slow answer for a range the parent
    // has left is never shown under the range now selected.
    const request = ++latestRequest;
    bodyArea.textContent = '';
    bodyArea.appendChild(
      el('div', { class: 'loading' }, [
        el('span', { class: 'spinner' }),
        document.createTextNode(' Loading incidents...'),
      ])
    );

    apiRequest('GET', '/api/safety/incidents/' + encodeURIComponent(profileId) + '?days=' + selectedDays)
      .then((data) => {
        if (request !== latestRequest) return;
        loadedIncidents = (data && data.incidents) || [];
        drawTable();
      })
      .catch((err) => {
        if (request !== latestRequest) return;
        bodyArea.textContent = '';
        bodyArea.appendChild(
          errorCard(
            'Failed to load incidents: ' + ((err && (err.detail || err.message)) || String(err)),
            fetchIncidents
          )
        );
      });
  }

  fetchIncidents();
}

export async function render(container, params) {
  container.textContent = '';

  if (params && params.profileId) {
    renderIncidents(
      container,
      params.profileId,
      params.profileName || 'Child',
      params.days === 'all' ? ALL_DAYS : 30
    );
    return;
  }

  const header = el('div', { class: 'page-header' }, [
    el('h2', { text: 'Safety' }),
    el('p', { text: 'Review and acknowledge safety alerts for your children' }),
  ]);
  container.appendChild(header);

  for (let i = 0; i < 3; i++) container.appendChild(skeleton('card'));

  const parentId = getParentId();
  let alerts = [];
  let profiles = [];
  let allIncidents = [];
  let profilesError = null;
  let alertsError = null;

  try {
    const profileData = await apiRequest(
      'GET',
      '/api/profiles/parent/' + encodeURIComponent(parentId) + '?include_inactive=true'
    );
    profiles = (profileData && profileData.profiles) || [];
  } catch (err) {
    profilesError = (err && (err.detail || err.message)) || 'Could not load child profiles.';
  }

  try {
    const alertData = await apiRequest('GET', '/api/safety/alerts/' + encodeURIComponent(parentId));
    alerts = (alertData && alertData.alerts) || [];
  } catch (err) {
    alertsError = (err && (err.detail || err.message)) || 'Could not load safety alerts.';
  }

  if (profiles.length > 0 && !alertsError) {
    const results = await Promise.allSettled(
      profiles.map((p) =>
        apiRequest('GET', '/api/safety/incidents/' + encodeURIComponent(p.profile_id) + '?days=30')
          .then((d) => (d && d.incidents) || [])
      )
    );
    results.forEach((r) => {
      if (r.status === 'fulfilled') allIncidents = allIncidents.concat(r.value);
    });
  }

  if (!alertsError) {
    window.dispatchEvent(new CustomEvent('sf:alerts-count', { detail: { count: alerts.length } }));
  }

  container.textContent = '';
  container.appendChild(header);

  const bannerSlot = el('div', { class: 'safety-banner-slot' });
  container.appendChild(bannerSlot);

  function updateBanner() {
    bannerSlot.textContent = '';
    if (alertsError) {
      bannerSlot.appendChild(
        errorCard('Safety alerts unavailable: ' + alertsError, () => render(container, params))
      );
    } else {
      bannerSlot.appendChild(renderBanner(deriveSafetyState(alerts, allIncidents)));
    }
  }
  updateBanner();

  if (profilesError) {
    container.appendChild(
      errorCard('Could not load profiles: ' + profilesError, () => render(container, params))
    );
  }

  const alertsSection = el('div', { class: 'alerts-list' });
  if (!alertsError) {
    const handleAcknowledged = (ackedId) => {
      alerts = alerts.filter((a) => String(a.alert_id || a.id) !== String(ackedId));
      window.dispatchEvent(new CustomEvent('sf:alerts-count', { detail: { count: alerts.length } }));
      updateBanner();
      renderAlerts(alertsSection, alerts, profiles, handleAcknowledged);
    };
    renderAlerts(alertsSection, alerts, profiles, handleAcknowledged);
  }
  container.appendChild(alertsSection);

  if (profiles.length > 0) {
    const linksBody = el('div', { class: 'profile-incident-links' });
    profiles.forEach((p) => {
      const btn = el('button', { class: 'btn btn-outline', type: 'button', text: p.name, 'aria-label': p.name + ', view incidents' });
      btn.addEventListener('click', () => {
        location.hash =
          '#/safety?profileId=' + encodeURIComponent(p.profile_id) +
          '&profileName=' + encodeURIComponent(p.name);
      });
      linksBody.appendChild(btn);
    });

    const incidentCard = document.createElement('div');
    incidentCard.className = 'card';
    incidentCard.appendChild(el('div', { class: 'card-header' }, [el('h3', { text: 'View Incidents by Child' })]));
    incidentCard.appendChild(linksBody);
    container.appendChild(incidentCard);
  }
}
