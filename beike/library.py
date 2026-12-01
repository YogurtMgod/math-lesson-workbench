import re
import time
from pathlib import Path
import pymupdf
from .config import PROJECT, DATA
from .store import db, rows, one, uid, get_setting
from .materials import removed_source_key, LIBRARY_LOCK

TOC_HINTS = {
    '27版一遍过选修一': (3, 4, 6),
    '25五三初中同步-9上': (4, 5, 10),
    '26一遍过-9上': (2, 4, 4),
    '26挑战压轴题精讲解读-中考数学': (6, 10, 11),
    '2023版《初中知识清单》数学': (6, 17, 20),
    '一本涂书': (1, 6, 6),
}


def import_pdf(path, kind, stage, title=None):
    path = Path(path).resolve()
    existing = rows('SELECT * FROM books WHERE path=?', (str(path),))
    if existing:
        return existing[0]['id']
    if kind not in ('knowledge', 'exercise', 'mixed') or stage not in ('初中', '高中'):
        raise ValueError('请选择书籍类型和学段')
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError('此 PDF 已加密，请先提供可正常打开的版本')
        count = len(document)
        if not count:
            raise ValueError('PDF 没有页面')
        toc = [(level, name, page) for level, name, page in document.get_toc()
               if 1 <= page <= count and not re.fullmatch(r'[\d\s_-]+', name)]
    book_id = uid()
    with db() as c:
        c.execute('INSERT INTO books(id,title,kind,stage,path,pages,created) VALUES(?,?,?,?,?,?,?)',
                  (book_id, title or path.stem, kind, stage, str(path), count, time.time()))
    if toc:
        replace_chapters(book_id, [{'title': name, 'start_page': page, 'level': level}
                                   for level, name, page in toc], 'PDF 书签')
    else:
        replace_chapters(book_id, [{'title': '全书 · 目录待识别', 'start_page': 1, 'end_page': count, 'level': 1}], '待识别')
    return book_id


def replace_chapters(book_id, chapters, source):
    book = one('SELECT * FROM books WHERE id=?', (book_id,))
    if not chapters or len(chapters) > 1200:
        raise ValueError('目录不能为空，且不能超过 1200 条')
    normalized = []
    for n, ch in enumerate(chapters):
        start = int(ch['start_page'])
        level = max(1, min(4, int(ch.get('level', 1))))
        following = next((int(x['start_page']) for x in chapters[n+1:] if int(x.get('level', 1)) <= level), book['pages'] + 1)
        end = int(ch.get('end_page') or max(start, following - 1))
        if not 1 <= start <= end <= book['pages'] or not str(ch['title']).strip():
            raise ValueError('章节标题不能为空，页码必须位于 PDF 范围内')
        normalized.append((uid(), book_id, str(ch['title']).strip()[:200], start, end, level, n, source))
    with LIBRARY_LOCK, db() as c:
        c.execute('UPDATE items SET chapter_id=NULL WHERE book_id=?', (book_id,))
        c.execute('DELETE FROM chapters WHERE book_id=?', (book_id,))
        c.executemany('INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?)', normalized)
        for item in c.execute('SELECT id,source_page FROM items WHERE book_id=?', (book_id,)).fetchall():
            options = [ch for ch in normalized if ch[3] <= item['source_page'] <= ch[4]]
            if options:
                chosen = max(options, key=lambda ch: (ch[5], ch[3]))
                c.execute('UPDATE items SET chapter_id=? WHERE id=?', (chosen[0], item['id']))
        c.execute('UPDATE books SET toc_status=? WHERE id=?', (source, book_id))


def chapter_family(chapter_id):
    chapter = one('SELECT * FROM chapters WHERE id=?', (chapter_id,))
    all_chapters = rows('SELECT * FROM chapters WHERE book_id=? ORDER BY position', (chapter['book_id'],))
    end = next((c['position'] for c in all_chapters if c['position'] > chapter['position'] and c['level'] <= chapter['level']), 2147483647)
    return [c['id'] for c in all_chapters if chapter['position'] <= c['position'] < end]


