import { test } from 'node:test';
import assert from 'node:assert/strict';
import { policyTitle } from '../components/policyNotice.js';
import './adminModules.js';

const { reachText, toldText } = await import('../../admin/views/policy.js');

const change = { takes_effect: '2027-01-05' };

test('the title says whether the change is still ahead', () => {
  assert.equal(policyTitle(change, '2027-01-04'), 'The privacy policy changes on January 5, 2027');
  assert.equal(policyTitle(change, '2027-01-05'), 'The privacy policy changed on January 5, 2027');
});

test('the administrator reads who is told and who is not', () => {
  const home = { parents: 1, students_of_the_school: 0, email_on: true };
  assert.match(reachText(home), /^1 person .* by email\.$/);
  const school = reachText({ parents: 3, students_of_the_school: 24, email_on: false });
  assert.match(school, /3 people .* nobody gets an email\. 24 students have no parent account/);
  assert.match(school, /Tell their families yourself/);
});

test('emails are counted only where there are any', () => {
  const told = { parents: 3, emailed: 0, confirmed: 1 };
  assert.equal(toldText(told, false), '3 people told, 1 confirmed.');
  assert.equal(toldText({ ...told, emailed: 2 }, true), '3 people told, 2 emailed, 1 confirmed.');
});
