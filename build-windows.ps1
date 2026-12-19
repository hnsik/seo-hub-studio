$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Push-Location $PSScriptRoot
$trustDirectory = $null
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
    $appVersion = python -c 'from release_manifest import APP_VERSION; print(APP_VERSION)'
    $desktopInputs = @('--add-data', 'web:web', '--add-data', 'experiment_runtime.py:.')
    if ($env:STUDIO_UPDATE_PUBLIC_KEY) {
        if ($env:STUDIO_UPDATE_PUBLIC_KEY -notmatch '^[a-fA-F0-9]{64}$') {
            throw 'STUDIO_UPDATE_PUBLIC_KEY must be the 32-byte Ed25519 public key in hexadecimal.'
        }
        $trustDirectory = Join-Path ([IO.Path]::GetTempPath()) ('studio-update-' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $trustDirectory | Out-Null
        $trustFile = Join-Path $trustDirectory 'release-trust.pub'
        Set-Content -LiteralPath $trustFile -Value $env:STUDIO_UPDATE_PUBLIC_KEY -Encoding ascii
        $desktopInputs += @('--add-data', ($trustFile + ':.'))
    }
    python -m PyInstaller --noconfirm --clean --windowed --onedir --name SEOHubStudio @desktopInputs --hidden-import brotli --hidden-import PIL.AvifImagePlugin --hidden-import PIL.WebPImagePlugin --collect-submodules fontTools.ttLib desktop.py
    python -m PyInstaller --noconfirm --clean --console --onefile --name SEOHubStudio-MCP --add-data "web/assets:web/assets" --add-data "web/site.css:web" --exclude-module cv2 --exclude-module numpy mcp_server.py
    Copy-Item dist/SEOHubStudio-MCP.exe dist/SEOHubStudio/SEOHubStudio-MCP.exe
    $compiler = foreach ($folder in @(${env:ProgramFiles(x86)}, $env:ProgramFiles)) {
        if (-not $folder) { continue }
        foreach ($version in @('6', '7')) {
            $candidate = Join-Path $folder "Inno Setup $version\ISCC.exe"
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $candidate }
        }
    }
    $compiler = $compiler | Select-Object -First 1
    if (-not $compiler) { throw 'Install Inno Setup 6 or 7 in its standard directory.' }
    & $compiler "/DStudioVersion=$appVersion" SEOHubStudio.iss
    if (-not (Test-Path installer/SEOHubStudio-Setup-x64.exe)) { throw 'Installer missing.' }
} finally {
    if ($trustDirectory -and (Test-Path -LiteralPath $trustDirectory)) {
        Remove-Item -LiteralPath $trustDirectory -Recurse -Force
    }
    Pop-Location
}
