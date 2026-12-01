"""Automatic upload queueing and resumable batch control on an isolated library."""
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
import pymupdf
from beike.config import DATA
from beike.store import initialize, db, one, rows, uid, set_setting, get_setting
from beike.library import import_pdf, replace_chapters
from beike import recognition
from beike.materials import ACTIVE_JOBS, upload_records
from tests import test_materials


class RecognitionQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.source = DATA / ('自动识别-' + uid() + '.pdf')
        with pymupdf.open() as document:
            for _ in range(4):
                document.new_page()
            document.save(cls.source)

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
        self.book_id = import_pdf(self.source, 'exercise', '初中')

    def job(self, status, start, end, next_page=None):
        identity = recognition.enqueue(self.book_id, 'content', start, end)
        with db() as c:
            c.execute('UPDATE jobs SET status=?,next_page=? WHERE id=?',
                      (status, next_page or start, identity))
        return identity

    def test_resume_only_paused_live_unfinished_jobs_without_reset(self):
        paused = self.job('paused', 1, 4, 3)
        running = self.job('running', 1, 3, 2)
        queued = self.job('queued', 2, 4, 3)
        done = self.job('done', 1, 2, 3)
        exhausted = self.job('paused', 4, 4, 5)
        toc = recognition.enqueue(self.book_id, 'toc', 1, 1)
        with db() as c:
            c.execute("UPDATE jobs SET status='paused' WHERE id=?", (toc,))
            c.execute('INSERT INTO processed_pages VALUES(?,?)', (self.book_id, 1))
            c.execute("INSERT INTO books SELECT 'trash',title,kind,stage,path || '.trash',pages,source,status,toc_status,created FROM books WHERE id=?", (self.book_id,))
            c.execute("INSERT INTO jobs VALUES('trashed','trash','content',1,4,2,'paused','保留',0)")
        set_setting('trash:trash', {'deleted_at': 1})
        set_setting('job-model:' + paused, {'provider': 'codex', 'model': 'original'})
        before = {j['id']: j for j in rows('SELECT * FROM jobs')}
        progress = rows('SELECT * FROM processed_pages')
        self.assertEqual(recognition.resume_all(), {'ok': True, 'count': 2})
        after = {j['id']: j for j in rows('SELECT * FROM jobs')}
        for identity in (running, queued, done, exhausted, 'trashed'):
            self.assertEqual(after[identity], before[identity])
        self.assertEqual((after[paused]['status'], after[paused]['next_page']), ('queued', 3))
        self.assertEqual(after[toc]['status'], 'queued')
        self.assertEqual(rows('SELECT * FROM processed_pages'), progress)
        self.assertEqual(get_setting('job-model:' + paused), {'provider': 'codex', 'model': 'original'})
        self.assertEqual(len(after), len(before))
        self.assertEqual(recognition.resume_all()['count'], 0)

    def test_resume_during_inflight_pause_keeps_single_active_job_and_saves_page(self):
        identity = recognition.enqueue(self.book_id)
        result = {'complete': True, 'notes': '', 'items': [{'page': 1, 'source_number': '1', 'title': '计算', 'latex': '计算 $1+1$。',
                  'tikz': '', 'difficulty': '简单', 'figure_required': False, 'notes': ''}]}
        def response(*args, **kwargs):
            self.assertIn(identity, ACTIVE_JOBS)
            recognition.pause_all()
            self.assertEqual(recognition.resume_all()['count'], 1)
            self.assertEqual(one('SELECT status FROM jobs WHERE id=?', (identity,))['status'], 'running')
            return result
        with patch.object(recognition, 'render_page', return_value=self.source), patch.object(
                recognition, 'call_model', side_effect=response):
            recognition.process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
        self.assertNotIn(identity, ACTIVE_JOBS)
        self.assertEqual(len(rows('SELECT * FROM jobs')), 1)
        self.assertEqual(one('SELECT next_page FROM jobs')['next_page'], 2)
        self.assertEqual(len(rows('SELECT * FROM items')), 1)

    def test_worker_uses_creation_order_instead_of_toc_or_short_book_priority(self):
        first = recognition.enqueue(self.book_id, 'content', 1, 4)
        second = recognition.enqueue(self.book_id, 'toc', 1, 1)
        with db() as c:
            c.execute('UPDATE jobs SET created=1 WHERE id=?', (first,))
            c.execute('UPDATE jobs SET created=2 WHERE id=?', (second,))
        stopping, claimed = threading.Event(), []
        def process(job, one_batch):
            claimed.append(job['id'])
            stopping.set()
        with patch.object(recognition, 'STOPPING', stopping), patch.object(recognition, 'process_job', side_effect=process):
            recognition.worker()
        self.assertEqual(claimed, [first])


    def automatic(self):
        identity = recognition.enqueue(self.book_id, 'import')
        return one('SELECT * FROM jobs WHERE id=?', (identity,))

    def process_toc(self, job, result=None, **options):
        with patch.object(recognition, 'render_page', return_value=self.source), patch.object(
                recognition, 'call_model', return_value=result or {
                    'chapters': [], 'directory_status': 'absent', 'page_numbers_confirmed': False,
                    'notes': '所选范围没有目录'}, **options):
            recognition.process_job(job, one_batch=True)

    def test_automatic_directory_success_then_content_in_same_job(self):
        job = self.automatic()
        original_model = {'provider': 'codex', 'model': 'original'}
        set_setting('job-model:' + job['id'], original_model)
        content = {'complete': True, 'notes': '', 'items': [dict(page=2, source_number='1', title='原题', latex='计算 $1+1$。',
                   tikz='', difficulty='难', figure_required=False, notes='保留') ]}
        book = one('SELECT * FROM books WHERE id=?', (self.book_id,))
        recognition.save_content(book, content, 2, 2)
        before = one('SELECT * FROM items')
        self.process_toc(job, {'chapters': [{'title': '第一章', 'start_page': 1, 'level': 1},
                                          {'title': '第一节', 'start_page': 1, 'level': 2},
                                          {'title': '第二章', 'start_page': 3, 'level': 1}],
                               'directory_status': 'found', 'page_number_kind': 'pdf',
                               'page_numbers_confirmed': True, 'notes': ''})
        after = one('SELECT * FROM jobs')
        self.assertEqual((after['id'], after['kind'], after['next_page'], after['status'], after['created']),
                         (job['id'], 'content', 1, 'queued', job['created']))
        self.assertEqual(get_setting('job-model:' + job['id']), original_model)
        self.assertIsNone(get_setting(recognition._toc_scan_key(job)))
        chapter = one("SELECT * FROM chapters WHERE title='第一节'")
        self.assertEqual(one('SELECT * FROM items'), dict(before, chapter_id=chapter['id']))
        content['items'][0]['page'] = 1
        with patch.object(recognition, 'render_page', return_value=self.source), patch.object(
                recognition, 'call_model', return_value=content):
            recognition.process_job(after, one_batch=True)
        self.assertEqual(one('SELECT chapter_id FROM items WHERE source_page=1')['chapter_id'], chapter['id'])
        self.assertEqual(len(rows('SELECT * FROM items')), 2)

    def test_absent_directory_converts_task_and_saves_visible_notice(self):
        job = self.automatic()
        self.process_toc(job)
        self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'content')
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='toc'"))
        self.assertEqual(one('SELECT toc_status FROM books')['toc_status'], '未识别到目录 · 按页导入')
        self.assertIn('没有目录', get_setting('toc-note:' + self.book_id))
        self.assertFalse(rows('SELECT * FROM processed_pages'))

    def test_unreadable_directory_and_bad_model_format_fall_back(self):
        for error in (None, recognition._ResultFormatError('JSON 字段错误')):
            with self.subTest(error=error):
                self.setUp()
                job = self.automatic()
                result = {'chapters': [], 'directory_status': 'unclear',
                          'page_numbers_confirmed': False, 'notes': '扫描模糊'}
                self.process_toc(job, result, **({'side_effect': error} if error else {}))
                self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'content')
                self.assertEqual(one('SELECT toc_status FROM books')['toc_status'], '目录识别失败 · 按页导入')
                self.assertIn('目录识别失败', get_setting('toc-note:' + self.book_id))

    def test_pdf_directory_render_failure_falls_back_without_running_model(self):
        job = self.automatic()
        with patch.object(recognition, 'render_page', side_effect=RuntimeError('broken PDF')), patch.object(
                recognition, 'call_model') as model:
            recognition.process_job(job)
        model.assert_not_called()
        self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'content')
        self.assertIn('无法读取', get_setting('toc-note:' + self.book_id))

    def test_provider_error_keeps_automatic_directory_for_retry(self):
        job = self.automatic()
        with self.assertRaisesRegex(ValueError, '网络'):
            self.process_toc(job, side_effect=ValueError('网络连接失败'))
        self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'toc')
        self.assertTrue(get_setting(recognition._toc_scan_key(job))['auto_import'])
        self.assertEqual(one('SELECT toc_status FROM books')['toc_status'], '待识别')

    def test_directory_search_includes_pages_after_twelve(self):
        with db() as c:
            c.execute('UPDATE books SET pages=190 WHERE id=?', (self.book_id,))
        self.assertEqual((self.automatic()['start_page'], self.automatic()['end_page']), (1, 24))

    def test_bookmarks_skip_ai_directory_stage(self):
        replace_chapters(self.book_id, [{'title': '原书书签', 'start_page': 1}], 'PDF 书签')
        before = rows('SELECT * FROM chapters')
        job = self.automatic()
        self.assertEqual((job['kind'], job['start_page'], job['end_page']), ('content', 1, 4))
        self.assertIsNone(get_setting(recognition._toc_scan_key(job)))
        self.assertEqual(rows('SELECT * FROM chapters'), before)

    def test_automatic_retry_preserves_all_existing_job_states(self):
        for kind in ('content', 'toc'):
            for status in ('queued', 'running', 'paused', 'done'):
                with self.subTest(kind=kind, status=status):
                    self.setUp()
                    identity = recognition.enqueue(self.book_id, kind, 1, 3)
                    with db() as c:
                        c.execute('UPDATE jobs SET status=?,next_page=2 WHERE id=?', (status, identity))
                    before = rows('SELECT * FROM jobs'), rows('SELECT * FROM settings')
                    self.assertEqual(self.automatic()['id'], identity)
                    self.assertEqual((rows('SELECT * FROM jobs'), rows('SELECT * FROM settings')), before)

    def test_pause_at_directory_completion_keeps_content_paused(self):
        job = self.automatic()
        def response(*args, **kwargs):
            recognition.control_job(job['id'], 'pause')
            return {'chapters': [], 'directory_status': 'absent', 'page_numbers_confirmed': False, 'notes': ''}
        self.process_toc(job, side_effect=response)
        after = one('SELECT * FROM jobs')
        self.assertEqual((after['kind'], after['status'], after['next_page']), ('content', 'paused', 1))
        recognition.control_job(job['id'], 'resume')
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'queued')

    def test_delete_during_directory_never_starts_content(self):
        job = self.automatic()
        def response(*args, **kwargs):
            recognition.delete_jobs([job['id']])
            return {'chapters': [], 'directory_status': 'absent', 'page_numbers_confirmed': False, 'notes': ''}
        before = rows('SELECT * FROM chapters')
        self.process_toc(job, side_effect=response)
        self.assertFalse(rows('SELECT * FROM jobs'))
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertIsNone(get_setting(recognition._toc_scan_key(job)))

    def test_manual_content_added_during_directory_is_not_duplicated_or_resumed(self):
        job = self.automatic()
        manual = self.job('paused', 1, 4, 3)
        before = one('SELECT * FROM jobs WHERE id=?', (manual,))
        self.process_toc(job)
        self.assertEqual(rows('SELECT * FROM jobs'), [before])

    def test_manual_directory_survives_automatic_fallback(self):
        job = self.automatic()
        replace_chapters(self.book_id, [{'title': '教师目录', 'start_page': 1}], '手动校正')
        before = rows('SELECT * FROM chapters')
        self.process_toc(job)
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertEqual(one('SELECT toc_status FROM books')['toc_status'], '手动校正')
        self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'content')


