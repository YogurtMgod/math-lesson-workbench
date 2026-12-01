"""Resumable, explicit Codex vision jobs. Never inspect authentication files."""
import json
import os
import re
import subprocess
from pathlib import Path
import threading
import time
from contextlib import ExitStack
from .config import find_codex, DATA
from .store import db, rows, one, uid, get_setting, set_setting
from .library import render_page, replace_chapters, TOC_HINTS
from .latex import validate_fragment, FragmentValidationError
from .models import settings as model_settings, job_settings, call_api, validate_result, _ResultFormatError
from .materials import item_kind, require_material, LIBRARY_LOCK, ACTIVE_JOBS, LIVE_BOOK_SQL
from .runtime_control import run_process, cancellable, STOPPING, Cancellation, Cancelled
from .visual_review import review_if_enabled, ReviewRejected, history_deletion_guard
from .content_style import strip_source_label
from .figure_detail import refine_figures, FigureUnclear

FLAGS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
_status_cache = (0, False, None)
_wakeup = threading.Event()
_job_cancellations = {}
DEFERRED_PREFIX = 'deferred-page:'


class _TocRecognitionError(ValueError):
    """Unreadable directory/pages, distinct from provider or login failures."""


def deferred_key(book_id, page):
    return f'{DEFERRED_PREFIX}{book_id}:{page}'


def deferred_pages(book_id=None):
    books = {b['id']: b['title'] for b in rows('SELECT b.id,b.title FROM books b WHERE ' + LIVE_BOOK_SQL)}
    pending = []
    for row in rows('SELECT value FROM settings WHERE key LIKE ?', (DEFERRED_PREFIX + '%',)):
        entry = json.loads(row['value'])
        if entry['book_id'] in books and (book_id is None or entry['book_id'] == book_id):
            pending.append(dict(entry, book_title=books[entry['book_id']]))
    return sorted(pending, key=lambda entry: (entry['book_title'], entry['page']))


def defer_page(job, page, reason):
    """Keep rejected content out of the library; persist the gap and cursor together."""
    if job['kind'] != 'content' or not job['start_page'] <= page <= job['end_page']:
        raise ValueError('只能暂缓当前内容任务范围内的页面')
    key = deferred_key(job['book_id'], page)
    with db() as c:
        if c.execute('SELECT 1 FROM processed_pages WHERE book_id=? AND page=?', (job['book_id'], page)).fetchone():
            raise ValueError('该页已经入库，不能标记为暂缓')
        previous = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        entry = {'book_id': job['book_id'], 'page': page, 'job_id': job['id'],
                 'reason': str(reason)[:600], 'created': json.loads(previous[0])['created'] if previous else time.time()}
        c.execute('INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                  (key, json.dumps(entry, ensure_ascii=False)))
        c.execute('UPDATE jobs SET next_page=?,message=? WHERE id=?',
                  (page + 1, f'第 {page} 页已暂缓，留待共同核对；继续其余页面', job['id']))
        c.execute("UPDATE books SET status='部分已识别 · 有待共同核对页' WHERE id=?", (job['book_id'],))


def login_status(refresh=False):
    global _status_cache
    executable = find_codex()
    if not executable:
        return {'available': False, 'logged_in': False, 'message': '未找到 Codex 命令行'}
    if not refresh and _status_cache[2] == executable and time.time() - _status_cache[0] < 20:
        return {'available': True, 'logged_in': _status_cache[1]}
    try:
        p = subprocess.run([executable, 'login', 'status'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=15, creationflags=FLAGS)
        ok = p.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    _status_cache = (time.time(), ok, executable)
    return {'available': True, 'logged_in': ok}


def open_login():
    executable = find_codex()
    if not executable:
        raise ValueError('没有找到 Codex 命令行')
    if login_status(True)['logged_in']:
        return {'message': 'Codex 已登录，无需重复登录；可直接识别资料'}
    # Visible only because the user explicitly clicked the interactive login action.
    command = "& '" + executable.replace("'", "''") + "' login"
    subprocess.Popen(['powershell.exe', '-NoProfile', '-NoExit', '-Command', command],
                     creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0))
    return {'message': '已打开官方登录窗口，请在浏览器完成登录后刷新状态'}


def obj(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False}


STR = {'type': 'string'}
INT = {'type': 'integer'}
TOC_SCHEMA = obj({'chapters': {'type': 'array', 'items': obj({'title': STR, 'start_page': INT, 'level': INT})},
                  'directory_status': {'type': 'string', 'enum': ['found', 'absent', 'unclear']},
                  'page_number_kind': {'type': 'string', 'enum': ['pdf', 'printed', 'per_paper', 'answer', 'mixed', 'unknown']},
                  'page_numbers_confirmed': {'type': 'boolean'}, 'notes': STR})
TOC_SCAN_BATCH = 8
TOC_SCAN_SCHEMA = obj({'pages': {'type': 'array', 'items': obj({
    'page': INT, 'page_kind': {'type': 'string', 'enum': ['body', 'directory', 'answer', 'blank', 'other', 'unclear']},
    'starts': {'type': 'array', 'items': obj({'chapter_index': INT, 'evidence': STR})}})}, 'notes': STR})
CONTENT_SCHEMA = obj({'complete': {'type': 'boolean'}, 'notes': STR, 'items': {'type': 'array', 'items': obj({
    'title': STR, 'page': INT, 'source_number': STR, 'latex': STR, 'tikz': STR,
    'difficulty': {'type': 'string', 'enum': ['简单', '中档', '难']},
    'figure_required': {'type': 'boolean'}, 'notes': STR})}})
MIXED_CONTENT_SCHEMA = obj({**CONTENT_SCHEMA['properties'], 'items': {'type': 'array', 'items': obj({
    **CONTENT_SCHEMA['properties']['items']['items']['properties'],
    'kind': {'type': 'string', 'enum': ['knowledge', 'exercise']}})}})


CODEX_RETRY_DELAYS = (3, 8)
_CODEX_FAILURES = {
    'connection': 'Codex 连接中断或网络超时',
    'service': 'Codex 服务暂时不可用',
    'rate_limit': 'Codex 请求暂时过于频繁',
    'quota': 'Codex 额度暂时不足，额度恢复后可继续任务',
    'login': 'Codex 登录失效，请重新登录后继续',
    'request': 'Codex 请求或命令参数不兼容，请检查模型和程序版本',
    'empty': 'Codex 未返回最终结果',
    'unknown': 'Codex 调用失败，未能确定原因，请检查网络和程序状态',
    'timeout': 'AI 处理超时，请稍后继续任务',
    'launch': 'Codex 程序已更新或无法启动，请稍后重试',
}


def _codex_events(stdout):
    """Only error events classify failures; never search generated lesson text."""
    errors, completed, failed, final = [], False, False, ''
    for line in (stdout or b'').decode('utf-8', errors='replace').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get('type')
        if kind in ('error', 'turn.failed'):
            errors.append(json.dumps(event.get('error', event.get('message', '')), ensure_ascii=False))
            if kind == 'turn.failed':
                failed, completed = True, False
        elif kind == 'turn.completed':
            completed, failed = True, False
        elif kind == 'item.completed':
            item = event.get('item')
            if isinstance(item, dict) and item.get('type') == 'agent_message' and item.get('phase') != 'commentary':
                if isinstance(item.get('text'), str):
                    final = item['text']
    return errors, completed, failed, final


def _codex_failure(errors, stderr):
    # stderr is examined in memory only. Persist fixed categories, never raw output.
    message = ('\n'.join(errors) if errors else (stderr or b'').decode('utf-8', errors='replace')).lower()
    for category, signals in (
        ('quota', ('usage limit', 'quota', 'try again at', 'credit balance', 'credits exhausted')),
        ('login', ('unauthorized', 'authentication failed', 'authentication_error', 'invalid token',
                   'token expired', 'refresh token', 'refresh_token', 'not logged in', 'please log in')),
        ('request', ('unexpected argument', 'unrecognized option', 'invalid_request', 'invalid schema',
                     'context_length_exceeded', 'context window', 'model_not_found', 'unsupported model',
                     'not supported', '403 forbidden', 'status 400')),
        ('rate_limit', ('rate limit', 'rate_limit', 'too many requests')),
        ('service', ('overloaded', 'service unavailable', 'internal server error', 'bad gateway',
                     'gateway timeout')),
        ('connection', ('stream disconnected', 'connection reset', 'connection closed', 'connection refused',
                        'connection aborted', 'error sending request', 'timed out', 'timeout',
                        'network', 'dns', 'websocket', 'failed to connect', 'incomplete stream')),
    ):
        if any(signal in message for signal in signals):
            return category
    status = re.search(r'\b(?:http(?:/\d(?:\.\d)?)?|status(?: code|_code)?)["\s:=]+(400|401|403|429|500|502|503|504)\b', message)
    if status:
        return {'400': 'request', '401': 'login', '403': 'request', '429': 'rate_limit'}.get(status[1], 'service')
    return 'unknown'


def _codex_diagnostic(path, attempt, started, category, returncode=None, retry_delay=None):
    try:
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'time': time.time(), 'attempt': attempt,
                                    'elapsed_seconds': round(time.monotonic() - started, 2),
                                    'category': category, 'exit_code': returncode,
                                    'retry_delay': retry_delay}) + '\n')
    except OSError:
        pass  # A diagnostic failure must not discard a valid recognition result.


