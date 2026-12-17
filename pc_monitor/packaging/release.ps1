# Выпуск новой версии AltExFlood на GitHub Releases — после него установленные программы увидят обновление.
#
# Порядок:
#   1. поднять APP_VERSION в leak_monitor/app_paths.py (например 1.1.0 → 1.2.0);
#   2. собрать: packaging\build.bat;
#   3. выпустить: powershell -ExecutionPolicy Bypass -File packaging\release.ps1 -Repo владелец/имя -Notes "Что нового"
#
# Нужен GitHub CLI (gh), вход один раз: gh auth login.
# Репозиторий должен быть публичным, иначе программы на объектах не смогут скачать выпуск без пароля.
# Исходники при этом можно держать в другом, закрытом репозитории: здесь — только установщики.
param(
    [Parameter(Mandatory = $true)][string]$Repo,
    [string]$Notes = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"

$Version = (& $Py -c "from leak_monitor.app_paths import APP_VERSION; print(APP_VERSION)").Trim()
$Setup = Join-Path $Root "dist\installer\AltExFlood-Setup-$Version.exe"
if (-not (Test-Path $Setup)) { throw "Нет $Setup — сначала соберите: packaging\build.bat" }

# SHA-256 рядом с установщиком: программа сверяет скачанный файл (GitHub тоже считает его сам)
$Hash = (Get-FileHash $Setup -Algorithm SHA256).Hash.ToLower()
$HashFile = "$Setup.sha256"
Set-Content -Path $HashFile -Value "$Hash  AltExFlood-Setup-$Version.exe" -Encoding ascii -NoNewline

Write-Host "Выпуск v$Version в $Repo" -ForegroundColor Cyan
& gh release create "v$Version" $Setup $HashFile --repo $Repo --title "AltExFlood $Version" --notes $Notes
if ($LASTEXITCODE -ne 0) { throw "gh release create завершился с ошибкой ($LASTEXITCODE)" }
Write-Host "Готово: программы с репозиторием $Repo в настройках увидят версию $Version" -ForegroundColor Green
