const PREFIX = 'beike:reading:v1:';
const fallback = new Map();
const unsaved = new Set();

function read(key) {
  if (unsaved.has(key)) return fallback.get(key);
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback.get(key); }
  catch { return fallback.get(key); }
}
function write(key, value) {
  fallback.set(key, value);
  try { localStorage.setItem(key, JSON.stringify(value)); unsaved.delete(key); return true; }
  catch { unsaved.add(key); return false; }
}
const integer = (value, initial = 0) => Number.isFinite(value) ? Math.max(0, Math.trunc(value)) : initial;
const text = value => typeof value === 'string' ? value.slice(0, 500) : '';

export function normalizePosition(value, book) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  return {
    chapterId: text(value.chapterId), query: text(value.query),
    kind: ['knowledge', 'exercise'].includes(value.kind) ? value.kind : '',
    difficulty: ['简单', '中档', '难'].includes(value.difficulty) ? value.difficulty : '',
    review: ['待校对', '已校对', '待重绘', '已有源码'].includes(value.review) ? value.review : '',
    tab: book.source === 'pdf' && value.tab === 'source' ? 'source' : 'items',
    page: Math.max(1, Math.min(Math.max(1, book.pages || 1), integer(value.page, 1))),
    itemId: text(value.itemId), offset: Number.isFinite(value.offset) ? value.offset : 0,
    scrollY: integer(value.scrollY), loadedCount: Math.max(60, integer(value.loadedCount, 60)),
  };
}
export const memoryEnabled = () => read(PREFIX + 'enabled') !== false;
export const setMemoryEnabled = enabled => write(PREFIX + 'enabled', enabled);
export const readPosition = (library, book) => normalizePosition(read(PREFIX + JSON.stringify([library, book.id])), book);
export const writePosition = (library, book, value) => write(PREFIX + JSON.stringify([library, book.id]), normalizePosition(value, book));

// The running backend returns at most 60 items per request. Restore older
// positions with its existing offset API, and stop when a request is obsolete.
export async function loadReadingItems(api, scope, count, active) {
  let result = { items: [], total: 0 };
  do {
    const data = await api('items?' + scope + '&offset=' + result.items.length);
    if (!active()) return null;
    result = { total: data.total, items: [...result.items, ...data.items] };
    if (!data.items.length) break;
  } while (result.items.length < Math.min(typeof count === 'function' ? count() : count, result.total));
  return result;
}
