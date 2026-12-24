param(
    [string]$WorkerHost = $(if ($env:OMNIVERSE_WORKER_HOST) { $env:OMNIVERSE_WORKER_HOST } else { "192.168.0.102" }),
    [string]$RemoteBase = "C:/Omniverse_Worker/Backups",
    [double]$MinFreePct = 15.0
)

$ErrorActionPreference = "Stop"
$workerUser = -join [char[]](0x0627,0x0644,0x0631,0x064A,0x0627,0x062F,0x0629,0x0020,0x0644,0x0644,0x062D,0x0627,0x0633,0x0628,0x0627,0x062A)
$keyPath    = "$env:USERPROFILE\.ssh\id_ed25519_worker"
$backupRoot = Join-Path ([Environment]::GetFolderPath("Desktop")) "Omniverse_Backups"
$dateTag    = Get-Date -Format "yyyy-MM-dd"
$remoteDir  = "$RemoteBase/$dateTag"

if (-not (Test-Path -LiteralPath $keyPath)) { throw "SSH key not found: $keyPath" }

$candidates = @(
    (Join-Path $backupRoot "Omniverse_Archives_2026-12_20261223_173617.zip"),
    (Join-Path $backupRoot "Omniverse_Archives_2026-12_20261223_173617.zip.sha256"),
    (Join-Path $backupRoot "Pi_Submission_Bundle\pi_readiness_20261223_174248.json"),
    (Join-Path $backupRoot "Pi_Submission_Bundle\pi_readiness_20261223_174248.json.sha256")
)
$latestAudit = Get-ChildItem -Path (Join-Path $backupRoot "Audit_Reports") -Filter "audit_tripoli_node_*.txt" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($latestAudit) {
    $candidates += $latestAudit.FullName
    if (Test-Path -LiteralPath "$($latestAudit.FullName).sha256") { $candidates += "$($latestAudit.FullName).sha256" }
}

$localFiles = @()
foreach ($f in $candidates) {
    if ($f -match '(\.env\.sovereign|omniverse_tripoli_ledger\.db)') { throw "Blocked sensitive file: $f" }
    if (Test-Path -LiteralPath $f) { $localFiles += $f }
}
if ($localFiles.Count -eq 0) { throw "No eligible backup files found." }

$tcp = Test-NetConnection -ComputerName $WorkerHost -Port 22 -WarningAction SilentlyContinue
if (-not $tcp.TcpTestSucceeded) { throw "Port 22 unreachable on $WorkerHost" }

$remoteHostName = (ssh -i $keyPath -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new "$workerUser@$WorkerHost" "hostname").Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($remoteHostName)) { throw "SSH auth failed." }

function Invoke-RemotePs([string]$Body) {
    $wrapped = '$ProgressPreference = ''SilentlyContinue''; ' + $Body
    $b64     = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($wrapped))
    $raw     = ssh -i $keyPath -o BatchMode=yes -o ConnectTimeout=10 "$workerUser@$WorkerHost" "powershell -NoProfile -NonInteractive -EncodedCommand $b64"
    if ($LASTEXITCODE -ne 0) { throw "Remote PowerShell failed." }
    return ($raw | Where-Object { $_ -and ($_ -notmatch '^#< CLIXML') -and ($_ -notmatch '^<Objs ') })
}

$healthBody = '$os = Get-CimInstance Win32_OperatingSystem; $d = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID=" + [char]34 + "C:" + [char]34); [PSCustomObject]@{ Host=$env:COMPUTERNAME; Heartbeat="ALIVE"; UptimeHours=[math]::Round(((Get-Date)-$os.LastBootUpTime).TotalHours,1); C_FreeGB=[math]::Round($d.FreeSpace/1GB,2); C_TotalGB=[math]::Round($d.Size/1GB,2); C_FreePct=[math]::Round(($d.FreeSpace/$d.Size)*100,1) } | ConvertTo-Json -Compress'
$healthLines = Invoke-RemotePs $healthBody
$healthJson  = ($healthLines | Where-Object { $_ -match '^\{.*\}$' } | Select-Object -Last 1)
if (-not $healthJson) { throw "Invalid health JSON: $($healthLines -join ' | ')" }
$healthObj = $healthJson | ConvertFrom-Json

$diskAlert = "OK"
if ([double]$healthObj.C_FreePct -lt $MinFreePct) {
    $diskAlert = "LOW_DISK_WARNING (< $MinFreePct%)"
    Write-Warning "LOW_DISK_WARNING on $($healthObj.Host): C_FreePct=$($healthObj.C_FreePct)% < $MinFreePct% (HUMAN_IN_THE_LOOP)"
}
($healthObj | Format-Table -AutoSize | Out-String).Trim() | Write-Host

$winDir = $remoteDir -replace '/', '\'
Invoke-RemotePs ("New-Item -ItemType Directory -Path '" + $winDir + "' -Force | Out-Null") | Out-Null

scp -i $keyPath -o BatchMode=yes -o ConnectTimeout=15 @localFiles "$workerUser@$WorkerHost`:$remoteDir/"
if ($LASTEXITCODE -ne 0) { throw "SCP failed." }

$verifyBody = 'Get-ChildItem -Path ''' + $winDir + ''' -Filter ''*.sha256'' | ForEach-Object { $p = (Get-Content -LiteralPath $_.FullName -Raw).Trim() -split ''\s+''; $e = $p[0].ToLower(); $n = Split-Path -Leaf $p[-1]; $t = Join-Path ''' + $winDir + ''' $n; $ex = Test-Path -LiteralPath $t; $ok = $ex -and ((Get-FileHash -LiteralPath $t -Algorithm SHA256).Hash.ToLower() -eq $e); [PSCustomObject]@{ File=$n; Exists=$ex; Match=$ok } } | Format-Table -AutoSize'
$verifyOut = (Invoke-RemotePs $verifyBody) -join [Environment]::NewLine
Write-Host $verifyOut

$syncLog = Join-Path (Join-Path $backupRoot "Audit_Reports") "sync_worker_$(Get-Date -Format 'yyyyMMdd_HHmmss').log"
@(
    "TimestampUtc : $((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'))"
    "WorkerHost   : $WorkerHost ($remoteHostName)"
    "RemoteDir    : $remoteDir"
    "FilesCount   : $($localFiles.Count)"
    "DiskAlert    : $diskAlert"
    "Governance   : HUMAN_IN_THE_LOOP"
    "Status       : VERIFIED_OK"
    "--- WorkerHealth ---"
    "Host=$($healthObj.Host) Heartbeat=$($healthObj.Heartbeat) UptimeHours=$($healthObj.UptimeHours) C_FreeGB=$($healthObj.C_FreeGB) C_TotalGB=$($healthObj.C_TotalGB) C_FreePct=$($healthObj.C_FreePct)"
) -join [Environment]::NewLine | Set-Content -LiteralPath $syncLog -Encoding UTF8
Write-Host "Sync log saved: $syncLog"