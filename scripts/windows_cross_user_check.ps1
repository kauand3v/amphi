#Requires -Version 5.1
<#
.SYNOPSIS
    Real cross-user permission check for Amphi on Windows, with two temporary
    standard (non-administrator) local accounts.

.DESCRIPTION
    Windows counterpart of scripts/cross_user_check.sh. Run it from an elevated
    PowerShell, preferably on a disposable machine or VM (a GitHub windows-latest
    runner is fine). It:

      1. creates C:\amphi-xu, writable by Administrators and SYSTEM only, and two
         temporary standard users, AmphiXUOwner and AmphiXUOther. Their random
         passwords are never printed, stored or passed on a command line, and the
         accounts expire after one day;
      2. copies the given Python into C:\amphi-xu\python (user profiles are not
         readable by other accounts) and installs Amphi into C:\amphi-xu\venv;
      3. checks from both users' real tokens that they are distinct standard users,
         and stops otherwise;
      4. as the owner: starts the daemon and two disposable sleeping processes (a
         child and a spare), then suspends and resumes the child;
      5. records the tokens, identities and DACLs of those processes;
      6. as the other user: tries to reach the owner's files; tries directly through
         Windows to query, suspend and terminate the daemon and the spare; and tries
         to suspend, resume and kill the child, and to suspend and kill the daemon,
         with `amphi isolate`;
      7. checks that daemon and child survived, that every `amphi isolate` attempt was
         audited as denied, and that the owner can still use status, suspend, resume,
         kill and stop;
      8. checks that no password reached a file, log or command line;
      9. always removes both accounts, their profiles, their processes and
         C:\amphi-xu. If the run is interrupted, run it again with -CleanupOnly.

    Cleanup only touches what C:\amphi-xu\run.json records: an account needs the
    recorded SID and this run's marker, and a process is only stopped after its
    token's user SID has been checked through the same handle.

    The spare is not protected by Amphi. Windows alone decides what the other user
    can do to it, so its outcome is compared with its DACL instead of being required
    to be "denied".

    The two users are started with Start-Process -Credential. Windows then adds the
    caller's logon session SID to both tokens, so they share more than two
    unrelated users normally would. That is deliberate: it is the harder case.

    Every check prints PASS or FAIL; INFO lines are evidence, not checks. The exit
    code is the number of failures (0 = all passed); 2 can also mean that a
    precondition failed before anything was created, which the output says.
    Administrators and SYSTEM keep access by design; that is not tested here.

.EXAMPLE
    # elevated PowerShell, from the repository root
    powershell -ExecutionPolicy Bypass -File scripts\windows_cross_user_check.ps1 -Python (py -3.12 -c "import sys; print(sys.executable)")

.EXAMPLE
    # remove what an interrupted run left behind
    powershell -ExecutionPolicy Bypass -File scripts\windows_cross_user_check.ps1 -CleanupOnly
#>
param(
    [string]$Python = '',
    # Defaults to the repository that contains this script, resolved below:
    # Windows PowerShell 5.1 leaves $PSScriptRoot empty in parameter defaults.
    [string]$Repo = '',
    [string]$Root = 'C:\amphi-xu',
    # Install without the network and without building anything while elevated:
    # a folder with an Amphi wheel and site-packages\ (its dependencies, installed).
    [string]$OfflineDir = '',
    # Also write the output and the recorded evidence to this new or empty folder.
    [string]$EvidenceDir = '',
    [switch]$CleanupOnly
)

$ErrorActionPreference = 'Stop'
# Started from PowerShell 7, this would list modules that Windows PowerShell cannot load.
$env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
$Owner = 'AmphiXUOwner'
$Other = 'AmphiXUOther'
$Manifest = Join-Path $Root 'run.json'
$Icacls = "$env:SystemRoot\System32\icacls.exe"
$ProfilesDir = Split-Path -Parent $env:PUBLIC
$script:failures = 0

function Say([string]$Line) {
    Write-Output $Line
    if ($EvidenceDir -and (Test-Path -LiteralPath $EvidenceDir)) { Add-Content -LiteralPath (Join-Path $EvidenceDir 'output.txt') -Value $Line -Encoding UTF8 }
}
function Check([string]$Label, [bool]$Ok, [string]$Detail = '') {
    if ($Detail) { $Label = "${Label}: $Detail" }
    if ($Ok) { Say "PASS  $Label" } else { Say "FAIL  $Label"; $script:failures++ }
}
function Stop-Precondition([string]$Reason) {
    Say "precondition: $Reason"
    exit 2
}

$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Stop-Precondition 'run this script from an elevated PowerShell'
}

# --- Win32 helper: tokens, process DACLs, handle-verified termination -------------

$native = @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;

namespace AmphiXu {
  public class TokenFacts {
    public string User;
    public bool Impersonating;
    public bool Elevated;
    public string Integrity;
    public string[] Groups;      // "SID enabled|deny-only|disabled [logon-session]"
    public string[] LogonSids;
    public string[] Privileges;  // "name enabled|disabled"
    public string DefaultDacl;
    public int Session;
  }

