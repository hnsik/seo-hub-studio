$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Push-Location $PSScriptRoot
try {
    python -m pip install -r requirements-windows.txt -r requirements-mcp.txt -r requirements-cloudflare.txt
    python -m unittest discover -s tests -p test_core.py -v
    python -m unittest discover -s tests -p test_http.py -v
    python -m unittest discover -s tests -p test_importer.py -v
    python -m unittest discover -s tests -p test_research.py -v
    python -m unittest discover -s tests -p test_publishing.py -v
    python -m unittest discover -s tests -p test_analytics.py -v
    python -m unittest discover -s tests -p test_ai_content.py -v
    python -m unittest discover -s tests -p test_pages.py -v
    python -m unittest discover -s tests -p test_responsive.py -v
    python -m unittest discover -s tests -p test_keywords.py -v
    python -m unittest discover -s tests -p test_site_audit.py -v
    python -m unittest discover -s tests -p test_cloudflare.py -v
    python -m unittest discover -s tests -p test_games.py -v
    python -m unittest discover -s tests -p test_competitors.py -v
    python -m unittest discover -s tests -p test_internal_links.py -v
    python -m unittest discover -s tests -p test_editorial.py -v
    python -m unittest discover -s tests -p test_social.py -v
    python -m unittest discover -s tests -p test_site_health.py -v
    python -m unittest discover -s tests -p test_indexing.py -v
    python -m unittest discover -s tests -p test_trends.py -v
    python -m unittest discover -s tests -p test_finance.py -v
    python -m PyInstaller --noconfirm --clean --windowed --onedir --name SEOHubStudio --add-data "web:web" desktop.py
    python -m unittest discover -s tests -p test_mcp.py -v
    python -m PyInstaller --noconfirm --clean --console --onefile --name SEOHubStudio-MCP --add-data "web/assets:web/assets" mcp_server.py
    Copy-Item dist/SEOHubStudio-MCP.exe dist/SEOHubStudio/SEOHubStudio-MCP.exe
    $compiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
    if (-not (Test-Path $compiler)) { throw 'Inno Setup 6 is required.' }
    & $compiler SEOHubStudio.iss
    if (-not (Test-Path installer/SEOHubStudio-Setup-x64.exe)) { throw 'Installer missing.' }
} finally {
    Pop-Location
}
