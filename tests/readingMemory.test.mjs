import test from 'node:test';
import assert from 'node:assert/strict';

let instance = 0;
const pdf = { id: 'book-a', source: 'pdf', pages: 200 };

async function setup(t) {
  const values = new Map();
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const storage = {
    getItem(key) { return values.get(key) ?? null; },
    setItem(key, value) { values.set(key, value); },
  };
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  });
  const fresh = () => import(`../frontend/src/readingMemory.mjs?test=${++instance}`);
  return { memory: await fresh(), fresh, storage, values };
}

test('positions persist across module reloads and remain separate by library and book', async t => {
  const { memory, fresh } = await setup(t);
  const otherBook = { ...pdf, id: 'book-b' };
  assert.equal(memory.writePosition('library-a', pdf, { page: 28, tab: 'source' }), true);
  memory.writePosition('library-a', otherBook, { page: 91, tab: 'source' });
  memory.writePosition('library-b', pdf, { page: 7, tab: 'source' });
  const reopened = await fresh();
  assert.equal(reopened.readPosition('library-a', pdf).page, 28);
  assert.equal(reopened.readPosition('library-a', otherBook).page, 91);
  assert.equal(reopened.readPosition('library-b', pdf).page, 7);
  assert.equal(reopened.readPosition('missing-library', pdf), null);
});

test('page numbers are whole, bounded and safe for changed page counts', async t => {
  const { memory } = await setup(t);
  for (const [value, expected] of [[23.8, 23], [-2, 1], [0, 1], [400, 200], [NaN, 1], [Infinity, 1], ['38', 1]]) {
    assert.equal(memory.normalizePosition({ page: value }, pdf).page, expected);
  }
  memory.writePosition('shortened-book', pdf, { page: 180 });
  assert.equal(memory.readPosition('shortened-book', { ...pdf, pages: 40 }).page, 40);
  assert.equal(memory.normalizePosition({ page: 3 }, { ...pdf, pages: 0 }).page, 1);
});

test('chapter, filters and item anchor survive while unsupported fields use safe defaults', async t => {
  const { memory } = await setup(t);
  const position = { chapterId: 'chapter-2', query: '二次函数', kind: 'exercise', difficulty: '中档',
    review: '待校对', tab: 'items', page: 20, itemId: 'exercise-84', offset: -42.5, scrollY: 12520, loadedCount: 120 };
  memory.writePosition('filtered', pdf, position);
  assert.deepEqual(memory.readPosition('filtered', pdf), position);
  const cleaned = memory.normalizePosition({ kind: 'invalid', difficulty: 'invalid', review: 'invalid',
    tab: 'source', offset: Infinity, scrollY: -10, loadedCount: -100 }, { ...pdf, source: 'samples' });
  assert.equal(cleaned.tab, 'items');
  assert.equal(cleaned.kind, '');
  assert.equal(cleaned.difficulty, '');
  assert.equal(cleaned.review, '');
  assert.equal(cleaned.offset, 0);
  assert.equal(cleaned.scrollY, 0);
  assert.equal(cleaned.loadedCount, 60);
});

test('malformed or non-object saved data does not prevent opening a book', async t => {
  const { memory, fresh, values } = await setup(t);
  memory.writePosition('damaged', pdf, { page: 25 });
  const key = [...values.keys()][0];
  for (const value of ['{broken', 'null', 'false', '42', '[]', '"text"']) {
    values.set(key, value);
    assert.equal((await fresh()).readPosition('damaged', pdf), null, value);
  }
});

test('memory defaults on, disabling persists and does not erase prior book positions', async t => {
  const { memory, fresh } = await setup(t);
  assert.equal(memory.memoryEnabled(), true);
  memory.writePosition('toggle', pdf, { page: 33 });
  assert.equal(memory.setMemoryEnabled(false), true);
  const reopened = await fresh();
  assert.equal(reopened.memoryEnabled(), false);
  assert.equal(reopened.readPosition('toggle', pdf).page, 33);
  reopened.setMemoryEnabled(true);
  assert.equal((await fresh()).memoryEnabled(), true);
});

