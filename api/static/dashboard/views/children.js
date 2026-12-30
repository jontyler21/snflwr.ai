// views/children.js — Child profile CRUD view
// Endpoints:
//   GET    /api/profiles/parent/{parentId}?include_inactive=true
//   GET    /api/profiles/parent/{parentId}/upcoming-deletions
//   POST   /api/profiles/
//   PATCH  /api/profiles/{profileId}
//   POST   /api/profiles/{profileId}/reactivate
//   DELETE /api/profiles/{profileId}
//   GET    /api/profiles/{profileId}/export (components/exportProfile.js)
//   POST   /api/profiles/{profileId}/chat-login (components/chatLogin.js)
//   POST   /api/parental-consent/revoke
//   /api/parental-consent/voice/… (components/voiceInput.js)

import { describeField, pointToField } from '../core/a11y.js';
import { apiRequest } from '../core/api.js';
import { getParentId } from '../core/session.js';
import { el } from '../core/dom.js';
import { showSafetySetup } from '../components/safetySetup.js';
import { consentDeadline, deletedText } from '../components/deletionNotice.js';
import { askedAgainText, showChatLogin, waitsForConsent } from '../components/chatLogin.js';
import { attachModalA11y } from '../components/modal.js';
import { loadVoice, programText, voiceButton } from '../components/voiceInput.js';
import { exportProfile } from '../components/exportProfile.js';
import { skeleton } from '../components/skeleton.js';
import { showToast } from '../components/toast.js';
import { confirmDialog } from '../components/confirm.js';
import { emptyState } from '../components/emptyState.js';

// Aligned with ProfileManager K-12 validation (ages 5-18, grades K and 1st-12th).
const GRADES = [
  { v: '', l: 'Select grade...' },
  { v: 'kindergarten', l: 'Kindergarten' },
  { v: '1st', l: '1st Grade' }, { v: '2nd', l: '2nd Grade' }, { v: '3rd', l: '3rd Grade' },
  { v: '4th', l: '4th Grade' }, { v: '5th', l: '5th Grade' }, { v: '6th', l: '6th Grade' },
  { v: '7th', l: '7th Grade' }, { v: '8th', l: '8th Grade' }, { v: '9th', l: '9th Grade' },
  { v: '10th', l: '10th Grade' }, { v: '11th', l: '11th Grade' }, { v: '12th', l: '12th Grade' },
];

function normalizeGradeValue(raw) {
  const s = String(raw || '').toLowerCase().trim();
  if (s === 'k' || s === 'kindergarten') return 'kindergarten';
  const map = {
    '1': '1st', '2': '2nd', '3': '3rd', '4': '4th', '5': '5th', '6': '6th',
    '7': '7th', '8': '8th', '9': '9th', '10': '10th', '11': '11th', '12': '12th',
  };
  return map[s] || s;
}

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

// What core/child_age.py does with the number.
const AGE_HINT =
  'The age goes up by itself a year after you enter it. Change it on the birthday to keep it exact.';

function formGroup(labelText, type, id, value, extraAttrs) {
  const group = el('div', { class: 'form-group' });
  group.appendChild(el('label', { for: id, text: labelText }));
  const input = document.createElement('input');
  input.type = type;
  input.id = id;
  if (value !== '' && value != null) input.value = String(value);
  if (extraAttrs) Object.entries(extraAttrs).forEach(([k, v]) => input.setAttribute(k, v));
  group.appendChild(input);
  return group;
}

function gradeSelectGroup(labelText, id, selected) {
  const group = el('div', { class: 'form-group' });
  group.appendChild(el('label', { for: id, text: labelText }));
  const select = document.createElement('select');
  select.id = id;
  const selNorm = normalizeGradeValue(selected);
  GRADES.forEach(({ v, l }) => {
    const opt = document.createElement('option');
    opt.value = v;
    opt.textContent = l;
    if (v === selNorm) opt.selected = true;
    select.appendChild(opt);
  });
  group.appendChild(select);
  return group;
}

