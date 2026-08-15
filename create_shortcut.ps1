$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop "PicDJ (Dev).lnk"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

$ws = New-Object -ComObject WScript.Shell
$shortcut = $ws.CreateShortcut($lnkPath)
$shortcut.TargetPath = Join-Path $scriptDir "lancer_picdj.bat"
$shortcut.WorkingDirectory = $scriptDir
$shortcut.IconLocation = Join-Path $scriptDir "assets\PicDJ.ico"
$shortcut.Description = "Lancer PicDJ en mode developpement"
$shortcut.Save()

Write-Host "Raccourci cree avec succes sur le Bureau: $lnkPath"
