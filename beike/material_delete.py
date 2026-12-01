"""Confirmed removal of trashed materials and their owned files."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import sqlite3

from .config import DATA
from .store import db, rows, get_setting, set_setting
from .materials import LIBRARY_LOCK, ACTIVE_JOBS, _state, _write, removed_source_key
from .visual_review import history_deletion_guard
from .latex import make_document


def _owned_path(path, root):
    """Validate the absolute target and every descendant before recursive removal."""
    path, root = Path(path).absolute(), Path(root).absolute()
    if (root.is_symlink() or (hasattr(root, 'is_junction') and root.is_junction())
            or not root.resolve().is_relative_to(DATA.resolve())):
        raise ValueError('资料文件位置异常，已停止彻底删除')
    root = root.resolve()
    if path.resolve() == root or not path.resolve().is_relative_to(root):
        raise ValueError('资料文件位置异常，已停止彻底删除')
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction()):
            raise ValueError('资料文件包含链接，已停止彻底删除')
    if path.is_dir():
        for parent, directories, files in os.walk(path, followlinks=False):
            for name in directories + files:
                child = Path(parent) / name
                if (child.is_symlink() or (hasattr(child, 'is_junction') and child.is_junction())
                        or not child.resolve().is_relative_to(root)):
                    raise ValueError('资料文件包含越界路径或链接，已停止彻底删除')
    return path


def delete_material(book_id, confirmed=False):
    if confirmed is not True:
        raise ValueError('彻底删除不能撤回，请确认后再操作')
    with LIBRARY_LOCK, ExitStack() as guards:
        books = rows('SELECT * FROM books WHERE id=?', (book_id,))
        if not books:
            raise ValueError('资料不存在或已彻底删除，请刷新后重试')
        book = books[0]
        trash = get_setting('trash:' + book_id)
        if not trash:
            raise ValueError('请先将资料移入回收站')
        jobs = rows('SELECT id,status FROM jobs WHERE book_id=?', (book_id,))
        if book_id in ACTIVE_JOBS.values() or any(j['status'] not in ('paused', 'done') for j in jobs):
            raise ValueError('请先暂停识别并等待当前页保存完成，再彻底删除')
        job_ids = {j['id'] for j in jobs}
        # Deleted task records can still own result files and model snapshots.
        for row in rows("SELECT key,value FROM settings WHERE key LIKE 'deleted-job:%'"):
            if json.loads(row['value']).get('book_id') == book_id:
                job_ids.add(row['key'].removeprefix('deleted-job:'))
        for identity in sorted(job_ids):
            guards.enter_context(history_deletion_guard(identity))

        targets = set()
        uploads = (DATA / 'uploads').resolve()
        metadata = get_setting('document:' + book_id, {})
        if metadata.get('original_path'):
            targets.add(_owned_path(metadata['original_path'], uploads))
        if Path(book['path']).resolve().is_relative_to(uploads):
            targets.add(_owned_path(book['path'], uploads))
        for identity in job_ids:
            targets.add(_owned_path(DATA / 'jobs' / identity, DATA / 'jobs'))
        for preview in (DATA / 'previews').glob(book_id + '-*.png'):
            targets.add(_owned_path(preview, DATA / 'previews'))
        for other in rows('SELECT id,path FROM books WHERE id<>?', (book_id,)):
            original = get_setting('document:' + other['id'], {}).get('original_path')
            if any(Path(p).resolve() in {t.resolve() for t in targets} for p in (other['path'], original) if p):
                raise ValueError('文件仍被其他资料使用，已停止彻底删除')

        item_ids = {r['id'] for r in rows('SELECT id FROM items WHERE book_id=?', (book_id,))}
        draft = get_setting('draft', {'title': '我的数学教案', 'ids': [], 'spacing': True})
        draft['ids'] = [identity for identity in draft['ids'] if identity not in item_ids]
        with db() as c:
            items = [dict(c.execute('SELECT * FROM items WHERE id=?', (identity,)).fetchone())
                     for identity in draft['ids']]
        tex = make_document(items, draft['title'], draft.get('spacing', True))
        # A failed physical cleanup stays in the trash for retry, never offers false recovery.
        set_setting('trash:' + book_id, dict(trash, purging=True))
        try:
            for target in sorted(targets):
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                state = _state(c)
                state['book_folders'].pop(book_id, None)
                _write(c, 'library-organization', state)
                exact_keys = {'trash:' + book_id, 'document:' + book_id, 'toc-note:' + book_id}
                exact_keys.update(prefix + identity for identity in job_ids
                                  for prefix in ('job-model:', 'job-visual-review:', 'visual-review-error:', 'deleted-job:'))
                prefixes = tuple(prefix + book_id + ':' for prefix in ('deferred-page:', 'page-review:', 'visual-review:', 'toc-scan:'))
                for row in c.execute('SELECT key FROM settings').fetchall():
                    key = row['key']
                    if key in exact_keys or key.startswith(prefixes):
                        c.execute('DELETE FROM settings WHERE key=?', (key,))
                c.execute("DELETE FROM settings WHERE key LIKE 'upload-record:%' AND json_extract(value, '$.book_id')=?", (book_id,))
                for table in ('items', 'chapters', 'processed_pages', 'jobs'):
                    c.execute('DELETE FROM ' + table + ' WHERE book_id=?', (book_id,))
                c.execute('DELETE FROM books WHERE id=?', (book_id,))
                _write(c, 'draft', draft)
                # Do not recreate a bundled source during startup/discovery.
                _write(c, removed_source_key(book['path']), True)
                staging = DATA / 'current-writing.tex'
                staging.write_text(tex, encoding='utf-8')
                staging.replace(DATA / 'current.tex')
        except (OSError, sqlite3.Error) as error:
            raise ValueError('彻底删除尚未完成，部分文件可能已清理；请关闭占用文件的程序后重试彻底删除，不能恢复此资料') from error
    return {'ok': True}
