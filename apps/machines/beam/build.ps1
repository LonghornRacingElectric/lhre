# Compiles lhre-beam.exe with the compiler of Windows. It needs no other program and no network.
#     powershell -ExecutionPolicy Bypass -File build.ps1 [-Out FOLDER] [-Test]
param([string]$Out = "$PSScriptRoot\out", [string]$Version = "", [switch]$Test)
$ErrorActionPreference = "Stop"

$net = "$env:windir\Microsoft.NET\Framework64\v4.0.30319"
New-Item -ItemType Directory -Force $Out | Out-Null
$Out = (Resolve-Path $Out).Path

# WPF finds a font inside a program only in a file of resources with this name.
$exe = if ($Test) { "beam-test" } else { "lhre-beam" }
$resources = "$Out\$exe.g.resources"
$writer = New-Object System.Resources.ResourceWriter $resources
foreach ($font in Get-ChildItem "$PSScriptRoot\fonts\*.ttf") {
    $writer.AddResource("fonts/$($font.Name)", (New-Object System.IO.MemoryStream (,[System.IO.File]::ReadAllBytes($font.FullName))))
}
$writer.Close()

# The site shows which version a computer runs.
if (-not $Version -and (Get-Command git -ErrorAction SilentlyContinue)) { $Version = git -C $PSScriptRoot log -1 --format=%h -- . }
if (-not $Version) { $Version = "unknown" }
if ($Version -notmatch '^[\w.-]+$') { throw "The version is not one word: $Version" }
Set-Content -Encoding utf8 "$Out\version.cs" "[assembly: System.Reflection.AssemblyInformationalVersion(`"$Version`")]"

$sources = @("$PSScriptRoot\src\*.cs", "$Out\version.cs")
$kind = @("-target:winexe")
if ($Test) { $sources += "$PSScriptRoot\test\*.cs"; $kind = @("-target:exe", "-main:Lhre.Beam.Test.Tests") }
$arguments = @("-nologo", "-platform:x64", "-optimize+", "-langversion:5", "-codepage:65001", "-warnaserror+", "-win32manifest:$PSScriptRoot\app.manifest", "-out:$Out\$exe.exe",
    "-resource:$resources,$exe.g.resources") + $kind +
    (Get-ChildItem "$PSScriptRoot\src\*.xaml" | ForEach-Object { "-resource:$($_.FullName),$($_.Name)" }) +
    ("PresentationCore", "PresentationFramework", "WindowsBase", "WindowsFormsIntegration" | ForEach-Object { "-reference:$net\WPF\$_.dll" }) +
    ("System.Xaml", "System.Core", "System.Drawing", "System.Windows.Forms", "System.Web.Extensions" | ForEach-Object { "-reference:$net\$_.dll" })
& "$net\csc.exe" $arguments $sources
if ($LASTEXITCODE -ne 0) { throw "The compiler stopped with $LASTEXITCODE" }
Remove-Item $resources, "$Out\version.cs"
"$Out\$exe.exe"
