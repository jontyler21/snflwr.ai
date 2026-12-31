import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pausedText } from '../components/pausedNotice.js';
import './adminModules.js';

const { WHAT_A_PAUSE_DOES, pauseText } = await import('../../admin/components/pauseCard.js');

test('whoever pauses reads that the checks and alerts go on', () => {
  for (const text of [WHAT_A_PAUSE_DOES, pauseText('2027-01-04T15:00:00+00:00'), pausedText({ role: 'parent' })]) {
    assert.match(text, /still checked/);
    assert.match(text, /alerts still/);
  }
  assert.match(WHAT_A_PAUSE_DOES, /help lines/);
});

test('only an administrator is sent to the button', () => {
  assert.match(pausedText({ role: 'admin' }), /admin dashboard/);
  assert.doesNotMatch(pausedText({ role: 'parent' }), /admin dashboard/);
});
