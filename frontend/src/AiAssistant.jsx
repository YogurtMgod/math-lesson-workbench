import React, { useEffect, useRef, useState } from 'react';
import { Sparkles, Send, X, Loader2, Check } from 'lucide-react';
import './AiAssistant.css';

export function editorCode(value) {
  return { latex: value.latex, tikz: value.tikz, figure_required: !!value.figure_required };
}

export function sameCode(a, b) {
  return a.latex === b.latex && a.tikz === b.tikz && !!a.figure_required === !!b.figure_required;
}

export default function AiAssistant({ value, canUseSource, open, close, api, onApply, editorBusy }) {
  const [messages, setMessages] = useState([]), [input, setInput] = useState('');
  const [pending, setPending] = useState(''), [error, setError] = useState('');
  const [useSource, setUseSource] = useState(canUseSource);
  const log = useRef(null), sending = useRef(false), mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { if (open && log.current) log.current.scrollTop = log.current.scrollHeight; }, [messages, pending, open, error]);

  async function send(event) {
    event.preventDefault();
    const message = input.trim();
    if (!message || sending.current || editorBusy) return;
    const base = editorCode(value);
    sending.current = true;
    setPending(message);
    setError('');
    try {
      const history = messages.slice(-12).map(({ role, content, proposal }) => ({ role, content, ...(proposal ? { proposal } : {}) }));
      const result = await api('item/assist', { item_id: value.id, title: value.title, ...base, message, history, use_source: canUseSource && useSource });
      if (!mounted.current) return;
      setMessages(previous => [...previous, { role: 'user', content: message }, { role: 'assistant', content: result.reply, proposal: result.proposal, base }]);
      setInput('');
    } catch (failure) {
      if (mounted.current) setError(failure.message || '请求失败，请检查本地服务后重试');
    } finally {
      sending.current = false;
      if (mounted.current) setPending('');
    }
  }

  return <aside id="editor-ai-panel" className="ai-assistant" aria-label="AI辅助对话" hidden={!open}>
    <div className="ai-heading"><strong><Sparkles size={17}/>AI辅助</strong><button className="icon-button" aria-label="收起 AI辅助" onClick={close}><X size={17}/></button></div>
    <p className="ai-intro">用中文告诉我怎样改题目或画图。建议应用后可预览，点击“保存校对”才会保存。</p>
    <div className="ai-log" role="log" aria-label="AI 对话记录" aria-live="polite" ref={log}>
      {!messages.length && !pending && <div className="ai-empty"><strong>不必自己写 TikZ</strong><p>例如：根据题干画图；把点 A 的标注往左移；把辅助线改成虚线。</p><small>只处理题目与知识点，暂不录入答案和解析。对话仅在本次校对窗口中保留。</small></div>}
      {messages.map((message, index) => <div key={index} className={'ai-message ' + message.role}>
        <strong>{message.role === 'user' ? '你' : 'AI'}</strong><p>{message.content}</p>
        {message.proposal && <details className="ai-code"><summary>查看建议代码</summary><strong>LaTeX 正文</strong><pre>{message.proposal.latex}</pre><strong>TikZ 插图</strong><pre>{message.proposal.tikz || '（无独立插图）'}</pre></details>}
        {message.proposal && index === messages.length - 1 && !message.applied && <>
          {!sameCode(value, message.base) && <p className="ai-conflict">代码已在发送后变化，请告诉 AI 基于当前代码继续修改。</p>}
          <button className="button primary" disabled={!!pending || editorBusy || !sameCode(value, message.base)} onClick={() => {
            onApply(message.proposal, message.base);
            setMessages(previous => previous.map((entry, n) => n === index ? { ...entry, applied: true } : entry));
          }}><Check size={15}/><span>应用到编辑器</span></button>
        </>}
        {message.applied && <small className="ai-applied">已应用，可继续描述调整需求</small>}
      </div>)}
      {pending && <><div className="ai-message user"><strong>你</strong><p>{pending}</p></div><p className="ai-pending" role="status"><Loader2 size={16} className="spin"/>AI 正在处理，通常需要几十秒…</p></>}
    </div>
    <form className="ai-composer" onSubmit={send}>
      {error && <p className="ai-error" role="alert">{error}</p>}
      {canUseSource && <label className="checkbox-label"><input type="checkbox" checked={useSource} disabled={!!pending} onChange={event => setUseSource(event.target.checked)}/>参考原书本页</label>}
      <label htmlFor="ai-edit-request">你的修改需求</label>
      <textarea id="ai-edit-request" value={input} maxLength={6000} disabled={!!pending} placeholder="例如：按题干重画三角形 ABC，标出直角，让点名不要重叠。" onChange={event => setInput(event.target.value)}/>
      <div className="ai-send-row"><small>发送当前代码{canUseSource && useSource ? '和原书本页' : ''}至“模型与识别”中选定的服务</small><button className="button primary" type="submit" disabled={!input.trim() || !!pending || editorBusy}><Send size={15}/><span>{pending ? '处理中…' : error ? '重试发送' : '发送'}</span></button></div>
    </form>
  </aside>;
}
