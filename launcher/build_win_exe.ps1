# ==============================================================================
# Titan(0) Windows Standalone .exe Builder (PyInstaller + Edge WebView2)
# Generates build\TitanNull.ico from TitanNull.png and outputs dist\TitanNull.exe
# ==============================================================================

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

Write-Host "[Titan(0)] Ensuring PyInstaller & Pillow are installed..." -ForegroundColor Cyan
python -m pip install --upgrade pyinstaller pillow --quiet

New-Item -ItemType Directory -Force -Path "build" | Out-Null

Write-Host "[Titan(0)] Converting TitanNull.png -> build\TitanNull.ico..." -ForegroundColor Cyan
python -c "from PIL import Image; img = Image.open('TitanNull.png').convert('RGBA'); img.save('build/TitanNull.ico', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"

Write-Host "[Titan(0)] Building dist\TitanNull.exe..." -ForegroundColor Cyan
python -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --windowed `
  --name "TitanNull" `
  --icon "build/TitanNull.ico" `
  --add-data "TitanNull.png;." `
  --hidden-import webview.platforms.edgechromium `
  --hidden-import webview.platforms.winforms `
  --hidden-import clr `
  --collect-all webview `
  --collect-all pythonnet `
  --collect-all clr_loader `
  "launcher/titan_desktop.py"

Write-Host "[Titan(0)] Done -> $Root\dist\TitanNull.exe" -ForegroundColor Green