// One chat: the start page while it is empty, the messages, and the field to write in.

import { announce, el, picture } from './dom.js';
import { device } from './dialogs.js';
import { canRead, read, stopReading } from './read-aloud.js';
import { NOT_REACHED, Problem, send } from './server.js';
import { asSpoken, helpLinesIn, inParts } from './words.js';

/** What a younger child can begin with. The same questions as scripts/owui_connect.py has. */
const IDEAS_YOUNG = [
  {
    picture: 'pencil',
    title: 'Help me with homework',
    more: 'one hint at a time',
    text: 'Help me with my homework. Ask me for the question first, then give me one hint at a time.',
  },
  {
    picture: 'quiz',
    title: 'Quiz me',
    more: 'on my times tables',
    text: 'Quiz me on my times tables. Ask one question at a time and tell me how I did.',
  },
  {
    picture: 'sun',
    title: 'Explain',
    more: 'why the sky is blue',
    text: 'Why is the sky blue? Explain it so that a kid can understand.',
  },
  {
    picture: 'letters',
    title: 'Practice spelling',
    more: 'with five new words',
    text: 'Help me practice spelling. Give me five words for my grade, one at a time.',
  },
  {
    picture: 'paw',
    title: 'Tell me a fun fact',
    more: 'about animals',
    text: 'Tell me a fun fact about an animal and ask me a question about it.',
  },
  {
    picture: 'book',
    title: 'Help me write',
    more: 'a story of my own',
    text: 'Help me write my own story. Ask me questions about the characters and what happens.',
  },
];

/** What a teenager can begin with. Each one makes the tutor ask first, and not do the work. */
const IDEAS_TEEN = [
  {
    picture: 'pencil',
    title: 'Homework, step by step',
    more: 'one hint at a time',
    text: IDEAS_YOUNG[0].text,
  },
  {
    picture: 'quiz',
    title: 'Get ready for a test',
    more: 'with practice questions',
    text: 'Help me get ready for a test. Ask me for the subject and topics first, then quiz me one question at a time.',
  },
  {
    picture: 'sun',
    title: 'Explain it another way',
    more: 'when class didn’t click',
    text: 'I didn’t understand something in class. Ask me what it was, then explain it in a different way with an example.',
  },
  {
    picture: 'check',
    title: 'Check my thinking',
    more: 'and find the mistake myself',
    text: 'I solved a problem but I’m not sure about it. Ask me for the problem and my steps, then help me find any mistake myself.',
  },
  {
    picture: 'book',
    title: 'Plan an essay',
    more: 'from the question to an outline',
    text: 'Help me plan an essay. Ask me about the assignment, then ask me questions so that I can build my own outline.',
  },
  {
    picture: 'calendar',
    title: 'Make a study plan',
    more: 'for this week',
    text: 'Help me make a study plan for this week. Ask me what is due and when.',
  },
];

const STILL_WORKING_AFTER_MS = 10000;

/**
 * @param {object} chat
 * @param {import('./server.js').Me} chat.me
 * @param {string | null} chat.id Null for a new chat.
 * @param {import('./server.js').Message[]} chat.messages
 * @param {(id: string, title?: string) => void} chat.changed
 * @param {() => void} chat.signedOut
 */
