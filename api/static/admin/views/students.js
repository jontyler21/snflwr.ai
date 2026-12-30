// views/students.js — Student Profiles, Parent Assignment, Bulk Import, and Incidents.

import { apiJson, session } from '../core/api.js';
import { clear, el, emptyStateEl, fmtTime, formatGrade, loadingEl, tableArea, timeAgo, withIcon } from '../core/dom.js';
import { announceWhenSettled } from '/dashboard/static/core/a11y.js';
import { confirmDialog, mkGradeSelect, mkInput, openModal, paginationBar, showErr } from '../components/modal.js';
import { GROUP_SIZE, inGroups, showPasswordList, whoCanGetPasswords } from '../components/passwordList.js';
import { toast, toastDeleted } from '../components/toast.js';
import { formatIncidentTypeLabel } from '/dashboard/static/core/safety.js';

const PAGE_SIZE = 50;

export function showIncidentsModal(profileId, childName) {
  openModal({
    title: 'Safety Incidents: ' + (childName || 'Student'),
    wide: true,
    buildBody: () => {
      const body = el('div', { class: 'modal-body' }, [loadingEl('Loading incidents…')]);

      async function load() {
        clear(body);
        body.appendChild(loadingEl('Loading incidents…'));
        try {
          const data = await apiJson('GET', '/api/safety/incidents/' + encodeURIComponent(profileId) + '?days=90');
          const incidents = data.incidents || [];
          clear(body);
          if (incidents.length === 0) {
            body.appendChild(emptyStateEl('✅', 'No safety incidents recorded in the last 90 days.'));
            return;
          }

          const tbody = el('tbody');
          incidents.forEach((inc) => {
            const sev = String(inc.severity || 'minor').toLowerCase();
            const isResolved = Boolean(inc.resolved || inc.is_resolved || inc.resolved_at);
            const tdAction = el('td');
            if (!isResolved && inc.incident_id != null) {
              const resBtn = el('button', {
                class: 'btn btn-sm btn-outline', type: 'button', text: 'Resolve',
                'aria-label': `Resolve: ${formatIncidentTypeLabel(inc.incident_type || inc.type)}, ${fmtTime(inc.created_at || inc.timestamp)}`,
              });
              resBtn.addEventListener('click', async () => {
                resBtn.disabled = true;
                try {
                  await apiJson('POST', '/api/safety/incidents/' + encodeURIComponent(inc.incident_id) + '/resolve', {
                    resolution_notes: 'Resolved by administrator',
                  });
                  toast('Incident marked resolved', 'success');
                  load();
                } catch (err) {
                  toast(err.message || 'Could not resolve incident', 'error');
                  resBtn.disabled = false;
                }
              });
              tdAction.appendChild(resBtn);
            } else {
              tdAction.appendChild(el('span', { class: 'badge badge-active', text: 'Resolved' }));
            }

            tbody.appendChild(
              el('tr', {}, [
                el('td', { class: 'cell-sub', text: fmtTime(inc.created_at || inc.timestamp) }),
                el('td', { text: formatIncidentTypeLabel(inc.incident_type || inc.type) }),
                el('td', {}, [el('span', { class: 'badge badge-' + sev, text: sev })]),
                el('td', { class: 'cell-sub', text: inc.content_snippet || inc.content || '—' }),
                tdAction,
              ])
            );
          });

          body.appendChild(
            tableArea('Safety incidents',
              el('table', {}, [
                el('thead', {}, [
                  el('tr', {}, [
                    el('th', { text: 'Time' }),
                    el('th', { text: 'Type' }),
                    el('th', { text: 'Severity' }),
                    el('th', { text: 'Content' }),
                    el('th', { text: 'Status' }),
                  ]),
                ]),
                tbody,
              ])
            )
          );
        } catch (err) {
          clear(body);
          body.appendChild(el('div', { class: 'msg msg-error', role: 'alert', text: 'Failed to load incidents: ' + err.message }));
        }
      }

      load();
      return body;
    },
    buildFooter: ({ close }) => {
      const doneBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Close' });
      doneBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [doneBtn]);
    },
  });
}

