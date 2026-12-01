"""Keep uploaded Word originals and convert a reading copy using local Word."""
from pathlib import Path
import os
import subprocess
import threading
import zipfile
from .config import PROJECT

_conversion = threading.Lock()
FORMATS = {'.pdf', '.docx', '.doc'}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024


def validate_document(path):
    path = Path(path)
    suffix = path.suffix.lower()
    with path.open('rb') as stream:
        header = stream.read(8)
    if suffix == '.pdf' and header.startswith(b'%PDF-'):
        return
    if suffix == '.doc' and header == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        return
    if suffix == '.docx':
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                names = {entry.filename for entry in entries}
                if {'[Content_Types].xml', 'word/document.xml'} <= names and not any(
                        name.lower().endswith('vbaproject.bin') for name in names):
                    if len(entries) > 30000 or sum(entry.file_size for entry in entries) > MAX_UPLOAD_BYTES:
                        raise ValueError('Word 解压后内容过大，请拆分文档后上传')
                    return
        except zipfile.BadZipFile:
            pass
    raise ValueError('文件内容与格式不符，请选择有效的 PDF、DOC 或 DOCX（不支持加密文档）')


def reading_pdf(path):
    path = Path(path).resolve()
    validate_document(path)
    if path.suffix.lower() == '.pdf':
        return path
    if os.name != 'nt':
        raise ValueError('Word 导入需要本机 Microsoft Word，请先另存为 PDF 后导入')
    if not _conversion.acquire(blocking=False):
        raise ValueError('正在转换另一份 Word，请稍后重新导入')
    try:
        output = path.with_suffix('.pdf')
        try:
            result = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
                 str(PROJECT / 'scripts' / 'word-to-pdf.ps1'), '-InputPath', str(path), '-OutputPath', str(output)],
                capture_output=True, timeout=180, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired as error:
            raise ValueError('Word 转换超时，原文件已保留；请在 Word 中另存为 PDF 后导入') from error
        except OSError as error:
            raise ValueError('无法启动 Word 转换，请确认已安装 Microsoft Word，或先另存为 PDF') from error
        if result.returncode or not output.is_file():
            raise ValueError('Word 转换失败，原文件已保留；请确认 Word 可正常打开此文件，或先另存为 PDF')
        return output
    finally:
        _conversion.release()
