$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Push-Location $PSScriptRoot
try {
    python -m pip install -r requirements-windows.txt
    python -m unittest discover -s tests -p test_core.py -v
    python -m unittest discover -s tests -p test_http.py -v
    python -m unittest discover -s tests -p test_importer.py -v
    python -m unittest discover -s tests -p test_research.py -v
    python -m unittest discover -s tests -p test_publishing.py -v
    python -m unittest discover -s tests -p test_analytics.py -v
    python -m unittest discover -s tests -p test_ai_content.py -v
    python -m unittest discover -s tests -p test_pages.py -v
    python -m PyInstaller --noconfirm --clean --windowed --onedir --name SEOHubStudio --add-data "web:web" desktop.py
    $compiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
    if (-not (Test-Path $compiler)) { throw 'Inno Setup 6 is required.' }
    & $compiler SEOHubStudio.iss
    if (-not (Test-Path installer/SEOHubStudio-Setup-x64.exe)) { throw 'Installer missing.' }
} finally {
    Pop-Location
}
