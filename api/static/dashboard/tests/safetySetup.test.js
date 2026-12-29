import { test } from 'node:test';
import assert from 'node:assert/strict';
import { consentNote, emailNote, maskEmail } from '../components/safetySetup.js';

test('maskEmail keeps the first two chars and the domain', () => {
  assert.equal(maskEmail('parent@example.com'), 'pa••••@example.com');
});

test('maskEmail handles a one-char local part', () => {
  assert.equal(maskEmail('a@b.com'), 'a•@b.com');
});

test('maskEmail returns input unchanged when there is no @', () => {
  assert.equal(maskEmail('notanemail'), 'notanemail');
  assert.equal(maskEmail(''), '');
});

test('consentNote asks for the email when it can be sent', () => {
  const note = consentNote({ childName: 'Tommy', email: 'parent@example.com', emailReady: true });
  assert.match(note, /pa••••@example\.com/);
  assert.match(note, /Tommy is under 13/);
});

test('consentNote names the missing step when email is not set up', () => {
  const note = consentNote({ childName: 'Tommy', email: 'parent@example.com', emailReady: false });
  assert.match(note, /email is not set up/i);
  assert.match(note, /Tommy can chat once/);
  assert.doesNotMatch(note, /click below/i);
});

test('emailNote does not promise alerts when email is not set up', () => {
  assert.equal(emailNote('parent@example.com', true), 'pa••••@example.com');
  assert.match(emailNote('parent@example.com', false), /not set up/i);
  assert.match(emailNote('', true), /add one in Settings/);
});

test('a parent who reads email on a phone learns where the link opens', () => {
  const values = { childName: 'Tommy', email: 'parent@example.com', emailReady: true };
  assert.match(consentNote({ ...values, account: { links_open_only_here: true } }), /only on the computer that runs snflwr\.ai/);
  assert.match(consentNote({ ...values, account: { links_open_only_at_home: true } }), /only at home/);
  assert.doesNotMatch(consentNote({ ...values, account: { links_open_only_here: false } }), /opens only/);
});