async function showAddStudentModal(onCreated) {
  let parentAccounts = [];
  try {
    const res = await apiJson('GET', '/api/admin/accounts?limit=200&offset=0');
    parentAccounts = res.accounts || [];
  } catch (_) {
    parentAccounts = [];
  }

  const errBox = el('div');

  openModal({
    title: 'Add New Student',
    buildBody: ({ close }) => {
      const parentSelect = el('select', { id: 'add-st-parent' });
      if (session.adminId) {
        parentSelect.appendChild(
          el('option', {
            value: session.adminId,
            text: `Admin (${session.email || 'current account'})`,
          })
        );
      }
      parentAccounts.forEach((a) => {
        parentSelect.appendChild(
          el('option', {
            value: a.parent_id,
            text: `${a.name || 'Unnamed'} (${a.email})`,
          })
        );
      });

      const limitGroup = mkInput('Daily Time Limit (minutes)', 'number', 'add-st-limit', '120', {
        min: '0',
        max: '1440',
        hint: '0 = unlimited. Default is 120 minutes.',
      });

      const form = el('form', { id: 'add-student-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          mkInput('Student Name', 'text', 'add-st-name', '', { required: true }),
          el('div', { class: 'form-group' }, [
            el('label', { for: 'add-st-parent', text: 'Assign to Parent / Owner' }),
            parentSelect,
          ]),
          el('div', { class: 'form-row' }, [
            mkInput('Age (5–18)', 'number', 'add-st-age', '', { min: '5', max: '18', required: true }),
            mkGradeSelect('Grade', 'add-st-grade', ''),
          ]),
          el('div', { class: 'hint', text: 'The age goes up by itself a year after it was entered, or on the birthday if a date of birth was imported.' }),
          limitGroup,
          el('div', { class: 'modal-section-label', text: 'Chat Account Login (Open WebUI)' }),
          el('div', {
            class: 'hint',
            text: 'Optional: provide email & password to automatically create a linked chat login. ' +
              'For a student under 13, make it with "Create Login" after a parent has confirmed consent.',
          }),
          mkInput('Student Chat Email', 'email', 'add-st-email', ''),
          mkInput('Student Chat Password', 'password', 'add-st-pass', '', { minlength: 8 }),
        ]),
      ]);

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        const name = document.getElementById('add-st-name').value.trim();
        const parent_id = parentSelect.value;
        const age = parseInt(document.getElementById('add-st-age').value, 10);
        const grade_level = document.getElementById('add-st-grade').value;
        const limit = parseInt(document.getElementById('add-st-limit').value, 10);
        const email = document.getElementById('add-st-email').value.trim();
        const password = document.getElementById('add-st-pass').value;

        if (!name) { showErr(errBox, 'Student name is required.', document.getElementById('add-st-name')); return; }
        if (!parent_id) { showErr(errBox, 'Please select a parent or admin owner.', parentSelect); return; }
        if (isNaN(age) || age < 5 || age > 18) { showErr(errBox, 'Age must be between 5 and 18 (K-12).', document.getElementById('add-st-age')); return; }
        if (!grade_level) { showErr(errBox, 'Please select a grade.', document.getElementById('add-st-grade')); return; }
        if ((email && !password) || (!email && password)) {
          showErr(
            errBox,
            'Provide both chat email and password, or leave both blank.',
            document.getElementById(email ? 'add-st-pass' : 'add-st-email')
          );
          return;
        }
        if (password && password.length < 8) {
          showErr(errBox, 'Chat password must be at least 8 characters.', document.getElementById('add-st-pass'));
          return;
        }

        const btn = document.getElementById('save-student-btn');
        btn.disabled = true;
        btn.textContent = 'Creating…';
        try {
          const payload = {
            parent_id,
            name,
            age,
            grade_level,
            daily_time_limit_minutes: isNaN(limit) ? 120 : limit,
          };
          if (email && password) {
            payload.email = email;
            payload.password = password;
          }
          const created = await apiJson('POST', '/api/admin/profiles', payload);
          close();
          toast(created.message || 'Student profile created', 'success');
          onCreated();
        } catch (err) {
          showErr(errBox, err.message || 'Creation failed.');
          btn.disabled = false;
          btn.textContent = 'Create Student';
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      const saveBtn = el('button', {
        class: 'btn btn-primary',
        id: 'save-student-btn',
        type: 'submit',
        form: 'add-student-form',
        text: 'Create Student',
      });
      cancelBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [cancelBtn, saveBtn]);
    },
  });
}

// What the school says when it consents in place of the parents (COPPA).
const SCHOOL_CONSENT_TEXT =
  'The school consents for the parents of the students under 13. It may do so, it uses snflwr.ai ' +
  'for schoolwork only, and it has told the parents what snflwr.ai collects and why.';

