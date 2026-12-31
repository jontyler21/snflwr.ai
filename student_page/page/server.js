// Talks to the program that serves this page, and to nothing else.

/** What went wrong, in words for the student. */
export class Problem extends Error {
  /** @param {string} message @param {number} status */
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** Shown when the program itself can't be reached. The help stays on the page. */
export const NOT_REACHED =
  'I can’t reach the tutor right now. Check that this device is online and try again in a ' +
  'moment. If something is worrying you or you don’t feel safe, tell a grown-up you ' +
  'trust, or call or text 988 any time.';

/**
 * @param {string} path
 * @param {object} [body] Sent as JSON with POST. Without it the request is a GET.
 * @param {AbortSignal} [signal]
 */
async function ask(path, body, signal) {
  let response;
  try {
    response = await fetch(`/student/${path}`, {
      method: body ? 'POST' : 'GET',
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (error) {
    if (signal && signal.aborted) throw error;
    throw new Problem(NOT_REACHED, 0);
  }
  if (response.ok) return response;
  let words = NOT_REACHED;
  try {
    words = (await response.json()).problem || words;
  } catch {
    // A gateway answered with a page of its own.
  }
  throw new Problem(words, response.status);
}

/** @typedef {{ name: string, layout: 'young' | 'teen' }} Me */
/** @typedef {{ id: string, title: string, used_at: number }} ChatInList */
/** @typedef {{ role: 'user' | 'assistant', text: string, whole: boolean }} Message */

/** @returns {Promise<Me | null>} The student, or null when nobody is signed in. */
export async function whoAmI() {
  try {
    return await (await ask('me')).json();
  } catch (error) {
    if (error instanceof Problem && error.status === 401) return null;
    throw error;
  }
}

/** @param {string} name @param {string} password @returns {Promise<Me>} */
export async function signIn(name, password) {
  return (await ask('sign-in', { name, password })).json();
}

export async function signOut() {
  await ask('sign-out', {});
}

/** @returns {Promise<ChatInList[]>} */
export async function myChats() {
  return (await ask('chats')).json();
}

/** @param {string} id @returns {Promise<Message[]>} */
export async function chat(id) {
  return (await ask(`chats/${encodeURIComponent(id)}`)).json();
}

/** @param {object} setting @returns {Promise<string>} The tutor's words about it. */
export async function set(setting) {
  return (await (await ask('settings', setting)).json()).text;
}

/** @typedef {{ chat?: string, text?: string, title?: string, failed?: string, done?: true }} Line */

/**
 * Sends a message, and gives what comes back line by line while it arrives.
 * @param {string | null} chatId
 * @param {string} text
 * @param {AbortSignal} signal Aborting it stops the answer. The message is checked anyway.
 * @returns {AsyncGenerator<Line>}
 */
export async function* send(chatId, text, signal) {
  const response = await ask('messages', { chat: chatId, text }, signal);
  if (!response.body) throw new Problem(NOT_REACHED, 0);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let unread = '';
  for (;;) {
    let part;
    try {
      part = await reader.read();
    } catch (error) {
      if (signal.aborted) throw error;
      throw new Problem(NOT_REACHED, 0);
    }
    unread += decoder.decode(part.value, { stream: !part.done });
    const lines = unread.split('\n');
    unread = lines.pop() || '';
    for (const line of lines) {
      if (line) yield JSON.parse(line);
    }
    if (part.done) return;
  }
}
