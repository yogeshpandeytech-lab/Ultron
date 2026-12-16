param(
    [switch]$SkipDesktop
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $Root "BotBackend"
$ClientDir = Join-Path $Root "ultron-desktop-client"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$UvicornExe = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Missing BotBackend venv at $PythonExe. Create it and run 'pip install -e .[dev]'."
    exit 1
}

function Test-PortListening([int]$Port) {
    return $null -ne (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1)
}

function Get-PortProcessInfo([int]$Port) {
    $pids = @(
        Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    )
    $results = @()
    foreach ($procId in $pids) {
        if (-not $procId -or $procId -eq 0) { continue }
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $procId" -ErrorAction SilentlyContinue
        if (-not $proc) { continue }

        $chain = @($proc)
        $curr = $proc
        for ($depth = 0; $depth -lt 4; $depth++) {
            if (-not $curr.ParentProcessId -or $curr.ParentProcessId -eq 0) { break }
            $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $($curr.ParentProcessId)" -ErrorAction SilentlyContinue
            if (-not $parent) { break }
            if ($parent.Name -match "^(python|python3|pythonw|uvicorn|node|npm|cmd|powershell|pwsh)(\.exe)?$") {
                $chain += $parent
                $curr = $parent
            } else {
                break
            }
        }

        $combinedCmd = (($chain | ForEach-Object { "$($_.ExecutablePath) $($_.CommandLine)" }) -join " | ")
        $results += [PSCustomObject]@{
            ProcessId      = [int]$proc.ProcessId
            Name           = [string]$proc.Name
            ExecutablePath = [string]$proc.ExecutablePath
            CommandLine    = [string]$proc.CommandLine
            CombinedText   = $combinedCmd
            Chain          = $chain
        }
    }
    return $results
}

