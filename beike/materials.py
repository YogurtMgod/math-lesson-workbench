"""Material folders and original-file metadata, stored in the existing settings table."""
import json
import hashlib
import threading
import time
from pathlib import Path
from .store import db, uid

CLASSIC_FOLDER = {'id': 'classic', 'name': '经典教案'}
DEFAULT_FOLDERS = [CLASSIC_FOLDER, {'id': 'knowledge', 'name': '知识点书籍'},
                   {'id': 'exercise', 'name': '习题书籍'}]
LIBRARY_LOCK = threading.RLock()
ACTIVE_JOBS = {}
# Soft deletion leaves source files, recognition results and lesson selections intact.
LIVE_BOOK_SQL = "NOT EXISTS (SELECT 1 FROM settings t WHERE t.key='trash:' || b.id)"


def removed_source_key(path):
    return 'removed-source:' + hashlib.sha256(str(Path(path).resolve()).casefold().encode()).hexdigest()


def _state(c):
    row = c.execute("SELECT value FROM settings WHERE key='library-organization'").fetchone()
    state = json.loads(row[0]) if row else {'folders': [], 'book_folders': {}}
    if state.get('version') != 2:
        existing = {f['name']: f['id'] for f in state['folders']}
        defaults = {f['id']: existing.get(f['name'], f['id']) for f in DEFAULT_FOLDERS}
        state['folders'] = [dict(f) for f in DEFAULT_FOLDERS if f['name'] not in existing] + state['folders']
        for book in c.execute('SELECT id,kind,source FROM books'):
            state['book_folders'].setdefault(book['id'], defaults['classic'] if book['source'] == 'samples'
                                             else defaults[book['kind']] if book['kind'] in ('knowledge', 'exercise') else '')
        state['version'] = 2
    return state


def organization():
    with db() as c:
        return _state(c)


def validate_folder(folder_id):
    if not isinstance(folder_id, str) or (folder_id and folder_id not in {f['id'] for f in organization()['folders']}):
        raise ValueError('资料文件夹不存在，请刷新后重试')
    return folder_id


def save_folder(value):
    name = value.get('name', '')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 or any(ord(c) < 32 for c in name):
        raise ValueError('文件夹名称应为 1～40 个字符')
    name = name.strip()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        state = _state(c)
        if name.casefold() in {'未分类', '全部资料'} | {f['name'].casefold() for f in state['folders']}:
            raise ValueError('已有同名文件夹，请使用其他名称')
        folder = {'id': uid(), 'name': name}
        state['folders'].append(folder)
        _write(c, 'library-organization', state)
    return folder


def _write(c, key, value):
    c.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
              (key, json.dumps(value, ensure_ascii=False)))


def move_material(book_id, folder_id):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_material(c, book_id)
        state = _state(c)
        if not isinstance(folder_id, str) or (folder_id and folder_id not in {f['id'] for f in state['folders']}):
            raise ValueError('资料文件夹不存在，请刷新后重试')
        state['book_folders'][book_id] = folder_id
        _write(c, 'library-organization', state)
    return {'ok': True}


def rename_material(book_id, title):
    if not isinstance(book_id, str) or not book_id:
        raise ValueError('资料不存在')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValueError('资料名称应为 1～200 个字符，且不能包含换行或控制字符')
    title = title.strip()
    # A short transaction can coexist with recognition; identity and paths stay stable.
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_material(c, book_id)
        c.execute('UPDATE books SET title=? WHERE id=?', (title, book_id))
    return {'id': book_id, 'title': title}


def delete_folder(folder_id):
    if not folder_id:
        raise ValueError('未分类是默认文件夹，不能删除')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        state = _state(c)
        if folder_id not in {f['id'] for f in state['folders']}:
            raise ValueError('资料文件夹不存在，请刷新后重试')
        state['folders'] = [f for f in state['folders'] if f['id'] != folder_id]
        state['book_folders'] = {book: '' if folder == folder_id else folder
                                 for book, folder in state['book_folders'].items()}
        _write(c, 'library-organization', state)
    return {'ok': True}


def require_material(c, book_id):
    if not c.execute('SELECT id FROM books WHERE id=?', (book_id,)).fetchone():
        raise ValueError('资料不存在')
    if c.execute('SELECT 1 FROM settings WHERE key=?', ('trash:' + book_id,)).fetchone():
        raise ValueError('资料已在回收站，请先恢复')


