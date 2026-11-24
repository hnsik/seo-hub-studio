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

try {
    New-Item -ItemType Directory -Path $testDataRoot -Force | Out-Null
    $env:LOCALAPPDATA = $testDataRoot
    $installer = Join-Path $PSScriptRoot 'installer\SEOHubStudio-Setup-x64.exe'
    $setup = Start-Process -FilePath $installer -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', ('/DIR="' + $installDirectory + '"')) -PassThru
    Wait-Setup $setup 'Installer'
    $executable = Join-Path $installDirectory 'SEOHubStudio.exe'
    if (-not (Test-Path $executable)) { throw 'Missing installed application.' }
    if (-not (Test-Path (Join-Path $installDirectory 'SEOHubStudio-MCP.exe'))) { throw 'Missing MCP executable.' }
    $program = Start-Process -FilePath $executable -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    while ((-not (Test-Path $database) -or $program.MainWindowHandle -eq [IntPtr]::Zero) -and [DateTime]::UtcNow -lt $deadline) {
        if ($program.HasExited) { throw "App exited with $($program.ExitCode)." }
        Start-Sleep -Milliseconds 250
        $program.Refresh()
    }
    if (-not (Test-Path $database) -or $program.MainWindowHandle -eq [IntPtr]::Zero) { throw 'Application did not initialize the database and editor window.' }
    python -c "import sqlite3,sys; db=sqlite3.connect(sys.argv[1]); assert db.execute('SELECT count(*) FROM projects').fetchone()[0] == 3; db.close()" $database
    if ($program.HasExited) { throw "App exited with $($program.ExitCode)." }
    if ($program.CloseMainWindow()) { $null = $program.WaitForExit(4000) }
    if (-not $program.HasExited) { $program.Kill($true); $program.WaitForExit() }
    $uninstall = Start-Process -FilePath (Join-Path $installDirectory 'unins000.exe') -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -PassThru
    Wait-Setup $uninstall 'Uninstaller'
    if (Test-Path $executable) { throw 'Uninstaller did not remove the program.' }
    if (-not (Test-Path $database)) { throw 'Uninstaller removed the user database.' }
} finally {
    $env:LOCALAPPDATA = $previousLocal
    if ($program -and -not $program.HasExited) { $program.Kill($true); $program.WaitForExit() }
    if (Test-Path $testerRoot) { Remove-Item -Recurse -Force $testerRoot -ErrorAction SilentlyContinue }
}
