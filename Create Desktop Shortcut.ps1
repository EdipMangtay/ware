$DesktopPath = [Environment]::GetFolderPath('Desktop')
$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ShortcutPath = Join-Path $DesktopPath "WareTwin Desktop Studio.lnk"
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = Join-Path $AppRoot "Launch WareTwin Desktop.bat"
$Shortcut.WorkingDirectory = $AppRoot
$Shortcut.Description = "WareTwin Desktop Studio — Multi-Zone Warehouse RTX Digital Twin"
$Shortcut.WindowStyle = 1
$Shortcut.Save()
Write-Output "Desktop shortcut created: $ShortcutPath"
