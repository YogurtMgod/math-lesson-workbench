param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
trap {
    if ($NoBrowser) { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
    $popupShell = New-Object -ComObject WScript.Shell
    $null = $popupShell.Popup(('备课工作台启动失败：' + $_.Exception.Message), 0, '数学备课工作台', 16)
    exit 1
}
$projectPath = Split-Path -Parent $PSScriptRoot
$workPath = if ($env:BEIKE_HOME) { [IO.Path]::GetFullPath($env:BEIKE_HOME) } else { Join-Path $projectPath '工作台数据' }
$buildPath = if ($env:BEIKE_BUILD) { $env:BEIKE_BUILD } else { Join-Path $workPath 'build' }
$port = if ($env:BEIKE_PORT) { [int]$env:BEIKE_PORT } else { 17865 }
$appUrl = "http://127.0.0.1:$port"
$legacyPython = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$pythonExe = if ($env:BEIKE_PYTHON) { $env:BEIKE_PYTHON }
    elseif ($env:CONDA_PREFIX) { Join-Path $env:CONDA_PREFIX 'python.exe' }
    elseif ((Test-Path -LiteralPath (Join-Path $workPath 'runtime\python\pymupdf')) -and (Test-Path -LiteralPath $legacyPython)) { $legacyPython }
    else { (Get-Command python.exe -ErrorAction Stop).Source }
$env:BEIKE_HOME = $workPath
$env:TEMP = Join-Path $workPath 'temp'
$env:TMP = $env:TEMP
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
$codexCandidates = Get-ChildItem -LiteralPath "$env:LOCALAPPDATA\OpenAI\Codex\bin" -Filter 'codex.exe' -File -Recurse -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending
if ($codexCandidates) { $env:PATH = $codexCandidates[0].DirectoryName + ';' + $env:PATH }
try { $state = Invoke-RestMethod -Uri "$appUrl/api/bootstrap" -TimeoutSec 3 } catch { $state = $null }
if ($state) {
    if ($state.data_path -ne (Join-Path $workPath 'data')) { throw '端口已被其他程序使用' }
    if (-not $NoBrowser) { Start-Process $appUrl }
    exit 0
}
if (-not (Test-Path -LiteralPath $pythonExe)) { throw '找不到 Python，请激活 Conda 环境或将 BEIKE_PYTHON 设为解释器的完整路径。' }
if (-not (Test-Path -LiteralPath (Join-Path $buildPath 'index.html'))) { throw '界面尚未构建，请先运行 scripts/build.ps1。' }
$arguments = @('-B','-m','beike.server')
if (-not $NoBrowser) { $arguments += '--open' }
Start-Process -FilePath $pythonExe -ArgumentList $arguments -WorkingDirectory $projectPath -WindowStyle Hidden -RedirectStandardOutput (Join-Path $workPath 'server.log') -RedirectStandardError (Join-Path $workPath 'server-errors.log')
