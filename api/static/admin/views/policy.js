// views/policy.js — tell parents that the privacy policy changes (core/policy_notice.py).

import { apiJson } from '../core/api.js';
import { clear, el, emptyStateEl, fmtDate, loadingEl } from '../core/dom.js';
import { confirmDialog, mkInput, showErr } from '../components/modal.js';
import { toast } from '../components/toast.js';

const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/** '2027-01-05' as a date. As noon, or a browser west of London shows the day before. */
export const dayText = (isoDay) => fmtDate(isoDay + 'T12:00:00');

/** Who hears of it, and who doesn't. */
export function reachText(state) {
  const how = state.email_on
    ? 'It shows on their dashboard until they confirm that they read it, and goes to them by email.'
    : 'It shows on their dashboard until they confirm that they read it. Email is off, so nobody gets an email.';
  const school = state.students_of_the_school
    ? ` ${count(state.students_of_the_school, 'student has', 'students have')} no parent account here, because an administrator added them. Tell their families yourself.`
    : '';
  return `${count(state.parents, 'person', 'people')} with a parent account will be told. ${how}${school}`;
}

export const CONSENT_TEXT =
  'For children under 13 this may not be enough. If something changes in what is collected, how it is used or who receives it, the law can require the consent of their parents again. Ask a lawyer before you change the policy.';

export function toldText(change, emailOn) {
  const mail = emailOn || change.emailed ? `, ${change.emailed} emailed` : '';
  return `${count(change.parents, 'person', 'people')} told${mail}, ${change.confirmed} confirmed.`;
}

export async function renderPolicy(main) {
  clear(main);
  main.appendChild(loadingEl('Loading…'));
  try {
    draw(await apiJson('GET', '/api/admin/policy-changes'));
  } catch (err) {
    clear(main);
    const retry = el('button', { class: 'btn btn-sm btn-outline', type: 'button', text: 'Retry' });
    retry.addEventListener('click', () => renderPolicy(main));
    main.appendChild(
      el('div', { class: 'msg msg-error msg-row', role: 'alert' }, [
        el('span', { text: 'Could not load this page: ' + err.message }), retry,
      ])
    );
  }

  function draw(state) {
    clear(main);
    main.appendChild(
      el('div', { class: 'page-header' }, [
        el('h2', { text: 'Privacy Policy' }),
        el('p', { class: 'page-desc', text: 'Tell parents before the privacy policy changes' }),
      ])
    );
    main.appendChild(form(state));
    main.appendChild(
      el('div', { class: 'card' }, [
        el('div', { class: 'card-header' }, [el('h3', { text: 'Announced changes' })]),
        el('div', { class: 'card-body' },
          state.changes.length
            ? state.changes.map((change) => announced(change, state))
            : [emptyStateEl('📄', 'No change has been announced.')]),
      ])
    );
  }

  function form(state) {
    const what = el('textarea', {
      id: 'policy-what', rows: '6', maxlength: String(state.longest), required: true,
      'aria-describedby': 'policy-what-help',
    });
    const day = mkInput('It takes effect on', 'date', 'policy-day', state.suggested_day, { required: true });
    const problem = el('div', {});
    const send = el('button', { class: 'btn btn-primary', type: 'submit', text: 'Tell parents' });
    const formEl = el('form', { class: 'card-body policy-form' }, [
      state.policy_url
        ? el('p', {}, ['The policy that emails link to: ', el('a', {
            href: state.policy_url, target: '_blank', rel: 'noopener noreferrer', text: state.policy_url,
          })])
        : el('p', { text: 'No address of a privacy policy is set (PRIVACY_POLICY_URL in the settings file), so the notice has no link to it.' }),
      el('div', { class: 'form-group' }, [
        el('label', { for: 'policy-what', text: 'What changes' }), what,
        el('p', { class: 'cell-sub', id: 'policy-what-help', text: 'Plain words, the same for everybody. No names.' }),
      ]),
      day,
      el('p', { text: reachText(state) }),
      el('p', { text: CONSENT_TEXT }),
      problem,
      send,
    ]);
    formEl.addEventListener('submit', async (event) => {
      event.preventDefault();
      clear(problem);
      const sure = await confirmDialog({
        title: 'Tell parents now?',
        message: reachText(state) + (state.email_on ? " Emails can't be taken back." : ''),
        confirmText: 'Tell parents',
      });
      if (!sure) return;
      send.disabled = true;
      try {
        draw(await apiJson('POST', '/api/admin/policy-changes', {
          what: what.value, takes_effect: day.querySelector('input').value,
        }));
        toast('Parents are being told', 'success');
      } catch (err) {
        send.disabled = false;
        showErr(problem, err.message || 'That did not work');
      }
    });
    return el('div', { class: 'card' }, [
      el('div', { class: 'card-header' }, [el('h3', { text: 'Announce a change' })]), formEl,
    ]);
  }

  function announced(change, state) {
    const title = 'From ' + dayText(change.takes_effect);
    const row = el('div', { class: 'policy-change' }, [
      el('h4', { text: title }),
      el('p', { class: 'policy-what', text: change.what }),
      el('p', { class: 'cell-sub', text: `Announced ${fmtDate(change.announced_at)}. ${toldText(change, state.email_on)}` }),
    ]);
    if (change.from_a_version) return row;
    const back = el('button', {
      class: 'btn btn-sm btn-outline', type: 'button', text: 'Take back', 'aria-label': 'Take back: ' + title,
    });
    back.addEventListener('click', async () => {
      const sure = await confirmDialog({
        title: 'Take this notice back?',
        message: "It disappears from the parents' dashboards. Emails that went out stay where they are.",
        confirmText: 'Take back',
        danger: true,
      });
      if (!sure) return;
      back.disabled = true;
      try {
        draw(await apiJson('DELETE', '/api/admin/policy-changes/' + encodeURIComponent(change.change_id)));
        toast('The notice is taken back', 'success');
      } catch (err) {
        back.disabled = false;
        toast(err.message || 'That did not work', 'error');
      }
    });
    row.appendChild(back);
    return row;
  }
}
