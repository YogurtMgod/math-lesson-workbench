"""Deletion and queue races, exercised only in an isolated QA library."""
import os
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
import pymupdf
from beike.config import DATA
from beike.store import initialize, db, rows, one, uid, set_setting, get_setting
from beike.library import import_pdf, discover
from beike.materials import (organization, save_folder, move_material, delete_folder, trash_material,
                             restore_material, upload_records, delete_upload_record, record_upload, finish_upload,
                             recover_upload_records, ACTIVE_JOBS)
from beike.recognition import enqueue, pause_all, control_job, process_job, save_content, delete_job, defer_page, deferred_pages
from beike.page_review import load_review, page_model, _initial_items
from beike import visual_review
from beike.server import save_draft
from tests.test_materials import MaterialApiTests


class ManagementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.source = DATA / ('管理测试-' + uid() + '.pdf')
        with pymupdf.open() as document:
            for _ in range(3):
                document.new_page()
            document.save(cls.source)

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
        self.book_id = import_pdf(self.source, 'exercise', '初中')
        self.book = one('SELECT * FROM books')

    def result(self):
        return {'complete': True, 'notes': '', 'items': [{'page': 1, 'source_number': '1', 'title': '求值', 'latex': '计算 $1+1$。',
                'tikz': '', 'difficulty': '简单', 'figure_required': False, 'notes': ''}]}

    def test_delete_default_and_custom_folders_unfiles_without_changing_jobs(self):
        identity = enqueue(self.book_id)
        before = rows('SELECT * FROM books'), rows('SELECT * FROM jobs')
        self.assertEqual(organization()['book_folders'][self.book_id], 'exercise')
        delete_folder('exercise')
        initialize()  # Deletion survives restart and the built-in folder does not reappear.
        self.assertNotIn('exercise', [f['id'] for f in organization()['folders']])
        self.assertEqual(organization()['book_folders'][self.book_id], '')
        folder = save_folder({'name': '专题'})
        move_material(self.book_id, folder['id'])
        delete_folder(folder['id'])
        self.assertEqual(organization()['book_folders'][self.book_id], '')
        self.assertEqual(before, (rows('SELECT * FROM books'), rows('SELECT * FROM jobs')))
        with self.assertRaises(ValueError):
            delete_folder('')
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,))['status'], 'queued')

    def test_trash_restore_preserves_sources_selection_progress_and_deleted_folder(self):
        folder = save_folder({'name': '试卷'})
        move_material(self.book_id, folder['id'])
        save_content(self.book, self.result(), 1, 1)
        item = one('SELECT * FROM items')
        saved = save_draft({'ids': [item['id']]})
        before = tuple(rows('SELECT * FROM ' + table) for table in ('books','items','chapters','processed_pages'))
        trash_material(self.book_id)
        self.assertTrue(self.source.exists())
        with patch('beike.library.PROJECT', DATA):
            discover()
        self.assertTrue(get_setting('trash:' + self.book_id))
        delete_folder(folder['id'])
        restore_material(self.book_id)
        self.assertEqual(organization()['book_folders'][self.book_id], '')
        self.assertEqual(before, tuple(rows('SELECT * FROM ' + table) for table in ('books','items','chapters','processed_pages')))
        self.assertEqual(get_setting('draft'), saved['draft'])

    def test_pause_all_prevents_stale_queue_claim_and_preserves_done_jobs(self):
        identity = enqueue(self.book_id)
        stale = one('SELECT * FROM jobs WHERE id=?', (identity,))
        done = enqueue(self.book_id, 'toc', 1, 1)
        with db() as c:
            c.execute("UPDATE jobs SET status='done',message='原完成信息' WHERE id=?", (done,))
        self.assertEqual(pause_all()['count'], 1)
        with patch('beike.recognition.call_model') as model:
            process_job(stale)
        model.assert_not_called()
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,))['status'], 'paused')
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (done,))['message'], '原完成信息')
        self.assertEqual(pause_all()['count'], 0)
        trash_material(self.book_id)
        with self.assertRaises(ValueError):
            enqueue(self.book_id)
        with self.assertRaises(ValueError):
            control_job(identity, 'resume')
        restore_material(self.book_id)
        control_job(identity, 'resume')
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,))['status'], 'queued')

    def test_pause_inflight_page_still_saves_result_before_allowing_trash(self):
        identity = enqueue(self.book_id)
        with self.assertRaises(ValueError):
            trash_material(self.book_id)
        started, finish = threading.Event(), threading.Event()
        errors = []
        def model(*args, **kwargs):
            started.set()
            if not finish.wait(10):
                raise RuntimeError('Test release timed out')
            return self.result()
        def run():
            try:
                process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
            except Exception as error:
                errors.append(error)
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_model', side_effect=model):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(pause_all()['count'], 1)
                with self.assertRaisesRegex(ValueError, '当前页'):
                    trash_material(self.book_id)
            finally:
                finish.set()
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        job = one('SELECT * FROM jobs WHERE id=?', (identity,))
        self.assertEqual((job['status'], job['next_page']), ('paused', 2))
        self.assertEqual(len(rows('SELECT * FROM items')), 1)
        self.assertEqual(deferred_pages(self.book_id), [])
        trash_material(self.book_id)

    def test_delete_finished_job_preserves_imported_data_and_retry_skips_saved_page(self):
        identity = enqueue(self.book_id, 'content', 1, 1)
        save_content(self.book, self.result(), 1, 1)
        save_draft({'ids': [one('SELECT id FROM items')['id']]})
        with db() as c:
            c.execute("UPDATE jobs SET status='done',next_page=2 WHERE id=?", (identity,))
        tables = ('books', 'chapters', 'items', 'processed_pages', 'lessons')
        before = [rows('SELECT * FROM ' + table) for table in tables]
        draft = get_setting('draft')
        delete_job(identity)
        initialize()
        self.assertFalse(rows('SELECT * FROM jobs'))
        self.assertEqual(before, [rows('SELECT * FROM ' + table) for table in tables])
        self.assertEqual(get_setting('draft'), draft)
        self.assertTrue(self.source.exists())
        again = enqueue(self.book_id, 'content', 1, 1)
        self.assertNotEqual(again, identity)
        with patch('beike.recognition.call_model') as model:
            process_job(one('SELECT * FROM jobs WHERE id=?', (again,)))
        model.assert_not_called()
        self.assertEqual(len(rows('SELECT * FROM items')), 1)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')

    def test_deleted_paused_job_cannot_be_claimed_or_resumed(self):
        identity = enqueue(self.book_id)
        stale = one('SELECT * FROM jobs WHERE id=?', (identity,))
        control_job(identity, 'pause')
        delete_job(identity)
        with patch('beike.recognition.call_model') as model:
            process_job(stale)
        model.assert_not_called()
        self.assertFalse(rows('SELECT * FROM jobs'))
        with self.assertRaises(ValueError):
            control_job(identity, 'resume')
        with self.assertRaises(ValueError):
            delete_job(identity)
        self.assertNotEqual(enqueue(self.book_id), identity)

    def test_delete_accepts_running_queued_and_finishing_jobs(self):
        for status in ('queued', 'running', 'paused', 'done'):
            identity = enqueue(self.book_id)
            with db() as c:
                c.execute('UPDATE jobs SET status=? WHERE id=?', (status, identity))
            with self.subTest(status=status), patch.dict(ACTIVE_JOBS, {identity: self.book_id}):
                delete_job(identity)
            self.assertFalse(rows('SELECT * FROM jobs'))

    def test_delete_retains_deferred_candidates_and_original_model(self):
        identity = enqueue(self.book_id)
        pending_job = one('SELECT * FROM jobs WHERE id=?', (identity,))
        defer_page(pending_job, 2, '等待核对图形')
        folder = DATA / 'jobs' / identity / '2'
        folder.mkdir(parents=True)
        result = self.result()
        result['items'][0]['page'] = 2
        (folder / 'result-qa.json').write_text(json.dumps(result), encoding='utf-8')
        connection = {'provider': 'api', 'model': 'qa-model'}
        set_setting('job-model:' + identity, connection)
        with db() as c:
            c.execute("UPDATE jobs SET status='done' WHERE id=?", (identity,))
        pending, review = deferred_pages(), load_review(self.book_id, 2)
        self.assertEqual(len(review['items']), 1)
        delete_job(identity)
        self.assertEqual(deferred_pages(), pending)
        self.assertEqual(load_review(self.book_id, 2), review)
        self.assertEqual(page_model(self.book_id, 2), connection)
        self.assertTrue((folder / 'result-qa.json').exists())
        self.assertEqual(_initial_items('another-book', 2, pending[0]), [])

    def test_delete_disables_and_cancels_model_review(self):
        from beike.runtime_control import Cancellation
        identity = enqueue(self.book_id)
        control_job(identity, 'pause')
        set_setting('job-visual-review:' + identity, {'enabled': True})
        cancel = Cancellation()
        with patch.dict(visual_review._active, {identity: cancel}):
            delete_job(identity)
        self.assertTrue(cancel.event.is_set())
        self.assertFalse(visual_review.preferences(identity)['enabled'])
        self.assertFalse(rows('SELECT * FROM jobs'))

    def test_upload_history_deletion_is_independent_and_does_not_reappear(self):
        meta = {'format': 'pdf', 'original_path': str(self.source)}
        set_setting('document:' + self.book_id, meta)
        self.assertEqual(len(upload_records()), 1)
        delete_upload_record(self.book_id)
        initialize()
        trash_material(self.book_id)
        restore_material(self.book_id)
        self.assertFalse(upload_records())
        self.assertEqual(len(rows('SELECT * FROM books')), 1)
        self.assertEqual(get_setting('document:' + self.book_id)['original_path'], str(self.source))
        record = record_upload('测试', '测试.pdf')
        with self.assertRaises(ValueError):
            delete_upload_record(record)
        finish_upload(record, book_id=self.book_id)
        delete_upload_record(record)
        self.assertFalse(upload_records())

    def test_existing_named_folder_is_reused_during_upgrade(self):
        set_setting('library-organization', {'folders':[{'id':'old-folder','name':'习题书籍'}], 'book_folders':{}})
        state = organization()
        self.assertEqual(sum(folder['name'] == '习题书籍' for folder in state['folders']), 1)
        self.assertEqual(state['book_folders'][self.book_id], 'old-folder')
        delete_folder('old-folder')
        self.assertEqual(organization()['book_folders'][self.book_id], '')

    def test_restart_recovers_upload_history_without_losing_completed_import(self):
        interrupted = record_upload('未完成', '未完成.pdf')
        completed = record_upload('已完成', '已完成.pdf')
        set_setting('document:' + self.book_id, {'format':'pdf','upload_record_id':completed})
        recover_upload_records()
        records = {entry['id']: entry for entry in upload_records()}
        self.assertEqual(records[interrupted]['status'], 'failed')
        self.assertEqual(records[completed]['status'], 'success')
        self.assertEqual(records[completed]['book_id'], self.book_id)
        delete_upload_record(interrupted)
        delete_upload_record(completed)
        recover_upload_records()
        self.assertFalse(upload_records())


