"""Import and folder regression tests; run only against an isolated QA library."""
import io
import json
import os
import socket
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer
import zipfile

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
import pymupdf
from beike.config import DATA
from beike.store import initialize, db, one, rows, get_setting, uid
from beike.library import import_pdf, render_page
from beike.materials import organization, save_folder, move_material, DEFAULT_FOLDERS, upload_records
from beike.documents import validate_document, reading_pdf
from beike.recognition import save_content, enqueue, process_job, MIXED_CONTENT_SCHEMA, CONTENT_SCHEMA
from beike import page_review
from beike.server import Handler, TOKEN


def word_bytes():
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('word/document.xml', '<document/>')
    return output.getvalue()


class MaterialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.source = DATA / ('专项训练-' + uid() + '.pdf')
        with pymupdf.open() as document:
            document.new_page()
            document.save(cls.source)

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
        self.book_id = import_pdf(self.source, 'mixed', '初中')
        self.book = one('SELECT * FROM books')
        self.item = dict(kind='knowledge', title='平方差公式', latex=r'$a^2-b^2=(a+b)(a-b)$',
                         tikz='', difficulty='简单', figure_required=False, notes='', page=1, source_number='1')

    def test_default_folder_create_move_persist_and_unfile(self):
        self.assertEqual(organization()['folders'], DEFAULT_FOLDERS)
        folder = save_folder({'name': '  九年级专项  '})
        before = rows('SELECT * FROM books'), rows('SELECT * FROM chapters')
        move_material(self.book_id, folder['id'])
        initialize()
        self.assertEqual(organization()['book_folders'][self.book_id], folder['id'])
        self.assertEqual(organization()['folders'][-1]['name'], '九年级专项')
        move_material(self.book_id, 'classic')
        self.assertEqual(organization()['book_folders'][self.book_id], 'classic')
        move_material(self.book_id, '')
        self.assertEqual(organization()['book_folders'][self.book_id], '')
        self.assertEqual(before, (rows('SELECT * FROM books'), rows('SELECT * FROM chapters')))

    def test_invalid_folder_operations_preserve_previous(self):
        save_folder({'name': '专项'})
        before = organization()
        for name in ('经典教案', ' 专项 ', '', 'a' * 41, 'bad\nname', None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save_folder({'name': name})
        for book, folder in ((self.book_id, 'missing'), ('missing', 'classic'), (self.book_id, None)):
            with self.assertRaises(ValueError):
                move_material(book, folder)
        self.assertEqual(before, organization())

    def test_mixed_results_have_distinct_kinds_and_retry_is_idempotent(self):
        result = {'complete': True, 'items': [self.item, dict(self.item, kind='exercise', title='求值', latex='计算 $19^2-1$。')]}
        save_content(self.book, result, 1, 1)
        save_content(self.book, result, 1, 1)
        self.assertEqual([item['kind'] for item in rows('SELECT * FROM items ORDER BY rowid')], ['knowledge', 'exercise'])
        self.assertEqual(len(rows('SELECT * FROM processed_pages')), 1)

    def test_missing_or_invalid_kind_rejects_entire_mixed_page(self):
        for bad_kind in (None, 'mixed', 'answer'):
            bad = dict(self.item, kind=bad_kind)
            if bad_kind is None:
                bad.pop('kind')
            with self.assertRaises(ValueError):
                save_content(self.book, {'complete': True, 'items': [self.item, bad]}, 1, 1)
            self.assertFalse(rows('SELECT * FROM items'))
            self.assertFalse(rows('SELECT * FROM processed_pages'))

    def test_mixed_job_uses_classification_schema_and_prompt(self):
        job = enqueue(self.book_id)
        with patch('beike.recognition.render_page', return_value=self.source), patch('beike.recognition.call_model', return_value={'complete': True, 'items': [self.item]}) as call:
            process_job(one('SELECT * FROM jobs WHERE id=?', (job,)))
        self.assertEqual(call.call_args.args[2], MIXED_CONTENT_SCHEMA)
        self.assertIn('kind=knowledge', call.call_args.args[0])
        self.assertNotIn('kind', CONTENT_SCHEMA['properties']['items']['items']['properties'])

    def test_mixed_page_review_preserves_types_in_draft_preview_and_commit(self):
        value = dict(book_id=self.book_id, page=1, revision=0, history=[], proposal=None,
                     items=[self.item, dict(self.item, kind='exercise')])
        saved = page_review.save_review(value)
        restored = page_review.load_review(self.book_id, 1)
        self.assertEqual([item['kind'] for item in restored['items']], ['knowledge', 'exercise'])
        self.assertEqual([item['kind'] for item in page_review.document_items(self.book, restored['items'])], ['knowledge', 'exercise'])
        page_review.commit_page(dict(value, revision=saved['revision'], confirmed=True))
        self.assertEqual([item['kind'] for item in rows('SELECT * FROM items ORDER BY rowid')], ['knowledge', 'exercise'])

    def test_single_kind_old_results_still_work(self):
        with db() as c:
            c.execute("UPDATE books SET kind='exercise'")
        item = dict(self.item)
        item.pop('kind')
        save_content(one('SELECT * FROM books'), {'complete': True, 'items': [item]}, 1, 1)
        self.assertEqual(one('SELECT * FROM items')['kind'], 'exercise')

    def test_word_format_validation_and_failed_conversion_no_book(self):
        path = DATA / 'invalid.docx'
        for content in (b'not a docx', b'%PDF-1.7'):
            path.write_bytes(content)
            with self.assertRaises(ValueError):
                validate_document(path)
        path.write_bytes(word_bytes())
        validate_document(path)
        with patch('beike.documents.subprocess.run') as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, '转换失败'):
                reading_pdf(path)
        self.assertEqual(len(rows('SELECT * FROM books')), 1)
        self.assertTrue(path.exists())


