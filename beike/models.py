"""Multimodal API settings and transport. Credentials never leave the server UI boundary."""
import base64
import ctypes
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import subprocess
import sys
from contextlib import nullcontext
from .store import get_setting, set_setting, uid
from .runtime_control import run_process

SETTING = 'model-connection'
DEFAULT = {'provider': 'codex', 'protocol': 'responses', 'base_url': 'https://api.openai.com/v1',
           'model': 'gpt-6-astra', 'output_format': 'json_schema', 'max_tokens': 16384, 'timeout': 600}
_lock = threading.Lock()


def settings():
    return dict(DEFAULT, **get_setting(SETTING, {}))


def public_settings():
    config = settings()
    return dict({key: config[key] for key in DEFAULT}, has_key=bool(config.get('encrypted_key')))


def _crypt(data, decrypt=False):
    if os.name != 'nt':
        raise ValueError('当前密钥安全存储需要 Windows 用户加密支持')
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    function = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError('无法使用当前 Windows 用户加解密 API Key，请重新填写密钥')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel32.LocalFree(target.data)


def _base_url(value):
    if not isinstance(value, str) or len(value) > 500 or any(c.isspace() for c in value):
        raise ValueError('请填写有效的 API Base URL')
    value = value.rstrip('/')
    parsed = urlsplit(value)
    try:
        parsed.port
    except ValueError:
        raise ValueError('API 地址端口无效') from None
    local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or '\\' in value or (parsed.scheme != 'https' and not (parsed.scheme == 'http' and local))):
        raise ValueError('API 地址必须使用 HTTPS；仅本机服务可用 HTTP，地址中不能包含密钥、账号或查询参数')
    if parsed.path.endswith(('/responses', '/chat/completions')):
        raise ValueError('请填写 Base URL，不要包含 /responses 或 /chat/completions')
    return value


