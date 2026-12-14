# Install GRAFT into an existing project. -Force replaces its entire .graft directory.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Target,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'Template\.graft'
if (-not (Test-Path -LiteralPath (Join-Path $source 'graft.py') -PathType Leaf)) {
    throw "Missing Template\.graft\graft.py. Run install.ps1 from a complete GRAFT checkout."
}
if (-not (Test-Path -LiteralPath $Target -PathType Container)) {
    throw "Target directory does not exist. Create it first: $Target"
}
$project = Get-Item -LiteralPath $Target -Force
if ($project -isnot [System.IO.DirectoryInfo]) {
    throw 'Target must be a filesystem directory.'
}
$destination = Join-Path $project.FullName '.graft'
$exists = Test-Path -LiteralPath $destination
if ($exists -and -not $Force) {
    throw "$destination already exists. Back up settings, state and logs, then use -Force to replace it."
}

# A Windows Store execution alias may precede a working interpreter on PATH.
$python = $null
foreach ($candidate in (Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
    try {
        $version = & $candidate.Source -I -S -c 'import sys; print(*sys.version_info[:3])' 2>$null
        if ($LASTEXITCODE -eq 0 -and $version -match '^(\d+) (\d+) (\d+)$') {
            $python = $candidate.Source
            $version = [version]($version.Replace(' ', '.'))
            break
        }
    } catch {
        continue
    }
}
if (-not $python -or $version -lt [version]'3.11') {
    throw 'GRAFT requires Python 3.11 or newer. Install it and check python.exe --version on PATH.'
}

# Compare resolved paths, including junctions in the project path, before copying.
$checkPaths = @'
from pathlib import Path
import sys
source, dest = (Path(p).resolve() for p in sys.argv[1:])
if source.is_relative_to(dest) or dest.is_relative_to(source):
    sys.exit('The target .graft directory overlaps the source template.')
'@
& $python -I -S -c $checkPaths $source $destination
if ($LASTEXITCODE -ne 0) { throw 'Choose a project outside Template\.graft.' }

function Assert-UnlinkedDirectory([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    $link = [System.IO.FileAttributes]::ReparsePoint
    if (-not $item.PSIsContainer -or ($item.Attributes -band $link) -or
        (Get-ChildItem -LiteralPath $Path -Force -Recurse -Attributes ReparsePoint)) {
        throw "Expected a directory without links or junctions: $Path"
    }
}

Assert-UnlinkedDirectory $source
if ($exists) { Assert-UnlinkedDirectory $destination }

function Copy-GraftDirectory([string]$From, [string]$To) {
    [System.IO.Directory]::CreateDirectory($To) | Out-Null
    foreach ($entry in (Get-ChildItem -LiteralPath $From -Force)) {
        if ($entry.Name -eq '__pycache__' -or $entry.Name -like '*.py[cod]') { continue }
        if ($From -eq $source -and $entry.Name -eq 'logs') { continue }
        if ($entry.PSIsContainer) {
            Copy-GraftDirectory $entry.FullName (Join-Path $To $entry.Name)
        } else {
            Copy-Item -LiteralPath $entry.FullName -Destination $To -Force
        }
    }
}

# Stage beside the destination so each rename stays on the same volume.
$id = [guid]::NewGuid().ToString('N')
$stage = Join-Path $project.FullName ".graft-new-$id"
$backup = Join-Path $project.FullName ".graft-old-$id"
try {
    Copy-GraftDirectory $source $stage
    $logs = [System.IO.Directory]::CreateDirectory((Join-Path $stage 'logs'))
    Copy-Item -LiteralPath (Join-Path $source 'logs\.gitkeep') -Destination $logs.FullName -Force
    if ($exists) {
        Rename-Item -LiteralPath $destination -NewName ".graft-old-$id" -Force
    }
    try {
        Rename-Item -LiteralPath $stage -NewName '.graft' -Force
    } catch {
        if ($exists -and -not (Test-Path -LiteralPath $destination)) {
            Rename-Item -LiteralPath $backup -NewName '.graft' -Force
        }
        throw
    }
    if ($exists) {
        Remove-Item -LiteralPath $backup -Recurse -Force
    }
} finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}

Write-Host "Installed GRAFT v0.9.0 in $destination (Python $version)."
Write-Host "Set-Location -LiteralPath '$($project.FullName.Replace("'", "''"))'"
Write-Host 'python.exe .\.graft\graft.py --mode semi'
Write-Host 'python.exe .\.graft\graft.py --mode auto --provider chatgpt'
Write-Host 'python.exe .\.graft\graft.py --mode auto --provider gemini'
