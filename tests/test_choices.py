import json
from pathlib import Path
import unittest
from beike.choices import split_choices, format_choices


class ChoiceTests(unittest.TestCase):
    def test_existing_and_new_option_formats(self):
        cases = json.loads(Path(__file__).with_name('choice_cases.json').read_text(encoding='utf-8'))
        for case in cases:
            with self.subTest(case=case['name']):
                result = split_choices(case['text'])
                if case['columns'] is None:
                    self.assertIsNone(result)
                    self.assertEqual(format_choices(case['text']), case['text'])
                    continue
                self.assertIsNotNone(result)
                self.assertEqual(result[3], case['columns'])
                if 'options' in case:
                    self.assertEqual(result[1], case['options'])
                if 'suffix' in case:
                    self.assertEqual(result[2], case['suffix'])
                formatted = format_choices(case['text'])
                self.assertEqual(split_choices(formatted)[1], result[1])
                self.assertEqual(format_choices(formatted), formatted)

    def test_generation_applies_to_old_content_without_mutation(self):
        from beike.latex import make_document
        item = dict(id='test', kind='exercise', review='已校对', title='选项', difficulty='简单',
                    latex=r'选择\choiceblank $\mathrm{A}.\ 1$\quad $\mathrm{B}.\ 2$\quad $\mathrm{C}.\ 3$\quad $\mathrm{D}.\ 4$')
        source = item['latex']
        for final in (False, True):
            self.assertIn(r'\beikechoices{4}{$1$}{$2$}{$3$}{$4$}', make_document([item], final=final))
        self.assertEqual(item['latex'], source)


if __name__ == '__main__':
    unittest.main()
