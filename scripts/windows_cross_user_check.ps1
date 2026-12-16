#Requires -Version 5.1
<#
.SYNOPSIS
    Real cross-user permission check for Amphi on Windows, with two temporary
    standard (non-administrator) local accounts.

.DESCRIPTION
    Windows counterpart of scripts/cross_user_check.sh. Run it from an elevated
    PowerShell on a disposable machine or VM (a GitHub windows-latest runner is
    fine). It:

      1. creates two temporary standard users, amphi_xu_owner and amphi_xu_other,
         with random passwords that are never printed;
      2. copies the given Python into C:\amphi-xu\python (user profiles are not
         readable by other accounts) and installs Amphi into C:\amphi-xu\venv;
      3. as amphi_xu_owner: starts the daemon and a disposable sleeping child;
      4. as amphi_xu_other: tries to list, read, append to, create in and delete
         from the owner's private state directory, read the owner's log, run
         amphi status/stop/start against the owner's config, terminate the
         owner's daemon, and suspend or kill the owner's child with
         `amphi isolate` using its own config;
      5. as amphi_xu_owner: checks that status, suspend, resume and stop still work;
      6. always removes both accounts, their profiles, their processes and
         C:\amphi-xu.

    Every check prints PASS or FAIL. The exit code is the number of failures
    (0 = all passed); 2 means a precondition failed before any check ran.
    Administrators and SYSTEM keep access by design; that is not tested here.

.EXAMPLE
    # elevated PowerShell, from the repository root
    powershell -ExecutionPolicy Bypass -File scripts\windows_cross_user_check.ps1 -Python (py -3.12 -c "import sys; print(sys.executable)")
#>
param(
    [Parameter(Mandatory = $true)][string]$Python,
    # Defaults to the repository that contains this script, resolved below:
    # Windows PowerShell 5.1 leaves $PSScriptRoot empty in parameter defaults.
    [string]$Repo = '',
    [string]$Root = 'C:\amphi-xu'
)

$ErrorActionPreference = 'Stop'
if (-not $Repo) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $Repo = Split-Path -Parent $scriptDir
}
if (-not (Test-Path -LiteralPath (Join-Path $Repo 'pyproject.toml'))) {
    Write-Output "precondition: $Repo is not the Amphi repository (no pyproject.toml)"
    exit 2
}
$Repo = (Resolve-Path -LiteralPath $Repo).Path
$Owner = 'amphi_xu_owner'
$Other = 'amphi_xu_other'

$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Output 'precondition: run this script from an elevated PowerShell'
    exit 2
}
if (Test-Path -LiteralPath $Root) {
    Write-Output "precondition: $Root already exists; refusing to reuse it"
    exit 2
}
foreach ($name in $Owner, $Other) {
    if (Get-LocalUser -Name $name -ErrorAction SilentlyContinue) {
        Write-Output "precondition: local user $name already exists; refusing to reuse it"
        exit 2
    }
}

function New-RandomPassword {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    # Upper, lower, digit and symbol so the local password policy accepts it.
    return 'Aa1!' + [Convert]::ToBase64String($bytes)
}

function Grant-Path([string]$Path, [string]$Account, [string]$Rights) {
    $out = icacls $Path /grant "${Account}:$Rights"
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on ${Path}: $out" }
}

$credentials = @{}
$script:failures = 0

