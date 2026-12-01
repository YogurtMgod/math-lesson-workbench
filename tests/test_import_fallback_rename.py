"""No-TOC continuation and in-flight rename regression tests on an isolated library."""
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
import pymupdf
from beike.config import DATA
from beike.store import initialize, db, one, rows, uid, set_setting, get_setting
from beike.library import import_pdf, replace_chapters
from beike.materials import rename_material, trash_material, record_upload, finish_upload, upload_records
from beike.recognition import enqueue, process_job, control_job, save_content, enqueue_imported_books
from tests.test_materials import MaterialApiTests


class ImportFallbackRenameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.source = DATA / ('无目录教案-' + uid() + '.pdf')
        with pymupdf.open() as document:
            for _ in range(3):
                document.new_page()
            document.save(cls.source)

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
        self.book_id = import_pdf(self.source, 'mixed', '初中')
        self.book = one('SELECT * FROM books')
        self.result = {'complete': True, 'notes': '', 'items': [dict(
            kind='exercise', title='计算', latex='计算 $1+1$。', page=1, source_number='1',
            tikz='', difficulty='简单', figure_required=False, notes='')]}

    def run_toc(self, result=None):
        identity = enqueue(self.book_id, 'toc', 1, 3)
        with patch('beike.recognition.render_page', return_value=self.source), patch(
                'beike.recognition.call_model', return_value=result or {
                    'chapters': [], 'page_numbers_confirmed': False, 'notes': '只有正文，没有目录'}):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        return identity

    def test_empty_toc_continues_full_content_with_original_model(self):
        identity = enqueue(self.book_id, 'toc', 1, 3)
        original_model = {'provider': 'codex', 'model': 'original-model'}
        set_setting('job-model:' + identity, original_model)
        self.assertEqual(self.run_toc(), identity)
        job = one("SELECT * FROM jobs WHERE kind='content'")
        self.assertEqual((job['status'], job['start_page'], job['end_page']), ('queued', 1, 3))
        self.assertEqual(get_setting('job-model:' + job['id']), original_model)
        self.assertEqual(one('SELECT status FROM jobs WHERE id=?', (identity,))['status'], 'done')
        self.assertEqual(one('SELECT * FROM chapters')['title'], '全部内容')
        self.assertEqual(one('SELECT * FROM books')['status'], '待识别')
        self.assertFalse(rows('SELECT * FROM processed_pages'))
        with patch('beike.recognition.render_page', return_value=self.source), patch(
                'beike.recognition.call_model', return_value=self.result):
            process_job(job, one_batch=True)
        self.assertEqual(one('SELECT * FROM processed_pages')['page'], 1)
        self.assertEqual(one('SELECT * FROM items')['chapter_id'], one('SELECT * FROM chapters')['id'])

    def test_existing_full_content_jobs_and_models_are_unchanged(self):
        for status in ('queued', 'running', 'paused', 'done'):
            with self.subTest(status=status):
                self.setUp()
                identity = enqueue(self.book_id)
                with db() as c:
                    c.execute('UPDATE jobs SET status=?,next_page=2 WHERE id=?', (status, identity))
                before = one('SELECT * FROM jobs WHERE id=?', (identity,))
                model = get_setting('job-model:' + identity)
                self.run_toc()
                self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,)), before)
                self.assertEqual(len(rows("SELECT * FROM jobs WHERE kind='content'")), 1)
                self.assertEqual(get_setting('job-model:' + identity), model)

    def test_manual_toc_and_items_survive_empty_rescan(self):
        save_content(self.book, self.result, 1, 1)
        replace_chapters(self.book_id, [{'title': '自定专题', 'start_page': 1}], '手动校正')
        before = rows('SELECT * FROM chapters'), rows('SELECT * FROM items')
        self.run_toc()
        self.assertEqual(before, (rows('SELECT * FROM chapters'), rows('SELECT * FROM items')))

    def test_unlocated_toc_continues_content_without_guessing_pages(self):
        result = {'chapters': [{'title': '第一章', 'start_page': 1, 'level': 1}],
                  'page_numbers_confirmed': False, 'notes': '无法确认页码'}
        identity = enqueue(self.book_id, 'toc', 1, 3)
        scan = {'pages': [dict(page=p, page_kind='body', starts=[]) for p in range(1, 4)], 'notes': ''}
        with patch('beike.recognition.render_page', return_value=self.source), patch(
                'beike.recognition.call_model', side_effect=[result, scan]):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual(one('SELECT * FROM chapters')['source'], '目录待定位 · 按页导入')
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,))['status'], 'done')
        self.assertEqual(one("SELECT * FROM jobs WHERE kind='content'")['status'], 'queued')

    def test_confirmed_toc_still_imports_normally(self):
        self.run_toc({'chapters': [{'title': '第一章', 'start_page': 1, 'level': 1}],
                      'page_numbers_confirmed': True, 'notes': ''})
        self.assertEqual(one('SELECT * FROM chapters')['title'], '第一章')
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))

    def test_provider_error_does_not_pretend_there_is_no_toc(self):
        identity = enqueue(self.book_id, 'toc', 1, 3)
        before = rows('SELECT * FROM chapters')
        with patch('beike.recognition.render_page', return_value=self.source), patch(
                'beike.recognition.call_model', side_effect=ValueError('模型暂时不可用')):
            with self.assertRaisesRegex(ValueError, '模型暂时不可用'):
                process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))

    def test_bulk_run_does_not_retry_empty_toc(self):
        set_setting('document:' + self.book_id, {'format': 'pdf'})
        self.run_toc()
        enqueue_imported_books()
        self.assertEqual(len(rows("SELECT * FROM jobs WHERE kind='toc'")), 1)
        self.assertEqual(len(rows("SELECT * FROM jobs WHERE kind='content'")), 1)

    def test_user_pause_during_toc_does_not_start_new_content(self):
        identity = enqueue(self.book_id, 'toc', 1, 3)
        def response(*args, **kwargs):
            control_job(identity, 'pause')
            return {'chapters': [], 'page_numbers_confirmed': False, 'notes': '没有目录'}
        with patch('beike.recognition.render_page', return_value=self.source), patch(
                'beike.recognition.call_model', side_effect=response):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))

    def test_rename_preserves_identity_files_selection_and_recognition(self):
        save_content(self.book, self.result, 1, 1)
        set_setting('draft', {'ids': [one('SELECT id FROM items')['id']]})
        enqueue(self.book_id)
        tables = ('chapters', 'items', 'processed_pages', 'jobs', 'settings', 'lessons')
        before = [rows('SELECT * FROM ' + table) for table in tables]
        book_before = one('SELECT * FROM books')
        source_bytes = self.source.read_bytes()
        result = rename_material(self.book_id, '  二次函数教案  ')
        self.assertEqual(result['title'], '二次函数教案')
        self.assertEqual(one('SELECT * FROM books'), dict(book_before, title='二次函数教案'))
        self.assertEqual(before, [rows('SELECT * FROM ' + table) for table in tables])
        self.assertEqual(self.source.read_bytes(), source_bytes)
        self.assertEqual(import_pdf(self.source, 'mixed', '初中'), self.book_id)
        self.assertEqual(one('SELECT title FROM books')['title'], '二次函数教案')

    def test_rename_while_model_request_is_inflight(self):
        identity = enqueue(self.book_id)
        started, finish = threading.Event(), threading.Event()
        errors = []
        def response(*args, **kwargs):
            started.set()
            if not finish.wait(10):
                raise RuntimeError('Test release timed out')
            return self.result
        def run():
            try:
                process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
            except Exception as error:
                errors.append(error)
        with patch('beike.recognition.render_page', return_value=self.source), patch(
                'beike.recognition.call_model', side_effect=response):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(started.wait(5))
                before = one('SELECT * FROM jobs WHERE id=?', (identity,))
                rename_material(self.book_id, '识别期间的新名称')
                self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,)), before)
            finally:
                finish.set()
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        self.assertEqual(one('SELECT * FROM jobs')['next_page'], 2)
        self.assertEqual(one('SELECT * FROM books')['title'], '识别期间的新名称')
        self.assertEqual(len(rows('SELECT * FROM items')), 1)

    def test_invalid_names_and_trashed_material_are_rejected(self):
        for name in ('', '  ', None, 3, {}, 'a' * 201, 'a\nb', 'a\x00b', 'a\x7fb'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                rename_material(self.book_id, name)
        self.assertEqual(one('SELECT * FROM books'), self.book)
        with self.assertRaises(ValueError):
            rename_material('missing', '资料')
        trash_material(self.book_id)
        with self.assertRaisesRegex(ValueError, '回收站'):
            rename_material(self.book_id, '资料')

    def test_upload_history_shows_new_title_and_keeps_original_filename(self):
        identity = record_upload('旧名称', '原文件.pdf')
        finish_upload(identity, book_id=self.book_id)
        rename_material(self.book_id, '新名称')
        record = upload_records()[0]
        self.assertEqual((record['title'], record['filename']), ('新名称', '原文件.pdf'))


class RenameApiTests(MaterialApiTests):
    def test_rename_is_authorized_and_visible_in_bootstrap(self):
        identity = enqueue(self.book_id)
        value = {'book_id': self.book_id, 'title': '新教案名称'}
        self.assertEqual(self.request('material/rename', value, authorized=False)[0], 403)
        for invalid in ({}, dict(value, title=None), dict(value, title=''), dict(value, book_id=[])):
            self.assertEqual(self.request('material/rename', invalid)[0], 400)
        self.assertEqual(self.request('material/rename', value)[0], 200)
        with patch('beike.server.login_status', return_value={}):
            status, boot = self.request('bootstrap')
        self.assertEqual(status, 200)
        self.assertTrue(boot['material_rename'])
        self.assertTrue(boot['toc_optional'])
        self.assertEqual(boot['books'][0]['title'], value['title'])
        self.assertEqual(boot['jobs'][0]['book_title'], value['title'])
        self.assertEqual(one('SELECT status FROM jobs WHERE id=?', (identity,))['status'], 'queued')


if __name__ == '__main__':
    unittest.main()
