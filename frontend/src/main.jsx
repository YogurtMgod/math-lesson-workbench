import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import katex from 'katex';
import 'katex/dist/katex.min.css';
import { BookOpen, Library, Plus, Search, ChevronRight, ChevronLeft, Check, X, FileText, Code2, Download, Settings2, Layers, Clock3, RefreshCw, Play, Pause, Upload, CheckCircle2, Circle, PencilLine, Eye, ListTree, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, FolderOpen, ExternalLink, Loader2, AlertCircle, Sparkles, ArrowLeft, MoreHorizontal, Monitor, FileCheck2, Trash2, Power } from 'lucide-react';
import './style.css';
import { splitChoices } from './choices.mjs';
import { ANSWER_BLANK, formatBlanks } from './blanks.mjs';
import { DEFAULT_APPEARANCE, panelWidths, widthMaximum, themeVariables } from './appearance.mjs';
import { AppearanceSettings, ResizeHandle } from './Appearance.jsx';
import AiAssistant, { editorCode, sameCode } from './AiAssistant.jsx';
import ModelSettings from './ModelSettings.jsx';
import PageReview from './PageReview.jsx';
import { JobReviewToggle, AllJobReviewControls, ModelReviewStatus, ExitDialog } from './TaskControls.jsx';
import { useJobSelection, JobSelectionBar, JobDeleteDialog } from './JobDeletion.jsx';
import { useContentSelection, ContentSelectionBar, ContentDeleteDialog } from './ContentDeletion.jsx';
import { UploadModal, FolderModal, RenameMaterialModal, MoveMaterialModal, ConfirmLibraryAction, MaterialRecords } from './MaterialLibrary.jsx';
import LessonHistory from './LessonHistory.jsx';
import LessonSelection from './LessonSelection.jsx';
import { loadReadingItems } from './readingMemory.mjs';
import { useReadingMemory } from './useReadingMemory.jsx';

let token = '';
async function api(path, body) {
  const response = await fetch('/api/' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Beike-Token': token }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || '操作失败');
  return data;
}

function Button({ children, icon: Icon, variant = '', className = '', ...props }) {
  return <button className={`button ${variant} ${className}`} {...props}>{Icon && <Icon size={16}/>}<span>{children}</span></button>;
}
function Modal({ title, subtitle, children, close, wide = false }) {
  useEffect(() => { const key = e => { if (e.key === 'Escape') close(); }; window.addEventListener('keydown', key); return () => window.removeEventListener('keydown', key); }, [close]);
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) close(); }}><section role="dialog" aria-modal="true" aria-label={title} className={`modal ${wide ? 'wide' : ''}`}><header><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div><button className="icon-button" onClick={close} aria-label="关闭"><X size={20}/></button></header>{children}</section></div>;
}

function OriginalPdfModal({ book, initialPage, close, onReview, onPageChange }) {
  const [page, setPage] = useState(initialPage);
  const go = number => { const next = Math.max(1, Math.min(book.pages, Math.trunc(Number(number)) || 1)); setPage(next); onPageChange(next); };
  return <Modal title="原 PDF 对照" subtitle={book.title} close={close} wide>
    <div className="original-pdf-toolbar"><span>PDF 页码（含封面与目录）</span><div>
      <button className="icon-button" aria-label="原 PDF 上一页" disabled={page <= 1} onClick={() => go(page-1)}><ChevronLeft size={18}/></button>
      <input aria-label="原 PDF 页码" type="number" min="1" max={book.pages} value={page} onChange={e => go(e.target.value)}/><span>/ {book.pages}</span>
      <button className="icon-button" aria-label="原 PDF 下一页" disabled={page >= book.pages} onClick={() => go(page+1)}><ChevronRight size={18}/></button>
    </div></div>
    <OriginalPdfPage key={page} book={book} page={page}/>
    <footer className="modal-footer"><Button icon={ArrowLeft} onClick={close}>返回内容选择</Button>{onReview && <><Button icon={Sparkles} onClick={() => onReview(page, 'chat')}>与 AI 沟通本页</Button><Button icon={PencilLine} onClick={() => onReview(page, 'manual')}>手动录入本页</Button></>}</footer>
  </Modal>;
}

function OriginalPdfPage({ book, page }) {
  const [state, setState] = useState('loading');
  return <div className="original-pdf-page">
    {state === 'loading' && <p className="original-page-status"><Loader2 className="spin" size={18}/>正在读取原 PDF 第 {page} 页…</p>}
    {state === 'error' ? <p className="original-page-status">原书页面读取失败，请确认 PDF 文件仍在原位置，再重新打开。</p> : <img src={`/api/page/${book.id}/${page}`} alt={`${book.title}，原 PDF 第 ${page} 页`} style={{display: state === 'ready' ? 'block' : 'none'}} onLoad={() => setState('ready')} onError={() => setState('error')}/>}
  </div>;
}

function plainLatex(text) {
  return formatBlanks(text).replace(/\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}/g, '\n〔TikZ 图形请查看精确预览〕\n')
    .replace(/\\begin\{(?:enumerate|itemize)\}(?:\[[^\]]*\])?/g, '\n').replace(/\\end\{(?:enumerate|itemize)\}/g, '\n')
    .replace(/\\item(?:\[[^\]]*\])?/g, '\n• ').replace(/\\choiceblank/g, '$（\\qquad）$')
    .replace(/\\(?:textbf|textit|emph)\{([^{}]*)\}/g, '$1').replace(/\\(?:begin|end)\{(?:center|figure)\}(?:\[.*?\])?/g, '')
    .replace(/\\begin\{(?:tabular|longtable)\}[^\n]*/g, '\n').replace(/\\end\{(?:tabular|longtable)\}/g, '\n')
    .replace(/\\(?:hline|centering|noindent|smallskip|medskip|bigskip)/g, '').replace(/\\par\b/g, '\n')
    .replace(/(?<!\\)%[^\n]*/g, '').trim();
}
function MathText({ text }) {
  const parts = useMemo(() => {
    const source = plainLatex(text);
    const regex = /(\$\$[\s\S]*?\$\$|\$[^$]*?\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\\underline\{\\hspace\{3cm\}\})/g;
    return source.split(regex).map((part, i) => {
      if (part === ANSWER_BLANK) return <span key={i} className="answer-blank" aria-label="填空横线"/>;
      if (part.startsWith('$') || part.startsWith('\\[') || part.startsWith('\\(')) {
        const display = part.startsWith('$$') || part.startsWith('\\[');
        const math = part.startsWith('$$') ? part.slice(2, -2) : part.startsWith('$') ? part.slice(1, -1) : part.slice(2, -2);
        return <span key={i} className={display ? 'display-math' : ''} dangerouslySetInnerHTML={{ __html: katex.renderToString(math, { throwOnError: false, strict: false, trust: false, displayMode: display, macros: { '\\bm': '\\boldsymbol{#1}', '\\wideparen': '\\overset{\\frown}{#1}' } }) }}/>;
      }
      return <React.Fragment key={i}>{part.replace(/\\(?:qquad|quad)\b/g, '　').replace(/\\hspace\*?\{[^}]*\}/g, '　').replace(/\\textcircled\{(\d)\}/g, (_, n) => '⓪①②③④⑤⑥⑦⑧⑨'[Number(n)]).replace(/\\\\/g, '\n').replace(/&/g, '　')}</React.Fragment>;
    });
  }, [text]);
  return <>{parts}</>;
}
function MathContent({ text, compact = false }) {
  const block = useMemo(() => splitChoices(text), [text]);
  return <div className={'math-content ' + (compact ? 'compact' : '')}>{block ? <>
    <MathText text={block.prefix}/>
    <div className={'choice-grid columns-' + block.columns} role="list" aria-label="选择题选项">
      {block.options.map((option, n) => <div className="choice-option" role="listitem" key={n}><span className="choice-label">{'ABCD'[n]}.</span><span><MathText text={option.replace(/\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}/g, '见预览')}/></span></div>)}
    </div>
    <MathText text={block.suffix}/>
  </> : <MathText text={text}/>}</div>;
}

function Diagram({ item }) {
  const [show, setShow] = useState(false), [loaded, setLoaded] = useState(false), [failed, setFailed] = useState(false);
  if (!item.tikz && item.latex.includes('\\begin{tikzpicture}')) return <div className="diagram-note"><Layers size={14}/>插图已存为 TikZ，可在“查看与校对”中精确预览</div>;
  if (!item.tikz) return item.figure_required ? <div className="diagram-note warning-note"><Layers size={14}/>原插图待重绘 · 补全后可生成正式教案</div> : null;
  return <div className="diagram-block"><button className="text-button" onClick={() => setShow(!show)}><Layers size={14}/>{show ? '收起插图' : '查看重绘插图'}<span> · TikZ</span></button>{show && <div className="tikz-render">{!loaded && !failed && <span><Loader2 className="spin" size={15}/>正在绘制插图…</span>}{!failed ? <img style={{ display: loaded ? 'block' : 'none' }} src={'/api/diagram/' + item.id + '?v=' + encodeURIComponent(item.tikz.length)} alt={item.title + '的 TikZ 重绘插图'} onLoad={() => setLoaded(true)} onError={() => setFailed(true)}/> : <p>图形暂未编译成功，请打开“查看与校对”检查 TikZ。</p>}</div>}</div>;
}

