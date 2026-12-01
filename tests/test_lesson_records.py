"""Lesson history mutations against a dedicated QA library, never user records."""
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
from beike.config import DATA
from beike.server import Handler, TOKEN, lesson_filename
from beike.store import db, initialize, one, rows, set_setting, uid


class LessonRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute('INSERT INTO books VALUES(?,?,?,?,?,?,?,?,?,?)',
                      ('book', '原书', 'exercise', '初中', str(DATA / 'source.pdf'), 1, 'pdf', '待识别', '待识别', 1))
            c.execute('INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      ('item', 'book', None, 'exercise', '计算', '计算 $1+1$。', '', '简单', '自动', '已校对', 0, 1, '1', '', 1))
            c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)',
                      ('job', 'book', 'content', 1, 1, 1, 'paused', '等待继续', 1))
            c.execute('INSERT INTO processed_pages VALUES(?,?)', ('book', 1))
        set_setting('draft', {'title': '当前教案', 'ids': ['item'], 'spacing': True})
        (DATA / 'current.tex').write_text('current draft', encoding='utf-8')
        self.ids = [uid(), uid()]
        self.files = {DATA / 'current.tex': b'current draft'}
        for index, identity in enumerate(self.ids):
            folder = DATA / 'exports' / identity
            folder.mkdir()
            for name, data in [('lesson.tex', b'original tex'), ('lesson.pdf', b'original pdf'), ('sources.json', b'{}')]:
                path = folder / name
                path.write_bytes(data)
                self.files[path] = data
            with db() as c:
                c.execute('INSERT INTO lessons VALUES(?,?,?,?,?,?)',
                          (identity, '教案' + str(index), str(folder / 'lesson.tex'), str(folder / 'lesson.pdf') if index == 0 else None, 1, index + 1))
        self.unrelated = {table: rows('SELECT * FROM ' + table) for table in
                          ('books', 'items', 'jobs', 'processed_pages', 'settings', 'chapters')}

    def request(self, route, value=None, authorized=True, origin=None):
        headers = {'Content-Type': 'application/json'}
        if authorized:
            headers['X-Beike-Token'] = TOKEN
        if origin:
            headers['Origin'] = origin
        request = Request(self.base + '/api/' + route,
                          data=json.dumps(value).encode() if value is not None else None, headers=headers)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    def assert_preserved(self):
        for table, before in self.unrelated.items():
            self.assertEqual(rows('SELECT * FROM ' + table), before)
        for path, content in self.files.items():
            self.assertEqual(path.read_bytes(), content)

    def test_rename_persists_and_keeps_files_draft_and_other_records(self):
        before = rows('SELECT * FROM lessons ORDER BY id')
        status, result = self.request('lessons/rename', {'id': self.ids[0], 'title': '  二次函数复习 / A  '})
        self.assertEqual(status, 200)
        self.assertEqual(result, {'id': self.ids[0], 'title': '二次函数复习 / A'})
        expected = [dict(row, title=result['title']) if row['id'] == self.ids[0] else row for row in before]
        self.assertEqual(rows('SELECT * FROM lessons ORDER BY id'), expected)
        with patch('beike.server.login_status', return_value={}):
            status, bootstrap = self.request('bootstrap')
        self.assertEqual(status, 200)
        self.assertTrue(bootstrap['lesson_management'])
        self.assertEqual(next(row for row in bootstrap['lessons'] if row['id'] == self.ids[0])['title'], result['title'])
        self.assert_preserved()

    def test_invalid_names_do_not_change_records(self):
        before = rows('SELECT * FROM lessons')
        for title in (None, '', '   ', 42, [], {}, '长' * 201, '新\n名称', '新\t名称', '新\x00名称', '新\x7f名称'):
            with self.subTest(title=title):
                self.assertEqual(self.request('lessons/rename', {'id': self.ids[0], 'title': title})[0], 400)
                self.assertEqual(rows('SELECT * FROM lessons'), before)

    def test_download_and_pdf_viewer_use_current_lesson_title(self):
        for title in ('教案0', '二次函数复习 A（提高）'):
            self.assertEqual(self.request('lessons/rename', {'id': self.ids[0], 'title': title})[0], 200)
            for suffix in ('.tex', '.pdf'):
                for query, disposition in (('?download=1', 'attachment'), ('', 'inline')):
                    with self.subTest(title=title, suffix=suffix, disposition=disposition):
                        with urlopen(self.base + '/files/exports/' + self.ids[0] + '/lesson' + suffix + query) as response:
                            header = response.headers['Content-Disposition']
                            self.assertTrue(header.startswith(disposition + ';'))
                            self.assertIn("filename*=UTF-8''" + quote(title + suffix, safe=''), header)
                            self.assertEqual(response.read(), b'original ' + suffix[1:].encode())
        self.assert_preserved()

    def test_download_filename_handles_windows_characters_and_empty_titles(self):
        for title, expected in [('二次函数 / A:B?*"<>|\\', '二次函数 _ A_B_______'),
                                ('  复习 讲义...  ', '复习 讲义'), (' . ', '数学教案'), ('', '数学教案'),
                                ('CON', '_CON'), ('lpt1.复习', '_lpt1.复习'), ('一\r\n二\x00', '一__二_')]:
            with self.subTest(title=title):
                for suffix in ('.tex', '.pdf'):
                    self.assertEqual(lesson_filename(title, suffix), expected + suffix)
        self.request('lessons/rename', {'id': self.ids[0], 'title': '二次函数 / A:B?'})
        with urlopen(self.base + '/files/exports/' + self.ids[0] + '/lesson.pdf?download=1') as response:
            self.assertIn("filename*=UTF-8''" + quote('二次函数 _ A_B_.pdf', safe=''), response.headers['Content-Disposition'])
            self.assertEqual(response.read(), b'original pdf')
        self.assert_preserved()

    def test_reordered_selection_survives_reload_and_export(self):
        with db() as c:
            for identity, kind in [('k1', 'knowledge'), ('k2', 'knowledge'), ('e1', 'exercise'), ('e2', 'exercise')]:
                c.execute('INSERT INTO items SELECT ?,book_id,chapter_id,?,?,?,tikz,difficulty,difficulty_source,'
                          'review,figure_required,source_page,?,notes,created FROM items WHERE id=?',
                          (identity, kind, identity, '内容 ' + identity, identity, 'item'))
        ids = ['e2', 'k2', 'e1', 'k1']
        value = {'title': '排序后的教案', 'ids': ids, 'spacing': False}
        self.assertEqual(self.request('draft', value)[0], 200)
        status, saved = self.request('draft')
        self.assertEqual(status, 200)
        self.assertEqual(saved['draft'], value)
        self.assertEqual([item['id'] for item in saved['items']], ids)
        positions = [saved['tex'].index('% source-id: ' + identity + ';') for identity in ['k2', 'k1', 'e2', 'e1']]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual((DATA / 'current.tex').read_text(encoding='utf-8'), saved['tex'])
        with patch('beike.server.compile_tex', side_effect=ValueError('QA: PDF unavailable')):
            status, exported = self.request('export', value)
        self.assertEqual(status, 200)
        with urlopen(self.base + exported['tex'] + '?download=1') as response:
            self.assertIn("filename*=UTF-8''" + quote(value['title'] + '.tex', safe=''), response.headers['Content-Disposition'])
            self.assertEqual(response.read().decode('utf-8').replace('\r\n', '\n'), saved['tex'])

    def test_limit_same_name_and_duplicate_names_are_supported(self):
        for title in ('长' * 200, '教案1', '教案1'):
            self.assertEqual(self.request('lessons/rename', {'id': self.ids[0], 'title': title})[0], 200)
            self.assertEqual(one('SELECT title FROM lessons WHERE id=?', (self.ids[0],))['title'], title)
        self.assert_preserved()

    def test_delete_only_removes_selected_record_and_disappears_on_reload(self):
        other = one('SELECT * FROM lessons WHERE id=?', (self.ids[1],))
        self.assertEqual(self.request('lessons/delete', {'id': self.ids[0], 'confirmed': True})[0], 200)
        self.assertEqual(rows('SELECT * FROM lessons'), [other])
        with patch('beike.server.login_status', return_value={}):
            status, bootstrap = self.request('bootstrap')
        self.assertEqual(status, 200)
        self.assertEqual(bootstrap['lessons'], [other])
        with urlopen(self.base + '/files/exports/' + self.ids[0] + '/lesson.tex?download=1') as response:
            self.assertEqual(response.read(), b'original tex')
        self.assert_preserved()

    def test_delete_requires_explicit_boolean_confirmation(self):
        before = rows('SELECT * FROM lessons')
        for confirmed in (None, False, 'true', 1):
            self.assertEqual(self.request('lessons/delete', {'id': self.ids[0], 'confirmed': confirmed})[0], 400)
        self.assertEqual(rows('SELECT * FROM lessons'), before)
        self.assert_preserved()

    def test_missing_invalid_and_stale_ids_cannot_mutate_other_records(self):
        before = rows('SELECT * FROM lessons')
        for identity in (None, '', [], {}, 1, 'missing', "' OR 1=1 --"):
            for route in ('lessons/rename', 'lessons/delete'):
                with self.subTest(identity=identity, route=route):
                    self.assertEqual(self.request(route, {'id': identity, 'title': '新名称', 'confirmed': True})[0], 400)
                    self.assertEqual(rows('SELECT * FROM lessons'), before)
        self.request('lessons/delete', {'id': self.ids[0], 'confirmed': True})
        self.assertEqual(self.request('lessons/rename', {'id': self.ids[0], 'title': '已删除记录'})[0], 400)
        self.assertEqual(self.request('lessons/delete', {'id': self.ids[0], 'confirmed': True})[0], 400)
        self.assertEqual(len(rows('SELECT * FROM lessons')), 1)

    def test_mutations_require_local_origin_and_request_token(self):
        before = rows('SELECT * FROM lessons')
        for route in ('lessons/rename', 'lessons/delete'):
            value = {'id': self.ids[0], 'title': '禁止修改', 'confirmed': True}
            self.assertEqual(self.request(route, value, authorized=False)[0], 403)
            self.assertEqual(self.request(route, value, origin='https://example.com')[0], 403)
        self.assertEqual(rows('SELECT * FROM lessons'), before)
        self.assert_preserved()

    def test_tex_only_export_can_be_renamed_and_deleted(self):
        with patch('beike.server.compile_tex', side_effect=ValueError('QA: PDF unavailable')):
            status, result = self.request('export', {'title': '测试导出', 'ids': ['item'], 'spacing': True})
        self.assertEqual(status, 200)
        self.assertIsNone(result['pdf'])
        identity = result['id']
        tex = (DATA / 'exports' / identity / 'lesson.tex').read_bytes()
        self.assertEqual(self.request('lessons/rename', {'id': identity, 'title': '仅源码教案'})[0], 200)
        self.assertEqual(self.request('lessons/delete', {'id': identity, 'confirmed': True})[0], 200)
        self.assertEqual((DATA / 'exports' / identity / 'lesson.tex').read_bytes(), tex)
        self.assertEqual(len(rows('SELECT * FROM lessons')), 2)


if __name__ == '__main__':
    unittest.main()
