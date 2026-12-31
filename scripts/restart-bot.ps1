# 重启本机 NoneBot 异界机器人，并确保 SnowLuma 已启动。
# 用法: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\restart-bot.ps1
param(
    [string]$SnowLumaRoot = 'D:\bot\SnowLuma-v2.4.2-win-x64'
)

$ErrorActionPreference = 'Stop'
$BotRoot = Split-Path -Parent $PSScriptRoot
$BotExe = Join-Path $BotRoot '.venv\Scripts\python.exe'
$LogDir = Join-Path $BotRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Test-SnowLuma {
    # WebUI 的 /api/status 需要登录，这里只探测 5099 是否在监听
    $conn = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalPort -eq 5099 }
    return [bool]$conn
}

if (-not (Test-SnowLuma)) {
    Write-Host 'SnowLuma 未运行，使用自带 node.exe 启动...'
    $slLog = Join-Path $SnowLumaRoot 'logs\snowluma-runtime.log'
    $slErr = Join-Path $SnowLumaRoot 'logs\snowluma-runtime.err.log'
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $slLog) | Out-Null
    Start-Process -FilePath (Join-Path $SnowLumaRoot 'node.exe') -ArgumentList 'index.mjs' `
        -WorkingDirectory $SnowLumaRoot -WindowStyle Hidden `
        -RedirectStandardOutput $slLog -RedirectStandardError $slErr | Out-Null
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-SnowLuma) { break }
    }
    if (-not (Test-SnowLuma)) {
        throw "SnowLuma 启动失败，请查看 $slErr"
    }
}
Write-Host 'SnowLuma 已就绪: http://127.0.0.1:5099'

$venvDir = Join-Path $BotRoot '.venv'
$old = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $_.CommandLine -like '*bot.py*' -and (
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($venvDir, [System.StringComparison]::OrdinalIgnoreCase)) -or
        ((Get-CimInstance Win32_Process -Filter "ProcessId=$($_.ParentProcessId)" -ErrorAction SilentlyContinue).ExecutablePath -like "$venvDir*")
    )
}
foreach ($p in $old) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 800

$out = Join-Path $LogDir 'bot.out.log'
$err = Join-Path $LogDir 'bot.err.log'
Set-Content -LiteralPath $out -Value $null
Set-Content -LiteralPath $err -Value $null
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
Start-Process -FilePath $BotExe -ArgumentList 'bot.py' -WorkingDirectory $BotRoot -WindowStyle Hidden `
    -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null

$listening = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -eq 8080 }) {
        $listening = $true
        break
    }
}
if (-not $listening) {
    throw "NoneBot 未监听 8080，请查看 $err"
}

$connected = $false
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 500
    if (Select-String -LiteralPath $out -Pattern 'Bot \d+' -Quiet -ErrorAction SilentlyContinue) {
        $connected = $true
        break
    }
}
if ($connected) {
    Write-Host 'NoneBot 已启动，OneBot 账号已连接。'
} else {
    Write-Warning "NoneBot 已启动（8080），但未看到 OneBot 连接日志；请确认 QQ 已登录且 SnowLuma 已加载账号。日志: $out"
}