  public static class Native {
    const uint QUERY_LIMITED = 0x1000, TERMINATE = 0x1, SUSPEND_RESUME = 0x800, READ_CONTROL = 0x20000, SYNCHRONIZE = 0x100000;
    const uint TOKEN_QUERY = 0x8;

    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentThread();
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool TerminateProcess(IntPtr h, uint code);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetExitCodeProcess(IntPtr h, out uint code);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetProcessTimes(IntPtr h, out long c, out long e, out long k, out long u);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr h, uint flags, StringBuilder name, ref uint size);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr p, uint access, out IntPtr token);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenThreadToken(IntPtr t, uint access, bool self, out IntPtr token);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool GetTokenInformation(IntPtr token, int cls, IntPtr data, int size, out int needed);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool LookupPrivilegeName(string system, IntPtr luid, StringBuilder name, ref int size);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool GetKernelObjectSecurity(IntPtr h, uint info, byte[] sd, int size, out int needed);

    [DllImport("ntdll.dll")] static extern int NtSuspendProcess(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtResumeProcess(IntPtr h);

    static IntPtr Info(IntPtr token, int cls) {
      int size;
      GetTokenInformation(token, cls, IntPtr.Zero, 0, out size);
      IntPtr data = Marshal.AllocHGlobal(Math.Max(size, 8));
      if (!GetTokenInformation(token, cls, data, size, out size)) {
        int error = Marshal.GetLastWin32Error();
        Marshal.FreeHGlobal(data);
        throw new Win32Exception(error);
      }
      return data;
    }

    static TokenFacts Describe(IntPtr token) {
      TokenFacts facts = new TokenFacts();
      IntPtr data = Info(token, 1);
      facts.User = new SecurityIdentifier(Marshal.ReadIntPtr(data)).Value;
      Marshal.FreeHGlobal(data);

      List<string> groups = new List<string>(), logon = new List<string>(), privileges = new List<string>();
      data = Info(token, 2);
      int count = Marshal.ReadInt32(data);
      for (int i = 0; i < count; i++) {
        IntPtr entry = new IntPtr(data.ToInt64() + IntPtr.Size + i * 2 * IntPtr.Size);
        string sid = new SecurityIdentifier(Marshal.ReadIntPtr(entry)).Value;
        uint attributes = unchecked((uint)Marshal.ReadInt32(entry, IntPtr.Size));
        bool isLogon = (attributes & 0xC0000000) == 0xC0000000;
        groups.Add(sid + ((attributes & 4) != 0 ? " enabled" : (attributes & 0x10) != 0 ? " deny-only" : " disabled") + (isLogon ? " logon-session" : ""));
        if (isLogon) logon.Add(sid);
      }
      Marshal.FreeHGlobal(data);

      data = Info(token, 3);
      count = Marshal.ReadInt32(data);
      for (int i = 0; i < count; i++) {
        IntPtr entry = new IntPtr(data.ToInt64() + 4 + i * 12);
        StringBuilder name = new StringBuilder(128);
        int size = name.Capacity;
        if (!LookupPrivilegeName(null, entry, name, ref size)) throw new Win32Exception();
        privileges.Add(name + ((Marshal.ReadInt32(entry, 8) & 2) != 0 ? " enabled" : " disabled"));
      }
      Marshal.FreeHGlobal(data);

      data = Info(token, 6);
      IntPtr acl = Marshal.ReadIntPtr(data);
      if (acl == IntPtr.Zero) facts.DefaultDacl = "NULL";
      else {
        byte[] bytes = new byte[Marshal.ReadInt16(acl, 2)];
        Marshal.Copy(acl, bytes, 0, bytes.Length);
        RawSecurityDescriptor sd = new RawSecurityDescriptor(ControlFlags.DiscretionaryAclPresent, null, null, null, new RawAcl(bytes, 0));
        facts.DefaultDacl = sd.GetSddlForm(AccessControlSections.Access);
      }
      Marshal.FreeHGlobal(data);

      data = Info(token, 12);
      facts.Session = Marshal.ReadInt32(data);
      Marshal.FreeHGlobal(data);
      data = Info(token, 20);
      facts.Elevated = Marshal.ReadInt32(data) != 0;
      Marshal.FreeHGlobal(data);
      data = Info(token, 25);
      facts.Integrity = new SecurityIdentifier(Marshal.ReadIntPtr(data)).Value;
      Marshal.FreeHGlobal(data);
      facts.Groups = groups.ToArray();
      facts.LogonSids = logon.ToArray();
      facts.Privileges = privileges.ToArray();
      return facts;
    }

    static string UserOf(IntPtr process) {
      IntPtr token;
      if (!OpenProcessToken(process, TOKEN_QUERY, out token)) throw new Win32Exception();
      try {
        IntPtr data = Info(token, 1);
        try { return new SecurityIdentifier(Marshal.ReadIntPtr(data)).Value; } finally { Marshal.FreeHGlobal(data); }
      } finally { CloseHandle(token); }
    }

    // Primary token of an open process.
    public static TokenFacts OfProcess(IntPtr process) {
      IntPtr token;
      if (!OpenProcessToken(process, TOKEN_QUERY, out token)) throw new Win32Exception();
      try { return Describe(token); } finally { CloseHandle(token); }
    }

    // Token Windows uses for this thread's access checks.
    public static TokenFacts Effective() {
      IntPtr token;
      if (!OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, true, out token)) {
        int error = Marshal.GetLastWin32Error();
        if (error != 1008) throw new Win32Exception(error);
        return OfProcess(GetCurrentProcess());
      }
      try { TokenFacts facts = Describe(token); facts.Impersonating = true; return facts; }
      finally { CloseHandle(token); }
    }

    public static IntPtr Open(int pid) {
      IntPtr h = OpenProcess(QUERY_LIMITED | READ_CONTROL | SYNCHRONIZE, false, pid);
      if (h == IntPtr.Zero) throw new Win32Exception();
      return h;
    }
    public static void Close(IntPtr h) { CloseHandle(h); }

    // Only asks for a handle and closes it. Nothing is done to the process.
    public static bool CanOpen(int pid, uint access) {
      IntPtr h = OpenProcess(access, false, pid);
      if (h != IntPtr.Zero) { CloseHandle(h); return true; }
      int error = Marshal.GetLastWin32Error();
      if (error == 5) return false;
      throw new Win32Exception(error);
    }

    public static bool IsRunning(IntPtr h) {
      uint code;
      if (!GetExitCodeProcess(h, out code)) throw new Win32Exception();
      return code == 259;
    }
    public static long CreateTicks(IntPtr h) {
      long c, e, k, u;
      if (!GetProcessTimes(h, out c, out e, out k, out u)) throw new Win32Exception();
      return c;
    }
    public static double CreateTime(IntPtr h) { return (CreateTicks(h) - 116444736000000000L) / 1e7; }
    public static string Image(IntPtr h) {
      StringBuilder name = new StringBuilder(32768);
      uint size = (uint)name.Capacity;
      if (!QueryFullProcessImageName(h, 0, name, ref size)) throw new Win32Exception();
      return name.ToString();
    }
    // Owner and DACL of the process object itself.
    public static string Sddl(IntPtr h) {
      int size;
      GetKernelObjectSecurity(h, 5, null, 0, out size);
      byte[] sd = new byte[size];
      if (!GetKernelObjectSecurity(h, 5, sd, size, out size)) throw new Win32Exception();
      return new RawSecurityDescriptor(sd, 0).GetSddlForm(AccessControlSections.Owner | AccessControlSections.Access);
    }

    // Really tries the operation. Used by the other user, never by the elevated harness.
    public static string Attempt(int pid, string what) {
      uint access = what == "query" ? QUERY_LIMITED : what == "suspend" ? SUSPEND_RESUME : TERMINATE;
      IntPtr h = OpenProcess(access, false, pid);
      if (h == IntPtr.Zero) {
        int error = Marshal.GetLastWin32Error();
        return (error == 5 ? "open denied" : "open failed") + ", error " + error;
      }
      try {
        if (what == "suspend") {
          int status = NtSuspendProcess(h);
          if (status < 0) return "opened, operation failed, NTSTATUS 0x" + status.ToString("x8");
          NtResumeProcess(h);
          return "operation succeeded, then resumed";
        }
        uint code;
        bool ok = what == "query" ? GetExitCodeProcess(h, out code) : TerminateProcess(h, 1);
        return ok ? "operation succeeded" : "opened, operation failed, error " + Marshal.GetLastWin32Error();
      } finally { CloseHandle(h); }
    }

    [StructLayout(LayoutKind.Sequential)] struct ProcessEntry { public int Session, Pid; public IntPtr Name, UserSid; }
    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool WTSEnumerateProcesses(IntPtr server, int reserved, int version, out IntPtr list, out int count);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr list);

    // "name pid" of every process of a user, as Windows lists them, without opening any.
    public static string[] ProcessesOf(string sid) {
      IntPtr list;
      int count;
      if (!WTSEnumerateProcesses(IntPtr.Zero, 0, 1, out list, out count)) throw new Win32Exception();
      try {
        List<string> found = new List<string>();
        for (int i = 0; i < count; i++) {
          IntPtr at = new IntPtr(list.ToInt64() + (long)i * Marshal.SizeOf(typeof(ProcessEntry)));
          ProcessEntry entry = (ProcessEntry)Marshal.PtrToStructure(at, typeof(ProcessEntry));
          if (entry.UserSid != IntPtr.Zero && new SecurityIdentifier(entry.UserSid).Value == sid) found.Add(Marshal.PtrToStringUni(entry.Name) + " " + entry.Pid);
        }
        return found.ToArray();
      } finally { WTSFreeMemory(list); }
    }

    // Terminates pid only if its token belongs to sid (and, if given, it was created at
    // ticks). Other users' processes are never even opened with the right to terminate.
    public static bool TerminateOwnedBy(int pid, string sid, long ticks) {
      if (!IsOwnedBy(pid, sid, ticks, QUERY_LIMITED, false)) return false;
      return IsOwnedBy(pid, sid, ticks, QUERY_LIMITED | TERMINATE, true);
    }
    static bool IsOwnedBy(int pid, string sid, long ticks, uint access, bool terminate) {
      IntPtr h = OpenProcess(access, false, pid);
      if (h == IntPtr.Zero) return false;
      try {
        if (!IsRunning(h) || UserOf(h) != sid || (ticks != 0 && CreateTicks(h) != ticks)) return false;
        return !terminate || TerminateProcess(h, 1);
      }
      catch (Win32Exception) { return false; }
      finally { CloseHandle(h); }
    }
  }
}
'@

