# =============================================================================
# 第一次部署：检查 Python -> 创建虚拟环境 -> 安装依赖
# 用法：在本文件夹空白处按住 Shift 右键 ->「在此处打开 PowerShell 窗口」，
#       然后执行：  Set-ExecutionPolicy -Scope Process Bypass; .\01_setup.ps1
# =============================================================================
$ErrorActionPreference = "Stop"
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir

# 1. 检查 Python
$py = $null
foreach ($c in @("python", "py")) {
    if (Get-Command $c -ErrorAction SilentlyContinue) { $py = $c; break }
}
if (-not $py) {
    Write-Host "[错误] 未检测到 Python。请先安装：" -ForegroundColor Red
    Write-Host "  1) 打开 https://www.python.org/downloads/ 下载 Windows 版"
    Write-Host "  2) 安装时务必勾选 [ Add Python to PATH ]"
    Write-Host "  3) 安装完成后关掉本窗口，重新打开 PowerShell 再运行本脚本"
    Read-Host "按回车退出"
    exit 1
}
Write-Host "[OK] 检测到 Python ($py)：" -ForegroundColor Green
& $py --version

# 2. 创建虚拟环境
$VenvDir = Join-Path $ProjectRoot "venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "创建虚拟环境..." -ForegroundColor Cyan
    & $py -m venv $VenvDir
}
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

# 3. 安装依赖
Write-Host "安装 Python 依赖（首次较慢，请耐心等待）..." -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -r (Join-Path $ProjectRoot "requirements.txt")

Write-Host ""
Write-Host "环境准备完成！" -ForegroundColor Green
Write-Host "下一步运行：  .\02_start.ps1   （前台启动，测试用）"
Write-Host "或直接运行：  .\03_autostart.ps1   （设为开机自启）"
Read-Host "按回车退出"
