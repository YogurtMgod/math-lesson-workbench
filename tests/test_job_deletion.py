"""Cancellation races must never publish content after a task has been deleted."""
import copy
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
from beike import recognition, visual_review
from beike.config import DATA
from beike.store import initialize, db, rows, one, set_setting, get_setting
from beike.runtime_control import Cancellation


class JobDeletionTests(unittest.TestCase):
    def setUp(self):
        initialize()
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute("INSERT INTO books VALUES('book','测试书','exercise','初中','test.pdf',3,'pdf','待识别','待识别',0)")
        self.book = one('SELECT * FROM books')
        self.result = {'complete': True, 'notes': '', 'items': [dict(
            title='求值', latex='计算 $1+1$。', tikz='', difficulty='简单',
            figure_required=False, notes='', page=1, source_number='1')]}

    def create(self, kind='content', start=1, end=3):
        identity = recognition.enqueue('book', kind, start, end)
        return one('SELECT * FROM jobs WHERE id=?', (identity,))

    def run_until_deleted(self, job, target, work):
        entered, release, errors = threading.Event(), threading.Event(), []

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError('test failed to release provider')
            return work(*args, **kwargs)

        def run():
            try:
                recognition.process_job(job)
            except BaseException as error:
                errors.append(error)

        with patch('beike.recognition.render_page', return_value=Path('test.png')), patch(target, side_effect=blocked):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                recognition.delete_jobs([job['id']])
                self.assertFalse(rows('SELECT * FROM jobs WHERE id=?', (job['id'],)))
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
        self.assertNotIn(job['id'], recognition.ACTIVE_JOBS)
        self.assertNotIn(job['id'], recognition._job_cancellations)

    def test_late_content_preserves_saved_items_draft_and_other_task(self):
        recognition.save_content(self.book, self.result, 1, 1)
        before = rows('SELECT * FROM items')
        set_setting('draft', {'ids': [before[0]['id']], 'title': '教案', 'spacing': True})
        draft = get_setting('draft')
        job = self.create(start=2)
        other = self.create('toc', 1, 1)
        late = copy.deepcopy(self.result)
        late['items'][0]['page'] = 2
        tokens = []
        def response(*args, cancel, **kwargs):
            tokens.append(cancel)
            self.assertTrue(cancel.event.is_set())
            return late  # Simulate a provider ignoring cancellation and returning late.
        self.run_until_deleted(job, 'beike.recognition.call_model', response)
        self.assertEqual(rows('SELECT * FROM items'), before)
        self.assertEqual(rows('SELECT * FROM processed_pages'), [{'book_id': 'book', 'page': 1}])
        self.assertEqual(get_setting('draft'), draft)
        self.assertEqual([r['id'] for r in rows('SELECT * FROM jobs')], [other['id']])
        self.assertTrue(tokens)

    def test_late_toc_does_not_replace_existing_chapters_or_notes(self):
        with db() as c:
            c.execute("INSERT INTO chapters VALUES('chapter','book','原目录',1,3,1,0,'人工')")
        set_setting('toc-note:book', '原说明')
        before = rows('SELECT * FROM chapters')
        job = self.create('toc', 1, 1)
        self.run_until_deleted(job, 'beike.recognition.call_model', lambda *a, **kw: {
            'chapters': [{'title': '不应保存', 'start_page': 1, 'level': 1}],
            'page_numbers_confirmed': True, 'notes': '新说明'})
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertEqual(get_setting('toc-note:book'), '原说明')

    def test_delete_between_model_and_save_discards_valid_and_rejected_content(self):
        for complete in (True, False):
            with self.subTest(complete=complete):
                job = self.create()
                result = copy.deepcopy(self.result)
                result['complete'] = complete
                with patch('beike.recognition.call_model', return_value=result):
                    self.run_until_deleted(job, 'beike.recognition.refine_figures', lambda *a, **kw: [])
                self.assertFalse(rows('SELECT * FROM items'))
                self.assertFalse(rows('SELECT * FROM processed_pages'))
                self.assertIsNone(get_setting('deferred-page:book:1'))

    def test_delete_at_save_boundary_wins_over_waiting_publication(self):
        job = self.create()
        def delete_before_publish(*args, **kwargs):
            recognition.delete_jobs([job['id']])
        with patch('beike.recognition.call_model', return_value=self.result), \
             patch('beike.recognition.render_page', return_value=Path('test.png')), \
             patch('beike.recognition.review_if_enabled', side_effect=delete_before_publish):
            recognition.process_job(job)
        self.assertFalse(rows('SELECT * FROM items'))
        self.assertFalse(rows('SELECT * FROM processed_pages'))

    def test_batch_is_validated_before_any_cancellation_and_deduplicated(self):
        first, second = self.create(), self.create('toc', 1, 1)
        token, untouched = Cancellation(), Cancellation()
        set_setting('job-visual-review:' + first['id'], {'enabled': True})
        with patch.dict(recognition._job_cancellations, {first['id']: token, second['id']: untouched}):
            with self.assertRaises(ValueError):
                recognition.delete_jobs([first['id'], 'missing'])
            self.assertFalse(token.event.is_set())
            self.assertTrue(visual_review.preferences(first['id'])['enabled'])
            self.assertEqual(recognition.delete_jobs([first['id'], first['id']])['count'], 1)
            self.assertTrue(token.event.is_set())
            self.assertFalse(untouched.event.is_set())
        self.assertEqual([r['id'] for r in rows('SELECT * FROM jobs')], [second['id']])

    def test_deleted_queue_snapshot_and_restart_do_not_restart_task(self):
        job = self.create()
        recognition.delete_jobs([job['id']])
        initialize()
        with patch('beike.recognition.call_model') as model:
            recognition.process_job(job)
        model.assert_not_called()
        self.assertFalse(rows('SELECT * FROM jobs'))
        with self.assertRaises(ValueError):
            recognition.control_job(job['id'], 'resume')
        self.assertNotEqual(self.create()['id'], job['id'])

    def test_delete_cancels_existing_content_review_and_keeps_prior_report(self):
        job = self.create()
        set_setting('job-visual-review:' + job['id'], {'enabled': True})
        old = {'passed': True, 'notes': '此前校对', 'created': 1, 'fingerprints': []}
        set_setting('visual-review:book:1', old)
        entered, release, errors = threading.Event(), threading.Event(), []
        def review_late(book, page, result, images, folder, config, call, progress, cancel, crops):
            entered.set()
            if not release.wait(5):
                raise AssertionError('review was not released')
            with cancel.guard():
                set_setting('visual-review:book:1', {'notes': '迟到结果'})
        def run():
            try:
                visual_review.review_if_enabled(job, self.book, 1, self.result, [], DATA, {}, None, lambda message: None)
            except BaseException as error:
                errors.append(error)
        with patch('beike.visual_review.review_page', side_effect=review_late):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                recognition.delete_job(job['id'])
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
        self.assertEqual(get_setting('visual-review:book:1'), old)
        self.assertFalse(visual_review.preferences(job['id'])['enabled'])
        with self.assertRaises(ValueError):
            visual_review.save_preferences({'id': job['id'], 'enabled': False})
