"""Connect legacy labelled figure panels to their choice block without editing source."""
import re
from .choices import arguments, split_choices

PICTURE = r'\begin{tikzpicture}'
_CAPTION = re.compile(r'\\node\b[^;]*?\{\s*\$\s*(?:\\mathrm\{([ABCD])\}|([ABCD]))\.?\s*\$\s*\}\s*;')


def placeholder_options(options):
    for letter, option in zip('ABCD', options):
        plain = re.sub(r'\\(?:mathrm|text)\{([^{}]*)\}', r'\1', option)
        plain = re.sub(r'[\s$（）()。.]|\\[()]', '', plain)
        if plain not in ('', '见下图', '见图', '如图', '如图所示', '图示', '下图', '图' + letter, letter + '图'):
            return False
    return True


def labelled_panels(tikz):
    """Accept four individually captioned panels, or an explicit A/B/C/D label loop.

    Four point names within a single geometry diagram are not four choices.
    """
    source = re.sub(r'(?<!\\)%[^\n]*', '', tikz)
    for environment in ('scope', 'tikzpicture'):
        panels = re.findall(r'\\begin\{' + environment + r'\}[\s\S]*?\\end\{' + environment + r'\}', source)
        letters = []
        for panel in panels:
            captions = list(_CAPTION.finditer(panel))
            # A panel may also contain point C (for example a circle's centre).
            # Its final standalone node is the panel caption, before the closing tag.
            if (captions and r'\draw' in panel
                    and panel[captions[-1].end():].strip() == '\\end{' + environment + '}'):
                letters.append(captions[-1][1] or captions[-1][2])
        if sorted(letters) == list('ABCD'):
            return True
    for loop in re.finditer(r'\\foreach\s+((?:\\[A-Za-z]+\s*/\s*)*\\[A-Za-z]+)\s+in\s*', source):
        parsed = arguments(source, loop.end(), 2)
        if not parsed:
            continue
        (values, body), _ = parsed
        variables = re.findall(r'\\[A-Za-z]+', loop[1])
        entries = [entry.strip().split('/') for entry in values.split(',')]
        if len(entries) != 4 or any(len(entry) != len(variables) for entry in entries):
            continue
        for n, variable in enumerate(variables):
            if [entry[n].strip() for entry in entries] == list('ABCD'):
                if (r'\begin{scope}' in body and r'\draw' in body
                        and re.search(r'\\node\b[^;]*\{\s*\$\s*' + re.escape(variable) + r'\s*\$\s*\}\s*;', body)):
                    return True
    return False


def connect_choice_figures(text, tikz, final=False):
    block = split_choices(text)
    if not block:
        return text, tikz, False
    prefix, options, suffix, _ = block
    if placeholder_options(options):
        if tikz and labelled_panels(tikz):
            # Keep the original vector drawing and its labels, including any stem figure.
            return prefix.rstrip() + '\n\\begin{center}\n' + tikz + '\n\\end{center}\n' + suffix.lstrip(), '', True
        if final:
            raise ValueError('选图题的 A/B/C/D 与插图尚未明确对应，请在各选项中填写对应 TikZ 图，或为四幅选项图补全字母标注后再生成')
    if any(PICTURE in option for option in options):
        if tikz:
            # With explicit option drawings, the separate field contains the stem figure.
            start = len(prefix)
            text = prefix.rstrip() + '\n\\begin{center}\n' + tikz + '\n\\end{center}\n' + text[start:]
        return text, '', True
    return text, tikz, False
