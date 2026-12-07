param(
    [switch]$LaunchWindowAtLogin,
    [switch]$DisableDesktopTray,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$taskTunnel = 'YM_TradingHub_Tunnel'
$taskApp = 'YM_TradingHub_App'
$taskDesktop = 'YM_Console_Desktop'
$launcher = Join-Path $PSScriptRoot 'Open-Trading-Dashboard.ps1'
$desktopScript = Join-Path $PSScriptRoot 'desktop_app.py'
$startMenuShortcut = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\YM Console.lnk'
$startupShortcut = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\YM Console.lnk'
$desktopShortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'YM Console.lnk'

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskTunnel -Confirm:$false -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $taskApp -Confirm:$false -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $taskDesktop -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $startMenuShortcut, $startupShortcut, $desktopShortcut -Force -ErrorAction SilentlyContinue
    Write-Output "Removed startup tasks and shortcuts."
    exit 0
}

# Remove legacy Task Scheduler GUI entry (Startup folder runs on the interactive desktop cleanly)
Unregister-ScheduledTask -TaskName $taskDesktop -Confirm:$false -ErrorAction SilentlyContinue

$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $pyw) { $pyw = 'C:\Python314\pythonw.exe' }

$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Days 365)

$tunnelAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$launcher`" -WatchTunnel"
Register-ScheduledTask -TaskName $taskTunnel -Trigger $trigger -Action $tunnelAction -Settings $settings -Description 'Keeps SSH tunnel alive for YM Console (127.0.0.1:8817)' -Force | Out-Null
Write-Output "Registered background tunnel watchdog task: $taskTunnel"

# Create Start Menu & Startup shortcuts with custom pure-black + Amber YM icon
$py = (Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $py) { $py = 'C:\Python314\python.exe' }
$iconFile = & $py -c "import desktop_app; print(desktop_app.IconFactory.ensure_ico(desktop_app.AppConfig().icon_path))"
$shell = New-Object -ComObject WScript.Shell

$sc = $shell.CreateShortcut($startMenuShortcut)
$sc.TargetPath = $pyw
$sc.Arguments = "`"$desktopScript`""
$sc.WorkingDirectory = $PSScriptRoot
$sc.Description = 'YM // Console (Ctrl+Alt+Y)'
$sc.Hotkey = 'CTRL+ALT+Y'
if (Test-Path $iconFile) { $sc.IconLocation = "$iconFile,0" }
$sc.Save()
Write-Output "Created Start Menu shortcut: $startMenuShortcut"

$desk = $shell.CreateShortcut($desktopShortcut)
$desk.TargetPath = $pyw
$desk.Arguments = "`"$desktopScript`""
$desk.WorkingDirectory = $PSScriptRoot
$desk.Description = 'YM // Console (Ctrl+Alt+Space)'
if (Test-Path $iconFile) { $desk.IconLocation = "$iconFile,0" }
$desk.Save()
Write-Output "Created Desktop shortcut: $desktopShortcut"

if (-not $DisableDesktopTray) {
    $st = $shell.CreateShortcut($startupShortcut)
    $st.TargetPath = $pyw
    $st.Arguments = "`"$desktopScript`""
    $st.WorkingDirectory = $PSScriptRoot
    $st.Description = 'YM // Console Jarvis Tray (Ctrl+Alt+Space)'
    if (Test-Path $iconFile) { $st.IconLocation = "$iconFile,0" }
    $st.Save()
    Write-Output "Created Windows Startup shortcut: $startupShortcut"
}

Write-Output "Starting tunnel watchdog..."
Start-ScheduledTask -TaskName $taskTunnel
$running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' AND CommandLine LIKE '%desktop_app.py%'" -ErrorAction SilentlyContinue
if (-not $running -and -not $DisableDesktopTray) {
    Start-Process explorer.exe "`"$startupShortcut`""
}
