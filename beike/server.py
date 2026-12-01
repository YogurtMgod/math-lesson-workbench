import argparse
import hashlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse
import webbrowser
from .config import BUILD, DATA, HOME, PORT, XELATEX
from .store import db, draft, initialize, one, rows, get_setting, set_setting, uid, rename_lesson, delete_lesson
from .library import discover, import_pdf, render_page, replace_chapters, chapter_family, TOC_HINTS
from .latex import compile_tex, make_document, make_diagram, validate_fragment
from .recognition import (enqueue, enqueue_imported_books, login_status, open_login, start_worker,
                          deferred_pages, pause_all, resume_all, control_job, delete_job, delete_jobs)
from .appearance import preferences, save_preferences
from .assistant import suggest_edit
from .models import public_settings, save_settings, test_connection, job_settings, provider_label
from .page_review import load_review, save_review, assist_page, preview_page, commit_page
from .materials import (organization, save_folder, move_material, rename_material, validate_folder, delete_folder,
                        trash_material, restore_material, upload_records, delete_upload_record,
                        record_upload, finish_upload, recover_upload_records, LIVE_BOOK_SQL, LIBRARY_LOCK)
from .documents import reading_pdf, FORMATS, MAX_UPLOAD_BYTES
from .material_delete import delete_material
from . import visual_review, runtime_control

TOKEN = secrets.token_urlsafe(32)
_draft_lock = threading.Lock()
UPLOAD_IDLE_TIMEOUT = 120


def lesson_filename(title, suffix):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', title or '').strip().rstrip('. ')
    name = name[:200].rstrip('. ') or '数学教案'
    if re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]', name.split('.')[0], re.I):
        name = '_' + name
    return name + suffix


def selected_items(ids, *, with_source_title=False):
    if not isinstance(ids, list) or len(ids) > 500 or len(set(ids)) != len(ids):
        raise ValueError('每份教案最多选择 500 条不同的内容')
    result = []
    query = ('SELECT i.*, b.title AS source_title FROM items i JOIN books b ON b.id=i.book_id WHERE i.id=?'
             if with_source_title else 'SELECT * FROM items WHERE id=?')
    with db() as c:
        for identity in ids:
            item = c.execute(query, (identity,)).fetchone()
            if item is None:
                raise ValueError('有选中内容已不存在，请刷新后重试')
            result.append(dict(item))
    return visual_review.decorate_items(result)


def save_draft(value, *, with_source_title=False):
    value = {'title': str(value.get('title', '我的数学教案'))[:120],
             'ids': value.get('ids', []), 'spacing': bool(value.get('spacing', True))}
    with _draft_lock:
        items = selected_items(value['ids'], with_source_title=with_source_title)
        tex = make_document(items, value['title'], value['spacing'])
        staging = DATA / 'current-writing.tex'
        staging.write_text(tex, encoding='utf-8')
        staging.replace(DATA / 'current.tex')
        set_setting('draft', value)
    return {'draft': value, 'tex': tex, 'items': items}


def delete_items(value):
    if value.get('confirmed') is not True:
        raise ValueError('删除内容不能撤回，请确认后再操作')
    identities = value.get('ids')
    if (not isinstance(identities, list) or not identities or len(identities) > 10000
            or any(not isinstance(identity, str) or not identity.strip() for identity in identities)):
        raise ValueError('请选择 1～10000 条要删除的内容')
    identities = list(dict.fromkeys(identities))
    # Serialize draft saves and library publication; validate the whole batch before writing.
    with _draft_lock, LIBRARY_LOCK, db() as c:
        c.execute('BEGIN IMMEDIATE')
        placeholders = ','.join('?' for _ in identities)
        found = c.execute('SELECT i.id FROM items i JOIN books b ON b.id=i.book_id WHERE i.id IN ('
                          + placeholders + ') AND ' + LIVE_BOOK_SQL, identities).fetchall()
        if len(found) != len(identities):
            raise ValueError('部分内容已删除或已移入回收站，请刷新后重新选择；本次未删除任何内容')
        row = c.execute("SELECT value FROM settings WHERE key='draft'").fetchone()
        current = json.loads(row['value']) if row else {'title': '我的数学教案', 'ids': [], 'spacing': True}
        removed = set(identities)
        current['ids'] = [identity for identity in current['ids'] if identity not in removed]
        items = [dict(c.execute('SELECT * FROM items WHERE id=?', (identity,)).fetchone()) for identity in current['ids']]
        tex = make_document(items, current['title'], current.get('spacing', True))
        staging = DATA / 'current-writing.tex'
        staging.write_text(tex, encoding='utf-8')
        c.execute('DELETE FROM items WHERE id IN (' + placeholders + ')', identities)
        c.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                  ('draft', json.dumps(current, ensure_ascii=False)))
        staging.replace(DATA / 'current.tex')
        # Keep processed_pages: rerunning recognition must not reimport deleted content.
    return {'ok': True, 'count': len(identities), 'draft': current, 'items': visual_review.decorate_items(items), 'tex': tex}