def clean_sample(body):
    figures = re.findall(r'\\includegraphics(?:\[[^\]]*\])?\{[^}]+\}', body)
    body = re.sub(r'\\begin\{figure\}.*?\\end\{figure\}', '', body, flags=re.S)
    body = re.sub(r'\\includegraphics(?:\[[^\]]*\])?\{[^}]+\}', '', body)
    body = re.sub(r'\\vspace\*?\{[^}]*\}|\\newpage|\\clearpage', '', body)
    body = re.sub(r'\\end\{document\}.*', '', body, flags=re.S)
    return body.strip(), bool(figures)


VECTOR_ARROW = r'''\begin{tikzpicture}[>=Stealth,scale=0.85]
\coordinate (A) at (0,0);\coordinate (B) at (2.5,1.6);
\draw[->,thick] (A)--node[above left]{$\bm a$}(B);
\fill (A) circle(1.4pt) node[below left]{$A$};
\fill (B) circle(1.4pt) node[above right]{$B$};
\end{tikzpicture}'''


def seed_examples():
    root = PROJECT / '教案示例库'
    identity = str(root)
    if get_setting(removed_source_key(identity)) or rows('SELECT id FROM books WHERE path=?', (identity,)):
        return
    files = sorted(root.glob('*.tex'))
    if not files:
        return
    book_id = uid()
    with db() as c:
        c.execute('INSERT INTO books VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (book_id, '我的教案示例库', 'mixed', '初高中', identity, 0, 'samples', '已有源码', '源文件章节', time.time()))
        for n, file in enumerate(files):
            source = file.read_text(encoding='utf-8-sig')
            topic = file.stem.replace('的latex代码', '').replace('latex代码', '')
            chapter_id = uid()
            c.execute('INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?)', (chapter_id, book_id, topic, 0, 0, 1, n, '源文件章节'))
            body = source.split(r'\begin{document}', 1)[-1]
            practice = re.search(r'\\section\*?\{[^}]*练习[^}]*\}', body)
            knowledge = body[:practice.start()] if practice else body.split(r'\qitem{', 1)[0]
            headings = list(re.finditer(r'^\\subsection\*\{(.+)\}\s*$', knowledge, re.M))
            records = []
            for i, match in enumerate(headings):
                title = re.sub(r'\$.*?\$', '', match[1]).strip()
                text = knowledge[match.end():headings[i+1].start() if i+1 < len(headings) else len(knowledge)]
                text = re.split(r'\\section\*?', text)[0]
                records.append(('knowledge', title or f'知识点 {i+1}', text, i))
            questions = list(re.finditer(r'\\qitem\{(\d+)\}', body))
            for i, match in enumerate(questions):
                text = body[match.end():questions[i+1].start() if i+1 < len(questions) else len(body)]
                records.append(('exercise', f'{topic} · 习题 {match[1]}', text, i))
            for kind, title, text, index in records:
                latex, needs_figure = clean_sample(text)
                if not latex:
                    continue
                tikz = VECTOR_ARROW if topic == '空间向量' and title == '空间向量的概念' else ''
                difficulty = '难' if ('证明' in latex or len(latex) > 1700) else ('简单' if len(latex) < 220 else '中档')
                review = '待重绘' if needs_figure and not tikz else ('待校对' if tikz else '已有源码')
                c.execute('INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (uid(), book_id, chapter_id, kind, title, latex, tikz, difficulty, '初步标注', review,
                           int(needs_figure), 0, f'{file.name}:{kind}:{index}', '来源：' + file.name, time.time()))


def discover():
    seed_examples()
    found = []
    for folder, kind in [('知识点书籍', 'knowledge'), ('习题书籍', 'exercise')]:
        for path in sorted((PROJECT / folder).glob('**/*.pdf')):
            if get_setting(removed_source_key(path)):
                continue
            stage = '初中' if '初中' in path.parts else '高中'
            found.append(import_pdf(path, kind, stage))
    return found


def render_page(book_id, page, scale=1.5):
    book = one('SELECT * FROM books WHERE id=?', (book_id,))
    page = int(page)
    if book['source'] != 'pdf' or not 1 <= page <= book['pages']:
        raise ValueError('无效的原书页码')
    cache = DATA / 'previews' / f'{book_id}-{page}-{scale}.png'
    if not cache.exists():
        with pymupdf.open(book['path']) as document:
            document[page-1].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).save(cache)
    return cache