function Test-BelongsToUltron([string]$Text) {
    if ([string]::IsNullOrWhiteSpace($Text)) { return $false }
    $norm = $Text.Replace("/", "\").ToLowerInvariant()
    $normBackend = $BackendDir.Replace("/", "\").ToLowerInvariant()
    $normRoot = $Root.Replace("/", "\").ToLowerInvariant()
    return ($norm.Contains($normBackend) -or $norm.Contains($normRoot))
}

function Test-IsJarveshOrForeign([string]$Text) {
    if ([string]::IsNullOrWhiteSpace($Text)) { return $false }
    $norm = $Text.Replace("/", "\").ToLowerInvariant()
    if ($norm.Contains("jarvesh")) { return $true }
    return (-not (Test-BelongsToUltron $Text))
}

function Get-HealthLive {
    try {
        return Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/health/live" -TimeoutSec 2 -ErrorAction Stop
    } catch {
        return $null
    }
}

Write-Host "[ULTRON] Checking local services..." -ForegroundColor Cyan

# 1. Local WSL Redis (strictly 127.0.0.1:6379, protected-mode yes)
if (-not (Test-PortListening 6379)) {
    Write-Host "[ULTRON] Starting local Redis on 127.0.0.1:6379..." -ForegroundColor Yellow
    $redisScript = @"
import os
import sys
import subprocess
from urllib.parse import urlparse
from dotenv import dotenv_values

env_path = r'$BackendDir\.env'
env = dotenv_values(env_path) if os.path.exists(env_path) else {}
redis_url = env.get('REDIS_URL') or ''
pw = urlparse(redis_url).password if redis_url else ''
if not pw:
    pw = env.get('REDIS_PASSWORD') or ''

cmd = [
    'wsl',
    'redis-server',
    '--daemonize', 'yes',
    '--bind', '127.0.0.1',
    '--protected-mode', 'yes',
    '--dir', '/tmp',
    '--save', '',
    '--appendonly', 'no',
]
if pw:
    cmd += ['--requirepass', pw]

try:
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
except Exception as exc:
    print(f'WSL redis-server launch error: {exc}', file=sys.stderr)
    sys.exit(1)

if res.returncode != 0:
    err = (res.stderr or res.stdout or '').strip()
    if pw and pw in err:
        err = err.replace(pw, '****')
    print(f'WSL redis-server failed (exit {res.returncode}): {err}', file=sys.stderr)
    sys.exit(res.returncode)
"@
    & $PythonExe -c $redisScript
    if ($LASTEXITCODE -ne 0) {
        Write-Error "[ULTRON] Redis startup failed: WSL redis-server exited with code $LASTEXITCODE."
        exit 1
    }

    $redisReady = $false
    for ($i = 0; $i -lt 10; $i++) {
        if (Test-PortListening 6379) {
            $redisReady = $true
            break
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $redisReady) {
        Write-Error "[ULTRON] Redis failed to bind 127.0.0.1:6379 after WSL startup."
        exit 1
    }
    Write-Host "[ULTRON] Redis started and listening on 127.0.0.1:6379." -ForegroundColor Green
} else {
    Write-Host "[ULTRON] Redis already listening on 127.0.0.1:6379." -ForegroundColor Green
}

# 2. Local Ollama (strictly 127.0.0.1:11434)
$OllamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
if (-not (Test-PortListening 11434)) {
    if (Test-Path $OllamaExe) {
        Write-Host "[ULTRON] Starting Ollama on 127.0.0.1:11434..." -ForegroundColor Yellow
        $env:OLLAMA_HOST = "127.0.0.1:11434"
        Start-Process -FilePath $OllamaExe -ArgumentList "serve" -WindowStyle Minimized
    } else {
        Write-Warning "Ollama executable not found at $OllamaExe; cloud fallback will be used when enabled."
    }
} else {
    Write-Host "[ULTRON] Ollama already listening on 127.0.0.1:11434." -ForegroundColor Green
}

# 3. Ultron Backend (strictly 127.0.0.1:8000) with foreign-process isolation
if (Test-PortListening 8000) {
    $holders = Get-PortProcessInfo 8000
    $health = Get-HealthLive
    $isUltronHealth = ($null -ne $health -and $health.app -eq "ultron")
    $allBelongToUltron = ($holders.Count -gt 0) -and (-not ($holders | Where-Object { Test-IsJarveshOrForeign $_.CombinedText }))

    if ($allBelongToUltron -and $isUltronHealth) {
        Write-Host "[ULTRON] Ultron BotBackend already listening on 127.0.0.1:8000 (app=ultron)." -ForegroundColor Green
    } else {
        foreach ($h in $holders) {
            if (Test-IsJarveshOrForeign $h.CombinedText -or -not $isUltronHealth) {
                if (Test-BelongsToUltron $h.CombinedText -and $null -ne $health -and $health.status -eq "ok") {
                    # Process belongs to Ultron's BotBackend directory (e.g. older health payload)
                    Write-Warning "[ULTRON] Port 8000 is held by Ultron process PID $($h.ProcessId), but /api/v1/health/live did not report app='ultron'."
                    continue
                }

                Write-Warning "[ULTRON] Foreign process holding port 8000 detected! PID=$($h.ProcessId), Name=$($h.Name), CommandLine=$($h.CommandLine)"

                $pythonChain = @($h.Chain | Where-Object { $_.Name -match "^(python|python3|pythonw|uvicorn)(\.exe)?$" -or $_.CommandLine -match "uvicorn" })
                if ($pythonChain.Count -eq 0) {
                    Write-Error "[ULTRON] Port 8000 is held by non-Python/Uvicorn process '$($h.Name)' (PID $($h.ProcessId)). Refusing to kill unknown service; free port 8000 manually."
                    exit 1
                }

                # Kill from the top-most foreign python/uvicorn ancestor so reloaders don't respawn
                $foreignAncestors = @($pythonChain | Where-Object {
                    $txt = "$($_.ExecutablePath) $($_.CommandLine)"
                    -not (Test-BelongsToUltron $txt) -or $txt.ToLowerInvariant().Contains("jarvesh")
                })
                $rootTarget = if ($foreignAncestors.Count -gt 0) { $foreignAncestors[-1] } else { $pythonChain[-1] }

                Write-Host "[ULTRON] Stopping foreign uvicorn/python process tree (Root PID $($rootTarget.ProcessId))..." -ForegroundColor Yellow
                $killOutput = & taskkill /PID $rootTarget.ProcessId /T /F 2>&1
                if ($LASTEXITCODE -ne 0) {
                    Write-Warning "[ULTRON] taskkill returned exit code ${LASTEXITCODE}: $killOutput. Attempting Stop-Process fallback..."
                    try {
                        Stop-Process -Id $h.ProcessId -Force -ErrorAction Stop
                    } catch {
                        Write-Error "[ULTRON] Failed to stop foreign process tree on port 8000 (PID $($rootTarget.ProcessId)): $_"
                        exit 1
                    }
                }
            }
        }

        $portFreed = $false
        for ($i = 0; $i -lt 8; $i++) {
            if (-not (Test-PortListening 8000)) {
                $portFreed = $true
                break
            }
            Start-Sleep -Milliseconds 500
        }

        if (-not $portFreed) {
            $remaining = Get-PortProcessInfo 8000
            $remHealth = Get-HealthLive
            if (-not ($remHealth -and $remHealth.app -eq "ultron")) {
                $desc = ($remaining | ForEach-Object { "PID=$($_.ProcessId) ($($_.Name))" }) -join ", "
                Write-Error "[ULTRON] Port 8000 is still occupied after attempting to stop foreign process ($desc). Aborting cleanly."
                exit 1
            }
        }
    }
}

if (-not (Test-PortListening 8000)) {
    Write-Host "[ULTRON] Starting BotBackend on 127.0.0.1:8000 (dir: $BackendDir)..." -ForegroundColor Yellow
    Start-Process -FilePath $UvicornExe -ArgumentList "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--reload" -WorkingDirectory $BackendDir
}

# 4. Port 1420 & 5173 isolation checks (warn clearly if held by jarvesh or another folder)
if (Test-PortListening 1420) {
    $holders1420 = Get-PortProcessInfo 1420
    foreach ($h in $holders1420) {
        if (Test-IsJarveshOrForeign $h.CombinedText) {
            Write-Warning "[ULTRON] Port 1420 is held by a foreign process (PID $($h.ProcessId)): $($h.CommandLine)"
        }
    }
}

if (Test-PortListening 5173) {
    $holders5173 = Get-PortProcessInfo 5173
    foreach ($h in $holders5173) {
        if ($h.CombinedText.ToLowerInvariant().Contains("jarvesh")) {
            Write-Warning "[ULTRON] Port 5173 is currently held by jarvesh (PID $($h.ProcessId)): $($h.CommandLine)"
        } elseif (Test-IsJarveshOrForeign $h.CombinedText) {
            Write-Warning "[ULTRON] Port 5173 is held by a foreign process (PID $($h.ProcessId)): $($h.CommandLine)"
        }
    }
}

# 5. Ultron Desktop Client (Tauri dev, or prebuilt debug binary + Vite if MSVC link.exe is missing)
if (-not $SkipDesktop) {
    if (-not (Get-Command link.exe -ErrorAction SilentlyContinue)) {
        $vcvars = Get-ChildItem -Path "C:\Program Files\Microsoft Visual Studio", "C:\Program Files (x86)\Microsoft Visual Studio" -Filter "vcvars64.bat" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
        if ($vcvars) {
            Write-Host "[ULTRON] Loading MSVC build environment ($vcvars)..." -ForegroundColor Yellow
            cmd /c "`"$vcvars`" >nul 2>&1 && set" | ForEach-Object {
                if ($_ -match "^([^=]+)=(.*)$") {
                    [System.Environment]::SetEnvironmentVariable($matches[1], $matches[2], "Process")
                }
            }
        }
    }

    $HasLinker = $null -ne (Get-Command link.exe -ErrorAction SilentlyContinue)
    $PrebuiltExe = Join-Path $ClientDir "src-tauri\target\debug\ultron-desktop-client.exe"

    if ($HasLinker) {
        Write-Host "[ULTRON] Launching ultron-desktop-client (npm run tauri dev)..." -ForegroundColor Cyan
        Push-Location $ClientDir
        try {
            npm run tauri dev
        } finally {
            Pop-Location
        }
    } elseif (Test-Path $PrebuiltExe) {
        Write-Host "[ULTRON] MSVC link.exe not found; starting Vite (:1420) + existing ultron-desktop-client.exe..." -ForegroundColor Yellow
        if (-not (Test-PortListening 1420)) {
            Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "npm run dev -- --host 127.0.0.1 --port 1420 --strictPort" -WorkingDirectory $ClientDir -WindowStyle Minimized
            for ($i = 0; $i -lt 30; $i++) {
                if (Test-PortListening 1420) { break }
                Start-Sleep -Milliseconds 500
            }
        }
        Start-Process -FilePath $PrebuiltExe
        Write-Host "[ULTRON] Desktop app launched! Press Enter or close spawned windows when done." -ForegroundColor Green
    } else {
        Write-Error "MSVC link.exe not found and no prebuilt binary at $PrebuiltExe. Install 'Desktop development with C++' in Visual Studio Build Tools."
        exit 1
    }
}
