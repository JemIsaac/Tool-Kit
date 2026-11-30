# Removes Toolkit (the app only) when it was installed without Inno Setup.
# Settings, history, backgrounds and helper tools in %LOCALAPPDATA%\Toolkit are kept.
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName PresentationFramework
$answer = [System.Windows.MessageBox]::Show("Uninstall Toolkit?`n`nYour settings, history and backgrounds are kept, so they'll be there if you install it again.", 'Toolkit', 'YesNo', 'Question')
if ($answer -ne 'Yes') { exit 0 }

Get-Process -Name 'Toolkit' | Stop-Process -Force
Start-Sleep -Milliseconds 800
$dir = Join-Path $env:LOCALAPPDATA 'Programs\Toolkit'
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Toolkit.lnk') -Force
Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'Toolkit.lnk') -Force
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Toolkit' -Recurse -Force
# This script lives inside the folder, so remove the folder from a separate process once it exits.
Start-Process -FilePath 'cmd.exe' -ArgumentList "/c timeout /t 2 /nobreak >nul & rd /s /q `"$dir`"" -WindowStyle Hidden
[System.Windows.MessageBox]::Show('Toolkit has been removed.', 'Toolkit') | Out-Null
