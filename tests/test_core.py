"""Run with a dedicated BEIKE_HOME under the project's 工作台数据/qa/."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Tests must never use the live library'
from beike.store import initialize, db, rows, one, uid, draft
from beike.library import import_pdf, replace_chapters, chapter_family
from beike.latex import validate_fragment, make_document
from beike.recognition import enqueue, save_content, process_job, defer_page, deferred_pages
from beike.server import save_draft
from beike.config import DATA
from beike.appearance import preferences, save_preferences, validate_preferences
import pymupdf


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        document = pymupdf.open()
        for _ in range(3):
            document.new_page()
        cls.source = DATA / '26测试习题集.pdf'
        document.save(cls.source)
        document.close()

    def setUp(self):
        with db() as c:
            for table in ['items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons']:
                c.execute('DELETE FROM ' + table)
        self.book_id = import_pdf(self.source, 'exercise', '高中')
        self.book = one('SELECT * FROM books WHERE id=?', (self.book_id,))

    def result(self, page=1, figure=False):
        return {'complete': True, 'notes': '', 'items': [{'title': '空间向量', 'page': page, 'source_number': '1',
                    'latex': r'已知 $\bm{a}=(1,2,3)$，求 $|\bm{a}|$。', 'tikz': '', 'difficulty': '简单',
                    'figure_required': figure, 'notes': ''}]}

    def test_edition_and_idempotent_import(self):
        self.assertEqual(self.book['title'], '26测试习题集')
        self.assertEqual(import_pdf(self.source, 'exercise', '高中'), self.book_id)
        self.assertEqual(len(rows('SELECT * FROM books')), 1)

    def test_invalid_toc_does_not_destroy_previous(self):
        before = rows('SELECT * FROM chapters')
        with self.assertRaises(ValueError):
            replace_chapters(self.book_id, [{'title': '错误', 'start_page': 5}], '手动')
        self.assertEqual(before, rows('SELECT * FROM chapters'))

    def test_toc_maps_to_deepest_chapter(self):
        save_content(self.book, self.result(2), 2, 2)
        replace_chapters(self.book_id, [{'title': '第一章', 'start_page': 1, 'level': 1},
                         {'title': '第一节', 'start_page': 1, 'level': 2},
                         {'title': '第二节', 'start_page': 2, 'level': 2}], '手动')
        item = one('SELECT * FROM items')
        self.assertEqual(one('SELECT * FROM chapters WHERE id=?', (item['chapter_id'],))['title'], '第二节')

    def test_parent_chapter_includes_subchapters_without_siblings(self):
        replace_chapters(self.book_id, [{'title':'向量','start_page':1,'level':1},
                         {'title':'向量运算','start_page':1,'level':2},
                         {'title':'坐标表示','start_page':2,'level':2},
                         {'title':'圆','start_page':3,'level':1}], '手动')
        chapters = rows('SELECT * FROM chapters ORDER BY position')
        self.assertEqual(chapter_family(chapters[0]['id']), [c['id'] for c in chapters[:3]])
        self.assertEqual(chapter_family(chapters[1]['id']), [chapters[1]['id']])

    def test_retry_does_not_duplicate_or_overwrite_manual_difficulty(self):
        save_content(self.book, self.result(), 1, 1)
        with db() as c:
            c.execute("UPDATE items SET difficulty='难',difficulty_source='手动'")
        save_content(self.book, self.result(), 1, 1)
        self.assertEqual(len(rows('SELECT * FROM items')), 1)
        self.assertEqual(one('SELECT * FROM items')['difficulty'], '难')

    def test_incomplete_result_never_marks_page_processed(self):
        result = self.result()
        result['complete'] = False
        with self.assertRaises(ValueError):
            save_content(self.book, result, 1, 1)
        self.assertFalse(rows('SELECT * FROM processed_pages'))

    def test_atomic_reject_of_out_of_range_page(self):
        result = self.result(2)
        with self.assertRaises(ValueError):
            save_content(self.book, result, 1, 1)
        self.assertFalse(rows('SELECT * FROM items'))

    def test_missing_tikz_blocks_final_but_preserves_draft(self):
        save_content(self.book, self.result(1, True), 1, 1)
        item = one('SELECT * FROM items')
        self.assertIn('待重绘', item['review'])
        self.assertIn('待重绘', make_document([item]))
        with self.assertRaises(ValueError):
            make_document([item], final=True)

    def test_selection_persists_and_writes_source(self):
        save_content(self.book, self.result(), 1, 1)
        item = one('SELECT * FROM items')
        saved = save_draft({'title': '空间向量', 'ids': [item['id']], 'spacing': True})
        self.assertEqual(draft()['ids'], [item['id']])
        self.assertEqual((DATA / 'current.tex').read_text(encoding='utf-8'), saved['tex'])
        self.assertIn(r'\qitem{1}', saved['tex'])
        self.assertNotIn(r'\includegraphics', saved['tex'])
        save_draft({'title': '空间向量', 'ids': [], 'spacing': False})
        self.assertNotIn(r'\qitem{1}', (DATA / 'current.tex').read_text(encoding='utf-8'))

    def test_content_security(self):
        for fragment in [r'\input{private}', r'\openout15=private', r'\write18{command}', r'\includegraphics{a.png}', r'\csname input\endcsname', r'\begin{document}', '^^5cinput']:
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                validate_fragment(fragment)
        validate_fragment(r'\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}')

    def test_appearance_persists_without_changing_draft_or_library(self):
        before = draft()
        value = {'accent': '#385D8A', 'background': '#f7f9fc', 'widths': {'navigation': 220, 'chapters': 260, 'lesson': 340}, 'font_scale': 140, 'chapter_font_size': 22}
        saved = save_preferences(value)
        self.assertEqual(preferences(), saved)
        self.assertEqual(saved['accent'], '#385d8a')
        self.assertEqual((saved['font_scale'], saved['chapter_font_size']), (140, 22))
        self.assertEqual(draft(), before)
        self.assertEqual(len(rows('SELECT * FROM books')), 1)
        for invalid in [{'accent': 'red;display:none'}, {'background': '#000000'},
                        {'widths': {'navigation': 1}}, {'widths': {'lesson': True}},
                        {'widths': {'chapters': 9999}}, {'widths': []}, {'font_scale': 200},
                        {'font_scale': True}, {'chapter_font_size': '18'}, {'chapter_font_size': 0}]:
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                save_preferences(invalid)
        self.assertEqual(preferences(), saved)
        self.assertEqual(validate_preferences({})['widths']['lesson'], None)
        self.assertEqual(validate_preferences({})['font_scale'], 100)
        self.assertEqual(validate_preferences({})['chapter_font_size'], 16)

    def test_job_deduplication_and_restart_progress(self):
        first = enqueue(self.book_id, 'content', 1, 3)
        self.assertEqual(first, enqueue(self.book_id, 'content', 1, 3))
        with db() as c:
            c.execute("UPDATE jobs SET status='running',next_page=2 WHERE id=?", (first,))
        initialize()
        job = one('SELECT * FROM jobs WHERE id=?', (first,))
        self.assertEqual(job['status'], 'paused')
        self.assertEqual(job['next_page'], 2)

    def test_corrected_paused_job_is_requeued(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        with db() as c:
            c.execute("UPDATE jobs SET status='paused',next_page=2 WHERE id=?", (identity,))
        self.assertEqual(enqueue(self.book_id, 'content', 1, 3), identity)
        job = one('SELECT * FROM jobs WHERE id=?', (identity,))
        self.assertEqual((job['status'], job['next_page']), ('queued', 2))

    def test_one_page_yields_to_interactive_jobs(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', return_value=self.result()):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
        job = one('SELECT * FROM jobs WHERE id=?', (identity,))
        self.assertEqual((job['status'], job['next_page']), ('queued', 2))
        self.assertEqual(len(rows('SELECT * FROM processed_pages')), 1)

    def test_incomplete_page_is_deferred_and_remaining_pages_continue(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        unreadable = self.result()
        unreadable.update(complete=False, notes='题设跨页且图形无法辨认')
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', side_effect=[unreadable, self.result(2), self.result(3)]):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual([r['page'] for r in rows('SELECT page FROM processed_pages ORDER BY page')], [2, 3])
        self.assertEqual(len(rows('SELECT * FROM items')), 2)
        self.assertEqual(one('SELECT * FROM jobs')['status'], 'done')
        self.assertIn('1 页', one('SELECT * FROM jobs')['message'])
        self.assertNotIn('全书已识别', one('SELECT * FROM books')['status'])
        pending = deferred_pages()
        self.assertEqual((pending[0]['book_id'], pending[0]['page']), (self.book_id, 1))
        self.assertIn('图形无法辨认', pending[0]['reason'])
        initialize()
        self.assertEqual(deferred_pages(), pending)

    def test_bulk_rerun_leaves_deferred_page_until_explicit_single_page_retry(self):
        first = enqueue(self.book_id, 'content', 1, 3)
        defer_page(one('SELECT * FROM jobs WHERE id=?', (first,)), 1, '待一起核对')
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', side_effect=[self.result(2), self.result(3)]):
            process_job(one('SELECT * FROM jobs WHERE id=?', (first,)))
        again = enqueue(self.book_id, 'content', 1, 3)
        with patch('beike.recognition.call_codex') as call:
            process_job(one('SELECT * FROM jobs WHERE id=?', (again,)))
        call.assert_not_called()
        self.assertEqual(len(deferred_pages()), 1)
        retry = enqueue(self.book_id, 'content', 1, 1)
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', return_value=self.result()):
            process_job(one('SELECT * FROM jobs WHERE id=?', (retry,)))
        self.assertFalse(deferred_pages())
        self.assertEqual(len(rows('SELECT * FROM items')), 3)
        self.assertEqual(len(rows('SELECT * FROM processed_pages')), 3)
        self.assertEqual(one('SELECT * FROM books')['status'], '全书已识别 · 待校对')

    def test_failed_single_page_retry_keeps_one_persistent_review_entry(self):
        bad = self.result()
        bad.update(complete=False, notes='图形不清楚')
        for _ in range(2):
            identity = enqueue(self.book_id, 'content', 1, 1)
            with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', return_value=bad):
                process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual(len(deferred_pages()), 1)
        self.assertFalse(rows('SELECT * FROM processed_pages'))
        self.assertFalse(rows('SELECT * FROM items'))

    def test_unsafe_content_is_deferred_without_weakening_validation(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        bad = self.result()
        bad['items'][0]['latex'] = r'\input{private}'
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', return_value=bad):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
        self.assertEqual((one('SELECT * FROM jobs')['next_page'], one('SELECT * FROM jobs')['status']), (2, 'queued'))
        self.assertFalse(rows('SELECT * FROM items'))
        self.assertFalse(rows('SELECT * FROM processed_pages'))
        self.assertIn('不允许', deferred_pages()[0]['reason'])
        with self.assertRaises(ValueError):
            validate_fragment(bad['items'][0]['latex'])

    def test_provider_failures_never_skip_or_defer_page(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        for message in ['Codex 额度暂时不足', '请检查网络', '本批识别超时', '请先登录 Codex']:
            # Each simulated retry must be queued, as the worker's conditional claim requires.
            with db() as c:
                c.execute("UPDATE jobs SET status='queued' WHERE id=?", (identity,))
            with self.subTest(message=message), patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', side_effect=ValueError(message)):
                with self.assertRaisesRegex(ValueError, message):
                    process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
            self.assertEqual(one('SELECT * FROM jobs')['next_page'], 1)
            self.assertFalse(deferred_pages())
            self.assertFalse(rows('SELECT * FROM processed_pages'))

    def test_invalid_redraw_defers_whole_page_and_continues_remaining_pages(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        result = self.result(figure=True)
        bad = dict(complete=True, notes='', latex=result['items'][0]['latex'],
                   tikz=r'\begin{tikzpicture}\def\r{1.55}\draw (0,0) circle (\r);\end{tikzpicture}')
        crops = [{'index': 1, 'paths': [self.source]}]
        with patch('beike.recognition.render_page', return_value=self.source), \
             patch('beike.figure_detail.locate_crops', return_value=crops), \
             patch('beike.recognition.call_codex', side_effect=[result, bad, bad, self.result(2), self.result(3)]) as model, \
             patch('beike.recognition.review_if_enabled') as review:
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual(model.call_count, 5)
        self.assertEqual([call.args[2] for call in review.call_args_list], [2, 3])
        self.assertEqual([r['page'] for r in rows('SELECT page FROM processed_pages ORDER BY page')], [2, 3])
        self.assertEqual(len(rows('SELECT * FROM items')), 2)
        self.assertEqual(one('SELECT * FROM jobs')['status'], 'done')
        pending = deferred_pages()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['page'], 1)
        self.assertIn('插图代码纠正后仍未通过校验', pending[0]['reason'])

    def test_redraw_repair_network_error_preserves_current_page(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        result = self.result(figure=True)
        bad = dict(complete=True, notes='', latex=result['items'][0]['latex'], tikz=r'\def\r{1.55}')
        with patch('beike.recognition.render_page', return_value=self.source), \
             patch('beike.figure_detail.locate_crops', return_value=[{'index': 1, 'paths': [self.source]}]), \
             patch('beike.recognition.call_codex', side_effect=[result, bad, ValueError('请检查网络')]):
            with self.assertRaisesRegex(ValueError, '请检查网络'):
                process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
        self.assertEqual(one('SELECT * FROM jobs')['next_page'], 1)
        self.assertFalse(deferred_pages())
        self.assertFalse(rows('SELECT * FROM items'))
        self.assertFalse(rows('SELECT * FROM processed_pages'))

    def test_pause_during_unreadable_page_is_preserved(self):
        identity = enqueue(self.book_id, 'content', 1, 3)
        def result_after_pause(*args, **kwargs):
            with db() as c:
                c.execute("UPDATE jobs SET status='paused' WHERE id=?", (identity,))
            return {'complete': False, 'notes': '图形不清晰', 'items': []}
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', side_effect=result_after_pause):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
        self.assertEqual((one('SELECT * FROM jobs')['status'], one('SELECT * FROM jobs')['next_page']), ('paused', 2))
        self.assertEqual(len(deferred_pages()), 1)

    def test_final_unreadable_page_is_not_marked_processed(self):
        identity = enqueue(self.book_id, 'content', 3, 3)
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_codex', return_value={'complete': False, 'notes': '题干缺失', 'items': []}):
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)), one_batch=True)
        self.assertEqual((one('SELECT * FROM jobs')['status'], one('SELECT * FROM jobs')['next_page']), ('done', 4))
        self.assertFalse(rows('SELECT * FROM processed_pages'))
        self.assertEqual(deferred_pages()[0]['page'], 3)

    def test_defer_cannot_overwrite_processed_page_or_manual_changes(self):
        save_content(self.book, self.result(), 1, 1)
        with db() as c:
            c.execute("UPDATE items SET difficulty='难',review='已校对'")
        identity = enqueue(self.book_id, 'content', 1, 3)
        with self.assertRaises(ValueError):
            defer_page(one('SELECT * FROM jobs WHERE id=?', (identity,)), 1, '不应暂缓')
        self.assertFalse(deferred_pages())
        self.assertEqual(one('SELECT * FROM items')['review'], '已校对')
        self.assertEqual(one('SELECT * FROM items')['difficulty'], '难')


if __name__ == '__main__':
    unittest.main(verbosity=2)
