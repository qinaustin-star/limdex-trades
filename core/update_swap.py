"""Hand off a verified Windows update after the user agrees to restart."""
import ctypes
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading


# This constant runs in the system PowerShell after the app closes. Arguments
# are data in a private child environment, never interpolated into a command.
_SWAP = r"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = $env:LIMDEX_SWAP_ROOT
$stage = $env:LIMDEX_SWAP_STAGE
$exe = $env:LIMDEX_SWAP_EXE
$digest = $env:LIMDEX_SWAP_SHA256
$trades = $exe -ceq 'UnifiedApp.exe'
$mutexName = if ($trades) { 'Local\UnifiedApps.TradeBot' } else { 'Local\UnifiedApps.Rolimons' }
$items = @($exe, '_internal', 'LICENSE', 'README.txt', 'ATTRIBUTION.txt',
           'THIRD_PARTY_NOTICES.txt', 'BUILD.json', 'SHA256SUMS.txt')
if ($trades) { $items += 'resources/Values.txt' }
$backup = [IO.Path]::Combine([IO.Path]::GetDirectoryName($root),
    'Limdex-recovery-' + [guid]::NewGuid().ToString('N'))

function Assert-PlainPath($path, $directory) {
    $flags = [IO.File]::GetAttributes($path)
    if (($flags -band [IO.FileAttributes]::ReparsePoint) -or
        ([bool]($flags -band [IO.FileAttributes]::Directory) -ne $directory)) {
        throw 'Unexpected link or file type.'
    }
}

function Assert-Roots {
    if ($exe -cnotin @('UnifiedApp.exe', 'RolimonsApp.exe') -or
        $root -eq $stage -or [IO.Path]::GetDirectoryName($root) -ne [IO.Path]::GetDirectoryName($stage)) {
        throw 'Invalid update destination.'
    }
    foreach ($dir in $root, $stage) {
        for ($path = $dir; $path; $path = [IO.Path]::GetDirectoryName($path)) {
            Assert-PlainPath $path $true
        }
    }
}

function Assert-Installation {
    $installed = [IO.Path]::Combine($root, $exe)
    Assert-PlainPath $installed $false
    if ($installedDigest -and (Get-FileDigest $installed) -ne $installedDigest) {
        throw 'The installed executable changed during restart.'
    }
    $runtime = [IO.Path]::Combine($root, '_internal')
    Assert-PlainPath $runtime $true
    # Inspect program files only. Settings and unrelated folders stay put.
    $pending = [Collections.Generic.Stack[string]]::new()
    $pending.Push($runtime)
    while ($pending.Count) {
        foreach ($entry in [IO.Directory]::GetFileSystemEntries($pending.Pop())) {
            $flags = [IO.File]::GetAttributes($entry)
            if ($flags -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked runtime.' }
            if ($flags -band [IO.FileAttributes]::Directory) { $pending.Push($entry) }
        }
    }
    if ($trades) {
        $resources = [IO.Path]::Combine($root, 'resources')
        if (Test-Path -LiteralPath $resources) { Assert-PlainPath $resources $true }
    }
}

function Get-FileDigest($path) {
    $stream = [IO.File]::OpenRead($path)
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose() }
}

# Walk actual files only. Never open a path supplied by a manifest.
function Test-Member($folder, $name) {
    $path = [IO.Path]::Combine($folder, $name)
    $dir = [IO.Directory]::Exists($path)
    Assert-PlainPath $path $dir
    if ($dir) {
        if ($name -cne '_internal' -and !$name.StartsWith('_internal/')) {
            throw 'Unexpected directory.'
        }
        $children = [IO.Directory]::GetFileSystemEntries($path)
        if (!$children.Length) { throw 'Unexpected empty directory.' }
        foreach ($child in $children) {
            Test-Member $folder ($name + '/' + [IO.Path]::GetFileName($child))
        }
    } elseif ($name -cne 'SHA256SUMS.txt') {
        if (!$hashes.ContainsKey($name) -or (Get-FileDigest $path) -ne $hashes[$name]) {
            throw 'Unlisted or damaged update file.'
        }
        $null = $hashes.Remove($name)
    }
}

