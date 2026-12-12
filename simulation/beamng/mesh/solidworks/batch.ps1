$out = 'C:\lhr-export\comp_r10391'
New-Item -ItemType Directory -Force $out | Out-Null
$log = Join-Path $out 'export.log'
Set-Content $log "start $(Get-Date -Format s)"
$r = 'C:\LHRe\repo\LHRe 2026 Season'
$jobs = @(
 "$r\26-BDY\26-BDY-1000 (Ergonomics)\25-BDY-1700 (Dash)\Dash Respin\25-BDY-1700-R3 (Dash Assembly).SLDASM",
 "$r\26-BDY\26-BDY-1000 (Ergonomics)\25-BDY-1700 (Dash)\_26-BDY-1700-R2 (Dash Assembly).SLDASM",
 "$r\26-DYN\26-DYN-1000 (Suspension)\26-DYN-1100 (Steering)\26-DYN-1110 (Steering Wheel)\26-DYN-1110 (Steering Wheel).SLDASM",
 "$r\26-BDY\26-BDY-1000 (Ergonomics)\25-BDY-1300 (Steering Wheel)\25-BDY-1300-00 (Steering Wheel Assembly).SLDASM",
 "$r\26-ELC\05_CAD\Roll Hoop Light.SLDASM",
 "$r\26-BDY\26-BDY-2000 (Frame)\_spaceclaim\dash spaceclaim.SLDPRT"
)
try {
  $dll = 'C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SolidWorks.Interop.sldworks.dll'
  Add-Type -ReferencedAssemblies $dll -TypeDefinition (Get-Content -Raw C:\lhr-setup\sw\SwTools.cs)
  [SwLoader]::Init($dll)
  foreach ($j in $jobs) {
    Add-Content $log "== $j"
    if (-not (Test-Path -LiteralPath $j)) { Add-Content $log '  NOT FOUND'; continue }
    try { Add-Content $log ([SwTools]::Export($j, $out, '.3mf,.step,.wrl')) } catch { Add-Content $log "  FAILED: $($_.Exception.InnerException.Message)" }
  }
} catch { Add-Content $log "FAILED: $($_.Exception.ToString())" }
Add-Content $log "end $(Get-Date -Format s)"