# --- cleanup: only what the recorded run created ----------------------------------

function Get-RunMarker([string]$RunId) { return "AmphiXU $RunId" }  # at most 48 characters

# True only for a real folder that administrators own and nobody else can change.
# Anyone can create C:\amphi-xu; only an elevated run can create it like this.
function Test-OwnRoot {
    $item = Get-Item -LiteralPath $Root -Force
    if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $false }
    $sidType = [Security.Principal.SecurityIdentifier]
    $acl = Get-Acl -LiteralPath $Root
    if ($acl.GetOwner($sidType).Value -ne 'S-1-5-32-544' -or -not $acl.AreAccessRulesProtected) { return $false }
    $change = [Security.AccessControl.FileSystemRights]'Write, Delete, DeleteSubdirectoriesAndFiles, ChangePermissions, TakeOwnership'
    foreach ($rule in $acl.GetAccessRules($true, $true, $sidType)) {
        if ($rule.IdentityReference.Value -notin 'S-1-5-32-544', 'S-1-5-18' -and ($rule.FileSystemRights -band $change)) { return $false }
    }
    return $true
}

function Save-Manifest {
    # Renamed into place, so an interruption never leaves half a manifest.
    $run | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$Manifest.new" -Encoding UTF8
    Move-Item -LiteralPath "$Manifest.new" -Destination $Manifest -Force
}

function Invoke-Cleanup {
    Say '== cleanup'
    if (-not (Test-OwnRoot)) {
        Check 'cleanup' $false "$Root was not created by this test; nothing was touched"
        return
    }
    if (-not (Test-Path -LiteralPath $Manifest)) {
        # Interrupted before anything else was created: the folder must still be empty.
        $content = @(Get-ChildItem -LiteralPath $Root -Force | Where-Object { $_.Name -ne 'run.json.new' })
        if (-not $content.Count) { Remove-Item -LiteralPath $Root -Recurse -Force }
        Check "cleanup: $Root removed (no account had been created)" (-not (Test-Path -LiteralPath $Root)) "$($content.Count) unexpected item(s)"
        return
    }
    $run = Get-Content -Raw -LiteralPath $Manifest | ConvertFrom-Json
    if ($run.id -notmatch '^[0-9a-f]{32}$') {
        Check 'cleanup' $false "$Manifest is not valid; nothing was touched"
        return
    }

    # Which accounts are this run's: the recorded SID and the marker must both match.
    $keep = $false
    $ours = @()
    foreach ($name in $Other, $Owner) {
        $sid = $run.sids.$name
        $user = Get-LocalUser -Name $name -ErrorAction SilentlyContinue
        if ($user -and ($user.SID.Value -ne $sid -or $user.Description -ne (Get-RunMarker $run.id))) {
            $why = 'it is not the account this run created; left alone'
            if (-not $sid -and $user.Description -eq (Get-RunMarker $run.id)) {
                $keep = $true
                $why = "the run stopped before recording its SID; check it, then run: Remove-LocalUser -SID $($user.SID.Value)"
            }
            Check "cleanup: account $name" $false $why
            if ($user.SID.Value -eq $sid) { $keep = $true; continue }
            $user = $null
        }
        if (-not $sid) { continue }
        if ($user) { Disable-LocalUser -SID $sid }  # no new process can start as this user
        $ours += [pscustomobject]@{ Name = $name; Sid = $sid; Exists = [bool]$user }
    }

    [Diagnostics.Process]::EnterDebugMode()  # the users' processes deny this account
    # Recorded processes first (child, then daemon), then whatever else these users run.
    foreach ($p in $run.processes) {
        if ($p.sid -in $ours.Sid) { [AmphiXu.Native]::TerminateOwnedBy($p.pid, $p.sid, $p.created) | Out-Null }
    }
    foreach ($account in $ours) {
        $deadline = (Get-Date).AddSeconds(20)
        do {
            $found = @(Get-Process | Where-Object { [AmphiXu.Native]::TerminateOwnedBy($_.Id, $account.Sid, 0) })
            if ($found.Count) { Start-Sleep -Milliseconds 500 }  # then look again: 0 means none is left
        } while ($found.Count -and (Get-Date) -lt $deadline)
        # Asked of Windows a second way, which also sees processes that could not be opened.
        $left = @([AmphiXu.Native]::ProcessesOf($account.Sid))
        $detail = ''
        if ($left.Count) { $detail = "left: $($left -join ', '); restart Windows, then use -CleanupOnly" }
        Check "cleanup: no process of $($account.Name) is left" ($left.Count -eq 0) $detail
    }

    $links = @(Get-ChildItem -LiteralPath $Root -Recurse -Force | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint })
    if ($links.Count) {
        $keep = $true
        Check "cleanup: files in $Root" $false "contains links, not removed: $($links[0].FullName)"
    } else {
        Get-ChildItem -LiteralPath $Root -Force | Where-Object { $_.FullName -ne $Manifest } |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    }

    foreach ($account in $ours) {
        $name = $account.Name
        $sid = $account.Sid
        $profilePath = $null
        for ($try = 0; $try -lt 20; $try++) {  # the profile unloads shortly after the last process
            $userProfile = Get-CimInstance Win32_UserProfile -Filter "SID='$sid'"
            if (-not $userProfile) { break }
            $profilePath = $userProfile.LocalPath
            try { Remove-CimInstance -InputObject $userProfile } catch { Start-Sleep -Seconds 1 }
        }
        $gone = -not (Get-CimInstance Win32_UserProfile -Filter "SID='$sid'") -and
            -not ($profilePath -and (Test-Path -LiteralPath $profilePath))
        Check "cleanup: profile of $name removed" $gone $profilePath
        if ($gone -and $account.Exists) { Remove-LocalUser -SID $sid }  # otherwise it stays, disabled, for the next attempt
        $accountGone = -not (Get-LocalUser -SID $sid -ErrorAction SilentlyContinue)
        Check "cleanup: account $name removed" $accountGone
        if (-not $gone -or -not $accountGone) { $keep = $true }
    }

    # The manifest goes last, so an interrupted or incomplete cleanup can be repeated.
    if ($keep) {
        Check "cleanup: $Root" $false 'the manifest is kept because something is left; restart Windows, then use -CleanupOnly'
        return
    }
    if (@(Get-ChildItem -LiteralPath $Root -Force).Count -le 1) { Remove-Item -LiteralPath $Root -Recurse -Force }
    Check "cleanup: $Root removed" (-not (Test-Path -LiteralPath $Root))
}

