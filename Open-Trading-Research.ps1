param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$url = 'http://127.0.0.1:8817/research'
function Test-Dashboard {
    try {
        $page = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2
        return $page.StatusCode -eq 200 -and $page.Content.Contains('<title>Trading research</title>')
    } catch { return $false }
}
try {
    if (-not (Test-Dashboard)) {
        $target = if ($env:YM_DROPLET_TARGET) { $env:YM_DROPLET_TARGET } else { 'root@your-vps-ip' }
        $ssh = Start-Process -FilePath "$env:WINDIR\System32\OpenSSH\ssh.exe" -WindowStyle Hidden -PassThru -ArgumentList @(
            '-N', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=3',
            '-L', '127.0.0.1:8817:127.0.0.1:8817', $target
        )
        $ready = $false
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            if (Test-Dashboard) { $ready = $true; break }
            if ($ssh.HasExited) { break }
            Start-Sleep -Milliseconds 300
        }
        if (-not $ready) {
            if (-not $ssh.HasExited) { $ssh.Kill() }
            throw 'Could not reach the private research dashboard. Check your internet connection and try the shortcut again.'
        }
    }
    if ($CheckOnly) { Write-Output "Verified $url" }
    else { Start-Process $url }
} catch {
    if ($CheckOnly) { throw }
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show($_.Exception.Message, 'Trading Research')
    exit 1
}
