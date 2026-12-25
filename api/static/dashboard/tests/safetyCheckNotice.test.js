import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SAFETY_CHECK_TEXT, safetyCheckBehind } from '../components/safetyCheckNotice.js';

test('the note is shown only when the server says that the check is behind', () => {
  assert.equal(safetyCheckBehind({ safety_check_behind: true }), true);
  assert.equal(safetyCheckBehind({ safety_check_behind: false }), false);
  assert.equal(safetyCheckBehind({}), false);
  assert.equal(safetyCheckBehind(null), false);
});

test('the note does not hint at a report', () => {
  assert.match(SAFETY_CHECK_TEXT, /Every family/);
  assert.match(SAFETY_CHECK_TEXT, /does not mean that a child reported something/);
});
