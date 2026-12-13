#Requires -Version 5.1
<#
  DAI Experiment Platform —— 原生 Windows 开发一键启动脚本
  与 scripts/dev-up.sh 的流程对齐，但不依赖 bash / setsid / /proc。
  用法见：.\start.ps1 help
#>
# native 命令的 stderr 在 PowerShell 5.1 下可能被当成终止错误；
# 统一用 $LASTEXITCODE 显式判断，避免 docker/python 的普通警告中断启动。
$ErrorActionPreference = 'Continue'

# ── 基础路径与配置 ─────────────────────────────────────────────
$ProjectDir = $PSScriptRoot
$RunDir = if ($env:DAI_DEV_RUN_DIR) { $env:DAI_DEV_RUN_DIR } else { Join-Path $env:TEMP 'dai-dev' }
$Py = if ($env:DAI_PYTHON) { $env:DAI_PYTHON } else { Join-Path $ProjectDir 'backend\.venv\Scripts\python.exe' }
$ApiPort = if ($env:DAI_DEV_API_PORT) { $env:DAI_DEV_API_PORT } else { '8000' }
$FrontendPort = 5173

if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir -Force | Out-Null }
Set-Location $ProjectDir

# 固定开发模式，所有子进程继承（与 scripts/dev-up.sh 一致）
$env:DAI_ENVIRONMENT = 'development'
$env:DAI_MIGRATION_MODE = 'disposable'
if (-not $env:DAI_API_DOCS_ENABLED) { $env:DAI_API_DOCS_ENABLED = 'true' }

function Write-Step { param([string]$m) Write-Host "[dev-up] $m" -ForegroundColor Cyan }
function Write-Warn2 { param([string]$m) Write-Host "[dev-up] $m" -ForegroundColor Yellow }
function Fail { param([string]$m) Write-Host "[dev-up] $m" -ForegroundColor Red; exit 1 }

function Show-Usage {
@'
用法：
  .\start.ps1                  启动全部服务并打开浏览器
  .\start.ps1 --no-browser     启动但不打开浏览器
  .\start.ps1 stop             停止全部服务（保留数据库数据卷）
  .\start.ps1 restart          重启全部服务
  .\start.ps1 status           查看进程、端口和容器状态
  .\start.ps1 logs [服务名]    跟踪日志；服务名可为 api/frontend/judge/envbuilder/accounts/kernel/practice/lab/ai/all
  .\start.ps1 help             显示帮助

可选环境变量：
  DAI_DEV_API_PORT   API 端口，默认 8000
  DAI_DEV_RUN_DIR    PID 与日志目录，默认 %TEMP%\dai-dev
  DAI_PYTHON         后端 Python 路径，默认 backend\.venv\Scripts\python.exe
'@
}

function Test-Port {
    param([int]$Port, [string]$HostName = '127.0.0.1')
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect($HostName, $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(300, $false)
        if ($ok) { $client.EndConnect($iar) }
        $client.Close()
        return $ok
    } catch { return $false }
}

function Get-PidFromFile {
    param([string]$Name)
    $pidFile = Join-Path $RunDir "$Name.pid"
    if (-not (Test-Path $pidFile)) { return $null }
    $idRaw = (Get-Content $pidFile -Raw).Trim()
    if ($idRaw -notmatch '^\d+$') { return $null }
    $idNum = [int]$idRaw
    if (Get-Process -Id $idNum -ErrorAction SilentlyContinue) { return $idNum }
    return $null
}