function App() {
  const [appearance, setAppearance] = useState(DEFAULT_APPEARANCE), [appearanceState, setAppearanceState] = useState('已保存');
  const [viewport, setViewport] = useState(window.innerWidth), [clearedSelection, setClearedSelection] = useState(null);
  const [showNavigation, setShowNavigation] = useState(true);
  const appRef = useRef(null), appearanceRef = useRef(DEFAULT_APPEARANCE), appearanceReady = useRef(false), appearanceChain = useRef(Promise.resolve());
  const [exited, setExited] = useState(false), [exiting, setExiting] = useState(false);
  const exitRef = useRef(false);
  const [boot, setBoot] = useState(null), [screen, setScreen] = useState('library');
  const jobSelection = useJobSelection(boot?.jobs);
  const [bookId, setBookId] = useState(''), [chapterId, setChapterId] = useState('');
  const [chapters, setChapters] = useState([]), [items, setItems] = useState([]), [total, setTotal] = useState(0);
  const [query, setQuery] = useState(''), [difficulty, setDifficulty] = useState(''), [kind, setKind] = useState(''), [review, setReview] = useState('');
  const contentScope = new URLSearchParams({ book: bookId, chapter: chapterId, q: query, difficulty, kind, review }).toString();
  const [itemsScope, setItemsScope] = useState(''), [reviewUpdates, setReviewUpdates] = useState(0);
  const contentSelection = useContentSelection(contentScope, api, notify);
  const contentScopeRef = useRef(contentScope);
  contentScopeRef.current = contentScope;
  function reviewSaving(delta) { setReviewUpdates(count => count + delta); }
  const [folderId, setFolderId] = useState('');
  const [stage, setStage] = useState(''), [tab, setTab] = useState('items'), [page, setPage] = useState(1);
  const [draft, setDraft] = useState({ title: '我的数学教案', ids: [], spacing: true }), [chosen, setChosen] = useState([]), [tex, setTex] = useState('');
  const [saveState, setSaveState] = useState('已保存'), [panel, setPanel] = useState(window.innerWidth > 1050), [modal, setModal] = useState(null), [busy, setBusy] = useState(''), [toast, setToast] = useState(null), [revision, setRevision] = useState(0);
  const draftRef = useRef(draft), saveChain = useRef(Promise.resolve()), itemMap = useRef(new Map()), toastTimer = useRef();
  const itemListRef = useRef(null), originalBarRef = useRef(null);
  const book = boot?.books.find(b => b.id === bookId), chapter = chapters.find(c => c.id === chapterId);
  const reading = useReadingMemory({ library: boot?.data_path || '', book, screen,
    position: { chapterId, query, kind, difficulty, review, tab, page }, items,
    ready: itemsScope === contentScope, listRef: itemListRef });
  const loadedItemsRef = useRef({ scope: '', count: 60 });
  if (itemsScope === contentScope) loadedItemsRef.current = { scope: contentScope,
    count: Math.max(items.length, loadedItemsRef.current.scope === contentScope ? loadedItemsRef.current.count : 60) };
  const selected = useMemo(() => new Set(draft.ids), [draft.ids]);
  function notify(message, error = false) { setToast({ message, error }); clearTimeout(toastTimer.current); toastTimer.current = setTimeout(() => setToast(null), error ? 10000 : 4500); }
  async function refresh() {
    if (exitRef.current) return;
    const data = await api('bootstrap'); token = data.token; setBoot(data);
    setFolderId(previous => previous === 'all' || previous === '' || data.folders?.some(folder => folder.id === previous) ? previous : '');
    if (!appearanceReady.current) {
      appearanceReady.current = true; appearanceRef.current = data.appearance || DEFAULT_APPEARANCE;
      setAppearance(appearanceRef.current);
    }
    return data;
  }
  function lessonChanged(kind, result) {
    setBoot(previous => ({ ...previous, lessons: kind === 'delete'
      ? previous.lessons.filter(lesson => lesson.id !== result.id)
      : previous.lessons.map(lesson => lesson.id === result.id ? { ...lesson, title: result.title } : lesson) }));
    notify(kind === 'delete' ? '教案记录已删除，已导出的文件保留' : '教案记录名称已保存');
    refresh().catch(() => notify('操作已完成，列表刷新失败，请刷新页面', true));
  }
  function updateAppearance(next) {
    appearanceRef.current = next; setAppearance(next); setAppearanceState('正在保存…');
    appearanceChain.current = appearanceChain.current.catch(() => {}).then(async () => {
      await api('preferences', next);
      if (appearanceRef.current === next) setAppearanceState('已保存');
    }).catch(error => { if (appearanceRef.current === next) setAppearanceState('保存失败'); notify(error.message, true); });
  }
  useEffect(() => { const resize = () => setViewport(window.innerWidth); window.addEventListener('resize', resize); return () => window.removeEventListener('resize', resize); }, []);
  async function reloadDraft() { const data = await api('draft'); draftRef.current = data.draft; setDraft(data.draft); setChosen(data.items); setTex(data.tex); data.items.forEach(i => itemMap.current.set(i.id, i)); }
  useEffect(() => { refresh().then(reloadDraft).catch(e => notify(e.message, true)); const timer = setInterval(() => refresh().catch(() => {}), 6000); return () => clearInterval(timer); }, []);
  useEffect(() => { if (!bookId) return; let active = true; api('chapters?book=' + bookId).then(data => { if (active) {
    setChapters(data);
    setChapterId(previous => {
      if (!previous || data.some(ch => ch.id === previous)) return previous;
      reading.cancelRestore(); return '';
    });
  } }).catch(e => notify(e.message, true)); return () => { active = false; }; }, [bookId, revision, book?.toc_status]);
  useEffect(() => {
    if (!bookId || screen !== 'workbench') return;
    const control = { active: true };
    const timer = setTimeout(() => {
      const count = () => reading.pending.current?.bookId === bookId ? reading.pending.current.position.loadedCount
        : loadedItemsRef.current.scope === contentScope ? loadedItemsRef.current.count : 60;
      loadReadingItems(api, contentScope, count, () => control.active).then(data => { if (data && control.active) { setItems(data.items); setTotal(data.total); setItemsScope(contentScope); data.items.forEach(i => itemMap.current.set(i.id, i)); } }).catch(e => { if (control.active) notify(e.message, true); });
    }, query ? 250 : 0);
    return () => { control.active = false; clearTimeout(timer); };
  }, [bookId, screen, chapterId, query, difficulty, kind, review, revision, boot?.stats.items]);
  function updateDraft(next) {
    draftRef.current = next; setDraft(next); setChosen(next.ids.map(id => itemMap.current.get(id)).filter(Boolean)); setSaveState('正在保存…');
    saveChain.current = saveChain.current.catch(() => {}).then(async () => {
      const data = await api('draft', next);
      if (draftRef.current === next) { setTex(data.tex); setChosen(data.items); setSaveState('已保存'); }
    }).catch(e => { setSaveState('保存失败'); notify(e.message, true); });
  }
  function toggle(item) { itemMap.current.set(item.id, item); const d = draftRef.current; updateDraft({ ...d, ids: d.ids.includes(item.id) ? d.ids.filter(id => id !== item.id) : [...d.ids, item.id] }); }
  function clearSelection() {
    const previous = [...draftRef.current.ids];
    if (!previous.length) return;
    setClearedSelection(previous); updateDraft({ ...draftRef.current, ids: [] });
    notify('已清空 ' + previous.length + ' 项内容，可在右侧撤销恢复');
  }
  function undoClear() {
    if (!clearedSelection) return;
    updateDraft({ ...draftRef.current, ids: [...new Set([...clearedSelection, ...draftRef.current.ids])] });
    setClearedSelection(null); notify('已恢复清空前的选题');
  }
  async function contentDeleted(result, deleted) {
    const ids = new Set(deleted.map(item => item.id));
    deleted.forEach(item => itemMap.current.delete(item.id));
    draftRef.current = result.draft; setDraft(result.draft); setChosen(result.items); setTex(result.tex); setSaveState('已保存');
    setClearedSelection(previous => { const remaining = previous?.filter(id => !ids.has(id)); return remaining?.length ? remaining : null; });
    setItems(previous => previous.filter(item => !ids.has(item.id)));
    contentSelection.clear(); setRevision(value => value + 1);
    await refresh();
  }
  function move(id, amount) { const d = draftRef.current, ids = [...d.ids], i = ids.indexOf(id), j = i + amount; if (i < 0 || j < 0 || j >= ids.length) return; [ids[i], ids[j]] = [ids[j], ids[i]]; updateDraft({ ...d, ids }); }
  function dropSelection(id, targetId, after) {
    const d = draftRef.current;
    if (id === targetId || !d.ids.includes(id) || !d.ids.includes(targetId)) return;
    const ids = d.ids.filter(value => value !== id);
    ids.splice(ids.indexOf(targetId) + (after ? 1 : 0), 0, id);
    if (ids.some((value, index) => value !== d.ids[index])) updateDraft({ ...d, ids });
  }
  function openBook(b) {
    const saved = reading.open(b);
    loadedItemsRef.current = { scope: '', count: 60 };
    setBookId(b.id); setChapters([]); setItems([]); setItemsScope('');
    setChapterId(saved?.chapterId || ''); setQuery(saved?.query || ''); setKind(saved?.kind || '');
    setReview(saved?.review || ''); setDifficulty(saved?.difficulty || ''); setPage(saved?.page || 1);
    setTab(saved?.tab || (b.item_count || b.source !== 'pdf' ? 'items' : 'source'));
    setRevision(value => value + 1); setScreen('workbench');
  }
  function openChapter(ch) { setChapterId(ch.id); setPage(Math.max(ch.start_page, 1)); setTab(ch.item_count ? 'items' : book?.source === 'pdf' ? 'source' : 'items'); }
  function openOriginal(sourcePage) {
    if (!sourcePage) {
      const top = Math.max(0, originalBarRef.current?.getBoundingClientRect().bottom || 0);
      const cards = [...(itemListRef.current?.querySelectorAll('[data-source-page]') || [])];
      const current = cards.find(card => { const rect = card.getBoundingClientRect(); return rect.bottom > top + 8 && rect.top < window.innerHeight; });
      sourcePage = Number(current?.dataset.sourcePage) || items.find(item => item.book_id === bookId)?.source_page || chapter?.start_page || 1;
    }
    setPage(Math.max(1, Math.min(book.pages, sourcePage)));
    setModal({type: 'original', book, page: Math.max(1, Math.min(book.pages, sourcePage))});
  }
  async function action(label, fn) { setBusy(label); try { return await fn(); } catch (e) { notify(e.message, true); } finally { setBusy(''); } }
  async function pauseAllJobs() {
    await action('正在暂停全部识别任务', async () => {
      const state = await api('bootstrap');
      if (state.library_management) {
        await api('jobs/pause-all', {});
      } else {
        // Compatible with the running pre-upgrade service; do not restart its worker.
        const active = state.jobs.filter(job => ['queued','running'].includes(job.status)).sort((a,b) => (a.status === 'running') - (b.status === 'running'));
        for (const job of active) {
          try { await api('job', {id:job.id, action:'pause'}); }
          catch (error) {
            const latest = await api('bootstrap');
            if (latest.jobs.some(item => item.id === job.id && !['done','paused'].includes(item.status))) throw error;
          }
        }
      }
      await refresh(); notify('已暂停所有等待任务；正在识别的当前页保存后暂停');
    });
  }
  async function markDifficulty(item, value) { try { const data = await api('item', { id: item.id, difficulty: value }); itemMap.current.set(item.id, data.item); setItems(previous => previous.map(i => i.id === item.id ? data.item : i)); setChosen(previous => previous.map(i => i.id === item.id ? data.item : i)); notify('难度已保存为“' + value + '”'); } catch (e) { notify(e.message, true); } }
  async function resumeAllJobs() {
    await action('正在继续暂停的识别任务', async () => {
      const state = await api('bootstrap');
      let count = 0;
      if (state.job_resume_all) {
        count = (await api('jobs/resume-all', {})).count;
      } else {
        const liveBooks = new Set(state.books.map(book => book.id));
        const paused = state.jobs.filter(job => job.status === 'paused' && job.next_page <= job.end_page && liveBooks.has(job.book_id)).sort((a,b) => a.created - b.created);
        for (const job of paused) {
          try { await api('job', { id: job.id, action: 'resume' }); count++; }
          catch (error) {
            const latest = await api('bootstrap');
            if (latest.jobs.some(item => item.id === job.id && item.status === 'paused') && latest.books.some(book => book.id === job.book_id)) throw error;
          }
        }
      }
      await refresh();
      notify(count ? `已继续 ${count} 个暂停任务，保留已有进度；已完成资料不会重新识别` : '没有需要继续的暂停任务');
    });
  }
  async function finish() { await action('正在生成教案', async () => { await saveChain.current; const snapshot = draftRef.current; const result = await api('export', snapshot); setModal({ type: 'export', result, title: snapshot.title }); await refresh(); }); }
  async function preview() { await action('正在编译预览', async () => { await saveChain.current; const result = await api('preview', draftRef.current); setModal({ type: 'preview', result }); }); }
  async function recognize(type, start, end) { await action('正在加入识别队列', async () => { await api('recognize', { book_id: bookId, kind: type, start, end }); await refresh(); notify(type === 'toc' ? '目录识别已加入队列' : '内容识别已加入队列，可在识别任务中查看进度'); }); }

  async function requestExit() {
    try {
      const state = await api('shutdown-status');
      setModal({type:'exit', recognizing:state.recognizing});
    } catch (error) { notify(error.message, true); }
  }
  async function confirmExit() {
    setExiting(true);
    try {
      await saveChain.current;
      await api('draft', draftRef.current);
      await appearanceChain.current;
      const result = await api('shutdown', {confirmed:!!modal.recognizing});
      if (result.needs_confirmation) { setModal({type:'exit', recognizing:true}); return; }
      exitRef.current = true; setExited(true); setModal(null);
    } catch (error) { notify(error.message, true); }
    finally { setExiting(false); }
  }
  if (exited) return <div className="loading-screen"><Power size={42}/><h2>备课工作台已退出</h2><p>可以关闭此页面。再次使用时，请重新打开桌面快捷方式。</p></div>;
  if (!boot) return <div className="loading-screen"><BookOpen size={42}/><h2>正在打开备课工作台</h2><p>{toast?.message || '读取本地书库与教案…'}</p></div>;
  const jobsActive = boot.jobs.filter(j => ['queued', 'running'].includes(j.status));
  const jobsPaused = boot.jobs.filter(job => job.status === 'paused' && job.next_page <= job.end_page && boot.books.some(book => book.id === job.book_id));
  const pendingPages = boot.deferred_pages || [];
  const pdfBooks = boot.books.filter(b => b.source === 'pdf');
  const folders = boot.folders || [];
  const folderChoices = [{id:'all',name:'全部资料'}, {id:'',name:'未分类'}, ...folders];
  const currentFolder = folders.find(folder => folder.id === folderId);
  const visibleBooks = boot.books.filter(b => (folderId === 'all' || (b.folder_id || '') === folderId) && (!stage || b.stage === stage || b.stage === '初高中') && (!query || b.title.includes(query)));
  const selectFolder = id => { setFolderId(id); setStage(''); setScreen('library'); setQuery(''); };
  const managementAvailable = !!boot.library_management;
  const importFolder = folderId === 'all' ? '' : folderId;
  const knowledgeCount = chosen.filter(i => i.kind === 'knowledge').length, exerciseCount = chosen.filter(i => i.kind === 'exercise').length;
  const inWorkbench = screen === 'workbench' && !!book;
  const widths = panelWidths(appearance.widths, viewport, panel, inWorkbench, showNavigation);
  const resizeHandle = (name, label) => viewport > 700 && <ResizeHandle name={name} label={label} value={widths[name]} maximum={widthMaximum(name, widths, viewport, panel, inWorkbench, showNavigation)} rootRef={appRef}
    onCommit={width => updateAppearance({ ...appearanceRef.current, widths: { ...appearanceRef.current.widths, [name]: width } })}/>;

  return <div ref={appRef} className={'app ' + (panel ? '' : 'panel-hidden') + (showNavigation ? '' : ' navigation-hidden')} style={{ ...themeVariables(appearance), ...Object.fromEntries(Object.entries(widths).map(([name, width]) => ['--' + name + '-width', width + 'px'])) }}>
    <aside className="navigation" id="pane-navigation" hidden={!showNavigation}>
      {resizeHandle('navigation', '导航区')}
      <a className="brand" href="#" onClick={e => { e.preventDefault(); setScreen('library'); setQuery(''); }}><span className="brand-icon"><BookOpen size={24}/></span><div><strong>备课工作台</strong><span>数学 · 我的教学资料室</span></div></a>
      <nav>{[[Library, 'library', '我的书库'], [BookOpen, 'workbench', '内容工作台'], [Layers, 'jobs', '识别任务'], [Upload, 'uploads', '上传记录'], [Trash2, 'trash', '回收站'], [FileCheck2, 'history', '教案记录']].map(([Icon, key, label]) => <button key={key} className={screen === key ? 'active' : ''} onClick={() => { if (key === 'workbench') { const target = book || boot.books[0]; if (target) openBook(target); else setModal({type:'upload'}); } else { setScreen(key); setQuery(''); } }}><Icon size={19}/>{label}{key === 'jobs' && jobsActive.length > 0 && <small>{jobsActive.length}</small>}</button>)}</nav>
      <div className="nav-divider"/><div className="nav-label">我的分类</div>
      <div className="folder-navigation">{folderChoices.map(folder => <button key={folder.id} className={'category-link ' + (screen === 'library' && folderId === folder.id ? 'active' : '')} aria-pressed={screen === 'library' && folderId === folder.id} onClick={() => selectFolder(folder.id)}><FolderOpen size={15}/><span className="folder-name">{folder.name}</span><span>{boot.books.filter(b => folder.id === 'all' || (b.folder_id || '') === folder.id).length}</span></button>)}</div>
      <div className="nav-bottom"><div className="local-note"><span className="status-dot"/><span>本地存储 · 自动保存</span></div><button className={screen === 'settings' ? 'active settings-link' : 'settings-link'} onClick={() => setScreen('settings')}><Settings2 size={18}/>识别与设置</button><div className="profile"><div className="avatar">莫</div><div><strong>莫老师的备课空间</strong><small>让备课更从容</small></div></div></div>
    </aside>

    <div className="main-shell">
      <header className="topbar"><div className="topbar-leading"><button className="icon-button sidebar-toggle" aria-label={showNavigation ? '隐藏侧边栏' : '展开侧边栏'} title={showNavigation ? '隐藏侧边栏' : '展开侧边栏'} aria-expanded={showNavigation} aria-controls="pane-navigation" onClick={() => setShowNavigation(value => !value)}>{showNavigation ? <PanelLeftClose size={19}/> : <PanelLeftOpen size={19}/>}</button><div className="breadcrumb">我的备课空间 <ChevronRight size={14}/> <span>{{library: '书库', workbench: book?.title || '内容工作台', jobs: '识别任务', uploads: '上传记录', trash: '回收站', history: '教案记录', settings: '识别与设置'}[screen]}</span></div></div><div className="topbar-actions"><Button className="exit-program" icon={Power} disabled={!boot.shutdown_available} title={boot.shutdown_available?"退出后台程序":"下次正常启动服务后可用"} onClick={requestExit}>退出程序</Button><span className="local-badge"><Monitor size={14}/> 本地运行</span><button className="icon-button appearance-shortcut" aria-label="外观与分区" title="外观与分区" onClick={() => setScreen('settings')}><Settings2 size={18}/></button><button className="icon-button" aria-label={panel ? '收起教案面板' : '展开教案面板'} onClick={() => setPanel(!panel)}>{panel ? <PanelRightClose size={19}/> : <PanelRightOpen size={19}/>}</button></div></header>
      <main>
      {pendingPages.length > 0 && screen !== 'jobs' && <div className="deferred-banner" role="status"><AlertCircle size={19}/><div><strong>{pendingPages.length} 页待共同核对</strong><span>问题页已暂缓，先录入其余内容，最后一起处理。</span></div><Button onClick={() => setScreen('jobs')}>查看清单</Button></div>}
      {screen === 'library' && <div className="library-page">
        <div className="page-heading"><div><h1>我的书库</h1><p>收藏好内容，准备每一堂课。</p></div><Button variant="primary" icon={Plus} onClick={() => setModal({type: 'upload'})}>导入资料</Button></div>
        <div className="library-summary"><div><span className="summary-symbol">∑</span><div><h3>从书籍到教案，在这里完成。</h3><p>按目录找到知识点与习题，加入教案后自动整理为你的 LaTeX 风格。</p></div></div><div className="summary-numbers"><strong>{pdfBooks.length}<span>本参考书</span></strong><i/><strong>{boot.stats.items}<span>条可选内容</span></strong></div></div>
        <div className="library-toolbar"><div className="tabs">{folderChoices.map(folder => <button className={folderId === folder.id ? 'active' : ''} key={folder.id} onClick={() => selectFolder(folder.id)}>{folder.name}</button>)}</div><div className="filters"><select aria-label="筛选学段" value={stage} onChange={e => setStage(e.target.value)}><option value="">全部学段</option><option>初中</option><option>高中</option></select><div className="search-box"><Search size={16}/><input placeholder="搜索书名、年份…" aria-label="搜索书籍" value={query} onChange={e => setQuery(e.target.value)}/></div></div></div>
        {!managementAvailable && <p className="notice">文件夹删除、资料回收站和上传记录将在下次正常启动服务后启用。当前识别继续运行，“一键暂停”现在即可使用。</p>}
        <div className="folder-toolbar"><span><FolderOpen size={17}/> {folderChoices.find(f => f.id === folderId)?.name || '未分类'} · {visibleBooks.length} 份资料</span><div className="record-actions"><Button icon={Plus} onClick={() => setModal({type:'folder'})}>新建文件夹</Button>{currentFolder && <Button icon={Trash2} disabled={!managementAvailable} onClick={() => setModal({type:'library-action', title:'删除文件夹', label:'删除文件夹', description:`删除“${currentFolder.name}”后，其中的资料自动进入“未分类”。资料和识别进度会保留。`, route:'folders/delete', value:{id:folderId}, unfile:true})}>删除文件夹</Button>}</div></div>
        <div className="book-grid">{visibleBooks.map((b, index) => <article className="book-card" key={b.id}><button className="book-open" onClick={() => openBook(b)}><div className={'book-art tone-' + (b.source === 'samples' ? 'sample' : b.kind === 'knowledge' ? 'green' : b.stage === '高中' ? 'blue' : ['sand','rose','blue'][index % 3])}><div className="book-spine"/><div className="cover-top"><span>{b.source === 'samples' ? 'LESSON ARCHIVE' : b.stage + '数学'}</span><BookOpen size={20}/></div><div className="cover-title">{b.title}</div><div className="cover-bottom"><span>{b.kind === 'knowledge' ? '知识 · 方法 · 体系' : b.source === 'samples' ? '你的风格，持续积累' : '思考 · 训练 · 进阶'}</span><span>{b.source === 'samples' ? '∑' : (b.title.match(/^(20\d{2}|\d{2})/) || [''])[0]}</span></div></div><div className="book-info"><div className="book-tags"><span>{b.source === 'samples' ? '教案示例' : b.kind === 'knowledge' ? '知识点' : b.kind === 'mixed' ? '知识点与习题' : '习题'}</span><span>{b.stage}</span>{b.file_format && b.source !== 'samples' && <span>{b.file_format.toUpperCase()}</span>}</div><h3>{b.title}</h3><p>{b.source === 'samples' ? '原始 LaTeX 源文件' : `${b.pages} 页 · 已处理 ${b.processed} 页`}<ChevronRight size={16}/></p><div className="book-state"><span className={'mini-dot ' + (b.item_count ? 'ready' : '')}/>{b.item_count ? `${b.item_count} 条内容可选` : '等待视觉识别'}<span>{b.toc_status === '待识别' ? (boot.toc_first_import ? '目录待识别' : '可直接导入内容') : b.toc_status.includes('按页导入') ? b.toc_status.split(' · ')[0] : '查看目录'}</span></div></div></button><div className="book-folder-row"><span><FolderOpen size={13}/>{folders.find(f => f.id === b.folder_id)?.name || '未分类'}</span><button className="text-button" aria-label={'修改资料名称：'+b.title} onClick={() => setModal({type:'rename-material',book:b})}>改名</button><button className="text-button" aria-label={'移动资料：'+b.title} onClick={() => setModal({type:'move-material',book:b})}>移动</button><button className="text-button danger-text" aria-label={'删除资料：'+b.title} disabled={!managementAvailable} onClick={() => setModal({type:'library-action',title:'删除资料',label:'移入回收站',description:`将“${b.title}”移入回收站，可恢复资料、原文件与识别结果；已选教案内容保留。正在识别时请先暂停并等待当前页保存完成。`,route:'material/trash',value:{book_id:b.id}})}>删除</button></div></article>)}</div>
        {!visibleBooks.length && <div className="empty-state"><Search size={34}/><h3>暂无匹配资料</h3><p>可以导入资料、移动已有资料到此文件夹，或调整筛选条件。</p></div>}
        <div className="library-footer"><span><FolderOpen size={15}/> 按文件夹整理资料，提取范围在导入时单独选择</span><button className="text-button" onClick={() => action('正在扫描文件夹', async () => { await api('scan', {}); await refresh(); notify('文件夹扫描完成'); })}><RefreshCw size={14}/>重新扫描</button></div>
      </div>}

      {screen === 'workbench' && book && <div className="workbench">
        <aside className="chapter-sidebar" id="pane-chapters">{resizeHandle('chapters', '目录区')}<button className="text-button back-link" onClick={() => { setScreen('library'); setQuery(''); }}><ArrowLeft size={15}/>返回书库</button><div className="book-mini"><BookOpen size={23}/><div><h3>{book.title}</h3><p>{book.stage} · {book.source === 'samples' ? '教案源文件' : book.pages + ' 页'}</p></div></div><div className="chapter-label"><strong>目录</strong>{book.source === 'pdf' && <button className="icon-button" title="编辑目录" aria-label="编辑目录" onClick={() => setModal({type: 'toc', book, chapters})}><PencilLine size={15}/></button>}</div><div className="chapter-scroll"><button className={'chapter ' + (!chapterId ? 'selected' : '')} onClick={() => { setChapterId(''); setPage(1); }}><ListTree size={15}/><span>全部内容</span><small>{book.item_count}</small></button>{chapters.filter(ch => !['待识别', '未识别到目录 · 按页导入', '目录待定位 · 按页导入', '目录识别失败 · 按页导入'].includes(ch.source)).map(ch => <button key={ch.id} className={'chapter level-' + ch.level + (ch.id === chapterId ? ' selected' : '')} onClick={() => openChapter(ch)}><span>{ch.title}</span>{ch.item_count > 0 ? <small>{ch.item_count}</small> : <small className="page-number">{ch.start_page > 0 ? ch.start_page : ''}</small>}</button>)}</div>{book.source === 'pdf' && <div className="chapter-actions"><p>{book.toc_status === '待识别' ? '目录可选，没有目录也可直接导入内容。' : book.toc_status}</p><Button variant="primary" icon={FileText} onClick={() => recognize('content', 1, book.pages)} disabled={!!busy}>直接导入全部内容</Button><Button icon={Sparkles} onClick={() => setModal({type: 'toc-recognize', book})} disabled={!!busy}>识别书籍目录</Button></div>}</aside>
        <section className="content-browser"><div className="content-heading"><div><h1>{chapter?.title || (book.source === 'samples' ? '从你的教案开始' : '全书内容')}</h1><p>{book.source === 'samples' ? '保留原始内容与公式，沿用熟悉的教案风格。' : `PDF 第 ${chapter?.start_page || 1}–${chapter?.end_page || book.pages} 页 · 公式与插图可校对`}</p></div>{book.source === 'pdf' && <Button icon={Sparkles} onClick={() => recognize('content', chapter?.start_page || 1, chapter?.end_page || book.pages)} disabled={!!busy}>识别{chapter ? '本节' : '全书'}</Button>}</div>
          {book.source === 'pdf' && book.toc_status.includes('按页导入') && <p role="status" className="notice">{book.toc_status}。内容会继续保存在“全部内容”，可稍后重新识别或手动编辑目录；成功建立目录后会自动重新归类已有内容。</p>}
          <div className="reading-memory-control"><label><input type="checkbox" checked={reading.enabled} onChange={e => reading.toggle(e.target.checked)}/>记住每本书的阅读位置</label><span>{!reading.persistent ? "浏览器无法保存，当前窗口内仍可记忆" : reading.enabled ? "已启用 · 再次打开时继续上次阅读" : "已关闭 · 再次打开时从头阅读"}</span></div>
          <div className="content-tabs"><div className="tabs"><button className={tab === 'items' ? 'active' : ''} onClick={() => setTab('items')}>已提取内容 <span>{total}</span></button>{book.source === 'pdf' && <button className={tab === 'source' ? 'active' : ''} onClick={() => setTab('source')}>原书页面</button>}</div><button className="text-button" onClick={() => setRevision(r => r+1)}><RefreshCw size={14}/>刷新内容</button></div>
          {tab === 'items' ? <>{book.source === 'pdf' && <div className="original-link-bar" ref={originalBarRef}><span>核对当前内容的书籍原页</span><Button icon={FileText} onClick={() => openOriginal()}>查看原 PDF</Button></div>}<div className="content-filters"><div className="search-box"><Search size={16}/><input aria-label="搜索内容" value={query} placeholder="搜索本书内容…" onChange={e => setQuery(e.target.value)}/></div><select aria-label="筛选内容类型" value={kind} onChange={e => setKind(e.target.value)}><option value="">全部内容</option><option value="knowledge">知识点</option><option value="exercise">习题</option></select><select aria-label="筛选难度" value={difficulty} onChange={e => setDifficulty(e.target.value)}><option value="">全部难度</option><option>简单</option><option>中档</option><option>难</option></select><select aria-label="筛选校对状态" value={review} onChange={e => setReview(e.target.value)}><option value="">全部状态</option><option>待校对</option><option>已校对</option><option>待重绘</option><option>已有源码</option></select></div>
          <ContentSelectionBar total={total} selection={contentSelection} available={!!boot.item_batch_deletion} disabled={!!busy || !boot.item_batch_deletion || itemsScope !== contentScope} Button={Button} onDelete={items => setModal({type:"delete-content", items})}/>
          <div className="item-list" ref={itemListRef}>{items.map((item, n) => <article className={'content-item ' + (selected.has(item.id) ? 'selected-item' : '') + (contentSelection.has(item.id) ? ' marked-for-deletion' : '')} key={item.id} data-item-id={item.id} data-source-page={item.book_id === bookId ? item.source_page : undefined}><div className="item-top"><div><input className="content-delete-selection" type="checkbox" aria-label={"选择删除：" + item.title} checked={contentSelection.has(item.id)} disabled={!!busy || !boot.item_batch_deletion || contentSelection.loading || itemsScope !== contentScope} onChange={() => contentSelection.toggle(item)}/><span className="item-index">{String(n+1).padStart(2,'0')}</span>{item.kind === 'exercise' ? <select className={'difficulty ' + ({'简单':'easy','中档':'medium','难':'hard'}[item.difficulty])} aria-label={item.title + '难度'} value={item.difficulty} onChange={e => markDifficulty(item, e.target.value)}><option>简单</option><option>中档</option><option>难</option></select> : <span className="knowledge-tag">知识点</span>}<span className="review-state">{item.review}</span><ModelReviewStatus review={item.model_review}/></div><button className={'select-button ' + (selected.has(item.id) ? 'is-selected' : '')} aria-label={(selected.has(item.id) ? '取消选择：' : '加入教案：') + item.title} onClick={() => toggle(item)}>{selected.has(item.id) ? <Check size={16}/> : <Plus size={16}/>}<span>{selected.has(item.id) ? '已加入' : '加入教案'}</span></button></div><h3>{item.title}</h3><MathContent text={item.latex} compact/><Diagram item={item}/><footer><span>{book.source === 'pdf' && item.source_page ? <button className="text-button source-page-link" onClick={() => openOriginal(item.source_page)}>原 PDF 第 {item.source_page} 页<ExternalLink size={11}/></button> : '来自教案源文件'}{item.kind === 'exercise' ? ' · ' + item.difficulty_source + '难度' : ''}</span><button className="text-button" onClick={() => setModal({type:'editor', item})}><PencilLine size={14}/>查看与校对</button></footer></article>)}</div>
          {!items.length && <div className="empty-state"><BookOpen size={38}/><h3>{query || difficulty || kind || review ? '没有符合筛选条件的内容' : '这一节还在等待转录'}</h3><p>{query || difficulty || kind || review ? '更换关键词或筛选条件后再试。' : '识别会保留完整题干、公式，并用 TikZ 重绘插图。'}</p>{book.source === 'pdf' && <Button variant="primary" icon={Sparkles} onClick={() => recognize('content', chapter?.start_page || 1, chapter?.end_page || book.pages)}>识别{chapter ? '这一节' : '本书'}</Button>}</div>}
          {total > items.length && <Button className="load-more" disabled={!!busy || itemsScope !== contentScope} onClick={() => action('加载更多', async () => { const qs = new URLSearchParams({book:bookId,chapter:chapterId,q:query,difficulty,kind,review,offset:String(items.length)});loadedItemsRef.current = {scope:contentScope,count:items.length+60};const data = await api('items?'+qs);if(contentScopeRef.current !== contentScope)return;setItems(previous => { const seen = new Set(previous.map(item => item.id)); return [...previous,...data.items.filter(item => !seen.has(item.id))]; }); data.items.forEach(i => itemMap.current.set(i.id,i)); })}>加载更多（还有 {total-items.length} 条）</Button>}
          {chapterId && <Button className="manual-add" icon={Plus} onClick={() => setModal({type:'manual',book,chapter})}>手动补充内容</Button>}
          </> : <div className="source-reader"><div className="source-toolbar"><span>原书仅用于阅读与校对，教案插图由 TikZ 重绘</span><div><button className="icon-button" aria-label="上一页" disabled={page <= 1} onClick={() => setPage(page-1)}><ChevronLeft size={18}/></button><input aria-label="原书页码" type="number" min="1" max={book.pages} value={page} onChange={e => setPage(Math.max(1,Math.min(book.pages,Math.trunc(Number(e.target.value))||1)))}/><span>/ {book.pages}</span><button className="icon-button" aria-label="下一页" disabled={page >= book.pages} onClick={() => setPage(page+1)}><ChevronRight size={18}/></button></div></div><img key={bookId+'-'+page} src={`/api/page/${bookId}/${page}`} alt={`${book.title}，PDF 第 ${page} 页`}/><Button variant="primary" icon={Sparkles} onClick={() => recognize('content',page,page)}>识别当前页</Button><Button icon={Sparkles} onClick={() => setModal({type:'page-review',book,page,tab:'chat'})}>与 AI 沟通本页</Button><Button icon={PencilLine} onClick={() => setModal({type:'page-review',book,page,tab:'manual'})}>手动录入本页</Button></div>}
        </section></div>}

      {['trash','uploads'].includes(screen) && <MaterialRecords type={screen} records={screen === 'trash' ? boot.trash || [] : boot.uploads || []} available={managementAvailable} deletionAvailable={boot.material_deletion} busy={!!busy} Button={Button}
        onOpen={record => { const source = boot.books.find(b => b.id === record.book_id); if (source) openBook(source); else { setScreen('trash'); notify('资料已在回收站，请先恢复'); } }}
        onRestore={record => action('正在恢复资料', async () => { await api('material/restore', {book_id:record.id}); await refresh(); notify('资料已恢复，暂停的识别任务可手动继续'); })}
        onDelete={record => setModal(screen === 'trash' ? {type:'library-action',title:'彻底删除资料',label:'确认彻底删除',description:`彻底删除“${record.title}”？此操作不能撤回。将删除上传原文件及 PDF 副本、目录、已识别内容、识别结果与任务、上传记录，并移除当前教案中的相关选题。历史导出教案保留；项目自带原书和示例源码保留，重新扫描也不会自动入库。`,route:'material/delete',value:{book_id:record.id,confirmed:true}} : {type:'library-action',title:'删除上传记录',label:'永久删除记录',description:`永久删除“${record.title}”的上传记录？此操作不能撤回，资料、识别任务和回收站不受影响。`,route:'uploads/delete',value:{id:record.id}})}/>} 

      {screen === 'jobs' && <div className="standard-page">
        <div className="page-heading"><div><h1>识别任务</h1><p>新上传资料自动排队。重新开始会保留进度，只继续暂停任务。</p></div><div className="record-actions"><Button icon={Pause} disabled={!!busy || !jobsActive.length} onClick={pauseAllJobs}>一键暂停</Button><Button variant="primary" icon={Play} disabled={!!busy || !jobsPaused.length} onClick={resumeAllJobs}>一键重新开始识别</Button></div></div>
        <div className="connection-banner"><span className={'status-dot '+(!boot.codex.logged_in?'offline':'')}/><strong>{boot.codex.logged_in?'Codex 已登录':'Codex 尚未登录'}</strong><span>每个任务保留自己的识别渠道；暂停后当前页处理完毕即停止。</span></div>
        <AllJobReviewControls jobs={boot.jobs} books={boot.books} available={!!boot.visual_review_batch_available} disabled={!!busy || reviewUpdates > 0} onSavingChange={reviewSaving} api={api} refresh={refresh} notify={notify} Button={Button}/>
        <section className="deferred-section" aria-label="待共同核对清单">
          <div className="deferred-heading"><AlertCircle size={21}/><div><h2>待共同核对 <span>{pendingPages.length} 页</span></h2><p>先完成其余内容，最后一起处理这些页。暂缓页不计入已识别页数，原识别记录保留。</p></div></div>
          {pendingPages.length ? <div className="deferred-list">{pendingPages.map(entry => {
            const sourceBook = boot.books.find(b => b.id === entry.book_id);
            const retrying = jobsActive.some(j => j.book_id === entry.book_id && j.kind === 'content' && j.start_page === entry.page && j.end_page === entry.page);
            return <article className="deferred-page" key={entry.book_id + ':' + entry.page}>
              <div className="deferred-page-heading"><h3>{entry.book_title}</h3><span>PDF 第 {entry.page} 页 · 暂未入库</span></div>
              <p>{entry.reason}</p>
              <div className="deferred-actions"><Button icon={Sparkles} disabled={!sourceBook} onClick={() => setModal({type: 'page-review', book: sourceBook, page: entry.page, tab: 'chat'})}>与 AI 沟通</Button><Button icon={PencilLine} disabled={!sourceBook} onClick={() => setModal({type: 'page-review', book: sourceBook, page: entry.page, tab: 'manual'})}>手动录入</Button><Button icon={Eye} disabled={!sourceBook} onClick={() => setModal({type: 'original', book: sourceBook, page: entry.page})}>查看原页</Button><Button icon={RefreshCw} disabled={!!busy || retrying} onClick={() => action('正在安排本页重试', async () => { await api('recognize', {book_id: entry.book_id, kind: 'content', start: entry.page, end: entry.page}); await refresh(); notify('本页已加入重试队列，成功入库后才会移出清单'); })}>{retrying ? '本页重试中' : '重新识别本页'}</Button></div>
            </article>;
          })}</div> : <p className="deferred-empty">暂时没有问题页；后续如有无法辨认的题设或图形，会自动记录在这里。</p>}
        </section>
        <JobSelectionBar jobs={boot.jobs} selection={jobSelection} disabled={!!busy || !boot.job_batch_deletion} Button={Button} onDelete={jobs => setModal({type:'delete-jobs', jobs})}/>
        {!boot.job_batch_deletion && <p className="footnote">下次启动后台服务后，可批量删除任务并停止后续产出。</p>}
        <div className="job-list">{boot.jobs.map(job => {
          const progress = Math.min(100, Math.round((job.next_page-job.start_page)/(job.end_page-job.start_page+1)*100));
          const deferredCount = job.kind === 'content' ? pendingPages.filter(entry => entry.book_id === job.book_id && entry.page >= job.start_page && entry.page <= job.end_page).length : 0;
          const needsReview = job.status === 'done' && deferredCount > 0;
          const message = job.status === 'done' && job.kind === 'content' ? (deferredCount ? `本轮已处理完，${deferredCount} 页留待共同核对` : '本次范围识别完成，内容待校对') : job.message;
          return <article className="job" key={job.id}><input className="job-selection" type="checkbox" aria-label={`选择任务：${job.book_title} · ${job.kind === 'toc' ? '目录' : '内容'} · 第 ${job.start_page}–${job.end_page} 页`} checked={jobSelection.has(job.id)} disabled={!!busy || !boot.job_batch_deletion} onChange={() => jobSelection.toggle(job.id)}/><div className="job-icon">{job.kind==='toc'?<ListTree size={23}/>:<FileText size={23}/>}</div><div className="job-main"><div><h3>{job.book_title}</h3><span className={'job-status '+(needsReview ? 'deferred' : job.status)}>{needsReview ? '本轮完成 · 待核对' : {queued:'等待中',running:'正在识别',paused:'已暂停',done:'已完成'}[job.status]}</span></div><p>{job.kind==='toc'?'目录识别':`内容转录 · 第 ${job.start_page}–${job.end_page} 页`}{deferredCount > 0 && ` · 暂缓 ${deferredCount} 页`} · {job.provider_label || 'Codex / ChatGPT 登录'}</p><div className="progress-track"><span style={{width:progress+'%'}}/></div><small>{message}</small></div><div className="job-actions">{job.kind==='content'&&<JobReviewToggle job={job} available={boot.visual_review_available} disabled={!!busy || reviewUpdates > 0} onSavingChange={reviewSaving} api={api} refresh={refresh} notify={notify}/>}<span>{progress}%</span>{job.status!=='done'&&<Button icon={job.status==='paused'?Play:Pause} onClick={()=>action('正在更新任务',async()=>{await api('job',{id:job.id,action:job.status==='paused'?'resume':'pause'});await refresh();})}>{job.status==='paused'?'继续':'暂停'}</Button>}<Button icon={Trash2} disabled={!!busy || !boot.job_batch_deletion} title="删除后停止本任务的后续产出，保留已有书库内容" onClick={() => setModal({type:'delete-jobs',jobs:[job]})}>删除任务</Button></div></article>;
        })}{!boot.jobs.length&&<div className="empty-state"><Layers size={36}/><h3>尚无识别任务</h3><p>打开书籍，选择目录或章节即可开始识别。</p></div>}</div>
        <p className="footnote">进度表示本轮已处理的范围，含暂缓页；暂缓页尚未入库。题设、图形或转写内容需要核对时自动留到最后，整书识别不会反复重试这些页。额度不足、断网或超时仍会暂停并保留当前页。</p>
      </div>}

      {screen === 'history' && <LessonHistory lessons={boot.lessons} available={!!boot.lesson_management} api={api} onChanged={lessonChanged} Modal={Modal} Button={Button}/>}

      {screen === 'settings' && <div className="standard-page"><div className="page-heading"><div><h1>识别与设置</h1><p>本地整理和排版，支持 Codex 登录与多模态 API。</p></div></div><AppearanceSettings value={appearance} saveState={appearanceState} onChange={updateAppearance}/><ModelSettings value={boot.model_connection} codex={boot.codex} api={api} refresh={refresh}/><section className="settings-section"><h3><FileText size={20}/>教案模板</h3><dl><dt>参考来源</dt><dd>教案示例库中的 8 份 LaTeX 源文件</dd><dt>正文结构</dt><dd>知识总结 → 练习；分别连续编号</dd><dt>页眉</dt><dd>作者：数学备课工作台 / 学无定法，贵在坚持</dd><dt>版式</dt><dd>Letter 纸型；左右 2.5 cm，上 2 cm，下 1.8 cm；1.65 倍行距</dd><dt>题后留白</dt><dd>简单题 3 cm，普通题 5 cm，证明或解答题 6 cm</dd><dt>插图</dt><dd>TikZ 源码绘制；未完成重绘的内容会阻止正式导出</dd><dt>编译环境</dt><dd>{boot.latex_available?'已找到 XeLaTeX，可本地生成 PDF':'未找到 XeLaTeX，可导出源码'}</dd></dl></section><section className="settings-section"><h3><FolderOpen size={20}/>本地文件</h3><p className="path-text">{boot.data_path}</p><p>上传书籍、数据库、识别进度、当前教案草稿及导出文件统一保存在 F 盘。原有书籍采用原路径读取。</p><p>书名保留“25、26、27”等年份标识。不同年份版本作为独立书籍管理。</p></section></div>}
      </main>
    </div>

    {panel && <aside className="lesson-panel" id="pane-lesson">{resizeHandle('lesson', '备课区')}<div className="lesson-panel-header"><span className="document-icon small"><FileText size={19}/></span><div><h2>本次教案</h2><p><span className={'mini-dot '+(saveState==='已保存'?'ready':'')}/>{saveState}</p></div><button className="icon-button" title="查看当前 LaTeX" aria-label="查看当前 LaTeX" onClick={()=>setModal({type:'code'})}><Code2 size={18}/></button></div><label className="field-label" htmlFor="lesson-title">教案名称</label><input id="lesson-title" className="lesson-title-input" value={draft.title} onChange={e=>{const next={...draftRef.current,title:e.target.value};draftRef.current=next;setDraft(next);}} onBlur={()=>updateDraft({...draftRef.current})}/><div className="selection-stats"><span><strong>{knowledgeCount}</strong> 知识点</span><i/><span><strong>{exerciseCount}</strong> 习题</span></div><div className="selected-heading"><h3>已选内容 <span>{chosen.length} 项</span></h3><button className="clear-selection" aria-label="一键清空已选内容" disabled={!draft.ids.length || !!busy} onClick={clearSelection}><X size={13}/>一键清空</button></div>{clearedSelection && <div className="undo-clear" role="status"><span>已清空 {clearedSelection.length} 项</span><button onClick={undoClear}>撤销清空</button><button className="icon-button" aria-label="关闭清空提示" onClick={() => setClearedSelection(null)}><X size={12}/></button></div>}<LessonSelection items={chosen} busy={!!busy} onMove={move} onDrop={dropSelection} onEdit={item=>setModal({type:"editor",item})} onRemove={toggle}/><div className="lesson-panel-footer"><label className="checkbox-label"><input type="checkbox" checked={draft.spacing} onChange={e=>updateDraft({...draftRef.current,spacing:e.target.checked})}/>保留学生作答空间</label><p><CheckCircle2 size={14}/>采用你的教案示例风格</p><Button className="finish-button" variant="primary" icon={Check} onClick={finish} disabled={!chosen.length||!!busy}>内容选择完成</Button><div className="secondary-actions"><Button icon={Eye} onClick={preview} disabled={!chosen.length||!!busy}>预览教案</Button><Button icon={Code2} onClick={()=>setModal({type:'code'})}>查看源码</Button></div><span className="auto-note">每次选择都会同步更新 LaTeX 草稿</span></div></aside>}

    {busy && <div className="busy-indicator"><Loader2 size={18} className="spin"/>{busy}…</div>}
    {toast && <div role="status" className={'toast '+(toast.error?'error':'')}><span>{toast.error?<AlertCircle size={18}/>:<CheckCircle2 size={18}/>}</span><p>{toast.message}</p><button className="icon-button" aria-label="关闭提示" onClick={()=>setToast(null)}><X size={16}/></button></div>}
    {modal?.type==='exit'&&<ExitDialog recognizing={modal.recognizing} busy={exiting} confirm={confirmExit} close={()=>setModal(null)} Modal={Modal} Button={Button}/>}
    {modal?.type==='delete-jobs'&&<JobDeleteDialog jobs={modal.jobs} api={api} refresh={refresh} notify={notify} Modal={Modal} Button={Button} close={()=>setModal(null)}/>}
    {modal?.type==='delete-content'&&<ContentDeleteDialog items={modal.items} api={api} beforeDelete={() => saveChain.current} onDeleted={contentDeleted} notify={notify} Modal={Modal} Button={Button} close={()=>setModal(null)}/>}
    {modal?.type==='library-action'&&<ConfirmLibraryAction {...modal} api={api} Modal={Modal} Button={Button} close={()=>setModal(null)} done={async()=>{await refresh();if(modal.route==='material/delete'){itemMap.current.clear();await reloadDraft();setClearedSelection(null);setRevision(value=>value+1);}if(modal.unfile)setFolderId('');setModal(null);notify(modal.route==='material/delete'?'资料已彻底删除':modal.route==='jobs/delete'?'识别任务记录已删除，已导入内容保留':modal.route==='uploads/delete'?'上传记录已永久删除':modal.route==='folders/delete'?'文件夹已删除，资料已转入未分类':'资料已移入回收站，可随时恢复');}}/>}
    {modal?.type==='upload'&&<UploadModal folders={folders} initialFolder={importFolder} token={token} maxBytes={boot.max_upload_bytes} tocFirst={!!boot.toc_first_import} api={api} Modal={Modal} Button={Button} close={()=>{setModal(null);refresh().catch(e=>notify(e.message,true));}} done={async({ids,complete})=>{const data=await refresh();if(complete){setModal(null);if(ids.length===1){const imported=data.books.find(b=>b.id===ids[0]);if(imported)openBook(imported);}else{setScreen('library');setFolderId('all');setStage('');setQuery('');}notify(`已上传 ${ids.length} 份资料并加入识别队列，可在识别任务中查看进度`);}}} notify={notify}/>}
    {modal?.type==='folder'&&<FolderModal api={api} Modal={Modal} Button={Button} close={()=>setModal(null)} done={async folder=>{await refresh();setModal(null);setFolderId(folder.id);setStage('');setQuery('');notify('文件夹已创建，可导入资料或将已有资料移动到这里');}}/>}
    {modal?.type==='rename-material'&&<RenameMaterialModal book={modal.book} available={!!boot.material_rename} api={api} Modal={Modal} Button={Button} close={()=>setModal(null)} done={async()=>{await refresh();setModal(null);notify('资料名称已保存，识别任务继续运行');}}/>}
    {modal?.type==='move-material'&&<MoveMaterialModal book={modal.book} folders={folders} api={api} Modal={Modal} Button={Button} close={()=>setModal(null)} done={async()=>{await refresh();setModal(null);notify('资料分类已保存');}}/>}
    {modal?.type==='original'&&<OriginalPdfModal book={modal.book} initialPage={modal.page} onPageChange={setPage} close={()=>setModal(null)} onReview={(page,tab)=>setModal({type:'page-review',book:modal.book,page,tab})}/>}
    {modal?.type==='page-review'&&<PageReview book={modal.book} page={modal.page} initialTab={modal.tab} api={api} Modal={Modal} Button={Button} MathContent={MathContent} close={()=>setModal(null)} done={async result=>{setRevision(r=>r+1);await refresh();notify(result.count ? `本页已入库 ${result.count} 条，已移出待核对清单` : '已确认本页无需要录入的内容');}}/>}
    {modal?.type==='editor'&&<EditorModal item={modal.item} canUseSource={boot.books.some(book=>book.id===modal.item.book_id&&book.source==='pdf')&&!!modal.item.source_page} close={()=>setModal(null)} notify={notify} onSave={async item=>{itemMap.current.set(item.id,item);setRevision(r=>r+1);await reloadDraft();await refresh();}}/>}
    {modal?.type==='manual'&&<ManualModal book={modal.book} chapter={modal.chapter} close={()=>setModal(null)} done={()=>{setModal(null);setRevision(r=>r+1);refresh();notify('内容已添加');}} notify={notify}/>}
    {modal?.type==='toc-recognize'&&<TocRecognitionModal book={modal.book} close={()=>setModal(null)} notify={notify} optional={!!boot.toc_optional} done={kind=>{setModal(null);refresh();notify(kind==='content'?'全部内容已加入识别队列':'目录识别已加入队列');}}/>}
    {modal?.type==='toc'&&<TocModal book={modal.book} chapters={modal.chapters} close={()=>setModal(null)} notify={notify} done={()=>{setModal(null);setChapterId('');setRevision(r=>r+1);refresh();notify('目录已保存');}}/>}
    {modal?.type==='code'&&<Modal title="教案 LaTeX 源码" subtitle="这里的源码随内容选择自动更新；最终文件采用完整 ctexart 文档。" close={()=>setModal(null)} wide><div className="code-toolbar"><span>{chosen.length} 条内容 · {saveState}</span><Button icon={Code2} onClick={()=>navigator.clipboard.writeText(tex).then(()=>notify('源码已复制')).catch(()=>notify('无法复制，请手动选择源码',true))}>复制源码</Button></div><textarea className="code-area full" aria-label="教案源码" value={tex} readOnly/></Modal>}
    {modal?.type==='preview'&&<Modal title="教案精确预览" subtitle="使用本机 XeLaTeX 编译，与最终 PDF 排版一致。" close={()=>setModal(null)} wide><div className="pdf-images">{modal.result.pages.map((p,n)=><img key={p} src={p} alt={'教案第 '+(n+1)+' 页'}/>)}</div></Modal>}
    {modal?.type==='export'&&<Modal title="教案已生成" subtitle={modal.title} close={()=>setModal(null)}><div className="export-success"><CheckCircle2 size={46}/><p>完整 LaTeX 源码已保存在本地。</p>{modal.result.unreviewed>0&&<div className="notice">包含 {modal.result.unreviewed} 条待校对内容，请在使用前核对。</div>}{modal.result.warning&&<div className="notice error-notice">源码已保存，PDF 尚未生成：{modal.result.warning}</div>}<div className="export-links"><a className="button primary" href={modal.result.tex+'?download=1'}><Download size={17}/>下载 LaTeX</a>{modal.result.pdf&&<><a className="button" href={modal.result.pdf+"?download=1"}><Download size={17}/>下载 PDF</a><a className="button" href={modal.result.pdf} target="_blank" rel="noreferrer"><Eye size={17}/>打开 PDF</a></>}</div><p className="path-text">{modal.result.folder}</p></div></Modal>}
  </div>;
}

