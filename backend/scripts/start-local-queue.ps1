# Starts the two background programs research needs on this PC: Redis (the queue) and the Celery worker.
# Safe to run again: anything already running is left alone.
#   powershell -ExecutionPolicy Bypass -File backend\scripts\start-local-queue.ps1
# Tavily and DuckDuckGo stay off in the worker. Add -UseEnvSearchSettings to follow backend\.env instead.
param([switch]$UseEnvSearchSettings)
$ErrorActionPreference = 'Stop'
$backend = Split-Path $PSScriptRoot -Parent
$logs = Join-Path $env:LOCALAPPDATA 've-lead-research'
New-Item -ItemType Directory -Force $logs | Out-Null

function Test-Redis {
    $client = New-Object Net.Sockets.TcpClient
    try { return $client.ConnectAsync('127.0.0.1', 6379).Wait(1500) } catch { return $false } finally { $client.Close() }
}

if (Test-Redis) { 'Redis: already running' } else {
    # The winget shortcut for redis-server cannot find its own DLLs, so use the real program.
    $redis = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\*redis*" -Recurse -Filter redis-server.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $redis) { throw 'Redis is not installed. Run: winget install taizod1024.redis-windows-fork' }
    # Local connections only. Nothing is saved to disk, because waiting jobs are kept in the database.
    Start-Process $redis.FullName -ArgumentList '--port 6379 --bind 127.0.0.1 ::1 --save "" --appendonly no' -WorkingDirectory $redis.DirectoryName -WindowStyle Hidden
    $tries = 0
    while (-not (Test-Redis)) { if (++$tries -gt 10) { throw 'Redis did not start.' }; Start-Sleep -Milliseconds 500 }
    'Redis: started'
}

$worker = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(celery|python)\.exe$' -and $_.CommandLine -match 'app\.workers\.celery_app' }
if ($worker) { 'Worker: already running' } else {
    if (-not $UseEnvSearchSettings) { $env:TAVILY_MONTHLY_LIMIT = '0'; $env:ENABLE_DUCKDUCKGO_FALLBACK = 'false' }
    Start-Process (Join-Path $backend '.venv\Scripts\python.exe') -ArgumentList '-m celery -A app.workers.celery_app worker -l info -P threads -c 2' `
        -WorkingDirectory $backend -WindowStyle Hidden -RedirectStandardOutput "$logs\worker.out.log" -RedirectStandardError "$logs\worker.log"
    "Worker: started (log: $logs\worker.log)"
}