function Assert-Payload($folder) {
    $list = [IO.Path]::Combine($folder, 'SHA256SUMS.txt')
    Assert-PlainPath $list $false
    $bytes = [IO.File]::ReadAllBytes($list)
    if ([BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') -ne $digest) {
        throw 'The update file list changed.'
    }
    $hashes = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
    foreach ($line in ([Text.Encoding]::UTF8.GetString($bytes).TrimEnd([char]10) -split '\n')) {
        if ($line -cnotmatch '^([a-f0-9]{64})  (.+)$') { throw 'Invalid update file list.' }
        $hashes.Add($Matches[2], $Matches[1])
    }
    if ($trades) {
        $resources = [IO.Path]::Combine($folder, 'resources')
        Assert-PlainPath $resources $true
        if ($folder -eq $stage -and [IO.Directory]::GetFileSystemEntries($resources).Length -ne 1) {
            throw 'Unexpected resource.'
        }
    }
    if ($folder -eq $stage -and [IO.Directory]::GetFileSystemEntries($folder).Length -ne $items.Count) {
        throw 'Unexpected package contents.'
    }
    Assert-PlainPath ([IO.Path]::Combine($folder, '_internal')) $true
    foreach ($name in $items) { Test-Member $folder $name }
    if ($hashes.Count) { throw 'Incomplete update package.' }
}

function Move-Member($from, $to, $name) {
    $source = [IO.Path]::Combine($from, $name)
    $target = [IO.Path]::Combine($to, $name)
    $dir = $name -eq '_internal'
    Assert-PlainPath $source $dir
    if ($dir) { [IO.Directory]::Move($source, $target) }
    else { [IO.File]::Move($source, $target) }
}

function Start-Limdex {
    $info = [Diagnostics.ProcessStartInfo]::new([IO.Path]::Combine($root, $exe), '--recovery-wait')
    $info.WorkingDirectory = $root
    $info.UseShellExecute = $false
    # A restarted frozen app must bootstrap its own runtime.
    $info.EnvironmentVariables['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    foreach ($key in 'ROOT', 'STAGE', 'EXE', 'SHA256', 'PID') {
        $info.EnvironmentVariables.Remove('LIMDEX_SWAP_' + $key)
    }
    $process = [Diagnostics.Process]::Start($info)
    $process.Dispose()
}

function Install-Payload {
    Assert-Roots
    Assert-Payload $stage
    Assert-Installation
    if (Test-Path -LiteralPath $backup) { throw 'Unexpected recovery path.' }
    $null = [IO.Directory]::CreateDirectory($backup)
    Assert-PlainPath $backup $true
    if ($trades) {
        foreach ($folder in $root, $backup) {
            $resources = [IO.Path]::Combine($folder, 'resources')
            $null = [IO.Directory]::CreateDirectory($resources)
            Assert-PlainPath $resources $true
        }
    }
    $saved = @()
    $placed = @()
    try {
        # Remove the old entry point first. Install the new one last.
        foreach ($name in $items) {
            if (Test-Path -LiteralPath ([IO.Path]::Combine($root, $name))) {
                Move-Member $root $backup $name
                $saved = @($name) + $saved
            }
        }
        foreach ($name in ($items[1..($items.Count - 1)] + @($exe))) {
            Move-Member $stage $root $name
            $placed = @($name) + $placed
        }
        Assert-Payload $root
        Start-Limdex
    } catch {
        foreach ($name in $placed) { Move-Member $root $stage $name }
        foreach ($name in $saved) { Move-Member $backup $root $name }
        throw
    }
}

function Invoke-Swap {
    $guard = [Threading.Mutex]::new($false, $mutexName)
    $owned = $false
    try {
        try { $owned = $guard.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $owned = $true }
        if (!$owned) { throw 'Another copy opened. Close it before updating.' }
        Install-Payload
    } finally {
        if ($owned) { $guard.ReleaseMutex() }
        $guard.Dispose()
    }
}

$sha = [Security.Cryptography.SHA256]::Create()
$installedDigest = $null
$ready = $false
try {
    $owner = [Diagnostics.Process]::GetProcessById([int]$env:LIMDEX_SWAP_PID)
    $null = $owner.Handle
    Assert-Roots
    Assert-Installation
    $installedDigest = Get-FileDigest ([IO.Path]::Combine($root, $exe))
    Assert-Payload $stage
    [Console]::WriteLine('READY')
    $ready = $true
    if (!$owner.WaitForExit(90000)) { exit 1 }
    Invoke-Swap
    # Remove only the empty staging directories. The backup stays available.
    try {
        if ($trades) { [IO.Directory]::Delete([IO.Path]::Combine($stage, 'resources')) }
        [IO.Directory]::Delete($stage)
    } catch {}
} catch {
    if ($ready) {
        Add-Type -AssemblyName System.Windows.Forms
        $message = 'Update failed. Check the app folder before reopening Limdex.'
        if ([IO.Directory]::Exists($backup)) {
            $message += [Environment]::NewLine + 'Recovery folder: ' + $backup
        }
        $null = [Windows.Forms.MessageBox]::Show($message, 'Limdex update')
    }
    exit 1
} finally {
    $sha.Dispose()
}
"""


def _validate(root, staged, exe, digest, parent_pid):
    if (exe not in ("UnifiedApp.exe", "RolimonsApp.exe")
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or parent_pid != os.getpid()
            or root / exe != Path(sys.executable)
            or root.parent != staged.parent or root == staged):
        raise ValueError("Invalid update handoff")
    for folder in (root, staged):
        if (not folder.is_absolute() or not re.fullmatch("[A-Za-z]:", folder.drive)
                or ".." in folder.parts or folder.parent == folder
                or folder.resolve(strict=True) != folder):
            raise ValueError("Use local application and staging folders")
        for path in (folder, *folder.parents):
            if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Linked update folders are unsupported")


def launch_swap(root: Path, staged: Path, exe: str, digest: str, parent_pid: int):
    """Return when the verified helper is waiting for this process to exit."""
    if os.name != "nt":
        raise OSError("The desktop updater requires Windows")
    _validate(root, staged, exe, digest, parent_pid)
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, LIMDEX_SWAP_ROOT=str(root), LIMDEX_SWAP_STAGE=str(staged),
               LIMDEX_SWAP_EXE=exe, LIMDEX_SWAP_SHA256=digest, LIMDEX_SWAP_PID=str(parent_pid))
    # PowerShell must not inherit PyInstaller's DLL search directory.
    frozen = getattr(sys, "frozen", False)
    if frozen:
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        worker = subprocess.Popen(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", _SWAP],
            cwd=shell.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
    finally:
        if frozen:
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
    # A failed or blocked PowerShell launch must never close the running app.
    ready = threading.Event()

    def wait_for_ready():
        with worker.stdout:
            if worker.stdout.readline().strip() == b"READY":
                ready.set()

    reader = threading.Thread(target=wait_for_ready, daemon=True)
    reader.start()
    reader.join(30)
    if not ready.is_set():
        if worker.poll() is None:
            worker.kill()
        worker.wait()
        raise OSError("Could not verify the staged update")
    return worker
