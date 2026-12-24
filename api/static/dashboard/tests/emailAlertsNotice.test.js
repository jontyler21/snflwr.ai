import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EMAIL_OFF_TEXT, emailAlertsOff } from '../components/emailAlertsNotice.js';

test('email alerts are off only when the server says so', () => {
  assert.equal(emailAlertsOff({ email_ready: false }), true);
  assert.equal(emailAlertsOff({ email_ready: true }), false);
});

test('a failed or older account response does not raise a false alarm', () => {
  assert.equal(emailAlertsOff(null), false);
  assert.equal(emailAlertsOff({}), false);
});

test('the notice says that no adult outside the home can be told either', () => {
  assert.match(EMAIL_OFF_TEXT, /without email no other adult can be told/);
  // A parent must not take it for a sign that their child reported something.
  assert.match(EMAIL_OFF_TEXT, /does not mean that a child reported something/);
});
