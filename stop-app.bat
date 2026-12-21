@echo off
setlocal EnableExtensions
title Stop Jalaram Receipt OCR
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

echo Stopping FastAPI (port 8001) and Next.js (port 3000)...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = '%ROOT%';" ^
  "$ports = 8001,3000;" ^
  "Get-NetTCPConnection -LocalPort $ports -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue };" ^
  "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and ($_.CommandLine -like ('*' + $root + '*')) -and ($_.CommandLine -match 'uvicorn main:app|next dev|npm run dev') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

echo Stopped. You can close this window.
timeout /t 2 /nobreak >nul