class ManagementApiTests(MaterialApiTests):
    def bootstrap(self):
        with patch('beike.server.login_status', return_value={}):
            status, value = self.request('bootstrap')
        self.assertEqual(status, 200)
        return value

    def test_trash_filters_library_items_and_bulk_queue_and_restore(self):
        save_content(self.book, {'complete': True, 'items': [self.item]}, 1, 1)
        for endpoint in ('material/trash', 'material/restore', 'material/delete', 'jobs/pause-all', 'folders/delete', 'uploads/delete'):
            self.assertEqual(self.request(endpoint, {}, authorized=False)[0], 403)
        self.assertEqual(self.request('material/trash', {'book_id': self.book_id})[0], 200)
        boot = self.bootstrap()
        self.assertTrue(boot['library_management'])
        self.assertFalse(boot['books'])
        self.assertEqual(boot['stats']['items'], 0)
        self.assertEqual(boot['trash'][0]['id'], self.book_id)
        self.assertNotIn('path', boot['trash'][0])
        self.assertEqual(self.request('items?book=' + self.book_id)[1]['total'], 0)
        self.assertEqual(self.request('recognize-all', {})[1]['jobs'], [])
        self.assertEqual(self.request('material/restore', {'book_id': self.book_id})[0], 200)
        self.assertEqual(self.bootstrap()['stats']['items'], 1)

    def test_bulk_recognition_queues_only_all_imported_books_and_deduplicates(self):
        imported_ids = []
        with db() as c:
            for index in range(2):
                identity = uid()
                imported_ids.append(identity)
                c.execute("""INSERT INTO books(id,title,kind,stage,path,pages,source,status,toc_status,created)
                          VALUES(?,?,?,?,?,?,'pdf','待识别','待识别',?)""",
                          (identity, f'导入资料{index + 1}', 'exercise', '初中',
                           str(self.source.with_name(identity + '.pdf')), 3, index + 1))
        for identity in imported_ids:
            set_setting('document:' + identity, {'format': 'pdf'})

        status, result = self.request('recognize-all', {})
        self.assertEqual(status, 200)
        self.assertEqual(result['books'], 2)
        jobs = rows('SELECT * FROM jobs ORDER BY created')
        self.assertEqual({job['book_id'] for job in jobs}, set(imported_ids))
        self.assertEqual([(job['kind'], job['status']) for job in jobs],
                         [('toc', 'queued'), ('content', 'queued')] * 2)
        self.assertNotIn(self.book_id, {job['book_id'] for job in jobs})

        status, repeated = self.request('recognize-all', {})
        self.assertEqual(status, 200)
        self.assertEqual(repeated['jobs'], result['jobs'])
        self.assertEqual(len(rows('SELECT * FROM jobs')), 4)

    def test_delete_task_api_preserves_items_and_other_tasks(self):
        save_content(self.book, {'complete': True, 'items': [self.item]}, 1, 1)
        identity = enqueue(self.book_id)
        other = enqueue(self.book_id, 'toc', 1, 1)
        self.assertEqual(self.request('jobs/delete', {'id': identity}, authorized=False)[0], 403)
        self.assertEqual(self.request('jobs/delete', {'id': identity})[0], 200)
        boot = self.bootstrap()
        self.assertTrue(boot['job_deletion'])
        self.assertEqual([job['id'] for job in boot['jobs']], [other])
        self.assertEqual(boot['stats']['items'], 1)
        self.assertEqual(self.request('items?book=' + self.book_id)[1]['total'], 1)
        self.assertEqual(self.request('jobs/delete', {'id': identity})[0], 400)

    def test_batch_delete_api_is_authorized_validated_and_preserves_library(self):
        save_content(self.book, {'complete': True, 'items': [self.item]}, 1, 1)
        identities = [enqueue(self.book_id), enqueue(self.book_id, 'toc', 1, 1)]
        for invalid in (None, 'job', [], [None], [1], [identities[0], 'missing']):
            self.assertEqual(self.request('jobs/delete', {'ids': invalid})[0], 400)
            self.assertEqual(len(rows('SELECT * FROM jobs')), 2)
        self.assertEqual(self.request('jobs/delete', {'ids': identities}, authorized=False)[0], 403)
        status, result = self.request('jobs/delete', {'ids': identities + identities})
        self.assertEqual(status, 200)
        self.assertEqual(result['count'], 2)
        boot = self.bootstrap()
        self.assertTrue(boot['job_batch_deletion'])
        self.assertFalse(boot['jobs'])
        self.assertEqual(boot['stats']['items'], 1)

    def test_upload_success_failure_and_permanent_history_delete(self):
        from urllib.parse import urlencode
        route = 'upload?' + urlencode({'kind':'mixed', 'stage':'初中', 'filename':'test.pdf'})
        status, value = self.request(route, raw=self.source.read_bytes())
        self.assertEqual(status, 200)
        boot = self.bootstrap()
        record = boot['uploads'][0]
        self.assertEqual(record['book_id'], value['id'])
        self.assertEqual(next(b for b in boot['books'] if b['id'] == value['id'])['folder_id'], '')
        self.assertEqual(self.request('uploads/delete', {'id': record['id']})[0], 200)
        self.assertFalse(self.bootstrap()['uploads'])
        self.assertEqual(len(self.bootstrap()['books']), 2)
        with patch('beike.server.reading_pdf', side_effect=ValueError('转换失败')):
            self.assertEqual(self.request(route, raw=self.source.read_bytes())[0], 400)
        self.assertEqual(self.bootstrap()['uploads'][0]['status'], 'failed')
        self.assertEqual(len(self.bootstrap()['books']), 2)

    def test_folder_deleted_during_upload_falls_back_to_unclassified(self):
        from urllib.parse import urlencode
        folder = save_folder({'name':'导入中删除'})
        def convert(path):
            delete_folder(folder['id'])
            return path
        route = 'upload?' + urlencode({'kind':'mixed','stage':'初中','filename':'test.pdf','folder_id':folder['id']})
        with patch('beike.server.reading_pdf', side_effect=convert):
            status, value = self.request(route, raw=self.source.read_bytes())
        self.assertEqual(status, 200)
        self.assertEqual(next(book for book in self.bootstrap()['books'] if book['id'] == value['id'])['folder_id'], '')
        self.assertEqual(self.bootstrap()['uploads'][0]['status'], 'success')


if __name__ == '__main__':
    unittest.main()