def call_codex(prompt, images, schema, folder, *, timeout=1200, cancel=None, on_retry=None):
    if cancel:
        cancel.check()
    if not cancellable(login_status, cancel)['logged_in']:
        raise ValueError('请先登录 Codex，然后点击继续任务')
    folder.mkdir(parents=True, exist_ok=True)
    schema_path = folder / 'schema.json'
    schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding='utf-8')
    started = time.monotonic()
    deadline = started + timeout
    diagnostic = folder / ('call-' + uid() + '.jsonl')
    # All generated logs and result files are in F:. Authentication stays owned by Codex.
    env = dict(os.environ, RUST_LOG='error')
    for attempt in range(1, len(CODEX_RETRY_DELAYS) + 2):
        if cancel:
            cancel.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(_CODEX_FAILURES['timeout'] + '；已有内容和当前页进度已保留')
        executable = find_codex()
        if not executable:
            raise ValueError('未找到 Codex 命令行，请启动 Codex 后重试')
        # Each attempt has a new path: a previous attempt can never supply a stale result.
        output_path = folder / ('result-' + uid() + '.json')
        args = [executable, 'exec', '--ephemeral', '--ignore-user-config', '--skip-git-repo-check',
                '--sandbox', 'read-only', '--color', 'never', '--json', '-C', str(folder),
                '--output-schema', str(schema_path), '-o', str(output_path)]
        for image in images:
            args.extend(['-i', str(image)])
        args.append('-')
        try:
            p = run_process(args, input=prompt.encode('utf-8'), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=folder, env=env, timeout=remaining, creationflags=FLAGS, cancel=cancel)
        except (subprocess.TimeoutExpired, OSError) as error:
            category = 'timeout' if isinstance(error, subprocess.TimeoutExpired) else 'launch'
            _codex_diagnostic(diagnostic, attempt, started, category)
            raise ValueError(_CODEX_FAILURES[category] + '；已有内容和当前页进度已保留') from None
        if cancel:
            cancel.check()
        errors, completed, failed, final = _codex_events(p.stdout)
        category = _codex_failure(errors, p.stderr)
        # A completed turn may survive a CLI exit/write failure. Never consume a failed turn.
        if not failed and (completed or (p.returncode == 0 and not errors)):
            try:
                content = output_path.read_text(encoding='utf-8-sig') if output_path.exists() else ''
                recovered = not content.strip() and completed
                if recovered:
                    content = final
                if content.strip():
                    try:
                        result = json.loads(content)
                    except ValueError:
                        raise _ResultFormatError('AI 返回的结果不是有效 JSON，已有内容已保留') from None
                    validate_result(result, schema)
                    if recovered:
                        output_path.write_text(content, encoding='utf-8')
                    _codex_diagnostic(diagnostic, attempt, started, 'success', p.returncode)
                    return result
            except _ResultFormatError:
                _codex_diagnostic(diagnostic, attempt, started, 'format', p.returncode)
                raise
            except OSError:
                _codex_diagnostic(diagnostic, attempt, started, 'result_file', p.returncode)
                raise ValueError('AI 结果文件无法读写，已有进度已保留，请检查本机文件后重试') from None
            if category == 'unknown':
                category = 'empty'
        retryable = category in ('connection', 'service', 'rate_limit', 'empty')
        delay = CODEX_RETRY_DELAYS[attempt - 1] if retryable and attempt <= len(CODEX_RETRY_DELAYS) else None
        if delay is not None and deadline - time.monotonic() <= delay:
            delay = None
        _codex_diagnostic(diagnostic, attempt, started, category, p.returncode, delay)
        if delay is None:
            retries = f'（已自动重试 {attempt - 1} 次）' if attempt > 1 else ''
            raise ValueError(_CODEX_FAILURES[category] + retries + '；已有内容和当前页进度已保留，可稍后继续任务')
        if on_retry:
            on_retry(f'{_CODEX_FAILURES[category]}，{delay} 秒后自动重试 {attempt}/{len(CODEX_RETRY_DELAYS)}；当前页进度保留')
        if cancel:
            cancel.event.wait(delay)
            cancel.check()
        else:
            time.sleep(delay)


