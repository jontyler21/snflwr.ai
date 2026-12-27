/**
 * setupCommand.js — what the person at a home server types to change its settings.
 *
 * Home installs start in two ways, and each has its own command. The server knows which
 * one it is (SETUP_COMMAND in config.py).
 */

export function setupCommand(account) {
  return (account && account.setup_command) || './deploy.sh';
}