function EditorModal({ item, canUseSource, close, notify, onSave }) {
  const [value,setValue]=useState({...item}),[tab,setTab]=useState('read'),[preview,setPreview]=useState(null),[busy,setBusy]=useState(false);
  const [aiOpen,setAiOpen]=useState(false),[undoAi,setUndoAi]=useState(null);
  useEffect(()=>{let active=true;const refreshReview=()=>api('item-review?id='+encodeURIComponent(item.id)).then(review=>{if(active)setValue(previous=>({...previous,model_review:review}));}).catch(()=>{});refreshReview();const timer=setInterval(refreshReview,6000);return()=>{active=false;clearInterval(timer);};},[item.id]);
  function edit(fields){setValue(previous=>({...previous,...fields}));if('latex' in fields||'tikz' in fields||'figure_required' in fields){setPreview(null);if(tab==='pdf')setTab('read');}}
  function applyAi(proposal,base){
    if(!sameCode(value,base)){notify('代码已变化，请让 AI 基于当前代码重新修改',true);return;}
    const after={...proposal,review:'待校对'};
    setUndoAi({before:{...editorCode(value),review:value.review},after});
    edit(after);setTab(proposal.tikz!==value.tikz?'tikz':'latex');
    notify('AI 建议已应用，请精确预览后保存；也可撤销本次应用');
  }
  async function save(){setBusy(true);try{const result=await api('item',value);setValue(result.item);await onSave(result.item);notify('内容已保存，已选教案同步更新');}catch(e){notify(e.message,true);}finally{setBusy(false);}}
  async function compile(){setBusy(true);try{const result=await api('preview',{item_id:item.id,latex:value.latex,tikz:value.tikz});setPreview(result);setTab('pdf');}catch(e){notify(e.message,true);}finally{setBusy(false);}}
  return <Modal title="内容校对" subtitle="修改正文与 TikZ 后可精确预览；也可让 AI 协助画图与校对。" close={close} wide>
    <div className="editor-toolbar"><input aria-label="内容标题" value={value.title} disabled={busy} onChange={e=>edit({title:e.target.value})}/>{item.kind==='exercise'&&<select aria-label="编辑难度" value={value.difficulty} disabled={busy} onChange={e=>edit({difficulty:e.target.value})}><option>简单</option><option>中档</option><option>难</option></select>}<select aria-label="校对状态" value={value.review} disabled={busy} onChange={e=>edit({review:e.target.value})}><option>待校对</option><option>已校对</option><option>待重绘</option><option>已有源码</option></select><Button icon={Sparkles} variant={aiOpen?'primary':''} aria-expanded={aiOpen} aria-controls="editor-ai-panel" onClick={()=>setAiOpen(!aiOpen)}>AI辅助</Button></div>
    <ModelReviewStatus review={value.model_review} changed={!sameCode(value,item)||value.title!==item.title} detail/>
    <div className={'editor-workspace '+(aiOpen?'with-ai':'')}>
      <div className="editor-main">
        <div className="editor-tabs tabs">{[['read','内容'],['latex','LaTeX 正文'],['tikz','TikZ 插图'],...(canUseSource?[['source','原书对照']]:[]),...(preview?[['pdf','精确预览']]:[])].map(([key,label])=><button key={key} className={tab===key?'active':''} onClick={()=>setTab(key)}>{label}</button>)}</div>
        <div className="editor-content">
          {tab==='read'&&<><MathContent text={value.latex}/>{value.notes&&<p className="notice">{value.notes}</p>}{value.tikz&&<p className="diagram-note"><Layers size={15}/>插图已存为 TikZ，点击“精确预览”查看。</p>}</>}
          {tab==='latex'&&<textarea className="code-area" aria-label="编辑 LaTeX 正文" value={value.latex} disabled={busy} onChange={e=>edit({latex:e.target.value})}/>}
          {tab==='tikz'&&<><label className="checkbox-label"><input type="checkbox" checked={!!value.figure_required} disabled={busy} onChange={e=>edit({figure_required:e.target.checked?1:0})}/>原内容包含必须保留的插图</label><textarea className="code-area" aria-label="编辑 TikZ 插图" disabled={busy} placeholder={'\\begin{tikzpicture}\n  % 在这里编辑图形\n\\end{tikzpicture}'} value={value.tikz} onChange={e=>edit({tikz:e.target.value})}/></>}
          {tab==='source'&&<img className="source-compare" src={`/api/page/${item.book_id}/${item.source_page}`} alt="原书对照页"/>}
          {tab==='pdf'&&preview?.pages.map(p=><img key={p} className="source-compare" src={p} alt="内容精确预览"/>)}
        </div>
      </div>
      <AiAssistant value={value} canUseSource={canUseSource} open={aiOpen} close={()=>setAiOpen(false)} api={api} onApply={applyAi} editorBusy={busy}/>
    </div>
    <footer className="modal-footer editor-footer">{undoAi&&<Button disabled={busy||!sameCode(value,undoAi.after)||value.review!==undoAi.after.review} onClick={()=>{edit(undoAi.before);setUndoAi(null);notify('已撤销 AI 应用；保存后才会写入书库');}}>撤销 AI 应用</Button>}<Button icon={Eye} onClick={compile} disabled={busy}>{busy?'正在处理…':'精确预览'}</Button><Button variant="primary" icon={Check} onClick={save} disabled={busy}>保存校对</Button></footer>
  </Modal>;
}