class AutoQueueApiTests(test_materials.MaterialApiTests):
    def upload(self, title='新上传资料'):
        return self.request('upload?' + urlencode(dict(kind='mixed', stage='初中', filename='新书.pdf', title=title)),
                            raw=self.source.read_bytes())

    def test_upload_creates_directory_stage_and_preserves_existing_work(self):
        existing = recognition.enqueue(self.book_id)
        with db() as c:
            c.execute("UPDATE jobs SET status='running',message='当前识别中' WHERE id=?", (existing,))
        before = one('SELECT * FROM jobs WHERE id=?', (existing,))
        status, result = self.upload()
        self.assertEqual(status, 200)
        job = one('SELECT * FROM jobs WHERE id=?', (result['job_id'],))
        self.assertEqual((job['book_id'], job['kind'], job['status'], job['start_page'], job['end_page']),
                         (result['id'], 'toc', 'queued', 1, 1))
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (existing,)), before)
        self.assertEqual(len(rows('SELECT * FROM jobs')), 2)
        self.assertTrue(get_setting(recognition._toc_scan_key(job))['auto_import'])
        self.assertEqual(recognition.enqueue(result['id'], 'import'), result['job_id'])
        self.assertEqual(len(rows('SELECT * FROM jobs')), 2)

    def test_multiple_uploads_queue_in_upload_order(self):
        first = self.upload('先上传')[1]
        second = self.upload('后上传')[1]
        self.assertEqual([job['id'] for job in rows('SELECT * FROM jobs ORDER BY created,id')],
                         [first['job_id'], second['job_id']])

    def test_queue_failure_preserves_successful_upload_and_can_retry_without_new_book(self):
        with patch('beike.server.enqueue', side_effect=ValueError('暂时不能排队')):
            status, result = self.upload()
        self.assertEqual(status, 200)
        self.assertIsNone(result['job_id'])
        self.assertEqual(result['recognition_error'], '暂时不能排队')
        self.assertEqual(upload_records()[0]['status'], 'success')
        self.assertTrue(Path(one('SELECT path FROM books WHERE id=?', (result['id'],))['path']).is_file())
        count = len(rows('SELECT * FROM books'))
        self.assertEqual(self.request('recognize', {'book_id': result['id'], 'kind': 'import'})[0], 200)
        self.assertEqual(len(rows('SELECT * FROM books')), count)
        self.assertEqual(len(rows('SELECT * FROM jobs')), 1)
        self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'toc')

    def test_automatic_import_retry_requires_authorization(self):
        status, result = self.upload()
        before = rows('SELECT * FROM jobs')
        self.assertEqual(self.request('recognize', {'book_id': result['id'], 'kind': 'import'}, authorized=False)[0], 403)
        self.assertEqual(rows('SELECT * FROM jobs'), before)
        with patch('beike.server.login_status', return_value={}):
            status, boot = self.request('bootstrap')
        self.assertTrue(boot['toc_first_import'])

    def test_resume_api_authorization_and_progress_preservation(self):
        identity = recognition.enqueue(self.book_id)
        recognition.control_job(identity, 'pause')
        self.assertEqual(self.request('jobs/resume-all', {}, authorized=False)[0], 403)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'paused')
        self.assertEqual(self.request('jobs/resume-all', {}), (200, {'ok': True, 'count': 1}))
        self.assertEqual(one('SELECT id FROM jobs')['id'], identity)
        self.assertEqual(self.request('jobs/resume-all', {})[1]['count'], 0)


if __name__ == '__main__':
    unittest.main()
