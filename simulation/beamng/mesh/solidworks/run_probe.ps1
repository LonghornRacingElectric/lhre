schtasks /create /tn lhr_sw_probe /tr "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\lhr-setup\sw\probe.ps1" /sc once /st 23:59 /it /f | Out-Null
schtasks /run /tn lhr_sw_probe | Out-Null
Start-Sleep 3
$deadline = (Get-Date).AddMinutes(12)
do { Start-Sleep 5; $st = (schtasks /query /tn lhr_sw_probe /fo csv /nh) -split '","' } while ($st[2] -match 'Running' -and (Get-Date) -lt $deadline)
"task status: " + $st[2]
Get-Content C:\lhr-export\probe_dash_r3\probe.log -ErrorAction SilentlyContinue
"RAM free GB: " + [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB,1)
