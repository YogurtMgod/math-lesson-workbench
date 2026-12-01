"""Batch deletion and review controls use an isolated library, never live content."""
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlencode

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
from beike import server, recognition, visual_review
from beike.config import DATA
from beike.store import initialize, db, rows, one, get_setting, set_setting
from beike.runtime_control import Cancellation


class BatchActionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.httpd.server_port}/api/'

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join()

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute("INSERT INTO books VALUES('book','批量测试','mixed','初中','test.pdf',3,'pdf','已识别','已有目录',0)")
            c.execute("INSERT INTO chapters VALUES('chapter','book','第一章',1,2,1,0,'人工')")
            c.execute("INSERT INTO chapters VALUES('other','book','第二章',3,3,1,1,'人工')")
        self.book = one('SELECT * FROM books')
        self.result = {'complete': True, 'items': [dict(
            title=f'知识点 {n}', latex=f'知识内容 {n}。', kind='knowledge', tikz='', difficulty='简单',
            figure_required=False, notes='', page=1) for n in range(65)]}
        self.result['items'].append(dict(self.result['items'][0], title='保留习题', latex='计算 $1+1$。', kind='exercise', page=3))
        recognition.save_content(self.book, self.result, 1, 3)
        self.items = rows('SELECT * FROM items ORDER BY rowid')
        server.save_draft({'title': '我的测试课', 'spacing': False, 'ids': [self.items[0]['id'], self.items[-1]['id']]})

    def request(self, route, value=None, authorized=True, origin=None):
        headers = {'X-Beike-Token': server.TOKEN} if authorized else {}
        if origin:
            headers['Origin'] = origin
        request = Request(self.base + route, data=json.dumps(value).encode() if value is not None else None, headers=headers)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    def delete(self, ids):
        return server.delete_items({'ids': ids, 'confirmed': True})

    def jobs(self):
        identities = [recognition.enqueue('book', start=n, end=n) for n in (1, 2, 3)]
        with db() as c:
            c.execute("UPDATE jobs SET status='paused' WHERE id=?", (identities[1],))
            c.execute("UPDATE jobs SET status='done' WHERE id=?", (identities[2],))
        toc = recognition.enqueue('book', 'toc', 1, 1)
        return identities, toc

    def test_delete_updates_draft_and_preserves_library_history_and_progress(self):
        set_setting('visual-review:book:1', {'passed': True, 'notes': '此前记录', 'created': 1, 'fingerprints': []})
        self.jobs()
        source, exported = DATA / 'original.pdf', DATA / 'exports' / 'history.tex'
        source.write_bytes(b'original')
        exported.write_text('history', encoding='utf-8')
        with db() as c:
            c.execute("INSERT INTO lessons VALUES('lesson','历史教案',?,NULL,2,0)", (str(exported),))
        before = {table: rows('SELECT * FROM ' + table) for table in ('books', 'chapters', 'jobs', 'processed_pages', 'lessons')}
        status, result = self.request('items/delete', {'ids': [item['id'] for item in self.items[:65]], 'confirmed': True})
        self.assertEqual(status, 200)
        self.assertEqual(result['count'], 65)
        self.assertEqual(result['draft'], {'title': '我的测试课', 'ids': [self.items[-1]['id']], 'spacing': False})
        self.assertEqual(get_setting('draft'), result['draft'])
        self.assertEqual((DATA / 'current.tex').read_text(encoding='utf-8'), result['tex'])
        self.assertNotIn('知识内容', result['tex'])
        self.assertEqual(before, {table: rows('SELECT * FROM ' + table) for table in before})
        self.assertEqual(get_setting('visual-review:book:1')['notes'], '此前记录')
        self.assertEqual(source.read_bytes(), b'original')
        self.assertEqual(exported.read_text(), 'history')
        recognition.save_content(self.book, self.result, 1, 3)
        initialize()
        self.assertEqual([item['id'] for item in rows('SELECT * FROM items')], [self.items[-1]['id']])

    def test_all_filtered_results_include_unloaded_items_and_respect_filters(self):
        self.assertEqual(len(self.request('items?book=book&kind=knowledge')[1]['items']), 60)
        status, result = self.request('items?' + urlencode(dict(book='book', chapter='chapter', kind='knowledge', difficulty='简单', review='待校对', selection=1)))
        self.assertEqual((status, result['total'], len(result['items'])), (200, 65, 65))
        self.assertNotIn('latex', result['items'][0])
        self.assertEqual(self.request('items?book=book&chapter=other&kind=knowledge&selection=1')[1]['items'], [])
        self.assertEqual(self.request('items?book=book&q=64&selection=1')[1]['total'], 1)
        self.assertEqual(self.request('items?book=book&difficulty=invalid&selection=1')[1]['total'], 0)
        set_setting('trash:book', {'deleted_at': 1})
        self.assertEqual(self.request('items?book=book&selection=1')[1]['items'], [])

    def test_invalid_batch_is_atomic_and_confirmation_required(self):
        before = rows('SELECT * FROM items'), get_setting('draft'), (DATA / 'current.tex').read_bytes()
        for ids in ([], 'bad', [None], [{}], [True], [' '], [self.items[0]['id'], 'missing'], ['x'] * 10001):
            with self.subTest(ids=str(ids)[:70]), self.assertRaises(ValueError):
                self.delete(ids)
        for confirmed in (False, 'true', 1, None):
            with self.assertRaises(ValueError):
                server.delete_items({'ids': [self.items[0]['id']], 'confirmed': confirmed})
        self.assertEqual(before, (rows('SELECT * FROM items'), get_setting('draft'), (DATA / 'current.tex').read_bytes()))
        self.assertEqual(self.delete([self.items[0]['id']] * 2)['count'], 1)

    def test_empty_draft_and_stale_tab_cannot_restore_deleted_content(self):
        old = get_setting('draft')
        result = self.delete([item['id'] for item in self.items])
        self.assertEqual(result['draft']['ids'], [])
        self.assertEqual(result['items'], [])
        with self.assertRaises(ValueError):
            server.save_draft(old)
        self.assertEqual(self.request('draft')[0], 200)
        self.assertEqual(get_setting('draft')['ids'], [])

    def test_draft_file_failure_rolls_back_deletion(self):
        before = rows('SELECT * FROM items'), get_setting('draft'), (DATA / 'current.tex').read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError('file busy')), self.assertRaises(OSError):
            self.delete([self.items[0]['id']])
        self.assertEqual(before, (rows('SELECT * FROM items'), get_setting('draft'), (DATA / 'current.tex').read_bytes()))

    def test_write_endpoints_require_token_and_same_origin(self):
        for route, payload in [('items/delete', {'ids': [self.items[0]['id']], 'confirmed': True}),
                               ('jobs/model-review', {'enabled': False})]:
            self.assertEqual(self.request(route, payload, authorized=False)[0], 403)
            self.assertEqual(self.request(route, payload, origin='http://example.com')[0], 403)
        self.assertEqual(len(rows('SELECT * FROM items')), 66)

    def test_batch_review_covers_all_content_states_and_keeps_model_and_job_status(self):
        identities, toc = self.jobs()
        before = rows('SELECT * FROM jobs')
        for identity in identities:
            set_setting('job-model:' + identity, {'provider': 'codex'})
        with patch.object(visual_review, 'XELATEX', 'xelatex'):
            self.assertEqual(self.request('jobs/model-review', {'enabled': True}), (200, {'ok': True, 'enabled': True, 'count': 3}))
        initialize()
        for identity in identities:
            self.assertTrue(visual_review.preferences(identity)['enabled'])
            self.assertEqual(get_setting('job-model:' + identity), {'provider': 'codex'})
        self.assertFalse(visual_review.preferences(toc)['enabled'])
        self.assertEqual(rows('SELECT * FROM jobs'), before)
        new = recognition.enqueue('book', start=1, end=3)
        self.assertFalse(visual_review.preferences(new)['enabled'])
        self.assertEqual(self.request('jobs/model-review', {'enabled': False})[1]['count'], 4)
        self.assertTrue(all(not visual_review.preferences(identity)['enabled'] for identity in identities))

    def test_invalid_review_setting_and_missing_compiler_leave_all_unchanged(self):
        identities, _ = self.jobs()
        for value in (None, 'false', 1, []):
            self.assertEqual(self.request('jobs/model-review', {'enabled': value})[0], 400)
        with patch.object(visual_review, 'XELATEX', None):
            self.assertEqual(self.request('jobs/model-review', {'enabled': True})[0], 400)
            self.assertEqual(self.request('jobs/model-review', {'enabled': False})[0], 200)
        self.assertTrue(all(not visual_review.preferences(identity)['enabled'] for identity in identities))

    def test_batch_off_cancels_every_active_review_and_preserves_previous_reports(self):
        identities, _ = self.jobs()
        for identity in identities:
            set_setting('job-visual-review:' + identity, {'enabled': True})
        prior = {'passed': True, 'notes': '原记录', 'created': 1, 'fingerprints': []}
        set_setting('visual-review:book:1', prior)
        tokens = {identity: Cancellation() for identity in identities}
        with patch.dict(visual_review._active, tokens):
            self.assertEqual(visual_review.save_all_preferences({'enabled': False})['count'], 3)
        self.assertTrue(all(token.event.is_set() for token in tokens.values()))
        self.assertEqual(get_setting('visual-review:book:1'), prior)

    def test_batch_off_discards_a_late_provider_result(self):
        identities, _ = self.jobs()
        job = one('SELECT * FROM jobs WHERE id=?', (identities[0],))
        set_setting('job-visual-review:' + job['id'], {'enabled': True})
        entered, release, errors = threading.Event(), threading.Event(), []
        def late(*args):
            cancel = args[8]
            entered.set()
            if not release.wait(5):
                raise AssertionError('provider was not released')
            with cancel.guard():
                set_setting('late-review', True)
        def run():
            try:
                visual_review.review_if_enabled(job, self.book, 1, self.result, [], DATA, {}, None, lambda message: None)
            except BaseException as error:
                errors.append(error)
        with patch.object(visual_review, 'review_page', side_effect=late):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                visual_review.save_all_preferences({'enabled': False})
            finally:
                release.set()
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertIsNone(get_setting('late-review'))

    def test_enable_skips_trash_but_disable_also_clears_trash(self):
        identities, _ = self.jobs()
        set_setting('trash:book', {'deleted_at': 1})
        with patch.object(visual_review, 'XELATEX', 'xelatex'):
            self.assertEqual(visual_review.save_all_preferences({'enabled': True})['count'], 0)
        for identity in identities:
            set_setting('job-visual-review:' + identity, {'enabled': True})
        self.assertEqual(visual_review.save_all_preferences({'enabled': False})['count'], 3)
