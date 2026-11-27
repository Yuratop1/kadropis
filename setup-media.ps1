[CmdletBinding()]
param([switch]$Speech)

$ErrorActionPreference = 'Stop'
$platform = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture
if ($platform -ne 'X64' -or -not $env:LOCALAPPDATA) {
    throw 'This installer requires Windows x64.'
}

$root = [System.IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'VideoLessonTools'))
New-Item -ItemType Directory -Force -Path $root | Out-Null
$scratch = Join-Path $root ('.setup-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $scratch | Out-Null

function Get-VerifiedFile($Name, $Url, $Sha256) {
    $file = Join-Path $scratch $Name
    Write-Host "Downloading $Name"
    & curl.exe --fail --show-error --progress-bar --location --connect-timeout 20 --speed-limit 1024 --speed-time 60 --retry 2 --output $file $Url
    if ($LASTEXITCODE -ne 0) { throw "Download failed: $Url" }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $Sha256) {
        throw "SHA-256 check failed for $Name"
    }
    return $file
}

function Install-Archive($Name, $Destination, $Executable, $Url, $Sha256, $ArchiveRoot) {
    if (Test-Path -LiteralPath (Join-Path $Destination $Executable) -PathType Leaf) {
        Write-Host "Already installed: $Destination"
        return
    }
    if (Test-Path -LiteralPath $Destination) {
        throw "Existing installation is incomplete: $Destination. Move it aside and run setup again."
    }

    $archive = Get-VerifiedFile "$Name.zip" $Url $Sha256
    $expanded = Join-Path $scratch $Name
    Expand-Archive -LiteralPath $archive -DestinationPath $expanded
    $source = $expanded
    if ($ArchiveRoot) { $source = Join-Path $source $ArchiveRoot }
    if (-not (Test-Path -LiteralPath (Join-Path $source $Executable) -PathType Leaf)) {
        throw "Unexpected contents in $Name.zip"
    }
    [System.IO.Directory]::Move($source, $Destination)
    Write-Host "Installed: $Destination"
}

try {
    Install-Archive 'ffmpeg' (Join-Path $root 'ffmpeg') 'bin/ffmpeg.exe' `
        'https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip' `
        'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd' 'ffmpeg-9.1-essentials_build'

    if ($Speech) {
        $whisperRoot = Join-Path $root 'whisper.cpp'
        $release = Join-Path $whisperRoot 'Release'
        New-Item -ItemType Directory -Force -Path $whisperRoot | Out-Null
        Install-Archive 'whisper' $release 'whisper-cli.exe' `
            'https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip' `
            'ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b' 'Release'

        $models = Join-Path $root 'models'
        $model = Join-Path $models 'ggml-base.bin'
        if (Test-Path -LiteralPath $model -PathType Leaf) {
            Write-Host "Already installed: $model"
        } else {
            New-Item -ItemType Directory -Force -Path $models | Out-Null
            $verifiedModel = Get-VerifiedFile 'ggml-base.bin' `
                'https://huggingface.co/ggerganov/whisper.cpp/resolve/fb5ed9369c26eaf08392504d8446da431e0fffb9/ggml-base.bin' `
                '60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe'
            [System.IO.File]::Move($verifiedModel, $model)
            Write-Host "Installed: $model"
        }
    }
} finally {
    if ([System.IO.Path]::GetDirectoryName((Resolve-Path -LiteralPath $scratch).Path) -eq $root) {
        Remove-Item -LiteralPath $scratch -Recurse -Force
    }
}
