"""Real vector-layout checks; always use an isolated BEIKE_HOME under qa."""
import os
from pathlib import Path
import unittest

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts
from beike.config import XELATEX
from beike.latex import compile_tex, make_document
from tests.test_choice_figures import item, picture
import pymupdf


@unittest.skipUnless(XELATEX, 'XeLaTeX is required')
class ChoiceFigurePdfTests(unittest.TestCase):
    def test_letters_stay_under_their_figures_in_all_column_layouts(self):
        items = [item(r'选择正确图形\choiceblank\choiceoptions' + ('{'+picture(width)+'}')*4 + r'\newpage') for width in (2, 4, 9)]
        tex = make_document(items, title='选图题排版验证', spacing=False, final=True)
        tex = tex.replace(r'\newpage'+'\n\n'+r'\end{minipage}\par', r'\end{minipage}\par\newpage')
        folder = compile_tex(tex)
        with pymupdf.open(folder/'lesson.pdf') as doc:
            self.assertEqual(len(doc), 3)
            for page, columns in zip(doc, (4, 2, 1)):
                labels = [page.search_for(c+'.')[0] for c in 'ABCD']
                rects = [path['rect'] for path in page.get_drawings() if path['rect'].height > 20 and path['rect'].width > 20]
                self.assertEqual(len(rects), 4)
                for label, rect in zip(labels, rects):
                    self.assertAlmostEqual((label.x0+label.x1)/2, (rect.x0+rect.x1)/2, delta=1)
                    self.assertGreater(label.y0, rect.y1)
                    self.assertLess(label.y0-rect.y1, 15)
                    self.assertGreater(rect.x0, 65)
                    self.assertLess(rect.x1, page.rect.width-65)
                x, y = [b.x0 for b in labels], [b.y0 for b in labels]
                if columns == 4:
                    self.assertLess(max(y)-min(y), 1)
                    self.assertTrue(all(x[n+1]-x[n] > 100 for n in range(3)))
                elif columns == 2:
                    self.assertAlmostEqual(y[0], y[1], delta=1)
                    self.assertAlmostEqual(x[0], x[2], delta=1)
                    self.assertAlmostEqual(x[1], x[3], delta=1)
                    self.assertGreater(y[2]-y[0], 25)
                else:
                    self.assertLess(max(x)-min(x), 1)
                    self.assertTrue(all(y[n+1]-y[n] > 25 for n in range(3)))
        self.assertNotIn('Overfull \\hbox', (folder/'lesson.log').read_text(encoding='utf-8', errors='replace'))
        print('Figure choice PDF:', folder/'lesson.pdf')