def call_model(prompt, images, schema, folder, *, timeout=1200, config=None, cancel=None, on_retry=None):
    rules = Path(__file__).with_name('latex_rules.md').read_text(encoding='utf-8')
    prompt = rules + '\n\n## 本次具体任务\n' + prompt
    config = model_settings() if config is None else config
    options = {'cancel': cancel} if cancel is not None else {}
    if config.get('provider') == 'codex':
        if on_retry is not None:
            options['on_retry'] = on_retry
        return call_codex(prompt, images, schema, folder, timeout=timeout, **options)
    return call_api(prompt, images, schema, folder, timeout=timeout, config=config, **options)


def enqueue(book_id, kind='content', start=1, end=None):
    book = one('SELECT * FROM books WHERE id=?', (book_id,))
    if book['source'] != 'pdf' or kind not in ('content', 'toc', 'import'):
        raise ValueError('此操作只适用于 PDF 书籍')
    automatic = kind == 'import'
    start, end = int(start), int(end or book['pages'])
    hint = TOC_HINTS.get(Path(book['path']).stem) or TOC_HINTS.get(book['title'])
    if automatic:
        kind = 'toc' if book['toc_status'] == '待识别' else 'content'
        start, end = (hint[:2] if hint else (1, min(24, book['pages']))) if kind == 'toc' else (1, book['pages'])
    if kind == 'toc' and start == 1 and end == min(12, book['pages']) and hint:
        start, end = hint[:2]
    if not 1 <= start <= end <= book['pages']:
        raise ValueError('识别页码范围无效')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_material(c, book_id)
        if automatic:
            existing = c.execute('SELECT id FROM jobs WHERE book_id=? ORDER BY created,id LIMIT 1', (book_id,)).fetchone()
            if existing:
                return existing['id']  # Upload retries must not resume or convert existing work.
        duplicate = c.execute("SELECT id FROM jobs WHERE book_id=? AND kind=? AND start_page=? AND end_page=? AND status IN ('queued','running','paused')",
                              (book_id, kind, start, end)).fetchone()
        if duplicate:
            c.execute("UPDATE jobs SET status='queued',message='准备重试，保留已有进度' WHERE id=? AND status='paused'", (duplicate['id'],))
            _wakeup.set()
            return duplicate['id']
        job_id = uid()
        c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)',
                  (job_id, book_id, kind, start, end, start, 'queued', '等待识别', time.time()))
        c.execute('INSERT INTO settings VALUES(?,?)',
                  ('job-model:' + job_id, json.dumps(model_settings(), ensure_ascii=False)))
        if automatic and kind == 'toc':
            c.execute('INSERT INTO settings VALUES(?,?)',
                      (f'toc-scan:{book_id}:{job_id}', json.dumps({'auto_import': True})))
    _wakeup.set()
    return job_id


def enqueue_imported_books():
    """Queue every user-imported PDF without pulling in bundled source books."""
    books = rows("""SELECT b.* FROM books b
                  JOIN settings d ON d.key='document:' || b.id
                  WHERE b.source='pdf' AND """ + LIVE_BOOK_SQL + " ORDER BY b.created,b.id")
    identities = []
    for book in books:
        if book['toc_status'] == '待识别':
            identities.append(enqueue(book['id'], 'toc', 1, min(12, book['pages'])))
        identities.append(enqueue(book['id'], 'content', 1, book['pages']))
    return {'jobs': identities, 'books': len(books)}


def _enqueue_content_after_toc(book, model):
    """Continue an empty TOC result with the same provider, without resuming paused work."""
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_material(c, book['id'])
        existing = c.execute("""SELECT id FROM jobs WHERE book_id=? AND kind='content'
                              AND start_page=1 AND end_page=?""", (book['id'], book['pages'])).fetchone()
        if existing:
            return existing['id']
        identity = uid()
        c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)',
                  (identity, book['id'], 'content', 1, book['pages'], 1, 'queued', '目录处理结束，按页导入全部内容', time.time()))
        c.execute('INSERT INTO settings VALUES(?,?)',
                  ('job-model:' + identity, json.dumps(model, ensure_ascii=False)))
    _wakeup.set()
    return identity


def _toc_scan_key(job):
    return 'toc-scan:' + job['book_id'] + ':' + job['id']


def _continue_import(job, book, message, cancel):
    """Replace the automatic directory stage, retaining queue order and model settings."""
    with LIBRARY_LOCK, db() as c:
        cancel.check()
        require_material(c, book['id'])
        current = c.execute('SELECT status FROM jobs WHERE id=?', (job['id'],)).fetchone()
        if current is None:
            return
        existing = c.execute("""SELECT id FROM jobs WHERE book_id=? AND kind='content'
                              AND start_page=1 AND end_page=? AND id<>?""",
                             (book['id'], book['pages'], job['id'])).fetchone()
        if existing:
            # A manual full-book job may have been added during directory recognition.
            c.execute('DELETE FROM jobs WHERE id=?', (job['id'],))
            c.execute('DELETE FROM settings WHERE key=?', ('job-model:' + job['id'],))
        else:
            status = 'paused' if current['status'] == 'paused' else 'queued'
            c.execute("""UPDATE jobs SET kind='content',start_page=1,end_page=?,next_page=1,
                         status=?,message=? WHERE id=?""", (book['pages'], status, message, job['id']))
        c.execute('DELETE FROM settings WHERE key=?', (_toc_scan_key(job),))
    _wakeup.set()