def checked_settings(value, previous=None):
    if not isinstance(value, dict):
        raise ValueError('模型设置格式不正确')
    previous = settings() if previous is None else previous
    config = {key: value.get(key, previous.get(key, default)) for key, default in DEFAULT.items()}
    if config['provider'] not in ('codex', 'api') or config['protocol'] not in ('responses', 'chat'):
        raise ValueError('请选择 Codex 或 API，以及支持的 API 协议')
    config['base_url'] = _base_url(config['base_url'])
    if not isinstance(config['model'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}', config['model']):
        raise ValueError('请填写厂商提供的模型 ID')
    if config['output_format'] not in ('json_schema', 'json_object'):
        raise ValueError('请选择结构化 JSON 或兼容 JSON 模式')
    for key, low, high in [('max_tokens', 1024, 65536), ('timeout', 30, 1200)]:
        if type(config[key]) is not int or not low <= config[key] <= high:
            raise ValueError(f'{key} 必须是 {low} 到 {high} 之间的整数')
    key = value.get('api_key', '')
    if not isinstance(key, str) or len(key) > 4096 or any(c.isspace() for c in key) or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise ValueError('API Key 格式不正确，请勿包含空格或换行')
    if value.get('clear_key') not in (None, False, True):
        raise ValueError('清除密钥选项格式不正确')
    if key and value.get('clear_key'):
        raise ValueError('填写新密钥与清除密钥不能同时使用')
    if key:
        config['encrypted_key'] = base64.b64encode(_crypt(key.encode())).decode('ascii')
    elif not value.get('clear_key') and config['base_url'] == previous.get('base_url'):
        config['encrypted_key'] = previous.get('encrypted_key', '')
    if config['provider'] == 'api' and not config.get('encrypted_key'):
        raise ValueError('请填写此 API 地址的 API Key；更换地址时必须重新填写')
    return config


def save_settings(value):
    with _lock:
        config = checked_settings(value)
        set_setting(SETTING, config)
        return public_settings()


def job_settings(job_id):
    # Jobs created before API support always keep the official Codex route.
    return get_setting('job-model:' + job_id, {'provider': 'codex'})


def provider_label(config):
    return 'Codex / ChatGPT 登录' if config.get('provider') == 'codex' else 'API · ' + config['model']


class _ResultFormatError(ValueError):
    """Only model-content format errors may trigger one corrective request."""


def _declares_newline_variable(text):
    # TikZ commonly uses \n as a loop count. Its name alone is not an escape error.
    return bool(re.search(
        r'\\foreach\s+(?:\\[A-Za-z@]+\s*/\s*)*\\n'
        r'(?:\s*/\s*\\[A-Za-z@]+)*\s*(?:\[[^\]]*\]\s*)?in\b'
        r'|\\(?:pgfmathsetmacro|pgfmathtruncatemacro|def|gdef|edef|xdef|let)\s*\{?\s*\\n(?![A-Za-z@])',
        text))


def validate_result(value, schema):
    def check(current, rule, path):
        kind = rule['type']
        types = {dict: 'object', list: 'array', str: 'string', int: 'integer',
                 bool: 'boolean', float: 'number', type(None): 'null'}
        actual = types.get(type(current), 'unknown')
        if actual != kind:
            raise _ResultFormatError(f'JSON 字段 {path} 类型不符合要求：需要 {kind}，实际为 {actual}')
        if 'enum' in rule and current not in rule['enum']:
            allowed = json.dumps(rule['enum'], ensure_ascii=False)
            raise _ResultFormatError(f'JSON 字段 {path} 取值不符合要求：只允许 {allowed}')
        if kind == 'object':
            fields = rule.get('properties', {})
            for key in rule.get('required', []):
                if key not in current:
                    raise _ResultFormatError(f'JSON 缺少必要字段 {path}.{key}')
            if rule.get('additionalProperties') is False and set(current) - set(fields):
                # Never echo untrusted values or unexpected keys in errors/logs.
                raise _ResultFormatError(f'JSON 对象 {path} 含有额外字段，只能使用 schema 规定的字段')
            for key, child in fields.items():
                if key in current:
                    check(current[key], child, f'{path}.{key}')
        elif kind == 'array':
            for index, item in enumerate(current):
                check(item, rule['items'], f'{path}[{index}]')
        elif kind == 'string' and path.rsplit('.', 1)[-1] in ('latex', 'tikz'):
            if any(ord(char) < 32 and char not in '\n\r\t' for char in current):
                raise _ResultFormatError(f'JSON 字段 {path} 含有控制字符，请正确转义 LaTeX 反斜杠')
            if re.search(r'(?<!\\)\\n(?![A-Za-z])', current) and not _declares_newline_variable(current):
                raise _ResultFormatError(f'JSON 字段 {path} 把换行二次转义成了不存在的 LaTeX 命令，请使用真正的换行或将代码写成一行')

    check(value, schema, '$')


def _schema_example(schema, name=''):
    if 'enum' in schema:
        return schema['enum'][0]
    kind = schema['type']
    if kind == 'object':
        return {key: _schema_example(rule, key) for key, rule in schema['properties'].items()}
    if kind == 'array':
        return [_schema_example(schema['items'])]
    if kind == 'integer':
        return 1
    if kind == 'boolean':
        return False
    return {'notes': '', 'tikz': '', 'source_number': '1',
            'latex': r'计算 $1+1$，填空 \underline{\hspace{3cm}}。'}.get(name, '按本次任务填写')


def _api_instruction(prompt, schema):
    try:
        guide = Path(__file__).with_name('api_recognition.md').read_text(encoding='utf-8')
    except OSError:
        raise ValueError('缺少 API 识别说明 beike/api_recognition.md，请恢复该文件后重试') from None
    return (guide + '\n\n## 本次具体任务\n' + prompt
            + '\n\n## 本次唯一有效的输出结构（JSON Schema）\n'
            + json.dumps(schema, ensure_ascii=False)
            + '\n\n## 仅演示字段类型与 JSON 转义的示例\n'
            + '此示例不是本次识别结果；不得照抄内容、页码、真假值或条目数量。实际内容以本次任务和原页为准。\n'
            + json.dumps(_schema_example(schema), ensure_ascii=False)
            + '\n只返回完整 JSON 对象，不返回 schema 本身、Markdown 围栏或 JSON 外的说明。')


def _response_text(response, protocol):
    try:
        if protocol == 'responses':
            if response.get('status') != 'completed':
                raise ValueError('API 输出未完成；请增加输出上限或重试，当前页未入库')
            parts = [part for message in response['output'] if message.get('type') == 'message' for part in message.get('content', [])]
            if any(part.get('type') == 'refusal' for part in parts):
                raise ValueError('API 未接受本次识别请求，当前页未入库')
            content = ''.join(part['text'] for part in parts if part.get('type') == 'output_text')
        else:
            choice = response['choices'][0]
            if choice.get('finish_reason') != 'stop' or choice['message'].get('refusal'):
                raise ValueError('API 输出被截断或未正常结束；请检查输出上限，当前页未入库')
            content = choice['message']['content']
        if not isinstance(content, str):
            raise TypeError
        return content
    except (KeyError, TypeError, IndexError, AttributeError):
        raise ValueError('API 返回结构不符合所选协议或内容不是文本，当前页未入库') from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Never forward a credential to a redirected host.
        return None


def _send(config, payload, timeout):
    try:
        key = _crypt(base64.b64decode(config['encrypted_key']), decrypt=True).decode()
    except (KeyError, UnicodeError, ValueError):
        raise ValueError('API Key 无法读取，请在模型与识别中重新填写') from None
    suffix = '/responses' if config['protocol'] == 'responses' else '/chat/completions'
    request = Request(config['base_url'] + suffix, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, method='POST')
    try:
        with build_opener(NoRedirect()).open(request, timeout=min(timeout, config['timeout'])) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('API 返回内容过大，请缩小识别范围')
        return json.loads(raw)
    except HTTPError as error:
        error.close()
        messages = {400: '请求参数不受支持，请检查模型 ID、协议及 JSON 输出模式',
                    401: 'API Key 无效或已过期', 403: 'API 访问被拒绝，请检查账号或模型权限',
                    404: '未找到 API 地址或模型，请检查 Base URL 和模型 ID',
                    429: 'API 额度不足或请求受限，请检查厂商控制台后继续任务'}
        message = messages.get(error.code, 'API 服务暂不可用或拒绝跳转，请检查配置后重试')
        raise ValueError(f'{message}（HTTP {error.code}）；已有进度已保留') from None
    except (URLError, TimeoutError, OSError):
        raise ValueError('API 网络连接失败或超时；已有进度已保留，请检查网络后重试') from None
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError('API 未返回有效 JSON，请检查协议和 Base URL') from None


def _send_cancellable(config, payload, timeout, cancel):
    # Isolate the in-flight request so cancellation ends the local connection immediately.
    # Configuration is carried in a private stdin pipe, never command arguments or files.
    request = json.dumps({'config': config, 'payload': payload, 'timeout': timeout}, ensure_ascii=False).encode('utf-8')
    try:
        process = run_process([sys.executable, '-B', '-m', 'beike.api_worker'], input=request,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=Path(__file__).resolve().parents[1], timeout=timeout,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), cancel=cancel)
    except subprocess.TimeoutExpired:
        raise ValueError('API 校对超时，当前结果未入库，请重试') from None
    if process.returncode:
        raise ValueError('API 校对连接已结束，当前结果未入库，请重试')
    try:
        response = json.loads(process.stdout)
    except (ValueError, UnicodeError):
        raise ValueError('API 校对返回格式无效，当前结果未入库') from None
    if not response.get('ok'):
        raise ValueError(response.get('error') or 'API 校对失败，请重试')
    return response['value']


