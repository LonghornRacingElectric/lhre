$job = Get-Content C:\lhr-setup\sw\job.txt
$in = $job[0].Trim(); $out = $job[1].Trim()
New-Item -ItemType Directory -Force $out | Out-Null
$log = Join-Path $out 'probe.log'
Set-Content $log "start $(Get-Date -Format s)"
try {
  $dll = 'C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SolidWorks.Interop.sldworks.dll'
  Add-Type -ReferencedAssemblies $dll -TypeDefinition (Get-Content -Raw C:\lhr-setup\sw\SwTools.cs)
  [SwLoader]::Init($dll)
  Add-Content $log ([SwTools]::Probe($in, $out))
} catch { Add-Content $log "FAILED: $($_.Exception.ToString())" }