function showFormError(container, message, input) {
  container.textContent = '';
  container.appendChild(el('div', { class: 'msg-error', role: 'alert', text: message }));
  if (input) pointToField(input, container);
}

function showCreateProfileModal(parentId, onSuccess) {
  const overlay = el('div', { class: 'modal-overlay' });
  const modal = el('div', {
    class: 'modal',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'create-profile-title',
  });

  const header = el('div', { class: 'modal-header' });
  header.appendChild(el('h3', { id: 'create-profile-title', text: 'Add Child Profile' }));
  const closeBtn = el('button', {
    class: 'btn-icon modal-close',
    type: 'button',
    'aria-label': 'Close',
    text: '×',
  });
  header.appendChild(closeBtn);

  const form = el('form', { novalidate: '' });
  const body = el('div', { class: 'modal-body' });
  const errBox = el('div', { id: 'modal-error' });
  body.appendChild(errBox);
  body.appendChild(formGroup("Child's Name", 'text', 'new-name', '', { required: '' }));

  const row = el('div', { class: 'form-row' });
  row.appendChild(formGroup('Age (5–18)', 'number', 'new-age', '', { min: '5', max: '18', required: '' }));
  row.appendChild(gradeSelectGroup('Grade', 'new-grade', ''));
  body.appendChild(row);
  const ageHint = el('div', { class: 'hint', text: AGE_HINT });
  body.appendChild(ageHint);
  describeField(row.querySelector('input'), ageHint);

  // Inform parents transparently about the real email-based COPPA flow next (no
  // contradictory pre-creation checkbox claiming verification already happened).
  const coppaNotice = el('div', {
    class: 'msg-info coppa-notice',
    role: 'status',
    text: 'Children under 13 require verifiable parental consent (COPPA). After you create this profile, you can email yourself the consent form.',
  });
  coppaNotice.hidden = true;
  body.appendChild(coppaNotice);

  const footer = el('div', { class: 'modal-footer' });
  const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
  const createBtn = el('button', { class: 'btn btn-primary', type: 'submit', text: 'Create Profile' });
  footer.appendChild(cancelBtn);
  footer.appendChild(createBtn);

  form.appendChild(body);
  form.appendChild(footer);
  modal.appendChild(header);
  modal.appendChild(form);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);

  const close = attachModalA11y(overlay, modal);
  closeBtn.addEventListener('click', close);
  cancelBtn.addEventListener('click', close);
  document.getElementById('new-name').focus();

  const ageInput = document.getElementById('new-age');
  function syncNotice() {
    const a = parseInt(ageInput.value, 10);
    coppaNotice.hidden = !(!isNaN(a) && a >= 5 && a < 13);
  }
  ageInput.addEventListener('input', syncNotice);
  syncNotice();

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    errBox.textContent = '';
    const nameInput = document.getElementById('new-name');
    const ageInput = document.getElementById('new-age');
    const gradeInput = document.getElementById('new-grade');
    const name = nameInput.value.trim();
    const age = parseInt(ageInput.value, 10);
    const grade = gradeInput.value;

    if (!name) { showFormError(errBox, 'Name is required', nameInput); return; }
    if (isNaN(age) || age < 5 || age > 18) { showFormError(errBox, 'Age must be between 5 and 18 (K-12)', ageInput); return; }
    if (!grade) { showFormError(errBox, 'Grade is required', gradeInput); return; }

    createBtn.disabled = true;
    createBtn.textContent = 'Creating…';

    apiRequest('POST', '/api/profiles/', {
      parent_id: parentId,
      name,
      age,
      grade_level: grade,
      model_role: 'student',
      parental_consent_verified: false,
    })
      .then((created) => {
        close();
        const showSetup = () => showSafetySetup({ profile: created, onDone: onSuccess });
        if (waitsForConsent({ age })) {
          showSetup();
          return;
        }
        showChatLogin({ profile: created, doneText: 'Continue', onDone: showSetup });
      })
      .catch((err) => {
        showFormError(errBox, (err && (err.detail || err.message)) || 'Create failed');
        createBtn.disabled = false;
        createBtn.textContent = 'Create Profile';
      });
  });
}

