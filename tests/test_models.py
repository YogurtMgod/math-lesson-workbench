"""API transport, credential isolation, and resumable job routing."""
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Tests must never use the live library'
from beike import models
from beike.store import initialize, db, get_setting, set_setting, one
from beike.recognition import enqueue, process_job, call_model
from beike.server import Handler
from beike.config import DATA


class ApiHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((self.path, request, self.headers.get('Authorization')))
        code, value = self.server.responses.pop(0) if self.server.responses else self.server.response
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        if code == 302:
            self.send_header('Location', f'http://127.0.0.1:{self.server.server_port}/redirect-target')
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), ApiHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute("INSERT INTO books(id,title,kind,stage,path,pages,source,created) VALUES('book','测试书','exercise','初中','unused.pdf',2,'pdf',0)")
        self.server.requests = []
        self.server.responses = []
        self.key = 'test-only-not-a-real-api-key'
        self.value = dict(models.DEFAULT, provider='api', base_url=f'http://127.0.0.1:{self.server.server_port}', api_key=self.key)
        self.config = models.checked_settings(self.value)
        self.schema = {'type': 'object', 'properties': {'color': {'type': 'string'}}, 'required': ['color'], 'additionalProperties': False}
        self.server.response = (200, self.response())

    def response(self, result=None):
        return {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(result or {'color': 'red'})}]}]}

    def test_credentials_encrypted_and_public_bootstrap_redacted(self):
        public = models.save_settings(self.value)
        self.assertTrue(public['has_key'])
        self.assertNotIn(self.key, json.dumps(get_setting(models.SETTING)))
        self.assertNotIn('encrypted_key', public)
        decoded = models._crypt(__import__('base64').b64decode(models.settings()['encrypted_key']), decrypt=True).decode()
        self.assertEqual(decoded, self.key)
        enqueue('book')
        handler = object.__new__(Handler)
        handler.path = '/api/bootstrap'
        with patch.object(handler, 'send_json') as send, patch('beike.server.login_status', return_value={'logged_in': True}):
            handler.get_route()
        text = json.dumps(send.call_args.args[0])
        self.assertNotIn(self.key, text)
        self.assertNotIn('encrypted_key', text)
        self.assertIn('API', send.call_args.args[0]['jobs'][0]['provider_label'])

    def test_blank_preserves_key_but_changed_endpoint_does_not(self):
        models.save_settings(self.value)
        previous = models.settings()
        models.save_settings(dict(models.public_settings(), api_key=''))
        self.assertEqual(models.settings()['encrypted_key'], previous['encrypted_key'])
        with self.assertRaisesRegex(ValueError, '重新填写'):
            models.save_settings(dict(models.public_settings(), base_url='https://other.example/v1'))
        self.assertEqual(models.settings(), previous)
        result = models.save_settings(dict(models.public_settings(), provider='codex', clear_key=True))
        self.assertFalse(result['has_key'])

    def test_unsafe_urls_rejected_without_a_request(self):
        for url in ('http://remote.example/v1', 'https://fixture:x@example.com/v1',
                    'https://example.com/v1?key=secret', 'https://example.com/v1#secret',
                    'https://example.com/v1/responses', 'https://example.com/v1/chat/completions'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                models.checked_settings(dict(self.value, base_url=url))
        self.assertEqual(self.server.requests, [])

    def test_responses_image_and_schema_transport(self):
        result = models.test_connection(self.value)
        self.assertTrue(result['ok'])
        path, payload, auth = self.server.requests[0]
        self.assertEqual(path, '/responses')
        self.assertEqual(auth, 'Bearer ' + self.key)
        self.assertFalse(payload['store'])
        self.assertTrue(payload['text']['format']['strict'])
        self.assertTrue(payload['input'][0]['content'][1]['image_url'].startswith('data:image/png;base64,'))
        self.assertEqual(models.public_settings()['provider'], 'codex')

    def test_chat_protocol_and_json_object(self):
        self.server.response = (200, {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"color":"red"}'}}]})
        result = models.test_connection(dict(self.value, protocol='chat', output_format='json_object'))
        self.assertTrue(result['ok'])
        path, payload, _ = self.server.requests[0]
        self.assertEqual(path, '/chat/completions')
        self.assertEqual(payload['response_format'], {'type': 'json_object'})
        self.assertEqual(payload['messages'][0]['content'][1]['type'], 'image_url')

    def test_truncated_refused_invalid_and_wrong_image_results_fail(self):
        cases = [dict(self.response(), status='incomplete'),
                 self.response({'color': 1}), self.response({'color': 'red', 'extra': 1}),
                 {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'refusal'}]}]},
                 self.response({'color': 'blue'}), []]
        for response in cases:
            self.server.response = (200, response)
            with self.subTest(response=response), self.assertRaises(ValueError):
                models.test_connection(self.value)

    def test_http_errors_never_expose_provider_body_or_key(self):
        for code in (301, 302, 400, 401, 403, 404, 429, 500):
            self.server.response = (code, {'error': 'secret echo ' + self.key})
            before = len(self.server.requests)
            with self.subTest(code=code), self.assertRaises(ValueError) as caught:
                models.test_connection(self.value)
            self.assertNotIn(self.key, str(caught.exception))
            self.assertIn(str(code), str(caught.exception))
            self.assertEqual(len(self.server.requests), before + 1)

    def test_legacy_jobs_stay_codex_and_new_jobs_pin_config(self):
        legacy = enqueue('book')
        with db() as c:
            c.execute('DELETE FROM settings WHERE key=?', ('job-model:' + legacy,))
        models.save_settings(self.value)
        self.assertEqual(models.job_settings(legacy), {'provider': 'codex'})
        new = enqueue('book', start=2, end=2)
        original = models.job_settings(new)
        models.save_settings(dict(models.public_settings(), provider='codex', model='different-model'))
        self.assertEqual(models.job_settings(new), original)
        self.assertEqual(enqueue('book', start=2, end=2), new)
        self.assertEqual(models.job_settings(new)['model'], self.value['model'])

    def test_api_failure_keeps_cursor_and_items(self):
        models.save_settings(self.value)
        job_id = enqueue('book')
        self.server.response = (429, {'error': self.key})
        with patch('beike.recognition.render_page', return_value=b'fake-image'), self.assertRaisesRegex(ValueError, '额度'):
            process_job(one('SELECT * FROM jobs WHERE id=?', (job_id,)), one_batch=True)
        self.assertEqual(one('SELECT * FROM jobs')['next_page'], 1)
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 0)
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)

    def test_api_page_is_saved_once_and_resume_skips_it(self):
        models.save_settings(self.value)
        job_id = enqueue('book', start=1, end=1)
        result = {'complete': True, 'notes': '', 'items': [{'title': '三角形', 'page': 1, 'source_number': '1',
                  'latex': '求三角形面积。', 'tikz': '', 'difficulty': '简单', 'figure_required': False, 'notes': ''}]}
        self.server.response = (200, self.response(result))
        with patch('beike.recognition.render_page', return_value=b'fake-image'):
            process_job(one('SELECT * FROM jobs WHERE id=?', (job_id,)), one_batch=True)
            again = enqueue('book', start=1, end=1)
            process_job(one('SELECT * FROM jobs WHERE id=?', (again,)), one_batch=True)
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 1)
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 1)
        self.assertEqual(len(self.server.requests), 1)

    def test_dispatch_does_not_silently_fallback(self):
        with patch('beike.recognition.call_codex') as codex, patch('beike.recognition.call_api', side_effect=ValueError('API failure')) as api:
            with self.assertRaisesRegex(ValueError, 'API failure'):
                call_model('prompt', [], self.schema, DATA, config=self.config)
            codex.assert_not_called()
            api.assert_called_once()
            call_model('prompt', [], self.schema, DATA, config={'provider': 'codex'})
            codex.assert_called_once()

    def test_strict_types_reject_boolean_as_page(self):
        with self.assertRaises(ValueError):
            models.validate_result(True, {'type': 'integer'})

    def test_guide_and_schema_examples_cover_each_api_task(self):
        from beike.recognition import TOC_SCHEMA, CONTENT_SCHEMA, MIXED_CONTENT_SCHEMA
        from beike.assistant import EDIT_SCHEMA
        from beike.page_review import PAGE_SCHEMA, MIXED_PAGE_SCHEMA
        for schema in (self.schema, TOC_SCHEMA, CONTENT_SCHEMA, MIXED_CONTENT_SCHEMA, EDIT_SCHEMA, PAGE_SCHEMA, MIXED_PAGE_SCHEMA):
            with self.subTest(fields=list(schema['properties'])):
                example = models._schema_example(schema)
                models.validate_result(json.loads(json.dumps(example)), schema)
                instruction = models._api_instruction('只处理目标页。', schema)
                self.assertIn('你没有此前导入书籍的对话记忆', instruction)
                self.assertIn('只处理目标页。', instruction)
                self.assertIn('不把答案填入题目空格', instruction)
                self.assertIn(json.dumps(schema, ensure_ascii=False), instruction)
                self.assertIn(json.dumps(example, ensure_ascii=False), instruction)

    def test_format_error_identifies_path_without_echoing_values(self):
        from beike.recognition import MIXED_CONTENT_SCHEMA
        example = models._schema_example(MIXED_CONTENT_SCHEMA)
        cases = [('page', '4', 'integer，实际为 string'),
                 ('figure_required', 0, 'boolean，实际为 integer'),
                 ('tikz', None, 'string，实际为 null'),
                 ('difficulty', '中等', '取值不符合要求'),
                 ('kind', self.key, '取值不符合要求')]
        for field, value, detail in cases:
            with self.subTest(field=field):
                result = json.loads(json.dumps(example))
                result['items'][0][field] = value
                with self.assertRaises(ValueError) as caught:
                    models.validate_result(result, MIXED_CONTENT_SCHEMA)
                self.assertIn('$.items[0].' + field, str(caught.exception))
                self.assertIn(detail, str(caught.exception))
                self.assertNotIn(self.key, str(caught.exception))
        with self.assertRaisesRegex(ValueError, r'缺少必要字段 \$.color'):
            models.validate_result({}, self.schema)
        with self.assertRaises(ValueError) as caught:
            models.validate_result({'color': 'red', self.key: self.key}, self.schema)
        self.assertNotIn(self.key, str(caught.exception))

    def test_format_feedback_retries_once_in_both_protocols(self):
        for protocol in ('responses', 'chat'):
            with self.subTest(protocol=protocol):
                self.server.requests = []
                def envelope(value):
                    if protocol == 'responses':
                        return self.response(value)
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(value)}}]}
                self.server.responses = [(200, envelope({'color': 1})), (200, envelope({'color': 'red'}))]
                result = models.call_api('Read image.', [b'image'], self.schema, None,
                                         config=dict(self.config, protocol=protocol))
                self.assertEqual(result, {'color': 'red'})
                self.assertEqual(len(self.server.requests), 2)
                messages_key = 'input' if protocol == 'responses' else 'messages'
                first = self.server.requests[0][1][messages_key][0]['content']
                second = self.server.requests[1][1][messages_key][0]['content']
                self.assertIn('数学备课工作台', first[0]['text'])
                self.assertNotIn('## 格式纠正（仅此一次）', first[0]['text'])
                self.assertIn('$.color', second[0]['text'])
                self.assertIn('需要 string，实际为 integer', second[0]['text'])
                self.assertEqual(first[1:], second[1:])

    def test_persistent_format_failure_defers_page_without_publishing_invalid_content(self):
        models.save_settings(self.value)
        job_id = enqueue('book', start=1, end=1)
        from beike.recognition import CONTENT_SCHEMA
        result = models._schema_example(CONTENT_SCHEMA)
        result['complete'] = True
        result['items'][0]['page'] = '1'
        self.server.response = (200, self.response(result))
        with patch('beike.recognition.render_page', return_value=b'image'):
            process_job(one('SELECT * FROM jobs WHERE id=?', (job_id,)), one_batch=True)
        self.assertEqual(len(self.server.requests), 2)
        self.assertEqual(one('SELECT status,next_page FROM jobs WHERE id=?', (job_id,)), {'status': 'done', 'next_page': 2})
        self.assertRegex(get_setting('deferred-page:book:1')['reason'], r'一次格式纠正.*\$\.items\[0\]\.page')
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 0)
        self.assertFalse(list((DATA / 'jobs' / job_id).rglob('result-*.json')))

    def test_empty_page_returns_complete_object_and_is_processed_once(self):
        models.save_settings(self.value)
        job_id = enqueue('book', start=1, end=1)
        invalid = self.response()
        invalid['output'][0]['content'][0]['text'] = '[]'
        self.server.responses = [(200, invalid), (200, self.response({'complete': True, 'notes': '编委名单页', 'items': []}))]
        with patch('beike.recognition.render_page', return_value=b'image'):
            process_job(one('SELECT * FROM jobs WHERE id=?', (job_id,)), one_batch=True)
        self.assertEqual(len(self.server.requests), 2)
        prompt = self.server.requests[0][1]['input'][0]['content'][0]['text']
        self.assertIn('最外层不能直接返回 []', prompt)
        self.assertIn('需要 object，实际为 array', self.server.requests[1][1]['input'][0]['content'][0]['text'])
        self.assertEqual(one('SELECT count(*) AS n FROM processed_pages')['n'], 1)
        self.assertEqual(one('SELECT count(*) AS n FROM items')['n'], 0)
        self.assertEqual(one('SELECT status,next_page FROM jobs WHERE id=?', (job_id,)), {'status': 'done', 'next_page': 2})

    def test_syntax_failure_gets_one_correction_without_echo(self):
        invalid = self.response()
        invalid['output'][0]['content'][0]['text'] = '```json\n' + self.key
        self.server.responses = [(200, invalid), (200, self.response())]
        result = models.call_api('Read image.', [], self.schema, None, config=self.config)
        self.assertEqual(result, {'color': 'red'})
        correction = self.server.requests[-1][1]['input'][0]['content'][0]['text']
        self.assertIn('JSON 语法错误', correction)
        self.assertNotIn(self.key, correction)

    def test_transport_refusal_and_truncation_are_not_format_retried(self):
        cases = [(429, {'error': self.key}),
                 (200, dict(self.response(), status='incomplete')),
                 (200, {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'refusal'}]}]}),
                 (200, [])]
        for status, response in cases:
            with self.subTest(status=status, response_type=type(response).__name__):
                self.server.requests = []
                self.server.response = (status, response)
                with self.assertRaises(ValueError):
                    models.call_api('Read image.', [], self.schema, None, config=self.config)
                self.assertEqual(len(self.server.requests), 1)

    def test_retry_shares_timeout_budget(self):
        with patch.object(models, '_send', return_value=self.response({'color': 1})) as send:
            with patch.object(models.time, 'monotonic', side_effect=[0, 1, 3]):
                with self.assertRaisesRegex(ValueError, '格式纠正已超时'):
                    models.call_api('Read image.', [], self.schema, None, config=self.config, timeout=2)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[2], 1)

    def test_latex_control_characters_fail_without_changing_valid_code(self):
        schema = {'type': 'object', 'properties': {'latex': {'type': 'string'}}}
        with self.assertRaisesRegex(ValueError, r'\$.latex.*控制字符'):
            models.validate_result({'latex': '\b' + 'egin{tikzpicture}'}, schema)
        value = {'latex': '\n' + r'\dfrac{1}{2}'}
        original = dict(value)
        models.validate_result(value, schema)
        self.assertEqual(value, original)

    def test_double_escaped_newlines_are_corrected_without_rewriting_tex(self):
        schema = {'type': 'object', 'properties': {'latex': {'type': 'string'}},
                  'required': ['latex'], 'additionalProperties': False}
        good = {'latex': '\n' + r'\nabla f \neq 0; \node at (0,0) {$A$};'}
        models.validate_result(good, schema)
        with self.assertRaisesRegex(ValueError, r'\$.latex.*换行二次转义'):
            models.validate_result({'latex': r'第一问。\n第二问。'}, schema)
        self.server.responses = [(200, self.response({'latex': r'第一问。\n第二问。'})), (200, self.response(good))]
        result = models.call_api('Return LaTeX.', [], schema, None, config=self.config)
        self.assertEqual(result, good)
        self.assertEqual(len(self.server.requests), 2)

    def test_tikz_loop_count_is_not_a_double_escaped_newline(self):
        schema = {'type': 'object', 'properties': {'tikz': {'type': 'string'}}}
        for code in (
            r'\foreach \n/\s in {1/0,2/4} {\foreach \k in {1,...,\n} {\draw (0,0)--(\k,0);}}',
            r'\foreach \s/\n/\lab in {0/1/1,5/2/2} {\ifnum\n>1 \draw (0,0)--(1,0);\fi}',
            r'\pgfmathtruncatemacro{\n}{2} \foreach \k in {1,...,\n} {}',
        ):
            with self.subTest(code=code):
                value = {'tikz': code}
                models.validate_result(value, schema)
                self.assertEqual(value['tikz'], code)

    def test_page_format_failure_defers_without_stopping_remaining_pages(self):
        identity = enqueue('book', start=1, end=2)
        bad = models._ResultFormatError('JSON 格式错误')
        with patch('beike.recognition.render_page', return_value=Path('unused.png')), patch(
                'beike.recognition.call_model', side_effect=[bad, bad, {'complete': True, 'items': [], 'notes': '空白'}]) as call:
            process_job(one('SELECT * FROM jobs WHERE id=?', (identity,)))
        self.assertEqual(call.call_count, 3)
        self.assertEqual(one('SELECT status FROM jobs')['status'], 'done')
        self.assertEqual(get_setting('deferred-page:book:1')['page'], 1)
        self.assertEqual(one('SELECT page FROM processed_pages')['page'], 2)

    def test_codex_results_get_the_same_format_validation_as_api_results(self):
        from beike.recognition import call_codex
        import subprocess
        def response(args, **kwargs):
            Path(args[args.index('-o') + 1]).write_text('[]', encoding='utf-8')
            return subprocess.CompletedProcess(args, 0, b'', b'')
        with patch('beike.recognition.login_status', return_value={'logged_in': True}), patch(
                'beike.recognition.find_codex', return_value='codex.exe'), patch(
                'beike.recognition.run_process', side_effect=response):
            with self.assertRaisesRegex(models._ResultFormatError, r'需要 object，实际为 array'):
                call_codex('Recognize.', [], self.schema, DATA / 'codex-format')


if __name__ == '__main__':
    unittest.main()
