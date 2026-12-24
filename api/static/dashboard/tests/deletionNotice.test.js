import { test } from 'node:test';
import assert from 'node:assert/strict';
import { consentDeadline, deletedText, deletionNotices } from '../components/deletionNotice.js';

const maya = { profile_id: 'p1', name: 'Maya' };
const item = (kind, count = 1) => ({ kind, profile_id: 'p1', count, delete_on: '2027-01-05' });

test('a notice names the child, the number and the day', () => {
  const [one] = deletionNotices([item('note', 3)], [maya]);
  assert.equal(one.title, "3 of Maya's study notes will be deleted on January 5, 2027");
  assert.match(one.detail, /changed/);
  assert.equal(one.href, '#/vault?profile_id=p1');
  assert.match(deletionNotices([item('note')], [maya])[0].title, /^1 of Maya's study notes will/);
});

test('an old safety record opens where the parent can still find it', () => {
  const [one] = deletionNotices([item('incident', 2)], [{ ...maya, name: 'Maya & Jo' }]);
  assert.match(one.title, /^2 safety records about Maya & Jo will be deleted on/);
  assert.equal(one.href, '#/safety?profileId=p1&profileName=Maya%20%26%20Jo&days=all');
});

test('a profile without consent says that everything goes with it', () => {
  const [one] = deletionNotices([item('consent')], [maya]);
  assert.equal(one.title, "Maya's profile will be deleted on January 5, 2027");
  assert.match(one.detail, /consent/);
  assert.equal(one.href, '#/children');
});

test('something about a child who is no longer listed is left out', () => {
  assert.deepEqual(deletionNotices([item('note')], []), []);
  assert.deepEqual(deletionNotices([item('a kind added later')], [maya]), []);
});

test('the day on the consent button is the one for that child', () => {
  assert.equal(consentDeadline([item('note'), item('consent')], 'p1'), 'January 5, 2027');
  assert.equal(consentDeadline([item('consent')], 'p2'), '');
  assert.equal(consentDeadline([], 'p1'), '');
});

test('the parent is told what is still to be deleted', () => {
  assert.match(deletedText('Maya', {}), /permanently deleted\.$/);
  assert.match(deletedText('Maya', { chat_account_removed: false }), /chat page still has a copy/);
  assert.match(deletedText('Maya', { notes_removed: false }), /study notes could not be deleted yet/);
  const both = deletedText('Maya', { chat_account_removed: false, notes_removed: false });
  assert.match(both, /chat page/);
  assert.match(both, /study notes/);
  assert.doesNotMatch(both, /permanently deleted/);
});
