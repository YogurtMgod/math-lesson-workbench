import React, { useRef, useState } from 'react';
import { Code2, Download, Eye, FileText, PencilLine, Trash2 } from 'lucide-react';

export default function LessonHistory({ lessons, available, api, onChanged, Modal, Button }) {
  const [action, setAction] = useState(null);
  return <div className="standard-page">
    <div className="page-heading"><div><h1>教案记录</h1><p>每次生成都独立保存源码、来源记录与编译结果。</p></div></div>
    {!available && <p className="notice" role="status">重命名与删除功能将在下次正常启动程序后可用。</p>}
    <div className="history-list">{lessons.map(lesson => <article className="history-row lesson-record" key={lesson.id}>
      <div className="document-icon"><FileText size={24}/></div>
      <div className="lesson-record-main"><h3>{lesson.title || '数学教案'}</h3><p>{new Date(lesson.created * 1000).toLocaleString('zh-CN')} · {lesson.item_count} 条内容</p></div>
      <div className="record-actions">
        <a className="button" href={`/files/exports/${lesson.id}/lesson.tex?download=1`}><Code2 size={16}/>LaTeX</a>
        {lesson.pdf_path && <><a className="button" href={`/files/exports/${lesson.id}/lesson.pdf`} target="_blank" rel="noreferrer"><Eye size={16}/>PDF</a><a className="button" href={`/files/exports/${lesson.id}/lesson.pdf?download=1`}><Download size={16}/>下载 PDF</a></>}
        <Button icon={PencilLine} disabled={!available} aria-label={'重命名教案：' + (lesson.title || '数学教案')} onClick={() => setAction({ kind: 'rename', lesson })}>重命名</Button>
        <Button icon={Trash2} variant="danger" disabled={!available} aria-label={'删除教案记录：' + (lesson.title || '数学教案')} onClick={() => setAction({ kind: 'delete', lesson })}>删除</Button>
      </div>
    </article>)}{!lessons.length && <div className="empty-state"><FileText size={38}/><h3>你的第一份教案，从选内容开始</h3><p>点击右侧“内容选择完成”，生成的教案会出现在这里。</p></div>}</div>
    {action && <LessonRecordDialog {...action} api={api} Modal={Modal} Button={Button} close={() => setAction(null)} onChanged={onChanged}/>}
  </div>;
}

function LessonRecordDialog({ kind, lesson, api, Modal, Button, close, onChanged }) {
  const renaming = kind === 'rename';
  const [title, setTitle] = useState(lesson.title || ''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const saving = useRef(false);
  async function submit(event) {
    event.preventDefault();
    if (saving.current || (renaming && (!title.trim() || title.trim() === lesson.title))) return;
    saving.current = true; setBusy(true); setError('');
    try {
      const result = await api('lessons/' + kind, renaming ? { id: lesson.id, title } : { id: lesson.id, confirmed: true });
      close(); onChanged(kind, result);
    } catch (failure) { setError(failure.message); }
    finally { saving.current = false; setBusy(false); }
  }
  return <Modal title={renaming ? '重命名教案记录' : '删除教案记录'} subtitle={lesson.title || '数学教案'} close={busy ? () => {} : close}>
    <form onSubmit={submit}><div className="form-body">
      {renaming ? <>
        <label>教案名称<input autoFocus aria-label="新的教案名称" maxLength={200} value={title} disabled={busy} onChange={event => setTitle(event.target.value)}/></label>
        <p className="notice">下载文件将使用新的教案名称；已保存的文件及 PDF、LaTeX 正文保持原样。</p>
      </> : <p className="notice">确认删除“{lesson.title || '数学教案'}”的记录？删除后无法撤回；本地已导出的文件、题库和当前选题仍会保留。</p>}
      {error && <p role="alert" className="notice error-notice">{error}</p>}
    </div><footer className="modal-footer">
      <Button type="button" autoFocus={!renaming} disabled={busy} onClick={close}>取消</Button>
      <Button type="submit" variant={renaming ? 'primary' : 'danger'} disabled={busy || (renaming && (!title.trim() || title.trim() === lesson.title))}>{busy ? '正在处理…' : renaming ? '保存名称' : '确认删除记录'}</Button>
    </footer></form>
  </Modal>;
}
