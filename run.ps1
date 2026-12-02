[CmdletBinding()]
param(
    [ValidateRange(0, 65535)][int]$Port = 8765,
    [string]$Model,
    [switch]$Setup,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot 'runtime'
$portable = Test-Path -LiteralPath $runtime -PathType Container
$venv = Join-Path $PSScriptRoot '.venv'
$interpreter = Join-Path $venv 'Scripts\python.exe'
$requirements = Join-Path $PSScriptRoot 'requirements.txt'
$checkPython = 'import sys; sys.exit(sys.version_info < (3, 12))'

function Test-Python {
    param([string]$Executable, [string[]]$Arguments)
    try {
        & $Executable @Arguments 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

if ($portable) {
    $interpreter = Join-Path $runtime 'python.exe'
} elseif (-not (Test-Path -LiteralPath $interpreter -PathType Leaf)) {
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher -and (Test-Python $launcher.Source @('-3', '-c', $checkPython))) {
        & $launcher.Source -3 -m venv $venv
    } elseif ($python -and (Test-Python $python.Source @('-c', $checkPython))) {
        & $python.Source -m venv $venv
    } else {
        throw 'Установите Python 3.12 или новее с https://www.python.org/downloads/windows/ и заново запустите Кадропись.'
    }
    if ($LASTEXITCODE -ne 0) {
        throw 'Не удалось создать среду .venv. Проверьте, что папка приложения доступна для записи.'
    }
}

if (-not (Test-Python $interpreter @('-c', $checkPython))) {
    if ($portable) { throw 'Встроенный Python не запускается. Распакуйте архив приложения заново.' }
    throw 'Python в .venv не запускается или старее 3.12. Переименуйте папку .venv и запустите Кадропись снова.'
}

$missingLibraries = -not (Test-Python $interpreter @('-c', 'import PIL, docx, pptx'))
$windowsX64 = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -eq 'X64'
$missingVosk = $windowsX64 -and -not (Test-Python $interpreter @('-c', 'import vosk'))
if ($portable -and ($missingLibraries -or $missingVosk)) {
    throw 'Во встроенном Python не найдены необходимые библиотеки. Распакуйте архив приложения заново.'
}
if (-not $portable -and ($Setup -or $missingLibraries -or $missingVosk)) {
    Write-Host 'Устанавливаю библиотеки для обработки уроков и экспорта Office…'
    & $interpreter -m pip --disable-pip-version-check install -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw 'Установка зависимостей завершилась ошибкой. Проверьте подключение к интернету и повторите запуск.'
    }
    & $interpreter -m pip check
    if ($LASTEXITCODE -ne 0) {
        throw 'Проверка зависимостей завершилась ошибкой. Проверьте сообщения pip выше.'
    }
}

if ($Setup) {
    Write-Host 'Среда приложения готова.'
    exit 0
}

$arguments = @((Join-Path $PSScriptRoot 'app.py'))
if ($PSBoundParameters.ContainsKey('Port')) { $arguments += @('--port', $Port) }
if ($Model) { $arguments += @('--model', $Model) }
if (-not $NoBrowser) { $arguments += '--open-browser' }
& $interpreter @arguments
exit $LASTEXITCODE
