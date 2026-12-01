import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Trash2 } from 'lucide-react';
import './ContentDeletion.css';

export function useContentSelection(scope, api, notify) {
  const [value, setValue] = useState({ scope, items: [] }), [loading, setLoading] = useState(false);
  const currentScope = useRef(scope), pending = useRef(false);
  currentScope.current = scope;
  const selected = value.scope === scope ? value.items : [];
  const ids = useMemo(() => new Set(selected.map(item => item.id)), [selected]);
  useEffect(() => { setValue({ scope, items: [] }); }, [scope]);
  async function selectAll(checked) {
    if (pending.current) return;
    if (!checked) { setValue({ scope, items: [] }); return; }
    pending.current = true; setLoading(true);
    try {
      const data = await api('items?' + scope + '&selection=1');
      if (currentScope.current === scope) setValue({ scope, items: data.items });
    } catch (error) { notify(error.message, true); }
    finally { pending.current = false; setLoading(false); }
  }
  return {
    selected, loading, has: id => ids.has(id), selectAll,
    clear: () => setValue({ scope, items: [] }),
    toggle: item => setValue(previous => {
      const entries = previous.scope === scope ? previous.items : [];
      return { scope, items: entries.some(entry => entry.id === item.id) ? entries.filter(entry => entry.id !== item.id) : [...entries, item] };
    }),
  };
}

export function ContentSelectionBar({ total, selection, disabled, available, Button, onDelete }) {
  const all = useRef(null), count = selection.selected.length;
  useEffect(() => { if (all.current) all.current.indeterminate = count > 0 && count !== total; }, [count, total]);
  return <div className="content-selection-bar">
    <label><input ref={all} type="checkbox" aria-label="全选当前筛选结果" checked={total > 0 && count === total} disabled={disabled || selection.loading || !total} onChange={event => selection.selectAll(event.target.checked)}/>全选当前筛选结果</label>
    <span aria-live="polite">{selection.loading ? '正在选择…' : `已勾选 ${count} 条`}</span>
    <Button icon={Trash2} disabled={disabled || selection.loading || !count} onClick={() => onDelete(selection.selected)}>删除所选内容{count ? `（${count}）` : ''}</Button>
    <small>{available ? '勾选用于删除；全选包含尚未加载的筛选结果。切换书籍、章节或筛选条件会清空勾选。' : '下次启动后台服务后，可勾选并批量删除内容。'}</small>
  </div>;
}

export function ContentDeleteDialog({ items, api, beforeDelete, onDeleted, notify, Modal, Button, close }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const pending = useRef(false);
  async function remove() {
    if (pending.current) return;
    pending.current = true; setBusy(true); setError('');
    let result;
    try {
      await beforeDelete();
      result = await api('items/delete', { ids: items.map(item => item.id), confirmed: true });
    } catch (error) {
      setError(error.message); pending.current = false; setBusy(false); return;
    }
    close();
    try { await onDeleted(result, items); notify(`已删除 ${result.count} 条内容，当前教案已同步更新`); }
    catch (error) { notify('内容已删除，列表刷新失败，请刷新页面查看', true); }
  }
  return <Modal title="批量删除内容" close={() => { if (!pending.current) close(); }}>
    <div className="content-delete-body">
      <p>确认删除以下 {items.length} 条内容？删除不能撤回，当前教案中的对应选题也会移除。</p>
      <ul>{items.map(item => <li key={item.id}><strong>{item.title}</strong><span>{item.kind === 'knowledge' ? '知识点' : '习题'}{item.source_page > 0 ? ` · PDF 第 ${item.source_page} 页` : ' · 教案源文件'}</span></li>)}</ul>
      <p>原书、目录、识别进度和历史导出教案保留。重新运行识别时，已处理页中的已删内容不会自动重新加入。</p>
      {error && <p className="content-delete-error" role="alert">{error}</p>}
    </div>
    <footer className="modal-footer"><Button disabled={busy} onClick={close}>取消</Button><Button icon={Trash2} disabled={busy} onClick={remove}>{busy ? '正在删除…' : '确认删除内容'}</Button></footer>
  </Modal>;
}
