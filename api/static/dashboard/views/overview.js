// views/overview.js — Overview view
// Fetches profiles, per-child safety alerts/incidents, renders banner + activity cards.

import { apiRequest } from '../core/api.js';
import { getParentId } from '../core/session.js';
import { deriveSafetyState, unresolvedUnchecked } from '../core/safety.js';
import { el } from '../core/dom.js';
import { renderBanner } from '../components/banner.js';
import { statCard } from '../components/card.js';
import { skeleton } from '../components/skeleton.js';
import { emptyState } from '../components/emptyState.js';
import { showSafetySetup } from '../components/safetySetup.js';
import { askedAgainText } from '../components/chatLogin.js';
import { uncheckedNotice } from '../components/uncheckedNotice.js';
import { deletionNotice, deletionNotices } from '../components/deletionNotice.js';
import {
  emailAlertsNotice,
  emailAlertsOff,
  emailFailingNotice,
  emailFailingReason,
} from '../components/emailAlertsNotice.js';
import { safetyCheckBehind, safetyCheckNotice } from '../components/safetyCheckNotice.js';
import { policyNotices } from '../components/policyNotice.js';
import { pausedNotice } from '../components/pausedNotice.js';
import { updateNotice } from '../components/updateNotice.js';
import { safetyContactMissing, safetyContactNotice } from '../components/safetyContactNotice.js';

