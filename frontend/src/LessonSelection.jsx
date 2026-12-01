import React, { useRef, useState } from 'react';
import { ArrowUp, ArrowDown, GripVertical, Plus, X } from 'lucide-react';

export default function LessonSelection({ items, busy, onMove, onDrop, onEdit, onRemove }) {
  const dragged = useRef(null);
  const [dragging, setDragging] = useState(null), [target, setTarget] = useState(null);
  function resetDrag() { dragged.current = null; setDragging(null); setTarget(null); }
  function dropTarget(event, id) {
    const bounds = event.currentTarget.getBoundingClientRect();
    return { id, after: event.clientY >= bounds.top + bounds.height / 2 };
  }
  function canDrop(id) { return !busy && dragged.current && dragged.current !== id && items.some(item => item.id === dragged.current); }
  return <>
    {!!items.length && <p className="selection-sort-hint" id="selection-sort-hint">拖动左侧把手排序，也可使用上下按钮。<br/>导出时知识点在前，习题在后。</p>}
    <div className="selected-list" aria-label="已选教案内容" onDragLeave={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) setTarget(null);
    }}>
      {items.length ? items.map((item, index) => <div key={item.id} data-item-id={item.id}
        className={'selected-row' + (dragging === item.id ? ' is-dragging' : '') + (target?.id === item.id ? (target.after ? ' drop-after' : ' drop-before') : '')}
        onDragOver={event => {
          if (!canDrop(item.id)) { setTarget(null); return; }
          event.preventDefault(); event.dataTransfer.dropEffect = 'move';
          const next = dropTarget(event, item.id);
          setTarget(previous => previous?.id === next.id && previous.after === next.after ? previous : next);
        }}
        onDrop={event => {
          if (canDrop(item.id)) {
            event.preventDefault();
            onDrop(dragged.current, item.id, dropTarget(event, item.id).after);
          }
          resetDrag();
        }}>
        <button type="button" className="icon-button selection-drag-handle" draggable={!busy && items.length > 1}
          disabled={busy || items.length < 2} aria-label={'拖动排序：' + item.title} aria-describedby="selection-sort-hint"
          title="拖动排序，或聚焦后按上下方向键" onDragStart={event => {
            if (busy || items.length < 2) { event.preventDefault(); return; }
            dragged.current = item.id;
            event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', item.id);
            event.dataTransfer.setDragImage(event.currentTarget.closest('.selected-row'), 16, 16);
            setDragging(item.id);
          }} onDragEnd={resetDrag} onKeyDown={event => {
            if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
              event.preventDefault(); onMove(item.id, event.key === 'ArrowUp' ? -1 : 1);
            }
          }}><GripVertical size={14}/></button>
        <span className={'selected-kind ' + item.kind}>{item.kind === 'knowledge' ? '知' : '题'}</span>
        <div><strong>{item.title}</strong><small>{item.kind === 'exercise' ? item.difficulty + ' · ' : ''}{item.review}</small>
          <div className="reorder-controls">
            <button aria-label={'上移：' + item.title} disabled={busy || index === 0} onClick={() => onMove(item.id, -1)}><ArrowUp size={12}/></button>
            <button aria-label={'下移：' + item.title} disabled={busy || index === items.length - 1} onClick={() => onMove(item.id, 1)}><ArrowDown size={12}/></button>
            <button onClick={() => onEdit(item)}>校对</button>
          </div>
        </div>
        <button className="icon-button" aria-label={'移除：' + item.title} onClick={() => onRemove(item)}><X size={14}/></button>
      </div>) : <div className="empty-selection"><div><Plus size={26}/></div><h3>好课堂，从选内容开始</h3><p>从书库中选择知识点和习题，<br/>这里会自动整理你的教案。</p></div>}
    </div>
  </>;
}
