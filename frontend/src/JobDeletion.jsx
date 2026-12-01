import React, { useEffect, useRef, useState } from 'react';
import { Trash2 } from 'lucide-react';
import './JobDeletion.css';

export function useJobSelection(jobs = []) {
  const [ids, setIds] = useState([]);
  const selected = jobs.filter(job => ids.includes(job.id));
  useEffect(() => {
    setIds(previous => {
      const live = previous.filter(id => jobs.some(job => job.id === id));
      return live.length === previous.length ? previous : live;
    });
  }, [jobs]);
  return {
    selected,
    has: id => ids.includes(id),
    toggle: id => setIds(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id]),
    selectAll: checked => setIds(checked ? jobs.map(job => job.id) : []),
  };
}

export function JobSelectionBar({ jobs, selection, disabled, Button, onDelete }) {
  const all = useRef(null);
  const count = selection.selected.length;
  useEffect(() => { if (all.current) all.current.indeterminate = count > 0 && count < jobs.length; }, [count, jobs.length]);
  return <div className="job-selection-bar">
    <label><input ref={all} type="checkbox" aria-label="全选识别任务" checked={!!jobs.length && count === jobs.length} disabled={disabled || !jobs.length} onChange={event => selection.selectAll(event.target.checked)}/>全选</label>
    <span aria-live="polite">已选 {count} / {jobs.length} 项</span>
    <Button icon={Trash2} disabled={disabled || !count} onClick={() => onDelete(selection.selected)}>删除所选任务{count ? `（${count}）` : ''}</Button>
    <small>删除后停止这些任务的后续产出，已保存到“我的书库”的内容保留。</small>
  </div>;
}

export function JobDeleteDialog({ jobs, api, refresh, notify, Modal, Button, close }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const pending = useRef(false);
  async function remove() {
    if (pending.current) return;
    pending.current = true; setBusy(true); setError('');
    try {
      await api('jobs/delete', { ids: jobs.map(job => job.id) });
    } catch (error) {
      setError(error.message); pending.current = false; setBusy(false); return;
    }
    close();
    try {
      await refresh();
      notify(`已删除 ${jobs.length} 项识别任务，后续产出已停止，已有书库内容保留`);
    } catch (error) {
      notify('任务已删除，列表刷新失败，请刷新页面查看', true);
    }
  }
  return <Modal title={jobs.length > 1 ? '批量删除识别任务' : '删除识别任务'} close={() => { if (!pending.current) close(); }}>
    <div className="job-delete-body">
      <p>确认删除以下 {jobs.length} 项任务？删除不能撤回，正在识别或模型校对的未完成结果将丢弃，等待中的任务不会再运行。</p>
      <ul>{jobs.map(job => <li key={job.id}><strong>{job.book_title}</strong><span>{job.kind === 'toc' ? '目录识别' : '内容识别'} · 第 {job.start_page}–{job.end_page} 页</span></li>)}</ul>
      <p>删除前已保存到“我的书库”的书籍、目录、知识点和习题，以及教案选题、待核对页面均保留。需要继续时，可重新发起识别。</p>
      {error && <p className="job-delete-error" role="alert">{error}</p>}
    </div>
    <footer className="modal-footer"><Button disabled={busy} onClick={close}>取消</Button><Button icon={Trash2} disabled={busy} onClick={remove}>{busy ? '正在停止并删除…' : '确认删除任务'}</Button></footer>
  </Modal>;
}