class Handler(BaseHTTPRequestHandler):
    server_version = 'Beike/1.0'
    timeout = UPLOAD_IDLE_TIMEOUT

    def log_message(self, *_):
        pass  # Do not log uploaded content, prompts, or authentication responses.

    def safe_request(self, mutation=False):
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        if self.headers.get('Host') not in allowed:
            raise PermissionError('只允许本机访问')
        origin = self.headers.get('Origin')
        if origin and urlparse(origin).netloc not in allowed:
            raise PermissionError('不允许跨站访问')
        if mutation and self.headers.get('X-Beike-Token') != TOKEN:
            raise PermissionError('页面已过期，请刷新后重试')

    def send_json(self, value, status=200):
        data = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, attachment=False):
        path = Path(path)
        if not path.is_file():
            self.send_json({'error': '文件不存在'}, 404)
            return
        self.send_response(200)
        suffix = path.suffix.lower()
        mime = {'.js': 'text/javascript', '.css': 'text/css', '.tex': 'text/plain; charset=utf-8', '.svg': 'image/svg+xml'}.get(suffix)
        self.send_header('Content-Type', mime or mimetypes.guess_type(str(path))[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(path.stat().st_size))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-cache')
        filename = path.name
        lesson = None
        if path.parent.parent == DATA / 'exports' and path.name in ('lesson.tex', 'lesson.pdf'):
            records = rows('SELECT title FROM lessons WHERE id=?', (path.parent.name,))
            lesson = records[0] if records else None
            if lesson:
                filename = lesson_filename(lesson['title'], suffix)
        if attachment or lesson:
            disposition = 'attachment' if attachment else 'inline'
            fallback = path.name.encode('ascii', 'ignore').decode().replace('"', '_')
            self.send_header('Content-Disposition', disposition + '; filename="' + fallback
                             + '"; filename*=UTF-8\'\'' + quote(filename, safe=''))
        self.end_headers()
        with path.open('rb') as stream:
            while chunk := stream.read(256 * 1024):
                self.wfile.write(chunk)

    def read_json(self):
        length = int(self.headers.get('Content-Length', 0))
        if length > 2 * 1024 * 1024:
            raise ValueError('请求内容过大')
        return json.loads(self.rfile.read(length) or b'{}')

    def do_GET(self):
        try:
            self.safe_request()
            self.get_route()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except PermissionError as e:
            self.send_json({'error': str(e)}, 403)
        except (ValueError, KeyError) as e:
            self.send_json({'error': str(e)}, 400)
        except Exception:
            self.send_json({'error': '读取失败，请检查本地文件是否存在'}, 500)

    def get_route(self):
        url = urlparse(self.path)
        path, query = unquote(url.path), parse_qs(url.query)
        arg = lambda k, default='': query.get(k, [default])[0]
        if path == '/api/bootstrap':
            books = rows('''SELECT b.*,(SELECT count(*) FROM items i WHERE i.book_id=b.id) AS item_count,
                         (SELECT count(*) FROM processed_pages p WHERE p.book_id=b.id) AS processed
                         FROM books b ORDER BY source='samples' DESC,stage,kind,title''')
            folders = organization()
            trash = []
            for book in books:
                toc_hint = TOC_HINTS.get(Path(book['path']).stem) or TOC_HINTS.get(book['title'])
                book.pop('path')
                book['folder_id'] = folders['book_folders'].get(book['id'], '')
                book['file_format'] = get_setting('document:' + book['id'], {}).get('format', 'tex' if book['source'] == 'samples' else 'pdf')
                book['toc_hint'] = toc_hint or (1, min(12, book['pages']), None)
                book['toc_notes'] = get_setting('toc-note:' + book['id'], '')
                deleted = get_setting('trash:' + book['id'])
                if deleted:
                    trash.append(dict(book, **deleted))
            trashed_ids = {book['id'] for book in trash}
            books = [book for book in books if book['id'] not in trashed_ids]
            self.send_json({'token': TOKEN, 'books': books, 'draft': draft(), 'codex': login_status(),
                            'library_management': True, 'job_deletion': True, 'job_batch_deletion': True, 'material_deletion': True,
                            'item_batch_deletion': True, 'visual_review_batch_available': True,
                            'max_upload_bytes': MAX_UPLOAD_BYTES,
                            'material_rename': True, 'toc_optional': True, 'toc_first_import': True, 'job_resume_all': True,
                            'lesson_management': True,
                            'trash': sorted(trash, key=lambda b: b['deleted_at'], reverse=True),
                            'uploads': upload_records(),
                            'visual_review_available': True, 'shutdown_available': runtime_control.shutdown_supported(),
                            'latex_available': bool(XELATEX), 'data_path': str(DATA),
                            'appearance': preferences(), 'model_connection': public_settings(),
                            'deferred_pages': deferred_pages(), 'folders': folders['folders'],
                            'stats': {'items': one('SELECT count(*) AS n FROM items i JOIN books b ON b.id=i.book_id WHERE ' + LIVE_BOOK_SQL)['n'],
                                      'reviewed': one("SELECT count(*) AS n FROM items i JOIN books b ON b.id=i.book_id WHERE review IN ('已校对','已有源码') AND " + LIVE_BOOK_SQL)['n']},
                            'jobs': [dict(job, provider_label=provider_label(job_settings(job['id'])), model_review=visual_review.preferences(job['id'])) for job in rows('SELECT j.*,b.title AS book_title FROM jobs j JOIN books b ON b.id=j.book_id ORDER BY j.created DESC')],
                            'lessons': rows('SELECT * FROM lessons ORDER BY created DESC LIMIT 30')})
        elif path == '/api/shutdown-status':
            self.send_json(runtime_control.shutdown_state())
        elif path == '/api/item-review':
            self.send_json(selected_items([arg('id')])[0]['model_review'])
        elif path == '/api/chapters':
            self.send_json(rows('''SELECT c.*,(SELECT count(*) FROM items i JOIN chapters ic ON ic.id=i.chapter_id
                                  WHERE ic.book_id=c.book_id AND ic.position>=c.position
                                  AND ic.position<COALESCE((SELECT MIN(n.position) FROM chapters n
                                  WHERE n.book_id=c.book_id AND n.position>c.position AND n.level<=c.level),2147483647)) AS item_count
                                  FROM chapters c WHERE book_id=? ORDER BY position''', (arg('book'),)))
        elif path == '/api/items':
            clauses, values = ["NOT EXISTS (SELECT 1 FROM settings t WHERE t.key='trash:' || items.book_id)"], []
            for key, column in [('book', 'book_id'), ('difficulty', 'difficulty'), ('kind', 'kind'), ('review', 'review')]:
                if arg(key):
                    clauses.append(column + '=?')
                    values.append(arg(key))
            if arg('chapter'):
                family = chapter_family(arg('chapter'))
                clauses.append('chapter_id IN (' + ','.join('?' for _ in family) + ')')
                values.extend(family)
            if arg('q'):
                clauses.append('(title LIKE ? OR latex LIKE ?)')
                values.extend(['%' + arg('q')[:100] + '%'] * 2)
            clause = ' AND '.join(clauses)
            total = one('SELECT count(*) AS n FROM items WHERE ' + clause, values)['n']
            if arg('selection') == '1':
                if total > 10000:
                    raise ValueError('当前结果超过 10000 条，请缩小章节或筛选范围后全选')
                self.send_json({'total': total, 'items': rows('SELECT id,title,kind,source_page FROM items WHERE '
                                + clause + ' ORDER BY source_page,created,rowid', values)})
                return
            offset = max(0, int(arg('offset', '0')))
            self.send_json({'total': total, 'items': visual_review.decorate_items(rows('SELECT * FROM items WHERE ' + clause + ' ORDER BY source_page,created,rowid LIMIT 60 OFFSET ?', values + [offset]))})
        elif path == '/api/draft':
            value = draft()
            items = selected_items(value['ids'])
            self.send_json({'draft': value, 'items': items, 'tex': make_document(items, value['title'], value['spacing'])})
        elif path == '/api/login-status':
            self.send_json(login_status(True))
        elif path == '/api/page-review':
            self.send_json(load_review(arg('book'), int(arg('page', '0'))))
        elif path.startswith('/api/diagram/'):
            item = one('SELECT * FROM items WHERE id=?', (path.split('/')[-1],))
            if not item['tikz']:
                raise ValueError('本条尚无 TikZ 插图')
            folder = compile_tex(make_diagram(item['tikz']))
            self.send_file(folder / 'page-1.png')
        elif path.startswith('/api/page/'):
            _, _, _, book_id, number = path.split('/')
            self.send_file(render_page(book_id, int(number)))
        elif path.startswith('/files/'):
            relative = path.removeprefix('/files/')
            file_path = (DATA / relative).resolve()
            if not file_path.is_relative_to(DATA.resolve()) or relative.split('/')[0] not in ('exports', 'previews'):
                raise PermissionError('不能访问此文件')
            if file_path.suffix.lower() not in ('.png', '.tex', '.pdf', '.json'):
                raise PermissionError('不允许访问此类型的文件')
            self.send_file(file_path, attachment=arg('download') == '1')
        else:
            file_path = (BUILD / path.lstrip('/')).resolve()
            if not file_path.is_relative_to(BUILD.resolve()):
                raise PermissionError('无效路径')
            self.send_file(file_path if file_path.is_file() else BUILD / 'index.html')

    def do_POST(self):
        original_stream = self.rfile
        try:
            # Drain small bodies before rejecting auth/metadata. On Windows,
            # unread request bytes can reset the socket and discard a JSON error.
            size = int(self.headers.get('Content-Length', 0))
            if 0 < size <= 64 * 1024:
                self.rfile = io.BytesIO(original_stream.read(size))
            self.safe_request(True)
            if runtime_control.STOPPING.is_set():
                raise ValueError('程序正在退出，请重新启动后操作')
            url = urlparse(self.path)
            if url.path == '/api/upload':
                self.upload(parse_qs(url.query))
                return
            self.post_route(url.path, self.read_json())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except PermissionError as e:
            self.send_json({'error': str(e)}, 403)
        except (ValueError, KeyError, TypeError) as e:
            self.send_json({'error': str(e)}, 400)
        except Exception:
            self.send_json({'error': '操作失败，已保留已有数据；请检查磁盘空间或重试'}, 500)
        finally:
            self.rfile = original_stream

    def upload(self, query):
        arg = lambda k, default='': query.get(k, [default])[0]
        size = int(self.headers.get('Content-Length', 0))
        if not 1 <= size <= MAX_UPLOAD_BYTES:
            raise ValueError('请选择不超过 2 GB 的非空 PDF 或 Word 文件')
        kind, stage = arg('kind'), arg('stage')
        if kind not in ('knowledge', 'exercise', 'mixed') or stage not in ('初中', '高中'):
            raise ValueError('上传前请选择分类和学段')
        folder_id = validate_folder(arg('folder_id'))
        suffix = Path(arg('filename', 'upload.pdf')).suffix.lower()
        if suffix not in FORMATS:
            raise ValueError('仅支持 PDF、DOCX 和 DOC 文件')
        file_path = DATA / 'uploads' / (uid() + suffix)
        remaining = size
        digest = hashlib.sha256()
        title = arg('title').strip()[:200] or '新资料'
        record_id = record_upload(title, arg('filename', 'upload.pdf'))
        try:
            with file_path.open('wb') as out:
                while remaining:
                    chunk = self.rfile.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError('上传中断，请重新上传')
                    out.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            pdf_path = reading_pdf(file_path)
            book_id = import_pdf(pdf_path, kind, stage, title)
            set_setting('document:' + book_id, {'format': suffix[1:], 'original_path': str(file_path),
                                               'upload_record_id': record_id})
            # The chosen folder may have been deleted while a large Word file converted.
            try:
                move_material(book_id, folder_id)
            except ValueError:
                move_material(book_id, '')
            finish_upload(record_id, book_id=book_id)
        except TimeoutError:
            message = '上传等待超时，请检查本地服务后重试；未完成文件未加入书库'
            finish_upload(record_id, error=message)
            raise ValueError(message) from None
        except Exception as error:
            finish_upload(record_id, error=str(error)[:300] if isinstance(error, ValueError) else '导入未完成，请检查文件后重新上传')
            raise
        job_id, recognition_error = None, ''
        try:
            job_id = enqueue(book_id, 'import')
        except Exception as error:
            # A saved upload must remain retryable without uploading another copy.
            recognition_error = str(error)[:300] if isinstance(error, ValueError) else '识别排队失败，请重试'
        self.send_json({'id': book_id, 'sha256': digest.hexdigest(),
                        'job_id': job_id, 'recognition_error': recognition_error})

    def post_route(self, path, value):
        if path == '/api/draft':
            self.send_json(save_draft(value))
        elif path == '/api/preferences':
            self.send_json(save_preferences(value))
        elif path == '/api/folders':
            self.send_json(save_folder(value))
        elif path == '/api/folders/delete':
            self.send_json(delete_folder(value['id']))
        elif path == '/api/material/folder':
            self.send_json(move_material(value['book_id'], value['folder_id']))
        elif path == '/api/material/rename':
            self.send_json(rename_material(value.get('book_id'), value.get('title')))
        elif path == '/api/material/trash':
            self.send_json(trash_material(value['book_id']))
        elif path == '/api/material/restore':
            self.send_json(restore_material(value['book_id']))
        elif path == '/api/material/delete':
            with _draft_lock:
                self.send_json(delete_material(value['book_id'], value.get('confirmed')))
        elif path == '/api/uploads/delete':
            self.send_json(delete_upload_record(value['id']))
        elif path == '/api/lessons/rename':
            self.send_json(rename_lesson(value.get('id'), value.get('title')))
        elif path == '/api/lessons/delete':
            self.send_json(delete_lesson(value.get('id'), value.get('confirmed')))
        elif path == '/api/jobs/pause-all':
            self.send_json(pause_all())
        elif path == '/api/jobs/resume-all':
            self.send_json(resume_all())
        elif path == '/api/jobs/delete':
            self.send_json(delete_jobs(value['ids']) if 'ids' in value else delete_job(value.get('id')))
        elif path == '/api/job/model-review':
            self.send_json(visual_review.save_preferences(value))
        elif path == '/api/jobs/model-review':
            self.send_json(visual_review.save_all_preferences(value))
        elif path == '/api/items/delete':
            self.send_json(delete_items(value))
        elif path == '/api/shutdown':
            result = runtime_control.prepare_shutdown(value.get('confirmed', False))
            try:
                self.send_json(result)
            finally:
                if result.get('ok'):
                    runtime_control.schedule_shutdown()
        elif path == '/api/model-settings':
            self.send_json(save_settings(value))
        elif path == '/api/model-test':
            self.send_json(test_connection(value))
        elif path == '/api/scan':
            self.send_json({'books': discover()})
        elif path == '/api/login':
            self.send_json(open_login())
        elif path == '/api/chapters':
            replace_chapters(value['book_id'], value['chapters'], '手动校正')
            self.send_json({'ok': True})
        elif path == '/api/recognize':
            if value.get('kind') == 'toc' and value.get('body_first_page'):
                book = one('SELECT * FROM books WHERE id=?', (value['book_id'],))
                body_first = int(value['body_first_page'])
                if not 1 <= body_first <= book['pages']:
                    raise ValueError('正文起始页必须在 PDF 页码范围内')
                set_setting('toc-offset:' + book['id'], body_first - 1)
            self.send_json({'id': enqueue(value['book_id'], value.get('kind', 'content'), value.get('start', 1), value.get('end'))})
        elif path == '/api/recognize-all':
            self.send_json(enqueue_imported_books())
        elif path == '/api/job':
            self.send_json(control_job(value['id'], value['action']))
        elif path == '/api/item/assist':
            self.send_json(suggest_edit(value))
        elif path == '/api/page-review/draft':
            self.send_json(save_review(value))
        elif path == '/api/page-review/assist':
            self.send_json(assist_page(value))
        elif path == '/api/page-review/preview':
            self.send_json(preview_page(value))
        elif path == '/api/page-review/commit':
            self.send_json(commit_page(value))
        elif path == '/api/item':
            item = one('SELECT * FROM items WHERE id=?', (value['id'],))
            fields = {k: value[k] for k in ('title', 'latex', 'tikz', 'difficulty', 'review', 'figure_required') if k in value}
            if 'difficulty' in fields:
                if fields['difficulty'] not in ('简单', '中档', '难'):
                    raise ValueError('无效难度')
                fields['difficulty_source'] = '手动'
            if fields.get('review', '待校对') not in ('待校对', '已校对', '待重绘', '已有源码'):
                raise ValueError('无效校对状态')
            for key in ('latex', 'tikz'):
                if key in fields:
                    validate_fragment(fields[key])
            if not str(fields.get('latex', item['latex'])).strip():
                raise ValueError('正文不能为空')
            if fields.get('review') == '已校对':
                updated = dict(item, **fields)
                make_document([updated], final=True)
            if fields:
                with db() as c:
                    c.execute('UPDATE items SET ' + ','.join(k + '=?' for k in fields) + ' WHERE id=?', list(fields.values()) + [item['id']])
            saved = save_draft(draft())
            self.send_json({'item': visual_review.decorate_items([one('SELECT * FROM items WHERE id=?', (item['id'],))])[0], 'draft': saved})
        elif path == '/api/item/create':
            book = one('SELECT * FROM books WHERE id=?', (value['book_id'],))
            chapter = one('SELECT * FROM chapters WHERE id=? AND book_id=?', (value['chapter_id'], book['id']))
            kind = value.get('kind', book['kind'])
            if kind not in ('knowledge', 'exercise'):
                raise ValueError('请选择知识点或习题')
            latex = validate_fragment(value.get('latex', ''))
            if not latex.strip():
                raise ValueError('请填写正文 LaTeX')
            item_id = uid()
            with db() as c:
                c.execute('INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (item_id, book['id'], chapter['id'], kind,
                          str(value.get('title', '手动内容'))[:200], latex, validate_fragment(value.get('tikz', '')), '中档',
                          '手动', '待校对', int(bool(value.get('figure_required'))), int(value.get('source_page', chapter['start_page'])), 'manual:' + item_id, '', time.time()))
            self.send_json({'id': item_id})
        elif path == '/api/preview':
            if value.get('item_id'):
                item = one('SELECT * FROM items WHERE id=?', (value['item_id'],))
                if 'latex' in value:
                    item.update({k: value[k] for k in ('latex', 'tikz') if k in value})
                tex = make_document([item], spacing=False)
            else:
                saved = save_draft(value)
                tex = saved['tex']
            folder = compile_tex(tex)
            meta = json.loads((folder / 'complete.json').read_text())
            prefix = '/files/' + folder.relative_to(DATA).as_posix()
            self.send_json({'pdf': prefix + '/lesson.pdf', 'pages': [prefix + f'/page-{n+1}.png' for n in range(meta['pages'])]})
        elif path == '/api/export':
            saved = save_draft(value, with_source_title=True)
            if not saved['items']:
                raise ValueError('请先选择至少一个知识点或习题')
            tex = make_document(saved['items'], value.get('title', ''), value.get('spacing', True), final=True)
            identity = uid()
            folder = DATA / 'exports' / identity
            folder.mkdir(parents=True)
            (folder / 'lesson.tex').write_text(tex, encoding='utf-8')
            (folder / 'sources.json').write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding='utf-8')
            warning, pdf = '', None
            try:
                compile_tex(tex, folder)
                pdf = '/files/exports/' + identity + '/lesson.pdf'
            except (ValueError, TimeoutError) as error:
                warning = str(error)
            with db() as c:
                c.execute('INSERT INTO lessons VALUES(?,?,?,?,?,?)', (identity, value.get('title', ''), str(folder / 'lesson.tex'), str(folder / 'lesson.pdf') if pdf else None, len(saved['items']), time.time()))
            self.send_json({'id': identity, 'tex': '/files/exports/' + identity + '/lesson.tex', 'pdf': pdf,
                            'folder': str(folder), 'warning': warning,
                            'unreviewed': sum(i['review'] not in ('已校对', '已有源码') for i in saved['items'])})
        else:
            self.send_json({'error': '接口不存在'}, 404)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    initialize()
    recover_upload_records()
    discover()
    save_draft(draft())
    httpd = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    if args.open:
        webbrowser.open(f'http://127.0.0.1:{PORT}')
    # Start the user's browser before owning our worker tree; it is not a worker.
    runtime_control.own_process_tree()
    start_worker()
    visual_review.start_worker()
    print(f'备课工作台 http://127.0.0.1:{PORT} | 数据目录 {HOME}', flush=True)
    httpd.serve_forever()


if __name__ == '__main__':
    main()
