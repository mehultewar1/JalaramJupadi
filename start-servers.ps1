param(
    [Parameter(Mandatory = $true)]
    [string]$Root
)

$ErrorActionPreference = "Stop"
$logs = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Test-PortListening([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $wait.AsyncWaitHandle.WaitOne(400, $false) -and $client.Connected
        return [bool]$ok
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-ListenerPids([int]$Port) {
    $pids = @()
    $lines = netstat -ano | Select-String -Pattern ":$Port\s+\S+\s+LISTENING\s+(\d+)"
    foreach ($line in $lines) {
        $procId = [int]$line.Matches[0].Groups[1].Value
        if ($pids -notcontains $procId) { $pids += $procId }
    }
    return $pids
}

function Get-ProcessSafe([int]$ProcessId) {
    Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
}

function Test-OurProcess($proc) {
    $text = "$($proc.CommandLine) $($proc.ExecutablePath)".ToLower().Replace("/", "\")
    $rootNorm = $Root.TrimEnd("\").ToLower()
    return $text.Contains($rootNorm)
}

function Find-NodeDirectory {
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and $cmd.Source -notmatch "WindowsApps") {
        return (Split-Path $cmd.Source -Parent)
    }
    $candidates = @(
        (Join-Path $env:ProgramFiles "nodejs"),
        (Join-Path ${env:ProgramFiles(x86)} "nodejs"),
        (Join-Path $env:LocalAppData "Programs\nodejs")
    )
    foreach ($dir in $candidates) {
        if ($dir -and (Test-Path (Join-Path $dir "node.exe"))) { return $dir }
    }
    throw "Node.js was not found. Install Node.js and run the launcher again."
}

function Test-ProtectedProcess($proc) {
    $text = "$($proc.Name) $($proc.CommandLine) $($proc.ExecutablePath)"
    if ($proc.Name -match '^(explorer|Cursor|Code|dwm|System|Idle|svchost|winlogon)\.exe$') { return $true }
    if ($text -match '\\cursor\\|\\Cursor\\|\\Code\\|WindowsApps') { return $true }
    return $false
}

function Stop-ForeignServers([int[]]$Ports) {
    foreach ($port in $Ports) {
        foreach ($procId in (Get-ListenerPids $port)) {
            $proc = Get-ProcessSafe $procId
            if (-not $proc) { continue }

            $chain = @()
            $current = $proc
            $isOurs = $false
            while ($current) {
                if (Test-OurProcess $current) { $isOurs = $true; break }
                if (Test-ProtectedProcess $current) { break }
                $chain += $current
                if ($current.ParentProcessId -le 4) { break }
                $parent = Get-ProcessSafe $current.ParentProcessId
                if (-not $parent) { break }
                if ($parent.Name -notmatch '^(node|cmd|python|pythonw)\.exe$') { break }
                $current = $parent
            }

            if ($isOurs -or $chain.Count -eq 0) { continue }

            $root = $chain[-1]
            Add-Content -Path (Join-Path $logs "startup.log") -Value "$(Get-Date -Format o) Stopping other app on port $port (PID $($root.ProcessId) $($root.Name))"
            & taskkill.exe /F /T /PID $root.ProcessId 2>&1 | Out-Null
        }
    }

    foreach ($port in $Ports) {
        for ($i = 0; $i -lt 15; $i++) {
            if (-not (Test-PortListening $port)) { break }
            Start-Sleep -Milliseconds 400
        }
    }
}

$python = Join-Path $Root "backend\.venv\Scripts\python.exe"
$backendDir = Join-Path $Root "backend"
$frontendDir = Join-Path $Root "frontend"
$backendLog = Join-Path $logs "backend.log"
$frontendLog = Join-Path $logs "frontend.log"

Stop-ForeignServers -Ports 3000, 8001

if (-not (Test-PortListening 8001)) {
    $backendCmd = "set PATH=$Root\backend\.venv\Scripts;%PATH% && `"$python`" -m uvicorn main:app --host 127.0.0.1 --port 8001 >> `"$backendLog`" 2>&1"
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c", $backendCmd -WorkingDirectory $backendDir -WindowStyle Hidden | Out-Null
}

if (-not (Test-PortListening 3000)) {
    $nodeDir = Find-NodeDirectory
    $frontendCmd = "set `"PATH=$nodeDir;%PATH%`" && npm run dev >> `"$frontendLog`" 2>&1"
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c", $frontendCmd -WorkingDirectory $frontendDir -WindowStyle Hidden | Out-Null
}

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    if (Test-PortListening 3000) {
        $ready = $true
        break
    }
    Start-Sleep -Seconds 1
}

Start-Process "http://localhost:3000" | Out-Null

if (-not $ready) {
    Write-Error "Next.js did not start listening on port 3000. Check $frontendLog"
    exit 1
}

exit 0
