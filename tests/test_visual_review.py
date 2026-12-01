"""Review rendering, cancellation, content freshness and shutdown safety."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch, Mock

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never use the live library'
from beike import visual_review as review, runtime_control as runtime
from beike.config import DATA
from beike.store import initialize, db, rows, one, get_setting, set_setting
from beike.recognition import enqueue, process_job, save_content, call_model
from beike.content_style import strip_source_label
from beike.materials import ACTIVE_JOBS
from beike.models import _ResultFormatError


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()

    def setUp(self):
        runtime.STOPPING.clear()
        with db() as c:
            for table in ('items','chapters','processed_pages','jobs','books','settings','lessons'):
                c.execute('DELETE FROM ' + table)
            c.execute("INSERT INTO books VALUES('book','测试','exercise','高中','fake.pdf',2,'pdf','待识别','待识别',0)")
        self.book = one('SELECT * FROM books')
        self.job_id = enqueue('book', start=1, end=2)
        self.job = one('SELECT * FROM jobs')
        self.item = dict(title='求值', latex='计算 $1+1$。', tikz='', difficulty='简单', figure_required=False,
                         notes='', source_number='1', page=1)
        self.result = dict(complete=True, notes='', items=[self.item])
        self.folder = DATA / 'jobs' / self.job_id / '1'
        self.progress = Mock()

    def enable(self, enabled=True):
        with patch.object(review, 'XELATEX', 'xelatex'):
            return review.save_preferences({'id':self.job_id, 'enabled':enabled})

    def fake_compile(self, tex, destination, *, cancel):
        cancel.check()
        destination.mkdir(parents=True, exist_ok=True)
        (destination / 'complete.json').write_text('{"pages":2}', encoding='utf-8')
        for n in (1,2):
            (destination / f'page-{n}.png').write_bytes(b'compiled image')
        return destination

    def run_review(self, call):
        with patch.object(review, 'XELATEX', 'xelatex'), patch.object(review, 'compile_tex', side_effect=self.fake_compile):
            return review.review_if_enabled(self.job, self.book, 1, self.result, [Path('original.png')],
                                             self.folder, {'provider':'codex'}, call, self.progress)

    def test_default_off_and_task_independence(self):
        call = Mock()
        self.run_review(call)
        call.assert_not_called()
        self.enable()
        other = enqueue('book',start=2,end=2)
        self.assertTrue(review.preferences(self.job_id)['enabled'])
        self.assertFalse(review.preferences(other)['enabled'])
        with self.assertRaises(ValueError):
            review.save_preferences({'id':self.job_id,'enabled':'false'})

    def test_review_receives_original_and_all_compiled_pages(self):
        self.enable()
        call = Mock(return_value={'passed':True,'notes':'文字和图形通过'})
        self.run_review(call)
        images = call.call_args.args[1]
        self.assertEqual(images[0], Path('original.png'))
        self.assertEqual([p.name for p in images[1:]], ['page-1.png','page-2.png'])
        self.assertEqual(call.call_args.kwargs['config'], {'provider':'codex'})
        save_content(self.book,self.result,1,1)
        item = review.decorate_items(rows('SELECT * FROM items'))[0]
        self.assertEqual(item['model_review']['state'],'passed')
        item['latex'] += '求最小值。'
        self.assertEqual(review.decorate_items([item])[0]['model_review']['state'],'changed')

    def test_cancel_discards_late_result_and_preserves_previous_report(self):
        self.enable()
        prior = {'passed':True,'notes':'旧记录','created':1,'fingerprints':['old']}
        set_setting('visual-review:book:1',prior)
        entered = threading.Event()
        def slow(*args, cancel, **kwargs):
            entered.set()
            self.assertTrue(cancel.event.wait(3))
            return {'passed':True,'notes':'不应保留的新结果'}
        thread = threading.Thread(target=lambda:self.run_review(slow))
        thread.start()
        self.assertTrue(entered.wait(3))
        self.enable(False)
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(get_setting('visual-review:book:1'),prior)
        self.assertEqual(list((self.folder/'visual-review').iterdir()),[])
        self.assertFalse(review.preferences(self.job_id)['running'])

    def test_cancel_while_waiting_for_compiler(self):
        from beike.latex import compile_tex, _compile_lock
        cancel, errors = runtime.Cancellation(), []
        def waiting():
            try:
                compile_tex('unused', destination=self.folder, cancel=cancel)
            except runtime.Cancelled:
                errors.append('cancelled')
        with patch('beike.latex.XELATEX','xelatex'), _compile_lock:
            thread=threading.Thread(target=waiting)
            thread.start()
            cancel.cancel()
            thread.join(1)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors,['cancelled'])

    def test_rejection_defers_new_page_without_writing_items(self):
        self.enable()
        calls=[self.result, {'passed':False,'notes':'第1题图中 D 点标错'}]
        with patch('beike.recognition.call_model',side_effect=calls), patch('beike.recognition.render_page',return_value=Path('original.png')), patch.object(review,'XELATEX','xelatex'), patch.object(review,'compile_tex',side_effect=self.fake_compile):
            process_job(self.job,one_batch=True)
        self.assertEqual(rows('SELECT * FROM items'),[])
        self.assertEqual(rows('SELECT * FROM processed_pages'),[])
        self.assertIn('D 点',get_setting('deferred-page:book:1')['reason'])

    def test_network_failure_is_not_content_rejection(self):
        self.enable()
        with self.assertRaisesRegex(ValueError,'网络'):
            self.run_review(Mock(side_effect=ValueError('网络连接失败')))
        self.assertIsNone(get_setting('visual-review:book:1'))

    def test_invalid_verdict_is_recorded_as_unpassed_page(self):
        self.enable()
        for invalid in ({'passed':'true','notes':''},_ResultFormatError('JSON 语法错误')):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(review.ReviewRejected,'返回格式未通过'):
                self.run_review(Mock(side_effect=[invalid]))
            report=get_setting('visual-review:book:1')
            self.assertFalse(report['passed'])
            self.assertIn('格式',report['notes'])

    def test_bad_verdict_does_not_stop_reviewing_other_existing_pages(self):
        save_content(self.book,self.result,1,1)
        second=dict(self.item,page=2)
        save_content(self.book,dict(complete=True,notes='',items=[second]),2,2)
        with db() as c:
            c.execute("UPDATE jobs SET status='done'")
        self.enable()
        before=rows('SELECT * FROM items')
        with patch('beike.recognition.call_model',side_effect=[_ResultFormatError('JSON 格式错误'),{'passed':True,'notes':'通过'}]), \
             patch('beike.library.render_page',return_value=Path('original.png')), \
             patch.object(review,'XELATEX','xelatex'), patch.object(review,'compile_tex',side_effect=self.fake_compile):
            self.assertTrue(review.review_existing_once())
            self.assertTrue(review.review_existing_once())
            self.assertFalse(review.review_existing_once())
        self.assertFalse(get_setting('visual-review:book:1')['passed'])
        self.assertTrue(get_setting('visual-review:book:2')['passed'])
        self.assertFalse(review.preferences(self.job_id)['error'])
        self.assertEqual(rows('SELECT * FROM items'),before)

    def test_invalid_crop_response_records_review_failure_without_compiling(self):
        self.enable()
        self.item['figure_required']=True
        with patch.object(review,'XELATEX','xelatex'), \
             patch.object(review,'locate_crops',side_effect=_ResultFormatError('插图坐标格式错误')), \
             patch.object(review,'compile_tex') as compile_call:
            with self.assertRaises(review.ReviewRejected):
                review.review_if_enabled(self.job,self.book,1,self.result,[],self.folder,{},Mock(),Mock())
        compile_call.assert_not_called()
        self.assertFalse(get_setting('visual-review:book:1')['passed'])

    def test_finished_task_reviews_existing_without_replacing_manual_content(self):
        save_content(self.book,self.result,1,1)
        with db() as c:
            c.execute("UPDATE jobs SET status='done'")
        self.enable()
        before=rows('SELECT * FROM items')
        with patch('beike.recognition.call_model',return_value={'passed':False,'notes':'公式需要确认'}), patch('beike.library.render_page',return_value=Path('original.png')), patch.object(review,'XELATEX','xelatex'), patch.object(review,'compile_tex',side_effect=self.fake_compile):
            self.assertTrue(review.review_existing_once())
            self.assertFalse(review.review_existing_once())
        self.assertEqual(rows('SELECT * FROM items'),before)
        self.assertEqual(review.decorate_items(before)[0]['model_review']['state'],'failed')

    def test_new_recognition_strips_source_label_before_storage(self):
        self.item['latex']=r'\textbf{例题$1$} 已知 $x=1$，求 $x+1$。'
        save_content(self.book,self.result,1,1)
        self.assertTrue(one('SELECT * FROM items')['latex'].startswith('已知'))

    def test_rules_reach_both_model_channels(self):
        for provider,target in [('codex','beike.recognition.call_codex'),('api','beike.recognition.call_api')]:
            with patch(target,return_value={}) as call:
                call_model('原任务',[],{},self.folder,config={'provider':provider})
            self.assertIn('题目从题干开始',call.call_args.args[0])
            self.assertIn('原任务',call.call_args.args[0])

    def test_source_labels_and_subparts(self):
        for value in ['例题1 已知', '【例1】已知', r'\textbf{例题$1$} 已知', '练习12：已知', '第 3 题 已知']:
            self.assertEqual(strip_source_label(value),'已知')
        for value in ['（1）求值', r'$1+x=2$，求值', '例1中的函数', '例12的条件', '如例1所示', '典例的应用']:
            self.assertEqual(strip_source_label(value),value)

    def test_shutdown_requires_confirmation_and_preserves_completed_pages(self):
        save_content(self.book,self.result,1,1)
        with patch.object(runtime,'shutdown_supported',return_value=True):
            result=runtime.prepare_shutdown(False)
            self.assertTrue(result['needs_confirmation'])
            self.assertFalse(runtime.STOPPING.is_set())
            self.assertTrue(runtime.prepare_shutdown(True)['ok'])
        self.assertEqual(one('SELECT * FROM jobs')['status'],'paused')
        self.assertEqual(len(rows('SELECT * FROM items')),1)
        self.assertEqual(len(rows('SELECT * FROM processed_pages')),1)
        runtime.STOPPING.clear()

    def test_paused_but_processing_still_warns(self):
        with db() as c:
            c.execute("UPDATE jobs SET status='paused'")
        ACTIVE_JOBS[self.job_id]='book'
        try:
            self.assertTrue(runtime.shutdown_state()['recognizing'])
        finally:
            ACTIVE_JOBS.pop(self.job_id,None)

    def test_shutdown_flag_prevents_next_job_start(self):
        runtime.STOPPING.set()
        try:
            with patch('beike.recognition.call_model') as call:
                process_job(self.job)
            call.assert_not_called()
        finally:
            runtime.STOPPING.clear()

    def test_cancelled_transport_does_not_wait_for_remote_reply(self):
        cancel, started, release, seen=runtime.Cancellation(),threading.Event(),threading.Event(),[]
        def slow():
            started.set(); release.wait(3)
            return 'late'
        def run():
            try:
                runtime.cancellable(slow,cancel)
            except runtime.Cancelled:
                seen.append('cancelled')
        thread=threading.Thread(target=run)
        thread.start(); self.assertTrue(started.wait(1))
        cancel.cancel(); thread.join(0.5); release.set()
        self.assertEqual(seen,['cancelled'])

    def test_cancelling_api_closes_inflight_response_socket(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from beike.models import _send_cancellable, _crypt
        import base64
        entered, release, finished=threading.Event(),threading.Event(),threading.Event()
        class SlowHandler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200);self.send_header('Content-Length','100000');self.end_headers()
                self.wfile.write(b'{');self.wfile.flush();entered.set();release.wait(3)
        httpd=ThreadingHTTPServer(('127.0.0.1',0),SlowHandler)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        cancel=runtime.Cancellation()
        config={'encrypted_key':base64.b64encode(_crypt(b'fake-test-key')).decode(),'protocol':'chat',
                'base_url':f'http://127.0.0.1:{httpd.server_port}','timeout':5}
        def send():
            try:
                _send_cancellable(config,{},5,cancel)
            except (ValueError,runtime.Cancelled):
                pass
            finally:
                finished.set()
        try:
            thread=threading.Thread(target=send);thread.start()
            self.assertTrue(entered.wait(3));cancel.cancel()
            self.assertTrue(finished.wait(1),'API response worker remained alive')
            thread.join(1)
        finally:
            release.set();httpd.shutdown();httpd.server_close()

    def test_cancellable_api_success_preserves_unicode_and_json(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from beike.models import call_api, _crypt, DEFAULT
        import base64
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                result={'passed':True,'notes':'原图与编译图一致'}
                envelope={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result,ensure_ascii=False)}}]}
                content=json.dumps(envelope,ensure_ascii=False).encode()
                self.send_response(200);self.send_header('Content-Length',str(len(content)));self.end_headers();self.wfile.write(content)
        httpd=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        config=dict(DEFAULT,provider='api',protocol='chat',base_url=f'http://127.0.0.1:{httpd.server_port}',encrypted_key=base64.b64encode(_crypt(b'fake-test-key')).decode())
        try:
            result=call_api('核对图形',[],review.SCHEMA,None,config=config,cancel=runtime.Cancellation())
            self.assertEqual(result,{'passed':True,'notes':'原图与编译图一致'})
        finally:
            httpd.shutdown();httpd.server_close()

    @unittest.skipUnless(os.name=='nt','Windows process ownership')
    def test_cancelling_subprocess_terminates_its_descendants(self):
        pidfile=DATA/('child-'+self.job_id+'.json')
        child="import time; time.sleep(60)"
        code="import subprocess,sys,time,json; from pathlib import Path; p=subprocess.Popen([sys.executable,'-B','-c',"+repr(child)+"]); Path("+repr(str(pidfile))+").write_text(json.dumps(p.pid)); time.sleep(60)"
        cancel, seen=runtime.Cancellation(),[]
        def run():
            try:
                runtime.run_process([sys.executable,'-B','-c',code],cancel=cancel,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW,timeout=10)
            except runtime.Cancelled:
                seen.append(True)
        thread=threading.Thread(target=run); thread.start()
        for _ in range(100):
            if pidfile.exists(): break
            time.sleep(0.03)
        self.assertTrue(pidfile.exists())
        pid=json.loads(pidfile.read_text())
        cancel.cancel(); thread.join(2)
        self.assertEqual(seen,[True])
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=kernel.OpenProcess(0x100000,False,pid)
        if handle:
            self.assertEqual(kernel.WaitForSingleObject(handle,1000),0)
            kernel.CloseHandle(handle)


if __name__=='__main__':
    unittest.main()