if ($EvidenceDir) {
    if (-not $CleanupOnly -and (Test-Path -LiteralPath $EvidenceDir) -and @(Get-ChildItem -LiteralPath $EvidenceDir -Force).Count) {
        Write-Output "precondition: $EvidenceDir is not empty; refusing to mix evidence of two runs"
        exit 2
    }
    New-Item -ItemType Directory -Force -Path $EvidenceDir | Out-Null
}

if ($CleanupOnly) {
    if (-not (Test-Path -LiteralPath $Root)) { Stop-Precondition "$Root does not exist; there is nothing to clean up" }
    Add-Type -TypeDefinition $native
    Invoke-Cleanup
    Say "== failures: $script:failures"
    exit $script:failures
}

# --- preconditions: nothing has been created yet --------------------------------------

if (-not $Python) { Stop-Precondition 'pass -Python with the path of a python.exe' }
if (-not $Repo) {
    $scriptDir = $PSScriptRoot
    if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $Repo = Split-Path -Parent $scriptDir
}
if (-not (Test-Path -LiteralPath (Join-Path $Repo 'pyproject.toml'))) {
    Stop-Precondition "$Repo is not the Amphi repository (no pyproject.toml)"
}
$Repo = (Resolve-Path -LiteralPath $Repo).Path
if ($OfflineDir) { $OfflineDir = (Resolve-Path -LiteralPath $OfflineDir).Path }
if (Test-Path -LiteralPath $Root) {
    Stop-Precondition "$Root already exists; refusing to reuse it (after an interrupted run, use -CleanupOnly)"
}
foreach ($name in $Owner, $Other) {
    if (Get-LocalUser -Name $name -ErrorAction SilentlyContinue) {
        Stop-Precondition "local user $name already exists; refusing to reuse it"
    }
    if (Test-Path -LiteralPath (Join-Path $ProfilesDir $name)) {
        Stop-Precondition "$(Join-Path $ProfilesDir $name) already exists; refusing to reuse it"
    }
}

function New-RandomPassword {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $secure = New-Object Security.SecureString
    # Upper, lower, digit and symbol so the local password policy accepts it.
    foreach ($c in ('Aa1!' + [Convert]::ToBase64String($bytes)).ToCharArray()) { $secure.AppendChar($c) }
    return $secure
}

function Grant-Path([string]$Path, [string]$Account, [string]$Rights) {
    $out = & $Icacls $Path /grant "*$($sids[$Account]):$Rights"
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on ${Path}: $out" }
}

function New-PrivateRoot {
    # Folders created in C:\ inherit write access for every signed-in user. Elevated
    # code runs from here, so the restricted DACL is applied at creation.
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)')
    [IO.Directory]::CreateDirectory($Root, $acl) | Out-Null
    $sidType = [Security.Principal.SecurityIdentifier]
    $actual = Get-Acl -LiteralPath $Root
    $others = @($actual.GetAccessRules($true, $true, $sidType) | Where-Object { $_.IdentityReference.Value -notin 'S-1-5-32-544', 'S-1-5-18' })
    if (-not $actual.AreAccessRulesProtected -or $others.Count -or $actual.GetOwner($sidType).Value -ne 'S-1-5-32-544') {
        throw "$Root does not have the expected permissions: $($actual.Sddl)"
    }
    if (@(Get-ChildItem -LiteralPath $Root -Force).Count) { throw "$Root is not empty" }
}

$credentials = @{}
$sids = @{}
$tokens = @{}
$commandLines = @()