function timeAgo(iso) {
  if (!iso) return 'Never';
  try {
    const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
    if (diff < 60) return 'Just now';
    if (diff < 3600) return Math.floor(diff / 60) + 'm ago';
    if (diff < 86400) return Math.floor(diff / 3600) + 'h ago';
    return Math.floor(diff / 86400) + 'd ago';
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

export async function render(container) {
  container.textContent = '';

  const header = el('div', { class: 'page-header' }, [
    el('h2', { text: 'Welcome Back' }),
    el('p', { text: "Here is an overview of your children's activity" }),
  ]);
  container.appendChild(header);

  const skeletonRow = el('div', { class: 'stat-row' });
  for (let i = 0; i < 3; i++) skeletonRow.appendChild(skeleton('card'));
  container.appendChild(skeletonRow);

  const parentId = getParentId();

  // Loaded alongside the rest so it adds no wait. The notice is shown only when
  // the server says email is off, so a failure here just means no notice.
  const accountLoad = apiRequest('GET', '/api/auth/account').catch(() => null);
  let deletionsError = false;
  const deletionsLoad = apiRequest(
    'GET',
    '/api/profiles/parent/' + encodeURIComponent(parentId) + '/upcoming-deletions'
  )
    .then((d) => (d && d.deletions) || [])
    .catch(() => {
      deletionsError = true;
      return [];
    });

  let profiles = [];
  let allAlerts = [];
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
    allAlerts = (alertData && alertData.alerts) || [];
  } catch (err) {
    alertsError = (err && (err.detail || err.message)) || 'Could not load safety alerts.';
  }

  if (profiles.length > 0 && !alertsError) {
    const incidentResults = await Promise.allSettled(
      profiles.map((p) =>
        apiRequest('GET', '/api/safety/incidents/' + encodeURIComponent(p.profile_id) + '?days=30')
          .then((d) => (d && d.incidents) || [])
      )
    );
    incidentResults.forEach((r) => {
      if (r.status === 'fulfilled') allIncidents = allIncidents.concat(r.value);
    });
  }

  const account = await accountLoad;
  const deletions = await deletionsLoad;

  // Sync sidebar badge count when alerts loaded cleanly
  if (!alertsError) {
    window.dispatchEvent(new CustomEvent('sf:alerts-count', { detail: { count: allAlerts.length } }));
  }

  container.textContent = '';
  container.appendChild(header);

  // Never show a false-positive green "All clear" banner if safety data failed to load.
  if (alertsError) {
    container.appendChild(
      errorCard('Safety status unavailable: ' + alertsError, () => render(container))
    );
  } else {
    const safetyState = deriveSafetyState(allAlerts, allIncidents);
    container.appendChild(renderBanner(safetyState));
  }

  profiles.forEach((profile) => {
    const incidents = unresolvedUnchecked(allIncidents).filter((i) => i.profile_id === profile.profile_id);
    if (incidents.length > 0) {
      container.appendChild(uncheckedNotice({ profile, incidents, onReviewed: () => render(container) }));
    }
  });

  deletionNotices(deletions, profiles).forEach((notice) => container.appendChild(deletionNotice(notice)));
  if (deletionsError) {
    container.appendChild(
      errorCard('Could not check whether anything will be deleted soon.', () => render(container))
    );
  }

  policyNotices(account, () => render(container)).forEach((notice) => container.appendChild(notice));
  if (account && account.tutor_paused) container.appendChild(pausedNotice(account));
  if (account && account.newer_version) container.appendChild(updateNotice(account.newer_version));
  if (emailAlertsOff(account)) container.appendChild(emailAlertsNotice(account));
  if (emailFailingReason(account)) container.appendChild(emailFailingNotice(account));
  if (safetyCheckBehind(account)) container.appendChild(safetyCheckNotice());
  if (safetyContactMissing(account)) container.appendChild(safetyContactNotice(account));

  if (profilesError) {
    container.appendChild(
      errorCard('Could not load profiles: ' + profilesError, () => render(container))
    );
  }

  let totalSessions = 0;
  profiles.forEach((p) => {
    totalSessions += p.total_sessions || 0;
  });

  const statRow = el('div', { class: 'stat-row' });
  statRow.appendChild(statCard({ label: 'Children', value: profilesError ? '—' : profiles.length, href: '#/children' }));
  statRow.appendChild(statCard({ label: 'Total Sessions', value: profilesError ? '—' : totalSessions, href: '#/activity' }));
  statRow.appendChild(statCard({ label: 'Pending Alerts', value: alertsError ? '—' : allAlerts.length, href: '#/safety' }));
  container.appendChild(statRow);

  // Pending action cards — interactive COPPA consent verification
  const pendingActions = [];
  profiles.forEach((p) => {
    if (p.age < 13 && !p.parental_consent_verified) {
      const verifyBtn = el('button', {
        class: 'btn btn-sm btn-primary',
        type: 'button',
        text: 'Complete COPPA Consent',
      });
      verifyBtn.setAttribute('aria-label', 'Complete COPPA Consent for ' + p.name);
      verifyBtn.addEventListener('click', () => {
        showSafetySetup({ profile: p, onDone: () => render(container) });
      });
      pendingActions.push(
        el('div', { class: 'alert-card severity-high' }, [
          el('div', { class: 'alert-content' }, [
            el('h3', { class: 'alert-type', text: 'COPPA Consent Required' }),
            el('div', { class: 'alert-detail', text: askedAgainText(p) || p.name + ' is under 13 and requires verified parental consent before chatting.' }),
          ]),
          verifyBtn,
        ])
      );
    }
  });

  if (pendingActions.length > 0) {
    const actionsSection = el('div', { class: 'page-section' });
    actionsSection.appendChild(el('h3', { class: 'section-title', text: 'Action Required' }));
    pendingActions.forEach((a) => actionsSection.appendChild(a));
    container.appendChild(actionsSection);
  }

  if (!profilesError && profiles.length === 0) {
    container.appendChild(
      emptyState({ icon: 'children', text: 'No child profiles yet. Go to Children to add one.' })
    );
  } else if (profiles.length > 0) {
    const cardGrid = el('div', { class: 'card-grid' });
    profiles.forEach((p) => {
      const initial = (p.name || '?')[0].toUpperCase();
      const lastActive = p.last_active ? timeAgo(p.last_active) : 'Never';
      const sessions = p.total_sessions || 0;
      const childAlerts = allAlerts.filter((a) => a.profile_id === p.profile_id).length;

      const badges = [];
      if (!p.is_active) {
        badges.push(el('span', { class: 'badge badge-inactive', text: 'Inactive' }));
      }
      if (p.age < 13 && !p.parental_consent_verified) {
        badges.push(el('span', { class: 'badge badge-severity-major coppa-badge', text: 'COPPA Pending' }));
      }

      const avatar = el('div', { class: 'profile-avatar', 'aria-hidden': 'true', text: initial });
      const nameEl = el('div', { class: 'profile-name' }, [
        el('h3', { text: p.name }),
        ...badges,
      ]);
      const metaEl = el('div', {
        class: 'profile-meta',
        text: 'Age ' + p.age + ' · ' + (p.grade_level || p.grade || 'N/A'),
      });
      const nameMeta = el('div', {}, [nameEl, metaEl]);
      const profileTop = el('div', { class: 'profile-top' }, [avatar, nameMeta]);

      const statsEl = el('div', { class: 'profile-stats' }, [
        el('div', { class: 'profile-stat' }, [
          el('div', { class: 'value', text: String(sessions) }),
          el('div', { class: 'label', text: sessions === 1 ? 'Session' : 'Sessions' }),
        ]),
        el('div', { class: 'profile-stat' }, [
          el('div', { class: 'value', text: alertsError ? '—' : String(childAlerts) }),
          el('div', { class: 'label', text: childAlerts === 1 ? 'Alert' : 'Alerts' }),
        ]),
      ]);

      const lastActiveEl = el('div', { class: 'profile-last-active', text: 'Last active: ' + lastActive });

      const quickLinks = el('div', { class: 'profile-quick-links' }, [
        el('a', { class: 'btn btn-sm btn-outline', href: '#/children', text: 'Manage', 'aria-label': 'Manage ' + p.name }),
        el('a', {
          class: 'btn btn-sm btn-outline',
          href: '#/activity?profileId=' + encodeURIComponent(p.profile_id),
          text: 'Activity',
          'aria-label': 'Activity of ' + p.name,
        }),
        el('a', {
          class: 'btn btn-sm btn-outline',
          href: '#/safety?profileId=' + encodeURIComponent(p.profile_id) + '&profileName=' + encodeURIComponent(p.name),
          text: 'Incidents',
          'aria-label': 'Incidents of ' + p.name,
        }),
      ]);

      const profileCard = el(
        'div',
        { class: 'profile-card' + (p.is_active ? '' : ' inactive') },
        [profileTop, statsEl, lastActiveEl, quickLinks]
      );

      cardGrid.appendChild(profileCard);
    });
    container.appendChild(cardGrid);
  }
}
