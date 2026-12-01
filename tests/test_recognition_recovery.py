"""Continuous page processing with fault injection; no live library or model calls."""
import copy
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never use the live library'
from beike import recognition as rec
from beike.latex import FragmentValidationError, validate_fragment
from beike.models import _ResultFormatError
from beike.runtime_control import Cancellation, Cancelled
from beike.store import initialize, db, one, rows
from beike.config import DATA


class RecognitionRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()

    def setUp(self):
        with db() as c:
            for table in ('items','chapters','processed_pages','jobs','books','settings','lessons'):
                c.execute('DELETE FROM '+table)
            c.execute("INSERT INTO books VALUES('book','测试书','exercise','高中','fake.pdf',2,'pdf','待识别','待识别',0)")
        self.job_id=rec.enqueue('book',start=1,end=2)
        self.good={'complete':True,'notes':'','items':[dict(title='求值',latex='求 $1+1$。',tikz='',
                   difficulty='简单',figure_required=False,notes='',source_number='1',page=1)]}
        self.bad=copy.deepcopy(self.good)
        self.bad['items'][0]['latex']=r'\def\a{1} 求 $\a+1$。'
        self.second=copy.deepcopy(self.good)
        self.second['items'][0]['page']=2
        self.model=Mock()
        self.config={'provider':'codex'}

    def run_job(self, responses, **kwargs):
        self.model.side_effect=responses
        with patch.object(rec,'call_model',self.model), \
             patch.object(rec,'job_settings',return_value=self.config), \
             patch.object(rec,'render_page',return_value=Path('original.png')):
            rec.process_job(one('SELECT * FROM jobs WHERE id=?',(self.job_id,)),**kwargs)

    def assert_current_page_preserved(self):
        self.assertEqual(one('SELECT next_page FROM jobs')['next_page'],1)
        self.assertFalse(rec.deferred_pages())
        self.assertFalse(rows('SELECT * FROM processed_pages'))
        self.assertFalse(rows('SELECT * FROM items'))

    def test_bad_initial_code_is_corrected_before_drawing_and_committed_once(self):
        with patch.object(rec,'refine_figures',return_value=[]) as redraw:
            self.run_job([self.bad,self.good,self.second])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(redraw.call_count,2)
        self.assertEqual(redraw.call_args_list[0].args[2],self.good)
        self.assertEqual([r['page'] for r in rows('SELECT page FROM processed_pages ORDER BY page')],[1,2])
        self.assertEqual(len(rows('SELECT * FROM items')),2)
        self.assertFalse(rec.deferred_pages())
        self.assertEqual(one('SELECT status FROM jobs')['status'],'done')
        first,repair=self.model.call_args_list[:2]
        self.assertEqual(first.args[1:4],repair.args[1:4])
        self.assertEqual(first.kwargs['config'],repair.kwargs['config'])
        self.assertIs(first.kwargs['cancel'],repair.kwargs['cancel'])
        self.assertIn('第 1 条 latex',repair.args[0])
        self.assertIn(r'\def',repair.args[0])

    def test_repeated_bad_code_defers_only_that_page_and_continues(self):
        self.run_job([self.bad,self.bad,self.second])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(rows('SELECT page FROM processed_pages'),[{'page':2}])
        self.assertEqual(len(rows('SELECT * FROM items')),1)
        pending=rec.deferred_pages()
        self.assertEqual([p['page'] for p in pending],[1])
        self.assertIn('第 1 条 latex',pending[0]['reason'])
        self.assertEqual(one('SELECT status FROM jobs')['status'],'done')

    def test_codex_invalid_json_receives_one_content_retry(self):
        self.run_job([_ResultFormatError('无效 JSON'),self.good],one_batch=True)
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(rows('SELECT page FROM processed_pages'),[{'page':1}])

    def test_api_exhausted_format_retry_is_not_repeated(self):
        self.config={'provider':'api'}
        self.run_job([_ResultFormatError('已格式纠正一次')],one_batch=True)
        self.assertEqual(self.model.call_count,1)
        self.assertEqual([p['page'] for p in rec.deferred_pages()],[1])

    def test_correction_cannot_drop_items_or_change_type_or_source_order(self):
        for corrected in [dict(complete=True,notes='',items=[]),
                          dict(self.good,items=[dict(self.good['items'][0],source_number='2')])]:
            with self.subTest(corrected=corrected):
                self.setUp()
                self.run_job([self.bad,corrected],one_batch=True)
                self.assertFalse(rows('SELECT * FROM items'))
                self.assertFalse(rows('SELECT * FROM processed_pages'))
                self.assertIn('条目数量',rec.deferred_pages()[0]['reason'])

    def test_incomplete_result_is_deferred_without_forcing_a_retry(self):
        self.run_job([dict(self.good,complete=False,notes='原图不清楚')],one_batch=True)
        self.assertEqual(self.model.call_count,1)
        self.assertIn('原图不清楚',rec.deferred_pages()[0]['reason'])

    def test_provider_and_filesystem_failures_never_skip_or_retry_page_content(self):
        for failure in [ValueError('登录已失效'),ValueError('额度暂时不足'),ValueError('网络断开'),OSError('测试磁盘错误')]:
            with self.subTest(failure=failure):
                self.setUp()
                with self.assertRaises(type(failure)) as caught:
                    self.run_job([self.bad,failure],one_batch=True)
                self.assertIs(caught.exception,failure)
                self.assertEqual(self.model.call_count,2)
                self.assert_current_page_preserved()

    def test_typed_content_error_from_later_stage_is_deferred(self):
        with patch.object(rec,'refine_figures',side_effect=FragmentValidationError('后续片段未通过')):
            self.run_job([self.good],one_batch=True)
        self.assertEqual(one('SELECT next_page FROM jobs')['next_page'],2)
        self.assertIn('后续片段',rec.deferred_pages()[0]['reason'])
        self.assertFalse(rows('SELECT * FROM items'))

    def test_cancellation_before_correction_does_not_publish_or_defer(self):
        cancel=Cancellation()
        def bad_and_cancel(*args,**kwargs):
            cancel.cancel()
            return self.bad
        call=Mock(side_effect=bad_and_cancel)
        with self.assertRaises(Cancelled):
            rec._recognize_content('任务',[],rec.CONTENT_SCHEMA,DATA,page=1,config={},call=call,
                                   progress=Mock(),cancel=cancel)
        self.assertEqual(call.call_count,1)
        self.assert_current_page_preserved()

    def test_correction_uses_remaining_time_and_does_not_reset_budget(self):
        call=Mock(side_effect=[self.bad,self.good])
        with patch.object(rec.time,'monotonic',side_effect=[100,100,107]):
            result=rec._recognize_content('任务',[],rec.CONTENT_SCHEMA,DATA,page=1,
                        config={'provider':'api','timeout':10},call=call,progress=Mock(),cancel=Cancellation())
        self.assertEqual(result,self.good)
        self.assertEqual([c.kwargs['timeout'] for c in call.call_args_list],[10,3])

    def test_expired_correction_budget_does_not_launch_another_model_call(self):
        call=Mock(return_value=self.bad)
        with patch.object(rec.time,'monotonic',side_effect=[100,100,111]), self.assertRaises(_ResultFormatError):
            rec._recognize_content('任务',[],rec.CONTENT_SCHEMA,DATA,page=1,
                        config={'provider':'api','timeout':10},call=call,progress=Mock(),cancel=Cancellation())
        self.assertEqual(call.call_count,1)

    def test_security_errors_are_typed_without_echoing_command_arguments(self):
        with self.assertRaises(FragmentValidationError) as caught:
            validate_fragment(r'\input{private-argument-must-not-appear}')
        self.assertIn(r'\input',str(caught.exception))
        self.assertNotIn('private-argument',str(caught.exception))
        for value in [None,123,{},'x'*100001,r'\begin{document}',r'\tikzexternalize',r'\def\r{1.55}']:
            with self.subTest(value=str(value)[:30]), self.assertRaises(FragmentValidationError):
                validate_fragment(value)


if __name__=='__main__':
    unittest.main()