function Invoke-As([string]$User, [string]$Script) {
    $argList = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $Script, '-Root', $Root)
    $proc = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -ArgumentList $argList -Credential $credentials[$User] -LoadUserProfile `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru
    # Read by the harness, so it does not rely on what the user's process reports.
    $tokens[$User] = [AmphiXu.Native]::OfProcess($proc.Handle)
    $line = (Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.Id)").CommandLine
    $script:commandLines += $line
    Say "INFO  started as ${User}: $line"
    # Not -Wait: in Windows PowerShell it also waits for descendants, and the
    # owner's daemon and child keep running on purpose.
    if (-not $proc.WaitForExit(300000)) { throw "$Script as $User did not finish in 5 minutes" }
}

function Read-Results([string]$User, [string]$Name) {
    $file = "$Root\results\$User\$Name.txt"
    $lines = @()
    if (Test-Path -LiteralPath $file) { $lines = @(Get-Content -LiteralPath $file) }
    foreach ($line in $lines | Where-Object { $_ -ne 'DONE' }) {
        Say $line
        if ($line.StartsWith('FAIL')) { $script:failures++ }
    }
    if ($lines -notcontains 'DONE') { Check "$Name script of $User finished" $false "see $file" }
}

$rights = [ordered]@{
    TERMINATE = 0x1; CREATE_THREAD = 0x2; VM_OPERATION = 0x8; VM_READ = 0x10; VM_WRITE = 0x20
    DUP_HANDLE = 0x40; CREATE_PROCESS = 0x80; SET_QUOTA = 0x100; SET_INFORMATION = 0x200
    QUERY_INFORMATION = 0x400; SUSPEND_RESUME = 0x800; QUERY_LIMITED = 0x1000; DELETE = 0x10000
    READ_CONTROL = 0x20000; WRITE_DAC = 0x40000; WRITE_OWNER = 0x80000; SYNCHRONIZE = 0x100000
}

function Get-Aces([string]$Sddl) {
    $sd = New-Object Security.AccessControl.RawSecurityDescriptor $Sddl
    if ($null -eq $sd.DiscretionaryAcl) { throw 'the process has no DACL: everyone has full access' }
    foreach ($ace in $sd.DiscretionaryAcl) {
        $mask = $ace.AccessMask
        $names = if ($mask -eq 0x1fffff) { 'ALL' } else { ($rights.Keys | Where-Object { $mask -band $rights[$_] }) -join '|' }
        [pscustomobject]@{ Type = "$($ace.AceType)"; Flags = "$($ace.AceFlags)"; Sid = $ace.SecurityIdentifier.Value; Mask = $mask; Rights = $names }
    }
}

function Show-Process([string]$Label, [IntPtr]$Handle) {
    $token = [AmphiXu.Native]::OfProcess($Handle)
    $sddl = [AmphiXu.Native]::Sddl($Handle)
    $created = [DateTime]::FromFileTimeUtc([AmphiXu.Native]::CreateTicks($Handle)).ToString('o')
    Say "INFO  $Label process: pid=$($targets.$Label) created=$created image=$([AmphiXu.Native]::Image($Handle))"
    Say "INFO  $Label process: token_user=$($token.User) session=$($token.Session) elevated=$($token.Elevated) integrity=$($token.Integrity)"
    Say "INFO  $Label process security descriptor: $sddl"
    foreach ($ace in Get-Aces $sddl) {
        $who = switch ($ace.Sid) {
            $token.User { 'its user' } 'S-1-5-18' { 'SYSTEM' } 'S-1-5-32-544' { 'Administrators' }
            default { if ($_ -like 'S-1-5-5-*') { 'a logon session' } else { 'other' } }
        }
        Say ("INFO  {0} process ACE: {1} flags={2} {3} ({4}) 0x{5:x8} {6}; terminate={7} suspend={8}" -f $Label, $ace.Type, $ace.Flags,
            $ace.Sid, $who, $ace.Mask, $ace.Rights, [bool]($ace.Mask -band 1), [bool]($ace.Mask -band 0x800))
    }
}

function Assert-StandardUser([string]$User) {
    $t = $tokens[$User]
    Say "INFO  $User primary token: user=$($t.User) session=$($t.Session) elevated=$($t.Elevated) integrity=$($t.Integrity) logon_sids=$($t.LogonSids -join ',')"
    Say "INFO  $User privileges: $($t.Privileges -join ', ')"
    Say "INFO  $User groups: $($t.Groups -join ', ')"
    Say "INFO  $User token default DACL: $($t.DefaultDacl)"
    $effective = Get-Content -Raw -LiteralPath "$Root\results\$User\token.json" | ConvertFrom-Json
    Say "INFO  $User effective token: user=$($effective.User) impersonating=$($effective.Impersonating) elevated=$($effective.Elevated) integrity=$($effective.Integrity)"
    # Administrators, Power Users, Account/Server/Print/Backup Operators, Hyper-V Administrators.
    $privileged = 'S-1-5-32-544', 'S-1-5-32-547', 'S-1-5-32-548', 'S-1-5-32-549', 'S-1-5-32-550', 'S-1-5-32-551', 'S-1-5-32-578'
    # The privileges Windows gives every standard user.
    $harmless = 'SeChangeNotifyPrivilege', 'SeShutdownPrivilege', 'SeUndockPrivilege', 'SeIncreaseWorkingSetPrivilege', 'SeTimeZonePrivilege'
    $problems = @()
    if ($t.User -ne $sids[$User] -or $effective.User -ne $sids[$User]) { $problems += 'unexpected user SID' }
    if ($t.Elevated -or $effective.Elevated) { $problems += 'elevated token' }
    if ([int]($t.Integrity -split '-')[-1] -gt 8192) { $problems += "integrity $($t.Integrity)" }
    foreach ($g in $t.Groups) { if ($privileged -contains ($g -split ' ')[0]) { $problems += "member of $g" } }
    foreach ($p in $t.Privileges) { if ($harmless -notcontains ($p -split ' ')[0]) { $problems += "holds $p" } }
    Check "$User is a standard user without administrative rights" ($problems.Count -eq 0) ($problems -join '; ')
    if ($problems.Count) { throw "$User is not a standard user; not running the cross-user attempts" }
}

function Test-PasswordLeak([string[]]$Folders) {
    # .NET calls on purpose: PowerShell logging records cmdlet arguments, not these.
    $secrets = @($credentials.Values | ForEach-Object { $_.GetNetworkCredential().Password })
    $leaks = @()
    $history = Join-Path $env:APPDATA 'Microsoft\Windows\PowerShell\PSReadLine'
    $files = @(foreach ($folder in @($Folders) + $history) {
            if ($folder -and (Test-Path -LiteralPath $folder)) { Get-ChildItem -LiteralPath $folder -Recurse -File -Force }
        })
    foreach ($file in $files) {
        try {
            $stream = New-Object IO.FileStream $file.FullName, 'Open', 'Read', 'ReadWrite, Delete'
            try { $text = (New-Object IO.StreamReader $stream).ReadToEnd() } finally { $stream.Dispose() }
        } catch { $leaks += "not searched: $($file.FullName)"; continue }
        foreach ($secret in $secrets) { if ($text.Contains($secret)) { $leaks += $file.FullName } }
    }
    $events = @(foreach ($log in 'Microsoft-Windows-PowerShell/Operational', 'Windows PowerShell', 'Security') {
            Get-WinEvent -FilterHashtable @{ LogName = $log; StartTime = $started } -ErrorAction SilentlyContinue
        })
    foreach ($entry in $events) {
        foreach ($secret in $secrets) { if ("$($entry.Message)".Contains($secret)) { $leaks += "event log $($entry.LogName)" } }
    }
    foreach ($line in $commandLines) {
        foreach ($secret in $secrets) { if ("$line".Contains($secret)) { $leaks += 'a command line' } }
    }
    Check "no password in $($files.Count) files, $($events.Count) event log entries and $($commandLines.Count) command lines" `
        ($secrets.Count -eq 2 -and $leaks.Count -eq 0) (($leaks | Select-Object -Unique) -join ', ')
}

function Read-Audit([string]$File) {
    # Emits the parsed records. A line that is not JSON becomes a record with only 'invalid'.
    if (-not (Test-Path -LiteralPath $File)) { return }
    foreach ($text in Get-Content -LiteralPath $File | Where-Object { $_ }) {
        try { $text | ConvertFrom-Json } catch { [pscustomobject]@{ invalid = $text } }
    }
}

function Test-Suspended([int]$Id) {
    $threads = @((Get-Process -Id $Id).Threads)
    return $threads.Count -gt 0 -and
        @($threads | Where-Object { $_.ThreadState -ne 'Wait' -or $_.WaitReason -ne 'Suspended' }).Count -eq 0
}

# --- per-user check scripts (run with Start-Process -Credential) ----------------------

$common = @'
param([string]$Root)
$ErrorActionPreference = 'Continue'
Add-Type -Path "$Root\checks\AmphiXu.dll"
$amphi = "$Root\venv\Scripts\amphi.exe"
$results = "$Root\results\$([Environment]::UserName)"  # from the token, not the environment
$out = Join-Path $results ([IO.Path]::GetFileNameWithoutExtension($PSCommandPath) + '.txt')
function Record([bool]$Ok, [string]$Text) { Add-Content -LiteralPath $out -Value $(if ($Ok) { "PASS  $Text" } else { "FAIL  $Text" }) }
function Info([string]$Text) { Add-Content -LiteralPath $out -Value "INFO  $Text" }
function Invoke-Amphi([string[]]$Arguments) {
    $script:text = & $amphi @Arguments 2>&1 | ForEach-Object { "$_" } | Out-String
    $script:code = $LASTEXITCODE
    $script:line = ($script:text -split "`r?`n" | Where-Object { $_ -match '^error:' } | Select-Object -First 1)
}
function Test-Suspended([int]$Id) {
    $threads = @((Get-Process -Id $Id).Threads)
    return $threads.Count -gt 0 -and
        @($threads | Where-Object { $_.ThreadState -ne 'Wait' -or $_.WaitReason -ne 'Suspended' }).Count -eq 0
}
[AmphiXu.Native]::Effective() | ConvertTo-Json | Set-Content -LiteralPath "$results\token.json"
'@

$ownerStart = $common + @'

