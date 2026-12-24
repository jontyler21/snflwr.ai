export function escHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function escAttr(str) {
  return escHtml(str).replace(/"/g, '&quot;');
}

// Browser-only safe element builder (not unit-tested; uses document).
export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'text') node.textContent = v;
    else if (k === 'html') throw new Error('el(): raw html is forbidden; use text');
    else node.setAttribute(k, v);
  }
  for (const c of [].concat(children)) {
    node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return node;
}

/**
 * Replace everything in `host` with a new, empty pane and return the pane.
 *
 * Anything that loads into `host` should call this first and draw only into the
 * pane it gets back. If a newer load takes over `host`, the older pane is no
 * longer on the page, so a slow response cannot overwrite what is shown now.
 */
export function freshPane(host) {
  const pane = el('div');
  host.replaceChildren(pane);
  return pane;
}
