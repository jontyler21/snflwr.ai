import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import { saveFile } from '../components/saveFile.js';

test('a file stays available until an iPhone has asked and saved it', () => {
  mock.timers.enable({ apis: ['setTimeout'] });
  const events = [];
  const link = { click: () => events.push('click'), remove: () => events.push('link removed') };
  globalThis.document = {
    createElement: () => link,
    body: { appendChild: () => events.push('link added') },
  };
  mock.method(URL, 'createObjectURL', () => 'blob:child-data');
  mock.method(URL, 'revokeObjectURL', (url) => events.push('freed ' + url));
  try {
    saveFile(new Blob(['{}']), 'child_data.json');
    assert.equal(link.href, 'blob:child-data');
    assert.equal(link.download, 'child_data.json');
    // Safari asks "Do you want to download?" and reads the file only after the answer.
    mock.timers.tick(30_000);
    assert.deepEqual(events, ['link added', 'click', 'link removed']);
    mock.timers.tick(30_000);
    assert.equal(events.at(-1), 'freed blob:child-data');
  } finally {
    mock.timers.reset();
    mock.restoreAll();
    delete globalThis.document;
  }
});
