import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts
import pymupdf
from beike.config import DATA
from beike.store import uid
from beike.figure_detail import crop_regions, refine_figures, FigureUnclear, locate_crops
from beike.latex import validate_fragment
from beike.runtime_control import Cancellation, Cancelled
from beike.models import _ResultFormatError


class FigureDetailTests(unittest.TestCase):
    def setUp(self):
        self.folder=DATA/'figure-tests'/uid()
        self.folder.mkdir(parents=True)
        path=self.folder/'source.pdf'
        with pymupdf.open() as pdf:
            page=pdf.new_page(width=600,height=800)
            page.draw_polyline([(350,350),(450,450),(300,450),(350,350)])
            page.insert_text((350,340),'A')
            pdf.save(path)
        self.book={'path':str(path),'pages':1}
        self.item={'title':'三角形','latex':'如图，求三角形面积。','tikz':r'\begin{tikzpicture}\draw (0,0)--(1,1)--(2,0)--cycle;\end{tikzpicture}', 'figure_required':True}
        self.result={'complete':True,'items':[self.item]}
        self.located={'complete':True,'notes':'','figures':[{'index':1,'regions':[{'page':1,'box':[480,400,780,600]}]}]}

    def test_crop_uses_pdf_region_at_higher_resolution(self):
        paths=crop_regions(self.book,1,self.located['figures'][0]['regions'],self.folder/'crop')
        image=pymupdf.Pixmap(paths[0])
        self.assertGreater(image.width,600)
        self.assertLess(image.width,1000)
        self.assertLess(image.height,900)

    def test_invalid_regions_never_silently_use_whole_page(self):
        for region in [{'page':2,'box':[0,0,1000,1000]}, {'page':1,'box':[700,0,600,1000]}, {'page':1,'box':[-1,0,50,50]}]:
            with self.assertRaises(FigureUnclear):
                crop_regions(self.book,1,[region],self.folder/'bad')

    def test_redraw_receives_actual_crop_and_preserves_stem(self):
        final=dict(complete=True,notes='',latex=self.item['latex'],tikz=self.item['tikz'])
        model=Mock(side_effect=[self.located,final])
        crops=refine_figures(self.book,1,self.result,[Path('full-page.png')],self.folder,{'provider':'api'},model,Mock())
        inputs=model.call_args_list[1].args[1]
        self.assertEqual(inputs,[Path('full-page.png')]+crops[0]['paths'])
        self.assertTrue(inputs[1].is_file())
        self.assertIn('高清局部裁图',model.call_args_list[1].args[0])
        self.assertTrue(list(self.folder.glob('result-refined-*.json')))

    def test_wrong_question_mapping_is_rejected(self):
        self.located['figures'][0]['index']=2
        with self.assertRaises(FigureUnclear):
            locate_crops(self.book,1,self.result,[],self.folder,{},Mock(return_value=self.located))

    def test_redraw_cannot_modify_mathematical_conditions(self):
        changed=dict(complete=True,notes='',latex='被修改的题设',tikz=self.item['tikz'])
        model=Mock(side_effect=[self.located,changed,changed])
        with self.assertRaisesRegex(FigureUnclear,'题设文字'):
            refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())

    def unsafe_drawing(self):
        return dict(complete=True,notes='',latex=self.item['latex'],
                    tikz=r'\begin{tikzpicture}\def\r{1.55}\draw (0,0) circle (\r);\end{tikzpicture}')

    def test_macro_is_repaired_once_with_same_images_and_connection(self):
        bad=self.unsafe_drawing()
        fixed=dict(bad,tikz=r'\begin{tikzpicture}\draw (0,0) circle (1.55);\end{tikzpicture}')
        model=Mock(side_effect=[self.located,bad,fixed])
        config={'provider':'codex'}
        cancel=Cancellation()
        progress=Mock()
        refine_figures(self.book,1,self.result,[],self.folder,config,model,progress,cancel=cancel)
        first,repair=model.call_args_list[1:]
        self.assertEqual(model.call_count,3)
        self.assertEqual(first.args[1],repair.args[1])
        self.assertGreaterEqual(first.kwargs['timeout'],repair.kwargs['timeout'])
        self.assertEqual(set(first.kwargs),set(repair.kwargs))
        self.assertIs(repair.kwargs['config'],config)
        self.assertIs(repair.kwargs['cancel'],cancel)
        self.assertEqual(repair.args[3].name,'redraw-1-repair')
        self.assertIn('未通过本地校验',repair.args[0])
        self.assertIn('（1/1）',progress.call_args_list[-1].args[0])
        self.assertEqual(self.item['tikz'],fixed['tikz'])
        with self.assertRaises(ValueError):
            validate_fragment(bad['tikz'])

    def test_repeated_invalid_fragments_are_rejected_without_publishing(self):
        for fragment in [self.unsafe_drawing()['tikz'],r'\input{private}',r'\write18{command}',
                         r'\begin{document}', '^^5cinput', 'x'*100001]:
            with self.subTest(fragment=fragment[:60]):
                before=dict(self.item)
                bad=dict(self.unsafe_drawing(),tikz=fragment)
                model=Mock(side_effect=[self.located,bad,bad])
                with self.assertRaisesRegex(FigureUnclear,'第 1 页第 1 条插图代码纠正后仍未通过校验'):
                    refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())
                self.assertEqual(model.call_count,3)
                self.assertEqual(self.item,before)
                self.assertFalse(list(self.folder.glob('result-refined-*.json')))

    def test_repair_cannot_change_stem(self):
        before=dict(self.item)
        changed=dict(complete=True,notes='',latex='新题设',tikz=self.item['tikz'])
        model=Mock(side_effect=[self.located,self.unsafe_drawing(),changed])
        with self.assertRaisesRegex(FigureUnclear,'题设文字'):
            refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())
        self.assertEqual(self.item,before)

    def test_repair_provider_failure_is_not_misclassified_as_bad_content(self):
        failure=ValueError('请检查网络')
        model=Mock(side_effect=[self.located,self.unsafe_drawing(),failure])
        with self.assertRaises(ValueError) as caught:
            refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())
        self.assertIs(caught.exception,failure)
        self.assertFalse(list(self.folder.glob('result-refined-*.json')))

    def test_cancelled_repair_never_updates_item(self):
        before=dict(self.item)
        cancel=Cancellation()
        replies=iter([self.located,self.unsafe_drawing(),
                      dict(complete=True,notes='',latex=self.item['latex'],tikz=self.item['tikz'])])
        def respond(*args,**kwargs):
            reply=next(replies)
            if args[3].name.endswith('-repair'):
                cancel.event.set()
            return reply
        with self.assertRaises(Cancelled):
            refine_figures(self.book,1,self.result,[],self.folder,{},respond,Mock(),cancel=cancel)
        self.assertEqual(self.item,before)
        self.assertFalse(list(self.folder.glob('result-refined-*.json')))

    def test_missing_picture_and_invalid_json_can_be_corrected(self):
        good=dict(complete=True,notes='',latex=self.item['latex'],tikz=self.item['tikz'])
        for bad in [dict(good,tikz=''), {'complete':True}, _ResultFormatError('JSON 格式错误')]:
            with self.subTest(bad=bad):
                model=Mock(side_effect=[self.located,bad,good])
                refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())
                self.assertEqual(model.call_count,3)
                self.assertEqual(self.item['tikz'],good['tikz'])

    def test_uncertain_drawing_is_not_forced_into_a_retry(self):
        model=Mock(side_effect=[self.located,dict(complete=False,notes='原图无法看清',latex=self.item['latex'],tikz='')])
        with self.assertRaisesRegex(FigureUnclear,'原图无法看清'):
            refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())
        self.assertEqual(model.call_count,2)

    def test_api_format_exhaustion_does_not_stack_another_retry(self):
        model=Mock(side_effect=[self.located,_ResultFormatError('API 已纠正一次')])
        with self.assertRaises(FigureUnclear):
            refine_figures(self.book,1,self.result,[],self.folder,{'provider':'api'},model,Mock())
        self.assertEqual(model.call_count,2)

    def test_redraw_and_correction_share_time_budget(self):
        good=dict(complete=True,notes='',latex=self.item['latex'],tikz=self.item['tikz'])
        model=Mock(side_effect=[self.located,self.unsafe_drawing(),good])
        with patch('beike.figure_detail.time.monotonic',side_effect=[100,100,107]):
            refine_figures(self.book,1,self.result,[],self.folder,{'provider':'api','timeout':10},model,Mock())
        self.assertEqual([call.kwargs['timeout'] for call in model.call_args_list[1:]],[10,3])

    def test_local_io_error_is_not_repaired_or_marked_as_unclear_content(self):
        failure=OSError('test-only disk failure')
        model=Mock(side_effect=[self.located,failure])
        with self.assertRaises(OSError) as caught:
            refine_figures(self.book,1,self.result,[],self.folder,{},model,Mock())
        self.assertIs(caught.exception,failure)
        self.assertEqual(model.call_count,2)


if __name__=='__main__':
    unittest.main()
