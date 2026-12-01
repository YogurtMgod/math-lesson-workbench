"""Compile shape-library regressions in an isolated BEIKE_HOME/qa folder."""
import os
from pathlib import Path
import unittest

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Use an isolated QA folder'
from beike.config import XELATEX
from beike.latex import compile_tex, make_diagram, make_document
import pymupdf


ELLIPSE_DIAGRAM = r'''\begin{tikzpicture}[>=Stealth]
\node[draw,ellipse,fill=violet!15] (A) at (0,2) {$y=ax^2$};
\node[draw,ellipse,fill=cyan!15] (B) at (0,0) {$y=a(x-h)^2+k$};
\draw[->] (A) -- (B);
\end{tikzpicture}'''


@unittest.skipUnless(XELATEX, 'XeLaTeX is required for shape rendering checks')
class TikzShapeTests(unittest.TestCase):
    def assert_ellipses_render(self, tex):
        folder = compile_tex(tex)
        with pymupdf.open(folder / 'lesson.pdf') as document:
            self.assertEqual(len(document), 1)
            ellipses = [drawing for drawing in document[0].get_drawings()
                        if sum(segment[0] == 'c' for segment in drawing['items']) == 4
                        and drawing['rect'].width > drawing['rect'].height]
            self.assertEqual(len(ellipses), 2)
        self.assertTrue((folder / 'complete.json').is_file())

    def test_lesson_with_ellipse_nodes(self):
        item = dict(id='ellipse-regression', title='抛物线的平移', kind='knowledge',
                    review='已校对', latex=r'平移前后的函数关系如下。',
                    tikz=ELLIPSE_DIAGRAM)
        self.assert_ellipses_render(make_document([item], spacing=False, final=True))

    def test_standalone_preview_with_ellipse_nodes(self):
        self.assert_ellipses_render(make_diagram(ELLIPSE_DIAGRAM))