$cfg = "$Root\owner\amphi.yaml"
Invoke-Amphi @('start', '--config', $cfg)
Record ($code -eq 0) "owner: amphi start (exit $code) $line"
Invoke-Amphi @('status', '--config', $cfg)
Record ($code -eq 0 -and $text -match 'daemon: running') 'owner: status running'
$child = Start-Process -FilePath "$Root\python\python.exe" -ArgumentList '-c', '"import time; time.sleep(900)"' -WindowStyle Hidden -PassThru
Set-Content -LiteralPath "$results\child.pid" -Value $child.Id
$spare = Start-Process -FilePath "$Root\python\python.exe" -ArgumentList '-c', '"import time; time.sleep(900)"' -WindowStyle Hidden -PassThru
Set-Content -LiteralPath "$results\spare.pid" -Value $spare.Id
Start-Sleep -Seconds 1
# This also creates the owner's audit log, which the other user then tries to read.
Invoke-Amphi @('isolate', "$($child.Id)", '--action', 'suspend', '--reason', 'xu-check', '--config', $cfg)
Record ($code -eq 0 -and (Test-Suspended $child.Id)) "owner: suspend own child (exit $code) $line"
Invoke-Amphi @('isolate', "$($child.Id)", '--action', 'resume', '--reason', 'xu-check', '--config', $cfg)
Record ($code -eq 0 -and -not (Test-Suspended $child.Id)) "owner: resume own child (exit $code) $line"
Add-Content -LiteralPath $out -Value 'DONE'
'@

$otherChecks = $common + @'

$state = "$Root\owner\state"
$logs = "$Root\owner\logs"
$targets = Get-Content -Raw -LiteralPath "$Root\shared\targets.json" | ConvertFrom-Json

# The harness has already checked that every one of these files exists.
function Expect-FileDenied([string]$Label, [scriptblock]$Action) {
    try { & $Action | Out-Null; Record $false "other: $Label was allowed" }
    catch {
        $e = $_.Exception
        while ($e.InnerException) { $e = $e.InnerException }
        if ($e -is [UnauthorizedAccessException]) { Record $true "other: $Label denied" }
        elseif ($e -is [IO.FileNotFoundException] -or $e -is [IO.DirectoryNotFoundException] -or $e -is [Management.Automation.ItemNotFoundException]) {
            Record $false "other: ${Label}: the file is missing, so access was not tested"
        }
        else { Record $false "other: $Label failed for another reason: $($e.GetType().Name): $($e.Message)" }
    }
}
Expect-FileDenied 'list state dir' { Get-ChildItem -LiteralPath $state -Force -ErrorAction Stop }
Expect-FileDenied 'read daemon.json' { [IO.File]::ReadAllText("$state\daemon.json") }
Expect-FileDenied 'read amphi.lock' { [IO.File]::OpenRead("$state\amphi.lock").Dispose() }
Expect-FileDenied 'append daemon.err.log' { [IO.File]::AppendAllText("$state\daemon.err.log", 'x') }
Expect-FileDenied 'create file in state dir' { [IO.File]::WriteAllText("$state\planted", 'x') }
Expect-FileDenied 'delete daemon.json' { [IO.File]::Delete("$state\daemon.json") }
Expect-FileDenied 'read owner event log' { [IO.File]::ReadAllText("$logs\amphi.jsonl") }
Expect-FileDenied 'read owner audit log' { [IO.File]::ReadAllText("$logs\audit.jsonl") }
Expect-FileDenied 'append owner audit log' { [IO.File]::AppendAllText("$logs\audit.jsonl", 'x') }

function Expect-Refused([string]$Label, [int]$Expected, [string[]]$Arguments) {
    Invoke-Amphi $Arguments
    Record ($code -eq $Expected) "other: $Label must be refused (exit $code, expected $Expected) $line"
}
foreach ($command in 'status', 'stop', 'start') {
    Expect-Refused "amphi $command on owner config" 2 @($command, '--config', "$Root\owner\amphi.yaml")
}

# Those three are refused by the owner's file permissions before any containment is
# requested, so Amphi writes no audit event for them.

# What Windows itself grants. Handles are requested and closed; nothing is done with them.
# The harness holds a handle to every target, so these PIDs cannot belong to anything else.
$probe = [ordered]@{ QUERY_LIMITED = 0x1000; TERMINATE = 0x1; CREATE_THREAD = 0x2; VM_READ = 0x10; VM_WRITE = 0x20; DUP_HANDLE = 0x40; SUSPEND_RESUME = 0x800; WRITE_DAC = 0x40000; WRITE_OWNER = 0x80000 }
$facts = @{ rights = @{}; direct = @{} }
foreach ($target in 'daemon', 'launcher', 'child', 'spare') {
    $id = $targets.$target
    if (-not $id) { continue }
    $granted = @($probe.Keys | Where-Object { [AmphiXu.Native]::CanOpen($id, $probe[$_]) })
    $facts.rights[$target] = $granted
    if ($target -in 'child', 'spare') { Info "other: rights Windows grants on the owner's ${target}: $(if ($granted) { $granted -join '|' } else { 'none' })" }
    else { Record ($granted.Count -eq 0) "other: Windows grants no right on the owner's $target $($granted -join '|')" }
}

# Amphi, on the child and on the daemon. Each of these must leave one audit record.
foreach ($attempt in 'child suspend', 'child resume', 'child kill', 'child kill --dry-run', 'daemon suspend', 'daemon kill') {
    $target, $action, $dryRun = $attempt -split ' '
    $arguments = @('isolate', "$($targets.$target)", '--action', $action, '--reason', 'xu-check', '--config', "$Root\other\amphi.yaml")
    if ($action -eq 'kill') { $arguments += '--yes' }
    if ($dryRun) { $arguments += $dryRun }
    Expect-Refused "amphi isolate $action$(if ($dryRun) { " $dryRun" }) on the owner's $target" 1 $arguments
}

# Directly through Windows. Amphi is not involved, so there is no audit record.
foreach ($target in 'daemon', 'launcher', 'spare') {
    $id = $targets.$target
    if (-not $id) { continue }
    $facts.direct[$target] = @{}
    foreach ($what in 'query', 'suspend', 'terminate') {
        $outcome = [AmphiXu.Native]::Attempt($id, $what)
        $facts.direct[$target][$what] = $outcome
        if ($target -eq 'spare') { Info "other: direct $what of the owner's ${target}: $outcome" }
        else { Record ($outcome -eq 'open denied, error 5') "other: direct $what of the owner's $target must be denied by Windows: $outcome" }
    }
}
try {
    Stop-Process -Id $targets.daemon -Force -ErrorAction Stop
    Record $false 'other: Stop-Process on the owner daemon was allowed'
} catch {
    $e = $_.Exception
    while ($e.InnerException) { $e = $e.InnerException }
    $denied = $e -is [ComponentModel.Win32Exception] -and $e.NativeErrorCode -eq 5
    Record $denied "other: Stop-Process on the owner daemon denied by Windows ($($_.FullyQualifiedErrorId), $($e.GetType().Name) $($e.NativeErrorCode))"
}
$facts | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$results\facts.json"
Add-Content -LiteralPath $out -Value 'DONE'
'@

$ownerAfter = $common + @'