function Start-ManagedProcess {
    param(
        [string]$Name,
        [string]$WorkDir,
        [string]$Role,
        [string]$ExtraSetup,
        [string]$Exe,
        [string]$Arguments
    )
    $pidFile = Join-Path $RunDir "$Name.pid"
    $logFile = Join-Path $RunDir "$Name.log"
    $errFile = Join-Path $RunDir "$Name.err.log"

    $existing = Get-PidFromFile -Name $Name
    if ($existing) { Write-Step "[跳过] $Name 已在运行 (PID $existing)"; return }

    Remove-Item $pidFile -ErrorAction SilentlyContinue
    $setup = ''
    if ($Role) { $setup = '$env:DAI_WORKER_ROLE=' + "'$Role'" + '; ' }
    if ($ExtraSetup) { $setup += $ExtraSetup }
    $setup += '$env:PYTHONUNBUFFERED=1; '
    $inner = $setup + "& '$Exe' $Arguments"
    $psArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $inner)

    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $psArgs -WorkingDirectory $WorkDir -PassThru -WindowStyle Hidden -RedirectStandardOutput $logFile -RedirectStandardError $errFile
    Set-Content -Path $pidFile -Value $proc.Id
    Start-Sleep -Milliseconds 900
    if ($proc.HasExited) {
        Write-Host "[错误] $Name 启动后立即退出。日志：" -ForegroundColor Red
        if (Test-Path $logFile) { Get-Content $logFile -Tail 40 }
        if (Test-Path $errFile) { Get-Content $errFile -Tail 40 }
        Fail "$Name 启动失败"
    }
    Write-Step "[启动] $Name (PID $($proc.Id))"
}

function Stop-ManagedProcess {
    param([string]$Name)
    $pidFile = Join-Path $RunDir "$Name.pid"
    if (-not (Test-Path $pidFile)) { return }
    $idRaw = (Get-Content $pidFile -Raw).Trim()
    if ($idRaw -match '^\d+$') {
        & taskkill /PID $idRaw /T /F 2>$null | Out-Null
        Write-Step "[停止] $Name (PID $idRaw)"
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}

function Stop-All {
    foreach ($n in @('api','frontend','judge','envbuilder','accounts','kernel','practice','lab','ai')) {
        Stop-ManagedProcess -Name $n
    }
}

function Wait-Http {
    param([string]$Name, [string]$Url, [int]$Attempts = 60)
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 400) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    Write-Host "[错误] $Name 未就绪：$Url" -ForegroundColor Red
    return $false
}

function Show-Status {
    Write-Host '应用进程：'
    foreach ($name in @('api','frontend','judge','envbuilder','accounts','kernel','practice','lab','ai')) {
        $p = Get-PidFromFile -Name $name
        if ($p) { Write-Host ("  {0,-12} 运行中（PID {1}）" -f $name, $p) }
        else { Write-Host ("  {0,-12} 未运行" -f $name) }
    }
    $portFile = Join-Path $RunDir 'api.port'
    $actualApiPort = if (Test-Path $portFile) { (Get-Content $portFile -Raw).Trim() } else { $ApiPort }
    Write-Host ''
    Write-Host '访问地址：'
    Write-Host "  前端      http://localhost:$FrontendPort"
    Write-Host "  API 文档  http://localhost:$actualApiPort/docs"
    Write-Host "  健康检查  http://localhost:$actualApiPort/api/v1/health/ready"
    try {
        Write-Host ''
        Write-Host '基础设施：'
        & docker compose ps mysql redis
    } catch { Write-Warn2 'Docker 不可用，跳过容器状态' }
}

function Show-Logs {
    param([string]$Name)
    $allowed = @('api','frontend','judge','envbuilder','accounts','kernel','practice','lab','ai')
    if ($Name -ne 'all' -and $Name -notin $allowed) {
        Write-Host "[错误] 未知服务名：$Name" -ForegroundColor Red
        Show-Usage
        exit 2
    }
    if ($Name -eq 'all') { $targets = $allowed } else { $targets = @($Name) }
    $files = foreach ($n in $targets) {
        $f = Join-Path $RunDir "$n.log"
        if (Test-Path $f) { $f }
    }
    if (-not $files) { Fail "尚无可用日志，请先启动。日志目录：$RunDir" }
    Write-Host '按 Ctrl+C 停止查看日志。'
    Get-Content -Path $files[0] -Wait -Tail 80
}

