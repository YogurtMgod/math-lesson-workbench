import { useLayoutEffect, useRef, useState } from 'react';
import './ReadingMemory.css';
import { memoryEnabled, normalizePosition, readPosition, setMemoryEnabled, writePosition } from './readingMemory.mjs';

export function useReadingMemory({ library, book, screen, position, items, ready, listRef }) {
  const [enabled, setEnabled] = useState(memoryEnabled), [persistent, setPersistent] = useState(true);
  const pending = useRef(null);
  const { chapterId, query, kind, difficulty, review, tab, page } = position;
  const viewKey = JSON.stringify([book?.id, chapterId, query, kind, difficulty, review, tab]);

  function open(nextBook) {
    const saved = enabled ? readPosition(library, nextBook) : null;
    pending.current = { bookId: nextBook.id, position: saved || normalizePosition({ tab: nextBook.item_count || nextBook.source !== 'pdf' ? 'items' : 'source' }, nextBook) };
    return saved;
  }
  function toggle(value) {
    setEnabled(value); setPersistent(setMemoryEnabled(value));
    if (!value) pending.current = null;
  }
  function cancelRestore() { pending.current = null; }

  useLayoutEffect(() => {
    if (screen !== 'workbench' || !book) return;
    let restoring = pending.current;
    if (restoring) {
      const saved = restoring.position;
      if (restoring.bookId !== book.id) return;
      // Only apply the saved viewport to its original content scope.
      if (JSON.stringify([book.id, saved.chapterId, saved.query, saved.kind, saved.difficulty, saved.review, saved.tab]) !== viewKey) {
        pending.current = null; restoring = null;
      } else {
        if (tab === 'items' && !ready) return;
      }
    }
    if (tab === 'items' && !ready) return;
    const save = () => {
      if (!enabled || restoring) return;
      const cards = [...(listRef.current?.querySelectorAll('[data-item-id]') || [])];
      const card = tab === 'items' ? cards.find(node => node.getBoundingClientRect().bottom > 8 && node.getBoundingClientRect().top < window.innerHeight) : null;
      const snapshot = { chapterId, query, kind, difficulty, review, tab, page,
        itemId: card?.dataset.itemId || '', offset: card?.getBoundingClientRect().top || 0,
        scrollY: window.scrollY, loadedCount: items.length };
      setPersistent(writePosition(library, book, snapshot));
    };
    let frame, rounds = 0, stable = 0;
    const restore = () => {
      const saved = restoring.position;
      const card = [...(listRef.current?.querySelectorAll('[data-item-id]') || [])].find(node => node.dataset.itemId === saved.itemId);
      const target = tab === 'source' ? 0 : card ? window.scrollY + card.getBoundingClientRect().top - saved.offset : saved.scrollY;
      stable = Math.abs(window.scrollY - target) < 1 ? stable + 1 : 0;
      window.scrollTo(0, target);
      // content-visibility:auto uses estimated heights until nearby cards paint.
      // Re-anchor across those layout frames before recording the new viewport.
      if (++rounds < 12 && stable < 3) frame = requestAnimationFrame(restore);
      else { pending.current = null; restoring = null; save(); }
    };
    if (restoring) restore(); else save();
    window.addEventListener('scroll', save, { passive: true });
    window.addEventListener('pagehide', save);
    return () => { cancelAnimationFrame(frame); window.removeEventListener('scroll', save); window.removeEventListener('pagehide', save); };
  }, [library, book?.id, screen, enabled, viewKey, page, ready, items, listRef]);

  return { enabled, persistent, toggle, open, pending, cancelRestore };
}