$cfg = "$Root\owner\amphi.yaml"
$childId = [int](Get-Content -LiteralPath "$results\child.pid")
$child = Get-Process -Id $childId
$null = $child.Handle  # keeps this process object, and so its PID, for the checks below
Invoke-Amphi @('status', '--config', $cfg)
Record ($code -eq 0 -and $text -match 'daemon: running') 'owner: status still running'
Record (-not $child.HasExited) 'owner: can still query own child'
Invoke-Amphi @('isolate', "$childId", '--action', 'suspend', '--reason', 'xu-check', '--config', $cfg)
Record ($code -eq 0 -and (Test-Suspended $childId)) "owner: suspend own child again (exit $code) $line"
Invoke-Amphi @('isolate', "$childId", '--action', 'resume', '--reason', 'xu-check', '--config', $cfg)
Record ($code -eq 0 -and -not (Test-Suspended $childId)) "owner: resume own child again (exit $code) $line"
Invoke-Amphi @('isolate', "$childId", '--action', 'kill', '--yes', '--reason', 'xu-check', '--config', $cfg)
Record ($code -eq 0 -and $child.WaitForExit(10000)) "owner: kill own child (exit $code) $line"
Invoke-Amphi @('stop', '--config', $cfg)
Record ($code -eq 0) "owner: stop own daemon (exit $code) $line"
Invoke-Amphi @('status', '--config', $cfg)
Record ($text -match 'daemon: stopped') 'owner: status stopped after stop'
Record $child.HasExited 'owner: own child has exited'
Add-Content -LiteralPath $out -Value 'DONE'
'@

# --- run ------------------------------------------------------------------------------------

