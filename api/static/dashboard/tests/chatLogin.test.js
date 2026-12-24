import { test } from 'node:test';
import assert from 'node:assert/strict';
import { loginText, signOutText } from '../components/chatLogin.js';

test('the copied text has everything a child needs to sign in', () => {
  const text = loginText('Maya', {
    chat_url: 'https://192.168.1.50:3443',
    sign_in_name: 'maya@snflwr.local',
    password: 'tigercloudpiano',
  });
  for (const part of ['Maya', 'https://192.168.1.50:3443', 'maya@snflwr.local', 'tigercloudpiano']) {
    assert.ok(text.includes(part), part);
  }
});

test('the parent is told when an old sign-in can go on working', () => {
  assert.match(signOutText('Maya', { signed_out: true }), /signed out on every device/);
  const text = signOutText('Maya', { signed_out: false });
  assert.match(text, /can stay signed in for up to four weeks/);
  assert.doesNotMatch(text, /signed out on every device/);
});
