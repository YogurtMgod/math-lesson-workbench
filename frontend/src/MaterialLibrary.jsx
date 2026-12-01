import React, { useRef, useState } from 'react';
import { Upload, FolderOpen, Plus, Trash2, RotateCcw } from 'lucide-react';
import { sendUpload } from './upload.mjs';

export function UploadModal({ close, done, notify, folders, initialFolder, token, api, Modal, Button, tocFirst = false, maxBytes = 1536 * 1024 * 1024 }) {
  const [files, setFiles] = useState([]), [kind, setKind] = useState(initialFolder === 'classic' ? 'mixed' : 'exercise');
  const [stage, setStage] = useState('高中'), [uploading, setUploading] = useState(false), [errors, setErrors] = useState([]);
  const running = useRef(false);
  const [folderId, setFolderId] = useState(initialFolder || ''), [folderName, setFolderName] = useState('');
  const [options, setOptions] = useState(folders), [creating, setCreating] = useState(false), [showCreate, setShowCreate] = useState(false);
  const busy = uploading || creating;
  const pending = files.filter(entry => entry.status !== 'success');
  const limit = maxBytes / 1024 / 1024 / 1024;
  function choose(values) {
    if (!values || busy || running.current) return;
    const accepted = [], rejected = [];
    for (const file of Array.from(values)) {
      if (!/\.(pdf|docx|doc)$/i.test(file.name)) { rejected.push(file.name + '：仅支持 PDF、DOCX、DOC'); continue; }
      if (!file.size || file.size > maxBytes) { rejected.push(file.name + `：请选择不超过 ${limit} GB 的非空文件`); continue; }
      accepted.push({ file, key: JSON.stringify([file.name, file.size, file.lastModified]), title: file.name.replace(/\.(pdf|docx|doc)$/i, '').slice(0, 200), folderId, stage, status: 'waiting', progress: 0 });
    }
    setFiles(previous => {
      const seen = new Set(previous.map(entry => entry.key));
      return [...previous, ...accepted.filter(entry => { if (seen.has(entry.key)) return false; seen.add(entry.key); return true; })];
    });
    setErrors(rejected);
  }
  const update = (key, values) => setFiles(previous => previous.map(entry => entry.key === key ? { ...entry, ...values } : entry));
  async function createFolder() {
    setCreating(true);
    try {
      const folder = await api('folders', { name: folderName });
      setOptions(previous => [...previous, folder]); setFolderId(folder.id); setFolderName(''); setShowCreate(false);
    } catch (error) { notify(error.message, true); } finally { setCreating(false); }
  }
  function send(entry) {
    return sendUpload('/api/upload?' + new URLSearchParams({ kind, stage: entry.stage, title: entry.title, folder_id: entry.folderId, filename: entry.file.name }),
      entry.file, token, progress => update(entry.key, { progress }));
  }
  async function upload() {
    if (!pending.length || busy || running.current || pending.some(entry => !entry.title.trim())) return;
    running.current = true; setUploading(true);
    const ids = files.filter(entry => entry.id).map(entry => entry.id);
    let failed = 0;
    try {
      for (const entry of pending) {
        try {
          let result = { id: entry.id };
          if (!entry.id) {
            update(entry.key, { status: 'uploading', progress: 0, error: '' });
            result = await send(entry);
            ids.push(result.id);
          }
          update(entry.key, { status: 'queueing', id: result.id, progress: 100, error: '' });
          try {
            // The running service may predate automatic queueing. Do not restart it.
            if (!result.job_id) await api('recognize', { book_id: result.id, kind: tocFirst ? 'import' : 'content', start: 1 });
            update(entry.key, { status: 'success' });
          } catch (error) {
            failed++; update(entry.key, { status: 'queue-failed', error: '资料已上传，识别排队失败：' + error.message });
          }
        } catch (error) {
          failed++; update(entry.key, { status: 'failed', error: error.message });
        }
      }
      await done({ ids, complete: failed === 0 });
      if (failed) notify(`已上传 ${ids.length} 份，${failed} 份未完成；可重试，已上传文件不会重复上传`, true);
    } catch (error) { notify('文件上传结果已保留，刷新书库失败：' + error.message, true); }
    finally { running.current = false; setUploading(false); }
  }
  return <Modal title="导入资料" subtitle="按住 Ctrl 多选文件，或一次拖入多份 PDF / Word。" close={busy ? () => {} : close}>
    <div className="form-body">
      <p className="notice">{tocFirst ? '上传后先查找目录，确认章节页码后自动导入正文并归类。未找到目录或目录无法识别时，自动转为按页导入，并在书库显示原因。' : '当前后台仍按原流程直接导入全文。“先目录、后正文”将在下次正常启动程序后启用，当前识别任务继续运行。'}</p>
      <label>默认文件夹（用于新添加的资料）<select aria-label="默认文件夹" value={folderId} disabled={busy} onChange={event => setFolderId(event.target.value)}>
        <option value="">未分类</option>{options.map(folder => <option value={folder.id} key={folder.id}>{folder.name}</option>)}
      </select></label>
      {showCreate ? <div className="folder-create-inline"><input aria-label="新文件夹名称" placeholder="文件夹名称" maxLength={40} value={folderName} disabled={busy} onChange={event => setFolderName(event.target.value)}/><Button onClick={createFolder} disabled={busy || !folderName.trim()}>创建并选用</Button><Button disabled={busy} onClick={() => setShowCreate(false)}>取消</Button></div> : <button className="text-button" disabled={busy} onClick={() => setShowCreate(true)}><Plus size={15}/>新建文件夹</button>}
      <Button disabled={busy || !files.some(entry => !entry.id)} onClick={() => setFiles(previous => previous.map(entry => entry.id ? entry : { ...entry, folderId }))}>将默认文件夹应用到全部待上传资料</Button>
      <label>默认学段（用于新添加的资料）<select aria-label="默认学段" value={stage} disabled={busy} onChange={event => setStage(event.target.value)}><option>初中</option><option>高中</option></select></label>
      <Button disabled={busy || !files.some(entry => !entry.id)} onClick={() => setFiles(previous => previous.map(entry => entry.id ? entry : { ...entry, stage }))}>将默认学段应用到全部待上传资料</Button>
      <p className="notice">每份资料可在下方单独选择文件夹和学段；修改默认值只影响之后添加的资料。已上传资料的学段保持不变，排队失败时重试仅重新加入识别队列。</p>
      <label className="upload-zone" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); choose(event.dataTransfer.files); }}>
        <Upload size={32}/><strong>{files.length ? `已选择 ${files.length} 份资料，点击或拖放可继续添加` : '点击多选，或将多份 PDF / Word 拖到这里'}</strong>
        <span>PDF、DOCX、DOC · 每份最大 {limit} GB · 逐份导入</span>
        <input type="file" multiple accept=".pdf,.docx,.doc" aria-label="上传资料" disabled={busy} onChange={event => { choose(event.target.files); event.target.value = ''; }}/>
      </label>
      {errors.length > 0 && <p role="alert" className="notice error-notice">{errors.join('\n')}</p>}
      {files.length > 0 && <div className="upload-files" aria-label="待导入资料">{files.map((entry, index) => <div className="upload-file" key={entry.key}>
        <div><strong>{entry.file.name}</strong><span>{(entry.file.size / 1024 / 1024).toFixed(1)} MB</span>{entry.status !== 'success' && <button className="text-button" disabled={busy} onClick={() => setFiles(previous => previous.filter(item => item.key !== entry.key))}>移除</button>}</div>
        <label>资料名称<input aria-label={`资料名称 ${index + 1}`} value={entry.title} maxLength={200} disabled={busy || !!entry.id} onChange={event => update(entry.key, { title: event.target.value })}/></label>
        <label>资料文件夹<select aria-label={`资料文件夹 ${index + 1}`} value={entry.folderId} disabled={busy || !!entry.id} onChange={event => update(entry.key, { folderId: event.target.value })}>
          <option value="">未分类</option>{options.map(folder => <option value={folder.id} key={folder.id}>{folder.name}</option>)}
        </select></label>
        <label>资料学段<select aria-label={`资料学段 ${index + 1}`} value={entry.stage} disabled={busy || !!entry.id} onChange={event => update(entry.key, { stage: event.target.value })}><option>初中</option><option>高中</option></select></label>
        <p role="status" className={['failed', 'queue-failed'].includes(entry.status) ? 'danger-text' : ''}>{entry.status === 'success' ? '已上传并加入识别队列' : ['failed', 'queue-failed'].includes(entry.status) ? entry.error : entry.status === 'queueing' ? '已上传，正在加入识别队列…' : entry.status === 'uploading' ? (entry.progress === 100 ? (/\.pdf$/i.test(entry.file.name) ? '正在检查并保存资料…' : '正在转换 Word 并保存资料…') : `上传中 ${entry.progress}%`) : '等待导入'}</p>
        {entry.status === 'uploading' && <div className="progress-track"><span style={{ width: entry.progress + '%' }}/></div>}
      </div>)}</div>}
      <div className="form-columns">
        <label>提取内容（本批共用）<select aria-label="提取内容" value={kind} disabled={busy} onChange={event => setKind(event.target.value)}>
          <option value="exercise">只导入习题</option><option value="knowledge">只导入知识点</option><option value="mixed">知识点与习题 · 同时导入</option>
        </select></label>
      </div>
      <p className="notice">专项训练可选择“知识点与习题”。仍只录入知识内容与题目，不录入原书答案、解析。Word 会通过本机 Microsoft Word 转成 PDF，保留公式和插图供预览、识别与校对。</p>
    </div>
    <footer className="modal-footer"><Button onClick={close} disabled={busy}>{files.some(entry => entry.id) ? '完成并关闭' : '取消'}</Button><Button variant="primary" icon={Upload} onClick={upload} disabled={!pending.length || pending.some(entry => !entry.title.trim()) || busy}>{uploading ? '正在逐份导入…' : files.some(entry => ['failed', 'queue-failed'].includes(entry.status)) ? `重试未成功的 ${pending.length} 份` : `导入 ${pending.length || ''} 份资料`}</Button></footer>
  </Modal>;
}

