import { test } from 'node:test';
import assert from 'node:assert/strict';
import { emailAlertsOff } from '../components/emailAlertsNotice.js';

test('email alerts are off only when the server says so', () => {
  assert.equal(emailAlertsOff({ email_alerts_enabled: false }), true);
  assert.equal(emailAlertsOff({ email_alerts_enabled: true }), false);
});

test('a failed or older account response does not raise a false alarm', () => {
  assert.equal(emailAlertsOff(null), false);
  assert.equal(emailAlertsOff({}), false);
});
