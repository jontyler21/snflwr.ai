// components/passwordList.js — New chat passwords, to print or download once.
//
// The server saves no password, so this list is the only copy: it can't be closed by
// accident, and an error halfway still shows the passwords made until then.

import { el, formatGrade, GRADES, normalizeGradeValue, tableArea } from '../core/dom.js';
import { openModal } from './modal.js';

// Each student takes the chat page a moment. Small groups keep every request short.
export const GROUP_SIZE = 20;

/**
 * Send `items` in groups and join the answers.
 *
 * When a later group fails, the result keeps the earlier logins, and has `error` and
 * the `unfinished` items. When the very first one fails, the error is thrown.
 */
export async function inGroups(items, size, send, onProgress = () => {}) {
  const result = { logins: [], failed: [], unfinished: [], error: '', chat_url: '' };
  for (let start = 0; start < items.length; start += size) {
    onProgress(start);
    try {
      const answer = await send(items.slice(start, start + size));
      result.logins.push(...answer.logins);
      result.failed.push(...answer.failed);
      result.chat_url = answer.chat_url;
    } catch (err) {
      if (start === 0) throw err;
      result.error = err.message;
      result.unfinished = items.slice(start);
      break;
    }
  }
  return result;
}

function csvCell(value) {
  let text = String(value ?? '');
  // Excel and Sheets run a cell that starts like this as a formula.
  if (/^[=+\-@\t\r]/.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function passwordCsv(logins, chatUrl) {
  const rows = [
    ['Student', 'Grade', 'Open', 'Email', 'Password'],
    ...logins.map((l) => [l.name, l.grade_level, chatUrl, l.sign_in_name, l.password]),
  ];
  // The first character tells Excel that names like Zoë are in UTF-8.
  return '\ufeff' + rows.map((row) => row.map(csvCell).join(',') + '\r\n').join('');
}

export function notesFor(result) {
  const notes = result.failed.map((f) => `${f.name || f.email || 'A student'}: ${f.error}`);
  if (result.unfinished.length > 0) {
    notes.push(
      `Stopped early: ${result.error} Not finished: ${result.unfinished.map((s) => s.name).join(', ')}. ` +
      'Do these students again. If one of them is already on the Students page, use New Passwords there.'
    );
  }
  if (result.logins.some((l) => l.signed_out === false)) {
    notes.push(
      'The old passwords no longer work, but a device that is already signed in can stay signed in for up to ' +
      'four weeks. To end that, sign out on that device.'
    );
  }
  return notes;
}

/** Groups of students to make passwords for, in the order to hand them out. */
export function whoCanGetPasswords(students, selectedIds) {
  const order = GRADES.map((g) => g.v);
  const gradeOf = (s) => normalizeGradeValue(s.grade_level);
  const rank = (s) => (order.includes(gradeOf(s)) ? order.indexOf(gradeOf(s)) : order.length);
  // A deactivated student without a login needs none, and the server refuses to make one.
  const able = students
    .filter((s) => s.owui_user_id || s.is_active)
    .sort((a, b) =>
      rank(a) - rank(b) || gradeOf(a).localeCompare(gradeOf(b)) || a.name.localeCompare(b.name));
  const choice = (label, list) => ({ label: `${label} (${list.length})`, students: list });

  const selected = able.filter((s) => selectedIds.includes(s.profile_id));
  const choices = selected.length > 0 ? [choice('Selected students', selected)] : [];
  choices.push(choice('All students', able));
  for (const grade of new Set(able.map(gradeOf))) {
    choices.push(choice(
      grade ? 'Grade ' + formatGrade(grade) : 'No grade',
      able.filter((s) => gradeOf(s) === grade)
    ));
  }
  return choices;
}

function download(logins, chatUrl) {
  const url = URL.createObjectURL(new Blob([passwordCsv(logins, chatUrl)], { type: 'text/csv' }));
  const link = el('a', { href: url, download: 'student-passwords.csv' });
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

/** Print one slip per student, so nobody is handed a classmate's password. */
function printSlips(logins, chatUrl) {
  const slips = el('div', { class: 'print-slips' }, logins.map((l) =>
    el('div', { class: 'print-slip' }, [
      el('strong', { text: l.name }),
      el('span', { text: l.grade_level ? ' · ' + formatGrade(l.grade_level) : '' }),
      el('div', { text: 'Open: ' + chatUrl }),
      el('div', { text: 'Email: ' + l.sign_in_name }),
      el('div', { text: 'Password: ' + l.password }),
    ])
  ));
  document.querySelectorAll('.print-slips').forEach((old) => old.remove());
  document.body.appendChild(slips);
  document.body.classList.add('printing-slips');
  window.addEventListener('afterprint', () => {
    document.body.classList.remove('printing-slips');
    slips.remove();
  }, { once: true });
  window.print();
}

export function showPasswordList(title, result) {
  const { logins } = result;
  openModal({
    title,
    wide: true,
    dismissible: false,
    startAtTop: true,
    buildBody: () => {
      const body = el('div', { class: 'modal-body' });
      if (logins.length > 0) {
        body.appendChild(el('div', {
          class: 'msg msg-warning',
          text: 'Print or download this list now. The passwords are shown only once and are not saved anywhere.',
        }));
      }
      notesFor(result).forEach((note) => {
        body.appendChild(el('div', { class: 'msg msg-info', text: note }));
      });
      if (logins.length > 0) {
        body.appendChild(tableArea('New passwords',
          el('table', { id: 'password-list' }, [
            el('thead', {}, [el('tr', {}, ['Student', 'Grade', 'Email', 'Password'].map((t) => el('th', { text: t })))]),
            el('tbody', {}, logins.map((l) => el('tr', {}, [
              el('td', { text: l.name }),
              el('td', { text: formatGrade(l.grade_level) }),
              el('td', { text: l.sign_in_name }),
              el('td', {}, [el('code', { text: l.password })]),
            ]))),
          ]),
        ));
      }
      return body;
    },
    buildFooter: ({ close }) => {
      const doneBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Done' });
      doneBtn.addEventListener('click', close);
      if (logins.length === 0) return el('div', { class: 'modal-footer' }, [doneBtn]);

      const saveBtn = el('button', { class: 'btn btn-outline', type: 'button', text: 'Download List' });
      saveBtn.addEventListener('click', () => download(logins, result.chat_url));
      const printBtn = el('button', { class: 'btn btn-primary', type: 'button', text: 'Print Slips' });
      printBtn.addEventListener('click', () => printSlips(logins, result.chat_url));
      return el('div', { class: 'modal-footer' }, [doneBtn, saveBtn, printBtn]);
    },
  });
}