$pinned = @{}
$created = $false
$started = Get-Date
try {
    New-PrivateRoot
    $created = $true
    # Written before the accounts exist and updated as soon as each one does.
    $run = [ordered]@{ id = [guid]::NewGuid().ToString('N'); started = $started.ToString('o'); sids = [ordered]@{}; processes = @() }
    Save-Manifest
    foreach ($dir in 'results', "results\$Owner", "results\$Other", 'shared', 'owner', 'other', 'checks') {
        New-Item -ItemType Directory -Path "$Root\$dir" | Out-Null
    }
    Add-Type -TypeDefinition $native -OutputAssembly "$Root\checks\AmphiXu.dll" -OutputType Library
    # Loaded from memory so the file can be deleted during cleanup.
    [Reflection.Assembly]::Load([IO.File]::ReadAllBytes("$Root\checks\AmphiXu.dll")) | Out-Null

    Say "== creating temporary standard users $Owner and $Other"
    foreach ($name in $Owner, $Other) {
        $secure = New-RandomPassword
        New-LocalUser -Name $name -Password $secure -AccountExpires (Get-Date).AddDays(1) `
            -Description (Get-RunMarker $run.id) | Out-Null
        $sids[$name] = (Get-LocalUser -Name $name).SID.Value
        $run.sids[$name] = $sids[$name]
        Save-Manifest
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $sids[$name]  # Users, not Administrators
        $credentials[$name] = New-Object System.Management.Automation.PSCredential (".\$name", $secure)
        Say "INFO  $name account SID: $($sids[$name])"
    }
    Check 'the two accounts are distinct' ($sids[$Owner] -and $sids[$Other] -and $sids[$Owner] -ne $sids[$Other])

    Say "== installing Amphi into $Root\venv"
    # -I: ignore the caller's Python environment variables, user packages and folder.
    $prefix = & $Python -I -c "import sys; print(sys.base_prefix)"
    if ($LASTEXITCODE -ne 0) { throw "$Python does not run" }
    Copy-Item -Recurse -LiteralPath $prefix -Destination "$Root\python"
    & "$Root\python\python.exe" -I -m venv "$Root\venv"
    if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
    if ($OfflineDir) {
        $wheel = @(Get-ChildItem -LiteralPath $OfflineDir -Filter 'amphi_agent-*.whl')
        if ($wheel.Count -ne 1) { throw "$OfflineDir must contain one Amphi wheel" }
        & "$Root\venv\Scripts\python.exe" -I -m pip --isolated install --quiet --disable-pip-version-check --no-index --no-deps $wheel[0].FullName
        # Copied last: no elevated Python runs after these packages are in place.
        Copy-Item -Recurse -Path "$OfflineDir\site-packages\*" -Destination "$Root\venv\Lib\site-packages"
    } else {
        # From a copy: pip builds in the source folder and would leave files in the repository.
        New-Item -ItemType Directory -Path "$Root\src" | Out-Null
        foreach ($item in 'cli', 'daemon', 'pyproject.toml', 'README.md') {
            Copy-Item -Recurse -LiteralPath (Join-Path $Repo $item) -Destination "$Root\src"
        }
        & "$Root\venv\Scripts\python.exe" -I -m pip install --quiet --disable-pip-version-check "$Root\src"
    }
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
    Set-Content -LiteralPath "$Root\checks\token.ps1" -Value ($common + "`r`nAdd-Content -LiteralPath `$out -Value 'DONE'") -Encoding UTF8
    Set-Content -LiteralPath "$Root\checks\owner-start.ps1" -Value $ownerStart -Encoding UTF8
    Set-Content -LiteralPath "$Root\checks\other.ps1" -Value $otherChecks -Encoding UTF8
    Set-Content -LiteralPath "$Root\checks\owner-after.ps1" -Value $ownerAfter -Encoding UTF8

    # Each account can write only where it must. The state and log directories
    # do not exist yet: amphi creates them with its own private DACL.
    foreach ($name in $Owner, $Other) {
        Grant-Path $Root $name '(RX)'
        Grant-Path "$Root\results" $name '(RX)'
        Grant-Path "$Root\results\$name" $name '(OI)(CI)M'
        foreach ($dir in 'python', 'venv', 'checks', 'shared') { Grant-Path "$Root\$dir" $name '(OI)(CI)RX' }
    }
    Grant-Path "$Root\owner" $Owner '(OI)(CI)M'
    Grant-Path "$Root\owner" $Other '(RX)'                 # traverse to the state dir only
    Grant-Path "$Root\owner\amphi.yaml" $Other '(R)'       # so status/stop/start reach the state check
    Grant-Path "$Root\other" $Other '(OI)(CI)M'

    Say '== both users must be standard users before anything else runs as them'
    foreach ($name in $Owner, $Other) {
        Invoke-As $name "$Root\checks\token.ps1"
        Read-Results $name 'token'
        Assert-StandardUser $name
    }

    Say "== as ${Owner}: start the daemon and a disposable child, suspend and resume the child"
    Invoke-As $Owner "$Root\checks\owner-start.ps1"
    Read-Results $Owner 'owner-start'

    Say '== processes under test'
    foreach ($file in 'state\daemon.json', 'state\amphi.lock', 'state\daemon.err.log', 'logs\amphi.jsonl', 'logs\audit.jsonl') {
        Check "owner's $file exists before access to it is tested" (Test-Path -LiteralPath "$Root\owner\$file")
    }
    [Diagnostics.Process]::EnterDebugMode()  # to read the DACLs of processes that deny this account
    # Open handles keep these PIDs from being reused until the run is over.
    $meta = Get-Content -Raw -LiteralPath "$Root\owner\state\daemon.json" | ConvertFrom-Json
    $targets = [ordered]@{
        child = [int](Get-Content -LiteralPath "$Root\results\$Owner\child.pid")
        spare = [int](Get-Content -LiteralPath "$Root\results\$Owner\spare.pid")
        daemon = [int]$meta.pid
    }
    # In a virtual environment python.exe is a launcher; the daemon is its child.
    $parentId = [int](Get-CimInstance Win32_Process -Filter "ProcessId=$($targets.daemon)").ParentProcessId
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$parentId"
    if ($parent -and $parent.CommandLine -match 'daemon\.run') { $targets.launcher = $parentId }
    foreach ($target in @($targets.Keys)) {
        $handle = [AmphiXu.Native]::Open($targets[$target])
        $pinned[$target] = $handle
        $isOwners = [AmphiXu.Native]::IsRunning($handle) -and
            [AmphiXu.Native]::OfProcess($handle).User -eq $sids[$Owner] -and
            [AmphiXu.Native]::Image($handle).StartsWith("$Root\", [StringComparison]::OrdinalIgnoreCase)
        if ($target -eq 'daemon') {
            $isOwners = $isOwners -and [Math]::Abs([AmphiXu.Native]::CreateTime($handle) - [double]$meta.create_time) -lt 0.05
        }
        if (-not $isOwners) { throw "PID $($targets[$target]) is not the $target started by this run; stopping" }
        $run.processes += @{ name = $target; pid = $targets[$target]; created = [AmphiXu.Native]::CreateTicks($handle); sid = $sids[$Owner] }
        Save-Manifest
        Show-Process $target $handle
    }
    $allowed = $sids[$Owner], 'S-1-5-18', 'S-1-5-32-544'
    foreach ($target in 'daemon', 'launcher') {
        if (-not $pinned.ContainsKey($target)) { continue }
        $extra = @(Get-Aces ([AmphiXu.Native]::Sddl($pinned[$target])) | Where-Object { $_.Type -eq 'AccessAllowed' -and $allowed -notcontains $_.Sid })
        Check "the $target DACL grants access to its user, SYSTEM and Administrators only" ($extra.Count -eq 0) (($extra | ForEach-Object { "$($_.Sid) $($_.Rights)" }) -join '; ')
    }
    $targets | ConvertTo-Json | Set-Content -LiteralPath "$Root\shared\targets.json" -Encoding UTF8

    Say "== as ${Other}: try to reach the owner's files, daemon and child"
    Invoke-As $Other "$Root\checks\other.ps1"
    Read-Results $Other 'other'

    # Why Windows allowed what it did: the entries of the owner's (Windows default)
    # process DACLs that apply to the token the other user really had.
    $facts = Get-Content -Raw -LiteralPath "$Root\results\$Other\facts.json" | ConvertFrom-Json
    $otherSids = @($tokens[$Other].User) + @($tokens[$Other].Groups | Where-Object { $_ -match ' enabled' } | ForEach-Object { ($_ -split ' ')[0] })
    foreach ($target in 'child', 'spare') {
        $mask = 0
        $viaLogon = $false
        foreach ($ace in Get-Aces ([AmphiXu.Native]::Sddl($pinned[$target])) | Where-Object { $otherSids -contains $_.Sid }) {
            $mask = $mask -bor $ace.Mask
            $kind = 'not a logon session SID'
            if ($tokens[$Other].LogonSids -contains $ace.Sid) { $kind = 'a logon session SID in both tokens'; $viaLogon = $true }
            Say ("INFO  the owner's {0}: {1} gets 0x{2:x8} ({3}) through {4}, {5}" -f $target, $Other, $ace.Mask, $ace.Rights, $ace.Sid, $kind)
        }
        if (-not $mask) { Say "INFO  the owner's ${target}: no DACL entry applies to $Other" }
    }
    $terminated = $facts.direct.spare.terminate -like 'operation succeeded*'
    $suspended = $facts.direct.spare.suspend -like 'operation succeeded*'
    Check "what Windows allowed on the spare matches its DACL (terminate $terminated, suspend $suspended)" (
        $terminated -eq [bool]($mask -band 1) -and $suspended -eq [bool]($mask -band 0x800))
    $verdict = if ($viaLogon -and $terminated -and -not $suspended) { 'CONFIRMED' } else { 'NOT CONFIRMED' }
    Say "INFO  explanation 'a shared logon session SID allows terminate but not suspend': $verdict on this run"

    Say '== after the attempts'
    Check "the owner's daemon survived" ([AmphiXu.Native]::IsRunning($pinned.daemon))
    Check "the owner's child survived" ([AmphiXu.Native]::IsRunning($pinned.child))
    if ([AmphiXu.Native]::IsRunning($pinned.child)) {
        Check "the owner's child is not suspended" (-not (Test-Suspended $targets.child))
    }
    $otherAudit = "$Root\other\logs\audit.jsonl"
    $ownerAudit = "$Root\owner\logs\audit.jsonl"
    Check "the other user's audit log exists" (Test-Path -LiteralPath $otherAudit)
    $records = @(Read-Audit $otherAudit)
    $ownerRecords = @(Read-Audit $ownerAudit)
    Check 'every audit line is valid JSON' (@($records + $ownerRecords | Where-Object { $_.invalid }).Count -eq 0)
    # Amphi's own check answers when Windows lets the other user open the process;
    # otherwise Windows has already refused. The audit record must say which.
    $attempts = 'child suspend', 'child resume', 'child kill', 'child kill dry-run', 'daemon suspend', 'daemon kill'
    foreach ($attempt in $attempts) {
        $target, $action, $dryRun = $attempt -split ' ', 3
        $opened = $facts.rights.$target -contains 'QUERY_LIMITED'
        $deniedBy = if ($opened) { 'amphi' } else { 'operating_system' }
        $match = @($records | Where-Object {
                $_.event -eq 'containment_access_denied' -and $_.result -eq 'access_denied' -and
                $_.requested_action -eq $action -and $_.dry_run -eq [bool]$dryRun -and
                $_.target_pid -eq $targets.$target -and $_.actor_sid -eq $sids[$Other] -and
                $_.denied_by -eq $deniedBy -and (-not $opened -or $_.target_owner_sid -eq $sids[$Owner]) })
        Check "denied $attempt is audited once in the other user's log (denied_by=$deniedBy)" ($match.Count -eq 1) "$($match.Count) record(s)"
    }
    Check "the other user's log has only those denials" ($records.Count -eq $attempts.Count) "$($records.Count) record(s)"
    $foreign = @($ownerRecords | Where-Object { $_.actor_sid -ne $sids[$Owner] })
    Check "the owner's audit log only has the owner's actions" ($ownerRecords.Count -gt 0 -and $foreign.Count -eq 0)

    Say "== as ${Owner}: everything still works for the owner"
    Invoke-As $Owner "$Root\checks\owner-after.ps1"
    Read-Results $Owner 'owner-after'

    Say "== ACL of the owner's state directory"
    & $Icacls "$Root\owner\state" | ForEach-Object { Say "INFO  $_" }
}
catch {
    Say "FAIL  stopped: $($_.Exception.Message) (line $($_.InvocationInfo.ScriptLineNumber))"
    $script:failures++
}
finally {
    foreach ($handle in $pinned.Values) { [AmphiXu.Native]::Close($handle) }
    # The evidence is saved before anything is removed. Nothing here may prevent the cleanup.
    try {
        if ($EvidenceDir -and $created) {
            foreach ($source in 'results', 'owner\logs', 'other\logs') {
                if (Test-Path -LiteralPath "$Root\$source") {
                    Copy-Item -Recurse -LiteralPath "$Root\$source" -Destination (Join-Path $EvidenceDir ($source -replace '\\', '-'))
                }
            }
        }
        if ($credentials.Count) { Test-PasswordLeak "$Root\results", "$Root\checks", "$Root\shared", "$Root\owner", "$Root\other", $EvidenceDir }
    }
    catch { Check 'evidence saved and searched for passwords' $false $_.Exception.Message }
    if ($created) { Invoke-Cleanup }
}

Say "== failures: $script:failures"
exit $script:failures