def _fallback_import(job, notes, cancel, *, absent=False):
    with LIBRARY_LOCK:
        cancel.check()
        book = one('SELECT * FROM books WHERE id=?', (job['book_id'],))
        source = '未识别到目录 · 按页导入' if absent else '目录识别失败 · 按页导入'
        if book['toc_status'] == '待识别':
            replace_chapters(book['id'], [{'title': '全部内容', 'start_page': 1,
                                          'end_page': book['pages'], 'level': 1}], source)
        set_setting('toc-note:' + book['id'], notes)
        _continue_import(job, book, source + '；目录阶段已结束，继续导入正文', cancel)


def _toc_images(book_id, pages, scale):
    try:
        return [render_page(book_id, page, scale) for page in pages]
    except (OSError, RuntimeError, ValueError) as error:
        raise _TocRecognitionError('目录或正文定位参考页无法读取、渲染，请检查 PDF 或重新选择目录页') from error


def _toc_templates(chapters):
    if not isinstance(chapters, list) or not 1 <= len(chapters) <= 1200:
        raise _TocRecognitionError('目录条目不完整，请核对目录页范围后重试；已有分类保留')
    result = []
    for chapter in chapters:
        title, level = chapter.get('title'), chapter.get('level', 1)
        if not isinstance(title, str) or not title.strip() or type(level) is not int or not 1 <= level <= 4:
            raise _TocRecognitionError('目录标题或层级无法辨认，请核对目录页；已有分类保留')
        result.append({'title': title.strip()[:200], 'level': level})
    return result


def _valid_toc_pages(chapters, pages):
    previous = None
    for chapter in chapters:
        start, end = chapter.get('start_page'), chapter.get('end_page', pages)
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= pages:
            return False
        if previous and (start < previous['start_page'] or
                         (start == previous['start_page'] and chapter['level'] <= previous['level'])):
            return False  # Same-level starts on one PDF page cannot classify items by page safely.
        previous = chapter
    return True


def _located_toc(state, pages):
    matches = {n: [] for n in range(1, len(state['chapters']) + 1)}
    unclear = []
    body_end = 0
    for page in state['pages']:
        if page['page_kind'] == 'body':
            body_end = page['page']
        elif page['page_kind'] == 'unclear':
            unclear.append(page['page'])
        for start in page['starts']:
            matches[start['chapter_index']].append(page['page'])
    unresolved = [n for n, found in matches.items() if len(found) != 1]
    if unresolved or unclear:
        return [], ('目录条目尚未唯一定位：' + '、'.join(map(str, unresolved[:20])) if unresolved else '') + (
            '；以下PDF页无法确认是否有新章节：' + '、'.join(map(str, unclear[:20])) if unclear else '')
    chapters = [dict(chapter, start_page=matches[n + 1][0]) for n, chapter in enumerate(state['chapters'])]
    for n, chapter in enumerate(chapters):
        following = next((ch['start_page'] for ch in chapters[n + 1:] if ch['level'] <= chapter['level']), body_end + 1)
        chapter['end_page'] = following - 1
    if not _valid_toc_pages(chapters, pages):
        return [], '正文标题顺序与目录不一致，或同级目录在同一PDF页开始，无法仅按页码可靠分类'
    return chapters, ''


def _recover_toc(job, book, state, folder, request_model, model, cancel, one_batch):
    """Locate actual starts independently of printed/answer page numbers; checkpoint each batch."""
    key = _toc_scan_key(job)
    catalog = json.dumps([dict(ch, chapter_index=n + 1) for n, ch in enumerate(state['chapters'])], ensure_ascii=False)
    while state['next_page'] <= book['pages']:
        cancel.check()
        if one('SELECT status FROM jobs WHERE id=?', (job['id'],))['status'] == 'paused':
            return None
        start = state['next_page']
        end = min(book['pages'], start + TOC_SCAN_BATCH - 1)
        with LIBRARY_LOCK, db() as c:
            cancel.check()
            c.execute('UPDATE jobs SET message=? WHERE id=?',
                      (f'正在按目录标题定位正文：PDF第 {start}–{end} 页 / 共 {book["pages"]} 页', job['id']))
        prompt = f'''核对数学资料的目录与正文首页。只看所附页面，不使用任何工具、文件或网络。
书名：{book['title']}。图片依次对应PDF第 {start} 至 {end} 页，每页都必须返回一条pages记录，page使用PDF物理页码。
待定位目录（chapter_index只是本次匹配编号，不是印刷题号或页码）：{catalog}
对照目录中的完整标题、年份、地区、A/B卷、章节层级及页脚分卷编号，只有明确出现该目录条目的正文首页/章节开始处时，才记录starts及chapter_index，evidence摘录原页标题或分卷编号作为依据。
普通章节按原章/节标题定位；试卷合订本按卷名、卷序号及“卷号-1”等分卷页脚定位。不能用题号猜卷号。
续页、重复页眉、目录页、答案页上的相同标题均不是正文首页；普通试题的小标题不是新章节。没有明确开始处就starts=[]，不要为补齐目录猜位置。
page_kind=body仅表示目录所列内容的正文或续页；目录、纯答案、空白、封面广告及不属于目录的附录分别为directory、answer、blank、other。正文与答案同页且能区分时仍为body。
无法判断该页是否含章节开始处则page_kind=unclear，不要当成没有。starts只允许出现在body页，同页明确开始的父章与子节可以同时记录。
不转录题目或答案，只返回符合schema的JSON。'''
        images = _toc_images(book['id'], range(start, end + 1), 1)
        result = request_model(prompt, images, TOC_SCAN_SCHEMA, folder / f'toc-scan-{start}', config=model)
        found = result.get('pages')
        if not isinstance(found, list) or sorted(page.get('page', 0) for page in found) != list(range(start, end + 1)):
            raise _TocRecognitionError('正文定位结果遗漏、重复或返回了范围外的PDF页，当前批次未保存，可继续重试')
        kinds = {'body', 'directory', 'answer', 'blank', 'other', 'unclear'}
        for page in found:
            if type(page['page']) is not int or page.get('page_kind') not in kinds or not isinstance(page.get('starts'), list):
                raise _TocRecognitionError('正文定位返回无效的页面类型，当前批次未保存')
            indices = set()
            for entry in page['starts']:
                index = entry.get('chapter_index')
                if (type(index) is not int or not 1 <= index <= len(state['chapters']) or index in indices or
                        page['page_kind'] != 'body' or not isinstance(entry.get('evidence'), str) or not entry['evidence'].strip()):
                    raise _TocRecognitionError('正文定位缺少可靠标题依据或目录编号无效，当前批次未保存')
                indices.add(index)
        state = dict(state, pages=state['pages'] + sorted(found, key=lambda page: page['page']), next_page=end + 1)
        with LIBRARY_LOCK:
            cancel.check()
            set_setting(key, state)
            if state['next_page'] <= book['pages'] and one_batch:
                with db() as c:
                    c.execute("UPDATE jobs SET status='queued' WHERE id=? AND status='running'", (job['id'],))
                return None
    chapters, reason = _located_toc(state, book['pages'])
    return {'chapters': chapters, 'page_numbers_confirmed': bool(chapters), 'directory_status': 'found',
            'notes': state['notes'] + '\n' + (reason or '已按目录标题及正文首页逐批核对PDF物理页码，未使用答案册页码或假定统一偏移。')}


