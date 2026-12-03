param(
    [string]$Config = '',
    [switch]$DryRun,
    [switch]$Once,
    [switch]$RestoreOnExit,
    [switch]$Background,
    [switch]$NoHotReload,
    [ValidateSet('', 'DEBUG', 'INFO', 'WARNING', 'ERROR')][string]$LogLevel = '',
    [string]$PythonPath = ''
)
# Start the Samsung Ark Gen 2 capture-card window-layout microagent.
# Compatible with Windows PowerShell 5.1 (powershell.exe).

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$scriptRoot = $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($scriptRoot)) {
    $scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
}
$agentPy = Join-Path $scriptRoot 'ark_capture_agent.py'
if (-not (Test-Path -LiteralPath $agentPy)) {
    Write-Error "Missing agent entrypoint: $agentPy"
    exit 2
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

function Resolve-PythonExecutables {
    param([string]$ExplicitPath)
    $consolePy = $null
    $consoleExtra = @()
    $windowlessPy = $null

    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        if (-not (Test-Path -LiteralPath $ExplicitPath)) {
            throw "Specified -PythonPath does not exist: $ExplicitPath"
        }
        $consolePy = [System.IO.Path]::GetFullPath($ExplicitPath)
    } elseif (-not [string]::IsNullOrWhiteSpace($env:ARK_CAPTURE_PYTHON)) {
        if (-not (Test-Path -LiteralPath $env:ARK_CAPTURE_PYTHON)) {
            throw "ARK_CAPTURE_PYTHON does not exist: $($env:ARK_CAPTURE_PYTHON)"
        }
        $consolePy = [System.IO.Path]::GetFullPath($env:ARK_CAPTURE_PYTHON)
    } else {
        $pyCmd = Get-Command 'python.exe' -ErrorAction SilentlyContinue
        if ($pyCmd -and $pyCmd.Source) {
            $consolePy = $pyCmd.Source
        } else {
            $launcher = Get-Command 'py.exe' -ErrorAction SilentlyContinue
            if ($launcher -and $launcher.Source) {
                $consolePy = $launcher.Source
                $consoleExtra = @('-3')
            }
        }
    }

    if ([string]::IsNullOrWhiteSpace($consolePy)) {
        throw 'Python 3 executable not found on PATH. Pass -PythonPath or set ARK_CAPTURE_PYTHON.'
    }

    # Resolve pythonw.exe sibling (or from PATH) for background execution.
    $pyDir = Split-Path -Parent $consolePy
    $siblingPyw = Join-Path $pyDir 'pythonw.exe'
    if (Test-Path -LiteralPath $siblingPyw) {
        $windowlessPy = $siblingPyw
    } elseif ([System.IO.Path]::GetFileName($consolePy).ToLowerInvariant() -eq 'py.exe') {
        $siblingPyw = Join-Path $pyDir 'pyw.exe'
        if (Test-Path -LiteralPath $siblingPyw) {
            $windowlessPy = $siblingPyw
        }
    } else {
        $pywCmd = Get-Command 'pythonw.exe' -ErrorAction SilentlyContinue
        if ($pywCmd -and $pywCmd.Source) {
            $windowlessPy = $pywCmd.Source
        }
    }

    return @{
        ConsoleExe    = $consolePy
        ConsoleExtra  = $consoleExtra
        WindowlessExe = $windowlessPy
    }
}

function Test-AgentAlreadyRunning {
    param([string]$PidFilePath)
    if ([string]::IsNullOrWhiteSpace($PidFilePath) -or -not (Test-Path -LiteralPath $PidFilePath)) {
        return $null
    }
    try {
        $raw = [System.IO.File]::ReadAllText($PidFilePath, [Text.Encoding]::UTF8)
        $rec = $raw | ConvertFrom-Json
    } catch {
        return $null
    }
    if ($null -eq $rec -or $null -eq $rec.pid) {
        return $null
    }
    $targetPid = [int]$rec.pid
    $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if ($null -eq $proc) {
        return $null
    }
    $cim = Get-CimInstance -ClassName Win32_Process -Filter ("ProcessId = {0}" -f $targetPid) -ErrorAction SilentlyContinue
    if ($null -ne $rec.create_time) {
        try {
            $actualFt = [int64]$proc.StartTime.ToFileTimeUtc()
            $recordedFt = [int64]$rec.create_time
            if ([Math]::Abs($actualFt - $recordedFt) -gt 20000000) {
                return $null
            }
        } catch {
            return $null
        }
    }
    if ($null -ne $cim -and -not [string]::IsNullOrWhiteSpace($cim.CommandLine)) {
        $cmdLower = $cim.CommandLine.ToLowerInvariant()
        if (($cmdLower -notlike '*ark_capture_agent*') -and ($cmdLower -notlike '*capture_agent*')) {
            return $null
        }
    }
    return $rec
}

