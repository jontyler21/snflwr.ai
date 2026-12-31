// Turns the tutor's text into parts of the page.
//
// The tutor writes simple Markdown. Only what is listed here gets a meaning. Everything
// else stays the text that it is, so nothing in an answer can run or load anything.

import { el } from './dom.js';
import { formula, spoken } from './math.js';

/**
 * The tutor makes up web addresses now and then, and nobody has read what is behind them.
 * Only the pages of the help lines in our fixed replies can be opened.
 */
const MAY_BE_OPENED = new Set(['988lifeline.org', 'takeitdown.ncmec.org']);

const INLINE =
  /(`[^`\n]+`)|(\*\*(?=\S)[^\n]+?\S?\*\*)|(\*(?=[^\s*])[^*\n]+\*)|(https:\/\/[^\s<>()]+)|\$\$(.+?)\$\$|\\\((.+?)\\\)|\\\[(.+?)\\\]|\$(?=[^\s$])((?:\\.|[^$\\\n])*?(?:\\[^\s]|[^\s$\\]))\$(?!\d)/g;
/** "$5 for pens and x$" is about money, and two words in a row are no formula. */
const PROSE = /[A-Za-z]{3,}[,.]?\s+[A-Za-z]{3,}/;

/** @param {string} text @returns {(Node | string)[]} */
function inline(text) {
  const parts = [];
  let from = 0;
  for (const found of text.matchAll(INLINE)) {
    const [whole, code, strong, emphasis, address, ...tex] = found;
    if (found.index > from) parts.push(text.slice(from, found.index));
    if (code) parts.push(el('code', {}, code.slice(1, -1)));
    else if (strong) parts.push(el('strong', {}, ...inline(strong.slice(2, -2))));
    else if (emphasis) parts.push(el('em', {}, ...inline(emphasis.slice(1, -1))));
    else if (address) parts.push(...link(address));
    else parts.push(math(tex.find(Boolean) || '') || whole);
    from = found.index + whole.length;
  }
  if (from < text.length) parts.push(text.slice(from));
  return parts;
}

/** @param {string} tex @param {boolean} [block] */
function math(tex, block = false) {
  const withoutTexts = tex.replace(/\\[A-Za-z]+(?:\{[^{}]*\})?/g, ' ');
  return PROSE.test(withoutTexts) ? null : formula(tex, { block });
}

/** @param {string} written @returns {(Node | string)[]} */
function link(written) {
  const address = written.replace(/[.,;:!?'")\]]+$/, '');
  const rest = written.slice(address.length);
  let host = '';
  try {
    host = new URL(address).hostname;
  } catch {
    // Not an address after all.
  }
  if (!MAY_BE_OPENED.has(host)) return [written];
  const open = el('a', { href: address, target: '_blank', rel: 'noopener noreferrer' }, address);
  return rest ? [open, rest] : [open];
}

const FENCE = /^\s*```/;
const HEADING = /^#{1,6}\s+(.+?)\s*#*$/;
const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBER = /^\s*(\d{1,3})[.)]\s+(.*)$/;
/** A formula with lines of its own. */
const FORMULAS = [
  { begins: /^\s*\$\$/, ends: /\$\$\s*[.,]?\s*$/ },
  { begins: /^\s*\\\[/, ends: /\\\]\s*[.,]?\s*$/ },
];
const LINE = /^\s*([-*_])(\s*\1){2,}\s*$/;

