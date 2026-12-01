"""Permanent deletion and upload boundaries, using only isolated QA data."""
import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
import pymupdf
from beike.config import DATA
from beike.store import initialize, db, rows, one, uid, get_setting, set_setting
from beike.library import import_pdf, discover
from beike.materials import trash_material, restore_material, ACTIVE_JOBS, organization, removed_source_key
from beike.material_delete import delete_material, _owned_path
from beike.recognition import enqueue, pause_all, save_content, delete_job
from beike.server import Handler, save_draft
from beike.documents import MAX_UPLOAD_BYTES
from beike import visual_review


class PermanentDeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
        self.path = DATA / 'uploads' / (uid() + '.pdf')
        with pymupdf.open() as document:
            document.new_page()
            document.save(self.path)
        self.book_id = import_pdf(self.path, 'exercise', '初中')
        self.book = one('SELECT * FROM books')
        set_setting('document:' + self.book_id, {'format': 'pdf', 'original_path': str(self.path)})

    def test_confirmation_and_trash_required(self):
        with self.assertRaisesRegex(ValueError, '确认'):
            delete_material(self.book_id)
        with self.assertRaisesRegex(ValueError, '回收站'):
            delete_material(self.book_id, True)
        self.assertTrue(self.path.exists())

    def test_purge_original_pdf_jobs_content_draft_and_records_preserves_other_data(self):
        original = self.path.with_suffix('.docx')
        original.write_bytes(b'QA word original')
        set_setting('document:' + self.book_id, {'format': 'docx', 'original_path': str(original)})
        item = {'page': 1, 'title': '求值', 'latex': '计算 $1+1$。', 'tikz': '',
                'difficulty': '简单', 'figure_required': False, 'notes': ''}
        save_content(self.book, {'complete': True, 'items': [item]}, 1, 1)
        save_draft({'ids': [one('SELECT id FROM items')['id']]})
        identity = enqueue(self.book_id)
        pause_all()
        delete_job(identity)
        job_dir = DATA / 'jobs' / identity
        job_dir.mkdir()
        (job_dir / 'result.json').write_text('{}')
        preview = DATA / 'previews' / (self.book_id + '-1-2.png')
        preview.write_bytes(b'QA preview')
        export = DATA / 'exports' / (uid() + '.tex')
        export.write_text('historical lesson')
        unrelated = DATA / 'uploads' / (uid() + '.pdf')
        unrelated.write_bytes(b'unrelated')
        for prefix in ('deferred-page:', 'page-review:', 'visual-review:', 'toc-scan:'):
            set_setting(prefix + self.book_id + ':1', {'book_id': self.book_id})
        set_setting('upload-record:qa', {'book_id': self.book_id})
        set_setting('unrelated-setting', {'keep': True})
        trash_material(self.book_id)
        delete_material(self.book_id, True)
        for path in (self.path, original, job_dir, preview):
            self.assertFalse(path.exists(), str(path))
        for table in ('books', 'items', 'chapters', 'jobs', 'processed_pages'):
            self.assertFalse(rows('SELECT * FROM ' + table), table)
        self.assertFalse(get_setting('draft')['ids'])
        self.assertNotIn('计算 $1+1$', (DATA / 'current.tex').read_text(encoding='utf-8'))
        self.assertNotIn(self.book_id, organization()['book_folders'])
        self.assertFalse(get_setting('job-model:' + identity))
        self.assertFalse(get_setting('upload-record:qa'))
        self.assertFalse(get_setting('page-review:' + self.book_id + ':1'))
        self.assertFalse(get_setting('toc-scan:' + self.book_id + ':1'))
        self.assertTrue(get_setting('unrelated-setting')['keep'])
        self.assertTrue(export.exists())
        self.assertTrue(unrelated.exists())
        with db() as c:
            self.assertFalse(c.execute('PRAGMA foreign_key_check').fetchall())

    def test_running_and_model_review_guard(self):
        identity = enqueue(self.book_id)
        pause_all()
        trash_material(self.book_id)
        for status in ('queued', 'running'):
            with db() as c:
                c.execute('UPDATE jobs SET status=?', (status,))
            with self.assertRaisesRegex(ValueError, '暂停'):
                delete_material(self.book_id, True)
        pause_all()
        ACTIVE_JOBS[identity] = self.book_id
        try:
            with self.assertRaisesRegex(ValueError, '保存'):
                delete_material(self.book_id, True)
        finally:
            ACTIVE_JOBS.pop(identity)
        set_setting(visual_review.SETTING + identity, {'enabled': True})
        with self.assertRaisesRegex(ValueError, '模型校对'):
            delete_material(self.book_id, True)
        self.assertTrue(self.path.exists())

    def test_external_original_is_rejected_before_any_deletion(self):
        outside = DATA / ('outside-' + uid() + '.docx')
        outside.write_bytes(b'protected')
        set_setting('document:' + self.book_id, {'original_path': str(outside)})
        trash_material(self.book_id)
        with self.assertRaisesRegex(ValueError, '位置异常'):
            delete_material(self.book_id, True)
        self.assertTrue(outside.exists())
        self.assertTrue(self.path.exists())
        self.assertFalse(get_setting('trash:' + self.book_id).get('purging'))

    def test_cleanup_failure_keeps_retryable_trash_and_blocks_restore(self):
        trash_material(self.book_id)
        with patch('beike.material_delete.Path.unlink', side_effect=PermissionError('QA locked file')):
            with self.assertRaisesRegex(ValueError, '重试彻底删除'):
                delete_material(self.book_id, True)
        self.assertTrue(get_setting('trash:' + self.book_id)['purging'])
        with self.assertRaisesRegex(ValueError, '不能恢复'):
            restore_material(self.book_id)
        delete_material(self.book_id, True)
        self.assertFalse(self.path.exists())

    def test_bundled_source_preserved_and_not_rediscovered(self):
        root = DATA / ('sources-' + uid())
        folder = root / '习题书籍'
        folder.mkdir(parents=True)
        source = folder / '原书.pdf'
        source.write_bytes(self.path.read_bytes())
        identity = import_pdf(source, 'exercise', '初中')
        trash_material(identity)
        delete_material(identity, True)
        self.assertTrue(source.exists())
        self.assertTrue(get_setting(removed_source_key(source)))
        with patch('beike.library.PROJECT', root):
            self.assertFalse(discover())

    def test_directory_escape_and_shared_source_are_rejected(self):
        with self.assertRaises(ValueError):
            _owned_path(DATA / 'jobs', DATA / 'jobs')
        with self.assertRaises(ValueError):
            _owned_path(DATA / 'jobs' / 'nested' / '..', DATA / 'jobs')
        with self.assertRaises(ValueError):
            _owned_path(DATA / 'jobs' / '..' / 'exports', DATA / 'jobs')
        other = self.path.with_name(uid() + '.pdf')
        other.write_bytes(self.path.read_bytes())
        other_id = import_pdf(other, 'exercise', '初中')
        set_setting('document:' + other_id, {'original_path': str(self.path)})
        trash_material(self.book_id)
        with self.assertRaisesRegex(ValueError, '其他资料'):
            delete_material(self.book_id, True)
        self.assertTrue(self.path.exists())

    def test_stale_review_request_cannot_recreate_a_deleted_page_draft(self):
        from beike.page_review import save_review
        def delete_during_validation(value):
            trash_material(self.book_id)
            delete_material(self.book_id, True)
            return {'items': []}
        with patch('beike.page_review.checked_draft', side_effect=delete_during_validation):
            with self.assertRaisesRegex(ValueError, '资料不存在'):
                save_review({'book_id': self.book_id, 'page': 1, 'revision': 0})
        self.assertFalse(get_setting('page-review:' + self.book_id + ':1'))

    def test_upload_2gb_boundary_without_allocating_large_file(self):
        self.assertEqual(MAX_UPLOAD_BYTES, 2147483648)
        for size in (1, 1536 * 1024 * 1024 + 1, MAX_UPLOAD_BYTES):
            handler = SimpleNamespace(headers={'Content-Length': str(size)}, rfile=io.BytesIO())
            # The next validation proves the size was accepted, without creating a 2 GB file.
            with self.assertRaisesRegex(ValueError, '分类和学段'):
                Handler.upload(handler, {})
        for size in (0, -1, MAX_UPLOAD_BYTES + 1):
            handler = SimpleNamespace(headers={'Content-Length': str(size)}, rfile=io.BytesIO())
            with self.assertRaisesRegex(ValueError, '2 GB'):
                Handler.upload(handler, {})


if __name__ == '__main__':
    unittest.main()
