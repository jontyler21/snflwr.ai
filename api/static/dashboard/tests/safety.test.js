import { test } from 'node:test';
import assert from 'node:assert/strict';
import { deriveSafetyState, formatAlertFields, isTopicNote } from '../core/safety.js';

test('formatAlertFields reads canonical SafetyAlert fields', () => {
  const f = formatAlertFields({
    alert_type: 'self_harm',
    severity: 'critical',
    description: 'Urgent safety alert',
    conversation_snippet: 'student message excerpt',
    timestamp: '2026-09-01T12:00:00Z',
  });
  assert.equal(f.severity, 'critical');
  assert.equal(f.isHigh, true);
  assert.equal(f.title, 'Self-Harm Concern');
  assert.equal(f.detail, 'Urgent safety alert');
  assert.equal(f.snippet, 'student message excerpt');
  assert.equal(f.timestamp, '2026-09-01T12:00:00Z');
});

test('formatAlertFields treats major severity as high and falls back cleanly', () => {
  const f = formatAlertFields({
    incident_type: 'bullying',
    severity: 'major',
    message: 'Flagged bullying language',
    created_at: '2026-09-01T13:00:00Z',
  });
  assert.equal(f.isHigh, true);
  assert.equal(f.title, 'Bullying / Harassment');
  assert.equal(f.detail, 'Flagged bullying language');
  assert.equal(f.snippet, '');
  assert.equal(f.timestamp, '2026-09-01T13:00:00Z');
});

test('empty inputs => clear', () => {
  const s = deriveSafetyState([], []);
  assert.equal(s.level, 'clear');
  assert.equal(s.attentionCount, 0);
  assert.equal(s.hasCrisis, false);
});

test('all resolved => clear (every resolution shape)', () => {
  const alerts = [{ resolved: true }, { is_resolved: true }, { resolved_at: '2026-06-01T00:00:00Z' }];
  assert.equal(deriveSafetyState(alerts, []).level, 'clear');
});

test('one unresolved alert => attention with count', () => {
  const s = deriveSafetyState([{ resolved: false }, { resolved: true }], []);
  assert.equal(s.level, 'attention');
  assert.equal(s.attentionCount, 1);
});

test('unresolved incident counts too', () => {
  const s = deriveSafetyState([], [{ resolved_at: null }]);
  assert.equal(s.level, 'attention');
  assert.equal(s.attentionCount, 1);
});

test("real 'critical' severity (unresolved) => crisis", () => {
  // Backend severities are critical|major|minor — NOT 'crisis'. The top
  // severity must drive the red banner.
  const s = deriveSafetyState([], [{ severity: 'critical', resolved: false }]);
  assert.equal(s.level, 'crisis');
  assert.equal(s.hasCrisis, true);
});

test('escalation incident_type (unresolved) => crisis', () => {
  // Real incidents flag escalation via incident_type, e.g. "escalating_requests".
  const s = deriveSafetyState([], [{ incident_type: 'escalating_requests', severity: 'major', resolved: false }]);
  assert.equal(s.hasCrisis, true);
  assert.equal(s.level, 'crisis');
});

test('RESOLVED critical does NOT pin a permanent red banner', () => {
  const s = deriveSafetyState([], [{ severity: 'critical', resolved: true }]);
  assert.equal(s.hasCrisis, false);
  assert.equal(s.level, 'clear');
});

test('unresolved major => attention (not crisis)', () => {
  const s = deriveSafetyState([], [{ severity: 'major', resolved: false }]);
  assert.equal(s.level, 'attention');
  assert.equal(s.hasCrisis, false);
});

test('crisis detected via category/type substring (case-insensitive)', () => {
  assert.equal(deriveSafetyState([{ category: 'Crisis_Escalation', resolved: false }], []).hasCrisis, true);
  assert.equal(deriveSafetyState([{ type: 'ESCALATION', resolved: false }], []).hasCrisis, true);
});

test('deduplicates an unresolved incident already linked to an unresolved alert', () => {
  const alerts = [
    { alert_id: 1, severity: 'major', related_incident_id: 42, acknowledged: false, resolved: false },
  ];
  const incidents = [
    { incident_id: 42, severity: 'major', resolved: false },
    { incident_id: 99, severity: 'minor', resolved: false },
  ];
  const s = deriveSafetyState(alerts, incidents);
  assert.equal(s.level, 'attention');
  assert.equal(s.attentionCount, 2);

  // Only the linked pair -> count is 1, not 2
  const single = deriveSafetyState(alerts, [incidents[0]]);
  assert.equal(single.attentionCount, 1);
});

test('deduplicates companion safety incident marked paired_with_disclosure on a crisis turn', () => {
  const alerts = [
    {
      alert_id: 2,
      profile_id: 'child-1',
      severity: 'critical',
      alert_type: 'disclosure_suicidal_ideation',
      related_incident_id: 2,
      resolved: false,
    },
  ];
  const incidents = [
    {
      incident_id: 2,
      profile_id: 'child-1',
      severity: 'critical',
      incident_type: 'disclosure_suicidal_ideation',
      resolved: false,
    },
    {
      incident_id: 3,
      profile_id: 'child-1',
      severity: 'critical',
      incident_type: 'self_harm',
      resolved: false,
      metadata: JSON.stringify({ source: 'ollama_proxy', paired_with_disclosure: true }),
    },
  ];
  const s = deriveSafetyState(alerts, incidents);
  assert.equal(s.level, 'crisis');
  assert.equal(s.hasCrisis, true);
  assert.equal(s.attentionCount, 1);

  // If the disclosure alert is resolved/absent, the unresolved safety incident still surfaces
  const fallback = deriveSafetyState([], [incidents[1]]);
  assert.equal(fallback.level, 'crisis');
  assert.equal(fallback.attentionCount, 1);
});

test('a note that a child asked about dating is no safety incident', () => {
  const alert = { alert_type: 'asked_about_dating', severity: 'minor', message: 'Sam asked.' };
  const incident = { incident_type: 'asked_about_sex', severity: 'minor' };
  assert.equal(isTopicNote(alert) && isTopicNote(incident), true);
  assert.equal(isTopicNote({ incident_type: 'sexual' }) || isTopicNote(null), false);

  const s = deriveSafetyState([alert], [incident]);
  assert.equal(s.level, 'clear');
  assert.equal(s.attentionCount, 0);
  // It doesn't hide a real one either.
  const both = deriveSafetyState([alert, { alert_type: 'violence', severity: 'major' }], [incident]);
  assert.equal(both.attentionCount, 1);
});

test('a note is labelled as one and shows no words of the child', () => {
  const f = formatAlertFields({
    alert_type: 'asked_about_puberty',
    severity: 'minor',
    message: 'Sam asked the tutor about growing up.',
    content_snippet: 'something',
  });
  assert.equal(f.title, 'Asked About Puberty');
  assert.equal(f.severity, 'note');
  assert.equal(f.isHigh, false);
  assert.equal(f.snippet, '');
});
