import { test } from 'node:test';
import assert from 'node:assert/strict';
import { deriveSafetyState, unresolvedUnchecked } from '../core/safety.js';

const unchecked = {
  incident_id: 7,
  profile_id: 'p1',
  incident_type: 'disclosure_check_unavailable',
  severity: 'minor',
  resolved: false,
};

test('messages we could not check are not counted as something the child did', () => {
  assert.deepEqual(deriveSafetyState([], [unchecked]), deriveSafetyState([], []));
  assert.equal(deriveSafetyState([], [unchecked, { severity: 'minor' }]).attentionCount, 1);
});

test('they are listed until the parent has reviewed them', () => {
  assert.deepEqual(unresolvedUnchecked([unchecked, { incident_type: 'bullying' }]), [unchecked]);
  assert.deepEqual(unresolvedUnchecked([{ ...unchecked, resolved: true }]), []);
  assert.deepEqual(unresolvedUnchecked([{ ...unchecked, resolved_at: '2026-12-24' }]), []);
});
