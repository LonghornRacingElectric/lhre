# Takes the program away from this Windows account: the task, the program, its settings and its log.
#     powershell -ExecutionPolicy Bypass -File remove.ps1
$ErrorActionPreference = "Stop"

$folder = "$env:LOCALAPPDATA\LHRE\beam"
$exe = "$folder\lhre-beam.exe"
$task = "LHRe Beam"

if (Get-ScheduledTask $task -ErrorAction SilentlyContinue) { Unregister-ScheduledTask $task -Confirm:$false }
# Our jobs stop by themselves: the Linux environment hears nothing any more.
Get-Process lhre-beam -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | ForEach-Object { $_.Kill(); $_.WaitForExit(10000) | Out-Null }

Set-Location $env:TEMP # Windows deletes no folder that somebody stands in
if (Test-Path $folder) { Remove-Item -Recurse -Force $folder }
$above = Split-Path $folder
if ((Test-Path $above) -and -not (Get-ChildItem $above)) { Remove-Item $above }

Remove-Item "$env:LOCALAPPDATA\Microsoft\WindowsApps\lhre.cmd" -ErrorAction SilentlyContinue  # the command `lhre` of install.ps1

# Only the file that install.ps1 wrote. With any other line, it belongs to somebody else.
$wsl = "$env:USERPROFILE\.wslconfig"
if ((Test-Path $wsl) -and [System.IO.File]::ReadAllText($wsl) -eq "[wsl2]`r`nmemory=220GB`r`nprocessors=120`r`n") { Remove-Item $wsl }
"Removed."
