# Сборка AltExFlood: exe (PyInstaller) + установщик (Inno Setup 6).
# Результат: pc_monitor\dist\installer\AltExFlood-Setup-<версия>.exe
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"

function Invoke-Step([string]$Title, [scriptblock]$Action) {
    Write-Host "== $Title" -ForegroundColor Cyan
    & $Action
    if ($LASTEXITCODE -ne 0) { throw "Шаг «$Title» завершился с ошибкой ($LASTEXITCODE)" }
}

Invoke-Step "ruff" { & $Py -m ruff check . }
Invoke-Step "pytest" { & $Py -m pytest -q }

# Заготовки настроек новой фирмы: копируются в %ProgramData%\AltExFlood при первом запуске
$Defaults = Join-Path $Root "build\altexflood\defaults"
if (Test-Path (Join-Path $Root "build\altexflood")) { Remove-Item -Recurse -Force (Join-Path $Root "build\altexflood") }
New-Item -ItemType Directory -Force (Join-Path $Defaults "assets") | Out-Null
Copy-Item config.building.toml (Join-Path $Defaults "config.toml")
Copy-Item config.building.toml (Join-Path $Defaults "config.demo.toml")
Copy-Item assets\floor_plan_neat.png (Join-Path $Defaults "assets")

Invoke-Step "PyInstaller" {
    & $Py -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller packaging\AltExFlood.spec
}

$Iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) { throw "Inno Setup 6 не найден: собран только dist\AltExFlood\AltExFlood.exe" }
# версия — одна на всё: leak_monitor/app_paths.py (APP_VERSION)
$Version = (& $Py -c "from leak_monitor.app_paths import APP_VERSION; print(APP_VERSION)").Trim()
Invoke-Step "Inno Setup $Version" { & $Iscc "/DAppVersion=$Version" packaging\AltExFlood.iss }
Write-Host "Готово: $Root\dist\installer" -ForegroundColor Green