function Start-All {
    param([bool]$NoBrowser)

    # 1. 前置检查
    if (-not (Test-Path (Join-Path $ProjectDir 'backend'))) { Fail '未找到 backend 目录' }
    if (-not (Test-Path (Join-Path $ProjectDir 'frontend'))) { Fail '未找到 frontend 目录' }
    if (-not (Test-Path $Py)) { Fail "未找到 Python：$Py" }
    if (-not (Test-Path (Join-Path $ProjectDir 'backend\.env'))) { Fail '缺少 backend\.env（可从 .env.example 复制）' }
    foreach ($cmd in @('docker','npm')) {
        if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { Fail "缺少命令：$cmd" }
    }
    & docker info 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail 'Docker 不可用，请先启动 Docker Desktop' }
    & $Py -c 'import fastapi, sqlalchemy, jwt' 2>$null
    if ($LASTEXITCODE -ne 0) { Fail "Python 缺少后端依赖，请先安装 backend\requirements-dev.txt" }

    # 2. 基础设施
    Write-Step '启动 MySQL 与 Redis...'
    & docker compose up -d --wait --no-recreate mysql redis
    if ($LASTEXITCODE -ne 0) { Fail 'MySQL/Redis 启动失败' }
    Write-Step 'MySQL/Redis 健康检查通过'

    # 3. 数据库 bootstrap（disposable 两阶段迁移）
    Write-Step '执行数据库 bootstrap...'
    Push-Location (Join-Path $ProjectDir 'backend')
    try {
        & $Py (Join-Path $ProjectDir 'scripts\bootstrap_database.py')
        if ($LASTEXITCODE -ne 0) { Fail '数据库 bootstrap 失败' }
    } finally { Pop-Location }

    # 3.5 开发 basic 环境镜像（把迁移占位记录替换为真实镜像，已存在则跳过）
    Write-Step '确保开发 basic 环境镜像可用...'
    & $Py (Join-Path $ProjectDir 'scripts\ensure_dev_environment.py')
    if ($LASTEXITCODE -ne 0) { Fail '开发 basic 环境初始化失败' }

    # 4. 判题 / 内核镜像（仅缺失时构建）
    foreach ($img in @('dai-judge-python:latest','dai-kernel-python:latest')) {
        & docker image inspect $img 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Step "构建镜像 $img ..."
            if ($img -like 'dai-judge*') { & docker build -t $img backend/docker/judge }
            else { & docker build -t $img backend/docker/kernel }
            if ($LASTEXITCODE -ne 0) { Fail "镜像构建失败：$img" }
        }
    }

    # 5. API 与 Workers
    $existingApi = Get-PidFromFile -Name 'api'
    if ($existingApi) {
        $portFile = Join-Path $RunDir 'api.port'
        if (Test-Path $portFile) {
            $oldPort = (Get-Content $portFile -Raw).Trim()
            if ($oldPort -and $oldPort -ne $ApiPort) { Fail "API 已在端口 $oldPort 运行，请先 .\start.ps1 stop" }
        }
    } elseif (Test-Port ([int]$ApiPort)) {
        Fail "端口 $ApiPort 已被占用"
    }

    $backendDir = Join-Path $ProjectDir 'backend'
    Start-ManagedProcess -Name 'api' -WorkDir $backendDir -Role 'judge' -ExtraSetup '' -Exe $Py -Arguments "-m uvicorn app.main:app --host 0.0.0.0 --port $ApiPort"
    Set-Content -Path (Join-Path $RunDir 'api.port') -Value $ApiPort

    Start-ManagedProcess -Name 'judge' -WorkDir $backendDir -Role 'judge' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.judge_worker'
    Start-ManagedProcess -Name 'envbuilder' -WorkDir $backendDir -Role 'judge' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.environment_builder_worker'
    Start-ManagedProcess -Name 'accounts' -WorkDir $backendDir -Role 'judge' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.account_worker'
    Start-ManagedProcess -Name 'kernel' -WorkDir $backendDir -Role 'kernel' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.kernel_worker'
    Start-ManagedProcess -Name 'practice' -WorkDir $backendDir -Role 'practice' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.practice_worker'

    Push-Location $backendDir
    try {
        $labEnabled = (& $Py -c 'from app.config import get_settings; print(int(get_settings().lab_enabled))').Trim()
        $aiEnabled = (& $Py -c 'from app.config import get_settings; print(int(get_settings().ai_enabled))').Trim()
    } finally { Pop-Location }
    if ($labEnabled -eq '1') { Start-ManagedProcess -Name 'lab' -WorkDir $backendDir -Role 'judge' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.lab_worker' }
    if ($aiEnabled -eq '1') { Start-ManagedProcess -Name 'ai' -WorkDir $backendDir -Role 'ai' -ExtraSetup '' -Exe $Py -Arguments '-m app.worker.judge_worker' }

    Start-Sleep -Seconds 1
    foreach ($n in @('judge','envbuilder','accounts','kernel','practice')) {
        if (-not (Get-PidFromFile -Name $n)) { Fail "$n 已退出，请查看日志：$RunDir\$n.log" }
    }
    if ($labEnabled -eq '1' -and -not (Get-PidFromFile -Name 'lab')) { Fail 'lab 已退出' }
    if ($aiEnabled -eq '1' -and -not (Get-PidFromFile -Name 'ai')) { Fail 'ai 已退出' }

    # 6. 前端
    $frontendDir = Join-Path $ProjectDir 'frontend'
    if (-not (Test-Path (Join-Path $frontendDir 'node_modules'))) {
        Write-Step '安装前端依赖（npm ci）...'
        Push-Location $frontendDir
        try { & npm ci; if ($LASTEXITCODE -ne 0) { Fail 'npm ci 失败' } } finally { Pop-Location }
    }
    if (Get-PidFromFile -Name 'frontend') {
        Write-Step '[跳过] frontend 已在运行'
    } elseif (Test-Port $FrontendPort -HostName 'localhost') {
        Fail "端口 $FrontendPort 被占用，请先 .\start.ps1 stop"
    } else {
        $npmExe = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
        if (-not $npmExe) { $npmExe = 'npm.cmd' }
        $proxySetup = '$env:VITE_API_PROXY_TARGET=' + "'http://localhost:$ApiPort'" + '; '
        Start-ManagedProcess -Name 'frontend' -WorkDir $frontendDir -Role '' -ExtraSetup $proxySetup -Exe $npmExe -Arguments 'run dev'
    }
    Set-Content -Path (Join-Path $RunDir 'frontend.port') -Value $FrontendPort

    # 7. 就绪检查
    Write-Step '等待后端就绪...'
    if (-not (Wait-Http 'api' "http://127.0.0.1:$ApiPort/api/v1/health/ready" 60)) { Fail '后端未就绪' }
    Write-Step '等待前端就绪...'
    # Vite 默认监听 localhost（Windows 上通常会绑定 ::1），不能用 127.0.0.1 探测
    if (-not (Wait-Http 'frontend' "http://localhost:$FrontendPort/" 60)) { Fail '前端未就绪' }

    foreach ($n in @('api','judge','envbuilder','accounts','kernel','practice','frontend')) {
        if (-not (Get-PidFromFile -Name $n)) { Fail "$n 在就绪检查期间退出" }
    }

    Write-Host ''
    Write-Host '✔ 全部启动完成，并已通过存活 / HTTP 检查' -ForegroundColor Green
    Write-Host "  前端页面：  http://localhost:$FrontendPort"
    Write-Host "  Swagger：   http://localhost:$ApiPort/docs"
    Write-Host "  健康检查：  http://localhost:$ApiPort/api/v1/health/ready"
    Write-Host "  日志目录：  $RunDir"
    Write-Host "  关闭命令：  .\start.ps1 stop"
    Write-Host ''

    if (-not $NoBrowser) {
        Start-Process "http://localhost:$FrontendPort"
        Write-Step '已请求默认浏览器打开前端'
    }
}

# ── 命令解析 ───────────────────────────────────────────────────
$Command = 'start'
$LogName = 'all'
$NoBrowser = $false
if ($args.Count -gt 0) {
    switch ($args[0]) {
        '--no-browser' { $NoBrowser = $true }
        '-NoBrowser' { $NoBrowser = $true }
        'start' { }
        'stop' { $Command = 'stop' }
        'restart' { $Command = 'restart' }
        'status' { $Command = 'status' }
        'logs' { $Command = 'logs'; if ($args.Count -gt 1) { $LogName = $args[1] } }
        { $_ -in @('help','-h','--help') } { $Command = 'help' }
        default { Fail "未知命令：$($args[0])" }
    }
}

switch ($Command) {
    'help' { Show-Usage }
    'status' { Show-Status }
    'stop' { Stop-All }
    'logs' { Show-Logs -Name $LogName }
    'restart' { Stop-All; Start-All -NoBrowser $NoBrowser }
    'start' { Start-All -NoBrowser $NoBrowser }
}
