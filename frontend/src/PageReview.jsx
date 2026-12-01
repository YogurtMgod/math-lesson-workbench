import React, { useEffect, useRef, useState } from 'react';
import { Sparkles, PencilLine, Plus, Trash2, Save, Send, Eye, Check, ChevronLeft, ChevronRight, Loader2 } from 'lucide-react';
import './PageReview.css';

const blankItem = () => ({ title: '', latex: '', tikz: '', difficulty: '中档', figure_required: false, notes: '' });
const sameItems = (a, b) => {
  const fields = items => items.map(item => [item.kind, item.title, item.latex, item.tikz, item.difficulty, item.figure_required, item.notes]);
  return JSON.stringify(fields(a)) === JSON.stringify(fields(b));
};

export default function PageReview({ book, page, initialTab, api, Modal, Button, MathContent, close, done }) {
  const [draft, setDraft] = useState(null), [info, setInfo] = useState(null);
  const [tab, setTab] = useState(initialTab || 'chat'), [sourcePage, setSourcePage] = useState(page);
  const [message, setMessage] = useState(''), [busy, setBusy] = useState(''), [error, setError] = useState('');
  const [status, setStatus] = useState(''), [preview, setPreview] = useState(null), [confirmed, setConfirmed] = useState(false), [emptyReason, setEmptyReason] = useState('');
  const revision = useRef(0), working = useRef(false), stateRef = useRef(null), savedRef = useRef(''), conversation = useRef(null);
  useEffect(() => {
    let mounted = true;
    api('page-review?' + new URLSearchParams({ book: book.id, page })).then(result => {
      if (!mounted) return;
      const state = { items: result.items, history: result.history, proposal: result.proposal };
      revision.current = result.revision; stateRef.current = state; savedRef.current = JSON.stringify(state);
      setDraft(state); setInfo(result); setStatus(result.revision ? '已恢复本页草稿与对话' : '候选内容尚未入库，请对照原页核对');
    }).catch(failure => { if (mounted) setError(failure.message); });
    return () => { mounted = false; };
  }, [book.id, page]);
  useEffect(() => { if (conversation.current) conversation.current.scrollTop = conversation.current.scrollHeight; }, [draft?.history.length, busy, tab]);
  const update = next => { stateRef.current = next; setDraft(next); setConfirmed(false); setPreview(null); setStatus('草稿有修改，尚未入库'); };
  const payload = state => ({ book_id: book.id, page, revision: revision.current, ...state });
  async function persist(state = stateRef.current) {
    if (savedRef.current === JSON.stringify(state)) return;
    const result = await api('page-review/draft', payload(state));
    revision.current = result.revision; savedRef.current = JSON.stringify(state);
  }
  async function run(name, action) {
    if (working.current) return;
    working.current = true; setBusy(name); setError(''); setStatus('');
    try { await action(); } catch (failure) { setError(failure.message); } finally { working.current = false; setBusy(''); }
  }
  async function leave() {
    if (working.current) return;
    if (!draft) { close(); return; }
    await run('save', async () => { await persist(); close(); });
  }
  async function send(event) {
    event.preventDefault();
    const text = message.trim();
    if (!text || !draft || info?.processed) return;
    await run('chat', async () => {
      await persist();
      const base = stateRef.current;
      const result = await api('page-review/assist', { ...payload(base), message: text });
      const next = { ...base, history: [...base.history, { role: 'user', content: text }, { role: 'assistant', content: result.reply }].slice(-40), proposal: result.proposal };
      update(next); setMessage(''); await persist(next);
      setStatus('对话与候选草稿已保存；应用候选后仍需确认入库');
    });
  }
  function edit(index, key, value) {
    update({ ...draft, items: draft.items.map((item, n) => n === index ? { ...item, [key]: value } : item) });
  }
  const readOnly = info?.processed;
  const locked = !!busy || readOnly;
  return <Modal title="本页沟通与录入" subtitle={`${book.title} · PDF 第 ${page} 页`} close={leave} wide>
    {!draft ? <div className="page-review-loading">{error || '正在加载本页识别草稿…'}</div> : <>
      <div className="page-review-intro">
        {readOnly ? <p>本页已经入库。这里保留此前草稿，请到书库“查看与校对”修改正式内容。</p> : <p>用中文解释看不清的地方，或直接手动填写。草稿与对话可保存，确认整页完整后才会入库。</p>}
        {info.reason && <details open><summary>此前暂缓的原因</summary><p>{info.reason}</p></details>}
        <small>本页 AI 渠道：{info.provider_label} · 默认参考目标页及相邻页</small>
      </div>
      <div className="page-review-workspace">
        <section className="page-review-source" aria-label="原书对照">
          <div className="page-review-source-bar">
            <button className="icon-button" aria-label="对照上一页" disabled={sourcePage <= 1} onClick={() => setSourcePage(sourcePage - 1)}><ChevronLeft size={17}/></button>
            <label>对照页 <input aria-label="对照 PDF 页码" type="number" min="1" max={book.pages} value={sourcePage} onChange={event => setSourcePage(Math.max(1, Math.min(book.pages, Math.trunc(Number(event.target.value)) || 1)))}/></label><span>/ {book.pages}</span>
            <button className="icon-button" aria-label="对照下一页" disabled={sourcePage >= book.pages} onClick={() => setSourcePage(sourcePage + 1)}><ChevronRight size={17}/></button>
            {sourcePage !== page && <button className="text-button" onClick={() => setSourcePage(page)}>回到目标页</button>}
          </div>
          <a href={`/api/page/${book.id}/${sourcePage}`} target="_blank" rel="noreferrer" title="在新窗口放大原页"><img key={sourcePage} src={`/api/page/${book.id}/${sourcePage}`} alt={`原书 PDF 第 ${sourcePage} 页`}/></a>
          <small>点击原图可放大。切换对照页不会改变本次录入的第 {page} 页。</small>
        </section>
        <section className="page-review-editor" aria-label="页面整理">
          <div className="tabs page-review-tabs"><button className={tab === 'chat' ? 'active' : ''} onClick={() => setTab('chat')}><Sparkles size={15}/>与 AI 沟通</button><button className={tab === 'manual' ? 'active' : ''} onClick={() => setTab('manual')}><PencilLine size={15}/>手动录入 <span>{draft.items.length}</span></button>{preview && <button className={tab === 'preview' ? 'active' : ''} onClick={() => setTab('preview')}>精确预览</button>}</div>
          {tab === 'chat' && <div className="page-review-chat">
            <div className="page-review-log" role="log" aria-label="本页 AI 对话记录" ref={conversation}>
              {!draft.history.length && <div className="page-review-help"><strong>可以直接告诉 AI 哪个地方看错了</strong><p>例如：“第 2 题的字母是 D，不是 O”；“阴影在左上、右下两个小三角形”；“先告诉我具体哪一处需要我确认”。</p><button className="text-button" disabled={locked} onClick={() => setMessage('请结合原页和已有草稿，具体说明哪一道题、哪个符号或哪部分图形无法确认，并告诉我可以怎样补充说明。')}>帮我组织第一句话</button></div>}
              {draft.history.map((turn, index) => <div key={index} className={'page-review-message ' + turn.role}><strong>{turn.role === 'user' ? '你' : 'AI'}</strong><p>{turn.content}</p></div>)}
              {busy === 'chat' && <p role="status"><Loader2 size={15} className="spin"/> AI 正在结合原页整理…</p>}
            </div>
            {draft.proposal && <div className="page-review-proposal"><strong>AI 候选草稿 · {draft.proposal.items.length} 条</strong><p>{draft.proposal.complete ? 'AI 认为已整理完整，请对照原页核对。' : '仍有内容待确认，可继续说明或先应用后手动补充。'}</p>
              <details><summary>查看候选内容</summary>{draft.proposal.items.map((item, index) => <article key={index}><strong>{index + 1}. {item.title || '未命名条目'}</strong><MathContent text={item.latex}/>{item.notes && <p>{item.notes}</p>}{item.tikz && <small>含 TikZ 插图，应用后可精确预览</small>}</article>)}</details>
              {!sameItems(draft.items, draft.proposal.base) && <p className="page-review-error">你已手动修改草稿，请让 AI 基于当前草稿继续整理，避免覆盖。</p>}
              <Button icon={Check} variant="primary" disabled={locked || !sameItems(draft.items, draft.proposal.base)} onClick={() => run('apply', async () => { const next = { ...draft, items: draft.proposal.items, proposal: null }; update(next); await persist(next); setTab('manual'); setStatus('已应用到草稿，尚未入库'); })}>应用到本页草稿</Button>
            </div>}
            <form className="page-review-composer" onSubmit={send}><label htmlFor="page-review-message">补充说明或修改要求</label><textarea id="page-review-message" maxLength={6000} value={message} disabled={locked} onChange={event => setMessage(event.target.value)} placeholder="直接输入中文，不需要写程序或 TikZ。"/><div><small>发送原页、相邻页、当前草稿及最近对话；只整理题目或知识点。</small><Button type="submit" icon={Send} variant="primary" disabled={locked || !message.trim()}>发送给 AI</Button></div></form>
          </div>}
          {tab === 'manual' && <div className="page-review-items">
            <p className="page-review-help">一条对应一道完整题目或一个知识点。正文可直接输入文字；公式使用 $…$，也可让 AI 帮你转换。</p>
            {!draft.items.length && <p className="page-review-empty">当前还没有条目。可以新增内容，或先与 AI 沟通。</p>}
            {draft.items.map((item, index) => <article className="page-review-item" key={index}>
              <div className="page-review-item-heading"><strong>第 {index + 1} 条</strong><button className="text-button" disabled={locked} aria-label={`移除草稿第 ${index + 1} 条`} onClick={() => update({ ...draft, items: draft.items.filter((_, n) => n !== index) })}><Trash2 size={14}/>移除草稿条目</button></div>
              {book.kind === 'mixed' && <label>条目类型<select aria-label={`第 ${index + 1} 条类型`} value={item.kind || ''} disabled={locked} onChange={event => edit(index, 'kind', event.target.value)}><option value="" disabled>请选择类型</option><option value="knowledge">知识点</option><option value="exercise">习题</option></select></label>}
              <label>标题<input aria-label={`第 ${index + 1} 条标题`} value={item.title} maxLength={200} disabled={locked} onChange={event => edit(index, 'title', event.target.value)}/></label>
              <label>正文（题干、选项、子问或知识点）<textarea aria-label={`第 ${index + 1} 条正文`} value={item.latex} maxLength={60000} disabled={locked} onChange={event => edit(index, 'latex', event.target.value)}/></label>
              <div className="page-review-reading"><MathContent text={item.latex}/></div>
              <div className="page-review-item-options"><label>难度<select aria-label={`第 ${index + 1} 条难度`} value={item.difficulty} disabled={locked} onChange={event => edit(index, 'difficulty', event.target.value)}><option>简单</option><option>中档</option><option>难</option></select></label><label className="checkbox-label"><input type="checkbox" checked={item.figure_required} disabled={locked} onChange={event => edit(index, 'figure_required', event.target.checked)}/>本条需要插图</label></div>
              <details><summary>TikZ 插图代码（可让 AI 帮你画）</summary><textarea aria-label={`第 ${index + 1} 条插图代码`} value={item.tikz} maxLength={60000} disabled={locked} onChange={event => edit(index, 'tikz', event.target.value)}/></details>
              <label>备注或仍需核对的地方<textarea className="page-review-notes" aria-label={`第 ${index + 1} 条备注`} value={item.notes} maxLength={2000} disabled={locked} onChange={event => edit(index, 'notes', event.target.value)}/></label>
            </article>)}
            <Button icon={Plus} disabled={locked || draft.items.length >= 80} onClick={() => update({ ...draft, items: [...draft.items, { ...blankItem(), ...(book.kind === 'mixed' ? {kind:'exercise'} : {}) }] })}>新增一条内容</Button>
          </div>}
          {tab === 'preview' && preview && <div className="page-review-preview">{preview.pages.map((url, index) => <img key={url} src={url} alt={`本页整理内容预览 ${index + 1}`}/>)}</div>}
        </section>
      </div>
      <footer className="page-review-footer">
        {error && <p role="alert" className="page-review-error">{error}</p>}{status && <p role="status">{status}</p>}
        {!readOnly && <><label className="checkbox-label"><input type="checkbox" checked={confirmed} disabled={!!busy} onChange={event => setConfirmed(event.target.checked)}/>我确认本页需要录入的所有内容已整理完整</label>
          {!draft.items.length && <label className="page-review-empty-reason">本页无需录入内容的原因<input aria-label="本页无内容原因" value={emptyReason} disabled={!!busy} onChange={event => setEmptyReason(event.target.value)} placeholder="例如：纯答案页、空白页或目录页"/></label>}</>}
        <div className="page-review-actions"><Button icon={Save} disabled={!!busy} onClick={() => run('save', async () => { await persist(); setStatus('本页草稿与对话已保存，尚未入库'); })}>保存草稿</Button><Button icon={Eye} disabled={!!busy || !draft.items.length} onClick={() => run('preview', async () => { await persist(); const result = await api('page-review/preview', payload(draft)); setPreview(result); setTab('preview'); })}>精确预览</Button><Button variant="primary" icon={Check} disabled={locked || !confirmed || (!draft.items.length && !emptyReason.trim())} onClick={() => run('commit', async () => { await persist(); const result = await api('page-review/commit', { ...payload(draft), confirmed, empty_reason: emptyReason }); await done(result); close(); })}>确认本页并入库</Button></div>
      </footer>
    </>}
  </Modal>;
}