/** @param {string} text @returns {DocumentFragment} */
export function inParts(text) {
  const page = document.createDocumentFragment();
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  /** @type {string[]} */
  let paragraph = [];
  /** @type {HTMLElement | null} */
  let list = null;

  const endParagraph = () => {
    if (!paragraph.length) return;
    const p = el('p');
    paragraph.forEach((line, at) => p.append(...(at ? [el('br')] : []), ...inline(line)));
    page.append(p);
    paragraph = [];
  };
  /** @param {'ul' | 'ol'} tag @param {string} words @param {string} [start] */
  const item = (tag, words, start) => {
    endParagraph();
    if (!list || list.localName !== tag) {
      list = el(tag, start && start !== '1' ? { start } : {});
      page.append(list);
    }
    list.append(el('li', {}, ...inline(words)));
  };

  /** The formula that begins in this line, and the line in which it ends. @param {number} at */
  const formulaFrom = (at) => {
    const kind = FORMULAS.find(({ begins }) => begins.test(lines[at]));
    if (!kind) return null;
    const rest = lines[at].replace(kind.begins, '');
    const written = [rest];
    let last = at;
    while (!kind.ends.test(written[written.length - 1])) {
      last += 1;
      if (last >= lines.length) return null;
      written.push(lines[last]);
    }
    written.push((written.pop() || '').replace(kind.ends, ''));
    const made = math(written.join('\n').trim(), true);
    return made && { made, last };
  };

  for (let at = 0; at < lines.length; at += 1) {
    const line = lines[at];
    const own = formulaFrom(at);
    if (own) {
      endParagraph();
      list = null;
      page.append(el('div', { class: 'formula', tabindex: '0' }, own.made));
      at = own.last;
      continue;
    }
    const heading = HEADING.exec(line);
    const bullet = BULLET.exec(line);
    const number = NUMBER.exec(line);
    if (FENCE.test(line)) {
      endParagraph();
      list = null;
      const code = [];
      for (at += 1; at < lines.length && !FENCE.test(lines[at]); at += 1) code.push(lines[at]);
      page.append(el('pre', { tabindex: '0' }, el('code', {}, code.join('\n'))));
    } else if (LINE.test(line)) {
      endParagraph();
      list = null;
      page.append(el('hr'));
    } else if (heading) {
      endParagraph();
      list = null;
      page.append(el('h3', {}, ...inline(heading[1])));
    } else if (bullet) {
      item('ul', bullet[1]);
    } else if (number) {
      item('ol', number[2], number[1]);
    } else if (!line.trim()) {
      endParagraph();
      // A list goes on after an empty line, if another item of it follows.
      const next = lines.slice(at + 1).find((later) => later.trim()) || '';
      if (!BULLET.test(next) && !NUMBER.test(next)) list = null;
    } else {
      list = null;
      paragraph.push(line);
    }
  }
  endParagraph();
  return page;
}

/**
 * The same text as a person would say it: for a screen reader and for reading aloud.
 * @param {string} text
 */
export function asSpoken(text) {
  const page = el('div');
  page.append(inParts(text));
  page.querySelectorAll('math').forEach((made) => made.replaceWith(spoken(made)));
  page.querySelectorAll('br').forEach((line) => line.replaceWith('\n'));
  page.querySelectorAll('p, li, h3, pre, hr, .formula').forEach((part) => part.append('\n'));
  return (page.textContent || '')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => (/[.!?:;,]["')\u201d]?$/.test(line) ? line : `${line}.`))
    .join(' ');
}

/**
 * A short number counts when the text says to call or text it. 911 and 988 are also the
 * answers to sums.
 * @param {string} number
 */
const toCall = (number) =>
  new RegExp(`\\b(call|text|whisper)\\b[^.!?]{0,60}\\b${number}\\b|\\b${number} is there\\b`, 'i');

/** The help lines that our fixed replies name, and how a phone reaches them. */
const LINES = [
  { written: toCall('911'), name: 'Call 911', address: 'tel:911' },
  { written: toCall('988'), name: 'Call 988', address: 'tel:988' },
  { written: toCall('988'), name: 'Text 988', address: 'sms:988' },
  { written: /\b800-422-4453\b/, name: 'Call Childhelp', address: 'tel:18004224453' },
  { written: /\b800-843-5678\b/, name: 'Call the Center for Missing Children', address: 'tel:18008435678' },
  { written: /\b741741\b/, name: 'Text HOME to 741741', address: 'sms:741741' },
];

/** @param {string} text */
export function helpLinesIn(text) {
  return LINES.filter((line) => line.written.test(text));
}
