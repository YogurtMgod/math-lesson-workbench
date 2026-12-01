import React, { useState } from 'react';
import { Sparkles, ExternalLink, RefreshCw, Plug, Save } from 'lucide-react';
import './ModelSettings.css';

const PRESETS = {
  openai: { name: 'OpenAI', protocol: 'responses', base_url: 'https://api.openai.com/v1', model: 'gpt-6-astra', output_format: 'json_schema' },
  qwen: { name: '通义千问 · 百炼（北京）', protocol: 'chat', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen3-vl-plus', output_format: 'json_object' },
  gemini: { name: 'Google Gemini', protocol: 'chat', base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-3.8-flash', output_format: 'json_schema' },
};

export default function ModelSettings({ value, codex, api, refresh }) {
  const [saved, setSaved] = useState(value);
  const [form, setForm] = useState({ ...value, api_key: '', clear_key: false });
  const [busy, setBusy] = useState(''), [message, setMessage] = useState(''), [error, setError] = useState('');
  const set = (name, next) => { setForm(previous => ({ ...previous, [name]: next })); setMessage(''); setError(''); };
  async function run(name, work) {
    if (busy) return;
    setBusy(name); setError(''); setMessage('');
    try { await work(); } catch (failure) { setError(failure.message); } finally { setBusy(''); }
  }
  async function save(event) {
    event.preventDefault();
    await run('save', async () => {
      const result = await api('model-settings', form);
      setSaved(result); setForm({ ...result, api_key: '', clear_key: false });
      await refresh();
      setMessage('已保存。现有任务继续使用原渠道；新建任务和后续 AI 辅助使用此设置。');
    });
  }
  const hasKey = saved?.has_key && form.base_url === saved.base_url;
  return <section className="settings-section model-settings" aria-label="模型与识别">
    <h3><Sparkles size={20}/>模型与识别</h3>
    <p>保留 Codex / ChatGPT 官方登录，也可使用独立计费的多模态 API。书籍识别与 AI 辅助共用下方选择。</p>
    <div className="model-login-row">
      <span className={'connection-label ' + (codex.logged_in ? 'online' : '')}><span className="status-dot"/>{codex.logged_in ? '已通过 ChatGPT 登录' : codex.message || 'Codex 尚未登录'}</span>
      <button className="button" disabled={!!busy} onClick={() => run('login', async () => setMessage((await api('login', {})).message))}><ExternalLink size={16}/>打开官方登录</button>
      <button className="button" disabled={!!busy} onClick={() => run('refresh', async () => { await api('login-status'); await refresh(); setMessage('登录状态已更新'); })}><RefreshCw size={16}/>刷新状态</button>
    </div>
    <form onSubmit={save}>
      <fieldset disabled={!!busy}>
        <label className="model-field">新任务与 AI 辅助使用
          <select value={form.provider} onChange={event => set('provider', event.target.value)}>
            <option value="codex">Codex / ChatGPT 官方登录</option>
            <option value="api">多模态 API</option>
          </select>
        </label>
        <div className="model-api-heading"><h4><Plug size={17}/>API 连接</h4><span>可以先配置和测试，继续保留 Codex</span></div>
        <label className="model-field">快速填入服务商
          <select defaultValue="" onChange={event => {
            const preset = PRESETS[event.target.value];
            if (preset) { const { name, ...config } = preset; setForm(previous => ({ ...previous, ...config, api_key: '', clear_key: false })); setMessage('已填入示例配置，请确认账号区域、模型权限并填写密钥。'); setError(''); }
            event.target.value = '';
          }}>
            <option value="">选择预设，或直接填写下方内容</option>
            {Object.entries(PRESETS).map(([id, preset]) => <option key={id} value={id}>{preset.name}</option>)}
          </select>
        </label>
        <div className="model-grid">
          <label className="model-field">API 协议<select value={form.protocol} onChange={event => set('protocol', event.target.value)}><option value="responses">OpenAI Responses</option><option value="chat">OpenAI 兼容 Chat Completions</option></select></label>
          <label className="model-field">JSON 输出模式<select value={form.output_format} onChange={event => set('output_format', event.target.value)}><option value="json_schema">严格结构化 JSON（JSON Schema）</option><option value="json_object">兼容 JSON（服务端仍会校验）</option></select></label>
        </div>
        <label className="model-field">API Base URL<input type="url" required value={form.base_url} spellCheck="false" autoComplete="off" onChange={event => { setForm(previous => ({ ...previous, base_url: event.target.value, api_key: '', clear_key: false })); setMessage(''); setError(''); }}/></label>
        <small>填写到 /v1 或厂商指定的基础路径，不包含 /responses 或 /chat/completions。更换地址需重新填写密钥。</small>
        <div className="model-grid">
          <label className="model-field">模型 ID<input required value={form.model} spellCheck="false" autoComplete="off" onChange={event => set('model', event.target.value)}/></label>
          <label className="model-field">API Key<input type="password" value={form.api_key} autoComplete="new-password" spellCheck="false" disabled={form.clear_key} placeholder={hasKey ? '已保存；留空保留当前密钥' : '填写此服务商的 API Key'} onChange={event => set('api_key', event.target.value)}/></label>
        </div>
        {hasKey && <label className="checkbox-label"><input type="checkbox" checked={form.clear_key} onChange={event => { setForm(previous => ({ ...previous, clear_key: event.target.checked, api_key: '' })); setMessage(''); }}/>清除当前配置的密钥（请先选择 Codex）</label>}
        <small>密钥由本机 Windows 用户加密后保存在 F 盘，不回显，也不写入浏览器存储。API 请求仅由本地服务发送。已有任务保留创建时的连接配置。</small>
        <div className="model-grid model-limits">
          <label className="model-field">输出上限（tokens）<input type="number" min="1024" max="65536" required value={form.max_tokens} onChange={event => set('max_tokens', Number(event.target.value))}/></label>
          <label className="model-field">请求超时（秒）<input type="number" min="30" max="1200" required value={form.timeout} onChange={event => set('timeout', Number(event.target.value))}/></label>
        </div>
        <p className="model-queue-note">现有识别任务固定使用原渠道。已开始的 Codex 任务继续通过 Codex 录入；新建的 API 任务按服务商额度计费。</p>
        <div className="model-actions">
          <button className="button" type="button" onClick={() => run('test', async () => setMessage((await api('model-test', form)).message))}><Plug size={16}/>{busy === 'test' ? '正在测试图片输入…' : '测试 API 图片识别'}</button>
          <button className="button primary" type="submit"><Save size={16}/>{busy === 'save' ? '正在保存…' : '保存模型设置'}</button>
        </div>
        <small>连接测试会发送一张测试色块，产生少量 API 用量；不会发送你的书籍，也不会切换现有任务。</small>
      </fieldset>
      {message && <p className="model-message" role="status">{message}</p>}
      {error && <p className="model-error" role="alert">{error}</p>}
    </form>
  </section>;
}
