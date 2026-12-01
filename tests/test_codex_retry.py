"""Codex transport recovery without touching the live library or a remote model."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
from beike import recognition as rec
from beike.config import DATA
from beike.models import _ResultFormatError
from beike.runtime_control import Cancellation, Cancelled
from beike.store import uid, initialize, db, one, rows


def events(*values):
    return '\n'.join(json.dumps(value) for value in values).encode()


class CodexRetryTests(unittest.TestCase):
    def setUp(self):
        self.folder = DATA / ('codex-retry-' + uid())
        self.schema = rec.obj({'color': rec.STR})
        self.login = patch.object(rec, 'login_status', return_value={'logged_in': True})
        self.binary = patch.object(rec, 'find_codex', return_value='codex.exe')
        self.login.start()
        self.binary.start()
        self.addCleanup(self.login.stop)
        self.addCleanup(self.binary.stop)

    def response(self, args, content='{"color":"red"}', code=0, stdout=b'', stderr=b''):
        if content is not None:
            Path(args[args.index('-o') + 1]).write_text(content, encoding='utf-8')
        return subprocess.CompletedProcess(args, code, stdout, stderr)

    def failure(self, args, message='stream disconnected before completion'):
        return self.response(args, None, 1, events({'type': 'turn.failed', 'error': {'message': message}}))

    def call(self, **kwargs):
        return rec.call_codex('Recognize the image.', [], self.schema, self.folder, **kwargs)

    def diagnostics(self):
        return [json.loads(line) for path in self.folder.glob('call-*.jsonl') for line in path.read_text().splitlines()]

    def test_disconnect_recovers_with_new_result_path_and_progress(self):
        paths, notices = [], []
        def respond(args, **kwargs):
            self.assertIn('--json', args)
            paths.append(args[args.index('-o') + 1])
            return self.failure(args) if len(paths) == 1 else self.response(args)
        with patch.object(rec, 'run_process', side_effect=respond), patch.object(rec.time, 'sleep') as wait:
            self.assertEqual(self.call(on_retry=notices.append), {'color': 'red'})
        self.assertEqual(len(set(paths)), 2)
        wait.assert_called_once_with(3)
        self.assertIn('自动重试 1/2', notices[0])
        self.assertEqual([entry['category'] for entry in self.diagnostics()], ['connection', 'success'])

    def test_retry_exhaustion_is_bounded_and_does_not_log_raw_output(self):
        def respond(args, **kwargs):
            return self.failure(args, 'stream disconnected; private-provider-detail-123')
        with patch.object(rec, 'run_process', side_effect=respond) as run, patch.object(rec.time, 'sleep') as wait:
            with self.assertRaisesRegex(ValueError, '已自动重试 2 次') as error:
                self.call()
        self.assertEqual(run.call_count, 3)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [3, 8])
        self.assertNotIn('private-provider-detail', str(error.exception) + json.dumps(self.diagnostics()))

    def test_permanent_failures_do_not_retry(self):
        for message, expected in [('usage limit reached', '额度'), ('401 Unauthorized', '登录'),
                                  ('unexpected argument --flag', '不兼容'), ('unrecognized failure', '未能确定')]:
            with self.subTest(message=message), patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.failure(args, message)) as run, patch.object(rec.time, 'sleep') as wait:
                with self.assertRaisesRegex(ValueError, expected):
                    self.call()
                self.assertEqual(run.call_count, 1)
                wait.assert_not_called()

    def test_empty_result_retries_but_nonempty_invalid_json_does_not(self):
        for content, expected, count in [(None, '最终结果', 3), ('  ', '最终结果', 3),
                                         ('{"color":', '有效 JSON', 1), ('[]', '需要 object', 1)]:
            with self.subTest(content=content), patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.response(args, content)) as run, patch.object(rec.time, 'sleep'):
                with self.assertRaisesRegex(ValueError, expected) as error:
                    self.call()
                self.assertEqual(isinstance(error.exception, _ResultFormatError), count == 1)
                self.assertEqual(run.call_count, count)

    def test_only_completed_final_message_can_recover_missing_file(self):
        final = {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '{"color":"red"}'}}
        for code in (0, 1):
            with self.subTest(code=code), patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.response(args, None, code, events(final, {'type': 'turn.completed'}))) as run:
                self.assertEqual(self.call(), {'color': 'red'})
                output = Path(run.call_args.args[0][run.call_args.args[0].index('-o') + 1])
                self.assertEqual(json.loads(output.read_text()), {'color': 'red'})
        with patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.response(args, None, 0, events(final))), patch.object(rec.time, 'sleep'):
            with self.assertRaisesRegex(ValueError, '最终结果'):
                self.call()

    def test_failed_turn_cannot_publish_valid_or_truncated_file(self):
        for content in ('{"color":"red"}', '{"color":'):
            with self.subTest(content=content), patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.response(args, content, 0, events({'type': 'turn.failed', 'error': {'message': 'stream disconnected'}}))), patch.object(rec.time, 'sleep'):
                with self.assertRaisesRegex(ValueError, '连接中断') as error:
                    self.call()
                self.assertNotIsInstance(error.exception, _ResultFormatError)

    def test_provider_keywords_in_generated_text_do_not_classify_errors(self):
        stdout = events({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'authentication quota 401'}})
        with patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.response(args, None, 1, stdout, b'error sending request')), patch.object(rec.time, 'sleep'):
            with self.assertRaisesRegex(ValueError, '连接中断'):
                self.call()

    def test_retry_timeouts_share_one_deadline(self):
        clock, budgets = [100.0], []
        def respond(args, **kwargs):
            budgets.append(kwargs['timeout'])
            clock[0] += 2
            return self.failure(args) if len(budgets) == 1 else self.response(args)
        with patch.object(rec.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(rec.time, 'sleep', side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay)), patch.object(rec, 'run_process', side_effect=respond):
            self.call(timeout=10)
        self.assertEqual(budgets, [10, 5])

    def test_insufficient_budget_does_not_launch_another_attempt(self):
        with patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.failure(args)) as run, patch.object(rec.time, 'sleep') as wait:
            with self.assertRaisesRegex(ValueError, '连接中断'):
                self.call(timeout=1)
        self.assertEqual(run.call_count, 1)
        wait.assert_not_called()

    def test_timeout_and_launch_failure_do_not_retry(self):
        for failure, expected in [(subprocess.TimeoutExpired('codex', 2), '超时'), (OSError('fixture'), '无法启动')]:
            with self.subTest(failure=failure), patch.object(rec, 'run_process', side_effect=failure) as run:
                with self.assertRaisesRegex(ValueError, expected):
                    self.call()
                self.assertEqual(run.call_count, 1)

    def test_cancellation_during_backoff_prevents_second_attempt(self):
        cancel = Cancellation()
        with patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.failure(args)) as run:
            with self.assertRaises(Cancelled):
                self.call(cancel=cancel, on_retry=lambda message: cancel.cancel())
        self.assertEqual(run.call_count, 1)

    def test_temporary_service_errors_are_retryable(self):
        for message in ('503 Service unavailable', '429 Too many requests', 'error sending request'):
            calls = []
            def respond(args, **kwargs):
                calls.append(args)
                return self.failure(args, message) if len(calls) == 1 else self.response(args)
            with self.subTest(message=message), patch.object(rec, 'run_process', side_effect=respond), patch.object(rec.time, 'sleep'):
                self.assertEqual(self.call(), {'color': 'red'})
                self.assertEqual(len(calls), 2)

    def test_http_status_is_distinguished_from_digits_in_request_id(self):
        self.assertEqual(rec._codex_failure(['unexpected status 503'], b''), 'service')
        self.assertEqual(rec._codex_failure(['HTTP/1.1 401'], b''), 'login')
        self.assertEqual(rec._codex_failure(['unknown failure; request_id=req401503429'], b''), 'unknown')

    def test_successful_retry_commits_once_and_keeps_user_pause(self):
        initialize()
        book_id = uid()
        with db() as c:
            c.execute("INSERT INTO books(id,title,kind,stage,path,pages,source,created) VALUES(?, '测试', 'exercise', '高中', ?, 3, 'pdf', 0)", (book_id, book_id + '.pdf'))
        job_id = rec.enqueue(book_id, 'content', 1, 3)
        cancel, calls = Cancellation(), []
        def respond(args, **kwargs):
            calls.append(args)
            return self.failure(args) if len(calls) == 1 else self.response(args, '{"complete":true,"notes":"空白页","items":[]}')
        def pause(delay):
            self.assertIn('自动重试', one('SELECT message FROM jobs WHERE id=?', (job_id,))['message'])
            rec.control_job(job_id, 'pause')
        with patch.object(rec, 'render_page', return_value=Path('unused.png')), patch.object(rec, 'run_process', side_effect=respond), patch.object(rec, 'Cancellation', return_value=cancel), patch.object(cancel.event, 'wait', side_effect=pause):
            rec.process_job(one('SELECT * FROM jobs WHERE id=?', (job_id,)))
        job = one('SELECT * FROM jobs WHERE id=?', (job_id,))
        self.assertEqual((job['status'], job['next_page']), ('paused', 2))
        self.assertEqual(rows('SELECT page FROM processed_pages WHERE book_id=?', (book_id,)), [{'page': 1}])
        self.assertEqual(len(calls), 2)

    def test_import_exhaustion_keeps_cursor_and_does_not_defer_page(self):
        initialize()
        book_id = uid()
        with db() as c:
            c.execute("INSERT INTO books(id,title,kind,stage,path,pages,source,created) VALUES(?, '测试', 'exercise', '高中', ?, 3, 'pdf', 0)", (book_id, book_id + '.pdf'))
            c.execute('INSERT INTO processed_pages VALUES(?,1)', (book_id,))
        job_id = rec.enqueue(book_id, 'content', 2, 3)
        cancel = Cancellation()
        with patch.object(rec, 'render_page', return_value=Path('unused.png')), patch.object(rec, 'run_process', side_effect=lambda args, **kw: self.failure(args)) as run, patch.object(rec, 'Cancellation', return_value=cancel), patch.object(cancel.event, 'wait', return_value=False):
            with self.assertRaisesRegex(ValueError, '连接中断'):
                rec.process_job(one('SELECT * FROM jobs WHERE id=?', (job_id,)))
        self.assertEqual(run.call_count, 3)
        self.assertEqual(one('SELECT next_page FROM jobs WHERE id=?', (job_id,))['next_page'], 2)
        self.assertEqual(rows('SELECT page FROM processed_pages WHERE book_id=?', (book_id,)), [{'page': 1}])
        self.assertEqual(rec.deferred_pages(book_id), [])


if __name__ == '__main__':
    unittest.main()