function Format-WindowsArgument {
    param([string]$Value)
    if ($Value -notmatch '[\s"]') {
        return $Value
    }
    $escaped = $Value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return ('"' + $escaped + '"')
}

if ([string]::IsNullOrWhiteSpace($Config)) {
    $configPath = Join-Path $scriptRoot 'config.ark-stacked.example.json'
} else {
    $configPath = Resolve-AgentPath -InputPath $Config -BaseDir $scriptRoot
}

if (-not (Test-Path -LiteralPath $configPath)) {
    Write-Error "Config file not found: $configPath"
    exit 2
}

$pyInfo = Resolve-PythonExecutables -ExplicitPath $PythonPath

# Pre-flight strict config validation before launching.
$validateArgs = @()
$validateArgs += $pyInfo.ConsoleExtra
$validateArgs += @($agentPy, '--validate-config', '--config', $configPath)
$valOutput = & $pyInfo.ConsoleExe @validateArgs 2>&1
$valRc = $LASTEXITCODE
if ($valRc -ne 0) {
    $valOutput | ForEach-Object { Write-Error $_ }
    exit $valRc
}

# Read configured PID file path for single-instance guard (unless DryRun or Once).
$cfgDir = Split-Path -Parent $configPath
$pidFilePath = Join-Path $cfgDir 'logs\capture-agent.pid'
try {
    $cfgObj = ([System.IO.File]::ReadAllText($configPath, [Text.Encoding]::UTF8)) | ConvertFrom-Json
    if ($null -ne $cfgObj.agent -and $cfgObj.agent.PSObject.Properties.Name -contains 'pid_file') {
        if ($null -eq $cfgObj.agent.pid_file) {
            $pidFilePath = $null
        } elseif ([System.IO.Path]::IsPathRooted([string]$cfgObj.agent.pid_file)) {
            $pidFilePath = [System.IO.Path]::GetFullPath([string]$cfgObj.agent.pid_file)
        } else {
            $pidFilePath = [System.IO.Path]::GetFullPath((Join-Path $cfgDir ([string]$cfgObj.agent.pid_file)))
        }
    }
} catch {
    # Validation above already passed; ignore optional fallback parse errors.
}

if (-not $DryRun -and -not $Once -and -not [string]::IsNullOrWhiteSpace($pidFilePath)) {
    $existing = Test-AgentAlreadyRunning -PidFilePath $pidFilePath
    if ($null -ne $existing) {
        Write-Error ("ALREADY_RUNNING: capture-agent PID {0} is already active (pid_file={1})" -f $existing.pid, $pidFilePath)
        exit 1
    }
}

$agentArgs = @($agentPy, '--config', $configPath)
if ($DryRun) { $agentArgs += '--dry-run' }
if ($Once) { $agentArgs += '--once' }
if ($RestoreOnExit) { $agentArgs += '--restore-on-exit' }
if ($NoHotReload) { $agentArgs += '--no-hot-reload' }
if (-not [string]::IsNullOrWhiteSpace($LogLevel)) { $agentArgs += @('--log-level', $LogLevel) }

if (-not $Background) {
    $runArgs = @()
    $runArgs += $pyInfo.ConsoleExtra
    $runArgs += $agentArgs
    & $pyInfo.ConsoleExe @runArgs
    exit $LASTEXITCODE
}

# Background launch: prefer pythonw.exe (windowless), fall back to hidden python.exe.
$bgExe = $pyInfo.ConsoleExe
$bgArgs = @()
if (-not [string]::IsNullOrWhiteSpace($pyInfo.WindowlessExe)) {
    $bgExe = $pyInfo.WindowlessExe
    if ([System.IO.Path]::GetFileName($bgExe).ToLowerInvariant() -eq 'pyw.exe') {
        $bgArgs += '-3'
    }
} else {
    $bgArgs += $pyInfo.ConsoleExtra
}
$bgArgs += $agentArgs

$argLine = ($bgArgs | ForEach-Object { Format-WindowsArgument -Value $_ }) -join ' '
$proc = Start-Process -FilePath $bgExe -ArgumentList $argLine -WorkingDirectory $scriptRoot -WindowStyle Hidden -PassThru

Start-Sleep -Milliseconds 500
if ($proc.HasExited) {
    Write-Error ("Capture agent exited prematurely in background (exit code {0}). Run foreground without -Background to inspect console output." -f $proc.ExitCode)
    if ($proc.ExitCode -ne 0) {
        exit $proc.ExitCode
    }
    exit 1
}

Write-Output ("STARTED capture-agent pid={0} exe={1} config={2}" -f $proc.Id, $bgExe, $configPath)
if (-not [string]::IsNullOrWhiteSpace($pidFilePath) -and -not $DryRun) {
    Write-Output ("PID file: {0}" -f $pidFilePath)
}
exit 0
