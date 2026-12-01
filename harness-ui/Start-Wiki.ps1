<#
.SYNOPSIS
  One-command local start of the Research Wiki in zero-quota mode (Windows PowerShell 5.1+).
.DESCRIPTION
  Locates the repository from this script's own location, runs the required
  doctor.ps1 checks, creates the data sub-directories, computes the helper
  SHA-256, picks a free port, starts harness-ui/run_v9.py with
  harness-ui/zero-limits.json (no model, no Codex, no quota) and prints the
  actual address.

  Safety rules:
  - Only one Wiki per data directory. Start and stop are serialized by an exclusive
    lock file in <DataDir>/launcher, so two windows started together end up sharing
    one instance.
  - The script only reuses or stops a process that it can prove is the Wiki it
    started for this data directory: the recorded process id must still carry the
    recorded start time and a command line with this repository's run_v9.py and this
    data directory, and the recorded port must be listened on by that process tree.
    A busy port alone never counts. Anything else is left untouched.
  - The address that is opened is always built from the verified local port.
.PARAMETER DataDir
  Private data directory (default C:/ara). Must be outside every Git checkout and
  short: <DataDir>/projects may not exceed 60 characters.
.PARAMETER Port
  Preferred port (default 8765). When busy, the next free port is used.
.PARAMETER Python
  Optional python executable (also read from $env:ARA_PYTHON). Needs Python 3.11+
  with the modules from harness-ui/requirements.txt.
.PARAMETER Open
  Open the Wiki in the default browser.
.PARAMETER CheckOnly
  Dry run: run the checks and `run_v9.py --check-only` (always, even when a Wiki is
  already running); start nothing. It creates the empty data sub-directories because
  that preflight needs them to exist.
.PARAMETER Stop
  Stop the Wiki that this script started for the data directory, then exit.
.PARAMETER Real
  Real Stage 1 mode: the Wiki may search the web and call a model through Codex, which spends
  quota. Nothing is assumed: every item below must be given explicitly, and a missing one stops
  the script before anything starts (exit code 2):
    -DataDir              the data root, spelled out (no default is used)
    -QueryRuntime         the Stage 1 query runtime config file (alias -ConfigFile) ...
    -QueryRuntimeSha256   ... and its SHA-256 (alias -ConfigSha256); a different hash is refused
    -Codex                full path of the Codex executable
    -CodexHome            a dedicated CODEX_HOME directory (it must already hold config.toml)
    -RunLimits            the --run-limits JSON file; no default, the zero-quota file is refused
    -Model                model name passed to Codex (the Wiki cannot start the model without it)
  -MaterialsRoot is optional (default <DataDir>\materials, must already exist).
  The script only passes these paths on. It never reads, writes or prints the content of those
  files; the only exceptions are the SHA-256 of the query runtime file and the five numbers of the
  run-limits file, which it shows in the confirmation. It stores no credential: the Codex login
  stays in your own CODEX_HOME.
  Before starting it prints what will happen (network, model calls, the limits) and asks for the
  confirmation word START-REAL. For a non-interactive run pass it as -ConfirmReal START-REAL.
  Anything else, or no answer, starts nothing (exit code 1).
  -Real never reuses a Wiki that is already running for the data directory (the limits and the
  model it was started with may differ from what the confirmation shows): it stops with exit code 1
  and asks you to stop the old one first.
.PARAMETER EnableRunGrant
  Only with -Real, off by default. Adds --enable-stage1-run, which lets the Stage 1 page create a
  whole-run permit (one permit can then cover several steps, for example searching, fetching
  sources and model reading of full papers). Without it the Wiki starts with query, public sources and model registered but the page
  cannot create a run permit. The confirmation lists it on its own line when it is on.
.PARAMETER PrintCommand
  Print the command line the script would run (lines starting with ARA-MODE and ARA-COMMAND)
  and exit without starting or creating anything. Works in both modes.
.NOTES
  -Real starts run_v9.py with the registrations for query, public sources and model, so each step
  can be authorized in the page. Add -EnableRunGrant if the page should also be able to create a
  whole-run permit. A run permit only executes when the Wiki is started through run_v9_progression.py with a stage progression
  consent (--stage-progression-consent and --stage-progression-consent-sha256). The consent is
  bound to the topic and its version, so the order is: create the topic and confirm its scope,
  write the consent, then restart. This script does not write the consent and does not switch
  to run_v9_progression.py; do those two steps by hand (see QUICKSTART).
#>
[CmdletBinding()]
param(
    [string]$DataDir = 'C:/ara',
    [int]$Port = 8765,
    [string]$Python = '',
    [switch]$Open,
    [switch]$CheckOnly,
    [switch]$Stop,
    [switch]$Real,
    [Alias('ConfigFile')][string]$QueryRuntime = '',
    [Alias('ConfigSha256')][string]$QueryRuntimeSha256 = '',
    [string]$Codex = '',
    [string]$CodexHome = '',
    [string]$RunLimits = '',
    [string]$Model = '',
    [string]$MaterialsRoot = '',
    [string]$ConfirmReal = '',
    [switch]$EnableRunGrant,
    [string]$SourceCapSeconds = '300',
    [string]$ModelCapSeconds = '600',
    [switch]$PrintCommand
)

$ErrorActionPreference = 'Stop'
# Commands of Microsoft.PowerShell.Utility / Microsoft.PowerShell.Management that this script still calls. When Windows
# PowerShell 5.1 inherits a PowerShell 7 PSModulePath (GitHub windows runners start steps in pwsh), commands of those
# modules can be 'not recognized'. Some calls sit inside try/catch blocks that would turn such an error into a silent
# "no / gone / failed", so check once, before anything is read, created or started, and name what is missing.
$NeededCommands = @('Get-Content', 'Get-Date', 'Invoke-WebRequest', 'Join-Path', 'Move-Item', 'New-Item', 'New-Object', 'Read-Host',
    'Remove-Item', 'Resolve-Path', 'Select-Object', 'Select-String', 'Start-Process', 'Start-Sleep', 'Test-Path', 'Write-Host')
