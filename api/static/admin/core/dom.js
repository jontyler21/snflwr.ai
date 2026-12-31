// core/dom.js — Safe DOM helpers and formatting utilities (zero innerHTML).

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  if (tag === 'th') node.setAttribute('scope', 'col');
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === 'text') {
      node.textContent = String(value);
    } else if (key === 'class') {
      node.className = String(value);
    } else if (key === 'hidden') {
      node.hidden = Boolean(value);
    } else if (key === 'disabled') {
      node.disabled = Boolean(value);
    } else if (key === 'checked') {
      node.checked = Boolean(value);
    } else if (key === 'value') {
      node.value = String(value);
    } else {
      node.setAttribute(key, value === true ? '' : String(value));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child == null || child === false) continue;
    if (typeof child === 'string' || typeof child === 'number') {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  }
  return node;
}

export function clear(node) {
  if (node) node.textContent = '';
}

export function loadingEl(label = 'Loading…') {
  return el('div', { class: 'loading' }, [
    el('span', { class: 'spinner', 'aria-hidden': 'true' }),
    document.createTextNode(' ' + label),
  ]);
}

/** A wide table that is scrolled sideways, also with the arrow keys. */
export function tableArea(label, table) {
  return el('div', { class: 'table-wrap', tabindex: '0', role: 'region', 'aria-label': label }, [table]);
}

/** A button's text with a picture in front that isn't read aloud. */
export function withIcon(icon, text) {
  return [el('span', { 'aria-hidden': 'true', text: icon + ' ' }), text];
}

export function emptyStateEl(icon, text) {
  return el('div', { class: 'empty-state' }, [
    el('div', { class: 'empty-icon', 'aria-hidden': 'true', text: icon }),
    el('p', { text }),
  ]);
}

export function fmtTime(iso) {
  if (!iso) return '—';
  try {
    const d = new Date(iso);
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch (_) {
    return String(iso);
  }
}

export function fmtDate(iso) {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleDateString();
  } catch (_) {
    return String(iso);
  }
}

export function timeAgo(iso) {
  if (!iso) return 'Never';
  try {
    const diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
    if (diff < 60) return 'Just now';
    if (diff < 3600) return Math.floor(diff / 60) + 'm ago';
    if (diff < 86400) return Math.floor(diff / 3600) + 'h ago';
    return Math.floor(diff / 86400) + 'd ago';
  } catch (_) {
    return String(iso);
  }
}

export const GRADES = [
  { v: '', l: 'Select grade…' },
  { v: 'kindergarten', l: 'Kindergarten' },
  { v: '1st', l: '1st Grade' }, { v: '2nd', l: '2nd Grade' }, { v: '3rd', l: '3rd Grade' },
  { v: '4th', l: '4th Grade' }, { v: '5th', l: '5th Grade' }, { v: '6th', l: '6th Grade' },
  { v: '7th', l: '7th Grade' }, { v: '8th', l: '8th Grade' }, { v: '9th', l: '9th Grade' },
  { v: '10th', l: '10th Grade' }, { v: '11th', l: '11th Grade' }, { v: '12th', l: '12th Grade' },
];

export function normalizeGradeValue(raw) {
  const s = String(raw || '').toLowerCase().trim();
  if (s === 'k' || s === 'kindergarten') return 'kindergarten';
  const map = {
    '1': '1st', '2': '2nd', '3': '3rd', '4': '4th', '5': '5th', '6': '6th',
    '7': '7th', '8': '8th', '9': '9th', '10': '10th', '11': '11th', '12': '12th',
  };
  return map[s] || s;
}

export function formatGrade(g) {
  if (!g) return '—';
  const map = {
    'pre-k': 'Pre-K', 'kindergarten': 'K', 'k': 'K',
    '1st': '1st', '2nd': '2nd', '3rd': '3rd', '4th': '4th',
    '5th': '5th', '6th': '6th', '7th': '7th', '8th': '8th',
    '9th': '9th', '10th': '10th', '11th': '11th', '12th': '12th',
    'college': 'College',
  };
  return map[String(g).toLowerCase()] || g;
}
