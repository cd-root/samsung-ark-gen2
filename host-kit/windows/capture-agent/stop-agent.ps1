param(
    [string]$Config = '',
    [string]$PidFile = '',
    [int]$TimeoutSeconds = 10,
    [switch]$Force
)
# Gracefully stop a running Samsung Ark Gen 2 capture-card microagent.
# Verifies PID + process creation time + executable + command line before signaling
# or terminating, and uses the graceful stop-flag channel first so --restore-on-exit
# snapshots execute cleanly (including for windowless pythonw.exe background runs).
# Compatible with Windows PowerShell 5.1 (powershell.exe).

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$scriptRoot = $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($scriptRoot)) {
    $scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
}

function Resolve-AgentPath {
    param([string]$InputPath, [string]$BaseDir)
    if ([string]::IsNullOrWhiteSpace($InputPath)) {
        return $null
    }
    if ([System.IO.Path]::IsPathRooted($InputPath)) {
        return [System.IO.Path]::GetFullPath($InputPath)
    }
    $cwdCandidate = [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path $InputPath))
    if (Test-Path -LiteralPath $cwdCandidate) {
        return $cwdCandidate
    }
    return [System.IO.Path]::GetFullPath((Join-Path $BaseDir $InputPath))
}

function Normalize-ExeName {
    param([string]$ExePath)
    if ([string]::IsNullOrWhiteSpace($ExePath)) {
        return ''
    }
    $base = [System.IO.Path]::GetFileName($ExePath).ToLowerInvariant()
    if ($base.EndsWith('.exe')) {
        $base = $base.Substring(0, $base.Length - 4)
    }
    return $base
}

function Test-ProcessIdentityMatch {
    param($Record, $ProcObj, $CimObj)
    if ($null -eq $ProcObj) {
        return @{ Matched = $false; Reason = 'process not running' }
    }

    if ($null -ne $Record.create_time) {
        try {
            $actualFt = [int64]$ProcObj.StartTime.ToFileTimeUtc()
            $recordedFt = [int64]$Record.create_time
            # Allow <=2s (20,000,000 100ns ticks) tolerance for cross-API rounding while rejecting PID reuse.
            if ([Math]::Abs($actualFt - $recordedFt) -gt 20000000) {
                return @{
                    Matched = $false
                    Reason  = ("create_time mismatch (actual={0}, recorded={1}; PID reused)" -f $actualFt, $recordedFt)
                }
            }
        } catch {
            return @{
                Matched = $false
                Reason  = ("unable to read process creation time for PID {0}; refusing unverified kill" -f $ProcObj.Id)
            }
        }
    }

    $recExe = Normalize-ExeName -ExePath ([string]$Record.exe)
    $liveExe = ''
    if ($null -ne $CimObj -and -not [string]::IsNullOrWhiteSpace([string]$CimObj.ExecutablePath)) {
        $liveExe = Normalize-ExeName -ExePath ([string]$CimObj.ExecutablePath)
    } elseif (-not [string]::IsNullOrWhiteSpace([string]$ProcObj.ProcessName)) {
        $liveExe = Normalize-ExeName -ExePath ([string]$ProcObj.ProcessName)
    }
    if (-not [string]::IsNullOrWhiteSpace($recExe)) {
        if ([string]::IsNullOrWhiteSpace($liveExe) -or ($liveExe -ne $recExe)) {
            return @{
                Matched = $false
                Reason  = ("executable mismatch (live='{0}', recorded='{1}'; PID reused)" -f $liveExe, $recExe)
            }
        }
    }

    $cmdLine = ''
    if ($null -ne $CimObj -and -not [string]::IsNullOrWhiteSpace([string]$CimObj.CommandLine)) {
        $cmdLine = [string]$CimObj.CommandLine
    }
    if (-not [string]::IsNullOrWhiteSpace($cmdLine)) {
        $cmdLower = $cmdLine.ToLowerInvariant()
        if (($cmdLower -notlike '*ark_capture_agent*') -and ($cmdLower -notlike '*capture_agent*')) {
            return @{
                Matched = $false
                Reason  = ("command line does not reference capture-agent: {0}" -f $cmdLine)
            }
        }
    } else {
        return @{
            Matched = $false
            Reason  = ("command line unavailable for PID {0}; refusing unverified stop" -f $ProcObj.Id)
        }
    }

    return @{ Matched = $true; Reason = 'verified' }
}