function showEditProfileModal(profile, onSuccess) {
  const overlay = el('div', { class: 'modal-overlay' });
  const modal = el('div', {
    class: 'modal',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'edit-profile-title',
  });

  const header = el('div', { class: 'modal-header' });
  header.appendChild(el('h3', { id: 'edit-profile-title', text: 'Edit Profile: ' + profile.name }));
  const closeBtn = el('button', {
    class: 'btn-icon modal-close',
    type: 'button',
    'aria-label': 'Close',
    text: '×',
  });
  header.appendChild(closeBtn);

  const form = el('form', { novalidate: '' });
  const body = el('div', { class: 'modal-body' });
  const errBox = el('div', { id: 'modal-error' });
  body.appendChild(errBox);
  body.appendChild(formGroup('Name', 'text', 'edit-name', profile.name, { required: '' }));

  const row = el('div', { class: 'form-row' });
  row.appendChild(formGroup('Age (5–18)', 'number', 'edit-age', profile.age, { min: '5', max: '18', required: '' }));
  row.appendChild(gradeSelectGroup('Grade', 'edit-grade', profile.grade_level || profile.grade));
  body.appendChild(row);
  const ageHint = el('div', { class: 'hint', text: AGE_HINT });
  body.appendChild(ageHint);
  describeField(row.querySelector('input'), ageHint);

  // Preserve 0 (= unlimited) instead of coalescing falsy 0 to 120.
  const currentLimit =
    profile.daily_time_limit_minutes != null ? profile.daily_time_limit_minutes : 120;
  const timeLimitGroup = formGroup(
    'Daily Time Limit (minutes)',
    'number',
    'edit-time-limit',
    currentLimit,
    { min: '0', max: '1440' }
  );
  const limitHint = el('div', { class: 'hint', text: '0 = unlimited, max 1440 (24 hours)' });
  timeLimitGroup.appendChild(limitHint);
  describeField(timeLimitGroup.querySelector('input'), limitHint);
  body.appendChild(timeLimitGroup);

  const footer = el('div', { class: 'modal-footer' });
  const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
  const saveBtn = el('button', { class: 'btn btn-primary', type: 'submit', text: 'Save Changes' });
  footer.appendChild(cancelBtn);
  footer.appendChild(saveBtn);

  form.appendChild(body);
  form.appendChild(footer);
  modal.appendChild(header);
  modal.appendChild(form);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);

  const close = attachModalA11y(overlay, modal);
  closeBtn.addEventListener('click', close);
  cancelBtn.addEventListener('click', close);
  document.getElementById('edit-name').focus();

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    errBox.textContent = '';

    const nameInput = document.getElementById('edit-name');
    const ageInput = document.getElementById('edit-age');
    const gradeInput = document.getElementById('edit-grade');
    const name = nameInput.value.trim();
    const age = parseInt(ageInput.value, 10);
    const grade = gradeInput.value;
    const limitInput = document.getElementById('edit-time-limit');
    const tl = parseInt(limitInput.value, 10);

    if (!name) { showFormError(errBox, 'Name is required', nameInput); return; }
    if (isNaN(age) || age < 5 || age > 18) { showFormError(errBox, 'Age must be between 5 and 18 (K-12)', ageInput); return; }
    if (!grade) { showFormError(errBox, 'Grade is required', gradeInput); return; }
    if (isNaN(tl) || tl < 0 || tl > 1440) { showFormError(errBox, 'Daily time limit must be between 0 and 1440', limitInput); return; }

    saveBtn.disabled = true;
    saveBtn.textContent = 'Saving…';

    apiRequest('PATCH', '/api/profiles/' + encodeURIComponent(profile.profile_id), {
      name,
      age,
      grade_level: grade,
      daily_time_limit_minutes: tl,
    })
      .then(() => {
        close();
        showToast('Profile updated', 'success');
        onSuccess();
      })
      .catch((err) => {
        showFormError(errBox, (err && (err.detail || err.message)) || 'Update failed');
        saveBtn.disabled = false;
        saveBtn.textContent = 'Save Changes';
      });
  });
}