def _recognize_content(prompt, images, schema, folder, *, page, config, call, progress, cancel):
    """Correct generated content once before expensive drawing/review; never retry I/O here."""
    budget = min(1200, config.get('timeout', 1200)) if config.get('provider') == 'api' else 1200
    deadline = time.monotonic() + budget
    original_items = None
    feedback = ''
    for attempt in range(2):
        cancel.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _ResultFormatError('本页内容纠正时间已用完，保留原结果待共同核对')
        returned = False
        try:
            result = call(prompt + feedback, images, schema, folder, config=config, timeout=remaining)
            returned = True
            cancel.check()
            validate_result(result, schema)
            if not result['complete']:
                return result  # Do not pressure the model to invent unreadable content.
            identity = [(item['source_number'], item.get('kind')) for item in result['items']]
            if original_items is not None and identity != original_items:
                raise _ResultFormatError('纠正结果改变了条目数量、顺序或类型，整页留待共同核对')
            original_items = identity
            for index, item in enumerate(result['items'], 1):
                if item['page'] != page:
                    raise _ResultFormatError(f'第 {index} 条页码必须为当前 PDF 第 {page} 页')
                if not item['latex'].strip():
                    raise _ResultFormatError(f'第 {index} 条正文为空，不能入库')
                for field in ('latex', 'tikz'):
                    try:
                        validate_fragment(item[field])
                    except FragmentValidationError as error:
                        raise FragmentValidationError(f'第 {index} 条 {field}：{error}') from error
            return result
        except (_ResultFormatError, FragmentValidationError) as error:
            # API already corrected transport JSON once before raising this error.
            api_format_exhausted = config.get('provider') == 'api' and not returned
            if attempt or api_format_exhausted:
                raise
            progress(f'第 {page} 页转录代码未通过校验，正在纠正（1/1）')
            feedback = ('\n本页上次输出未通过校验：' + str(error)
                        + '\n仅纠正格式与代码，重新对照所附原图返回完整 JSON。不得改变题意、减少条目、改变顺序或类型，'
                        + '不得通过清空 items 或省略插图来通过校验。禁止自定义宏，数值直接写入绘图代码；'
                        + '不能可靠完成则 complete=false 并说明原因。')


def save_content(book, result, start, end):
    if not result.get('complete'):
        raise ValueError('模型报告本批有无法完整辨认的内容，请校对原页后重试：' + result.get('notes', '')[:300])
    chapters = rows('SELECT * FROM chapters WHERE book_id=?', (book['id'],))
    prepared = []
    for index, item in enumerate(result['items']):
        page = int(item['page'])
        if not start <= page <= end:
            raise ValueError('模型返回的条目页码不在当前批次，未写入')
        latex, tikz = validate_fragment(item['latex']), validate_fragment(item['tikz'])
        if item_kind(book, item) == 'exercise':
            latex = strip_source_label(latex)
        if not latex.strip() or item['difficulty'] not in ('简单', '中档', '难'):
            raise ValueError('模型返回空正文或无效难度，未写入')
        options = [ch for ch in chapters if ch['start_page'] <= page <= ch['end_page']]
        chapter_id = max(options, key=lambda ch: (ch['level'], ch['start_page']))['id'] if options else None
        missing = item['figure_required'] and not tikz and r'\begin{tikzpicture}' not in latex
        prepared.append((uid(), book['id'], chapter_id, item_kind(book, item), item['title'], latex, tikz,
                         item['difficulty'], '模型初判', '待重绘' if missing else '待校对',
                         int(item['figure_required']), page, f'page:{page}:part:{index}', item['notes'], time.time()))
    with db() as c:
        # Each page is committed with its items in the same transaction. Retries do not
        # overwrite a manually corrected item or multiply already processed pages.
        done = {r[0] for r in c.execute('SELECT page FROM processed_pages WHERE book_id=? AND page BETWEEN ? AND ?', (book['id'], start, end))}
        for row in prepared:
            if row[11] not in done:
                c.execute('INSERT OR IGNORE INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', row)
        for page in range(start, end+1):
            c.execute('INSERT OR IGNORE INTO processed_pages VALUES(?,?)', (book['id'], page))
            c.execute('DELETE FROM settings WHERE key=?', (deferred_key(book['id'], page),))
        c.execute("UPDATE books SET status='识别中' WHERE id=?", (book['id'],))


def pause_all():
    with db() as c:
        changed = c.execute("""UPDATE jobs SET status='paused',message=CASE status
                            WHEN 'running' THEN '当前页完成后暂停' ELSE '已暂停，等待继续识别' END
                            WHERE status IN ('queued','running')""").rowcount
    return {'ok': True, 'count': changed}


def resume_all():
    """Resume paused work without creating jobs or resetting saved progress."""
    with LIBRARY_LOCK, db() as c:
        c.execute('BEGIN IMMEDIATE')
        paused = c.execute("""SELECT id FROM jobs WHERE status='paused'
                            AND next_page<=end_page AND NOT EXISTS
                            (SELECT 1 FROM settings WHERE key='trash:' || jobs.book_id)
                            ORDER BY created,id""").fetchall()
        for job in paused:
            status = 'running' if job['id'] in ACTIVE_JOBS else 'queued'
            c.execute('UPDATE jobs SET status=?,message=? WHERE id=?',
                      (status, '等待继续识别，保留已有进度', job['id']))
    _wakeup.set()
    return {'ok': True, 'count': len(paused)}