export function chatView({ me, id, messages, changed, signedOut }) {
  /** @type {AbortController | null} */
  let answering = null;

  const talk = el('ol', { class: 'talk', 'aria-label': 'Messages' });
  const field = el('textarea', {
    id: 'message',
    rows: '1',
    placeholder: me.layout === 'young' ? 'Write here…' : 'Ask a question…',
    autocomplete: 'off',
  });
  const button = el('button', { type: 'submit', class: 'send' });
  const form = el(
    'form',
    { class: 'write', onsubmit: submit },
    el('label', { for: 'message', class: 'only-heard' }, 'Write to the tutor'),
    field,
    button,
  );
  const start = startPage();
  // The start page has a heading of its own.
  const heading = el('h1', { class: 'only-heard', hidden: true }, 'Chat with the tutor');
  const view = el('div', { class: 'chat' }, start, heading, talk, form);

  field.addEventListener('input', grow);
  field.addEventListener('keydown', (event) => {
    // While a word is being put together, for example in Japanese, Enter belongs to it.
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) submit(event);
  });
  messages.forEach((message) => {
    const place = add(message.role);
    if (message.role === 'user') place.append(el('p', { class: 'typed' }, message.text));
    else showAnswer(place, message.text, message.whole ? '' : 'This answer was not finished.');
  });
  showState();

  function startPage() {
    const name = me.name.replace(/\d+$/, '');
    const hello = name.charAt(0).toUpperCase() + name.slice(1);
    return el(
      'section',
      { class: 'start', 'aria-labelledby': 'hello' },
      el('h1', { id: 'hello' }, `Hi ${hello}! What are we learning today?`),
      el(
        'ul',
        { class: 'ideas' },
        ...(me.layout === 'young' ? IDEAS_YOUNG : IDEAS_TEEN).map((idea) =>
          el(
            'li',
            {},
            el(
              'button',
              { type: 'button', onclick: () => ask(idea.text) },
              picture(idea.picture),
              el('span', { class: 'idea' }, el('strong', {}, idea.title), ' ', idea.more),
            ),
          ),
        ),
      ),
    );
  }

  /** @param {'user' | 'assistant'} role */
  function add(role) {
    const mine = role === 'user';
    const place = el('li', { class: mine ? 'mine' : 'tutors' });
    place.append(el('h2', { class: 'only-heard' }, mine ? 'You' : 'Tutor'));
    talk.append(place);
    start.hidden = true;
    heading.hidden = false;
    return place;
  }

  function showState() {
    button.textContent = answering ? 'Stop' : 'Send';
    button.classList.toggle('stop', answering !== null);
  }

  function grow() {
    field.style.height = 'auto';
    field.style.height = `${field.scrollHeight + 2}px`;
  }

  /** @param {Event} event */
  function submit(event) {
    event.preventDefault();
    if (answering) {
      if (event.type === 'submit') answering.abort();
      return;
    }
    const text = field.value.trim();
    if (!text) {
      field.focus();
      return;
    }
    field.value = '';
    grow();
    ask(text);
  }

  /**
   * @param {HTMLElement} place
   * @param {string} text
   * @param {string} [note]
   */
  function showAnswer(place, text, note = '') {
    const lines = helpLinesIn(text);
    place.classList.toggle('with-help', lines.length > 0);
    const parts = [place.firstElementChild || '', el('div', { class: 'answer' }, inParts(text))];
    if (lines.length) {
      parts.push(
        el(
          'p',
          { class: 'help-lines' },
          ...lines.map((line) => el('a', { href: line.address }, line.name)),
        ),
      );
    }
    if (note) parts.push(el('p', { class: 'note' }, note));
    if (text && canRead()) parts.push(readButton(text));
    place.replaceChildren(...parts);
  }

  /** @param {string} text */
  function readButton(text) {
    let reading = false;
    const show = () => {
      words.textContent = reading ? 'Stop reading' : 'Read to me';
    };
    const words = el('span');
    const node = el(
      'button',
      {
        type: 'button',
        class: 'read',
        onclick: () => {
          reading = !reading;
          show();
          if (!reading) stopReading();
          else {
            read(asSpoken(text), () => {
              reading = false;
              show();
            });
          }
        },
      },
      picture('speaker'),
      words,
    );
    show();
    return node;
  }

  /** @param {string} question */
  async function ask(question) {
    if (answering) return;
    const stop = new AbortController();
    answering = stop;
    showState();
    stopReading();
    const mine = add('user');
    mine.append(el('p', { class: 'typed' }, question));
    const place = add('assistant');
    const waiting = el('p', { class: 'waiting' }, 'Working on it');
    place.append(waiting);
    // The question goes to the top and then nothing moves, so that a student who reads
    // slowly or has the page enlarged keeps their place.
    mine.scrollIntoView({ block: 'start' });
    announce('Working on it.');
    const later = setTimeout(() => {
      waiting.textContent = 'Still working on it. This can take a moment';
      if (view.isConnected) announce('Still working on it. This can take a moment.');
    }, STILL_WORKING_AFTER_MS);

    let words = '';
    let note = '';
    let drawing = 0;
    let complete = false;
    const finish = () => {
      complete = true;
      clearTimeout(later);
      cancelAnimationFrame(drawing);
      answering = null;
      showState();
      showAnswer(place, words, note);
      if (!view.isConnected) return;
      const heard = [words && asSpoken(words), note].filter(Boolean).join(' ');
      announce(heard, { now: helpLinesIn(heard).length > 0 });
      if (device.get('read-aloud') === 'yes' && words) {
        /** @type {HTMLButtonElement | null} */ (place.querySelector('.read'))?.click();
      }
    };
    try {
      for await (const line of send(id, question, stop.signal)) {
        if (line.chat && !id) {
          id = line.chat;
          changed(id);
        }
        // The name of the chat can come a while after the answer.
        if (line.title && id) changed(id, line.title);
        if (line.done) finish();
        if (line.failed) note = line.failed;
        if (line.text) {
          words += line.text;
          clearTimeout(later);
          drawing ||= requestAnimationFrame(() => {
            drawing = 0;
            if (answering === stop) showWhileWriting(place, words);
          });
        }
      }
      if (!complete) throw new Problem(NOT_REACHED, 0);
    } catch (error) {
      if (complete && error instanceof Problem) return;
      if (stop.signal.aborted) note = 'You stopped this answer.';
      else if (error instanceof Problem) {
        note = error.message;
        if (error.status === 401) signedOut();
        if (!field.value) {
          field.value = question;
          grow();
        }
      } else throw error;
    } finally {
      if (!complete) finish();
    }
  }

  /** @param {HTMLElement} place @param {string} words */
  function showWhileWriting(place, words) {
    place.replaceChildren(
      place.firstElementChild || '',
      el('div', { class: 'answer' }, inParts(words)),
    );
  }

  return {
    view,
    get id() {
      return id;
    },
    get isAnswering() {
      return answering !== null;
    },
    stop() {
      if (answering) answering.abort();
    },
    focus() {
      field.focus();
    },
  };
}