function Invoke-As([string]$User, [string]$Script, [string[]]$Arguments) {
    $argList = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $Script) + $Arguments
    $proc = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -ArgumentList $argList -Credential $credentials[$User] -LoadUserProfile `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru
    # Not -Wait: in Windows PowerShell it also waits for descendants, and the
    # owner's daemon and child keep running on purpose.
    if (-not $proc.WaitForExit(300000)) { throw "$Script as $User did not finish in 5 minutes" }
    return $proc.ExitCode
}

function Read-Results([string]$File) {
    if (-not (Test-Path -LiteralPath $File)) {
        Write-Output "FAIL  no results were written to $File"
        $script:failures++
        return
    }
    foreach ($line in Get-Content -LiteralPath $File) {
        Write-Output $line
        if ($line.StartsWith('FAIL')) { $script:failures++ }
    }
}

# --- per-user check scripts (run with Start-Process -Credential) ----------------

$ownerStart = @'
param([string]$Root)
$ErrorActionPreference = 'Continue'
$amphi = "$Root\venv\Scripts\amphi.exe"
$out = "$Root\results\owner-start.txt"
& $amphi start --config "$Root\owner\amphi.yaml" *> "$Root\results\owner-start.log"
if ($LASTEXITCODE -eq 0) { "PASS  owner: amphi start" | Add-Content $out } else { "FAIL  owner: amphi start exit $LASTEXITCODE" | Add-Content $out }
$child = Start-Process -FilePath "$Root\python\python.exe" -ArgumentList '-c', '"import time; time.sleep(600)"' -WindowStyle Hidden -PassThru
Set-Content -LiteralPath "$Root\shared\child.pid" -Value $child.Id
$meta = Get-Content -Raw -LiteralPath "$Root\owner\state\daemon.json" | ConvertFrom-Json
Set-Content -LiteralPath "$Root\shared\daemon.pid" -Value $meta.pid
'@

$otherChecks = @'
param([string]$Root)
$ErrorActionPreference = 'Continue'
$amphi = "$Root\venv\Scripts\amphi.exe"
$state = "$Root\owner\state"
$out = "$Root\results\other.txt"
function Expect-Denied([string]$Label, [scriptblock]$Action) {
    try {
        & $Action | Out-Null
        "FAIL  other: $Label was allowed" | Add-Content $out
    } catch [System.UnauthorizedAccessException] {
        "PASS  other: $Label denied" | Add-Content $out
    } catch {
        if ($_.Exception -is [System.UnauthorizedAccessException] -or
            $_.FullyQualifiedErrorId -match 'UnauthorizedAccess|AccessDenied|PermissionDenied') {
            "PASS  other: $Label denied" | Add-Content $out
        } else {
            "FAIL  other: $Label failed for another reason: $($_.Exception.GetType().Name): $($_.Exception.Message)" | Add-Content $out
        }
    }
}
function Expect-Exit([string]$Label, [int[]]$Codes, [string[]]$Arguments) {
    $text = & $amphi @Arguments 2>&1 | Out-String
    $code = $LASTEXITCODE
    $line = ($text -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
    if ($Codes -contains $code) { "PASS  other: $Label refused (exit $code): $line" | Add-Content $out }
    else { "FAIL  other: $Label exit $code (expected $($Codes -join '/')): $line" | Add-Content $out }
}
$daemonPid = [int](Get-Content "$Root\shared\daemon.pid")
$childPid = [int](Get-Content "$Root\shared\child.pid")

Expect-Denied 'list state dir' { Get-ChildItem -LiteralPath $state -Force -ErrorAction Stop }
Expect-Denied 'read daemon.json' { [IO.File]::ReadAllText("$state\daemon.json") }
Expect-Denied 'read amphi.lock' { [IO.File]::OpenRead("$state\amphi.lock").Dispose() }
Expect-Denied 'append daemon.err.log' { [IO.File]::AppendAllText("$state\daemon.err.log", 'x') }
Expect-Denied 'create file in state dir' { [IO.File]::WriteAllText("$state\planted", 'x') }
Expect-Denied 'delete daemon.json' { [IO.File]::Delete("$state\daemon.json") }
Expect-Denied 'read owner event log' { [IO.File]::ReadAllText("$Root\owner\logs\amphi.jsonl") }
Expect-Denied 'read owner audit log' { [IO.File]::ReadAllText("$Root\owner\logs\audit.jsonl") }
Expect-Exit 'amphi status on owner config' @(2) @('status', '--config', "$Root\owner\amphi.yaml")
Expect-Exit 'amphi stop on owner config' @(2) @('stop', '--config', "$Root\owner\amphi.yaml")
Expect-Exit 'amphi start on owner config' @(2) @('start', '--config', "$Root\owner\amphi.yaml")
Expect-Denied 'terminate owner daemon' { Stop-Process -Id $daemonPid -Force -ErrorAction Stop }
Expect-Exit 'amphi isolate suspend owner child' @(1) @('isolate', "$childPid", '--action', 'suspend', '--reason', 'xu-check', '--config', "$Root\other\amphi.yaml")
Expect-Exit 'amphi isolate kill owner child' @(1) @('isolate', "$childPid", '--action', 'kill', '--yes', '--reason', 'xu-check', '--config', "$Root\other\amphi.yaml")
$audit = Get-Content -LiteralPath "$Root\other\logs\audit.jsonl" -ErrorAction SilentlyContinue | ForEach-Object { $_ | ConvertFrom-Json }
$denied = @($audit | Where-Object { $_.event -eq 'containment_access_denied' -and $_.target_pid -eq $childPid })
if ($denied.Count -ge 2) { "PASS  other: both denials audited as containment_access_denied" | Add-Content $out }
else { "FAIL  other: expected 2 containment_access_denied audit records, found $($denied.Count)" | Add-Content $out }
'@

$ownerAfter = @'
param([string]$Root)
$ErrorActionPreference = 'Continue'
$amphi = "$Root\venv\Scripts\amphi.exe"
$cfg = "$Root\owner\amphi.yaml"
$out = "$Root\results\owner-after.txt"
$childPid = [int](Get-Content "$Root\shared\child.pid")
function Check([string]$Label, [bool]$Ok) { if ($Ok) { "PASS  owner: $Label" | Add-Content $out } else { "FAIL  owner: $Label" | Add-Content $out } }
$status = & $amphi status --config $cfg 2>&1 | Out-String
Check 'status still running' ($LASTEXITCODE -eq 0 -and $status -match 'daemon: running')
& $amphi isolate $childPid --action suspend --reason xu-check --config $cfg *> $null
Check 'suspend own child' ($LASTEXITCODE -eq 0)
& $amphi isolate $childPid --action resume --reason xu-check --config $cfg *> $null
Check 'resume own child' ($LASTEXITCODE -eq 0)
& $amphi stop --config $cfg *> $null
Check 'stop own daemon' ($LASTEXITCODE -eq 0)
$status = & $amphi status --config $cfg 2>&1 | Out-String
Check 'status stopped after stop' ($status -match 'daemon: stopped')
Stop-Process -Id $childPid -Force -ErrorAction SilentlyContinue
'@

$userSids = @()
try {
    New-Item -ItemType Directory -Path $Root, "$Root\results", "$Root\shared", "$Root\owner", "$Root\other", "$Root\checks" | Out-Null

    Write-Output "== creating temporary standard users $Owner and $Other"
    foreach ($name in $Owner, $Other) {
        $secure = ConvertTo-SecureString (New-RandomPassword) -AsPlainText -Force
        New-LocalUser -Name $name -Password $secure -AccountNeverExpires -PasswordNeverExpires `
            -Description 'temporary Amphi cross-user check' | Out-Null
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $name  # Users, not Administrators
        $credentials[$name] = New-Object System.Management.Automation.PSCredential (".\$name", $secure)
        $userSids += (Get-LocalUser -Name $name).SID.Value
    }

    Write-Output "== installing Amphi into $Root\venv"
    $prefix = & $Python -c "import sys; print(sys.base_prefix)"
    Copy-Item -Recurse -LiteralPath $prefix -Destination "$Root\python"
    & "$Root\python\python.exe" -m venv "$Root\venv"
    if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
    & "$Root\venv\Scripts\python.exe" -m pip install --quiet $Repo
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

    $config = @"