function TocRecognitionModal({book,close,done,notify,optional}){
  const hint=book.toc_hint||[1,Math.min(12,book.pages),null];
  const [start,setStart]=useState(hint[0]),[end,setEnd]=useState(hint[1]),[first,setFirst]=useState(hint[2]===null?'':hint[2]+1);
  const [busy,setBusy]=useState(false);
  async function run(kind='toc'){if(busy)return;setBusy(true);try{await api('recognize',kind==='content'?{book_id:book.id,kind,start:1,end:book.pages}:{book_id:book.id,kind,start:Number(start),end:Number(end),body_first_page:first?Number(first):null});done(kind);}catch(e){notify(e.message,true);}finally{setBusy(false);}}
  return <Modal title="识别书籍目录" subtitle={book.title} close={busy?()=>{}:close}><div className="form-body"><p className="notice">没有目录的教案可直接导入全部内容，无需填写页码偏移。{optional && '未找到目录时自动转入全文内容任务。'}有目录可填写所在页；答案册页码、分卷编号或不明偏移会继续按正文标题定位，定位不全时保留原分类并继续导入内容。</p><div className="form-columns"><label>目录起始 PDF 页<input type="number" min="1" max={book.pages} value={start} onChange={e=>setStart(e.target.value)}/></label><label>目录结束 PDF 页<input type="number" min="1" max={book.pages} value={end} onChange={e=>setEnd(e.target.value)}/></label></div><label>正文第 1 页对应的 PDF 页（可选）<input type="number" min="1" max={book.pages} value={first} placeholder="无统一页码或不确定时留空" onChange={e=>setFirst(e.target.value)}/></label>{book.toc_notes&&<p className="notice">上次识别说明：{book.toc_notes}</p>}</div><footer className="modal-footer"><Button onClick={close} disabled={busy}>取消</Button><Button icon={FileText} disabled={busy} onClick={()=>run('content')}>无目录，直接导入内容</Button><Button variant="primary" icon={Sparkles} disabled={busy} onClick={()=>run('toc')}>开始识别目录</Button></footer></Modal>;
}

