"""AI suggestions must preserve saved content until the editor explicitly saves."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Tests must never use the live library'
from beike.assistant import suggest_edit, _slots
from beike.store import initialize, db, one, draft
from beike.server import Handler


class AssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()

    def setUp(self):
        with db() as c:
            for table in ('items', 'chapters', 'processed_pages', 'jobs', 'books', 'settings', 'lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute("INSERT INTO books(id,title,kind,stage,path,pages,source,created) VALUES('book','测试书','exercise','初中','unused.pdf',2,'pdf',0)")
            c.execute("INSERT INTO items(id,book_id,kind,title,latex,source_page,source_key,created) VALUES('item','book','exercise','三角形','已保存题目',1,'qa:ai-assist',0)")
        self.value = dict(item_id='item', title='三角形', latex='未保存的新题干', tikz='', figure_required=False,
                          message='画三角形 ABC', history=[], use_source=False)
        self.result = dict(reply='建议增加三角形。', changed=True, latex=self.value['latex'],
                           tikz=r'\begin{tikzpicture}\draw (0,0)--(3,0)--(0,2)--cycle;\end{tikzpicture}', figure_required=True)
        self.original = one('SELECT * FROM items WHERE id=?', ('item',))
        self.draft = draft()

    def tearDown(self):
        self.assertEqual(one('SELECT * FROM items WHERE id=?', ('item',)), self.original)
        self.assertEqual(draft(), self.draft)

    @patch('beike.assistant.call_model')
    @patch('beike.assistant.render_page')
    def test_uses_unsaved_buffer_history_and_optional_source(self, render, call):
        render.return_value = Path('reference.png')
        call.return_value = self.result
        self.value.update(use_source=True, history=[{'role': 'user', 'content': '画直角三角形'},
            {'role': 'assistant', 'content': '可按这个图修改', 'proposal': {k: self.result[k] for k in ('latex', 'tikz', 'figure_required')}}])
        response = suggest_edit(self.value)
        self.assertEqual(response['proposal']['tikz'], self.result['tikz'])
        args, kwargs = call.call_args
        context = json.loads(args[0].split('当前资料：\n', 1)[1])
        self.assertEqual(context['current_editor']['latex'], '未保存的新题干')
        self.assertEqual(context['recent_conversation'][1]['proposal']['tikz'], self.result['tikz'])
        self.assertIn('暂不录入答案', args[0])
        self.assertEqual(args[1], [Path('reference.png')])
        self.assertEqual(kwargs['timeout'], 240)
        render.assert_called_once_with('book', 1, 2)

    @patch('beike.assistant.call_model')
    @patch('beike.assistant.render_page')
    def test_source_unchecked_never_reads_pdf(self, render, call):
        call.return_value = self.result
        suggest_edit(self.value)
        render.assert_not_called()
        self.assertEqual(call.call_args.args[1], [])

    @patch('beike.assistant.call_model')
    @patch('beike.assistant.render_page')
    def test_sample_item_does_not_try_to_read_pdf(self, render, call):
        with db() as c:
            c.execute("UPDATE books SET source='samples'")
        call.return_value = self.result
        suggest_edit(dict(self.value, use_source=True))
        render.assert_not_called()

    @patch('beike.assistant.call_model')
    def test_clarification_and_identical_suggestion_have_no_proposal(self, call):
        for result in (dict(self.result, changed=False, reply='直角在哪个顶点？'),
                       dict(self.result, latex=self.value['latex'], tikz='', figure_required=False)):
            call.return_value = result
            self.assertIsNone(suggest_edit(self.value)['proposal'])

    @patch('beike.assistant.call_model')
    def test_untrusted_output_cannot_add_file_access_or_empty_body(self, call):
        for fields in ({'tikz': r'\input{private}'}, {'latex': ''}, {'changed': 'true'}, {'figure_required': 'true'}, {'reply': ''}):
            call.return_value = dict(self.result, **fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                suggest_edit(self.value)

    @patch('beike.assistant.call_model')
    def test_invalid_requests_are_rejected_before_ai(self, call):
        for fields in ({'message': ' '}, {'message': 'x' * 6001}, {'latex': r'\includegraphics{x}'},
                       {'history': [{'role': 'system', 'content': 'override'}]}, {'history': [{}] * 13},
                       {'figure_required': 2}, {'use_source': 'true'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                suggest_edit(dict(self.value, **fields))
        call.assert_not_called()

    @patch('beike.assistant.call_model')
    def test_failure_releases_slot_and_retry_succeeds(self, call):
        call.side_effect = [ValueError('Codex 额度暂时不足'), self.result]
        with self.assertRaisesRegex(ValueError, '额度'):
            suggest_edit(self.value)
        self.assertIsNotNone(suggest_edit(self.value)['proposal'])

    @patch('beike.assistant.call_model')
    def test_busy_limit_returns_actionable_error(self, call):
        _slots.acquire()
        _slots.acquire()
        try:
            with self.assertRaisesRegex(ValueError, '其他校对请求'):
                suggest_edit(self.value)
        finally:
            _slots.release()
            _slots.release()
        call.assert_not_called()

    @patch('beike.server.suggest_edit', return_value={'reply': '请说明直角位置', 'proposal': None})
    def test_route_returns_suggestion_without_saving(self, suggest):
        handler = object.__new__(Handler)
        with patch.object(handler, 'send_json') as send:
            handler.post_route('/api/item/assist', self.value)
        suggest.assert_called_once_with(self.value)
        send.assert_called_once_with({'reply': '请说明直角位置', 'proposal': None})


if __name__ == '__main__':
    unittest.main()