/** Asks for the school and for who consents, which the record of the consent has to name. */
function schoolConsentFields(prefix, hidden, savedWith = 'each student under 13') {
  const school = el('input', {
    type: 'text', id: prefix + '-school-name', maxlength: '200', autocomplete: 'organization',
  });
  const signer = el('input', {
    type: 'text', id: prefix + '-consent-by', maxlength: '200', autocomplete: 'name',
    placeholder: 'Pat Doe, principal',
  });
  const box = el('div', { id: prefix + '-consent-fields', hidden }, [
    el('div', { class: 'form-group' }, [
      el('label', { for: prefix + '-school-name', text: 'Name of the school' }),
      school,
    ]),
    el('div', { class: 'form-group' }, [
      el('label', { for: prefix + '-consent-by', text: 'Who consents for the school: full name and job title' }),
      signer,
    ]),
    el('div', {
      class: 'hint',
      text: `This is saved with ${savedWith}, with the date and time and the IP address and browser used.`,
    }),
  ]);
  return {
    box,
    values: () => ({ school_name: school.value.trim(), consent_given_by: signer.value.trim() }),
    /** Shows an error at the first empty field, and returns whether there was one. */
    missing: (errBox) => {
      const empty = [school, signer].find((input) => !input.value.trim());
      if (!empty) return false;
      showErr(errBox, 'Enter the name of the school and who consents for it.', empty);
      return true;
    },
  };
}

function showConsentRenewalModal(renewal, onRenewed) {
  const errBox = el('div');
  openModal({
    title: 'Consent again for the school',
    startAtTop: true,
    buildBody: ({ close }) => {
      const check = el('input', { type: 'checkbox', id: 'renew-coppa-check' });
      const signature = schoolConsentFields('renew', false);
      const form = el('form', { id: 'renew-consent-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          el('p', { text: 'New in what parents are told since the school consented:' }),
          el('ul', { class: 'modal-list' }, renewal.what_is_new.map((text) => el('li', { text }))),
          el('p', { class: 'form-group', text: 'Tell the parents of these students before you consent.' }),
          el('div', { class: 'form-group checkbox-group' }, [
            check,
            el('label', { for: 'renew-coppa-check', text: SCHOOL_CONSENT_TEXT }),
          ]),
          signature.box,
        ]),
      ]);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        if (!check.checked) {
          showErr(errBox, 'Check the box to consent.', check);
          return;
        }
        if (signature.missing(errBox)) return;
        const btn = document.getElementById('renew-consent-btn');
        btn.disabled = true;
        try {
          const result = await apiJson('POST', '/api/admin/students/consent-renewal', {
            accept_institutional_coppa: true,
            ...signature.values(),
          });
          close();
          if (result.failed) {
            toast(`Saved for ${result.renewed} students. ${result.failed} could not be saved. Try again.`, 'error');
          } else {
            toast('Consent saved. The chat logins open within a minute.', 'success');
          }
          onRenewed();
        } catch (err) {
          showErr(errBox, err.message || 'The consent could not be saved.');
          btn.disabled = false;
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      cancelBtn.addEventListener('click', close);
      const saveBtn = el('button', {
        class: 'btn btn-primary', id: 'renew-consent-btn', type: 'submit', form: 'renew-consent-form', text: 'Consent',
      });
      return el('div', { class: 'modal-footer' }, [cancelBtn, saveBtn]);
    },
  });
}

function consentRenewalNotice(renewal, onRenewed) {
  const button = el('button', { class: 'btn btn-sm btn-primary', type: 'button', text: 'Read and consent' });
  button.addEventListener('click', () => showConsentRenewalModal(renewal, onRenewed));
  const who = renewal.waiting === 1 ? '1 student' : `${renewal.waiting} students`;
  return el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
    el('span', {
      text: `The chat is closed for ${who} under 13. What parents are told has changed, so the school has to consent again. Nothing was deleted.`,
    }),
    button,
  ]);
}

