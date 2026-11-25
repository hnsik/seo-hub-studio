param([string]$BaselineInstaller = $env:STUDIO_BASELINE_INSTALLER)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$testerRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('SEOHubStudio-CI-' + [guid]::NewGuid().ToString('N'))
$installDirectory = Join-Path $testerRoot 'Program'
$testDataRoot = Join-Path $testerRoot 'Local'
$database = Join-Path $testDataRoot 'SEOHubStudio\studio.sqlite3'
$previousLocal = $env:LOCALAPPDATA
$program = $null

function Wait-Setup($process, [string]$label) {
    if (-not $process.WaitForExit(90000)) {
        $process.Kill()
        throw "$label exceeded the 90-second limit."
    }
    if ($process.ExitCode -ne 0) { throw "$label failed with exit code $($process.ExitCode)." }
}

function Install-Studio([string]$installer, [string]$label) {
    $setup = Start-Process -FilePath $installer -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', ('/DIR="' + $installDirectory + '"')
    ) -PassThru
    Wait-Setup $setup $label
}

function Start-Studio {
    $script:program = Start-Process -FilePath $executable -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    while ((-not (Test-Path $database) -or $program.MainWindowHandle -eq [IntPtr]::Zero) -and [DateTime]::UtcNow -lt $deadline) {
        if ($program.HasExited) { throw "App exited with $($program.ExitCode)." }
        Start-Sleep -Milliseconds 250
        $program.Refresh()
    }
    if (-not (Test-Path $database) -or $program.MainWindowHandle -eq [IntPtr]::Zero) {
        throw 'Application did not initialize the database and editor window.'
    }
}

function Stop-Studio {
    if ($program.HasExited) { throw "App exited with $($program.ExitCode)." }
    if ($program.CloseMainWindow()) { $null = $program.WaitForExit(4000) }
    if (-not $program.HasExited) { $program.Kill($true); $program.WaitForExit() }
}

$executable = Join-Path $installDirectory 'SEOHubStudio.exe'
$fixture = @'
from base64 import b64decode
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as db:
    assert db.execute('SELECT count(*) FROM projects').fetchone()[0] == (3 if sys.argv[2] == 'create' else 4)
    project_id = 'abc123' + '0' * 26
    title = 'User project retained through upgrade'
    image = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aKY0AAAAASUVORK5CYII=')
    filename = sha256(image).hexdigest() + '.png'
    asset = Path(sys.argv[1]).parent / 'assets' / filename
    if sys.argv[2] == 'create':
        body, updated = db.execute('SELECT body,updated FROM projects LIMIT 1').fetchone()
        project = json.loads(body)
        project['name'] = title
        project['blocks'][1]['image'] = filename
        asset.write_bytes(image)
        db.execute('INSERT INTO projects (id,name,body,updated,revision) VALUES (?,?,?,?,?)',
                   (project_id, title, json.dumps(project), updated, 7))
    else:
        name, body, revision = db.execute('SELECT name,body,revision FROM projects WHERE id=?', (project_id,)).fetchone()
        project = json.loads(body)
        assert name == project['name'] == title
        assert revision == 7
        assert project['blocks'][1]['image'] == filename and asset.read_bytes() == image
'@

try {
    New-Item -ItemType Directory -Path $testDataRoot -Force | Out-Null
    $env:LOCALAPPDATA = $testDataRoot
    if ($BaselineInstaller) {
        Install-Studio $BaselineInstaller 'Baseline installer'
        Start-Studio
        Stop-Studio
        python -c $fixture $database create
    }
    Install-Studio (Join-Path $PSScriptRoot 'installer\SEOHubStudio-Setup-x64.exe') 'Installer'
    if (-not (Test-Path $executable)) { throw 'Missing installed application.' }
    if (-not (Test-Path (Join-Path $installDirectory 'SEOHubStudio-MCP.exe'))) { throw 'Missing MCP executable.' }
    Start-Studio
    if ($BaselineInstaller) {
        python -c $fixture $database check
    } else {
        python -c $fixture $database create
    }
    Stop-Studio
    $uninstall = Start-Process -FilePath (Join-Path $installDirectory 'unins000.exe') -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -PassThru
    Wait-Setup $uninstall 'Uninstaller'
    if (Test-Path $executable) { throw 'Uninstaller did not remove the program.' }
    if (-not (Test-Path $database)) { throw 'Uninstaller removed the user database.' }
    python -c $fixture $database check
} finally {
    $env:LOCALAPPDATA = $previousLocal
    if ($program -and -not $program.HasExited) { $program.Kill($true); $program.WaitForExit() }
    if (Test-Path $testerRoot) { Remove-Item -Recurse -Force $testerRoot -ErrorAction SilentlyContinue }
}