def trash_material(book_id):
    with LIBRARY_LOCK, db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_material(c, book_id)
        if book_id in ACTIVE_JOBS.values() or c.execute(
                "SELECT 1 FROM jobs WHERE book_id=? AND status IN ('queued','running')", (book_id,)).fetchone():
            raise ValueError('资料仍有识别任务，请先暂停并等待当前页保存完成，再移入回收站')
        _write(c, 'trash:' + book_id, {'deleted_at': time.time()})
    return {'ok': True}


def restore_material(book_id):
    with LIBRARY_LOCK, db() as c:
        c.execute('BEGIN IMMEDIATE')
        if not c.execute('SELECT id FROM books WHERE id=?', (book_id,)).fetchone():
            raise ValueError('资料不存在')
        row = c.execute('SELECT value FROM settings WHERE key=?', ('trash:' + book_id,)).fetchone()
        if row and json.loads(row[0]).get('purging'):
            raise ValueError('资料已开始彻底删除，不能恢复；请重试彻底删除以完成清理')
        c.execute('DELETE FROM settings WHERE key=?', ('trash:' + book_id,))
    return {'ok': True}


def upload_records():
    with db() as c:
        records = [json.loads(r[0]) for r in c.execute("SELECT value FROM settings WHERE key LIKE 'upload-record:%'")]
        titles = dict(c.execute('SELECT id,title FROM books'))
        for record in records:
            if record.get('book_id') in titles:
                record['title'] = titles[record['book_id']]
        # Earlier versions kept upload metadata but had no separate history table.
        for row in c.execute("SELECT b.id,b.title,b.created,s.value FROM books b JOIN settings s ON s.key='document:' || b.id"):
            meta = json.loads(row['value'])
            if not meta.get('upload_record_id') and not meta.get('upload_record_deleted'):
                records.append({'id': row['id'], 'book_id': row['id'], 'title': row['title'],
                                'filename': row['title'] + '.' + meta.get('format', 'pdf'),
                                'created': row['created'], 'status': 'success', 'legacy': True})
    return sorted(records, key=lambda record: record['created'], reverse=True)


def record_upload(title, filename):
    identity = uid()
    with db() as c:
        _write(c, 'upload-record:' + identity, {'id': identity, 'title': title,
               'filename': Path(filename).name[:240], 'created': time.time(), 'status': 'uploading'})
    return identity


def finish_upload(identity, *, book_id=None, error=''):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT value FROM settings WHERE key=?', ('upload-record:' + identity,)).fetchone()
        record = json.loads(row[0])
        record.update(status='success' if book_id else 'failed', book_id=book_id, error=error)
        _write(c, 'upload-record:' + identity, record)


def delete_upload_record(identity):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT value FROM settings WHERE key=?', ('upload-record:' + identity,)).fetchone()
        if row:
            if json.loads(row[0])['status'] == 'uploading':
                raise ValueError('资料正在上传或转换，请完成后再删除记录')
            c.execute('DELETE FROM settings WHERE key=?', ('upload-record:' + identity,))
        else:
            row = c.execute('SELECT value FROM settings WHERE key=?', ('document:' + identity,)).fetchone()
            if not row or json.loads(row[0]).get('upload_record_id'):
                raise ValueError('上传记录不存在')
            meta = json.loads(row[0])
            meta['upload_record_deleted'] = True
            _write(c, 'document:' + identity, meta)
    return {'ok': True}


def recover_upload_records():
    """Called only at service startup, when no upload requests are in flight."""
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        for row in c.execute("SELECT key,value FROM settings WHERE key LIKE 'upload-record:%'").fetchall():
            record = json.loads(row['value'])
            if record['status'] == 'uploading':
                # An import can finish just before a restart but before history is finalized.
                book = next((r for r in c.execute("SELECT key,value FROM settings WHERE key LIKE 'document:%'")
                             if json.loads(r['value']).get('upload_record_id') == record['id']), None)
                record.update(status='success' if book else 'failed',
                              book_id=book['key'].removeprefix('document:') if book else None,
                              error='' if book else '上次导入被服务退出中断，请重新上传')
                _write(c, row['key'], record)


def item_kind(book, item):
    """Old single-kind results remain valid; mixed books require an explicit kind."""
    kind = item.get('kind', book['kind'])
    if kind not in ('knowledge', 'exercise'):
        raise ValueError('请为每条内容选择知识点或习题')
    if book['kind'] != 'mixed' and kind != book['kind']:
        raise ValueError('条目类型与书籍提取范围不一致')
    return kind
