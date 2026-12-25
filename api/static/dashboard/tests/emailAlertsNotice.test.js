import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  EMAIL_FAILING_TEXT, EMAIL_OFF_TEXT, emailAlertsOff, emailFailingReason,
} from '../components/emailAlertsNotice.js';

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

test('a parent reads why the mail server cannot be used', () => {
  assert.match(emailFailingReason({ email_ready: true, email_problem: 'certificate' }), /certificate/);
  assert.match(emailFailingReason({ email_ready: true, email_problem: 'sign_in' }), /password/);
  // A reason that this page does not know yet still has to show.
  assert.match(emailFailingReason({ email_ready: true, email_problem: 'other' }), /could not connect/);
});

test('nothing is said while the mail server works, or when nobody knows', () => {
  assert.equal(emailFailingReason({ email_ready: true, email_problem: null }), '');
  assert.equal(emailFailingReason({ email_ready: true }), '');
  assert.equal(emailFailingReason(null), '');
  assert.equal(emailFailingReason({ email_ready: false, email_problem: 'sign_in' }), '');
});

test('the note about the mail server does not hint at a report', () => {
  assert.match(EMAIL_FAILING_TEXT, /does not mean that a child reported something/);
});
