param(
    [Parameter(Mandatory)] [string] $Python,
    [Parameter(Mandatory)] [string] $FfmpegRoot,
    [Parameter(Mandatory)] [string] $MakeNsis,
    [Parameter(Mandatory)] [string] $BuildDir,
    [Parameter(Mandatory)] [string] $SetupExe,
    [ValidateSet('Application', 'Installer', 'All')] [string] $Stage = 'All'
)

$ErrorActionPreference = 'Stop'
$build = (New-Item -ItemType Directory -Force -Path $BuildDir).FullName
$dist = Join-Path $build 'dist'
$app = Join-Path $dist 'GigaAMTranscribe'
$icon = Join-Path $PSScriptRoot 'app.ico'

if ($Stage -ne 'Installer') {
    $env:GIGAAM_FFMPEG_ROOT = (Resolve-Path -LiteralPath $FfmpegRoot).Path
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $build 'pyinstaller-cache'
    & $Python -m PyInstaller --noconfirm --distpath $dist --workpath (Join-Path $build 'freeze') (Join-Path $PSScriptRoot 'GigaAMTranscribe.spec')
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
}

# Some Python runtimes load a certificate rejection list next to ssl.py.
# PyInstaller freezes ssl.py but does not discover this companion data file.
$sslPolicy = & $Python -c 'from pathlib import Path; import ssl; print(Path(ssl.__file__).with_name("codex-rejected-cas.pem"))'
if ($LASTEXITCODE -ne 0) { throw 'Unable to inspect the Python TLS runtime.' }
if (Test-Path -LiteralPath $sslPolicy -PathType Leaf) {
    Copy-Item -LiteralPath $sslPolicy -Destination (Join-Path $app '_internal')
}

if ($Stage -ne 'Application') {
    if (Test-Path -LiteralPath (Join-Path $app '_internal\model-assets')) {
        throw 'This application build still includes model weights. Run the Application stage before packaging the installer.'
    }
    $sitePackages = & $Python -c 'import sysconfig; print(sysconfig.get_path("purelib"))'
    foreach ($package in 'python_docx', 'lxml') {
        $metadata = Get-ChildItem -LiteralPath $sitePackages -Filter "$package-*.dist-info" -Directory | Select-Object -First 1
        $destination = Join-Path $app "_internal\licenses\$package"
        New-Item -ItemType Directory -Force -Path $destination | Out-Null
        Get-ChildItem -LiteralPath (Join-Path $metadata.FullName 'licenses') -File | Copy-Item -Destination $destination
    }
    $pythonRoot = & $Python -c 'import sys; print(sys.base_prefix)'
    $pythonLicense = Get-Item -LiteralPath (Join-Path $pythonRoot 'LICENSE.txt'), (Join-Path $pythonRoot 'Lib\LICENSE.txt') -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pythonLicense) {
        Copy-Item -LiteralPath $pythonLicense.FullName -Destination (Join-Path $app '_internal\licenses\Python-LICENSE.txt')
    }
    $manifest = Join-Path $build 'uninstall.nsh'
    $paths = [System.Collections.Generic.List[string]]::new()
    foreach ($item in Get-ChildItem -LiteralPath $app -File -Recurse) {
        $relative = [IO.Path]::GetRelativePath($app, $item.FullName).Replace('$', '$$')
        $paths.Add(('Delete "$INSTDIR\{0}"' -f $relative))
    }
    foreach ($item in (Get-ChildItem -LiteralPath $app -Directory -Recurse | Sort-Object { $_.FullName.Length } -Descending)) {
        $relative = [IO.Path]::GetRelativePath($app, $item.FullName).Replace('$', '$$')
        $paths.Add(('RMDir "$INSTDIR\{0}"' -f $relative))
    }
    Set-Content -LiteralPath $manifest -Value $paths -Encoding utf8
    $nsisScript = Join-Path $PSScriptRoot 'installer.nsi'
    & $MakeNsis /INPUTCHARSET UTF8 /V2 "/DAPP_DIR=$app" "/DAPP_ICON=$icon" "/DSETUP_EXE=$SetupExe" "/DUNINSTALL_MANIFEST=$manifest" $nsisScript
    if ($LASTEXITCODE -ne 0) { throw 'NSIS failed.' }
}
