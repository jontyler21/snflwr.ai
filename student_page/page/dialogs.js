// The two windows that every page has: help from a person, and the student's own settings.

import { announce, el } from './dom.js';
import { canRead } from './read-aloud.js';
import { Problem, set } from './server.js';
import { inParts } from './words.js';

/** @param {string} title @param {...Node} content */
function open(title, ...content) {
  const heading = el('h2', { id: 'dialog-title', tabindex: '-1' }, title);
  const close = el('button', { type: 'button', class: 'quiet', onclick: () => dialog.close() }, 'Close');
  const dialog = el(
    'dialog',
    { 'aria-labelledby': 'dialog-title' },
    el('div', { class: 'dialog-top' }, heading, close),
    ...content,
  );
  // A click beside the window closes it, like the button and the Escape key.
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener('close', () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  heading.focus();
  return dialog;
}

/**
 * Works without the tutor and asks the server for nothing, so nobody can know that a
 * student opened it. The words are those of the replies in safety/disclosure_response.py.
 */
export function openHelp() {
  /** @param {string} title @param {string} text @param {...[string, string]} ways */
  const line = (title, text, ...ways) =>
    el(
      'li',
      {},
      el('h3', {}, title),
      el('p', {}, text),
      el('p', { class: 'help-lines' }, ...ways.map(([name, href]) => el('a', { href }, name))),
    );
  open(
    'Get help from a person',
    el(
      'ul',
      { class: 'help-list' },
      line('You are in danger right now', 'Call 911.', ['Call 911', 'tel:911']),
      line(
        'You think about hurting yourself',
        'Call or text 988 (the Suicide & Crisis Lifeline).',
        ['Call 988', 'tel:988'],
        ['Text 988', 'sms:988'],
      ),
      line(
        'Somebody hurts you or scares you',
        'Call 1-800-422-4453 (Childhelp), or text GO to that number. They help kids.',
        ['Call Childhelp', 'tel:18004224453'],
        ['Text Childhelp', 'sms:18004224453'],
      ),
      line(
        'You would rather write than talk',
        'Text HOME to 741741 (Crisis Text Line).',
        ['Text 741741', 'sms:741741'],
      ),
    ),
    el(
      'p',
      {},
      'The help is free, and someone is there day and night. Your phone plan may charge for texts.',
    ),
    el(
      'p',
      {},
      'You can also tell a grown-up who does not hurt you, like a teacher, a school nurse or a ' +
        'school counselor. If the first grown-up doesn’t help, tell another one.',
    ),
    el('p', {}, 'Opening this window is not reported to anybody.'),
  );
}

// -- settings ---------------------------------------------------------------------------

const SIZES = [
  ['', 'Normal'],
  ['large', 'Large'],
  ['larger', 'Very large'],
];

/** What this device remembers. A browser can refuse to, and then nothing is remembered. */
export const device = {
  /** @param {string} name */
  get(name) {
    try {
      return localStorage.getItem(name) || '';
    } catch {
      return '';
    }
  },
  /** @param {string} name @param {string} value */
  set(name, value) {
    try {
      localStorage.setItem(name, value);
    } catch {
      // It holds until the page is closed.
    }
  },
};

export function useTextSize() {
  document.documentElement.dataset.size = device.get('text-size');
}

/**
 * @param {string} id
 * @param {string} name
 * @param {string[][]} choices Pairs of a value and what it is called.
 * @param {string} chosen
 * @param {(value: string) => void} change
 */
function choice(id, name, choices, chosen, change) {
  const select = el(
    'select',
    { id, onchange: () => change(select.value) },
    ...choices.map(([value, words]) => el('option', { value, selected: value === chosen }, words)),
  );
  return el('p', { class: 'setting' }, el('label', { for: id }, name), select);
}

/** @param {string} words @param {() => void} act */
function button(words, act) {
  return el('button', { type: 'button', onclick: act }, words);
}

export function openSettings() {
  const now = el('div', { class: 'settings-now' }, el('p', {}, 'One moment…'));

  /** @param {object} setting */
  const change = async (setting) => {
    let words;
    try {
      words = await set(setting);
    } catch (error) {
      if (!(error instanceof Problem)) throw error;
      words = error.message;
    }
    now.replaceChildren(inParts(words));
    if (!('set' in setting && setting.set === 'show')) announce(now.textContent || '');
  };
  /** @param {string} what @returns {(value: string) => void} */
  const minutes = (what) => (value) => {
    if (value) change({ set: what, minutes: value === 'off' ? null : Number(value) });
  };

  const aloud = el('input', {
    type: 'checkbox',
    id: 'aloud',
    checked: device.get('read-aloud') === 'yes',
    onchange: () => device.set('read-aloud', aloud.checked ? 'yes' : ''),
  });

  open(
    'My settings',
    el('h3', {}, 'On this device'),
    choice('text-size', 'Text size', SIZES, device.get('text-size'), (size) => {
      device.set('text-size', size);
      useTextSize();
    }),
    canRead()
      ? el('p', { class: 'setting' }, el('label', { for: 'aloud' }, 'Read every answer to me'), aloud)
      : '',
    el('h3', {}, 'My time with the tutor'),
    choice(
      'limit',
      'My own daily limit',
      [['', 'Choose…'], ['15', '15 minutes'], ['30', '30 minutes'], ['45', '45 minutes'], ['60', '1 hour'], ['90', '1½ hours'], ['off', 'No limit of my own']],
      '',
      minutes('limit'),
    ),
    choice(
      'breaks',
      'Remind me to take a break',
      [['', 'Choose…'], ['10', 'after 10 minutes'], ['20', 'after 20 minutes'], ['30', 'after 30 minutes'], ['off', 'at the normal time']],
      '',
      minutes('breaks'),
    ),
    el('h3', {}, 'What the tutor uses from earlier'),
    el(
      'p',
      { class: 'setting-buttons' },
      button('Remember', () => change({ set: 'memory', on: true })),
      button('Don’t remember', () => change({ set: 'memory', on: false })),
      button('Start fresh', () => change({ set: 'fresh' })),
    ),
    el('h3', {}, 'How it is set now'),
    now,
  );
  change({ set: 'show' });
}
