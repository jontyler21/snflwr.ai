// core/a11y.js — What a screen reader, a keyboard or a magnifier needs and the pages can't
// get from HTML alone. Used by the parent dashboard, the administrator's and the emailed pages.

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

/** How long a button may take to come back after its page was drawn again. */
const REDRAW_MS = 10000;

let politeRegion = null;
let urgentRegion = null;
const waiting = new Map();

function liveRegion(kind) {
  const region = document.createElement('div');
  region.className = 'sr-only';
  region.setAttribute('aria-live', kind);
  region.setAttribute('aria-atomic', 'true');
  document.body.appendChild(region);
  return region;
}

/**
 * Screen readers miss text that appears together with its live region, so both regions
 * have to be on the page before there is anything to say.
 */
export function prepareAnnouncements() {
  if (!politeRegion || !politeRegion.isConnected) politeRegion = liveRegion('polite');
  if (!urgentRegion || !urgentRegion.isConnected) urgentRegion = liveRegion('assertive');
}

/** Have a screen reader say `text`. `urgent` interrupts what it is reading. */
export function announce(text, { urgent = false } = {}) {
  prepareAnnouncements();
  const region = urgent ? urgentRegion : politeRegion;
  if (waiting.has(region)) {
    waiting.get(region).push(String(text));
    return;
  }
  waiting.set(region, [String(text)]);
  region.textContent = '';
  // Without a pause, the same sentence twice in a row counts as no change.
  setTimeout(() => {
    region.textContent = waiting.get(region).join(' ');
    waiting.delete(region);
  }, 100);
}

let settling = 0;

/** Say how a list changed once the person stops typing, not after every letter. */
export function announceWhenSettled(text) {
  clearTimeout(settling);
  settling = setTimeout(() => announce(text), 700);
}

/** How long a message that goes away by itself stays: time to read it, and to find it. */
export function readingTime(text) {
  return Math.max(8000, 100 * String(text).length);
}

/** Name the page in the browser's tab, which is also the first thing a screen reader says. */
export function setPageTitle(page, site) {
  document.title = page ? `${page} · ${site}` : site;
}

/** Tie a hint or an error to its field, so that it is read together with the field. */
export function describeField(input, note) {
  if (!note.id) note.id = input.id + '-hint';
  const ids = (input.getAttribute('aria-describedby') || '').split(' ').filter(Boolean);
  if (!ids.includes(note.id)) input.setAttribute('aria-describedby', [...ids, note.id].join(' '));
}

/**
 * Take the person to the field that has to be corrected. `message` is the element with
 * the error. The field counts as wrong until it is changed.
 */
export function pointToField(input, message) {
  const before = input.getAttribute('aria-describedby');
  describeField(input, message);
  input.setAttribute('aria-invalid', 'true');
  input.focus();
  const clear = () => {
    input.removeAttribute('aria-invalid');
    if (before) input.setAttribute('aria-describedby', before);
    else input.removeAttribute('aria-describedby');
    input.removeEventListener('input', clear);
    input.removeEventListener('change', clear);
  };
  input.addEventListener('input', clear);
  input.addEventListener('change', clear);
}

/** Buttons of which one is chosen: says which, not only shows it. */
export function markChosen(group, chosen) {
  group.querySelectorAll('button').forEach((button) => {
    button.classList.toggle('active', button === chosen);
    button.setAttribute('aria-pressed', String(button === chosen));
  });
}

function isShown(node) {
  return node.isConnected && node.getClientRects().length > 0;
}

/** Keep the Tab key inside an open dialog, wherever the focus is now. */
export function trapTab(event, dialog) {
  if (event.key !== 'Tab') return;
  const stops = Array.from(dialog.querySelectorAll(FOCUSABLE)).filter(isShown);
  if (stops.length === 0) {
    event.preventDefault();
    return;
  }
  const first = stops[0];
  const last = stops[stops.length - 1];
  const now = document.activeElement;
  const outside = !dialog.contains(now);
  // A place in the dialog that isn't a stop, such as its heading, lies before or after them.
  const isAfter = (node) => now.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING;
  if (event.shiftKey && (outside || now === first || isAfter(first))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (outside || !isAfter(last))) {
    event.preventDefault();
    first.focus();
  }
}

/** Focus a part of the page that isn't a control, without adding a stop for the Tab key. */
function focusPlace(node) {
  if (!node.matches(FOCUSABLE) && !node.hasAttribute('tabindex')) {
    node.setAttribute('tabindex', '-1');
    node.addEventListener('blur', () => node.removeAttribute('tabindex'), { once: true });
  }
  node.focus({ preventScroll: true });
}

/** What makes a control the same one after its page was drawn again, or '' for no control. */
function signature(node) {
  if (!node.matches('button, a[href], input, select, textarea, summary')) return '';
  // Pressing Enter twice must never delete the next thing in the list.
  if (node.classList.contains('btn-danger')) return '';
  const name = node.id || node.getAttribute('aria-label') || node.textContent.trim();
  return name && [node.tagName, node.type || '', name].join('|');
}

function controlsLike(wanted, root) {
  return Array.from(root.querySelectorAll(FOCUSABLE))
    .filter((node) => isShown(node) && signature(node) === wanted);
}

/**
 * Keep the place of somebody who can't see or point.
 *
 * When the control that has the focus is removed, hidden or switched off, a browser puts
 * the focus nowhere: a screen reader starts again at the top of the page. From here on the
 * focus goes to the nearest part that is still there, and back to the control itself when
 * the page is drawn again with it or when it is switched on again.
 */
export function keepPlace() {
  let last = null; // the control that had the focus last
  let lastSignature = ''; // or '' when there is another one like it, which must not get the focus
  let ancestors = [];
  let sought = null; // what to go back to, when it appears again

  document.addEventListener('focusin', (event) => {
    if (sought && event.target !== sought.place && isShown(sought.place)) sought = null;
    last = event.target;
    lastSignature = signature(last);
    if (lastSignature && controlsLike(lastSignature, document).length > 1) lastSignature = '';
    ancestors = [];
    for (let node = last.parentElement; node && node !== document.body; node = node.parentElement) {
      ancestors.push(node);
    }
  });
  // A click on an empty part of the page takes the focus away on purpose.
  document.addEventListener('pointerdown', () => {
    setTimeout(() => {
      if (nothingFocused() && last && isShown(last) && !last.disabled) last = null;
      sought = null;
    });
  });

  // A browser moves the focus away from something hidden only when it draws the page.
  function nothingFocused() {
    const now = document.activeElement;
    return !now || now === document.body || !isShown(now);
  }

  function comeBack() {
    if (Date.now() > sought.until) {
      sought = null;
      return;
    }
    const same = controlsLike(sought.signature, sought.place);
    if (same.length === 1) same[0].focus({ preventScroll: true });
  }

  function look() {
    if (sought && document.activeElement === sought.place) comeBack();
    if (!last || !nothingFocused()) return;
    if (isShown(last)) {
      // Switched off while it works: its place is kept until it can be used again.
      if (!last.disabled) last.focus({ preventScroll: true });
      return;
    }
    const dialogs = document.querySelectorAll('[aria-modal="true"]');
    const dialog = dialogs[dialogs.length - 1];
    const place = ancestors.find(isShown) || document.querySelector('main');
    if (!place || (dialog && !dialog.contains(place))) return;
    const wanted = sought && last === sought.place ? sought.signature : lastSignature;
    focusPlace(place);
    sought = wanted ? { signature: wanted, place, until: Date.now() + REDRAW_MS } : null;
  }

  new MutationObserver(look).observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['disabled', 'hidden'],
  });
}
