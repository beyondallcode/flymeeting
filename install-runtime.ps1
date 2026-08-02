[CmdletBinding()]
param(
    [string]$AppRoot = $PSScriptRoot,
    [string]$PythonLauncher = 'py'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Resolve-AppRoot([string]$Path) {
    if (-not [IO.Path]::IsPathRooted($Path)) {
        throw "AppRoot must be absolute: $Path"
    }
    return [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $Path).Path).TrimEnd('\', '/')
}

$app = Resolve-AppRoot $AppRoot
$developmentSignals = @(
    (Join-Path $app '.git'),
    (Join-Path $app '.flymeeting-development')
)
foreach ($signal in $developmentSignals) {
    if (Test-Path -LiteralPath $signal) {
        throw "Refusing release runtime installation from a development checkout ($signal). Run install.bat instead."
    }
}
$runtimeIdFile = Join-Path $app 'RUNTIME_ID.txt'
$requirements = Join-Path $app 'requirements.txt'
$requirementsLock = Join-Path $app 'requirements-lock.txt'
if (-not (Test-Path -LiteralPath $runtimeIdFile -PathType Leaf)) {
    throw "Missing RUNTIME_ID.txt: $runtimeIdFile"
}
if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) {
    throw "Missing requirements.txt: $requirements"
}
if (-not (Test-Path -LiteralPath $requirementsLock -PathType Leaf)) {
    throw "Missing requirements-lock.txt: $requirementsLock"
}
$runtimeId = (Get-Content -LiteralPath $runtimeIdFile -Raw -Encoding UTF8).Trim()
if ($runtimeId -notmatch '^[a-z0-9][a-z0-9._-]{0,63}$') {
    throw "Invalid runtime id: $runtimeId"
}

$appsRoot = Split-Path -Parent $app
$runtimesRoot = Join-Path $appsRoot 'runtimes'
$runtimeRoot = Join-Path $runtimesRoot $runtimeId
$runtimePython = Join-Path $runtimeRoot 'Scripts\python.exe'
$runtimeMarker = Join-Path $runtimeRoot 'FLYMEETING_RUNTIME.json'
$lockHash = (Get-FileHash -LiteralPath $requirementsLock -Algorithm SHA256).Hash.ToLowerInvariant()
$smokeImports = 'import numpy,pyaudiowpatch,soundfile,librosa,keyboard,pyperclip,funasr_onnx,modelscope,gguf,onnxruntime,faster_whisper,pypinyin,rapidfuzz'

if (Test-Path -LiteralPath $runtimeRoot) {
    if (-not (Test-Path -LiteralPath $runtimePython -PathType Leaf)) {
        throw "Existing versioned runtime is incomplete and will not be overwritten: $runtimeRoot"
    }
    if (-not (Test-Path -LiteralPath $runtimeMarker -PathType Leaf)) {
        throw "Existing runtime has no Flymeeting lock marker and will not be reused: $runtimeRoot"
    }
    $marker = Get-Content -LiteralPath $runtimeMarker -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($marker.product -ne 'Flymeeting' -or $marker.schema -ne 1 -or $marker.runtime_id -ne $runtimeId -or $marker.requirements_lock_sha256 -ne $lockHash) {
        throw "Existing runtime marker does not match this release and will not be reused: $runtimeRoot"
    }
    & $runtimePython -c "import struct,sys; raise SystemExit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')*8==64 else 1)"
    if ($LASTEXITCODE -ne 0) { throw "Existing runtime has the wrong Python version or architecture" }
    & $runtimePython -c $smokeImports
    if ($LASTEXITCODE -ne 0) { throw "Existing runtime failed dependency smoke imports" }
    [PSCustomObject]@{ runtime_id = $runtimeId; runtime_root = $runtimeRoot; reused = $true } | ConvertTo-Json -Compress
    exit 0
}

New-Item -ItemType Directory -Path $runtimesRoot -Force | Out-Null
$temporary = Join-Path $runtimesRoot ('.' + $runtimeId + '-install-' + $PID + '-' + [Guid]::NewGuid().ToString('N'))
try {
    $launcherName = [IO.Path]::GetFileNameWithoutExtension($PythonLauncher)
    if ($launcherName -eq 'py') {
        & $PythonLauncher -3.12 -m venv $temporary
    }
    else {
        & $PythonLauncher -m venv $temporary
    }
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create Python 3.12 runtime' }
    $temporaryPython = Join-Path $temporary 'Scripts\python.exe'
    & $temporaryPython -m pip install --disable-pip-version-check -r $requirementsLock
    if ($LASTEXITCODE -ne 0) { throw 'Failed to install pinned dependencies' }
    & $temporaryPython -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'New runtime failed pip dependency validation' }
    $expectedPackages = @(Get-Content -LiteralPath $requirementsLock -Encoding UTF8 | Where-Object { $_ -and -not $_.StartsWith('#') } | ForEach-Object { $_.Trim().ToLowerInvariant() } | Sort-Object)
    $actualPackages = @(& $temporaryPython -m pip freeze --all | ForEach-Object { $_.Trim().ToLowerInvariant() } | Sort-Object)
    $packageDifference = @(Compare-Object -ReferenceObject $expectedPackages -DifferenceObject $actualPackages)
    if ($packageDifference.Count -ne 0) { throw 'Installed package set differs from requirements-lock.txt' }
    & $temporaryPython -c $smokeImports
    if ($LASTEXITCODE -ne 0) { throw 'New runtime failed dependency smoke imports' }
    $markerPayload = [PSCustomObject]@{
        product = 'Flymeeting'
        requirements_lock_sha256 = $lockHash
        runtime_id = $runtimeId
        schema = 1
    } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText((Join-Path $temporary 'FLYMEETING_RUNTIME.json'), $markerPayload + "`n", [Text.UTF8Encoding]::new($false))
    if (Test-Path -LiteralPath $runtimeRoot) {
        throw "Runtime appeared concurrently and will not be overwritten: $runtimeRoot"
    }
    Move-Item -LiteralPath $temporary -Destination $runtimeRoot
    [PSCustomObject]@{ runtime_id = $runtimeId; runtime_root = $runtimeRoot; reused = $false } | ConvertTo-Json -Compress
}
finally {
    if (Test-Path -LiteralPath $temporary) {
        $resolvedTemporary = [IO.Path]::GetFullPath($temporary)
        $resolvedRuntimes = [IO.Path]::GetFullPath($runtimesRoot).TrimEnd('\') + '\'
        if (-not $resolvedTemporary.StartsWith($resolvedRuntimes, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing cleanup outside runtimes root: $resolvedTemporary"
        }
        Remove-Item -LiteralPath $resolvedTemporary -Recurse -Force
    }
}
