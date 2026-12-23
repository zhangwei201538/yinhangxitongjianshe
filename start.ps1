$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

Write-Host "============================================================"
Write-Host "  AETHER-OPS // 可观测性、运维管控与发布审核中心 (Windows)"
Write-Host "============================================================"
Write-Host "  访问地址:  http://127.0.0.1:8000"
Write-Host "  API 文档:  http://127.0.0.1:8000/docs"
Write-Host "  指标端点:  http://127.0.0.1:8000/metrics (需配置 OPS_METRICS_TOKEN 后携带 Bearer)"
Write-Host "  账号策略:  请通过环境变量 OPS_ADMIN_PASS / OPS_SECRET_KEY 配置；本地演示数据种子请设置 OPS_SEED_DEMO=true"
Write-Host "  平台提示:  Windows 原生运行不支持本地 PTY（local 资产交互终端将返回明确错误）"
Write-Host "============================================================"

$env:OPS_RUN_COLLECTOR = "true"

$PythonExe = Join-Path $ScriptDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

& $PythonExe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
