import contextlib
import json
import sqlite3
import time
import uuid
from .config import DB_PATH


def uid():
    return uuid.uuid4().hex


@contextlib.contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS books (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
          stage TEXT NOT NULL, path TEXT UNIQUE NOT NULL, pages INTEGER NOT NULL,
          source TEXT NOT NULL DEFAULT 'pdf', status TEXT NOT NULL DEFAULT '待识别',
          toc_status TEXT NOT NULL DEFAULT '待识别', created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS chapters (
          id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES books(id),
          title TEXT NOT NULL, start_page INTEGER NOT NULL, end_page INTEGER NOT NULL,
          level INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL, source TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS items (
          id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES books(id),
          chapter_id TEXT REFERENCES chapters(id), kind TEXT NOT NULL,
          title TEXT NOT NULL, latex TEXT NOT NULL, tikz TEXT NOT NULL DEFAULT '',
          difficulty TEXT NOT NULL DEFAULT '中档', difficulty_source TEXT NOT NULL DEFAULT '自动',
          review TEXT NOT NULL DEFAULT '待校对', figure_required INTEGER NOT NULL DEFAULT 0,
          source_page INTEGER NOT NULL, source_key TEXT NOT NULL,
          notes TEXT NOT NULL DEFAULT '', created REAL NOT NULL,
          UNIQUE(book_id,source_key));
        CREATE INDEX IF NOT EXISTS items_chapter ON items(chapter_id);
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, book_id TEXT NOT NULL REFERENCES books(id), kind TEXT NOT NULL,
          start_page INTEGER NOT NULL, end_page INTEGER NOT NULL, next_page INTEGER NOT NULL,
          status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS processed_pages (
          book_id TEXT NOT NULL REFERENCES books(id), page INTEGER NOT NULL,
          PRIMARY KEY(book_id,page));
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS lessons (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, tex_path TEXT NOT NULL,
          pdf_path TEXT, item_count INTEGER NOT NULL, created REAL NOT NULL);
        ''')
        c.execute("UPDATE jobs SET status='paused',message='程序已重启，请继续任务' WHERE status='running'")


def rows(sql, params=()):
    with db() as c:
        return [dict(r) for r in c.execute(sql, params)]


def one(sql, params=()):
    result = rows(sql, params)
    if not result:
        raise ValueError('未找到对应内容')
    return result[0]


def get_setting(key, default=None):
    r = rows('SELECT value FROM settings WHERE key=?', (key,))
    return json.loads(r[0]['value']) if r else default


def set_setting(key, value):
    with db() as c:
        c.execute('INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                  (key, json.dumps(value, ensure_ascii=False)))


def draft():
    return get_setting('draft', {'title': '我的数学教案', 'ids': [], 'spacing': True})


def rename_lesson(identity, title):
    if not isinstance(identity, str) or not identity:
        raise ValueError('教案记录不存在，请刷新后重试')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValueError('教案名称应为 1～200 个字符，且不能包含换行或控制字符')
    title = title.strip()
    with db() as c:
        if c.execute('UPDATE lessons SET title=? WHERE id=?', (title, identity)).rowcount != 1:
            raise ValueError('教案记录不存在，请刷新后重试')
    return {'id': identity, 'title': title}


def delete_lesson(identity, confirmed):
    if confirmed is not True:
        raise ValueError('请先确认删除教案记录')
    if not isinstance(identity, str) or not identity:
        raise ValueError('教案记录不存在，请刷新后重试')
    # History metadata is independent of the exported files and current draft.
    with db() as c:
        if c.execute('DELETE FROM lessons WHERE id=?', (identity,)).rowcount != 1:
            raise ValueError('教案记录不存在，请刷新后重试')
    return {'id': identity, 'ok': True}
