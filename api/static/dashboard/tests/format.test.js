import { test } from 'node:test';
import assert from 'node:assert/strict';
import { formatDuration, aggregateActivity, minutesPerDay, boldParts, opensHere } from '../core/format.js';

test('formatDuration', () => {
  assert.equal(formatDuration(0), '0m');
  assert.equal(formatDuration(90), '1h 30m');
  assert.equal(formatDuration(60), '1h 0m');
});
test('aggregateActivity sums fields', () => {
  const got = aggregateActivity([
    { questions_asked: 3, duration_minutes: 10 },
    { questions_asked: 2, duration_minutes: 5 },
  ]);
  assert.deepEqual(got, { totalSessions: 2, totalQuestions: 5, totalMinutes: 15 });
});

test('minutesPerDay gives one bar per day of the parent, not one per session or UTC day', () => {
  const zone = process.env.TZ;
  process.env.TZ = 'America/Chicago';
  try {
    // 5 PM, and 8 PM on the same evening, which is already the 24th in UTC.
    const evening = [
      { started_at: '2026-12-24T02:00:00+00:00', duration_minutes: 12 },
      { started_at: '2026-12-23T23:00:00+00:00', duration_minutes: 20 },
    ];
    const before = { started_at: '2026-12-22T18:00:00+00:00', duration_minutes: 5 };
    assert.deepEqual(minutesPerDay([...evening, before]), [
      { label: '12/22', minutes: 5 },
      { label: '12/23', minutes: 32 },
    ]);
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});
test('minutesPerDay sorts across a year and skips what it cannot place', () => {
  const sessions = [
    { started_at: '2026-12-01T12:00:00Z', duration_minutes: 1 },
    { started_at: '2027-01-02T12:00:00Z', duration_minutes: 3 },
    { started_at: '2026-12-31T12:00:00Z', duration_minutes: null },
    { started_at: null, duration_minutes: 9 },
    { started_at: 'not a date', duration_minutes: 9 },
  ];
  assert.deepEqual(minutesPerDay(sessions), [
    { label: '12/1', minutes: 1 },
    { label: '12/31', minutes: 0 },
    { label: '1/2', minutes: 3 },
  ]);
  assert.deepEqual(minutesPerDay([]), []);
});

test('boldParts splits what the tutor wrote in bold from the rest', () => {
  assert.deepEqual(boldParts('Add **5** and **3**'), [
    { text: 'Add ', bold: false },
    { text: '5', bold: true },
    { text: ' and ', bold: false },
    { text: '3', bold: true },
  ]);
  assert.deepEqual(boldParts('2 ** 3 = 8'), [{ text: '2 ** 3 = 8', bold: false }]);
  assert.deepEqual(boldParts('**open\nend**'), [{ text: '**open\nend**', bold: false }]);
  assert.deepEqual(boldParts(''), []);
});

test('opensHere: an address of the server itself is no use on a phone', () => {
  assert.equal(opensHere('http://localhost:8090/', 'localhost'), true);
  assert.equal(opensHere('http://127.0.0.1:8090/', '192.168.1.50'), false);
  assert.equal(opensHere('https://notes.example.org/', '192.168.1.50'), true);
});
