import { test } from 'node:test';
import assert from 'node:assert/strict';
import { programText } from '../components/voiceInput.js';

test('a parent reads why speaking does not work yet, and nothing once it does', () => {
  assert.equal(programText('Maya', { state: 'ready', why: null }), '');
  assert.match(programText('Maya', { state: 'missing', why: null }), /as soon as .* 650 MB, once/);
  assert.match(programText('Maya', { state: 'fetching', why: null }), /as soon as/);
  const failed = programText('Maya', { state: 'failed', why: 'There is no room.' });
  assert.match(failed, /doesn't work yet.*There is no room\. It tries again/);
});