/** Lets the checked students speak to the tutor instead of typing, or takes it back. */
async function showSpeakingModal(profileIds, onChanged) {
  if (!profileIds.length) {
    toast('Check the students in the list first.', 'error');
    return;
  }
  let sentences;
  try {
    sentences = (await apiJson('GET', '/api/parental-consent/voice/notice')).what_happens;
  } catch (err) {
    toast(err.message || 'Please try again.', 'error');
    return;
  }
  const errBox = el('div');
  const who = profileIds.length === 1 ? '1 student' : `${profileIds.length} students`;
  openModal({
    title: `Speaking to the tutor: ${who}`,
    startAtTop: true,
    buildBody: ({ close }) => {
      const check = el('input', { type: 'checkbox', id: 'speaking-check' });
      const signature = schoolConsentFields('speaking', false, 'each student');

      async function save(body, button) {
        clear(errBox);
        button.disabled = true;
        try {
          const result = await apiJson('POST', '/api/admin/students/speaking', {
            profile_ids: profileIds, ...body,
          });
          close();
          toast(
            `Changed for ${result.changed} of ${profileIds.length}.` +
              (result.skipped ? ' For the others a parent has to decide in the parent dashboard, or consent is missing.' : ''),
            result.skipped ? 'error' : 'success'
          );
          onChanged();
        } catch (err) {
          showErr(errBox, err.message || 'That could not be saved.');
          button.disabled = false;
        }
      }

      const offBtn = el('button', { class: 'btn btn-outline', type: 'button', text: `Turn off for ${who}` });
      offBtn.addEventListener('click', () => save({ allow: false }, offBtn));
      const onBtn = el('button', { class: 'btn btn-primary', type: 'submit', text: `Allow for ${who}` });

      const form = el('form', { novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          el('p', { text: 'What parents should know:' }),
          el('ul', { class: 'modal-list' }, sentences.map((text) => el('li', { text }))),
          el('div', { class: 'form-group checkbox-group' }, [
            check,
            el('label', {
              for: 'speaking-check',
              text: 'The school consents to this for the parents of these students, for schoolwork only, and has told the parents.',
            }),
          ]),
          signature.box,
        ]),
        el('div', { class: 'modal-footer' }, [offBtn, onBtn]),
      ]);
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        clear(errBox);
        if (!check.checked) {
          showErr(errBox, 'Check the box to allow it.', check);
          return;
        }
        if (signature.missing(errBox)) return;
        save({ allow: true, accept_institutional_coppa: true, ...signature.values() }, onBtn);
      });
      return form;
    },
  });
}

function speakingProgramNotice(speaking) {
  const { state, why } = speaking.program;
  if (!speaking.allowed.length || state === 'ready') return null;
  return el('div', { class: 'msg ' + (state === 'failed' ? 'msg-error' : 'msg-info'), role: 'status' }, [
    state === 'failed'
      ? `Students can't speak to the tutor yet. The program for it is missing. ${why || ''} docs/guides/VOICE_INPUT.md says what to do.`
      : 'Students can speak to the tutor as soon as the server has downloaded the program for it (about 650 MB, once).',
  ]);
}

function showBulkImportModal(onImported) {
  const errBox = el('div');

  openModal({
    title: 'Bulk Import School Roster',
    wide: true,
    buildBody: ({ close }) => {
      const csvArea = el('textarea', {
        id: 'bulk-roster-csv',
        rows: '6',
        placeholder: 'name,email,age,grade_level\nAlex Chen,alex@school.edu,12,7th\nMaya Patel,maya@school.edu,14,9th',
      });
      const coppaCheck = el('input', { type: 'checkbox', id: 'bulk-coppa-check' });
      const signature = schoolConsentFields('bulk', true);
      coppaCheck.addEventListener('change', () => { signature.box.hidden = !coppaCheck.checked; });

      const form = el('form', { id: 'bulk-import-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          el('div', { class: 'form-group' }, [
            el('label', { for: 'bulk-roster-csv', text: 'Student CSV (one per line: name, email, age, grade_level)' }),
            csvArea,
          ]),
          el('div', {
            class: 'hint',
            text: 'Every student gets a chat password of their own. You see the list once, to print or download.',
          }),
          el('div', { class: 'form-group checkbox-group' }, [
            coppaCheck,
            el('label', {
              for: 'bulk-coppa-check',
              text: SCHOOL_CONSENT_TEXT,
            }),
          ]),
          signature.box,
        ]),
      ]);

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        const lines = csvArea.value.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
        const students = [];

        for (const line of lines) {
          if (line.toLowerCase().startsWith('name,')) continue;
          const parts = line.split(',').map((p) => p.trim());
          if (parts.length < 4) {
            showErr(errBox, `Invalid CSV row (expected 4 columns): ${line}`, csvArea);
            return;
          }
          const age = parseInt(parts[2], 10);
          if (isNaN(age) || age < 5 || age > 18) {
            showErr(errBox, `Invalid age in row: ${line}`, csvArea);
            return;
          }
          students.push({ name: parts[0], email: parts[1], age, grade_level: parts[3] });
        }

        if (students.length === 0) {
          showErr(errBox, 'Add at least one student row.', csvArea);
          return;
        }

        if (coppaCheck.checked && students.some((s) => s.age < 13) && signature.missing(errBox)) return;

        const btn = document.getElementById('bulk-import-btn');
        btn.disabled = true;
        try {
          const result = await inGroups(
            students,
            GROUP_SIZE,
            (group) => apiJson('POST', '/api/admin/students/import', {
              students: group,
              accept_institutional_coppa: coppaCheck.checked,
              ...(coppaCheck.checked ? signature.values() : {}),
            }),
            (done) => { btn.textContent = `Importing… ${done} of ${students.length}`; }
          );
          close();
          showPasswordList(`Imported ${result.logins.length} of ${students.length} students`, result);
          onImported();
        } catch (err) {
          showErr(errBox, err.message || 'Bulk import failed.');
          btn.disabled = false;
          btn.textContent = 'Import Students';
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      const importBtn = el('button', {
        class: 'btn btn-primary',
        id: 'bulk-import-btn',
        type: 'submit',
        form: 'bulk-import-form',
        text: 'Import Students',
      });
      cancelBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [cancelBtn, importBtn]);
    },
  });
}

