/**
 * dataTable.js — A table that a phone can show without scrolling sideways.
 *
 * In a narrow space dashboard.css turns each row into a card, with the column name
 * (data-label) in front of each value. The roles keep it a table for screen readers,
 * which drop that when CSS changes how a table is displayed.
 */

import { el } from '../core/dom.js';

/**
 * @param {string[]} headers
 * @param {Array<Array<string|Node>>} rows one entry per header
 * @returns {HTMLElement}
 */
export function dataTable(headers, rows) {
  const head = el('thead', { role: 'rowgroup' }, [
    el('tr', { role: 'row' }, headers.map((text) => el('th', { role: 'columnheader', scope: 'col', text }))),
  ]);
  const body = el('tbody', { role: 'rowgroup' }, rows.map((cells) =>
    el('tr', { role: 'row' }, cells.map((cell, i) =>
      el('td', { role: 'cell', 'data-label': headers[i] }, [cell])))
  ));
  return el('div', { class: 'table-wrap' }, [el('table', { role: 'table' }, [head, body])]);
}
