// Puts the page together: signing in, the list of chats, and the chat that is open.

import { chatView } from './chat.js';
import { openHelp, openSettings, useTextSize } from './dialogs.js';
import { announce, byId, el } from './dom.js';
import { stopReading, whenAvailable } from './read-aloud.js';
import { chat, myChats, Problem, signIn, signOut, whoAmI } from './server.js';

const main = byId('main');
const list = byId('chats');
const showList = byId('open-chats');
const forStudents = [showList, byId('open-settings'), byId('sign-out')];

/** @type {import('./server.js').Me | null} */
let me = null;
/** @type {ReturnType<typeof chatView> | null} */
let shown = null;
/** Chats in which the tutor is still writing, so that they can be left and opened again. */
/** @type {Set<ReturnType<typeof chatView>>} */
const writing = new Set();
/** @type {import('./server.js').ChatInList[]} */
let chats = [];

useTextSize();
byId('open-help').addEventListener('click', openHelp);
byId('open-settings').addEventListener('click', openSettings);
byId('home').addEventListener('click', () => (me ? newChat() : main.focus()));
byId('sign-out').addEventListener('click', leave);
showList.addEventListener('click', () => setListOpen(list.hidden));
window.addEventListener('pagehide', stopReading);
begin();

async function begin() {
  try {
    const student = await whoAmI();
    if (student) await welcome(student);
    else showSignIn();
  } catch (error) {
    showProblem(error);
  }
}

/** @param {unknown} error */
function showProblem(error) {
  if (!(error instanceof Problem)) throw error;
  main.replaceChildren(
    el(
      'section',
      { class: 'card' },
      el('p', {}, error.message),
      el('button', { type: 'button', onclick: begin }, 'Try again'),
    ),
  );
  announce(error.message, { now: true });
}

// -- signing in -------------------------------------------------------------------------

function showSignIn() {
  me = null;
  shown = null;
  chats = [];
  writing.clear();
  document.body.className = 'signed-out';
  forStudents.forEach((node) => (node.hidden = true));
  setListOpen(false);
  list.replaceChildren();

  const problem = el('p', { id: 'problem', class: 'problem' });
  const name = el('input', {
    id: 'name', autocomplete: 'username', autocapitalize: 'none', spellcheck: 'false', required: true,
    'aria-describedby': 'problem',
  });
  const password = el('input', {
    id: 'password', type: 'password', autocomplete: 'current-password', required: true,
    'aria-describedby': 'problem',
  });
  const show = el(
    'button',
    {
      type: 'button',
      class: 'quiet',
      'aria-pressed': 'false',
      onclick: () => {
        const visible = password.type === 'password';
        password.type = visible ? 'text' : 'password';
        show.setAttribute('aria-pressed', String(visible));
      },
    },
    'Show password',
  );
  const submit = el('button', { type: 'submit' }, 'Sign in');
  main.replaceChildren(
    el(
      'form',
      {
        class: 'card sign-in',
        onsubmit: async (event) => {
          event.preventDefault();
          submit.disabled = true;
          problem.textContent = '';
          try {
            await welcome(await signIn(name.value, password.value));
          } catch (error) {
            if (!(error instanceof Problem)) throw error;
            problem.textContent = error.message;
            announce(error.message, { now: true });
            password.focus();
          } finally {
            submit.disabled = false;
          }
        },
      },
      el('img', { src: '/page/sunflower.png', alt: '', width: '112', height: '112' }),
      el('h1', {}, 'Hi! Who’s learning today?'),
      el('label', { for: 'name' }, 'Your name'),
      name,
      el('label', { for: 'password' }, 'Your password'),
      password,
      show,
      problem,
      submit,
      el('p', { class: 'note' }, 'Don’t know them? Ask your parent or your teacher.'),
    ),
  );
  name.focus();
}

async function leave() {
  try {
    await signOut();
  } catch (error) {
    if (!(error instanceof Problem)) throw error;
    // Whoever comes next must not see these chats, so say that it didn't work.
    announce(error.message, { now: true });
    main.replaceChildren(el('p', { class: 'card' }, `You are still signed in. ${error.message}`));
    return;
  }
  stopReading();
  showSignIn();
  announce('You are signed out.');
}

// -- chats ------------------------------------------------------------------------------

/** @param {import('./server.js').Me} student */
async function welcome(student) {
  me = student;
  document.body.className = student.layout;
  forStudents.forEach((node) => (node.hidden = false));
  newChat();
  // Beside the chat there is room for the list on a large screen.
  setListOpen(student.layout === 'teen' && window.matchMedia('(min-width: 56rem)').matches);
  await loadChats();
}

async function loadChats() {
  try {
    chats = await myChats();
  } catch (error) {
    if (!(error instanceof Problem)) throw error;
    announce(error.message);
  }
  showChats();
}

/** @param {boolean} open */
function setListOpen(open) {
  list.hidden = !open;
  showList.setAttribute('aria-expanded', String(open));
}

/** @param {ReturnType<typeof chatView>} next */
function show(next) {
  stopReading();
  if (shown?.isAnswering) writing.add(shown);
  shown = next;
  writing.delete(next);
  main.replaceChildren(next.view);
  showChats();
  if (!window.matchMedia('(min-width: 56rem)').matches) setListOpen(false);
  next.focus();
}

/** @param {string | null} id @param {import('./server.js').Message[]} messages */
function view(id, messages) {
  const student = me;
  if (!student) throw new Error('Nobody is signed in.');
  const made = chatView({
    me: student,
    id,
    messages,
    signedOut: showSignIn,
    changed: (chatId, title) => {
      // An answer can go on after its student signed out. It is not in the next one's list.
      if (me !== student) return;
      const known = chats.find((one) => one.id === chatId);
      if (known) known.title = title || known.title;
      else chats.unshift({ id: chatId, title: title || 'New chat', used_at: Date.now() / 1000 });
      showChats();
    },
  });
  return made;
}

function newChat() {
  show(view(null, []));
}

/** @param {string} id */
async function openChat(id) {
  const still = [...writing].find((one) => one.id === id && one.isAnswering);
  if (still) {
    show(still);
    return;
  }
  try {
    show(view(id, await chat(id)));
  } catch (error) {
    if (error instanceof Problem && error.status === 401) showSignIn();
    else showProblem(error);
  }
}

function showChats() {
  if (!me) return;
  const items = chats.map((one) =>
    el(
      'li',
      {},
      el(
        'button',
        { type: 'button', 'aria-current': shown?.id === one.id ? 'true' : 'false', onclick: () => openChat(one.id) },
        one.title,
      ),
    ),
  );
  list.replaceChildren(
    el('button', { type: 'button', class: 'new-chat', onclick: newChat }, 'New chat'),
    items.length ? el('ul', {}, ...items) : el('p', { class: 'note' }, 'Your chats will be here.'),
  );
}

whenAvailable((can) => document.body.classList.toggle('can-read', can));