async function allProfiles() {
  const found = new Map();
  for (;;) {
    const page = await apiJson('GET', `/api/admin/profiles/all?limit=200&offset=${found.size}`);
    const before = found.size;
    page.profiles.forEach((p) => found.set(p.profile_id, p));
    if (found.size >= page.total || found.size === before) return [...found.values()];
  }
}

async function showNewPasswordsModal(selectedIds, onSaved) {
  let choices;
  try {
    choices = whoCanGetPasswords(await allProfiles(), selectedIds);
  } catch (err) {
    toast(err.message || 'The students could not be loaded', 'error');
    return;
  }
  const errBox = el('div');
  const select = el('select', { id: 'new-passwords-for' }, choices.map((c, index) =>
    el('option', { value: String(index), text: c.label })
  ));

  openModal({
    title: 'Make new chat passwords',
    buildBody: () => el('div', { class: 'modal-body' }, [
      errBox,
      el('div', { class: 'form-group' }, [el('label', { for: 'new-passwords-for', text: 'For' }), select]),
      el('p', {
        class: 'confirm-message',
        text: 'Every student gets a password of their own, and their old one stops working. They have to sign in ' +
          'again. You see the new passwords once, to print or download.',
      }),
    ]),
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      cancelBtn.addEventListener('click', close);
      const makeBtn = el('button', { class: 'btn btn-primary', type: 'button', text: 'Make New Passwords' });
      makeBtn.addEventListener('click', async () => {
        clear(errBox);
        const { students } = choices[Number(select.value)];
        if (students.length === 0) {
          showErr(errBox, 'There are no students yet.');
          return;
        }
        makeBtn.disabled = true;
        select.disabled = true;
        try {
          const result = await inGroups(
            students,
            GROUP_SIZE,
            (group) => apiJson('POST', '/api/admin/students/passwords', {
              profile_ids: group.map((s) => s.profile_id),
            }),
            (done) => { makeBtn.textContent = `Working… ${done} of ${students.length}`; }
          );
          close();
          showPasswordList(`New passwords for ${result.logins.length} of ${students.length} students`, result);
          onSaved();
        } catch (err) {
          showErr(errBox, err.message || 'The passwords could not be made.');
          makeBtn.disabled = false;
          select.disabled = false;
          makeBtn.textContent = 'Make New Passwords';
        }
      });
      return el('div', { class: 'modal-footer' }, [cancelBtn, makeBtn]);
    },
  });
}

function showChatLoginModal(profile, onSaved) {
  openModal({
    title: (profile.name || 'Student') + "'s chat login",
    buildBody: () => {
      const body = el('div', { class: 'modal-body', 'aria-live': 'polite' }, [loadingEl('Making the login…')]);
      apiJson('POST', '/api/profiles/' + encodeURIComponent(profile.profile_id) + '/chat-login')
        .then((login) => {
          const lines = [
            `Open:     ${login.chat_url}`,
            `Email:    ${login.sign_in_name}`,
            `Password: ${login.password}`,
          ];
          clear(body);
          body.appendChild(el('div', {
            class: 'msg msg-warning',
            text: 'Write this down now. The password is shown only once.',
          }));
          body.appendChild(el('pre', { class: 'cred-box', text: lines.join('\n') }));
          if (login.signed_out !== null) {
            body.appendChild(el('p', {
              class: 'msg msg-info',
              text: login.signed_out
                ? 'The student is now signed out on every device.'
                : 'The old password no longer works, but a device that is already signed in can stay signed in ' +
                  'for up to four weeks. To end that, sign out on that device.',
            }));
          }
          onSaved();
        })
        .catch((err) => {
          clear(body);
          showErr(body, err.message || 'The login could not be made.');
        });
      return body;
    },
    buildFooter: ({ close }) => {
      const doneBtn = el('button', { class: 'btn btn-primary', type: 'button', text: 'Done' });
      doneBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [doneBtn]);
    },
  });
}

