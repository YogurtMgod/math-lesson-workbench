"""Optional real XeLaTeX layout regression. All output stays in BEIKE_HOME/qa."""
import json
import os
from pathlib import Path
import unittest

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Use an isolated QA folder'
from beike.config import DATA, XELATEX
from beike.latex import compile_tex, make_document
import pymupdf


@unittest.skipUnless(XELATEX, 'XeLaTeX is required for physical layout checks')
class ChoicePdfTests(unittest.TestCase):
    def test_column_alignment_spacing_and_width_fallback(self):
        cases = json.loads(Path(__file__).with_name('choice_cases.json').read_text(encoding='utf-8'))
        selected = [cases[0]['text'], cases[1]['text'], cases[3]['text']]
        selected[0] = r'已知圆弧 $\wideparen{AC}$，' + selected[0]
        selected += [r'宽度检查\choiceblank\beikechoices{4}' + '{$1234567890123456789012345$}' * 4,
                     r'宽度检查\choiceblank\beikechoices{2}' + '{$12345678901234567890123456789012345678901234567890$}' * 4]
        items = [dict(id=str(n), title='选项排版', kind='exercise', review='已校对', difficulty='简单',
                      latex=text + r'\newpage') for n, text in enumerate(selected)]
        # Force pages between cases outside the question minipages.
        tex = make_document(items, title='选择题三种排版核验', spacing=False)
        tex = tex.replace(r'\newpage' + '\n\n' + r'\end{minipage}\par', r'\end{minipage}\par\newpage')
        folder = compile_tex(tex)
        measurements = []
        with pymupdf.open(folder / 'lesson.pdf') as document:
            self.assertEqual(len(document), 5)
            for page, columns in zip(document, [4, 2, 1, 2, 1]):
                boxes = [page.search_for(letter + '.')[0] for letter in 'ABCD']
                x, y = [box.x0 for box in boxes], [box.y0 for box in boxes]
                self.assertTrue(all(box.x1 < page.rect.width - 65 for box in boxes))
                if columns == 4:
                    self.assertLess(max(y) - min(y), 1)
                    gaps = [x[n+1] - x[n] for n in range(3)]
                    self.assertGreater(min(gaps), 100)  # Full-width spread, not \quad.
                    self.assertLess(max(gaps) - min(gaps), 1)
                elif columns == 2:
                    self.assertAlmostEqual(x[0], x[2], delta=1)
                    self.assertAlmostEqual(x[1], x[3], delta=1)
                    self.assertAlmostEqual(y[0], y[1], delta=1)
                    self.assertAlmostEqual(y[2], y[3], delta=1)
                    self.assertGreater(y[2] - y[0], 15)
                    self.assertGreater(x[1] - x[0], 200)
                else:
                    self.assertLess(max(x) - min(x), 1)
                    self.assertTrue(all(y[n+1] - y[n] > 15 for n in range(3)))
                measurements.append(dict(page=page.number+1, columns=columns, x=x, y=y))
        log = (folder / 'lesson.log').read_text(encoding='utf-8', errors='replace')
        self.assertNotIn('Overfull \\hbox', log)
        (DATA / 'choice-layout-measurements.json').write_text(json.dumps(dict(pdf=str(folder / 'lesson.pdf'), pages=measurements), indent=2), encoding='utf-8')
        print('Choice layout PDF:', folder / 'lesson.pdf')


if __name__ == '__main__':
    unittest.main()
