# Baja uv (el programa que instala Python) y comprueba que sea el oficial.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
$version = '0.14.0'
$sha256 = '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'
$runtime = Join-Path $PSScriptRoot '.runtime'
$zip = Join-Path $runtime 'uv.zip'
$temp = Join-Path $runtime 'uv-temp'
Invoke-WebRequest -UseBasicParsing "https://github.com/astral-sh/uv/releases/download/$version/uv-x86_64-pc-windows-msvc.zip" -OutFile $zip
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha256) {
    Remove-Item $zip
    Write-Host '  El archivo bajado no es el oficial. No se instalo nada.'
    exit 1
}
Expand-Archive $zip $temp -Force
Move-Item (Join-Path $temp 'uv.exe') (Join-Path $runtime 'uv.exe') -Force
Remove-Item $zip
Remove-Item $temp -Recurse