function showEditStudentModal(profile, onSaved) {
  const errBox = el('div');

  openModal({
    title: 'Edit Student: ' + (profile.name || 'Student'),
    buildBody: ({ close }) => {
      const activeCheck = el('input', {
        type: 'checkbox',
        id: 'edit-st-active',
        checked: Boolean(profile.is_active),
      });
      const currentLimit =
        profile.daily_time_limit_minutes != null ? profile.daily_time_limit_minutes : 120;
      const limitGroup = mkInput('Daily Time Limit (minutes)', 'number', 'edit-st-limit', String(currentLimit), {
        min: '0',
        max: '1440',
        hint: '0 = unlimited, max 1440.',
      });

      const form = el('form', { id: 'edit-student-form', novalidate: true }, [
        el('div', { class: 'modal-body' }, [
          errBox,
          mkInput('Name', 'text', 'edit-st-name', profile.name || '', { required: true }),
          el('div', { class: 'form-row' }, [
            mkInput('Age (5–18)', 'number', 'edit-st-age', String(profile.age || ''), { min: '5', max: '18', required: true }),
            mkGradeSelect('Grade', 'edit-st-grade', profile.grade_level || ''),
          ]),
          el('div', { class: 'hint', text: 'The age goes up by itself a year after it was entered, or on the birthday if a date of birth was imported.' }),
          limitGroup,
          el('div', { class: 'form-group checkbox-group' }, [
            activeCheck,
            el('label', { for: 'edit-st-active', text: 'Profile active' }),
          ]),
        ]),
      ]);

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        clear(errBox);
        const name = document.getElementById('edit-st-name').value.trim();
        const age = parseInt(document.getElementById('edit-st-age').value, 10);
        const grade_level = document.getElementById('edit-st-grade').value;
        const limit = parseInt(document.getElementById('edit-st-limit').value, 10);

        if (!name) { showErr(errBox, 'Name is required.', document.getElementById('edit-st-name')); return; }
        if (isNaN(age) || age < 5 || age > 18) { showErr(errBox, 'Age must be between 5 and 18.', document.getElementById('edit-st-age')); return; }
        if (isNaN(limit) || limit < 0 || limit > 1440) { showErr(errBox, 'Daily time limit must be 0–1440.', document.getElementById('edit-st-limit')); return; }

        const btn = document.getElementById('save-edit-st-btn');
        btn.disabled = true;
        btn.textContent = 'Saving…';
        try {
          await apiJson('PATCH', '/api/admin/profiles/' + encodeURIComponent(profile.profile_id), {
            name,
            age,
            grade_level: grade_level || undefined,
            daily_time_limit_minutes: limit,
            is_active: activeCheck.checked,
          });
          close();
          toast('Student profile updated', 'success');
          onSaved();
        } catch (err) {
          showErr(errBox, err.message || 'Update failed.');
          btn.disabled = false;
          btn.textContent = 'Save Changes';
        }
      });
      return form;
    },
    buildFooter: ({ close }) => {
      const cancelBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Cancel' });
      const saveBtn = el('button', {
        class: 'btn btn-primary',
        id: 'save-edit-st-btn',
        type: 'submit',
        form: 'edit-student-form',
        text: 'Save Changes',
      });
      cancelBtn.addEventListener('click', close);
      return el('div', { class: 'modal-footer' }, [cancelBtn, saveBtn]);
    },
  });
}