function Remove-IfExists {
    param([string]$PathToRemove)
    if (-not [string]::IsNullOrWhiteSpace($PathToRemove) -and (Test-Path -LiteralPath $PathToRemove)) {
        try {
            Remove-Item -LiteralPath $PathToRemove -Force -ErrorAction SilentlyContinue
        } catch {
            # Best-effort cleanup
        }
    }
}

# Resolve PID file path
$resolvedPidFile = $null
if (-not [string]::IsNullOrWhiteSpace($PidFile)) {
    $resolvedPidFile = Resolve-AgentPath -InputPath $PidFile -BaseDir $scriptRoot
} else {
    if ([string]::IsNullOrWhiteSpace($Config)) {
        $configPath = Join-Path $scriptRoot 'config.ark-stacked.example.json'
    } else {
        $configPath = Resolve-AgentPath -InputPath $Config -BaseDir $scriptRoot
    }
    if (-not (Test-Path -LiteralPath $configPath)) {
        Write-Error "Config file not found: $configPath"
        exit 2
    }
    $cfgDir = Split-Path -Parent $configPath
    $cfgRaw = [System.IO.File]::ReadAllText($configPath, [Text.Encoding]::UTF8)
    $cfgObj = $cfgRaw | ConvertFrom-Json
    if ($null -ne $cfgObj.agent -and $cfgObj.agent.PSObject.Properties.Name -contains 'pid_file') {
        if ($null -eq $cfgObj.agent.pid_file) {
            Write-Error 'Config agent.pid_file is null; pass -PidFile explicitly.'
            exit 2
        }
        $rawPid = [string]$cfgObj.agent.pid_file
        if ([System.IO.Path]::IsPathRooted($rawPid)) {
            $resolvedPidFile = [System.IO.Path]::GetFullPath($rawPid)
        } else {
            $resolvedPidFile = [System.IO.Path]::GetFullPath((Join-Path $cfgDir $rawPid))
        }
    } else {
        $resolvedPidFile = [System.IO.Path]::GetFullPath((Join-Path $cfgDir 'logs\capture-agent.pid'))
    }
}

if (-not (Test-Path -LiteralPath $resolvedPidFile)) {
    Write-Output ("NOT_RUNNING: PID file not found ({0})" -f $resolvedPidFile)
    exit 0
}

$record = $null
try {
    $pidRaw = [System.IO.File]::ReadAllText($resolvedPidFile, [Text.Encoding]::UTF8)
    $record = $pidRaw | ConvertFrom-Json
} catch {
    Remove-IfExists -PathToRemove $resolvedPidFile
    Write-Output ("CLEANED_STALE: removed unreadable PID file ({0})" -f $resolvedPidFile)
    exit 0
}

if ($null -eq $record -or $null -eq $record.pid) {
    Remove-IfExists -PathToRemove $resolvedPidFile
    Write-Output ("CLEANED_STALE: removed invalid PID file ({0})" -f $resolvedPidFile)
    exit 0
}

$targetPid = [int]$record.pid
$stopFilePath = if (-not [string]::IsNullOrWhiteSpace([string]$record.stop_file)) {
    [string]$record.stop_file
} else {
    ($resolvedPidFile + '.stop')
}

$proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
if ($null -eq $proc) {
    Remove-IfExists -PathToRemove $resolvedPidFile
    Remove-IfExists -PathToRemove $stopFilePath
    Write-Output ("CLEANED_STALE: PID {0} is not running; removed stale PID file" -f $targetPid)
    exit 0
}

