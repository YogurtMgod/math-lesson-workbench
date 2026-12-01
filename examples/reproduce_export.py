"""Export an original two-page example through the workbench's local HTTP handler."""
import argparse
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
from statistics import mean
import sys
import tempfile
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def run(work_dir):
    work_dir.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix='lesson-demo-', dir=work_dir))
    os.environ['BEIKE_HOME'] = str(run_dir)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from beike.config import DATA
    from beike.library import import_pdf
    from beike.recognition import save_content
    from beike.server import Handler
    from beike.store import initialize, one, rows
    import pymupdf

    initialize()
    source = run_dir / 'example-source.pdf'
    texts = ['知识点：两个数的算术平均数等于它们的和除以二。',
             '习题：两组数据为（2，4）和（1，5）。分别求出两组的平均数。']
    with pymupdf.open() as document:
        for text in texts:
            page = document.new_page()
            page.insert_textbox((56, 76, 505, 230), text, fontname='china-s', fontsize=16)
        document.set_toc([[1, '算术平均数', 1], [1, '练习', 2]])
        document.save(source)

    title = '平均数 · 原创样例'
    book_id = import_pdf(source, 'mixed', '初中', title=title)
    book = one('SELECT * FROM books WHERE id=?', (book_id,))
    ids = []
    for page, (kind, name, latex) in enumerate([
        ('knowledge', '算术平均数', r'两个数 $a,b$ 的算术平均数为 $\frac{a+b}{2}$。'),
        ('exercise', '比较两组数据', r'两组数据为 $(2,4)$ 和 $(1,5)$。分别求出两组的平均数。'),
    ], 1):
        item = {'kind': kind, 'title': name, 'page': page, 'source_number': str(page),
                'latex': latex, 'tikz': '', 'difficulty': '简单', 'figure_required': False, 'notes': ''}
        # Hand-authored annotation isolates the import, selection and export behavior.
        annotation = {'complete': True, 'notes': '', 'items': [item]}
        save_content(book, annotation, page, page)
        save_content(book, annotation, page, page)
        ids.append(one('SELECT id FROM items WHERE book_id=? AND source_page=?', (book_id, page))['id'])
    if len(rows('SELECT id FROM items')) != 2:
        raise AssertionError('重复导入后数量错误')
    if mean([2, 4]) != 3 or mean([1, 5]) != 3:
        raise AssertionError('样例算术检查失败')

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with urlopen(base + '/api/bootstrap', timeout=20) as response:
            session = json.load(response)
        def export(selected):
            request = Request(base + '/api/export', data=json.dumps({
                'title': '平均数练习', 'ids': selected, 'spacing': True,
            }).encode(), headers={'Content-Type':'application/json', 'X-Beike-Token':session['token']})
            with urlopen(request, timeout=180) as response:
                return json.load(response)
        try:
            export([])
        except HTTPError as exc:
            if exc.code != 400:
                raise
        else:
            raise AssertionError('空选题应当被拒绝')
        record = export(ids)
        if not record['pdf']:
            raise RuntimeError(record['warning'])
        with urlopen(base + record['pdf'], timeout=10) as response:
            pdf = response.read()
        folder = DATA / 'exports' / record['id']
        with pymupdf.open(stream=pdf, filetype='pdf') as document:
            page_count = len(document)
            if not page_count or not any(page.get_text().strip() for page in document):
                raise ValueError('导出 PDF 缺少可读内容')
        snapshot = json.loads((folder / 'sources.json').read_text('utf-8'))
        source_map = [{k: entry[k] for k in ('kind','title','source_title','source_page')} for entry in snapshot['items']]
        if [(entry['source_title'],entry['source_page']) for entry in source_map] != [(title,1),(title,2)]:
            raise AssertionError('书名或原页与选题不符')
        (run_dir / 'source-map.json').write_text(json.dumps(source_map, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'source':str(source), 'export':str(folder), 'source_map':str(run_dir / 'source-map.json'),
                          'pages':page_count,'items':len(ids),'empty_selection':400,
                          'annotation':'hand-authored'},ensure_ascii=False))
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--work-dir', required=True, type=Path)
    run(parser.parse_args().work_dir.resolve())