def delete_job(identity):
    return delete_jobs([identity])


def delete_jobs(identities):
    """Stop selected producers atomically, retaining all previously saved library data."""
    if not isinstance(identities, list) or not identities or any(not isinstance(i, str) or not i.strip() for i in identities):
        raise ValueError('请选择要删除的识别任务')
    identities = list(dict.fromkeys(identities))
    with LIBRARY_LOCK, ExitStack() as guards:
        jobs = {job['id']: job for job in rows('SELECT * FROM jobs')}
        if any(identity not in jobs for identity in identities):
            raise ValueError('识别任务不存在或已删除，请刷新后重试')
        for identity in identities:
            guards.enter_context(history_deletion_guard(identity, cancel=True))
            if identity in _job_cancellations:
                _job_cancellations[identity].cancel()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for identity in identities:
                # Deferred pages still use the original result folder and model snapshot.
                c.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                          ('deleted-job:' + identity, json.dumps({'book_id': jobs[identity]['book_id']})))
                c.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                          ('job-visual-review:' + identity, json.dumps({'enabled': False})))
                c.execute('DELETE FROM settings WHERE key=?', (_toc_scan_key(jobs[identity]),))
                c.execute('DELETE FROM jobs WHERE id=?', (identity,))
    _wakeup.set()
    return {'ok': True, 'count': len(identities)}


def control_job(identity, action):
    if action not in ('pause', 'resume'):
        raise ValueError('不支持的任务操作')
    with LIBRARY_LOCK, db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT * FROM jobs WHERE id=?', (identity,)).fetchone()
        if not row:
            raise ValueError('识别任务不存在')
        if row['status'] == 'done':
            raise ValueError('该任务已经完成')
        if action == 'resume':
            require_material(c, row['book_id'])
        status = 'paused' if action == 'pause' else 'running' if identity in ACTIVE_JOBS else 'queued'
        c.execute('UPDATE jobs SET status=?,message=? WHERE id=?',
                  (status, '当前页完成后暂停' if status == 'paused' else '等待继续识别', identity))
    _wakeup.set()
    return {'ok': True}


def process_job(job, one_batch=False):
    # Claim conditionally so a task selected just before Pause All cannot restart.
    with LIBRARY_LOCK, db() as c:
        c.execute('BEGIN IMMEDIATE')
        if STOPPING.is_set() or job['id'] in ACTIVE_JOBS:
            return
        changed = c.execute("""UPDATE jobs SET status='running',message='正在识别，请保留本地服务运行'
                            WHERE id=? AND status='queued'
                            AND NOT EXISTS (SELECT 1 FROM settings WHERE key='trash:' || jobs.book_id)""",
                            (job['id'],)).rowcount
        if not changed:
            return
        ACTIVE_JOBS[job['id']] = job['book_id']
        cancel = _job_cancellations[job['id']] = Cancellation()
    try:
        try:
            return _process_job(job, one_batch, cancel)
        except (_TocRecognitionError, _ResultFormatError) as error:
            if job['kind'] != 'toc' or not get_setting(_toc_scan_key(job), {}).get('auto_import'):
                raise
            _fallback_import(job, '目录识别失败：' + str(error)[:600], cancel)
    except Cancelled:
        return  # Deleted tasks must not publish late results or restart the queue entry.
    finally:
        with LIBRARY_LOCK:
            ACTIVE_JOBS.pop(job['id'], None)
            _job_cancellations.pop(job['id'], None)


