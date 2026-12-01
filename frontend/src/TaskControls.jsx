import React, { useEffect, useRef, useState } from 'react';
import './TaskControls.css';

export function ModelReviewStatus({ review, changed = false, detail = false }) {
  const state = changed && review?.state !== 'not_reviewed' && review?.state ? 'changed' : review?.state || 'not_reviewed';
  const label = { passed: '模型校对通过', failed: '模型校对未通过', changed: '内容已修改，需重新校对', not_reviewed: '尚未进行模型校对' }[state];
  return <div className={`model-review-status ${state} ${detail ? 'detail' : ''}`} role={detail ? 'status' : undefined}>
    <span>{label}</span>
    {detail && review?.created && <small>最近校对：{new Date(review.created * 1000).toLocaleString('zh-CN')}</small>}
    {detail && review?.notes && <p>{state === 'changed' ? '上次校对记录：' : ''}{review.notes}</p>}
    {detail && <small>模型检查的是编译后的正文与题图；人工校对状态单独保留。</small>}
  </div>;
}

export function JobReviewToggle({ job, available, disabled, onSavingChange, api, refresh, notify }) {
  const [enabled, setEnabled] = useState(!!job.model_review?.enabled), [saving, setSaving] = useState(false);
  const pending = useRef(false);
  useEffect(() => { if (!pending.current) setEnabled(!!job.model_review?.enabled); }, [job.model_review?.enabled]);
  async function change(next) {
    if (pending.current) return;
    const before = enabled;
    let saved = false;
    pending.current = true; setSaving(true); setEnabled(next); onSavingChange(1);
    try {
      await api('job/model-review', { id: job.id, enabled: next });
      saved = true;
      await refresh();
      notify(next ? '已开启本任务模型校对，会增加编译时间和模型用量' : '已关闭模型校对，当前未完成的校对结果已丢弃；此前记录保留');
    } catch (error) { if (!saved) setEnabled(before); notify(saved ? '模型校对开关已更新，列表刷新失败，请刷新页面查看' : error.message, true); }
    finally { pending.current = false; setSaving(false); onSavingChange(-1); }
  }
  return <div className="job-review-control">
    <label><input type="checkbox" role="switch" aria-label={'模型校对：' + job.book_title} checked={enabled} disabled={!available || disabled || saving} onChange={event => change(event.target.checked)}/>模型校对</label>
    <small>{!available ? '下次启动服务后可用' : saving ? '正在更新…' : job.model_review?.error || (job.model_review?.running && enabled ? '正在检查实际效果 · 可随时关闭' : enabled ? '编译后对照原图 · 额外模型用量' : '已关闭')}</small>
  </div>;
}

export function AllJobReviewControls({ jobs, books, available, disabled, onSavingChange, api, refresh, notify, Button }) {
  const [saving, setSaving] = useState(false), pending = useRef(false);
  const contentJobs = jobs.filter(job => job.kind === 'content');
  const liveJobs = contentJobs.filter(job => books.some(book => book.id === job.book_id));
  const enabledCount = contentJobs.filter(job => job.model_review?.enabled).length;
  async function change(enabled) {
    if (pending.current) return;
    pending.current = true; setSaving(true); onSavingChange(1);
    let result;
    try { result = await api('jobs/model-review', { enabled }); }
    catch (error) { notify(error.message, true); }
    if (result) {
      try {
        await refresh();
        notify(enabled ? `已开启 ${result.count} 项内容任务的模型校对，会增加编译时间和模型用量` : `已关闭 ${result.count} 项内容任务的模型校对，未完成的校对已取消`);
      } catch (error) { notify('模型校对开关已更新，列表刷新失败，请刷新页面查看', true); }
    }
    pending.current = false; setSaving(false); onSavingChange(-1);
  }
  return <div className="all-job-review-controls" aria-label="批量模型校对">
    <strong>模型校对</strong><span aria-live="polite">{saving ? '正在更新…' : `已开启 ${enabledCount} / ${contentJobs.length} 项内容任务`}</span>
    <Button disabled={!available || disabled || saving || !liveJobs.some(job => !job.model_review?.enabled || job.model_review?.error)} onClick={() => change(true)}>一键开启校对</Button>
    <Button disabled={!available || disabled || saving || !contentJobs.some(job => job.model_review?.enabled || job.model_review?.running)} onClick={() => change(false)}>一键关闭校对</Button>
    <small>{available ? '作用于现有内容识别任务（含已暂停、已完成）；开启会增加编译时间和模型用量，关闭不暂停识别。' : '下次启动后台服务后，可一键开启或关闭全部模型校对。'}</small>
  </div>;
}

export function ExitDialog({ recognizing, busy, confirm, close, Modal, Button }) {
  return <Modal title="退出程序" close={busy ? () => {} : close}>
    <div className="form-body"><p>{recognizing ? '识别任务正在进行，是否退出程序？退出后识别任务将会终止。' : '确定退出备课工作台？后台服务和它启动的处理进程将全部退出。'}</p>
      <p className="notice">已经保存的内容、校对记录和进度会保留；尚未完成的处理会终止，下次启动后可继续任务。</p></div>
    <footer className="modal-footer"><Button disabled={busy} onClick={close}>取消</Button><Button disabled={busy} variant="primary" onClick={confirm}>{busy ? '正在退出…' : '确认退出'}</Button></footer>
  </Modal>;
}
