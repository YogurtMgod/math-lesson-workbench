import React, { useRef, useState } from 'react';
import { Palette, RotateCcw, GripVertical } from 'lucide-react';
import { BACKGROUNDS, DEFAULT_APPEARANCE, THEMES, WIDTH_LIMITS, FONT_SCALES, CHAPTER_SIZES, clamp } from './appearance.mjs';

export function ResizeHandle({ name, label, value, maximum, rootRef, onCommit }) {
  const drag = useRef(null), [active, setActive] = useState(false), [current, setCurrent] = useState(value);
  const minimum = WIDTH_LIMITS[name][0], sign = name === 'lesson' ? -1 : 1;
  function paint(width) {
    rootRef.current?.style.setProperty('--' + name + '-width', width + 'px');
    setCurrent(width);
  }
  function finish(event, cancelled = false) {
    const saved = drag.current;
    if (!saved || saved.pointerId !== event.pointerId) return;
    drag.current = null; setActive(false);
    rootRef.current?.classList.remove('resizing-panels');
    if (cancelled) paint(value); else onCommit(saved.width);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  }
  return <div role="separator" tabIndex={0} aria-orientation="vertical" aria-label={'调整' + label + '宽度'} aria-controls={'pane-' + name}
    aria-valuemin={minimum} aria-valuemax={maximum} aria-valuenow={active ? current : value}
    className={'resize-handle resize-' + name + (active ? ' dragging' : '')} title="拖动调整宽度，双击恢复默认；也可使用左右方向键"
    onPointerDown={event => {
      if (event.button !== 0) return;
      event.preventDefault(); event.currentTarget.focus(); event.currentTarget.setPointerCapture(event.pointerId);
      drag.current = { pointerId: event.pointerId, start: event.clientX, width: value };
      setCurrent(value); setActive(true); rootRef.current?.classList.add('resizing-panels');
    }}
    onPointerMove={event => {
      if (!drag.current || drag.current.pointerId !== event.pointerId) return;
      drag.current.width = Math.round(clamp(value + (event.clientX - drag.current.start) * sign, minimum, maximum));
      paint(drag.current.width);
    }} onPointerUp={event => finish(event)} onPointerCancel={event => finish(event, true)} onLostPointerCapture={event => finish(event, true)}
    onDoubleClick={() => onCommit(null)} onKeyDown={event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      onCommit(event.key === 'Home' ? minimum : event.key === 'End' ? maximum : clamp(value + (event.key === 'ArrowRight' ? 10 : -10) * sign, minimum, maximum));
    }}><GripVertical size={12}/>{active && <span className="resize-value">{current} px</span>}</div>;
}

export function AppearanceSettings({ value, saveState, onChange }) {
  return <section className="settings-section appearance-settings">
    <div className="appearance-heading"><h3><Palette size={20}/>外观与分区</h3><span role="status">{saveState}</span></div>
    <p>拖动分区之间的细线，给目录、内容或本次教案留出合适空间。修改后自动保存。</p>
    <div className="theme-presets">{THEMES.map(theme => <button key={theme.name} className="theme-preset" aria-label={'选择' + theme.name + '配色'} aria-pressed={value.accent === theme.accent && value.background === theme.background} onClick={() => onChange({ ...value, accent: theme.accent, background: theme.background })}>
      <span className="theme-swatch" style={{ background: theme.background }}><i style={{ background: theme.accent }}/><i style={{ background: theme.accent }}/></span><span>{theme.name}</span>
    </button>)}</div>
    <div className="appearance-controls"><label>自定义主题色<span><input type="color" aria-label="自定义主题色" value={value.accent} onChange={event => onChange({ ...value, accent: event.target.value })}/><code>{value.accent.toUpperCase()}</code></span></label>
      <label>页面底色<select aria-label="页面底色" value={value.background} onChange={event => onChange({ ...value, background: event.target.value })}>{BACKGROUNDS.map(([color, name]) => <option key={color} value={color}>{name}</option>)}</select></label></div>
    <div className="appearance-controls font-controls">
      <label>整体字号<select aria-label="整体字号" value={value.font_scale ?? 100} onChange={event => onChange({ ...value, font_scale: Number(event.target.value) })}>{FONT_SCALES.map(size => <option key={size} value={size}>{size}%{size === 100 ? '（标准）' : ''}</option>)}</select></label>
      <label>目录字号<select aria-label="目录字号" value={value.chapter_font_size ?? 16} onChange={event => onChange({ ...value, chapter_font_size: Number(event.target.value) })}>{CHAPTER_SIZES.map(size => <option key={size} value={size}>{size} px{size === 16 ? '（默认）' : ''}</option>)}</select></label>
      <p className="font-sample">备课，让每一行都清晰</p>
    </div>
    <p className="appearance-note">目录字号单独设置，不随整体字号重复放大。字号设置只影响界面，导出教案沿用原来的字体排版。</p>
    <div className="appearance-actions"><button className="button" onClick={() => onChange({ ...value, font_scale: 100, chapter_font_size: 16 })}><RotateCcw size={15}/>恢复默认字号</button><button className="button" onClick={() => onChange({ ...value, widths: { ...DEFAULT_APPEARANCE.widths } })}><RotateCcw size={15}/>恢复默认分区</button>
      <button className="button" onClick={() => onChange({ ...value, accent: DEFAULT_APPEARANCE.accent, background: DEFAULT_APPEARANCE.background })}><RotateCcw size={15}/>恢复默认配色</button></div>
    <p className="appearance-note">窗口较窄时分区会自动收缩，手机上沿用上下布局。配色只影响工作台界面。</p>
  </section>;
}
