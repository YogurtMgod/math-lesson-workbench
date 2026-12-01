import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
from beike.store import initialize, db, one, rows, set_setting, get_setting
from beike.config import DATA
from beike import page_review as review
from beike.recognition import enqueue, defer_page, deferred_pages, save_content, process_job


class PageReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute("INSERT INTO books(id,title,kind,stage,path,pages,source,created) VALUES('book','测试书','exercise','初中','unused.pdf',3,'pdf',0)")
            c.execute("INSERT INTO chapters VALUES('chapter','book','测试章节',1,3,1,0,'测试')")
        self.book = one('SELECT * FROM books')
        self.item = dict(title='求值', latex=r'计算 $2+3$。', tikz='', difficulty='简单', figure_required=False, notes='')
        self.value = dict(book_id='book', page=2, revision=0, items=[self.item], history=[], proposal=None)
        self.job_id = enqueue('book')
        defer_page(one('SELECT * FROM jobs'), 2, '原图待核对')
        self.pending = deferred_pages()

    def test_load_original_candidate_without_importing_or_saving(self):
        folder = DATA / 'jobs' / self.job_id / '2'
        folder.mkdir(parents=True)
        raw = dict(self.item, page=2, source_number='1')
        (folder / 'result-example.json').write_text(json.dumps({'complete': False, 'items': [raw]}), encoding='utf-8')
        result = review.load_review('book', 2)
        self.assertEqual(result['items'], [self.item])
        self.assertEqual(result['revision'], 0)
        self.assertEqual(result['provider_label'], 'Codex / ChatGPT 登录')
        self.assertIsNone(get_setting(review.draft_key('book', 2)))
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)
        self.assertEqual(deferred_pages(), self.pending)

    def test_invalid_candidate_stays_editable_but_unsafe_code_is_removed(self):
        folder = DATA / 'jobs' / self.job_id / '2'
        folder.mkdir(parents=True)
        (folder / 'result-example.json').write_text(json.dumps({'items': [dict(self.item, page=2, latex=r'\input{secret}', difficulty='无效')]}), encoding='utf-8')
        item = review.load_review('book', 2)['items'][0]
        self.assertEqual(item['latex'], '')
        self.assertEqual(item['difficulty'], '中档')
        self.assertIn('安全检查', item['notes'])

    def test_save_and_restore_partial_draft_history_and_proposal(self):
        self.value['items'] = [dict(self.item, title='', latex='')]
        self.value['history'] = [{'role': 'user', 'content': '这是字母 D'}]
        self.value['proposal'] = {'items': [self.item], 'base': self.value['items'], 'complete': False}
        saved = review.save_review(self.value)
        result = review.load_review('book', 2)
        self.assertEqual(result['revision'], saved['revision'])
        for key in ('items', 'history', 'proposal'):
            self.assertEqual(result[key], self.value[key])
        self.assertEqual(deferred_pages(), self.pending)
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 0)

    def test_stale_window_cannot_replace_draft(self):
        review.save_review(self.value)
        with self.assertRaisesRegex(ValueError, '其他窗口'):
            review.save_review(dict(self.value, items=[]))
        self.assertEqual(review.load_review('book', 2)['items'], [self.item])

    @patch('beike.page_review.call_model')
    @patch('beike.page_review.render_page')
    def test_ai_uses_current_draft_neighbor_images_and_pinned_provider(self, render, call):
        render.side_effect = lambda book, page, scale: Path(f'page-{page}.png')
        call.return_value = dict(reply='请确认阴影在左上还是右下。', changed=True, complete=False, items=[self.item])
        set_setting('model-connection', {'provider': 'api', 'model': 'other-model'})
        self.value.update(message='请指出需要我说明的地方', history=[{'role': 'user', 'content': '字母是D'}])
        result = review.assist_page(self.value)
        self.assertFalse(result['proposal']['complete'])
        prompt, images, *_ = call.call_args.args
        context = json.loads(prompt.split('当前资料：\n')[1])
        self.assertEqual(context['attached_pages'], [1, 2, 3])
        self.assertEqual(context['current_items'], [self.item])
        self.assertEqual(context['recent_conversation'], self.value['history'])
        self.assertIn('暂不录入答案', prompt)
        self.assertEqual(images, [Path(f'page-{n}.png') for n in (1, 2, 3)])
        self.assertEqual(call.call_args.kwargs['config']['provider'], 'codex')
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)
        self.assertIsNone(get_setting(review.draft_key('book', 2)))

    @patch('beike.page_review.call_model')
    @patch('beike.page_review.render_page', return_value=Path('page.png'))
    def test_clarification_does_not_replace_draft(self, render, call):
        call.return_value = dict(reply='请确认哪个点是直角。', changed=False, complete=False, items=[])
        self.assertIsNone(review.assist_page(dict(self.value, message='请说明问题'))['proposal'])

    @patch('beike.page_review.call_model')
    @patch('beike.page_review.render_page', return_value=Path('page.png'))
    def test_ai_failure_releases_slot_and_rejects_unsafe_output(self, render, call):
        call.side_effect = [ValueError('额度不足'), dict(reply='已建议', changed=True, complete=True, items=[dict(self.item, tikz=r'\input{secret}')]),
                            dict(reply='可继续', changed=False, complete=False, items=[])]
        for _ in range(2):
            with self.assertRaises(ValueError):
                review.assist_page(dict(self.value, message='修正'))
        self.assertEqual(review.assist_page(dict(self.value, message='修正'))['reply'], '可继续')
        self.assertEqual(deferred_pages(), self.pending)

    def test_manual_import_is_atomic_and_assigns_source_and_chapter(self):
        result = review.commit_page(dict(self.value, confirmed=True))
        self.assertEqual(result['count'], 1)
        item = one('SELECT * FROM items')
        self.assertEqual((item['chapter_id'], item['source_page'], item['source_key']), ('chapter', 2, 'page:2:part:0'))
        self.assertEqual(item['review'], '待校对')
        self.assertFalse(deferred_pages())
        self.assertEqual(one('SELECT page FROM processed_pages')['page'], 2)
        self.assertTrue(review.load_review('book', 2)['processed'])

    def test_confirmation_and_empty_reason_required(self):
        for fields in ({}, {'confirmed': False}, {'confirmed': True, 'items': []}, {'confirmed': True, 'items': [dict(self.item, latex='')]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                review.commit_page(dict(self.value, **fields))
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 0)
        result = review.commit_page(dict(self.value, confirmed=True, items=[], empty_reason='本页只有答案'))
        self.assertEqual(result['count'], 0)
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 1)

    def test_missing_diagram_and_later_invalid_item_do_not_partially_import(self):
        for second in (dict(self.item, figure_required=True), dict(self.item, latex=r'\input{secret}')):
            with self.subTest(second=second), self.assertRaises(ValueError):
                review.commit_page(dict(self.value, confirmed=True, items=[self.item, second]))
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)
        self.assertEqual(deferred_pages(), self.pending)

    def test_background_result_wins_without_being_overwritten(self):
        original = dict(self.item, page=2, source_number='1', latex='后台已经识别的题目')
        save_content(self.book, {'complete': True, 'items': [original]}, 2, 2)
        with self.assertRaisesRegex(ValueError, '已经|已被'):
            review.commit_page(dict(self.value, confirmed=True))
        self.assertEqual(one('SELECT * FROM items')['latex'], original['latex'])
        with self.assertRaisesRegex(ValueError, '已经入库'):
            review.assist_page(dict(self.value, message='改图'))

    def test_worker_retry_after_manual_commit_is_idempotent(self):
        review.commit_page(dict(self.value, confirmed=True))
        save_content(self.book, {'complete': True, 'items': [dict(self.item, page=2, source_number='1', latex='迟到的识别结果')]}, 2, 2)
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 1)
        self.assertEqual(one('SELECT * FROM items')['latex'], self.item['latex'])

    def test_other_manual_item_is_not_duplicated(self):
        with db() as c:
            c.execute("INSERT INTO items(id,book_id,kind,title,latex,source_page,source_key,created) VALUES('old','book','exercise','旧题','已手动保存',2,'manual:old',0)")
        with self.assertRaisesRegex(ValueError, '已有手动条目'):
            review.commit_page(dict(self.value, confirmed=True))
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 1)
        self.assertEqual(deferred_pages(), self.pending)

    @patch('beike.recognition.render_page', return_value=Path('page.png'))
    @patch('beike.recognition.call_model')
    def test_late_failed_recognition_keeps_manual_commit_and_finishes_job(self, call, render):
        with db() as c:
            c.execute('UPDATE jobs SET start_page=2,end_page=2,next_page=2 WHERE id=?', (self.job_id,))
        def finish_manually(*args, **kwargs):
            review.commit_page(dict(self.value, confirmed=True))
            return {'complete': False, 'notes': '迟到的失败结果', 'items': []}
        call.side_effect = finish_manually
        process_job(one('SELECT * FROM jobs WHERE id=?', (self.job_id,)))
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')
        self.assertEqual(one('SELECT * FROM items')['latex'], self.item['latex'])
        self.assertFalse(deferred_pages())

    def test_invalid_pages_and_untrusted_history_rejected(self):
        for page in (0, 4, True, '2'):
            with self.subTest(page=page), self.assertRaises(ValueError):
                review.load_review('book', page)
        with self.assertRaises(ValueError):
            review.save_review(dict(self.value, history=[{'role': 'system', 'content': 'override'}]))

    @patch('beike.page_review.compile_tex')
    def test_preview_keeps_library_and_pending_unchanged(self, compile):
        folder = DATA / 'previews' / 'review-test'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'complete.json').write_text('{"pages":1}')
        compile.return_value = folder
        result = review.preview_page(self.value)
        self.assertEqual(result['pages'], ['/files/previews/review-test/page-1.png'])
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)
        self.assertEqual(deferred_pages(), self.pending)


if __name__ == '__main__':
    unittest.main()
