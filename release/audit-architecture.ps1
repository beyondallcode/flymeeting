[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$TargetRoot,

    [Parameter(Mandatory = $true)]
    [ValidateSet('staging', 'candidate', 'current', 'public-tree')]
    [string]$Role,

    [Parameter(Mandatory = $true)]
    [string]$PolicyPath,

    [string]$DevelopmentRoot,
    [string]$ManifestPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Resolve-ExistingPath([string]$Path, [string]$Kind) {
    if (-not [IO.Path]::IsPathRooted($Path)) {
        throw "$Kind must be an absolute path: $Path"
    }
    $resolved = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path
    return [IO.Path]::GetFullPath($resolved).TrimEnd('\', '/')
}

function Test-Within([string]$Child, [string]$Parent) {
    $childFull = [IO.Path]::GetFullPath($Child).TrimEnd('\', '/')
    $parentFull = [IO.Path]::GetFullPath($Parent).TrimEnd('\', '/')
    if ($childFull.Equals($parentFull, [StringComparison]::OrdinalIgnoreCase)) {
        return $true
    }
    return $childFull.StartsWith(
        $parentFull + [IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase
    )
}

function Get-RelativePath([string]$Root, [string]$FullName) {
    $rootUri = [Uri]($Root.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar)
    $fileUri = [Uri]$FullName
    return [Uri]::UnescapeDataString($rootUri.MakeRelativeUri($fileUri).ToString()).Replace('\', '/')
}

function Get-SafeTree([string]$Root) {
    $rootItem = Get-Item -LiteralPath $Root -Force
    if (($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "TargetRoot itself must not be a reparse point: $Root"
    }
    if (-not $rootItem.PSIsContainer) {
        throw "TargetRoot must be a directory: $Root"
    }

    $allEntries = [Collections.Generic.List[object]]::new()
    $allFiles = [Collections.Generic.List[object]]::new()
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push([IO.DirectoryInfo]$rootItem)
    while ($pending.Count -gt 0) {
        $directory = $pending.Pop()
        foreach ($entry in @(Get-ChildItem -LiteralPath $directory.FullName -Force)) {
            if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Reparse points and symbolic links are forbidden: $($entry.FullName)"
            }
            $relative = Get-RelativePath $Root $entry.FullName
            $item = [PSCustomObject]@{
                Path = $relative
                FullName = $entry.FullName
                IsDirectory = [bool]$entry.PSIsContainer
                Length = if ($entry.PSIsContainer) { 0 } else { $entry.Length }
            }
            $allEntries.Add($item)
            if ($entry.PSIsContainer) {
                $pending.Push([IO.DirectoryInfo]$entry)
            }
            else {
                $allFiles.Add($item)
            }
        }
    }
    return [PSCustomObject]@{ Entries = $allEntries; Files = $allFiles }
}

function Read-TextFile([string]$Path) {
    $bytes = [IO.File]::ReadAllBytes($Path)
    if ($bytes.Length -eq 0) { return '' }
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFF -and $bytes[1] -eq 0xFE) {
        return [Text.Encoding]::Unicode.GetString($bytes, 2, $bytes.Length - 2)
    }
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFE -and $bytes[1] -eq 0xFF) {
        return [Text.Encoding]::BigEndianUnicode.GetString($bytes, 2, $bytes.Length - 2)
    }
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
        return [Text.Encoding]::UTF8.GetString($bytes, 3, $bytes.Length - 3)
    }
    try {
        $strictUtf8 = [Text.UTF8Encoding]::new($false, $true)
        return $strictUtf8.GetString($bytes)
    }
    catch [Text.DecoderFallbackException] {
        return [Text.Encoding]::Default.GetString($bytes)
    }
}

try {
    if (-not [IO.Path]::IsPathRooted($TargetRoot)) {
        throw "TargetRoot must be an absolute path: $TargetRoot"
    }
    $unresolvedTarget = Get-Item -LiteralPath $TargetRoot -Force -ErrorAction Stop
    if (($unresolvedTarget.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "TargetRoot itself must not be a reparse point: $TargetRoot"
    }

    $target = Resolve-ExistingPath $TargetRoot 'TargetRoot'
    $policyFile = Resolve-ExistingPath $PolicyPath 'PolicyPath'
    $policy = Get-Content -LiteralPath $policyFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($policy.product -ne 'Flymeeting') {
        throw "Policy product mismatch: $($policy.product)"
    }

    if ($DevelopmentRoot) {
        $development = Resolve-ExistingPath $DevelopmentRoot 'DevelopmentRoot'
        if (Test-Within $target $development) {
            throw "TargetRoot must not be inside the development checkout: $target"
        }
    }

    $tree = Get-SafeTree $target
    $entries = @($tree.Entries)
    $files = @($tree.Files)
    foreach ($entry in $entries) {
        if ($entry.Path -eq '.git' -or $entry.Path -like '*/.git') {
            throw "Git metadata is forbidden for role ${Role}: $($entry.FullName)"
        }
        foreach ($pattern in @($policy.denied_paths)) {
            $candidateMarkerAllowed = $Role -eq 'candidate' -and $entry.Path -eq '.flymeeting-candidate'
            if (-not $candidateMarkerAllowed -and $entry.Path -like $pattern) {
                throw "Forbidden path '$($entry.Path)' matched '$pattern'"
            }
        }
    }

    $candidateMarker = Join-Path $target '.flymeeting-candidate'
    if ($Role -eq 'candidate' -and -not (Test-Path -LiteralPath $candidateMarker -PathType Leaf)) {
        throw "Candidate tree marker is required: $candidateMarker"
    }

    $secretPatterns = @(
        ('-----BEGIN ' + '(RSA |OPENSSH |EC )?PRIVATE KEY-----'),
        '(?i)(api[_-]?key|access[_-]?token|password|client[_-]?secret)\s*[:=]\s*["''][^"'']+["'']',
        '(?i)[A-Z]:\\Users\\(?!Public(?:\\|$))[^\\\s]+\\'
    )
    $textExtensions = @($policy.text_extensions)
    foreach ($file in $files) {
        $extension = [IO.Path]::GetExtension($file.Path).ToLowerInvariant()
        if ($textExtensions -contains $extension -and $file.Length -le 5MB) {
            $content = Read-TextFile $file.FullName
            foreach ($pattern in $secretPatterns) {
                if ($content -match $pattern) {
                    throw "Sensitive text pattern found in '$($file.Path)'"
                }
            }
        }
    }

    if ($ManifestPath) {
        $manifestFile = Resolve-ExistingPath $ManifestPath 'ManifestPath'
        $manifest = Get-Content -LiteralPath $manifestFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($manifest.product -ne 'Flymeeting') {
            throw "Manifest product mismatch: $($manifest.product)"
        }
        $actual = @{}
        $embeddedManifest = Join-Path $target 'release-manifest.json'
        if (Test-Path -LiteralPath $embeddedManifest -PathType Leaf) {
            if ($manifestFile -ne (Resolve-ExistingPath $embeddedManifest 'EmbeddedManifest')) {
                $externalHash = (Get-FileHash -LiteralPath $manifestFile -Algorithm SHA256).Hash
                $embeddedHash = (Get-FileHash -LiteralPath $embeddedManifest -Algorithm SHA256).Hash
                if ($externalHash -ne $embeddedHash) {
                    throw 'Embedded release-manifest.json differs from the supplied manifest'
                }
            }
        }
        foreach ($file in $files) {
            if ($file.Path -eq 'release-manifest.json') { continue }
            $actual[$file.Path] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        }
        $expected = @{}
        foreach ($entry in @($manifest.files)) {
            $path = ([string]$entry.path).Replace('\', '/')
            if (-not $path -or $expected.ContainsKey($path)) {
                throw "Manifest contains an empty or duplicate path: '$path'"
            }
            $expected[$path] = ([string]$entry.sha256).ToLowerInvariant()
        }
        $missing = @($expected.Keys | Where-Object { -not $actual.ContainsKey($_) })
        $extra = @($actual.Keys | Where-Object { -not $expected.ContainsKey($_) })
        if ($missing.Count -or $extra.Count) {
            throw "Manifest file set mismatch: missing=$($missing.Count), extra=$($extra.Count)"
        }
        foreach ($path in $expected.Keys) {
            if ($expected[$path] -ne $actual[$path]) {
                throw "Manifest hash mismatch: $path"
            }
        }
    }

    [PSCustomObject]@{
        product = 'Flymeeting'
        role = $Role
        target = $target
        file_count = $files.Count
        manifest_checked = [bool]$ManifestPath
        passed = $true
    } | ConvertTo-Json -Compress
    exit 0
}
catch {
    [Console]::Error.WriteLine("AUDIT FAILED: $($_.Exception.Message)")
    exit 1
}