function TocModal({book,chapters,close,done,notify}){
  const [text,setText]=useState(chapters.map(c=>`${c.level} | ${c.title} | ${c.start_page} | ${c.end_page}`).join('\n'));
  async function save(){try{const data=text.split('\n').filter(x=>x.trim()).map(line=>{const [level,title,start,end]=line.split('|').map(x=>x.trim());return {level:Number(level),title,start_page:Number(start),end_page:Number(end)};});await api('chapters',{book_id:book.id,chapters:data});done();}catch(e){notify(e.message,true);}}
  return <Modal title="校正书籍目录" subtitle="每行一项：层级 | 章节名称 | PDF 起始页 | PDF 结束页。页码从 1 开始。" close={close} wide><div className="form-body"><p className="notice">请使用 PDF 的实际页码，不是书页上印刷的页码。共 {book.pages} 页。</p><textarea className="code-area" aria-label="目录内容" value={text} onChange={e=>setText(e.target.value)}/></div><footer className="modal-footer"><Button onClick={close}>取消</Button><Button variant="primary" onClick={save}>保存目录</Button></footer></Modal>;
}
function ManualModal({book,chapter,close,done,notify}){
  const [value,setValue]=useState({book_id:book.id,chapter_id:chapter.id,kind:book.kind==='mixed'?'knowledge':book.kind,title:'',latex:'',tikz:'',source_page:chapter.start_page});
  async function save(){try{await api('item/create',value);done();}catch(e){notify(e.message,true);}}
  return <Modal title="手动补充内容" subtitle={chapter.title} close={close} wide><div className="form-body"><div className="form-columns"><label>名称<input value={value.title} onChange={e=>setValue({...value,title:e.target.value})}/></label><label>类型<select value={value.kind} onChange={e=>setValue({...value,kind:e.target.value})}><option value="knowledge">知识点</option><option value="exercise">习题</option></select></label></div><label>正文 LaTeX<textarea className="code-area" value={value.latex} onChange={e=>setValue({...value,latex:e.target.value})}/></label><label>TikZ 插图（如有）<textarea className="code-area short" value={value.tikz} onChange={e=>setValue({...value,tikz:e.target.value})}/></label></div><footer className="modal-footer"><Button variant="primary" onClick={save}>添加内容</Button></footer></Modal>;
}

createRoot(document.getElementById('root')).render(<App/>);