def call_api(prompt, images, schema, folder, *, config, timeout=1200, cancel=None):
    if config.get('provider') != 'api' or not config.get('encrypted_key'):
        raise ValueError('请先配置 API Key')
    encoded = []
    for path in images:
        if isinstance(path, bytes):
            raw, mime = path, 'image/png'
        else:
            raw = path.read_bytes()
            mime = mimetypes.guess_type(str(path))[0]
        if mime not in ('image/png', 'image/jpeg', 'image/webp'):
            raise ValueError('API 识别仅支持 PNG、JPEG、WebP 页面图像')
        encoded.append('data:' + mime + ';base64,' + base64.b64encode(raw).decode('ascii'))
    instruction = _api_instruction(prompt, schema)
    output = {'type': 'json_schema', 'name': 'beike_result', 'strict': True, 'schema': schema}
    if config['output_format'] == 'json_object':
        output = {'type': 'json_object'}
    if config['protocol'] == 'responses':
        payload = {'model': config['model'], 'store': False, 'max_output_tokens': config['max_tokens'],
                   'input': [{'role': 'user', 'content': [{'type': 'input_text', 'text': instruction}] +
                             [{'type': 'input_image', 'image_url': url} for url in encoded]}],
                   'text': {'format': output}}
    else:
        response_format = {'type': 'json_schema', 'json_schema': {k: v for k, v in output.items() if k != 'type'}} if output['type'] == 'json_schema' else output
        payload = {'model': config['model'], 'max_tokens': config['max_tokens'],
                   'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': instruction}] +
                                [{'type': 'image_url', 'image_url': {'url': url}} for url in encoded]}],
                   'response_format': response_format}
    deadline = time.monotonic() + min(timeout, config['timeout'])
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError('API 识别及格式纠正已超时，当前结果未入库，请重试')
        response = _send_cancellable(config, payload, remaining, cancel) if cancel else _send(config, payload, remaining)
        content = _response_text(response, config['protocol'])
        try:
            try:
                result = json.loads(content)
            except json.JSONDecodeError as error:
                raise _ResultFormatError(f'JSON 语法错误（第 {error.lineno} 行，第 {error.colno} 列），请检查引号、逗号及 LaTeX 转义') from None
            validate_result(result, schema)
            break
        except _ResultFormatError as error:
            if attempt:
                raise _ResultFormatError(f'API 结果经一次格式纠正仍未通过：{error}；当前结果未入库，已有进度已保留') from None
            correction = (instruction + '\n\n## 格式纠正（仅此一次）\n'
                          + str(error) + '\n请重新核对原图和本次任务，返回全部字段、全部条目的完整 JSON。'
                          + '检查同类字段，不要只返回有问题的字段。不得为通过校验而清空条目、遗漏题目、改写条件或伪造 complete=true。'
                          + '看不清的内容按任务要求报告不确定性。')
            messages = payload['input'] if config['protocol'] == 'responses' else payload['messages']
            messages[0]['content'][0]['text'] = correction
    with cancel.guard() if cancel else nullcontext():
        if folder is not None:
            folder.mkdir(parents=True, exist_ok=True)
            identity = uid()
            (folder / ('result-' + identity + '.json')).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
            (folder / ('provider-' + identity + '.json')).write_text(json.dumps(
                {key: config[key] for key in ('protocol', 'model', 'base_url')}, ensure_ascii=False), encoding='utf-8')
    return result


def test_connection(value):
    # Test unsaved settings with a synthetic image, never with a user's page.
    import struct
    import zlib
    config = checked_settings(dict(value, provider='api'))
    def chunk(kind, data):
        return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data))
    picture = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', 32, 32, 8, 2, 0, 0, 0)) +
               chunk(b'IDAT', zlib.compress((b'\x00' + b'\xff\x00\x00' * 32) * 32)) + chunk(b'IEND', b''))
    schema = {'type': 'object', 'properties': {'color': {'type': 'string'}}, 'required': ['color'], 'additionalProperties': False}
    result = call_api('Read the attached image. Return its dominant color in lowercase English in the JSON color field.',
                      [picture], schema, None, config=config, timeout=60)
    if result['color'].strip().lower() != 'red':
        raise ValueError('API 已响应，但图像识别测试未通过，请确认模型支持图片输入')
    return {'ok': True, 'message': '图片输入与 JSON 返回测试通过；测试未修改当前识别渠道，也未提交书籍内容'}
