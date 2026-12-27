import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setupCommand } from '../core/setupCommand.js';
import { consentNote } from '../components/safetySetup.js';

test('the page names the command that this installation starts with', () => {
  assert.equal(setupCommand({ setup_command: './start_snflwr.sh' }), './start_snflwr.sh');
});

test('an older server, or none, means the usual command', () => {
  assert.equal(setupCommand({}), './deploy.sh');
  assert.equal(setupCommand(null), './deploy.sh');
});

test('a consent that waits for email names that command too', () => {
  const account = { setup_command: 'START_SNFLWR.bat' };
  assert.match(consentNote({ childName: 'Tommy', emailReady: false, account }), /START_SNFLWR\.bat --setup-email/);
});
