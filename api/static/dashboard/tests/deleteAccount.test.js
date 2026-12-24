import { test } from 'node:test';
import assert from 'node:assert/strict';
import { accountDeletedLines, whatGoes, whatStays, whoGoes } from '../components/deleteAccount.js';

const children = (...names) => names.map((name) => ({ name }));
const days = { log: 200, log_files: 20, backups: 45 };

test('every child in the account is named, also with a deactivated profile', () => {
  assert.match(whoGoes(children('Maya')), /everything about Maya\.$/);
  assert.match(whoGoes(children('Maya', 'Leo')), /everything about Maya and Leo\.$/);
  const all = [...children('Maya', 'Leo'), { name: 'Ada', is_active: false }];
  assert.match(whoGoes(all), /everything about Maya, Leo and Ada\.$/);
  assert.match(whoGoes([]), /no children/);
});

test('without children only the account itself goes', () => {
  assert.equal(whatGoes([]).length, 1);
  assert.equal(whatGoes(children('Maya')).length, 2);
});

test('what is left has the periods of this server', () => {
  const text = whatStays({ kept_days_after_deletion: days }).join(' ');
  for (const period of ['200 days', '20 days', '45 days']) assert.ok(text.includes(period), period);
  assert.doesNotMatch(text, /school/);
});

test('a school keeps the students it added itself', () => {
  const text = whatStays({ kept_days_after_deletion: days, at_a_school: true }).join(' ');
  assert.match(text, /belong to the school/);
});

test('the last page says what is not finished', () => {
  const done = accountDeletedLines({ email_sent: true }, 'ana@family.example').join(' ');
  assert.match(done, /deleted for good/);
  assert.match(done, /confirmation to ana@family\.example/);

  const left = accountDeletedLines({ chat_account_removed: false, notes_removed: false }, 'x').join(' ');
  assert.match(left, /chat page still has a copy/);
  assert.match(left, /study notes could not be deleted yet/);
  assert.match(left, /could not send/);
  assert.doesNotMatch(left, /for good/);
});
