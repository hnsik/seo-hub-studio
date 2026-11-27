$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Push-Location $PSScriptRoot
try {
    python -m pip install -r requirements-windows.txt -r requirements-mcp.txt -r requirements-cloudflare.txt -r requirements-fonts.txt -r requirements-media.txt -r requirements-code.txt
    $offlineTests = @'
from pathlib import Path
import sys
import unittest

suite = unittest.TestSuite(
    unittest.defaultTestLoader.discover('tests', pattern=path.name)
    for path in sorted(Path('tests').glob('test_*.py'))
    if path.name != 'test_browser.py'
)
sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
'@
    python -c $offlineTests
    python -m PyInstaller --noconfirm --clean --windowed --onedir --name SEOHubStudio --add-data "web:web" --hidden-import brotli --hidden-import PIL.AvifImagePlugin --hidden-import PIL.WebPImagePlugin --collect-submodules fontTools.ttLib desktop.py
    python -m PyInstaller --noconfirm --clean --console --onefile --name SEOHubStudio-MCP --add-data "web/assets:web/assets" mcp_server.py
    Copy-Item dist/SEOHubStudio-MCP.exe dist/SEOHubStudio/SEOHubStudio-MCP.exe
    $compiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
    if (-not (Test-Path $compiler)) { throw 'Inno Setup 6 is required.' }
    & $compiler SEOHubStudio.iss
    if (-not (Test-Path installer/SEOHubStudio-Setup-x64.exe)) { throw 'Installer missing.' }
} finally {
    Pop-Location
}
