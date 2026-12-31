// Small helpers for building the page. Text is only ever set as text, never as HTML.

/**
 * @template {keyof HTMLElementTagNameMap} K
 * @param {K} tag
 * @param {Record<string, string | boolean | ((event: Event) => void)>} [attributes]
 *   Attributes by name. `onclick` and the like take a function. `true` sets an attribute
 *   without a value, `false` leaves it out.
 * @param {...(Node | string)} children
 * @returns {HTMLElementTagNameMap[K]}
 */
export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (typeof value === 'function') node.addEventListener(name.slice(2), value);
    else if (value === true) node.setAttribute(name, '');
    else if (value !== false) node.setAttribute(name, value);
  }
  node.append(...children);
  return node;
}

/** @param {string} id @returns {HTMLElement} */
export function byId(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error(`The page has no "${id}".`);
  return node;
}

const SVG = 'http://www.w3.org/2000/svg';

/** One of the drawings in pictures.svg, which only decorate. @param {string} name */
export function picture(name) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', 'picture');
  const use = document.createElementNS(SVG, 'use');
  use.setAttribute('href', `/page/pictures.svg#${name}`);
  svg.append(use);
  return svg;
}

/**
 * Have a screen reader say this once. `now` interrupts what it is reading.
 * @param {string} text
 * @param {{ now?: boolean }} [how]
 */
export function announce(text, { now = false } = {}) {
  const region = byId(now ? 'said-now' : 'said-politely');
  region.textContent = '';
  // Without a pause, the same sentence twice in a row counts as no change.
  setTimeout(() => {
    region.textContent = text;
  }, 100);
  // Nobody should come across it a second time when they read the page.
  setTimeout(() => {
    if (region.textContent === text) region.textContent = '';
  }, 5000);
}
