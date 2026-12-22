schtasks /create /tn lhr_sw_batch /tr "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\lhr-setup\sw\batch.ps1" /sc once /st 23:59 /it /f | Out-Null
schtasks /run /tn lhr_sw_batch | Out-Null
Start-Sleep 3
$deadline = (Get-Date).AddMinutes(25)
do { Start-Sleep 10; $st = (schtasks /query /tn lhr_sw_batch /fo csv /nh) -split '","' } while ($st[2] -match 'Running' -and (Get-Date) -lt $deadline)
"task status: " + $st[2]
Get-Content C:\lhr-export\comp_r10391\export.log
"RAM free GB: " + [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB,1) + "  VM: " + (Get-VM lsr-web).State
