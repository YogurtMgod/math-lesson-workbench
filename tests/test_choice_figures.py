import unittest
from beike.choice_figures import connect_choice_figures, labelled_panels, placeholder_options
from beike.choices import format_choices, split_choices
from beike.latex import make_document


def picture(width=2):
    return r'\begin{tikzpicture}\draw (0,0) rectangle (' + str(width) + r',1);\end{tikzpicture}'


def item(latex, tikz=''):
    return dict(id='figure-test', kind='exercise', review='待校对', title='选图题', difficulty='简单',
                figure_required=True, latex=latex, tikz=tikz)


class ChoiceFigureTests(unittest.TestCase):
    def test_labelled_panels_replace_placeholders_once(self):
        drawing = r'\begin{tikzpicture}' + ''.join(
            r'\begin{scope}[xshift=' + str(n*3) + r'cm]\draw (0,0)--(1,1);\node at (0,-1) {$' + letter + r'$};\end{scope}'
            for n, letter in enumerate('ABCD')) + r'\end{tikzpicture}'
        for options in ([r'图 $'+c+'$' for c in 'ABCD'], ['见下图']*4, ['']*4):
            source = item(r'题干\choiceblank\choiceoptions' + ''.join('{'+o+'}' for o in options) + '补充条件。', drawing)
            before = dict(source)
            for final in (False, True):
                tex = make_document([source], final=final)
                body = tex.split(r'\begin{document}', 1)[1]
                self.assertEqual(body.count(drawing), 1)
                self.assertNotIn(r'\beikechoices', body)
                self.assertNotIn('见下图', body)
                self.assertLess(body.index(drawing), body.index('补充条件'))
                self.assertEqual(source, before)

    def test_foreach_label_mapping_and_geometry_point_names(self):
        drawing = r'\begin{tikzpicture}\foreach \s/\lab in {0/A,3/B,6/C,9/D}{\begin{scope}[xshift=\s cm]\draw (0,0)--(1,1);\node at (0,-1) {$\lab$};\end{scope}}\end{tikzpicture}'
        self.assertTrue(labelled_panels(drawing))
        labelled = r'\begin{tikzpicture}' + ''.join(r'\begin{scope}\draw (0,0) circle (1);\node at (0,0) {$C$};\node at (0,-2) {$'+c+r'$};\end{scope}' for c in 'ABCD') + r'\end{tikzpicture}'
        self.assertTrue(labelled_panels(labelled))
        geometry = r'\begin{tikzpicture}\draw (0,0) rectangle (1,1);' + ''.join(r'\node at (0,0) {$'+c+'$};' for c in 'ABCD') + r'\end{tikzpicture}'
        self.assertFalse(labelled_panels(geometry))
        self.assertFalse(labelled_panels(drawing.replace('9/D', '9/C')))
        self.assertFalse(labelled_panels('% '+drawing))
        source = r'题干\choiceblank\choiceoptions{见下图}{见下图}{见下图}{见下图}'
        with self.assertRaises(ValueError):
            connect_choice_figures(source, geometry, final=True)
        self.assertEqual(connect_choice_figures(source, geometry)[:2], (source, geometry))

    def test_explicit_option_drawings_and_separate_stem(self):
        options = [picture(n) for n in (1, 2, 3, 4)]
        source = r'已知如图\choiceblank\choiceoptions' + ''.join('{'+o+'}' for o in options)
        stem = r'\begin{tikzpicture}\draw (0,0) circle (1);\end{tikzpicture}'
        tex = make_document([item(source, stem)], final=True)
        body = tex.split(r'\begin{document}', 1)[1]
        self.assertEqual(body.count(stem), 1)
        self.assertLess(body.index(stem), body.index(r'\beikefigurechoices'))
        for option in options:
            self.assertEqual(body.count(option), 1)
        formatted = format_choices(source)
        self.assertEqual(split_choices(formatted)[1], options)
        self.assertEqual(format_choices(formatted), formatted)
        self.assertNotIn('待重绘', body)

    def test_text_choices_and_mismatched_figure_references_are_preserved(self):
        self.assertFalse(placeholder_options(['图 B','图 A','图 C','图 D']))
        self.assertFalse(placeholder_options(['图形向左平移','图形向右平移','图形不变','图形对称']))
        source = r'如图选择\choiceblank\choiceoptions{$1$}{$2$}{$3$}{$4$}'
        self.assertEqual(connect_choice_figures(source, picture())[:2], (source, picture()))

    def test_labels_inside_tikz_are_not_parsed_as_text_choices(self):
        drawing = r'\begin{tikzpicture}' + ''.join(r'\node at (0,0) {$\mathrm{'+c+r'}.\ 1$};' for c in 'ABCD') + r'\end{tikzpicture}'
        self.assertIsNone(split_choices(drawing))
