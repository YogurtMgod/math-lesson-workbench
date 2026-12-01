"""Remove only explicit source labels at the beginning of newly recognized exercises."""
import re

_NUMBER = r'(?:\$\s*)?[0-9０-９一二三四五六七八九十百]+(?:\s*\$)?'
_LABEL = r'(?:(?:例题|例|典例|练习|变式|题目)\s*' + _NUMBER + r'|第\s*' + _NUMBER + r'\s*题)'
_PREFIX = re.compile(r'^\s*(?:\\noindent\s*)?(?:'
                     r'\\(?:textbf|mbox|text)\s*\{\s*[【\[]?\s*' + _LABEL + r'\s*[】\]]?\s*\}'
                     r'|[【\[]\s*' + _LABEL + r'\s*[】\]]'
                     r'|' + _LABEL + r'(?![0-9０-９一二三四五六七八九十百]|\s*(?:中|的|所|给出|可知)))'
                     r'\s*[.．、:：]?\s*')


def strip_source_label(text):
    return _PREFIX.sub('', text, count=1)
