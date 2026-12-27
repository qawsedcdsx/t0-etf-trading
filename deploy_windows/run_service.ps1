# =============================================================================
# 启动股票行情服务（带访问认证）
# 可直接运行，也会被「任务计划程序」的开机自启任务调用。
# 公网访问时浏览器会弹框，输入下面的账号密码。
# =============================================================================

# ===== 可修改：公网访问账号密码（改成你自己的）=====
$AUTH_USERNAME = "admin"
$AUTH_PASSWORD  = "tZi0MYXvlNTHPdti"
# ===================================================

$ErrorActionPreference = "Stop"
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir  = Join-Path $ProjectRoot "backend"
$VenvPython  = Join-Path $ProjectRoot "venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "[错误] 未找到虚拟环境，请先运行 01_setup.ps1" -ForegroundColor Red
    exit 1
}

$env:AUTH_USERNAME = $AUTH_USERNAME
$env:AUTH_PASSWORD = $AUTH_PASSWORD

Write-Host "启动股票行情服务 -> http://0.0.0.0:8000  (访问账号: $AUTH_USERNAME)" -ForegroundColor Cyan
Set-Location $BackendDir
& $VenvPython -m uvicorn main:app --host 0.0.0.0 --port 8000