export function FolderModal({ close, done, api, Modal, Button }) {
  const [name, setName] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function save(event) {
    event.preventDefault(); if (busy || !name.trim()) return;
    setBusy(true); setError('');
    try { await done(await api('folders', { name })); } catch (failure) { setError(failure.message); } finally { setBusy(false); }
  }
  return <Modal title="新建资料文件夹" subtitle="按年级、专题或用途整理上传的资料。" close={busy ? () => {} : close}>
    <form onSubmit={save}><div className="form-body"><label>文件夹名称<input autoFocus maxLength={40} value={name} disabled={busy} onChange={event => setName(event.target.value)} placeholder="如：九年级 · 二次函数专项"/></label>{error && <p role="alert" className="notice error-notice">{error}</p>}</div><footer className="modal-footer"><Button type="button" onClick={close} disabled={busy}>取消</Button><Button type="submit" icon={FolderOpen} variant="primary" disabled={busy || !name.trim()}>创建文件夹</Button></footer></form>
  </Modal>;
}

export function RenameMaterialModal({ book, available, close, done, api, Modal, Button }) {
  const [title, setTitle] = useState(book.title), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const saving = useRef(false);
  async function save(event) {
    event.preventDefault();
    if (!available || saving.current || !title.trim()) return;
    saving.current = true; setBusy(true); setError('');
    try { await api('material/rename', { book_id: book.id, title }); await done(); }
    catch (failure) { setError(failure.message); }
    finally { saving.current = false; setBusy(false); }
  }
  return <Modal title="修改资料名称" subtitle={book.title} close={busy ? () => {} : close}>
    <form onSubmit={save}><div className="form-body">
      <label>资料名称<input autoFocus aria-label="新的资料名称" maxLength={200} value={title} disabled={busy || !available} onChange={event => setTitle(event.target.value)}/></label>
      <p className="notice">名称会同步显示在书库、识别任务和上传记录中，后台识别可以继续。</p>
      {!available && <p role="status" className="notice">改名功能将在下次正常启动程序后可用。请先让当前导入任务继续完成。</p>}
      {error && <p role="alert" className="notice error-notice">{error}</p>}
    </div><footer className="modal-footer"><Button type="button" onClick={close} disabled={busy}>取消</Button><Button type="submit" variant="primary" disabled={!available || busy || !title.trim() || title.trim() === book.title}>{busy ? '正在保存…' : '保存名称'}</Button></footer></form>
  </Modal>;
}

