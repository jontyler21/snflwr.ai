// views/accountDeleted.js — The last page a parent sees after deleting the account.

import { el } from '../core/dom.js';

export function render(container, lines, onDone) {
  const title = el('h1', { id: 'account-deleted-title', tabindex: '-1', text: 'Your account is deleted' });
  const done = el('button', { class: 'btn btn-outline btn-full', type: 'button', text: 'Go to sign in' });
  done.addEventListener('click', onDone);
  container.replaceChildren(
    el('div', { class: 'login-page' }, [
      el('main', { class: 'login-card account-deleted' }, [
        title,
        ...lines.map((text) => el('p', { text })),
        done,
      ]),
    ])
  );
  title.focus();
}
