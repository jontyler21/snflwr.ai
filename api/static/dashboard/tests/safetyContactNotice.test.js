import { test } from 'node:test';
import assert from 'node:assert/strict';
import { HAS_ACCOUNT_TEXT, NO_CONTACT_TEXT, safetyContactMissing, safetyContactText } from '../components/safetyContactNotice.js';

test('the notice shows only when email works and nobody is named', () => {
  assert.equal(safetyContactMissing({ email_ready: true, safety_contact_ready: false }), true);
  assert.equal(safetyContactMissing({ email_ready: true, safety_contact_ready: true }), false);
  // The notice about email comes first: without email nobody could be told anyway.
  assert.equal(safetyContactMissing({ email_ready: false, safety_contact_ready: false }), false);
});

test('a failed or older account response does not raise a false alarm', () => {
  assert.equal(safetyContactMissing(null), false);
  assert.equal(safetyContactMissing({ email_ready: true }), false);
});

test('the notice does not suggest that a child reported something', () => {
  for (const text of [NO_CONTACT_TEXT, HAS_ACCOUNT_TEXT]) {
    assert.match(text, /does not mean that a child reported/);
  }
});

test('the notice says when the adult who was named has an account', () => {
  assert.equal(safetyContactText({ safety_contact_has_account: true }), HAS_ACCOUNT_TEXT);
  assert.equal(safetyContactText({ safety_contact_has_account: false }), NO_CONTACT_TEXT);
});
