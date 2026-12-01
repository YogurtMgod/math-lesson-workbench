"""All mutable application data lives in the user-designated F: work folder."""
from pathlib import Path
import os
import shutil
import sys

PROJECT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get('BEIKE_HOME', str(PROJECT / '工作台数据'))).resolve()
DATA = HOME / 'data'
BUILD = Path(os.environ.get('BEIKE_BUILD', str(HOME / 'build')))
TEMP = HOME / 'temp'
RUNTIME = HOME / 'runtime'
for directory in (DATA, BUILD, TEMP, DATA / 'uploads', DATA / 'exports', DATA / 'previews', DATA / 'jobs'):
    directory.mkdir(parents=True, exist_ok=True)
os.environ['TEMP'] = str(TEMP)
os.environ['TMP'] = str(TEMP)
sys.path.insert(0, str(RUNTIME / 'python'))
DB_PATH = DATA / 'library.sqlite3'
PORT = int(os.environ.get('BEIKE_PORT', '17865'))
XELATEX = shutil.which('xelatex')


def find_codex():
    """App updates replace versioned binaries while an existing server stays alive."""
    candidate = shutil.which('codex') or shutil.which('codex.exe')
    if candidate and Path(candidate).is_file():
        return candidate
    local = os.environ.get('LOCALAPPDATA')
    if not local:
        return None
    root = Path(local) / 'OpenAI' / 'Codex' / 'bin'
    candidates = []
    for path in root.glob('*/codex.exe'):
        try:
            if path.is_file():
                candidates.append((path.stat().st_mtime, str(path)))
        except OSError:
            continue  # A concurrent app update may remove a version during discovery.
    return max(candidates)[1] if candidates else None