async function loadProfiles(container) {
  container.textContent = '';

  const header = el('div', { class: 'page-header' });
  const headerActions = el('div', { class: 'header-actions' });
  const addBtn = el('button', { class: 'btn btn-primary', id: 'add-child-btn', type: 'button', text: '+ Add Child' });
  addBtn.disabled = true; // until the page is loaded, so that no press is lost
  headerActions.appendChild(addBtn);
  header.appendChild(el('h2', { text: 'Children' }));
  header.appendChild(el('p', { text: "Manage your children's profiles, daily limits, and COPPA consent" }));
  header.appendChild(headerActions);
  container.appendChild(header);

  const skeletons = el('div', { class: 'card-grid children-grid' });
  for (let i = 0; i < 3; i++) skeletons.appendChild(skeleton('card'));
  container.appendChild(skeletons);

  const parentId = getParentId();
  let profiles = [];
  let loadError = null;
  // Loaded alongside. The Overview says so when it cannot be read; here the date is
  // only left out.
  const deletionsLoad = apiRequest(
    'GET',
    '/api/profiles/parent/' + encodeURIComponent(parentId) + '/upcoming-deletions'
  )
    .then((d) => (d && d.deletions) || [])
    .catch(() => []);
  const voiceLoad = loadVoice();

  try {
    const data = await apiRequest(
      'GET',
      '/api/profiles/parent/' + encodeURIComponent(parentId) + '?include_inactive=true'
    );
    profiles = (data && data.profiles) || [];
  } catch (err) {
    loadError = (err && (err.detail || err.message)) || 'Could not load child profiles.';
  }

  const deletions = await deletionsLoad;
  const voice = await voiceLoad;

  skeletons.remove();

  addBtn.addEventListener('click', () => {
    showCreateProfileModal(parentId, () => loadProfiles(container));
  });
  addBtn.disabled = false;

  if (loadError) {
    const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
    retryBtn.addEventListener('click', () => loadProfiles(container));
    container.appendChild(
      el('div', { class: 'error-card', role: 'alert' }, [
        el('div', { class: 'error-card__text', text: loadError }),
        retryBtn,
      ])
    );
    return;
  }

  if (profiles.length === 0) {
    container.appendChild(
      emptyState({ icon: 'children', text: 'No child profiles yet. Click "Add Child" to create one.' })
    );
    return;
  }

  const cardGrid = el('div', { class: 'card-grid children-grid' });
  profiles.forEach((p) => {
    const initial = (p.name || '?')[0].toUpperCase();
    const lastActive = p.last_active ? timeAgo(p.last_active) : 'Never';
    const limitMinutes = p.daily_time_limit_minutes != null ? p.daily_time_limit_minutes : 120;
    const limitLabel = limitMinutes === 0 ? 'Unlimited' : limitMinutes + ' min/day';

    const avatar = el('div', { class: 'profile-avatar', 'aria-hidden': 'true', text: initial });
    const badges = [
      p.is_active
        ? el('span', { class: 'badge badge-active', text: 'Active' })
        : el('span', { class: 'badge badge-inactive', text: 'Inactive' }),
    ];
    if (waitsForConsent(p)) {
      badges.push(el('span', { class: 'badge badge-severity-major coppa-badge', text: 'COPPA Pending' }));
    }
    if (p.is_active && !p.has_chat_login && !waitsForConsent(p)) {
      badges.push(el('span', { class: 'badge badge-severity-major', text: 'No chat login' }));
    }

    const nameEl = el('div', { class: 'profile-name' }, [
      el('h3', { text: p.name }),
      ...badges,
    ]);
    const rawGrade = normalizeGradeValue(p.grade_level || p.grade || '');
    const gradeObj = GRADES.find((g) => g.v === rawGrade);
    const gradeLabel = gradeObj && gradeObj.v ? gradeObj.l : (p.grade_level || p.grade || 'Grade N/A');
    const metaEl = el('div', {
      class: 'profile-meta',
      text: 'Age ' + p.age + ' · ' + gradeLabel + ' · Limit: ' + limitLabel,
    });
    const nameMeta = el('div', {}, [nameEl, metaEl]);
    const profileTop = el('div', { class: 'profile-top' }, [avatar, nameMeta]);

    const statsEl = el('div', { class: 'profile-stats' }, [
      el('div', { class: 'profile-stat' }, [
        el('div', { class: 'value', text: String(p.total_sessions || 0) }),
        el('div', { class: 'label', text: 'Sessions' }),
      ]),
      el('div', { class: 'profile-stat' }, [
        el('div', { class: 'value', text: String(p.total_questions || 0) }),
        el('div', { class: 'label', text: 'Questions' }),
      ]),
    ]);

    const lastActiveEl = el('div', {
      class: 'profile-last-active',
      text: 'Last active: ' + lastActive,
    });

    const deadline =
      waitsForConsent(p) ? consentDeadline(deletions, p.profile_id) : '';

    const actions = el('div', { class: 'profile-actions' });

    if (waitsForConsent(p)) {
      const coppaBtn = el('button', {
        class: 'btn btn-sm btn-warning',
        type: 'button',
        text: 'Complete COPPA Consent',
        'aria-label': 'Complete COPPA Consent for ' + p.name,
      });
      coppaBtn.addEventListener('click', () => {
        showSafetySetup({ profile: p, onDone: () => loadProfiles(container) });
      });
      actions.appendChild(coppaBtn);
    }

    if (p.is_active && !waitsForConsent(p)) {
      const loginBtn = el('button', {
        class: 'btn btn-sm ' + (p.has_chat_login ? 'btn-outline' : 'btn-warning'),
        type: 'button',
        text: p.has_chat_login ? 'New Chat Password' : 'Create Chat Login',
        'aria-label': (p.has_chat_login ? 'New Chat Password for ' : 'Create Chat Login for ') + p.name,
      });
      loginBtn.addEventListener('click', () => {
        const show = () => showChatLogin({ profile: p, onDone: () => loadProfiles(container) });
        if (!p.has_chat_login) {
          show();
          return;
        }
        confirmDialog({
          title: 'Make a new chat password?',
          message:
            p.name + "'s current password stops working. " + p.name +
            ' has to sign in again with the new one.',
          confirmText: 'Make New Password',
        }).then((ok) => { if (ok) show(); });
      });
      actions.appendChild(loginBtn);
    }

    const speaks = !!voice && voice.allowed.includes(p.profile_id);
    if (voice && p.is_active && (speaks || !waitsForConsent(p))) {
      actions.appendChild(
        voiceButton({ profile: p, isOn: speaks, onDone: () => loadProfiles(container) })
      );
    }
    const voiceNote = speaks ? programText(p.name, voice.program) : '';

    const editBtn = el('button', { class: 'btn btn-sm btn-primary', type: 'button', text: 'Edit', 'aria-label': 'Edit ' + p.name });
    editBtn.addEventListener('click', () => showEditProfileModal(p, () => loadProfiles(container)));
    actions.appendChild(editBtn);

    if (p.is_active) {
      const deactivateBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Deactivate', 'aria-label': 'Deactivate ' + p.name });
      deactivateBtn.addEventListener('click', () => {
        confirmDialog({
          title: 'Deactivate profile?',
          message:
            'Deactivate ' + p.name + "'s profile? They won't be able to use the " +
            'tutor until you reactivate it.',
          confirmText: 'Deactivate',
          danger: true,
        }).then((ok) => {
          if (!ok) return;
          apiRequest('DELETE', '/api/profiles/' + encodeURIComponent(p.profile_id))
            .then(() => {
              showToast(p.name + "'s profile deactivated", 'success');
              loadProfiles(container);
            })
            .catch((err) => showToast((err && err.detail) || 'Deactivation failed', 'error'));
        });
      });
      actions.appendChild(deactivateBtn);
    } else {
      const reactivateBtn = el('button', { class: 'btn btn-sm btn-success', type: 'button', text: 'Reactivate', 'aria-label': 'Reactivate ' + p.name });
      reactivateBtn.addEventListener('click', () => {
        reactivateBtn.disabled = true;
        apiRequest('POST', '/api/profiles/' + encodeURIComponent(p.profile_id) + '/reactivate')
          .then(() => {
            showToast(p.name + "'s profile reactivated", 'success');
            loadProfiles(container);
          })
          .catch((err) => {
            showToast((err && err.detail) || 'Reactivation failed', 'error');
            reactivateBtn.disabled = false;
          });
      });
      actions.appendChild(reactivateBtn);
    }

    const incidentsBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Incidents', 'aria-label': 'Incidents of ' + p.name });
    incidentsBtn.addEventListener('click', () => {
      location.hash =
        '#/safety?profileId=' + encodeURIComponent(p.profile_id) +
        '&profileName=' + encodeURIComponent(p.name);
    });
    actions.appendChild(incidentsBtn);

    const exportBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Export Data', 'aria-label': 'Export Data of ' + p.name });
    exportBtn.addEventListener('click', () => exportProfile(p.profile_id, p.name));
    actions.appendChild(exportBtn);

    // COPPA §312.6: a parent can refuse further collection and have the child's
    // data deleted. Revocation cascade-deletes every record (irreversible).
    const deleteBtn = el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: 'Delete All Data', 'aria-label': 'Delete All Data of ' + p.name });
    deleteBtn.addEventListener('click', () => {
      confirmDialog({
        title: 'Delete all of ' + p.name + "'s data?",
        message:
          'This withdraws your consent and permanently deletes ' + p.name + "'s " +
          'profile, conversations, study notes, safety records and learning history. It cannot ' +
          'be undone. Use Export Data first if you want a copy.',
        confirmText: 'Delete permanently',
        danger: true,
      }).then((ok) => {
        if (!ok) return;
        apiRequest('POST', '/api/parental-consent/revoke', {
          profile_id: p.profile_id,
          reason: 'Parent deleted data from dashboard',
        })
          .then((res) => {
            showToast(deletedText(p.name, res), 'success');
            loadProfiles(container);
          })
          .catch((err) => showToast((err && err.detail) || 'Deletion failed', 'error'));
      });
    });
    actions.appendChild(deleteBtn);

    const profileCard = el('div', { class: 'profile-card' + (p.is_active ? '' : ' inactive') }, [
      profileTop,
      statsEl,
      lastActiveEl,
      ...(askedAgainText(p)
        ? [el('div', { class: 'profile-deadline', text: askedAgainText(p) })]
        : []),
      ...(deadline
        ? [el('div', { class: 'profile-deadline', text: 'Without your consent, this profile is deleted on ' + deadline + '.' })]
        : []),
      ...(voiceNote ? [el('div', { class: 'hint', text: voiceNote })] : []),
      actions,
    ]);
    cardGrid.appendChild(profileCard);
  });

  container.appendChild(cardGrid);
}

export async function render(container) {
  await loadProfiles(container);
}
