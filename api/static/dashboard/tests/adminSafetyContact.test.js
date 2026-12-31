import { test } from 'node:test';
import assert from 'node:assert/strict';
import './adminModules.js';

const { contactText, emailText } = await import('../../admin/components/safetyContactBanner.js');

const state = (changes) => ({
  problem: 'unconfirmed', address: 'nurse@school.example', sent_at: '2026-12-24T15:00:00+00:00', tutor_open: false, ...changes,
});

test('nothing is said when the adult would be told', () => {
  assert.equal(contactText(state({ problem: null, tutor_open: true })), '');
});

test('the operator learns whom to ask for the code, and that students are waiting', () => {
  const text = contactText(state({}));
  assert.match(text, /nurse@school\.example/);
  assert.match(text, /code/);
  assert.match(text, /can't use the tutor/);
});

test('a home is not told that students are waiting', () => {
  assert.doesNotMatch(contactText(state({ tutor_open: true })), /can't use the tutor/);
});

test('an email that did not go out yet is not called sent', () => {
  const text = contactText(state({ sent_at: null }));
  assert.match(text, /has not gone out yet/);
  assert.doesNotMatch(text, /We emailed/);
});

test('a school that is closed for another reason hears the reason', () => {
  assert.match(contactText(state({ problem: 'unset', address: null })), /SAFETY_CONTACT_EMAIL/);
  assert.match(contactText(state({ problem: 'no_email' })), /Email is off/);
});

test('an account of the named adult is reported although the tutor stays open', () => {
  assert.match(contactText(state({ problem: 'has_account', tutor_open: true })), /has an account here/);
});

test('a home that named nobody is told on the parent dashboard, not here', () => {
  assert.equal(contactText(state({ problem: 'unset', address: null, tutor_open: true })), '');
  assert.equal(contactText(state({ problem: 'no_email', tutor_open: true })), '');
});

test('the operator reads why no emails go out', () => {
  assert.match(emailText(state({ email_problem: 'certificate' })), /certificate could not be verified/);
  assert.match(emailText(state({ email_problem: 'sign_in' })), /SMTP_PASSWORD/);
  assert.match(emailText(state({ email_problem: 'other' })), /could not connect/);
  assert.equal(emailText(state({ email_problem: null })), '');
  assert.equal(emailText(state({})), '');
});
