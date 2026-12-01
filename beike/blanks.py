"""Standardize answer spaces without changing underlined mathematical content."""
import re

ANSWER_BLANK = r'\underline{\hspace{3cm}}'
_SPACE = r'(?:\s|~|\\(?:hspace\*?\s*\{\s*(?:\d+(?:\.\d*)?|\.\d+)\s*(?:cm|mm|pt|em|ex|in)\s*\}|qquad\b|quad\b|enspace\b|space\b|[,;:! ]))'
_BLANK = re.compile(r'(?<!\\)(?:\\blank(?![A-Za-z])(?:\{\})?|\\underline\s*\{'+_SPACE+r'*\}|_{3,}|＿{2,})')
_PROTECTED = re.compile(r'(\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}|(?<!\\)%[^\n]*)')


def format_blanks(text):
    return ''.join(part if n % 2 else _BLANK.sub(lambda _: ANSWER_BLANK, part)
                   for n, part in enumerate(_PROTECTED.split(text)))
