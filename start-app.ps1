# Starts both the FastAPI OCR backend (port 8001) and Next.js TypeScript frontend (port 3000)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

$nodeCandidates = @(
    (Join-Path $env:ProgramFiles "nodejs"),
    (Join-Path ${env:ProgramFiles(x86)} "nodejs"),
    (Join-Path $env:LocalAppData "Programs\nodejs")
)
foreach ($dir in $nodeCandidates) {
    if ($dir -and (Test-Path (Join-Path $dir "node.exe"))) {
        $env:PATH = "$dir;$env:PATH"
        break
    }
}

Write-Host "Starting FastAPI OCR Backend on http://127.0.0.1:8001 ..." -ForegroundColor Cyan
$backendProc = Start-Process -FilePath "$root\backend\.venv\Scripts\python.exe" `
    -ArgumentList "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8001", "--reload" `
    -WorkingDirectory "$root\backend" `
    -PassThru

Write-Host "Starting Next.js Frontend on http://localhost:3000 ..." -ForegroundColor Green
$frontendProc = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "dev" `
    -WorkingDirectory "$root\frontend" `
    -PassThru

Write-Host ""
Write-Host "Both servers are starting:" -ForegroundColor Yellow
Write-Host "  Frontend UI : http://localhost:3000"
Write-Host "  FastAPI Docs: http://127.0.0.1:8001/docs"
Write-Host ""
Write-Host "Press Ctrl+C to stop this script (or close the spawned terminal windows)."

try {
    Wait-Process -Id $backendProc.Id, $frontendProc.Id
} finally {
    if (!$backendProc.HasExited) { Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue }
    if (!$frontendProc.HasExited) { Stop-Process -Id $frontendProc.Id -Force -ErrorAction SilentlyContinue }
}
