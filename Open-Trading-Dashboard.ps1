param(
    [switch]$CheckOnly,
    [switch]$TunnelOnly,
    [switch]$WatchTunnel,
    [switch]$BrowserTab,
    [string]$Route = "/hub"
)
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8817'
$url = $base + $Route

function Test-Dashboard {
    try {
        $page = Invoke-WebRequest -Uri ($base + '/summary') -UseBasicParsing -TimeoutSec 2
        return $page.StatusCode -eq 200 -and $page.Content.Contains('"paper"')
    } catch { return $false }
}

function Stop-StaleTunnel {
    $conns = Get-NetTCPConnection -LocalPort 8817 -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        if ($c.OwningProcess -gt 0) {
            Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Milliseconds 250
}

function Start-TunnelProcess {
    $target = if ($env:YM_DROPLET_TARGET) { $env:YM_DROPLET_TARGET } else { 'root@your-vps-ip' }
    return Start-Process -FilePath "$env:WINDIR\System32\OpenSSH\ssh.exe" -WindowStyle Hidden -PassThru -ArgumentList @(
        '-N', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
        '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=8',
        '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=3',
        '-L', '127.0.0.1:8817:127.0.0.1:8817', $target
    )
}

function Ensure-Tunnel {
    if (-not $WatchTunnel) { Write-Host 'Checking 127.0.0.1:8817...' -ForegroundColor DarkGray }
    if (Test-Dashboard) { return }

    if (-not $WatchTunnel) { Write-Host 'Starting SSH tunnel to droplet...' -ForegroundColor DarkYellow }
    Stop-StaleTunnel
    $ssh = Start-TunnelProcess
    $ready = $false
    for ($attempt = 0; $attempt -lt 25; $attempt++) {
        if (Test-Dashboard) { $ready = $true; break }
        if ($ssh.HasExited) { break }
        Start-Sleep -Milliseconds 300
    }
    if (-not $ready) {
        if (-not $ssh.HasExited) { $ssh.Kill() }
        throw 'Could not reach the private trading dashboard. Check your internet connection / SSH key and try again.'
    }
}

function Open-AppWindow([string]$TargetUrl) {
    if (-not $BrowserTab) {
        $candidates = @(
            "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
            "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
            "$env:LocalAppData\Google\Chrome\Application\chrome.exe",
            "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
            "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
        )
        foreach ($exe in $candidates) {
            if (Test-Path $exe) {
                Write-Host "Launching YM Console window: $TargetUrl" -ForegroundColor Green
                Start-Process -FilePath $exe -ArgumentList @("--app=$TargetUrl", "--start-maximized")
                return
            }
        }
    }
    Write-Host "Opening in default browser: $TargetUrl" -ForegroundColor Green
    Start-Process $TargetUrl
}

try {
    if ($WatchTunnel) {
        while ($true) {
            try {
                if (-not (Test-Dashboard)) {
                    Stop-StaleTunnel
                    $ssh = Start-TunnelProcess
                    $ssh.WaitForExit()
                }
            } catch {}
            Start-Sleep -Seconds 5
        }
    }
    Ensure-Tunnel
    if ($CheckOnly) { Write-Output "Verified $url" }
    elseif (-not $TunnelOnly) { Open-AppWindow $url }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    if ($CheckOnly -or $TunnelOnly) { throw }
    exit 1
}
