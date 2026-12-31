import { test } from 'node:test';
import assert from 'node:assert/strict';
import { updateNoticeText, updateNoticeTitle } from '../components/updateNotice.js';
import './adminModules.js';

const { CHECK_TEXT, updateText, updateTitle } = await import('../../admin/components/updateBanner.js');

const newer = (security) => ({ version: '1.8.0', installed: '1.7.0', security });

for (const [name, title, text] of [
  ['admin page', updateTitle, updateText],
  ['parent dashboard', updateNoticeTitle, updateNoticeText],
]) {
  test(`the ${name} names both versions and asks for a backup`, () => {
    assert.match(title(newer(false)), /^snflwr\.ai 1\.8\.0 is out/);
    assert.match(text(newer(false)), /1\.7\.0/);
    assert.match(text(newer(false)), /backup/);
    assert.doesNotMatch(title(newer(false)) + text(newer(false)), /security/i);
  });

  test(`the ${name} marks a security fix`, () => {
    assert.match(title(newer(true)), /^Security update: /);
    assert.match(text(newer(true)), /security problem in 1\.7\.0/);
    assert.match(text(newer(true)), /as soon as you can/);
  });
}

test('the page says what the daily check sends, and what GitHub sees', () => {
  assert.match(CHECK_TEXT, /sends nothing about you, your school or a child/);
  assert.match(CHECK_TEXT, /GitHub sees the internet address/);
  assert.match(CHECK_TEXT, /Without the internet, nothing happens/);
});
