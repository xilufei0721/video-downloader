$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$dist = Join-Path $root 'dist'
$scratch = Join-Path ([IO.Path]::GetTempPath()) ('video-downloader-build-' + [guid]::NewGuid())
$name = '视频下载器'
$staging = Join-Path $scratch 'package'
$bundle = Join-Path $staging $name
New-Item -ItemType Directory -Path $scratch,$dist -Force | Out-Null
python -m PyInstaller --noconfirm --onedir --windowed --name $name `
    --distpath $staging --workpath (Join-Path $scratch 'build') --specpath $scratch `
    --icon (Join-Path $root 'app/appicon.ico') `
    --add-data ((Join-Path $root 'app/ui') + ':ui') (Join-Path $root 'app/portable.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败' }
Copy-Item -LiteralPath (Join-Path $root 'LICENSE') -Destination $bundle
Copy-Item -LiteralPath (Join-Path $root '使用说明.md') -Destination $bundle
$pythonPrefix = python -c "import sys; print(sys.base_prefix)"
$pythonLicense = Join-Path $pythonPrefix 'LICENSE.txt'
if (Test-Path -LiteralPath $pythonLicense) {
    Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $bundle 'LICENSE-Python.txt')
}
Set-Content -LiteralPath (Join-Path $bundle '关闭下载器.cmd') -Encoding utf8NoBOM -Value @(
    '@echo off'
    'chcp 65001 >nul'
    ('start "" "%~dp0' + $name + '.exe" --stop')
)
$artifact = Join-Path $dist 'VideoDownloader-Windows-x64.zip'
$stagedZip = Join-Path $scratch 'VideoDownloader-Windows-x64.zip'
Compress-Archive -LiteralPath $bundle -DestinationPath $stagedZip
Copy-Item -LiteralPath $stagedZip -Destination $artifact -Force
Get-Item -LiteralPath $artifact