export async function renderStudents(main) {
  let offset = 0;
  let searchQuery = '';
  let profiles = [];
  let total = 0;
  let renewal = null;
  let speaking = null;

  async function loadPage() {
    clear(main);
    main.appendChild(loadingEl('Loading student profiles…'));
    try {
      const [data, consent, speakers] = await Promise.all([
        apiJson('GET', `/api/admin/profiles/all?limit=${PAGE_SIZE}&offset=${offset}`),
        apiJson('GET', '/api/admin/students/consent-renewal'),
        apiJson('GET', '/api/admin/students/speaking'),
      ]);
      renewal = consent;
      speaking = speakers;
      profiles = data.profiles || [];
      total = data.total != null ? data.total : profiles.length;
      draw();
    } catch (err) {
      clear(main);
      const retryBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
      retryBtn.addEventListener('click', loadPage);
      main.appendChild(
        el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
          el('span', { text: 'Failed to load students: ' + err.message }),
          retryBtn,
        ])
      );
    }
  }

  function draw() {
    clear(main);

    const importBtn = el('button', { class: 'btn btn-outline', type: 'button' }, withIcon('📥', 'Bulk Import'));
    importBtn.addEventListener('click', () => showBulkImportModal(loadPage));

    const addBtn = el('button', { class: 'btn btn-primary', type: 'button', text: '+ Add Student' });
    addBtn.addEventListener('click', () => showAddStudentModal(loadPage));

    const passwordsBtn = el('button', { class: 'btn btn-outline', type: 'button' }, withIcon('🔑', 'New Passwords'));
    passwordsBtn.addEventListener('click', () => showNewPasswordsModal(checkedIds(), loadPage));

    const speakingBtn = el('button', { class: 'btn btn-outline', type: 'button' }, withIcon('🎤', 'Speaking'));
    speakingBtn.addEventListener('click', () => showSpeakingModal(checkedIds(), loadPage));

    const batchDelBtn = el('button', {
      class: 'btn btn-danger',
      id: 'delete-profiles-btn',
      type: 'button',
      text: 'Delete Selected',
      hidden: true,
    });

    main.appendChild(
      el('div', { class: 'page-header page-header-row' }, [
        el('div', {}, [
          el('h2', { text: 'Students' }),
          el('p', { class: 'page-desc', text: `${total} student ${total === 1 ? 'profile' : 'profiles'}` }),
        ]),
        el('div', { class: 'header-actions' }, [importBtn, passwordsBtn, speakingBtn, addBtn, batchDelBtn]),
      ])
    );
    if (renewal.waiting > 0) main.appendChild(consentRenewalNotice(renewal, loadPage));
    const programNotice = speakingProgramNotice(speaking);
    if (programNotice) main.appendChild(programNotice);

    const searchInput = el('input', {
      type: 'search',
      placeholder: 'Filter by student name, parent, or grade…',
      value: searchQuery,
      'aria-label': 'Filter student profiles',
    });

    const selectAll = el('input', { type: 'checkbox', 'aria-label': 'Select all student profiles' });
    const tbody = el('tbody');

    function checkedIds() {
      return Array.from(tbody.querySelectorAll('.row-check-prof:checked')).map((c) => c.getAttribute('data-id'));
    }

    function syncBatchBtn() {
      const checked = checkedIds().length;
      batchDelBtn.hidden = checked === 0;
      batchDelBtn.textContent = checked > 0 ? `Delete Selected (${checked})` : 'Delete Selected';
    }

    function renderRows() {
      clear(tbody);
      selectAll.checked = false;
      const q = searchQuery.trim().toLowerCase();
      const filtered = q
        ? profiles.filter((p) =>
            (p.name || '').toLowerCase().includes(q) ||
            (p.parent_name || '').toLowerCase().includes(q) ||
            (p.parent_email || '').toLowerCase().includes(q) ||
            (p.grade_level || '').toLowerCase().includes(q)
          )
        : profiles;

      if (filtered.length === 0) {
        tbody.appendChild(
          el('tr', {}, [
            el('td', { colspan: '9' }, [emptyStateEl('🎓', q ? 'No students match that filter.' : 'No student profiles yet.')]),
          ])
        );
        syncBatchBtn();
        return 0;
      }

      filtered.forEach((p) => {
        const cb = el('input', {
          type: 'checkbox',
          class: 'row-check-prof',
          'data-id': p.profile_id,
          'aria-label': 'Select ' + (p.name || 'student'),
        });
        cb.addEventListener('change', syncBatchBtn);

        const limitText = p.daily_time_limit_minutes === 0
          ? 'Unlimited'
          : (p.daily_time_limit_minutes || 120) + 'm';

        const complianceBadges = [];
        if (p.owui_user_id) {
          complianceBadges.push(el('span', { class: 'badge badge-verified', text: 'OWUI Linked' }));
        } else {
          complianceBadges.push(el('span', { class: 'badge badge-inactive', text: 'No Chat Login' }));
        }
        complianceBadges.push(document.createTextNode(' '));
        if (p.age != null && p.age < 13) {
          complianceBadges.push(
            el('span', {
              class: 'badge ' + (p.coppa_verified ? 'badge-active' : 'badge-unverified'),
              text: p.coppa_verified ? 'COPPA OK' : 'COPPA Pending',
            })
          );
        }

        if (speaking.allowed.includes(p.profile_id)) {
          complianceBadges.push(
            document.createTextNode(' '),
            el('span', { class: 'badge badge-active', text: 'May speak' })
          );
        }

        const editBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Edit', 'aria-label': 'Edit ' + p.name });
        editBtn.addEventListener('click', () => showEditStudentModal(p, loadPage));

        const loginBtn = el('button', {
          class: 'btn btn-sm btn-outline',
          type: 'button',
          text: p.owui_user_id ? 'New Password' : 'Create Login',
          'aria-label': (p.owui_user_id ? 'New Password for ' : 'Create Login for ') + p.name,
        });
        loginBtn.addEventListener('click', async () => {
          const ok = !p.owui_user_id || await confirmDialog({
            title: 'Make a new chat password?',
            message: `The current password of ${p.name} stops working. They have to sign in again with the new one.`,
            confirmText: 'Make New Password',
          });
          if (ok) showChatLoginModal(p, loadPage);
        });

        const incBtn = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Incidents', 'aria-label': 'Incidents of ' + p.name });
        incBtn.addEventListener('click', () => showIncidentsModal(p.profile_id, p.name));

        const delBtn = el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: 'Delete', 'aria-label': 'Delete ' + p.name });
        delBtn.addEventListener('click', async () => {
          const ok = await confirmDialog({
            title: 'Delete student profile?',
            message: `Permanently delete ${p.name} and all associated sessions and safety records?`,
            confirmText: 'Delete',
            danger: true,
          });
          if (!ok) return;
          try {
            const res = await apiJson('DELETE', '/api/admin/profiles/' + encodeURIComponent(p.profile_id));
            toastDeleted(res, 'Student profile deleted');
            loadPage();
          } catch (err) {
            toast(err.message || 'Delete failed', 'error');
          }
        });

        tbody.appendChild(
          el('tr', {}, [
            el('td', {}, [cb]),
            el('td', {}, [
              el('div', { class: 'cell-name', text: p.name || 'Unnamed' }),
              el('div', { class: 'cell-sub', text: `Age ${p.age ?? '?'} · ${formatGrade(p.grade_level)}` }),
            ]),
            el('td', {}, [
              el('div', { text: p.parent_name || '—' }),
              el('div', { class: 'cell-sub', text: p.parent_email || '' }),
            ]),
            el('td', { text: limitText }),
            el('td', {}, complianceBadges),
            el('td', {}, [
              el('span', {
                class: 'badge ' + (p.is_active ? 'badge-active' : 'badge-inactive'),
                text: p.is_active ? 'Active' : 'Inactive',
              }),
            ]),
            el('td', { class: 'cell-sub', text: String(p.total_sessions || 0) }),
            el('td', { class: 'cell-sub', text: timeAgo(p.last_active) }),
            el('td', {}, [el('div', { class: 'td-actions' }, [loginBtn, editBtn, incBtn, delBtn])]),
          ])
        );
      });
      syncBatchBtn();
      return filtered.length;
    }

    selectAll.addEventListener('change', () => {
      tbody.querySelectorAll('.row-check-prof').forEach((c) => { c.checked = selectAll.checked; });
      syncBatchBtn();
    });

    searchInput.addEventListener('input', () => {
      searchQuery = searchInput.value;
      const shown = renderRows();
      announceWhenSettled(shown === 1 ? '1 student' : shown + ' students');
    });

    batchDelBtn.addEventListener('click', async () => {
      const ids = checkedIds();
      if (!ids.length) return;
      const ok = await confirmDialog({
        title: `Delete ${ids.length} student profile(s)?`,
        message: 'This permanently deletes the selected students and their chat logins. It cannot be undone.',
        confirmText: 'Delete Selected',
        danger: true,
      });
      if (!ok) return;
      try {
        const res = await apiJson('DELETE', '/api/admin/profiles', ids);
        toastDeleted(res, `Deleted ${ids.length} student(s)`);
        loadPage();
      } catch (err) {
        toast(err.message || 'Batch delete failed', 'error');
      }
    });

    const table = el('table', {}, [
      el('thead', {}, [
        el('tr', {}, [
          el('th', {}, [selectAll]),
          el('th', { text: 'Student' }),
          el('th', { text: 'Parent' }),
          el('th', { text: 'Limit' }),
          el('th', { text: 'Link & COPPA' }),
          el('th', { text: 'Status' }),
          el('th', { text: 'Sessions' }),
          el('th', { text: 'Last Active' }),
          el('th', { text: 'Actions' }),
        ]),
      ]),
      tbody,
    ]);

    const cardChildren = [
      el('div', { class: 'search-bar search-bar-top' }, [searchInput]),
      el('div', { class: 'card-body compact' }, [tableArea('Students', table)]),
    ];
    const pager = paginationBar({
      total,
      limit: PAGE_SIZE,
      offset,
      onPage: (next) => { offset = next; loadPage(); },
    });
    if (pager) cardChildren.push(pager);

    main.appendChild(el('div', { class: 'card' }, cardChildren));
    renderRows();
  }

  await loadPage();
}
