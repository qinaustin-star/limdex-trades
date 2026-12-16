$ErrorActionPreference = 'Stop'

$build = Join-Path $PSScriptRoot 'build'
$package = Join-Path $build 'startup-dist/UnifiedApp'
$install = Join-Path $PSScriptRoot 'dist'
$exe = Join-Path $install 'UnifiedApp.exe'
$runtime = Join-Path $install '_internal'
$stagedExe = Join-Path $package 'UnifiedApp.exe'
$stagedRuntime = Join-Path $package '_internal'
if (!(Test-Path -LiteralPath $stagedExe -PathType Leaf) -or
    !(Test-Path -LiteralPath $stagedRuntime -PathType Container)) {
    throw "Expected a complete staged build in $package"
}

$lock = [IO.File]::Open((Join-Path $build 'install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
$scratch = Join-Path $build ('install-' + [guid]::NewGuid().ToString('N'))
try {
    if ((Test-Path -LiteralPath $exe) -and (Get-Process -Name UnifiedApp -ErrorAction SilentlyContinue)) {
        throw "Limdex Trades is open. Close it and run install-build.ps1 to install the staged build."
    }

    $null = New-Item -ItemType Directory -Path $scratch
    $preparedExe = Join-Path $scratch 'UnifiedApp.exe'
    $preparedRuntime = Join-Path $scratch '_internal'
    Copy-Item -LiteralPath $stagedExe -Destination $preparedExe
    Copy-Item -LiteralPath $stagedRuntime -Destination $preparedRuntime -Recurse
    $null = New-Item -ItemType Directory -Path $install -Force

    if ((Test-Path -LiteralPath $exe) -and (Get-Process -Name UnifiedApp -ErrorAction SilentlyContinue)) {
        throw "Limdex Trades opened during installation. Close it and run install-build.ps1 again."
    }

    $backup = Join-Path (Join-Path $build 'rollback') ('UnifiedApp-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    $backupRuntime = Join-Path $backup '_internal'
    $hadRuntime = Test-Path -LiteralPath $runtime -PathType Container
    $hadExe = Test-Path -LiteralPath $exe -PathType Leaf
    if ($hadRuntime -or $hadExe) {
        $null = New-Item -ItemType Directory -Path $backup
    }
    if ($hadRuntime) {
        [IO.Directory]::Move($runtime, $backupRuntime)
    }
    try {
        [IO.Directory]::Move($preparedRuntime, $runtime)
        if ($hadExe) {
            [IO.File]::Replace($preparedExe, $exe, (Join-Path $backup 'UnifiedApp.exe'))
        } else {
            [IO.File]::Move($preparedExe, $exe)
        }
    } catch {
        if (!(Test-Path -LiteralPath $preparedRuntime) -and (Test-Path -LiteralPath $runtime)) {
            [IO.Directory]::Move($runtime, $preparedRuntime)
        }
        if ($hadRuntime) {
            [IO.Directory]::Move($backupRuntime, $runtime)
        }
        throw
    }
    Write-Output "Installed $exe"
    if ($hadExe) {
        Write-Output "Previous build: $backup"
    }
} finally {
    try {
        if (Test-Path -LiteralPath $scratch) {
            $temp = Get-Item -LiteralPath $scratch
            $buildRoot = (Resolve-Path -LiteralPath $build).Path
            if ($temp.Parent.FullName -eq $buildRoot -and $temp.PSIsContainer -and
                !($temp.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                Remove-Item -LiteralPath $temp.FullName -Recurse -Force
            }
        }
    } finally {
        $lock.Dispose()
    }
}