$MissingCommands = @($NeededCommands | Where-Object { -not (Get-Command $_ -ErrorAction SilentlyContinue) })
if ($MissingCommands.Count -gt 0) {
    foreach ($name in $MissingCommands) { [Console]::Error.WriteLine('[ps-command-missing:' + $name + '] Windows PowerShell 找不到命令 ' + $name) }
    [Console]::Error.WriteLine('什么都没有读、建或启动。常见原因：从 PowerShell 7（pwsh）里启动了 powershell.exe，继承了 PowerShell 7 的 PSModulePath，同名模块遮住了系统自带的。处理：在新开的 Windows PowerShell 窗口里运行，或先清掉 PSModulePath 里 PowerShell 7 的目录。')
    exit 3
}
$DataDirGiven = $PSBoundParameters.ContainsKey('DataDir')
if ($Port -lt 1024 -or $Port -gt 65535) {
    Write-Host ('-Port 要在 1024 到 65535 之间，收到 ' + $Port + '。') -ForegroundColor Red
    exit 1
}

$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Ui = Join-Path $Repo 'harness-ui'
$Doctor = Join-Path $Ui 'doctor.ps1'
$RunV9 = Join-Path $Ui 'run_v9.py'
$Limits = Join-Path $Ui 'zero-limits.json'
$Helper = Join-Path $Repo 'plugins\auto-research-agent\cli\research_workspace_native\atlas_local_source.py'
$DataFull = [System.IO.Path]::GetFullPath($DataDir).TrimEnd('\')
$ProjectsRoot = Join-Path $DataFull 'projects'
$StateDir = Join-Path $DataFull 'launcher'
$StateFile = Join-Path $StateDir 'wiki.json'
$LockFile = Join-Path $StateDir 'start.lock'
$StopNote = Join-Path $StateDir 'stop-failed.txt'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$ModeName = 'zero-quota'
if ($Real) { $ModeName = 'real' }
if ($EnableRunGrant -and -not $Real) {
    Write-Host '[run-grant-needs-real] -EnableRunGrant 只在真实模式下有效：请同时加 -Real，或去掉 -EnableRunGrant。零额度模式不能创建整轮运行许可。' -ForegroundColor Red
    exit 2
}
# Filled by Initialize-Real (only with -Real).
$RealQueryRuntime = ''; $RealMaterials = ''; $RealCodex = ''; $RealCodexHome = ''; $RealLimitsFile = ''; $RealSha = ''

function Get-Sha256Hex([string]$Path) {
    # .NET directly: Get-FileHash is a script function of Microsoft.PowerShell.Utility and is missing when
    # Windows PowerShell inherits a PowerShell 7 PSModulePath (GitHub windows runners start steps in pwsh).
    $stream = [System.IO.File]::OpenRead($Path)
    try {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try { return (-join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') })) } finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
}

# JSON through .NET, not ConvertFrom-Json / ConvertTo-Json (Microsoft.PowerShell.Utility, shadowed on runners that start
# steps in pwsh). JavaScriptSerializer is in Windows PowerShell 5.1's own .NET. Objects come back as [pscustomobject]
# and arrays as object[], so property access works as it did with ConvertFrom-Json.
function New-JsonSerializer {
    [void][System.Reflection.Assembly]::Load('System.Web.Extensions, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35')
    $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $serializer.MaxJsonLength = [int]::MaxValue
    return $serializer
}

function ConvertTo-PlainObject {
    param($Value)
    if ($Value -is [System.Collections.IDictionary]) {
        $table = [ordered]@{}
        foreach ($key in $Value.Keys) { $table[[string]$key] = ConvertTo-PlainObject $Value[$key] }
        return [pscustomobject]$table
    }
    if ($Value -is [System.Collections.IList]) {
        $list = New-Object System.Collections.ArrayList
        foreach ($item in $Value) { [void]$list.Add((ConvertTo-PlainObject $item)) }
        return , $list.ToArray()
    }
    return $Value
}

function ConvertFrom-JsonText {
    param([string]$Text)
    return (ConvertTo-PlainObject ((New-JsonSerializer).DeserializeObject($Text)))
}

function ConvertTo-JsonText {
    param($Object)
    return (New-JsonSerializer).Serialize($Object)
}

# 'alive', 'gone' or 'unknown'. Only a clear "no such process" or "has exited" counts as gone: when the state cannot be
# read (access denied, API failure) the process may still be alive and is treated that way. Not Get-Process, which lives
# in Microsoft.PowerShell.Management.
function Get-ProcessLiveness {
    param([int]$ProcessId)
    $p = $null
    try { $p = [System.Diagnostics.Process]::GetProcessById($ProcessId) }
    catch [System.ArgumentException] { return 'gone' }
    catch { return 'unknown' }
    try { if ($p.HasExited) { return 'gone' } else { return 'alive' } }
    catch { return 'unknown' }
    finally { $p.Dispose() }
}

function Invoke-Sync {
    param([string]$File, [string]$Arguments, [string]$WorkDir, [int]$TimeoutMs = 120000)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $File
    $psi.Arguments = $Arguments
    $psi.WorkingDirectory = $WorkDir
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $proc = [System.Diagnostics.Process]::Start($psi)
    $o = $proc.StandardOutput.ReadToEndAsync()
    $e = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit($TimeoutMs)) { try { $proc.Kill() } catch { }; return [pscustomobject]@{ Code = -1; Out = ''; Err = 'timeout' } }
    $proc.WaitForExit()
    return [pscustomobject]@{ Code = $proc.ExitCode; Out = $o.Result.Trim(); Err = $e.Result.Trim() }
}

# ---- process and port facts ----------------------------------------------------------
function Get-ProcInfo {
    # $null: the query worked and there is no such process. An object with Failed = $true: the query itself failed, so
    # nothing is known about the process (callers must not read that as "gone").
    param([int]$ProcessId)
    $rows = $null
    try {
        # [wmisearcher] (built into Windows PowerShell 5.1), not Get-CimInstance: the CimCmdlets module is shadowed when
        # powershell.exe inherits a PowerShell 7 PSModulePath (GitHub windows runners start steps in pwsh).
        $rows = @(([wmisearcher]('SELECT ProcessId, ParentProcessId, CommandLine, CreationDate FROM Win32_Process WHERE ProcessId=' + [int]$ProcessId)).Get())
    } catch {
        return [pscustomobject]@{ Pid = $ProcessId; Parent = 0; CommandLine = ''; Created = $null; Failed = $true; Error = $_.Exception.Message }
    }
    if ($rows.Count -eq 0) { return $null }
    $p = $rows[0]
    $created = $null
    # An empty CreationDate (protected process) leaves Created empty: callers then say "start information unreadable".
    try { $created = [datetime]::SpecifyKind([System.Management.ManagementDateTimeConverter]::ToDateTime([string]$p.CreationDate), [System.DateTimeKind]::Local) } catch { $created = $null }
    return [pscustomobject]@{ Pid = [int]$p.ProcessId; Parent = [int]$p.ParentProcessId; CommandLine = [string]$p.CommandLine; Created = $created; Failed = $false; Error = '' }
}

# The process plus everything it started (cmd.exe -> venv launcher -> real python).
function Get-TreePids {
    param([int]$RootPid)
    $all = @{}
    try { foreach ($p in ([wmisearcher]'SELECT ProcessId, ParentProcessId FROM Win32_Process').Get()) { $all[[int]$p.ProcessId] = [int]$p.ParentProcessId } } catch { }
    $tree = New-Object System.Collections.ArrayList
    [void]$tree.Add($RootPid)
    $i = 0
    while ($i -lt $tree.Count) {
        foreach ($k in $all.Keys) { if ($all[$k] -eq $tree[$i] -and -not $tree.Contains($k)) { [void]$tree.Add($k) } }
        $i++
    }
    return @($tree)
}

# Process ids that are listening on a TCP port (any local address).
function Get-ListenerPids {
    param([int]$Number)
    $found = @()
    try {
        $found = @(Get-NetTCPConnection -State Listen -LocalPort $Number -ErrorAction Stop | ForEach-Object { [int]$_.OwningProcess })
    } catch {
        foreach ($line in @(& netstat.exe -ano -p TCP)) {
            if ($line -match ('^\s*TCP\s+\S+:' + $Number + '\s+\S+\s+LISTENING\s+(\d+)\s*$')) { $found += [int]$Matches[1] }
        }
    }
    return @($found | Select-Object -Unique)
}

function Test-PortFree {
    param([int]$Number)
    if ((Get-ListenerPids $Number).Count -gt 0) { return $false }
    $l = $null
    try {
        $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Number)
        $l.Start()
        return $true
    } catch { return $false } finally { if ($l) { $l.Stop() } }
}

function Test-Contains {
    param([string]$Text, [string]$Part)
    return ($Text -and $Text.IndexOf($Part, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
}

function Test-WikiResponds {
    param([int]$Number)
    try {
        $r = Invoke-WebRequest -Uri ('http://127.0.0.1:' + $Number + '/') -UseBasicParsing -TimeoutSec 5
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

# ---- recorded instance -----------------------------------------------------------------
# Status:
#   none        no record
#   stale       record exists but its process is gone or the id now belongs to another program
#   running     process proven to be ours, listening on the recorded port and answering HTTP 200
#   unresponsive process proven to be ours but not listening or not answering (do not start a second one)
#   unknown     cannot decide (unreadable record, or process details not readable): hands off
function Get-InstanceState {
    if (-not (Test-Path -LiteralPath $StateFile)) { return [pscustomobject]@{ Status = 'none'; State = $null; Reason = '' } }
    try {
        $state = ConvertFrom-JsonText ([System.IO.File]::ReadAllText($StateFile, [System.Text.Encoding]::UTF8))
        $recPid = [int]$state.pid
        $recPort = [int]$state.port
        $recStart = [datetime]::FromFileTimeUtc([long]$state.process_started_filetime)
    } catch {
        return [pscustomobject]@{ Status = 'unknown'; State = $null; Reason = '记录文件读不懂：' + $StateFile + '（' + $_.Exception.Message + '）' }
    }
    if ($recPort -lt 1024 -or $recPort -gt 65535 -or $recPid -le 4) {
        return [pscustomobject]@{ Status = 'unknown'; State = $state; Reason = '记录里的进程号或端口不合理' }
    }
    $info = Get-ProcInfo $recPid
    if ($info -and $info.Failed) {
        return [pscustomobject]@{ Status = 'unknown'; State = $state; Reason = ('读不出进程 ' + $recPid + ' 的信息（' + $info.Error + '），无法判断它是否还活着，按可能还活着处理') }
    }
    if (-not $info) {
        # The query found no such process. Ask a second, independent way before believing it.
        $live = Get-ProcessLiveness $recPid
        if ($live -ne 'gone') {
            return [pscustomobject]@{ Status = 'unknown'; State = $state; Reason = ('进程 ' + $recPid + ' 的信息查不到，但另一种方式显示它的状态是 ' + $live + '，按可能还活着处理') }
        }
        # The recorded launcher is gone. If something that looks like our Wiki still
        # listens, it was orphaned: do not touch it and do not start a second one.
        foreach ($lp in (Get-ListenerPids $recPort)) {
            $li = Get-ProcInfo $lp
            if ($li -and $li.Failed) {
                return [pscustomobject]@{ Status = 'unknown'; State = $state; Reason = ('记录的启动进程已退出，但读不出端口 ' + $recPort + ' 上进程 ' + $lp + ' 的信息（' + $li.Error + '），无法排除它是孤儿 Wiki') }
            }
            if ($li -and (Test-Contains $li.CommandLine $RunV9) -and (Test-Contains $li.CommandLine $ProjectsRoot)) {
                return [pscustomobject]@{ Status = 'unknown'; State = $state; Reason = ('记录的启动进程已退出，但端口 ' + $recPort + ' 上还有一个像本 Wiki 的进程（进程号 ' + $lp + '）') }
            }
        }
        return [pscustomobject]@{ Status = 'stale'; State = $state; Reason = '记录的进程已不存在' }
    }
    if (-not $info.CommandLine -or -not $info.Created) {
        return [pscustomobject]@{ Status = 'unknown'; State = $state; Reason = ('读不到进程 ' + $recPid + ' 的启动信息（权限不够？）') }
    }
    $sameStart = ([math]::Abs(($info.Created.ToUniversalTime() - $recStart.ToUniversalTime()).TotalSeconds) -le 2)
    $sameCmd = (Test-Contains $info.CommandLine $RunV9) -and (Test-Contains $info.CommandLine ('--projects-root "' + $ProjectsRoot + '"'))
    if (-not $sameStart -or -not $sameCmd) {
        return [pscustomobject]@{ Status = 'stale'; State = $state; Reason = ('进程号 ' + $recPid + ' 现在属于别的程序（启动时间或命令行对不上），记录已过期') }
    }
    $tree = Get-TreePids $recPid
    $owned = @(Get-ListenerPids $recPort | Where-Object { $tree -contains $_ })
    if ($owned.Count -eq 0) {
        return [pscustomobject]@{ Status = 'unresponsive'; State = $state; Reason = ('进程 ' + $recPid + ' 还活着，但没有在端口 ' + $recPort + ' 上监听') }
    }
    if (-not (Test-WikiResponds $recPort)) {
        return [pscustomobject]@{ Status = 'unresponsive'; State = $state; Reason = ('进程 ' + $recPid + ' 在监听端口 ' + $recPort + '，但首页 5 秒内没有返回 200') }
    }
    return [pscustomobject]@{ Status = 'running'; State = $state; Reason = '' }
}

function Write-State {
    param($Object)
    $tmp = $StateFile + '.tmp'
    [System.IO.File]::WriteAllText($tmp, (ConvertTo-JsonText $Object), $Utf8NoBom)
    Move-Item -LiteralPath $tmp -Destination $StateFile -Force
}

# Ends a process tree that is proven to be ours and waits until it is really gone.
# Returns an object: Ok, Code, Message.
function Stop-Tree {
    param([int]$RootPid, [int]$Port)
    # No `2>&1` on a native command: under $ErrorActionPreference='Stop' Windows PowerShell 5.1
    # turns any stderr line into a terminating error. Read exit code and output from a
    # System.Diagnostics.Process instead.
    $code = -1
    $msg = ''
    try {
        $kill = Invoke-Sync (Join-Path $env:SystemRoot 'System32\taskkill.exe') ('/PID ' + $RootPid + ' /T /F') $env:SystemRoot 30000
        $code = $kill.Code
        $msg = (($kill.Out + ' ' + $kill.Err).Trim())
    } catch {
        $msg = '无法运行 taskkill：' + $_.Exception.Message
    }
    $deadline = (Get-Date).AddSeconds(15)
    $gone = $false
    $live = 'alive'
    while ((Get-Date) -lt $deadline) {
        # Only 'gone' counts as gone: 'unknown' (state unreadable) is treated like 'alive'.
        $live = Get-ProcessLiveness $RootPid
        $alive = ($live -ne 'gone')
        $listening = $false
        if ($Port -gt 0) { $listening = ((Get-ListenerPids $Port | Where-Object { (Get-TreePids $RootPid) -contains $_ }).Count -gt 0) }
        if (-not $alive -and -not $listening) { $gone = $true; break }
        Start-Sleep -Milliseconds 300
    }
    if (-not $gone -and $live -eq 'unknown') {
        $msg = ($msg + ' 另外：读不出进程 ' + $RootPid + ' 的状态，无法确认它已经退出，按可能还活着处理。').Trim()
    }
    return [pscustomobject]@{ Ok = $gone; Code = $code; Message = $msg }
}

function Report-StopFailure {
    param($State, $Result)
    $time = (Get-Date).ToString('s')
    $text = @(
        ('停止失败（' + $time + '）'),
        ('Wiki 进程号 ' + $State.pid + '，端口 ' + $State.port + '，数据目录 ' + $DataFull),
        ('taskkill 退出码 ' + $Result.Code + '；输出：' + $Result.Message),
        '这份记录（wiki.json）保留着，不会被删除，所以现在不能再启动第二个。',
        '下一步：',
        '  1. 关掉所有运行 Wiki 的窗口，或用“以管理员身份运行”的 PowerShell 再执行一次 -Stop。',
        ('  2. 还不行就在任务管理器里结束进程号 ' + $State.pid + ' 和它的子进程，然后再执行一次 -Stop（记录会自行判为过期并清掉）。')
    ) -join "`r`n"
    [System.IO.File]::WriteAllText($StopNote, $text, $Utf8NoBom)
    Write-Host '停止没有成功：' -ForegroundColor Red
    Write-Host $text
    Write-Host ('（以上内容也写在 ' + $StopNote + '）')
}

# ---- lock -------------------------------------------------------------------------------------
function Enter-Lock {
    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    $deadline = (Get-Date).AddSeconds(150)
    $told = $false
    while ($true) {
        $h = $null
        try {
            $h = [System.IO.File]::Open($LockFile, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
        } catch [System.UnauthorizedAccessException] {
            Write-Host ('没有权限打开锁文件 ' + $LockFile + '：' + $_.Exception.Message) -ForegroundColor Red
            Write-Host '这是权限问题，不是别的窗口在占用。检查数据目录的写权限，或用 -DataDir 换一个自己能写的短路径。'
            return $false
        } catch [System.IO.IOException] {
            $h = $null   # sharing violation: another window holds the lock, wait and retry
        } catch {
            Write-Host ('无法打开锁文件 ' + $LockFile + '：' + $_.Exception.Message) -ForegroundColor Red
            return $false
        }
        if ($h) { return $h }
        if (-not $told) { Write-Host '另一个窗口正在启动或停止这个数据目录的 Wiki，等它做完……' -ForegroundColor Yellow; $told = $true }
        if ((Get-Date) -gt $deadline) { return $null }
        Start-Sleep -Milliseconds 500
    }
}

function Start-WikiMain {
    # ---- -Stop -----------------------------------------------------------------------
    if ($Stop) {
        $inst = Get-InstanceState
        switch ($inst.Status) {
            'none' { Write-Host ('这个数据目录没有记录在运行的 Wiki：' + $DataFull); return 0 }
            'stale' {
                Remove-Item -LiteralPath $StateFile -Force -ErrorAction SilentlyContinue
                Remove-Item -LiteralPath $StopNote -Force -ErrorAction SilentlyContinue
                Write-Host ($inst.Reason + '。没有结束任何进程，只清掉了过期记录。') -ForegroundColor Yellow
                return 0
            }
            'unknown' {
                Write-Host ('无法确认归属，没有动任何进程：' + $inst.Reason) -ForegroundColor Red
                Write-Host ('确认没有 Wiki 在运行后，手工删除记录文件即可：' + $StateFile)
                return 1
            }
        }
        $res = Stop-Tree ([int]$inst.State.pid) ([int]$inst.State.port)
        if (-not $res.Ok) { Report-StopFailure $inst.State $res; return 1 }
        Remove-Item -LiteralPath $StateFile -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $StopNote -Force -ErrorAction SilentlyContinue
        Write-Host ('已停止 Wiki（进程号 ' + $inst.State.pid + '，端口 ' + $inst.State.port + '）。') -ForegroundColor Green
        return 0
    }

    # ---- Required checks (also for -CheckOnly) -------------------------------------------
    $results = @(& $Doctor -DataDir $DataDir -Port $Port -Python $Python -PassThru -Quiet -SkipCodex)
    $failed = @($results | Where-Object { $_.Level -eq '必需' -and -not $_.Ok })
    if ($failed.Count -gt 0) {
        Write-Host '启动前检查没通过，先处理下面这些：' -ForegroundColor Red
        foreach ($item in $failed) {
            Write-Host ('  - ' + $item.Name + '：' + $item.Message) -ForegroundColor Red
            Write-Host ('    怎么修：' + $item.Fix)
        }
        Write-Host '处理完再运行一次。想看完整清单：powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\doctor.ps1'
        return 1
    }
    $py = ($results | Where-Object { $_.Id -eq 'python' } | Select-Object -First 1).Extra
    if (-not $py) { Write-Host '没有可用的 Python。' -ForegroundColor Red; return 1 }
    if (-not (Test-Path -LiteralPath $Helper)) { Write-Host ('找不到 helper 文件：' + $Helper) -ForegroundColor Red; return 1 }
    $helperSha = (Get-Sha256Hex $Helper)

    # ---- -PrintCommand: show the command line, create and start nothing -------------------------------
    if ($PrintCommand) {
        Write-Host ('ARA-MODE: ' + $ModeName)
        Write-Host ('ARA-COMMAND: "' + $py + '" ' + (Get-RunArgs $helperSha $Port))
        return 0
    }

    foreach ($name in @('projects', 'ui-state', 'incoming', 'launcher')) {
        New-Item -ItemType Directory -Force -Path (Join-Path $DataFull $name) | Out-Null
    }

    # ---- -CheckOnly: no lock, no start; runs the preflight even when a Wiki is running ----
    if ($CheckOnly) {
        $chosenCheck = $null
        for ($c = $Port; $c -lt ($Port + 50) -and $c -le 65535; $c++) { if (Test-PortFree $c) { $chosenCheck = $c; break } }
        if (-not $chosenCheck) { Write-Host ('从 ' + $Port + ' 起连续 50 个端口都被占用，请用 -Port 指定其他端口。') -ForegroundColor Red; return 1 }
        $r = Invoke-Sync $py ((Get-RunArgs $helperSha $chosenCheck) + ' --check-only') $Repo
        if ($r.Code -ne 0) {
            Write-Host '-CheckOnly：run_v9.py --check-only 没通过。' -ForegroundColor Red
            Write-Host $r.Err
            Write-Host $r.Out
            return 1
        }
        Write-Host '-CheckOnly：检查通过，什么都没启动。' -ForegroundColor Green
        Write-Host ('  Python：' + $py)
        Write-Host ('  数据目录：' + $DataFull + '（已建空子目录 projects、ui-state、incoming、launcher）')
        $inst = Get-InstanceState
        switch ($inst.Status) {
            'running' { Write-Host ('  这个数据目录已有 Wiki 在运行：http://127.0.0.1:' + [int]$inst.State.port + '/  （进程号 ' + [int]$inst.State.pid + '），正式启动会直接复用它。') }
            'none' { Write-Host ('  将使用的地址：http://127.0.0.1:' + $chosenCheck + '/') }
            default { Write-Host ('  注意：已有记录但状态是 ' + $inst.Status + '：' + $inst.Reason) -ForegroundColor Yellow }
        }
        if ($Real) { Write-Host '  模式：真实（只做了检查；真正启动时会联网、调用模型）' } else { Write-Host '  模式：零额度（不接模型、不接 Codex）' }
        Write-Host ('  预检回执：' + $r.Out)
        return 0
    }

    # ---- Start under the data-directory lock -------------------------------------------------
    $lock = Enter-Lock
    if ($lock -is [bool]) { return 1 }
    if (-not $lock) {
        Write-Host '等了 150 秒，另一个窗口还没做完启动或停止。先看看它，不要重复运行。' -ForegroundColor Red
        return 1
    }
    try {
        $inst = Get-InstanceState
        switch ($inst.Status) {
            'running' {
                if ($Real) {
                    Write-Host '[real-already-running] 这个数据目录已有 Wiki 在运行。-Real 不复用旧实例，先停掉它再启动。' -ForegroundColor Red
                    Write-Host ('powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop -DataDir "' + $DataDir + '"')
                    return 1
                }
                $runningMode = 'zero-quota'
                if ($inst.State.mode) { $runningMode = [string]$inst.State.mode }
                if ($runningMode -ne $ModeName) {
                    Write-Host ('[mode-mismatch] 这个数据目录已有 Wiki 在运行，模式是 ' + $runningMode + '，和这次要的 ' + $ModeName + ' 不一样，所以没有复用也没有再起一个。') -ForegroundColor Red
                    Write-Host ('先停掉它再重新启动：powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop -DataDir "' + $DataDir + '"')
                    return 1
                }
                $url = 'http://127.0.0.1:' + [int]$inst.State.port + '/'
                Write-Host ('这个数据目录的 Wiki 已在运行，直接使用：' + $url + '  （进程号 ' + [int]$inst.State.pid + '）') -ForegroundColor Green
                if ($Open) { Start-Process $url }
                return 0
            }
            'stale' {
                Write-Host ($inst.Reason + '，清掉过期记录后重新启动（没有动那个进程）。') -ForegroundColor Yellow
                Remove-Item -LiteralPath $StateFile -Force -ErrorAction SilentlyContinue
            }
            'unresponsive' {
                Write-Host ('这个数据目录已记录的 Wiki 进程还活着但现在没响应，所以不再起第二个：' + $inst.Reason) -ForegroundColor Red
                Write-Host ('等一会儿再运行一次；一直不行就先停掉它：powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop -DataDir "' + $DataDir + '"')
                return 1
            }
            'unknown' {
                Write-Host ('无法确认已有记录的归属，没有启动也没有动任何进程：' + $inst.Reason) -ForegroundColor Red
                Write-Host ('确认没有 Wiki 在运行后，手工删除记录文件再重试：' + $StateFile)
                return 1
            }
        }

        $chosen = $null
        for ($candidate = $Port; $candidate -lt ($Port + 50) -and $candidate -le 65535; $candidate++) {
            if (Test-PortFree $candidate) { $chosen = $candidate; break }
        }
        if (-not $chosen) { Write-Host ('从 ' + $Port + ' 起连续 50 个端口都被占用，请用 -Port 指定其他端口。') -ForegroundColor Red; return 1 }
        if ($chosen -ne $Port) { Write-Host ('端口 ' + $Port + ' 被占用，改用 ' + $chosen + '（没有动占用它的程序）。') -ForegroundColor Yellow }

        $stamp = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6)
        $outLog = Join-Path $StateDir ('wiki-' + $stamp + '.out.log')
        $errLog = Join-Path $StateDir ('wiki-' + $stamp + '.err.log')
        if ($Real) { Write-Host '正在启动 Wiki（真实模式：会联网、会调用模型）……' } else { Write-Host '正在启动 Wiki（零额度模式）……' }
        # Start through cmd.exe + ShellExecute so the Wiki inherits none of this script's
        # handles (neither the output pipe of a caller nor the lock file). cmd redirects
        # the two logs itself.
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $env:ComSpec
        $psi.Arguments = '/c ""' + $py + '" ' + (Get-RunArgs $helperSha $chosen) + ' >"' + $outLog + '" 2>"' + $errLog + '""'
        $psi.WorkingDirectory = $Repo
        $psi.UseShellExecute = $true
        $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $proc = [System.Diagnostics.Process]::Start($psi)
        $procInfo = Get-ProcInfo $proc.Id
        if (-not $procInfo -or -not $procInfo.Created) {
            # Its identity cannot be read back, so it cannot be recorded. It is the process this
            # script just started and $proc is still open (so the id cannot have been reused),
            # which makes it safe to end it right here instead of leaving it behind.
            Write-Host '启动后读不到新进程的信息，无法登记它，按失败处理，并结束刚启动的这个进程。' -ForegroundColor Red
            $res = Stop-Tree $proc.Id 0
            if ($res.Ok) {
                Write-Host '已结束它（没有留下记录）。再运行一次试试；日志：' -NoNewline
                Write-Host $StateDir
            } else {
                Write-Host ('没能结束它（taskkill 退出码 ' + $res.Code + '）。请在任务管理器里手工结束进程号 ' + $proc.Id + ' 和它的子进程；日志：' + $StateDir) -ForegroundColor Red
            }
            return 1
        }
        # Record the instance right away (before readiness), so an interrupted start leaves
        # a record that a later run recognises instead of an unrecorded orphan.
        $url = 'http://127.0.0.1:' + $chosen + '/'
        $state = [ordered]@{ pid = $proc.Id; process_started_filetime = $procInfo.Created.ToFileTimeUtc(); port = $chosen; url = $url; started = (Get-Date).ToString('s'); data_dir = $DataFull; python = $py; mode = $ModeName; phase = 'starting' }
        Write-State $state

        $ready = $false
        $deadline = (Get-Date).AddSeconds(90)
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 500
            if ((Test-Path -LiteralPath $outLog) -and (Select-String -LiteralPath $outLog -Pattern 'local-V7-Wiki-ready' -SimpleMatch -Quiet)) { $ready = $true; break }
            if ($proc.HasExited) { break }
        }
        # Verify what is really listening: it must be our own process tree, on our port.
        $verified = $false
        if ($ready) {
            $tree = Get-TreePids $proc.Id
            $verified = ((@(Get-ListenerPids $chosen | Where-Object { $tree -contains $_ }).Count -gt 0) -and (Test-WikiResponds $chosen))
        }
        if (-not $verified) {
            $res = $null
            if (-not $proc.HasExited -or (Get-TreePids $proc.Id).Count -gt 1) { $res = Stop-Tree $proc.Id 0 }
            Write-Host '启动没有成功。日志末尾：' -ForegroundColor Red
            if (Test-Path -LiteralPath $errLog) { Get-Content -LiteralPath $errLog -Encoding UTF8 -Tail 15 }
            if (Test-Path -LiteralPath $outLog) { Get-Content -LiteralPath $outLog -Encoding UTF8 -Tail 5 }
            Write-Host ('完整日志：' + $StateDir)
            if (-not $res -or $res.Ok) {
                Remove-Item -LiteralPath $StateFile -Force -ErrorAction SilentlyContinue
            }
            if ($res -and -not $res.Ok) {
                Write-Host ('刚启动的进程（进程号 ' + $proc.Id + '）没能结束，请在任务管理器里手工结束它和它的子进程。') -ForegroundColor Red
            }
            return 1
        }

        $state.Remove('phase')
        Write-State $state
        Remove-Item -LiteralPath $StopNote -Force -ErrorAction SilentlyContinue

        Write-Host ('Wiki 已启动：' + $url) -ForegroundColor Green
        Write-Host ('  进程号 ' + $proc.Id + '；数据目录 ' + $DataFull + '；日志 ' + $StateDir)
        if ($Real) { Write-Host '  模式：真实（会联网检索、会调用模型，花额度；每一步仍要在页面授权）。' } else { Write-Host '  模式：零额度（不接模型、不接 Codex，也不做任何检索）。' }
        Write-Host ('  停止：powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop -DataDir "' + $DataDir + '"')
        if ($Open) { Start-Process $url }
        return 0
    } finally {
        $lock.Dispose()
    }
}

function Get-RunArgs {
    param([string]$HelperSha, [int]$PortNumber)
    $limitsPath = $Limits
    if ($Real) { $limitsPath = $RealLimitsFile }
    $text = '-X utf8 "' + $RunV9 + '" --repo "' + $Repo + '" --source-helper-sha256 ' + $HelperSha +
        ' --projects-root "' + $ProjectsRoot + '"' +
        ' --ui-state-root "' + (Join-Path $DataFull 'ui-state') + '"' +
        ' --incoming-root "' + (Join-Path $DataFull 'incoming') + '"' +
        ' --run-limits "' + $limitsPath + '" --port ' + $PortNumber
    if ($Real) {
        # Paths and the hash only; the files themselves are read by the Wiki, never by this script.
        $text += ' --stage1-query-runtime "' + $RealQueryRuntime + '" --stage1-query-runtime-sha256 ' + $RealSha +
            ' --stage1-materials-root "' + $RealMaterials + '"' +
            ' --enable-public-sources --enable-content-model --model ' + $Model +
            ' --codex "' + $RealCodex + '" --codex-home "' + $RealCodexHome + '"' +
            ' --source-cap-seconds ' + $SourceCapSeconds + ' --model-cap-seconds ' + $ModelCapSeconds
        if ($EnableRunGrant) { $text += ' --enable-stage1-run' }
    }
    return $text
}

# ---- -Real: explicit inputs, hash check, confirmation ------------------------------------------------
# Returns 0 to go on, otherwise the exit code. Starts and creates nothing.
function Initialize-Real {
    param([bool]$AskConfirmation)
    # Same upper limits as the launcher (run-project-workspace.py): source 1..300, model 1..600. Checked here so the message is readable.
    # Taken as text so that "abc" or a huge number gets the same readable message as 0 or 601 (exit 2), not a type-conversion error.
    foreach ($cap in @(@('SourceCapSeconds', 'source-cap', $SourceCapSeconds, 300), @('ModelCapSeconds', 'model-cap', $ModelCapSeconds, 600))) {
        $text = [string]$cap[2]
        if ($text -notmatch '^[0-9]{1,6}$' -or [int]$text -lt 1 -or [int]$text -gt $cap[3]) {
            Write-Host ('[real-bad-' + $cap[1] + '] -' + $cap[0] + ' 要是 1 到 ' + $cap[3] + ' 之间的整数（启动器的上限就是 ' + $cap[3] + '），现在是 "' + $text + '"。') -ForegroundColor Red
            return 2
        }
    }
    $script:SourceCapSeconds = [int]$SourceCapSeconds
    $script:ModelCapSeconds = [int]$ModelCapSeconds
    $missing = @()
    if (-not $DataDirGiven) { $missing += @('DataDir', '数据根 -DataDir') }
    if (-not $QueryRuntime) { $missing += @('QueryRuntime', '配置文件路径 -QueryRuntime（别名 -ConfigFile）') }
    if (-not $QueryRuntimeSha256) { $missing += @('QueryRuntimeSha256', '配置文件的 sha256 -QueryRuntimeSha256（别名 -ConfigSha256）') }
    if (-not $Codex) { $missing += @('Codex', 'Codex 可执行文件路径 -Codex') }
    if (-not $CodexHome) { $missing += @('CodexHome', '专用 CODEX_HOME 路径 -CodexHome') }
    if (-not $RunLimits) { $missing += @('RunLimits', '运行上限文件 -RunLimits（没有默认值，不能用零额度文件）') }
    if (-not $Model) { $missing += @('Model', '模型名 -Model（Wiki 没有它就不能接模型）') }
    if ($missing.Count -gt 0) {
        Write-Host '-Real 缺少必须显式给出的项，什么都没有启动：' -ForegroundColor Red
        for ($i = 0; $i -lt $missing.Count; $i += 2) { Write-Host ('  [real-missing:' + $missing[$i] + '] ' + $missing[$i + 1]) -ForegroundColor Red }
        return 2
    }
    $problems = @()
    foreach ($pair in @(@('QueryRuntime', $QueryRuntime), @('Codex', $Codex), @('CodexHome', $CodexHome), @('RunLimits', $RunLimits), @('MaterialsRoot', $MaterialsRoot), @('DataDir', $DataDir))) {
        if ($pair[1] -and $pair[1].Contains('"')) { $problems += ('[real-bad-path:' + $pair[0] + '] 路径里不能有双引号') }
    }
    if ($Model -notmatch '^[A-Za-z0-9_.:-]{1,128}$') { $problems += '[real-bad-model] 模型名只能含字母、数字和 _ . : -（最长 128）' }
    if ($QueryRuntimeSha256 -notmatch '^[0-9A-Fa-f]{64}$') { $problems += '[real-bad-sha] -QueryRuntimeSha256 要是 64 位十六进制' }
    if ($problems.Count -gt 0) {
        foreach ($line in $problems) { Write-Host ('  ' + $line) -ForegroundColor Red }
        return 2
    }
    $script:RealQueryRuntime = [System.IO.Path]::GetFullPath($QueryRuntime)
    $script:RealCodex = [System.IO.Path]::GetFullPath($Codex)
    $script:RealCodexHome = [System.IO.Path]::GetFullPath($CodexHome).TrimEnd('\')
    $script:RealLimitsFile = [System.IO.Path]::GetFullPath($RunLimits)
    if ($MaterialsRoot) { $script:RealMaterials = [System.IO.Path]::GetFullPath($MaterialsRoot).TrimEnd('\') } else { $script:RealMaterials = Join-Path $DataFull 'materials' }
    $script:RealSha = $QueryRuntimeSha256.ToLower()
    if (-not (Test-Path -LiteralPath $RealQueryRuntime -PathType Leaf)) { $problems += ('[real-not-found:QueryRuntime] 找不到配置文件：' + $RealQueryRuntime) }
    if (-not (Test-Path -LiteralPath $RealCodex -PathType Leaf)) { $problems += ('[real-not-found:Codex] 找不到 Codex 可执行文件（要给文件路径）：' + $RealCodex) }
    if (-not (Test-Path -LiteralPath $RealCodexHome -PathType Container)) { $problems += ('[real-not-found:CodexHome] 找不到 CODEX_HOME 目录：' + $RealCodexHome) }
    elseif (-not (Test-Path -LiteralPath (Join-Path $RealCodexHome 'config.toml') -PathType Leaf)) { $problems += ('[real-not-found:CodexHome] CODEX_HOME 里没有 config.toml（只检查存在，不读内容）：' + $RealCodexHome) }
    if (-not (Test-Path -LiteralPath $RealLimitsFile -PathType Leaf)) { $problems += ('[real-not-found:RunLimits] 找不到运行上限文件：' + $RealLimitsFile) }
    if (-not (Test-Path -LiteralPath $RealMaterials -PathType Container)) { $problems += ('[real-not-found:MaterialsRoot] 材料目录不存在（脚本不替你建）：' + $RealMaterials) }
    if ($problems.Count -gt 0) {
        foreach ($line in $problems) { Write-Host ('  ' + $line) -ForegroundColor Red }
        return 2
    }
    # The one file whose bytes are looked at: hash only, compared with the value you gave.
    $actual = (Get-Sha256Hex $RealQueryRuntime)
    if ($actual -ne $RealSha) {
        Write-Host ('[real-sha-mismatch] 配置文件的 sha256 和给定值不一致，拒绝启动。实际 ' + $actual + '，给定 ' + $RealSha) -ForegroundColor Red
        return 2
    }
    # The five numbers are read for display; the file is the run-limits file, not a credential.
    $numbers = $null
    $limitsError = ''
    try { $numbers = ConvertFrom-JsonText ([System.IO.File]::ReadAllText($RealLimitsFile, [System.Text.Encoding]::UTF8)) } catch { $numbers = $null; $limitsError = $_.Exception.Message }
    $keys = @('model_calls', 'search_calls', 'source_reads', 'rounds', 'seconds')
    $ok = [bool]$numbers
    if ($ok) {
        $names = @($numbers.PSObject.Properties.Name)
        if ($names.Count -ne $keys.Count) { $ok = $false }
        foreach ($k in $keys) { if ($names -notcontains $k) { $ok = $false } elseif (-not ($numbers.$k -is [int] -or $numbers.$k -is [long]) -or $numbers.$k -lt 0) { $ok = $false } }
    }
    if (-not $ok) {
        Write-Host ('[real-bad-limits] 运行上限文件要正好有这五项，且是非负整数：' + ($keys -join '、') + $(if ($limitsError) { '（读文件失败：' + $limitsError + '）' } else { '' })) -ForegroundColor Red
        return 2
    }
    if (@($keys | Where-Object { $numbers.$_ -gt 0 }).Count -eq 0) {
        Write-Host '[real-zero-limits] 运行上限全是 0：这是零额度文件，真实运行用不上。去掉 -Real，或换一个非零的上限文件。' -ForegroundColor Red
        return 2
    }
    if ($AskConfirmation -or $PrintCommand) {
        # Never reuse a running Wiki for -Real: it may hold other limits or another model than the ones confirmed here.
        $running = Get-InstanceState
        if ($running.Status -eq 'running') {
            Write-Host ('[real-already-running] 这个数据目录已有 Wiki 在运行（进程号 ' + [int]$running.State.pid + '，端口 ' + [int]$running.State.port + '）。-Real 不复用旧实例，因为它的额度和模型可能和这次确认的不一样。先停掉它再来：') -ForegroundColor Red
            Write-Host ('powershell -NoProfile -ExecutionPolicy Bypass -File harness-ui\Start-Wiki.ps1 -Stop -DataDir "' + $DataDir + '"')
            return 1
        }
    }
    if (-not $AskConfirmation) { return 0 }
    Write-Host ''
    Write-Host '=== 真实运行确认 ===' -ForegroundColor Yellow
    Write-Host '这会让 Wiki：'
    Write-Host '  - 联网：检索公开文献、读取公开来源；'
    Write-Host ('  - 调用模型：通过 Codex 呼叫模型 ' + $Model + '，用你自己的 CODEX_HOME 里的登录，会花额度。')
    Write-Host ('额度上限（读自 ' + $RealLimitsFile + '）：模型调用 ' + $numbers.model_calls + ' 次；检索 ' + $numbers.search_calls + ' 次；读取来源 ' + $numbers.source_reads + ' 次；轮数 ' + $numbers.rounds + '；总秒数 ' + $numbers.seconds + '。')
    # Advisory only, never blocks: one shared reservation has to cover the plan, every source acquisition and every model reading.
    $modelCap = [long]$ModelCapSeconds; $sourceCap = [long]$SourceCapSeconds
    $needSeconds = $modelCap + [long]$numbers.source_reads * ($modelCap + $sourceCap)
    if ([long]$numbers.seconds -lt $needSeconds) {
        Write-Host ('提示：运行上限里的总秒数是 ' + $numbers.seconds + '，按这次的设置估算整段需要约 ' + $needSeconds + ' 秒 = 规划 ' + $ModelCapSeconds + ' + 读取来源 ' + $numbers.source_reads + ' 次 x (模型阅读 ' + $ModelCapSeconds + ' + 取源 ' + $SourceCapSeconds + ')。不够的话后面的步骤会因总秒数用完而停下。只是提示，不会拦住启动。') -ForegroundColor Yellow
        Write-Host ('ARA-REAL-SECONDS-HINT: have=' + $numbers.seconds + ' need=' + $needSeconds)
    }
    Write-Host ('数据根：' + $DataFull)
    Write-Host ('配置文件：' + $RealQueryRuntime + '（sha256 已核对一致）')
    Write-Host ('Codex：' + $RealCodex + '；CODEX_HOME：' + $RealCodexHome)
    if ($EnableRunGrant) {
        Write-Host '  - 页面将可以创建整轮运行许可（-EnableRunGrant）：一份许可可以覆盖多个步骤，例如让后台依次检索、取原文和模型阅读全文。' -ForegroundColor Yellow
        Write-Host 'ARA-REAL-RUN-GRANT: yes'
    } else {
        Write-Host '没有开 -EnableRunGrant：页面不能创建整轮运行许可，只能逐步授权。'
        Write-Host 'ARA-REAL-RUN-GRANT: no'
    }
    Write-Host '这些只是注册，不是授权：每一步仍要在页面里授权。'
    # Plain-ASCII twin of the confirmation, so a wrapper or a test can check it in any console code page.
    Write-Host 'ARA-REAL-NETWORK: yes'
    Write-Host ('ARA-REAL-MODEL-CALLS: yes model=' + $Model)
    Write-Host ('ARA-REAL-LIMITS: model_calls=' + $numbers.model_calls + ' search_calls=' + $numbers.search_calls + ' source_reads=' + $numbers.source_reads + ' rounds=' + $numbers.rounds + ' seconds=' + $numbers.seconds)
    $word = $ConfirmReal
    if (-not $word) {
        try { $word = Read-Host '确认请输入 START-REAL，其他任何输入都会取消' } catch { $word = '' }
    }
    if ($word -cne 'START-REAL') {
        Write-Host '[real-declined] 没有输入确认词，已取消，什么都没有启动。' -ForegroundColor Red
        return 1
    }
    Write-Host 'ARA-REAL-CONFIRMED'
    return 0
}

if ($Real -and -not $Stop) {
    $realCode = @(Initialize-Real (-not $CheckOnly))[-1]
    if ($realCode -ne 0) { exit $realCode }
}

# Stop needs the lock too, so it cannot interleave with a start.
if ($Stop -and (Test-Path -LiteralPath $StateDir)) {
    $lock = Enter-Lock
    if ($lock -is [bool]) { exit 1 }
    if (-not $lock) { Write-Host '等了 150 秒，另一个窗口还没做完启动或停止。' -ForegroundColor Red; exit 1 }
    try { $code = @(Start-WikiMain)[-1] } finally { $lock.Dispose() }
    exit $code
}
$code = @(Start-WikiMain)[-1]
exit $code
