import json
from pathlib import Path
import unittest
from beike.blanks import format_blanks, ANSWER_BLANK
from beike.latex import make_document


class BlankTests(unittest.TestCase):
    def test_shared_formats_preserve_math_and_diagrams(self):
        cases = json.loads(Path(__file__).with_name('blank_cases.json').read_text(encoding='utf-8'))
        for case in cases:
            with self.subTest(text=case['text']):
                self.assertEqual(format_blanks(case['text']), case['expected'])
                self.assertEqual(format_blanks(case['expected']), case['expected'])

    def test_existing_items_are_formatted_without_mutating_the_source(self):
        item = dict(id='blank-test', kind='exercise', title='填空测试', difficulty='简单', review='待校对',
                    latex=r'结果 $x=\underline{\quad}$，另一结果为\blank。')
        original = item.copy()
        for final in (False, True):
            tex = make_document([item], spacing=False, final=final)
            self.assertIn('结果 $x=' + ANSWER_BLANK + '$，另一结果为' + ANSWER_BLANK + '。', tex)
            self.assertEqual(item, original)
