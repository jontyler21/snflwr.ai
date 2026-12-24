import { test } from 'node:test';
import assert from 'node:assert/strict';
import { formatDuration, aggregateActivity, minutesPerDay } from '../core/format.js';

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
