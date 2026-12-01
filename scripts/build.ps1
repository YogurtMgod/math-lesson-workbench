$ErrorActionPreference = 'Stop'
$projectPath = Split-Path -Parent $PSScriptRoot
$workPath = if ($env:BEIKE_HOME) { [IO.Path]::GetFullPath($env:BEIKE_HOME) } else { Join-Path $projectPath '工作台数据' }
$nodeCommand = Get-Command node.exe -ErrorAction SilentlyContinue
$nodeExe = if ($nodeCommand) { $nodeCommand.Source } else { Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe' }
$localDeps = Join-Path $projectPath 'frontend\node_modules'
$deps = if ($env:BEIKE_NODE_MODULES) { [IO.Path]::GetFullPath($env:BEIKE_NODE_MODULES) }
    elseif (Test-Path -LiteralPath (Join-Path $localDeps 'vite\bin\vite.js')) { $localDeps }
    else { Join-Path $workPath 'runtime\node_modules' }
$vite = Join-Path $deps 'vite\bin\vite.js'
if (-not (Test-Path -LiteralPath $nodeExe)) { throw '找不到 Node.js，请在当前终端配置 Node.js 后重试。' }
if (-not (Test-Path -LiteralPath $vite)) { throw '缺少前端依赖，请先在 frontend 目录运行 pnpm install。' }
$env:BEIKE_NODE_MODULES = $deps
$env:BEIKE_HOME = $workPath
$env:TEMP = Join-Path $workPath 'temp'
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
& $nodeExe $vite build --config (Join-Path $projectPath 'frontend\vite.config.mjs') --configLoader native
if ($LASTEXITCODE -ne 0) { throw '界面构建失败' }