test('blocked browser storage retains positions and switch state in the current window', async t => {
  const { memory, storage } = await setup(t);
  storage.getItem = () => { throw new Error('Storage blocked'); };
  storage.setItem = () => { throw new Error('Storage blocked'); };
  assert.equal(memory.writePosition('blocked', pdf, { page: 75 }), false);
  assert.equal(memory.readPosition('blocked', pdf).page, 75);
  assert.equal(memory.setMemoryEnabled(false), false);
  assert.equal(memory.memoryEnabled(), false);
});

test('a failed newer write wins over stale persisted data within the current window', async t => {
  const { memory, storage } = await setup(t);
  memory.writePosition('full-storage', pdf, { page: 12 });
  memory.setMemoryEnabled(true);
  storage.setItem = () => { throw new Error('Quota exceeded'); };
  assert.equal(memory.writePosition('full-storage', pdf, { page: 87 }), false);
  assert.equal(memory.readPosition('full-storage', pdf).page, 87);
  assert.equal(memory.setMemoryEnabled(false), false);
  assert.equal(memory.memoryEnabled(), false);
});

test('restoring beyond the first 60 items loads successive existing API pages', async t => {
  const { memory } = await setup(t);
  const items = Array.from({ length: 145 }, (_, i) => ({ id: `item-${i + 1}` }));
  const offsets = [];
  const api = async path => {
    const query = new URLSearchParams(path.split('?')[1]);
    assert.equal(query.get('book'), pdf.id);
    assert.equal(query.get('chapter'), 'chapter-2');
    const offset = Number(query.get('offset'));
    offsets.push(offset);
    return { items: items.slice(offset, offset + 60), total: items.length };
  };
  const result = await memory.loadReadingItems(api, 'book=book-a&chapter=chapter-2', 120, () => true);
  assert.deepEqual(offsets, [0, 60]);
  assert.equal(result.total, 145);
  assert.equal(result.items.length, 120);
  assert.equal(result.items[83].id, 'item-84');
});

test('restoring stops at the current total or an empty batch if content was removed', async t => {
  const { memory } = await setup(t);
  let calls = 0;
  const items = Array.from({ length: 37 }, (_, i) => ({ id: String(i) }));
  const result = await memory.loadReadingItems(async () => { calls++; return { items, total: 37 }; }, 'book=book-a', 180, () => true);
  assert.equal(calls, 1);
  assert.equal(result.items.length, 37);
  calls = 0;
  const empty = await memory.loadReadingItems(async () => { calls++; return { items: [], total: 180 }; }, 'book=book-a', 180, () => true);
  assert.equal(calls, 1);
  assert.equal(empty.items.length, 0);
});

test('a concurrent load-more extends an in-flight refresh instead of shrinking it', async t => {
  const { memory } = await setup(t);
  let requested = 60;
  const offsets = [];
  const result = await memory.loadReadingItems(async path => {
    const offset = Number(new URLSearchParams(path.split('?')[1]).get('offset'));
    offsets.push(offset);
    requested = 120;
    return { items: Array.from({ length: 60 }, (_, i) => ({ id: offset + i })), total: 150 };
  }, 'book=book-a', () => requested, () => true);
  assert.deepEqual(offsets, [0, 60]);
  assert.equal(result.items.length, 120);
});

test('a response arriving after navigation is discarded without loading further pages', async t => {
  const { memory } = await setup(t);
  let active = true, resolve, calls = 0;
  const pending = memory.loadReadingItems(() => {
    calls++;
    return new Promise(done => { resolve = done; });
  }, 'book=book-a', 180, () => active);
  active = false;
  resolve({ items: Array.from({ length: 60 }, (_, i) => ({ id: String(i) })), total: 180 });
  assert.equal(await pending, null);
  assert.equal(calls, 1);
});

test('a request invalidated during a later batch discards the earlier partial result', async t => {
  const { memory } = await setup(t);
  let active = true, calls = 0;
  const result = await memory.loadReadingItems(async () => {
    calls++;
    if (calls === 2) active = false;
    return { items: Array.from({ length: 60 }, (_, i) => ({ id: `${calls}-${i}` })), total: 180 };
  }, 'book=book-a', 180, () => active);
  assert.equal(result, null);
  assert.equal(calls, 2);
});