def _process_job(job, one_batch=False, cancel=None):
    cancel = cancel or Cancellation()
    cancel.check()

    def request_model(*args, **kwargs):
        cancel.check()
        kwargs.setdefault('cancel', cancel)
        previous_message = one('SELECT message FROM jobs WHERE id=?', (job['id'],))['message']
        def progress(message):
            with LIBRARY_LOCK, db() as c:
                cancel.check()
                c.execute("UPDATE jobs SET message=? WHERE id=? AND status='running'", (message, job['id']))
        kwargs.setdefault('on_retry', progress)
        result = call_model(*args, **kwargs)
        cancel.check()
        progress(previous_message)
        return result

    book = one('SELECT * FROM books WHERE id=?', (job['book_id'],))
    model = job_settings(job['id'])
    folder = DATA / 'jobs' / job['id']
    toc_message = ''
    if job['kind'] == 'toc':
        scan = get_setting(_toc_scan_key(job))
        automatic = bool(scan and scan.get('auto_import'))
        if scan is not None and 'chapters' not in scan:
            scan = None
        chapters_before = scan['chapters_before'] if scan is not None else rows(
            'SELECT * FROM chapters WHERE book_id=? ORDER BY position', (book['id'],))
        if scan is None:
            hint = TOC_HINTS.get(Path(book['path']).stem) or TOC_HINTS.get(book['title'])
            start, end = job['start_page'], job['end_page']
            offset = get_setting('toc-offset:' + book['id'], hint[2] if hint else None)
            anchors = [offset+1, offset+2] if offset is not None else [min(book['pages'], end+1), min(book['pages'], end+2)]
            anchors = [p for p in dict.fromkeys(anchors) if 1 <= p <= book['pages'] and not start <= p <= end]
            prompt = f'''你是数学书目录转录器。只处理附带页面图片，不使用任何工具、文件读写或网络。
前 {end-start+1} 张图片依次对应 PDF 第 {start} 至 {end} 页，其后是正文定位参考页 {anchors}。全书共 {book['pages']} 页。
读取印刷目录的章、节标题，最多保留章/节两级。不要录入每道题的目录或索引。
directory_status区分found（确有目录）、absent（所选目录范围没有目录）、unclear（疑似目录但无法辨认）。没有目录时返回chapters=[]、page_numbers_confirmed=false；不要把正文标题、题号、答案索引或广告编成目录。目录模糊不等于没有目录。
page_number_kind区分pdf物理页码、printed连续印刷页码、per_paper各卷重新编号、answer另册答案页码、mixed混合及unknown。特别注意“答1、答6”等和“答案详解（另册）”，这些不是试题正文页码。
返回 start_page 必须是 PDF 的物理页码（从 1 开始），不是书内印刷页码。
已知印刷正文页与 PDF 页偏移提示：{offset if offset is not None else '未知，必须根据正文定位参考页判断'}。
严禁根据目录自身的页码计算正文偏移。正文印刷第 1 页对应 PDF 第 {offset+1 if offset is not None else '未知'} 页。
必须核对正文定位参考页；只能对已验证的连续正文使用统一偏移。答案册页码、分卷页码、混合页码或无法确认映射时page_numbers_confirmed=false，各条start_page=0，仅保留目录标题与层级，后续会分批扫描正文定位，不要猜测或照抄答案页码。
不要猜测看不清的标题。目录顺序必须与原书一致。同一大章 level=1，小节 level=2。
忽略广告、答案的细目、二维码。只返回符合 schema 的 JSON。'''
            images = _toc_images(book['id'], list(range(start, end+1)) + anchors, 2)
            result = request_model(prompt, images, TOC_SCHEMA, folder, config=model)
            status = result.get('directory_status', 'found' if result['chapters'] else 'absent')
            if status == 'unclear' or (status == 'found' and not result['chapters']):
                raise _TocRecognitionError('目录页面或标题无法辨认，请核对目录页范围后重试；已有内容和分类保留')
            if status == 'absent' and result['chapters']:
                raise _TocRecognitionError('目录识别结果互相矛盾，请重试；已有分类保留')
            if result['chapters']:
                templates = _toc_templates(result['chapters'])
                if (not result.get('page_numbers_confirmed') or
                        result.get('page_number_kind') in ('answer', 'per_paper', 'mixed') or
                        not _valid_toc_pages(result['chapters'], book['pages'])):
                    scan = {'chapters': templates, 'notes': result['notes'], 'pages': [], 'next_page': 1,
                            'chapters_before': chapters_before}
                    if automatic:
                        scan['auto_import'] = True
                    with LIBRARY_LOCK:
                        cancel.check()
                        set_setting(_toc_scan_key(job), scan)
        if scan is not None:
            result = _recover_toc(job, book, scan, folder, request_model, model, cancel, one_batch)
            if result is None:
                return
        with LIBRARY_LOCK:
            cancel.check()
            if result.get('page_numbers_confirmed') and rows(
                    'SELECT * FROM chapters WHERE book_id=? ORDER BY position', (book['id'],)) != chapters_before:
                result = dict(result, page_numbers_confirmed=False, directory_status='found',
                              notes=result['notes'] + '\n定位期间目录已被修改，保留最新分类；本次结果未覆盖手工更新。')
            set_setting('toc-note:' + book['id'], result['notes'])
            located = result.get('page_numbers_confirmed') and bool(result['chapters'])
            if not located:
                if automatic:
                    _fallback_import(job, result['notes'], cancel,
                                     absent=result.get('directory_status', 'absent') == 'absent')
                    return
                # Preserve a previously edited/recognized TOC when a later scan finds none.
                current_book = one('SELECT * FROM books WHERE id=?', (book['id'],))
                absent = result.get('directory_status', 'absent') == 'absent'
                source = '未识别到目录 · 按页导入' if absent else '目录待定位 · 按页导入'
                if current_book['toc_status'] == '待识别':
                    replace_chapters(book['id'], [{'title': '全部内容', 'start_page': 1,
                                                   'end_page': book['pages'], 'level': 1}], source)
                if one('SELECT status FROM jobs WHERE id=?', (job['id'],))['status'] == 'running':
                    _enqueue_content_after_toc(book, model)
                toc_message = ('未识别到目录' if absent else '目录尚未可靠定位，保留原分类，待核对') + '；使用全文内容任务按页导入，已暂停的内容任务保持暂停'
            else:
                source = 'AI 目录 · 正文定位 · 可校正' if scan is not None else 'AI 目录 · 可校正'
                replace_chapters(book['id'], result['chapters'], source)
                toc_message = '目录已按正文首页定位，已入库内容已重新分类；后续识别沿用此目录' if scan is not None else '目录识别完成，已入库内容已重新分类'
                if automatic:
                    _continue_import(job, book, '目录已就绪，继续识别正文并按章节归类', cancel)
                    return
            with db() as c:
                c.execute('DELETE FROM settings WHERE key=?', (_toc_scan_key(job),))
    else:
        page = job['next_page']
        while page <= job['end_page']:
            cancel.check()
            current = one('SELECT * FROM jobs WHERE id=?', (job['id'],))
            if current['status'] == 'paused':
                return
            done = rows('SELECT page FROM processed_pages WHERE book_id=? AND page=?', (book['id'], page))
            pending = get_setting(deferred_key(book['id'], page))
            # A deliberate single-page request retries a gap. Bulk runs leave it for review.
            retry_page = job['start_page'] == job['end_page'] == page
            if done or (pending and not retry_page):
                page += 1
                with db() as c:
                    c.execute('UPDATE jobs SET next_page=? WHERE id=?', (page, job['id']))
                continue
            # One main page with a following-page context avoids truncated cross-page problems.
            context_end = min(book['pages'], page+1)
            label = '知识点（概念、性质、定理、方法），不要习题、例题及其解答' if book['kind'] == 'knowledge' else '全部习题和例题的题干、选项、子问；不要答案、解析、知识总结'
            if book['kind'] == 'mixed':
                label = '知识点（概念、性质、定理、方法）以及全部习题和例题的题干、选项、子问。每条分别标注 kind=knowledge 或 kind=exercise；不要答案、解析、解题步骤；不要把例题解法当作知识点'
            prompt = f'''你是严谨的中国{book['stage']}数学教材转录器。只看附带图，不使用任何工具或外部文件。
书名：{book['title']}。提取 {label}。
图片依次是 PDF 第 {page} 至 {context_end} 页，只提取起始于第 {page} 页的条目；后一页只用于补全跨页内容，不重复录入后一页新题。
一道题包含全部子问、选项和图；后一页继续这道题的（2）问等仍属当前题，必须补全，不能误当新题排除，也不能用“续见下一页”代替实际题设。未能补全则 complete=false。
逐条保留完整条件，不能总结题干、漏选项或漏子问。删除题号、题源年份、二维码、难度星号、广告。
题目、知识点与答案共存时，只按书籍分类录入题目或知识点，暂不录入答案、解析、解题步骤、点拨或答案区的辅助图；仅答案页也必须返回完整 JSON 对象，只将其中 items 字段设为 []。不能把已给出的答案填入题目空格，也不能按答案改动选项。一般性的概念、性质、定理和方法可以作为知识点保留，但不能把某道题的解法当成知识点。
正文是可编译 LaTeX 片段，不含导言、document、章节命令、题号或答案留白高度。
所有数字/字母/公式置于数学模式，普通分数用 \\dfrac；向量保留 \\bm 或 \\overrightarrow。
填空题每个答题横线统一写为 \\underline{{\\hspace{{3cm}}}}，保留全部空格，不用短横线、下划线字符或 quad 代替。
选择题用 \\choiceblank，多选标明（多选）。四个选项统一用 \\choiceoptions{{选项A内容}}{{选项B内容}}{{选项C内容}}{{选项D内容}}，参数中保留数学模式，例如 \\choiceoptions{{$1$}}{{$2$}}{{$3$}}{{$4$}}，不要重复写 A/B/C/D 标签，也不要用 quad/qquad 挤在一起。
系统按教案示例自动排版：极短数值四项均匀分布一行，普通选项 AB 一行、CD 一行且上下对齐，长句或复杂说法各占一行。参数内允许中文与 $公式$ 混排，不要把整段中文放进数学模式。选项结束后的补充条件或图形必须放在宏外。
选图题例外：A/B/C/D 各自对应的 TikZ 图必须直接写进 \\choiceoptions 的第 1/2/3/4 个参数，每个参数包含完整独立的 tikzpicture，可带该选项必要的短说明。不能写“见下图”“图 A”或空参数来代替图，不把四幅选项图合成一张放进 tikz 字段。系统自动排图并在各图下方标 A/B/C/D，图内不要重复标选项字母（几何点名照原图保留）。若题干另有已知图，只把题干图放入 tikz 字段；没有题干图时该字段为空。原图中错误选项的形状也必须保留，不要按正确答案改画。
每个知识点独立成条；title 是简短中文名；习题 title 是简短主题而非解答。
所有插图必须根据题设、原图，用 TikZ 重绘（含 tikzpicture）。题干插图放入 tikz 字段，选项插图按上述规则放进对应选项参数。严禁 includegraphics、截图或外部文件。
可用 tikz 库 calc,angles,quotes,arrows.meta,intersections,patterns,positioning,3d，及 pgfplots 1.18。
几何图必须保留点名、实虚线、平行垂直关系；图大小约 5cm。没有插图时 tikz 为空。
难度只用 简单/中档/难，按学段、步骤数、综合性判断。图形不确定须写 notes，不要伪造条件。
如有无法辨认或无法补全的主要内容 complete=false 并写 notes；全部可读时 complete=true。空白、目录、广告、编委名单、仅答案页等无目标内容的页面返回完整对象：complete=true，notes 说明原因，items=[]；最外层不能直接返回 []。
返回 JSON；条目的 page 均为 {page}。源码中不定义宏，不调用工具。'''
            with db() as c:
                c.execute('UPDATE jobs SET message=? WHERE id=?', (f'正在识别第 {page} / {job["end_page"]} 页（含公式与 TikZ）', job['id']))
            schema = MIXED_CONTENT_SCHEMA if book['kind'] == 'mixed' else CONTENT_SCHEMA
            images = [render_page(book['id'], p, 2) for p in range(page, context_end+1)]
            def review_progress(message):
                cancel.check()
                with db() as c:
                    c.execute('UPDATE jobs SET message=? WHERE id=?', (message, job['id']))
            review_error = None
            try:
                result = _recognize_content(prompt, images, schema, folder / str(page), page=page,
                                            config=model, call=request_model, progress=review_progress, cancel=cancel)
                for item in result.get('items', []):
                    if item_kind(book, item) == 'exercise':
                        item['latex'] = strip_source_label(item['latex'])
                crops = refine_figures(book, page, result, images, folder / str(page), model, request_model, review_progress, cancel=cancel)
                review_if_enabled(job, book, page, result, images, folder / str(page), model, request_model, review_progress, crops=crops)
            except (ReviewRejected, FigureUnclear, _ResultFormatError, FragmentValidationError) as error:
                review_error = error
            with LIBRARY_LOCK:
                cancel.check()
                try:
                    if review_error:
                        raise review_error
                    save_content(book, result, page, page)
                except ValueError as error:
                    # Only rejected page content is deferred. Provider failures pause above.
                    try:
                        defer_page(job, page, str(error))
                    except ValueError:
                        # A teacher may have finished the page while the model responded.
                        if not rows('SELECT page FROM processed_pages WHERE book_id=? AND page=?', (book['id'], page)):
                            raise
            page += 1
            with db() as c:
                c.execute('UPDATE jobs SET next_page=? WHERE id=?', (page, job['id']))
                if one_batch and page <= job['end_page']:
                    c.execute("UPDATE jobs SET status='queued' WHERE id=? AND status='running'", (job['id'],))
            if one_batch and page <= job['end_page']:
                return
    pending = deferred_pages(book['id'])
    pending_count = sum(job['start_page'] <= entry['page'] <= job['end_page'] for entry in pending)
    message = toc_message or (f'本次范围已处理，{pending_count} 页留待共同核对' if job['kind'] == 'content' and pending_count else '本次范围识别完成，内容待校对')
    with LIBRARY_LOCK, db() as c:
        cancel.check()
        c.execute("UPDATE jobs SET status='done',next_page=end_page+1,message=? WHERE id=?", (message, job['id']))
        count = c.execute('SELECT count(*) FROM processed_pages WHERE book_id=?', (book['id'],)).fetchone()[0]
        status = f'部分已识别 · {len(pending)} 页待共同核对' if pending else '全书已识别 · 待校对' if count == book['pages'] else '部分已识别'
        if job['kind'] == 'content':
            c.execute('UPDATE books SET status=? WHERE id=?', (status, book['id']))


def worker():
    while not STOPPING.is_set():
        queue = rows("SELECT * FROM jobs WHERE status='queued' ORDER BY created,id LIMIT 1")
        if not queue:
            _wakeup.wait(5)
            _wakeup.clear()
            continue
        job = queue[0]
        try:
            process_job(job, one_batch=True)
        except Exception as error:
            # Never persist raw provider output that could contain authentication details.
            message = str(error)[:600] if isinstance(error, ValueError) else '处理失败，进度已保留，请检查文件与本机运行环境'
            with db() as c:
                c.execute("UPDATE jobs SET status='paused',message=? WHERE id=?", (message, job['id']))


def start_worker():
    threading.Thread(target=worker, name='book-recognition', daemon=True).start()
