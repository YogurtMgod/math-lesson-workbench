import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { formatBlanks } from '../frontend/src/blanks.mjs';

const cases = JSON.parse(readFileSync(new URL('./blank_cases.json', import.meta.url), 'utf8'));
for (const [n, item] of cases.entries()) test('blank normalization and idempotence ' + (n + 1), () => {
  assert.equal(formatBlanks(item.text), item.expected);
  assert.equal(formatBlanks(item.expected), item.expected);
});