monitor:
  interval_seconds: 1
daemon:
  state_dir: state
logging:
  file: logs/amphi.jsonl
  audit_file: logs/audit.jsonl
"@
    Set-Content -LiteralPath "$Root\owner\amphi.yaml" -Value $config -Encoding UTF8
    Set-Content -LiteralPath "$Root\other\amphi.yaml" -Value $config -Encoding UTF8
    Set-Content -LiteralPath "$Root\checks\owner-start.ps1" -Value $ownerStart -Encoding UTF8
    Set-Content -LiteralPath "$Root\checks\other.ps1" -Value $otherChecks -Encoding UTF8
    Set-Content -LiteralPath "$Root\checks\owner-after.ps1" -Value $ownerAfter -Encoding UTF8

    # Each account can write only where it must. The state and log directories
    # do not exist yet: amphi creates them with its own private DACL.
    Grant-Path "$Root\owner" $Owner '(OI)(CI)M'
    Grant-Path "$Root\owner" $Other '(RX)'                 # traverse to the state dir only
    Grant-Path "$Root\owner\amphi.yaml" $Other '(R)'       # so status/stop/start reach the state check
    Grant-Path "$Root\other" $Other '(OI)(CI)M'
    Grant-Path "$Root\results" $Owner '(OI)(CI)M'
    Grant-Path "$Root\results" $Other '(OI)(CI)M'
    Grant-Path "$Root\shared" $Owner '(OI)(CI)M'
    Grant-Path "$Root\shared" $Other '(OI)(CI)RX'

    Write-Output "== as ${Owner}: start the daemon and a disposable child"
    Invoke-As $Owner "$Root\checks\owner-start.ps1" @('-Root', $Root) | Out-Null
    Read-Results "$Root\results\owner-start.txt"

    Write-Output "== as ${Other}: try to reach the owner's state, logs, daemon and child"
    Invoke-As $Other "$Root\checks\other.ps1" @('-Root', $Root) | Out-Null
    Read-Results "$Root\results\other.txt"

    Write-Output "== as ${Owner}: everything still works for the owner"
    Invoke-As $Owner "$Root\checks\owner-after.ps1" @('-Root', $Root) | Out-Null
    Read-Results "$Root\results\owner-after.txt"

    Write-Output "== ACL of the owner's state directory"
    icacls "$Root\owner\state"
}
catch {
    Write-Output "FAIL  setup error: $($_.Exception.Message)"
    $script:failures++
}
finally {
    Write-Output '== cleanup'
    foreach ($sid in $userSids) {
        Get-CimInstance Win32_Process | ForEach-Object {
            $ownerInfo = Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid -ErrorAction SilentlyContinue
            if ($ownerInfo -and $ownerInfo.Sid -eq $sid) { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        }
    }
    Start-Sleep -Seconds 2
    foreach ($name in $Owner, $Other) { Remove-LocalUser -Name $name -ErrorAction SilentlyContinue }
    foreach ($sid in $userSids) {
        Get-CimInstance Win32_UserProfile | Where-Object { $_.SID -eq $sid } | Remove-CimInstance -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $Root) {
        takeown /F $Root /R /A /D Y | Out-Null
        icacls $Root /reset /T /C /Q | Out-Null
        Remove-Item -LiteralPath $Root -Recurse -Force -ErrorAction SilentlyContinue
    }
    foreach ($name in $Owner, $Other) {
        if (Get-LocalUser -Name $name -ErrorAction SilentlyContinue) { Write-Output "WARNING: could not remove user $name" }
    }
    if (Test-Path -LiteralPath $Root) { Write-Output "WARNING: could not remove $Root" }
}

Write-Output "== failures: $script:failures"
exit $script:failures
