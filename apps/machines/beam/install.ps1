# Installs the program for this Windows account. It needs no administrator and changes no setting of Windows.
#     powershell -ExecutionPolicy Bypass -File install.ps1 [-Config beam.conf] [-Version COMMIT]
# With a config that is there already, it keeps that one. remove.ps1 takes all of it away.
param([string]$Config = "", [string]$Version = "")
$ErrorActionPreference = "Stop"

$folder = "$env:LOCALAPPDATA\LHRE\beam"
$exe = "$folder\lhre-beam.exe"
$task = "LHRe Beam"

if ($Config) { $Config = (Resolve-Path $Config).Path }
$built = "$env:TEMP\lhre-beam-build"
& "$PSScriptRoot\build.ps1" -Out $built -Version $Version | Out-Null

# The old program holds its own file.
if (Get-ScheduledTask $task -ErrorAction SilentlyContinue) { Unregister-ScheduledTask $task -Confirm:$false }
Get-Process lhre-beam -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | ForEach-Object { $_.Kill(); $_.WaitForExit(10000) | Out-Null }

New-Item -ItemType Directory -Force $folder | Out-Null
Copy-Item "$built\lhre-beam.exe" $exe
Remove-Item -Recurse $built
Copy-Item "$PSScriptRoot\remove.ps1" $folder
if ($Config) { Copy-Item $Config "$folder\beam.conf" }
elseif (-not (Test-Path "$folder\beam.conf")) { Copy-Item "$PSScriptRoot\beam.conf.example" "$folder\beam.conf" }

# The task starts the program each minute while this account is signed in. While the program runs, a second start
# does nothing. So it starts after each sign-in, and it comes back when it ends. A trigger for the sign-in itself
# is not there, because Windows can ask for an administrator then.
$me = [System.Security.SecurityElement]::Escape([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$command = [System.Security.SecurityElement]::Escape($exe)
$now = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ss")
Register-ScheduledTask $task -Xml @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Shows who has this computer, and runs team jobs while nobody uses it. remove.ps1 in $([System.Security.SecurityElement]::Escape($folder)) takes it away.</Description></RegistrationInfo>
  <Triggers>
    <TimeTrigger><StartBoundary>$now</StartBoundary><Repetition><Interval>PT1M</Interval></Repetition></TimeTrigger>
  </Triggers>
  <Principals><Principal id="Me"><UserId>$me</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Me"><Exec><Command>$command</Command></Exec></Actions>
</Task>
"@ | Out-Null
Start-ScheduledTask $task

# For jobs: the command `lhre` for people who come over ssh, and the limit of Linux.
$settings = Get-Content "$folder\beam.conf" | Where-Object { $_ -notmatch '^\s*#' }  # The example names a link, too.
$bridge = "$env:LOCALAPPDATA\Microsoft\WindowsApps\lhre.cmd"  # Windows has this folder in the PATH of each account.
Remove-Item $bridge -ErrorAction SilentlyContinue
if ($settings -match '^\s*watch_only\s*=\s*false\s*$' -and "$settings" -match '\blink\s*=\s*wsl\.exe\s+-d\s+([\w.-]+)') {
    [System.IO.File]::WriteAllText($bridge, "@echo off`r`nwsl.exe -d $($Matches[1]) -u ubuntu --cd ~ --exec /bin/sh /opt/lhre/current/deploy/from-windows.sh %*`r`n")
    $wsl = "$env:USERPROFILE\.wslconfig"
    if (Test-Path $wsl) { Write-Warning "$wsl was there already, and stays as it is. Our jobs need memory=220GB and processors=120 in it." }
    else {
        # Without a byte mark at the start, because WSL does not read past one.
        [System.IO.File]::WriteAllText($wsl, "[wsl2]`r`nmemory=220GB`r`nprocessors=120`r`n")
        Write-Warning ("$wsl is new. ALL Linux environments of this account share this limit, also those of other people. " +
            "It counts after the next start of WSL. 'wsl --shutdown' forces that, and it stops all work in Linux, so ask first.")
    }
}

Start-Sleep 4
if (Get-Process lhre-beam -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }) { "It runs. The log is $folder\beam.log" }
else {
    Get-Content "$folder\beam.log" -Tail 3 -ErrorAction SilentlyContinue
    throw "The program does not run. The lines above say why."
}
