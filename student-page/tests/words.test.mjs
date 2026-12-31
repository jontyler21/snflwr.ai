// Answers become a page only through words.js, so this tries it in a real browser.
// Run with Playwright's Chromium: node --test 'tests/*.mjs'

import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { after, before, test } from 'node:test';

const { chromium } = createRequire(import.meta.url)('playwright');
const PAGE = new URL('../page/', import.meta.url);
const ORIGIN = 'http://student-page.test/';

let browser;
let page;
const strange = [];

before(async () => {
  browser = await chromium.launch();
  page = await browser.newPage();
  page.on('dialog', (dialog) => {
    strange.push(`dialog ${dialog.message()}`);
    dialog.dismiss();
  });
  await page.route('**/*', async (route) => {
    const url = route.request().url();
    if (url === ORIGIN) return route.fulfill({ contentType: 'text/html', body: '<main></main>' });
    const file = url.startsWith(`${ORIGIN}page/`) && url.slice(`${ORIGIN}page/`.length);
    if (!file) {
      strange.push(url);
      return route.abort();
    }
    return route.fulfill({
      contentType: 'text/javascript',
      body: await readFile(new URL(file, PAGE), 'utf8'),
    });
  });
  await page.goto(ORIGIN);
});
after(() => browser.close());

/** The HTML that an answer becomes. */
const shown = (text) =>
  page.evaluate(async (answer) => {
    const { inParts } = await import('/page/words.js');
    const main = document.querySelector('main');
    main.replaceChildren(inParts(answer));
    return main.innerHTML;
  }, text);
const call = (name, text) =>
  page.evaluate(async ([fn, words]) => (await import('/page/words.js'))[fn](words), [name, text]);

test('nothing in an answer runs or loads', async () => {
  const hostile = [
    '<script>alert(1)</script>',
    '<img src="https://evil.example/a.png" onerror="alert(1)">',
    '![picture](https://evil.example/a.png)',
    '[click](javascript:alert(1))',
    '[click](https://evil.example/)',
    'https://evil.example/ and https://988lifeline.org.evil.example/',
    'https://988lifeline.org@evil.example/',
    '# <iframe src=https://evil.example>',
  ];
  await shown(hostile.join('\n\n'));
  await page.waitForTimeout(200);
  assert.deepEqual(strange, []);
  const made = await page.evaluate(() =>
    [...document.querySelectorAll('main *')].map((node) => [node.localName, node.attributes.length]),
  );
  const allowed = new Set(['p', 'h3', 'br', 'strong', 'em']);
  for (const [name, attributes] of made) {
    assert.ok(allowed.has(name), name);
    assert.equal(attributes, 0, name);
  }
});

test('an answer that is cut anywhere can be shown', async () => {
  const answer = 'A **bold** and *soft* `x < 1`:\n\n1. one\n2. two\n\n- a\n- b\n\n```\ncode\n```\n[a](b';
  for (let end = 0; end <= answer.length; end += 1) await shown(answer.slice(0, end));
});

test('the parts of an answer', async () => {
  assert.equal(await shown('One\ntwo'), '<p>One<br>two</p>');
  assert.equal(await shown('**4** and 2 * 3 * 4'), '<p><strong>4</strong> and 2 * 3 * 4</p>');
  assert.equal(await shown('- a\n- b'), '<ul><li>a</li><li>b</li></ul>');
  assert.equal(await shown('3. c'), '<ol start="3"><li>c</li></ol>');
  assert.equal(
    await shown('```\n<b>x</b>\n```'),
    '<pre tabindex="0"><code>&lt;b&gt;x&lt;/b&gt;</code></pre>',
  );
  assert.equal(
    await shown('See https://988lifeline.org/chat.'),
    '<p>See <a href="https://988lifeline.org/chat" target="_blank" rel="noopener noreferrer">' +
      'https://988lifeline.org/chat</a>.</p>',
  );
});

test('help lines are found, and other numbers are not', async () => {
  const names = async (text) => (await call('helpLinesIn', text)).map((line) => line.name);
  assert.deepEqual(await names('If you are in danger right now, call 911.'), ['Call 911']);
  assert.ok((await names('Call or text 988 any time.')).includes('Call 988'));
  assert.ok((await names('Call 1-800-422-4453 (Childhelp)')).includes('Call Childhelp'));
  assert.deepEqual(await names('500 + 411 = 911. The sum is 988, or 1988 apples.'), []);

  // Each time that a fixed reply of snflwr.ai names 911 or 988, it is found.
  for (const file of ['safety/disclosure_response.py', 'core/proxy_messages.py']) {
    const source = await readFile(new URL(`../../${file}`, import.meta.url), 'utf8');
    const written = [...source.matchAll(/^ +f?"(.*)"/gm)].map((line) => line[1]).join('');
    for (const found of written.matchAll(/(?<!\d-)\b(911|988)\b/g)) {
      const around = written.slice(Math.max(0, found.index - 90), found.index + 20);
      assert.ok((await names(around)).some((name) => name.endsWith(found[1])), around);
    }
  }
});