export function MoveMaterialModal({ book, folders, close, done, api, Modal, Button }) {
  const [folderId, setFolderId] = useState(book.folder_id || ''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function save() {
    setBusy(true); setError('');
    try { await api('material/folder', { book_id: book.id, folder_id: folderId }); await done(); }
    catch (failure) { setError(failure.message); } finally { setBusy(false); }
  }
  return <Modal title="移动到文件夹" subtitle={book.title} close={busy ? () => {} : close}>
    <div className="form-body"><label>目标文件夹<select aria-label="目标文件夹" value={folderId} disabled={busy} onChange={event => setFolderId(event.target.value)}><option value="">未分类</option>{folders.map(folder => <option value={folder.id} key={folder.id}>{folder.name}</option>)}</select></label>{error && <p role="alert" className="notice error-notice">{error}</p>}</div><footer className="modal-footer"><Button onClick={close} disabled={busy}>取消</Button><Button variant="primary" onClick={save} disabled={busy}>保存分类</Button></footer>
  </Modal>;
}

export function ConfirmLibraryAction({ title, description, label, route, value, close, done, api, Modal, Button }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function confirm() {
    setBusy(true); setError('');
    try { await api(route, value); await done(); }
    catch (failure) { setError(failure.message); } finally { setBusy(false); }
  }
  return <Modal title={title} close={busy ? () => {} : close}>
    <div className="form-body"><p className="notice">{description}</p>{error && <p role="alert" className="notice error-notice">{error}</p>}</div>
    <footer className="modal-footer"><Button disabled={busy} onClick={close}>取消</Button><Button variant="danger" icon={Trash2} disabled={busy} onClick={confirm}>{busy ? '正在处理…' : label}</Button></footer>
  </Modal>;
}

export function MaterialRecords({ type, records, available, deletionAvailable, busy, onDelete, onRestore, onOpen, Button }) {
  const trash = type === 'trash';
  const date = value => new Date(value * 1000).toLocaleString('zh-CN');
  return <div className="standard-page">
    <div className="page-heading"><div><h1>{trash ? '回收站' : '上传记录'}</h1><p>{trash ? '恢复资料时保留原文件、已识别内容和进度；原文件夹已删除时恢复到未分类。' : '删除上传记录不能撤回，不影响资料、识别任务和回收站。'}</p></div></div>
    {!available ? <p className="notice">此功能将在下次正常启动服务后启用。当前识别任务继续运行。</p> : <>
      <div className="material-records">{records.map(record => <article className="history-row material-record" key={record.id}>
        <div className="document-icon">{trash ? <Trash2 size={22}/> : <Upload size={22}/>}</div>
        <div className="material-record-main"><h3>{record.title}</h3><p>{trash ? '删除于 ' + date(record.deleted_at) : date(record.created) + ' · ' + ({uploading:'上传 / 转换中',success:'导入成功',failed:'导入失败'}[record.status] || record.status)}</p>
          {!trash && <p>{record.filename}{record.legacy ? ' · 历史导入' : ''}</p>}{record.error && <p>{record.error}</p>}
        </div>
        <div className="record-actions">{trash ? <><Button icon={RotateCcw} disabled={busy || record.purging} onClick={() => onRestore(record)}>恢复资料</Button><Button icon={Trash2} variant="danger" disabled={busy || !deletionAvailable} title={deletionAvailable ? '不能撤回' : '下次正常启动后台后可用'} onClick={() => onDelete(record)}>{record.purging ? '重试彻底删除' : '彻底删除'}</Button></> : <>
          {record.book_id && <Button disabled={!onOpen || busy} onClick={() => onOpen(record)}>查看资料</Button>}
          <Button icon={Trash2} disabled={busy || record.status === 'uploading'} onClick={() => onDelete(record)}>删除记录</Button>
        </>}</div>
      </article>)}</div>
      {!records.length && <div className="empty-state">{trash ? <Trash2 size={36}/> : <Upload size={36}/>}<h3>{trash ? '回收站为空' : '暂无上传记录'}</h3><p>{trash ? '删除的资料会保留在这里，可随时恢复。' : '通过“导入资料”上传后，记录会显示在这里。'}</p></div>}
    </>}
  </div>;
}
