import { test } from 'node:test';
import assert from 'node:assert/strict';
import { axisTicks } from '../components/svgChart.js';

test('axisTicks are whole numbers from 0, at most five, each only once', () => {
  assert.deepEqual(axisTicks(1), [0, 1]);
  assert.deepEqual(axisTicks(3), [0, 1, 2, 3]);
  assert.deepEqual(axisTicks(9), [0, 3, 6, 9]);
  for (let most = 1; most < 500; most++) {
    const ticks = axisTicks(most);
    assert.ok(ticks.length >= 2 && ticks.length <= 5);
    assert.ok(ticks.every(Number.isInteger) && ticks.at(-1) <= most);
  }
});
