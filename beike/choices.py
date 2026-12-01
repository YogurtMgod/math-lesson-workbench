"""Recognize unambiguous option blocks without changing the stored source."""
import re

MATH = re.compile(r'(?<!\\)\$(?!\$)(?:\\.|[^$])*?(?<!\\)\$|\\\([\s\S]*?\\\)')
LABEL = re.compile(r'^\s*(?:\\mathrm\{([ABCD])\}\.|\\mathrm\{([ABCD])\.\}|([ABCD])\.)')
SPACE = r'(?:\s|\\(?:qquad|quad|par|noindent|hfill|smallskip|medskip)\b|\\hspace\*?\{[^{}]*\}|\\\\(?:\[[^\]]*\])?)'


def trim_space(text):
    return re.sub(SPACE + r'+$', '', re.sub('^' + SPACE + '+', '', text)).strip()


def arguments(text, cursor, count):
    result = []
    for _ in range(count):
        while cursor < len(text) and text[cursor].isspace():
            cursor += 1
        if cursor >= len(text) or text[cursor] != '{':
            return None
        start = cursor = cursor + 1
        depth = 1
        while cursor < len(text) and depth:
            if text[cursor] == '\\':
                cursor += 2  # Escaped braces do not open/close an argument.
                continue
            depth += (text[cursor] == '{') - (text[cursor] == '}')
            cursor += 1
        if depth:
            return None
        result.append(text[start:cursor - 1])
    return result, cursor


def choice_columns(options):
    """Only very short numeric answers get four columns; statements get one."""
    if all(r'\begin{tikzpicture}' in option for option in options):
        return 4  # XeLaTeX measures drawings and falls back to two or one column.
    short = r'[+-]?(?:\d{1,2}(?:\.\d{1,2})?|\\(?:dfrac|frac)\{\d\}\{\d\})'
    simple = []
    for option in options:
        compact = re.sub(r'\s|\$|\\[()]', '', option)
        simple.append(bool(re.fullmatch(short, compact)))
        chinese = len(re.findall(r'[\u4e00-\u9fff]', option))
        visible = re.sub(r'\\[A-Za-z]+|[{}$\s]', '', option)
        if (chinese >= 8 or len(visible) + chinese >= 34
                or re.search(r'当|如果|若|任意|存在|仅有|正确|错误|不一定|\\begin\{|\\\[|\$\$', option)):
            return 1
    return 4 if all(simple) else 2


def split_choices(text):
    """Return (prefix, four mixed-text/math options, suffix, columns) or None.

    Existing example tables are deliberately left intact. Ambiguous/incomplete
    labels are not rewritten; diagram blocks after the options stay outside.
    """
    macro = re.search(r'\\(choiceoptions|twoc|fourc|beikechoices|beikefigurechoices)\b', text)
    if macro:
        parsed = arguments(text, macro.end(), 5 if macro[1] in ('beikechoices', 'beikefigurechoices') else 4)
        if not parsed:
            return None
        options, end = parsed
        columns = None
        if macro[1] in ('beikechoices', 'beikefigurechoices'):
            if options[0] not in ('1', '2', '4'):
                return None
            columns, options = int(options[0]), options[1:]
        elif macro[1] in ('twoc', 'fourc'):
            columns = 2 if macro[1] == 'twoc' else 4
            options = ['$' + option + '$' for option in options]
        return text[:macro.start()], options, text[end:], columns or choice_columns(options)

    if re.search(r'\\begin\{(?:tabular\*?|longtable|enumerate|itemize)\}', text):
        return None
    labels = []
    pictures = list(re.finditer(r'\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}', text))
    for match in MATH.finditer(text):
        if any(picture.start() <= match.start() < picture.end() for picture in pictures):
            continue
        math = match[0][1:-1] if match[0].startswith('$') else match[0][2:-2]
        label = LABEL.match(math)
        if label:
            rest = re.sub(r'^(?:\s|\\[,;! ]|\\(?:quad|qquad)\b)+', '', math[label.end():])
            labels.append((match.start(), match.end(), next(g for g in label.groups() if g),
                           '$' + rest + '$' if rest else ''))
    if [label[2] for label in labels] != list('ABCD'):
        return None
    end = len(text)
    trailing = re.search(r'\s*(?=\\(?:begin\{(?:tikzpicture|center|figure)\}|vspace\b|newpage\b))', text[labels[-1][1]:])
    if trailing:
        end = labels[-1][1] + trailing.start()
    options = [trim_space(label[3] + text[label[1]:labels[n+1][0] if n < 3 else end])
               for n, label in enumerate(labels)]
    if not all(options) or any(re.search(r'(?<!\\)&|\\(?:item|qitem)\b', option) for option in options):
        return None
    return text[:labels[0][0]], options, text[end:], choice_columns(options)


def format_choices(text):
    block = split_choices(text)
    if not block:
        return text
    prefix, options, suffix, columns = block
    command = r'\beikefigurechoices' if any(r'\begin{tikzpicture}' in option for option in options) else r'\beikechoices'
    return prefix.rstrip() + '\n' + command + '{' + str(columns) + '}' + ''.join('{' + option + '}' for option in options) + '\n' + suffix.lstrip()
