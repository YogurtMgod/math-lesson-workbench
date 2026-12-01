"""Evidence-based TOC recovery, using only a dedicated test library and mocked vision."""
import copy
import os
from pathlib import Path
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
import pymupdf
from beike import recognition
from beike.config import DATA
from beike.library import import_pdf, replace_chapters
from beike.models import validate_result
from beike.store import db, initialize, one, rows, get_setting, set_setting


class TocRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.source = DATA / '分卷页码测试.pdf'
        with pymupdf.open() as document:
            for _ in range(12):
                document.new_page()
            document.save(cls.source)

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
        self.book_id = import_pdf(self.source, 'exercise', '初中')
        self.book = one('SELECT * FROM books')
        self.initial = {
            'chapters': [{'title': '北京2024年试卷', 'start_page': 1, 'level': 1},
                         {'title': '上海2024年试卷', 'start_page': 148, 'level': 1}],
            'directory_status': 'found', 'page_number_kind': 'answer',
            'page_numbers_confirmed': False, 'notes': '目录是另册答案页码'}
        self.pages = [dict(page=p, page_kind='body' if 3 <= p <= 10 else 'other', starts=[])
                      for p in range(1, 13)]
        self.pages[0]['page_kind'] = 'directory'
        for page, index, evidence in [(3, 1, '北京2024年试卷；1-1'), (7, 2, '上海2024年试卷；2-1')]:
            self.pages[page - 1]['starts'] = [dict(chapter_index=index, evidence=evidence)]
        self.calls = []

    def job(self):
        identity = recognition.enqueue(self.book_id, 'toc', 1, 2)
        return one('SELECT * FROM jobs WHERE id=?', (identity,))

    def response(self, prompt, images, schema, folder, **kwargs):
        self.calls.append((schema, [int(p.stem.split('-')[-1]) for p in images], kwargs['config']))
        if schema == recognition.TOC_SCHEMA:
            return copy.deepcopy(self.initial)
        self.assertEqual(schema, recognition.TOC_SCAN_SCHEMA)
        pages = [copy.deepcopy(self.pages[int(p.stem.split('-')[-1]) - 1]) for p in images]
        result = {'pages': pages, 'notes': ''}
        validate_result(result, schema)
        return result

    def run_job(self, job, *, one_batch=False, response=None):
        with patch.object(recognition, 'render_page', side_effect=lambda book, page, scale: Path(f'page-{page}.png')), \
             patch.object(recognition, 'call_model', side_effect=response or self.response):
            recognition.process_job(one('SELECT * FROM jobs WHERE id=?', (job['id'],)), one_batch=one_batch)

    def item(self, page):
        result = {'complete': True, 'notes': '', 'items': [dict(page=page, title='原题', latex='计算 $1+1$。',
                  tikz='', difficulty='简单', figure_required=False, notes='已校对原题') ]}
        recognition.save_content(self.book, result, page, page)

    def test_answer_pages_recover_all_papers_and_reclassify_existing_items(self):
        self.item(3)
        self.item(8)
        before = {item['id']: item for item in rows('SELECT * FROM items')}
        processed = rows('SELECT * FROM processed_pages')
        job = self.job()
        self.run_job(job)
        chapters = rows('SELECT * FROM chapters ORDER BY position')
        self.assertEqual([(c['start_page'], c['end_page']) for c in chapters], [(3, 6), (7, 10)])
        self.assertEqual([c['title'] for c in chapters], [c['title'] for c in self.initial['chapters']])
        for item in rows('SELECT * FROM items'):
            expected = chapters[0 if item['source_page'] == 3 else 1]['id']
            self.assertEqual(item, dict(before[item['id']], chapter_id=expected))
        self.assertEqual(rows('SELECT * FROM processed_pages'), processed)
        self.item(9)
        self.assertEqual(one('SELECT chapter_id FROM items WHERE source_page=9')['chapter_id'], chapters[1]['id'])
        self.assertIsNone(get_setting(recognition._toc_scan_key(job)))
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))

    def test_automatic_import_recovery_resumes_then_transitions_to_content(self):
        identity = recognition.enqueue(self.book_id, 'import')
        job = one('SELECT * FROM jobs WHERE id=?', (identity,))
        self.run_job(job, one_batch=True)
        checkpoint = get_setting(recognition._toc_scan_key(job))
        self.assertTrue(checkpoint['auto_import'])
        self.assertEqual(checkpoint['next_page'], 9)
        recognition.control_job(identity, 'pause')
        initialize()
        self.assertEqual(get_setting(recognition._toc_scan_key(job)), checkpoint)
        recognition.control_job(identity, 'resume')
        self.run_job(job, one_batch=True)
        after = one('SELECT * FROM jobs')
        self.assertEqual((after['id'], after['kind'], after['status'], after['next_page']),
                         (identity, 'content', 'queued', 1))
        self.assertEqual([c['start_page'] for c in rows('SELECT * FROM chapters ORDER BY position')], [3, 7])
        self.assertEqual([pages for schema, pages, _ in self.calls if schema == recognition.TOC_SCAN_SCHEMA],
                         [list(range(1, 9)), list(range(9, 13))])
        self.assertIsNone(get_setting(recognition._toc_scan_key(job)))

    def test_automatic_unlocated_directory_falls_back_without_guessed_chapters(self):
        identity = recognition.enqueue(self.book_id, 'import')
        self.pages[6]['starts'] = []
        self.run_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual(one('SELECT kind FROM jobs')['kind'], 'content')
        self.assertEqual(one('SELECT toc_status FROM books')['toc_status'], '目录识别失败 · 按页导入')
        self.assertEqual(one('SELECT title FROM chapters')['title'], '全部内容')
        self.assertIn('尚未唯一定位', get_setting('toc-note:' + self.book_id))

    def test_special_page_kinds_override_an_incorrect_confirmed_flag(self):
        for kind in ('answer', 'per_paper', 'mixed'):
            with self.subTest(kind=kind):
                self.setUp()
                self.initial['page_number_kind'] = kind
                self.initial['page_numbers_confirmed'] = True
                self.initial['chapters'][1]['start_page'] = 6
                self.run_job(self.job())
                self.assertEqual([c['start_page'] for c in rows('SELECT * FROM chapters ORDER BY position')], [3, 7])
                self.assertEqual(len(self.calls), 3)

    def test_unconfirmed_normal_numbering_also_uses_body_titles(self):
        self.initial['page_number_kind'] = 'printed'
        self.run_job(self.job())
        self.assertEqual([c['start_page'] for c in rows('SELECT * FROM chapters ORDER BY position')], [3, 7])

    def test_batches_resume_with_original_model_without_rescanning(self):
        job = self.job()
        original = {'provider': 'codex', 'model': 'original'}
        set_setting('job-model:' + job['id'], original)
        before = rows('SELECT * FROM chapters')
        self.run_job(job, one_batch=True)
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertEqual(get_setting(recognition._toc_scan_key(job))['next_page'], 9)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'queued')
        set_setting('model-connection', {'provider': 'codex', 'model': 'changed'})
        self.run_job(job, one_batch=True)
        self.assertEqual([pages for schema, pages, _ in self.calls if schema == recognition.TOC_SCAN_SCHEMA],
                         [list(range(1, 9)), list(range(9, 13))])
        self.assertTrue(all(model == original for _, _, model in self.calls))
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')

    def test_provider_failure_keeps_checkpoint_and_existing_classification(self):
        job = self.job()
        before = rows('SELECT * FROM chapters')
        self.run_job(job, one_batch=True)
        checkpoint = get_setting(recognition._toc_scan_key(job))
        def failed(*args, **kwargs):
            raise ValueError('模型暂时不可用')
        with self.assertRaisesRegex(ValueError, '模型暂时不可用'):
            self.run_job(job, one_batch=True, response=failed)
        self.assertEqual(get_setting(recognition._toc_scan_key(job)), checkpoint)
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))
        with db() as c:
            c.execute("UPDATE jobs SET status='paused' WHERE id=?", (job['id'],))
        recognition.control_job(job['id'], 'resume')
        self.run_job(job)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')

    def test_unresolved_duplicate_reordered_or_unclear_pages_preserve_manual_toc(self):
        for failure in ('missing', 'duplicate', 'reordered', 'unclear', 'same_page'):
            with self.subTest(failure=failure):
                self.setUp()
                self.item(3)
                replace_chapters(self.book_id, [{'title': '人工分类', 'start_page': 1}], '手动校正')
                before = rows('SELECT * FROM chapters'), rows('SELECT * FROM items')
                if failure == 'missing':
                    self.pages[6]['starts'] = []
                elif failure == 'duplicate':
                    self.pages[7]['starts'] = copy.deepcopy(self.pages[6]['starts'])
                elif failure == 'reordered':
                    self.pages[2]['starts'][0]['chapter_index'] = 2
                    self.pages[6]['starts'][0]['chapter_index'] = 1
                elif failure == 'unclear':
                    self.pages[4]['page_kind'] = 'unclear'
                else:
                    self.pages[2]['starts'] += self.pages[6]['starts']
                    self.pages[6]['starts'] = []
                job = self.job()
                self.run_job(job)
                self.assertEqual((rows('SELECT * FROM chapters'), rows('SELECT * FROM items')), before)
                self.assertEqual(one("SELECT status FROM jobs WHERE kind='content'")['status'], 'queued')
                self.assertIn('目录尚未可靠定位', one('SELECT message FROM jobs WHERE id=?', (job['id'],))['message'])

    def test_paused_existing_content_is_not_resumed_or_duplicated(self):
        identity = recognition.enqueue(self.book_id)
        recognition.control_job(identity, 'pause')
        before = one('SELECT * FROM jobs WHERE id=?', (identity,))
        self.pages[6]['starts'] = []
        self.run_job(self.job())
        self.assertEqual(one('SELECT * FROM jobs WHERE id=?', (identity,)), before)
        self.assertEqual(len(rows("SELECT * FROM jobs WHERE kind='content'")), 1)

    def test_manual_update_between_batches_is_not_overwritten(self):
        job = self.job()
        self.run_job(job, one_batch=True)
        replace_chapters(self.book_id, [{'title': '最新手工分类', 'start_page': 1}], '手动校正')
        before = rows('SELECT * FROM chapters')
        self.run_job(job)
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertIn('保留最新分类', get_setting('toc-note:' + self.book_id))

    def test_invalid_scan_batch_is_not_checkpointed(self):
        for failure in ('omitted_page', 'duplicate_page', 'out_of_range', 'answer_heading', 'no_evidence'):
            with self.subTest(failure=failure):
                self.setUp()
                job = self.job()
                before = rows('SELECT * FROM chapters')
                def invalid(*args, **kwargs):
                    result = self.response(*args, **kwargs)
                    if args[2] == recognition.TOC_SCAN_SCHEMA:
                        if failure == 'omitted_page': result['pages'].pop()
                        elif failure == 'duplicate_page': result['pages'][-1]['page'] = 1
                        elif failure == 'out_of_range': result['pages'][-1]['page'] = 99
                        elif failure == 'answer_heading': result['pages'][2]['page_kind'] = 'answer'
                        else: result['pages'][2]['starts'][0]['evidence'] = ''
                    return result
                with self.assertRaises(ValueError):
                    self.run_job(job, response=invalid)
                self.assertEqual(get_setting(recognition._toc_scan_key(job))['next_page'], 1)
                self.assertEqual(rows('SELECT * FROM chapters'), before)

    def test_pause_during_scan_saves_batch_without_starting_content(self):
        job = self.job()
        def paused(*args, **kwargs):
            result = self.response(*args, **kwargs)
            if args[2] == recognition.TOC_SCAN_SCHEMA:
                recognition.control_job(job['id'], 'pause')
            return result
        self.run_job(job, response=paused)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'paused')
        self.assertEqual(get_setting(recognition._toc_scan_key(job))['next_page'], 9)
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))
        recognition.control_job(job['id'], 'resume')
        self.run_job(job)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')

    def test_deleted_scan_discards_late_results_and_clears_checkpoint(self):
        job = self.job()
        self.run_job(job, one_batch=True)
        before = rows('SELECT * FROM chapters')
        def deleted(*args, **kwargs):
            result = self.response(*args, **kwargs)
            recognition.delete_jobs([job['id']])
            return result
        self.run_job(job, response=deleted)
        self.assertIsNone(get_setting(recognition._toc_scan_key(job)))
        self.assertFalse(rows('SELECT * FROM jobs'))
        self.assertEqual(rows('SELECT * FROM chapters'), before)

    def test_blurry_directory_does_not_become_no_directory(self):
        self.initial.update(directory_status='unclear', chapters=[])
        before = rows('SELECT * FROM chapters')
        with self.assertRaisesRegex(ValueError, '无法辨认'):
            self.run_job(self.job())
        self.assertEqual(rows('SELECT * FROM chapters'), before)
        self.assertFalse(rows("SELECT * FROM jobs WHERE kind='content'"))

    def test_confirmed_regular_directory_skips_recovery(self):
        self.initial.update(page_number_kind='pdf', page_numbers_confirmed=True)
        self.initial['chapters'][0]['start_page'] = 3
        self.initial['chapters'][1]['start_page'] = 7
        self.run_job(self.job())
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(one('SELECT toc_status FROM books')['toc_status'], 'AI 目录 · 可校正')

    def test_parent_and_child_can_start_on_the_same_pdf_page(self):
        self.initial['chapters'] = [{'title': '第一章', 'start_page': 0, 'level': 1},
                                    {'title': '第一节', 'start_page': 0, 'level': 2}]
        self.pages[2]['starts'] += self.pages[6]['starts']
        self.pages[6]['starts'] = []
        self.run_job(self.job())
        self.assertEqual([(c['start_page'], c['end_page'], c['level']) for c in rows('SELECT * FROM chapters ORDER BY position')],
                         [(3, 10, 1), (3, 10, 2)])


if __name__ == '__main__':
    unittest.main()
