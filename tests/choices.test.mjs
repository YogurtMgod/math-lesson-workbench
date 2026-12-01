import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { splitChoices } from '../frontend/src/choices.mjs';

for (const sample of JSON.parse(readFileSync(new URL('./choice_cases.json', import.meta.url), 'utf8'))) {
  test(sample.name, () => {
    const block = splitChoices(sample.text);
    if (sample.columns === null) { assert.equal(block, null); return; }
    assert.equal(block.columns, sample.columns);
    if (sample.options) assert.deepEqual(block.options, sample.options);
    if (sample.suffix) assert.equal(block.suffix, sample.suffix);
  });
}