$cim = Get-CimInstance -ClassName Win32_Process -Filter ("ProcessId = {0}" -f $targetPid) -ErrorAction SilentlyContinue
$identity = Test-ProcessIdentityMatch -Record $record -ProcObj $proc -CimObj $cim
if (-not $identity.Matched) {
    Write-Error ("IDENTITY_MISMATCH: refusing to stop PID {0}: {1}" -f $targetPid, $identity.Reason)
    exit 1
}

# Send graceful stop signal via UTF-8 (no BOM) stop-flag file so restore-on-exit runs cleanly.
$stopDir = Split-Path -Parent $stopFilePath
if (-not [string]::IsNullOrWhiteSpace($stopDir) -and -not (Test-Path -LiteralPath $stopDir)) {
    [void](New-Item -ItemType Directory -Path $stopDir -Force)
}
$stopPayload = @{
    action       = 'stop'
    pid          = $targetPid
    create_time  = $record.create_time
    requested_at = (Get-Date).ToUniversalTime().ToString('o')
} | ConvertTo-Json -Depth 4
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($stopFilePath, $stopPayload + "`n", $utf8NoBom)

$watch = [Diagnostics.Stopwatch]::StartNew()
$timeoutMs = [Math]::Max(0, $TimeoutSeconds) * 1000
while ($watch.ElapsedMilliseconds -lt $timeoutMs) {
    $liveProc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if ($null -eq $liveProc) {
        Remove-IfExists -PathToRemove $resolvedPidFile
        Remove-IfExists -PathToRemove $stopFilePath
        Write-Output ("STOPPED_GRACEFULLY: capture-agent PID {0} exited cleanly in {1}ms" -f $targetPid, [int]$watch.ElapsedMilliseconds)
        exit 0
    }
    if ($null -ne $record.create_time) {
        try {
            $curFt = [int64]$liveProc.StartTime.ToFileTimeUtc()
            if ([Math]::Abs($curFt - [int64]$record.create_time) -gt 20000000) {
                Remove-IfExists -PathToRemove $resolvedPidFile
                Remove-IfExists -PathToRemove $stopFilePath
                Write-Output ("STOPPED_GRACEFULLY: capture-agent PID {0} exited (PID subsequently reused)" -f $targetPid)
                exit 0
            }
        } catch {
            # Continue polling until timeout
        }
    }
    Start-Sleep -Milliseconds 200
}

if (-not $Force) {
    Write-Error ("GRACEFUL_TIMEOUT: PID {0} did not exit within {1}s. Not calling Stop-Process without -Force to avoid bypassing --restore-on-exit." -f $targetPid, $TimeoutSeconds)
    exit 1
}

# Re-verify full process identity immediately prior to forced termination.
$finalProc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
if ($null -eq $finalProc) {
    Remove-IfExists -PathToRemove $resolvedPidFile
    Remove-IfExists -PathToRemove $stopFilePath
    Write-Output ("STOPPED_GRACEFULLY: capture-agent PID {0} exited before force escalation" -f $targetPid)
    exit 0
}
$finalCim = Get-CimInstance -ClassName Win32_Process -Filter ("ProcessId = {0}" -f $targetPid) -ErrorAction SilentlyContinue
$finalId = Test-ProcessIdentityMatch -Record $record -ProcObj $finalProc -CimObj $finalCim
if (-not $finalId.Matched) {
    Write-Error ("IDENTITY_MISMATCH: identity changed before force kill for PID {0}: {1}" -f $targetPid, $finalId.Reason)
    exit 1
}

Stop-Process -Id $targetPid -Force
Remove-IfExists -PathToRemove $resolvedPidFile
Remove-IfExists -PathToRemove $stopFilePath
Write-Output ("FORCE_KILLED: terminated verified capture-agent PID {0} after {1}s graceful timeout" -f $targetPid, $TimeoutSeconds)
exit 0