class MaterialApiTests(MaterialTests):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}/api/'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, route, value=None, raw=None, authorized=True):
        data = raw if raw is not None else json.dumps(value).encode() if value is not None else None
        headers = {'X-Beike-Token': TOKEN} if authorized else {}
        request = Request(self.base + route, data=data, headers=headers)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    def test_pdf_upload_to_folder_and_bootstrap(self):
        status, folder = self.request('folders', {'name': '上传分类'})
        self.assertEqual(status, 200)
        route = 'upload?' + urlencode(dict(filename='专项.PDF', title='专项', kind='mixed', stage='初中', folder_id=folder['id']))
        status, uploaded = self.request(route, raw=self.source.read_bytes())
        self.assertEqual(status, 200)
        with patch('beike.server.login_status', return_value={}):
            status, boot = self.request('bootstrap')
        book = next(b for b in boot['books'] if b['id'] == uploaded['id'])
        self.assertEqual((book['kind'], book['folder_id'], book['file_format']), ('mixed', folder['id'], 'pdf'))
        self.assertNotIn('path', book)
        status, _ = self.request('material/folder', {'book_id': book['id'], 'folder_id': 'classic'})
        self.assertEqual(status, 200)
        self.assertEqual(organization()['book_folders'][book['id']], 'classic')

    def test_word_upload_keeps_original_and_uses_pdf_for_reading(self):
        def convert(path):
            validate_document(path)
            pdf = path.with_suffix('.pdf')
            pdf.write_bytes(self.source.read_bytes())
            return pdf
        for extension, content in [('docx', word_bytes()), ('doc', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1test')]:
            with self.subTest(extension=extension), patch('beike.server.reading_pdf', side_effect=convert):
                route = 'upload?' + urlencode(dict(filename='教案.' + extension, title='经典教案', kind='mixed', stage='高中', folder_id='classic'))
                status, response = self.request(route, raw=content)
                self.assertEqual(status, 200)
                book = one('SELECT * FROM books WHERE id=?', (response['id'],))
                self.assertEqual(book['source'], 'pdf')
                self.assertTrue(book['path'].endswith('.pdf'))
                metadata = get_setting('document:' + book['id'])
                self.assertEqual(metadata['format'], extension)
                self.assertEqual(Path(metadata['original_path']).read_bytes(), content)
                self.assertTrue(render_page(book['id'], 1).exists())

    def test_bad_upload_and_unauthorized_writes_do_not_create_books(self):
        for args, content in [({'filename': 'x.exe'}, b'bad'), ({'filename': 'x.docx'}, b'%PDF-1.7'), ({'filename': 'x.pdf', 'folder_id': 'missing'}, self.source.read_bytes())]:
            query = dict(kind='mixed', stage='初中', **args)
            status, _ = self.request('upload?' + urlencode(query), raw=content)
            self.assertEqual(status, 400)
        status, _ = self.request('folders', {'name': 'forbidden'}, authorized=False)
        self.assertEqual(status, 403)
        self.assertEqual(len(rows('SELECT * FROM books')), 1)

    def test_stalled_upload_fails_and_next_upload_still_succeeds(self):
        route = '/api/upload?' + urlencode(dict(filename='stalled.pdf', kind='mixed', stage='初中'))
        headers = (f'POST {route} HTTP/1.0\r\nHost: 127.0.0.1:{self.server.server_port}\r\n'
                   f'X-Beike-Token: {TOKEN}\r\nContent-Length: 131072\r\n\r\n').encode()
        with patch.object(Handler, 'timeout', 0.2), socket.create_connection(
                ('127.0.0.1', self.server.server_port), timeout=3) as connection:
            connection.sendall(headers + b'%PDF-' + b' ' * 100)
            response = b''
            while chunk := connection.recv(4096):
                response += chunk
        self.assertIn(b'400 Bad Request', response)
        self.assertIn('上传等待超时', response.decode('utf-8'))
        self.assertEqual(upload_records()[0]['status'], 'failed')
        self.assertEqual(len(rows('SELECT * FROM books')), 1)
        status, result = self.request('upload?' + urlencode(dict(filename='good.pdf', kind='mixed', stage='初中')),
                                      raw=self.source.read_bytes())
        self.assertEqual(status, 200)
        self.assertTrue(result['job_id'])


if __name__ == '__main__':
    unittest.main()
