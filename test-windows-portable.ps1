# Run in an isolated Windows runner with the exact validated Studio installer.
param(
    [Parameter(Mandatory)][string]$InstallerDirectory,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$installer = Join-Path $InstallerDirectory 'SEOHubStudio-Setup-x64.exe'
$expected = ((Get-Content -Raw -LiteralPath "$installer.sha256").Trim() -split '\s+')[0]
if ($expected -notmatch '^[0-9a-f]{64}$' -or (Get-FileHash $installer -Algorithm SHA256).Hash -ne $expected) {
    throw 'The installer does not match its recorded digest.'
}
$root = Join-Path ([IO.Path]::GetTempPath()) ('Portable-' + [guid]::NewGuid().ToString('N'))
$installed = Join-Path $root 'Unpacked'
$distribution = Join-Path $root 'Distribution'
$folder = Join-Path $distribution 'SEOHubStudio'
New-Item -ItemType Directory -Path $folder -Force | Out-Null
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$setup = Start-Process -FilePath $installer -ArgumentList @(
    '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOICONS', ('/DIR="' + $installed + '"')
) -Wait -PassThru
if ($setup.ExitCode -ne 0) { throw 'Unable to unpack the verified installer.' }
foreach ($entry in @('SEOHubStudio.exe', 'SEOHubStudio-MCP.exe', '_internal')) {
    Copy-Item -LiteralPath (Join-Path $installed $entry) -Destination $folder -Recurse -Force
}
if (Get-ChildItem -LiteralPath $folder -Recurse -Force -File | Where-Object { $_.Name -match '^(unins\d+\.|.*\.sqlite3$)' }) {
    throw 'Unexpected personal data or uninstaller in the portable package.'
}
$launcher = @(
    '@echo off',
    'setlocal DisableDelayedExpansion',
    'start "" "%~dp0SEOHubStudio.exe" --data "%~dp0Profile"'
)
Set-Content -LiteralPath (Join-Path $folder 'Start-Portable.cmd') -Value $launcher -Encoding ascii
@'
SEO Hub Studio для Windows x64

Распакуйте папку SEOHubStudio целиком в каталог с правом записи.
Для запуска всегда открывайте Start-Portable.cmd. Установка и права администратора не требуются.
Прямой запуск SEOHubStudio.exe использует обычный профиль Windows.

Проекты и настройки переносимого запуска хранятся в подпапке Profile рядом с программой.
Перед переносом закройте приложение и скопируйте всю папку, включая Profile.
Не открывайте один профиль одновременно на нескольких компьютерах.
Перед заменой версии сделайте резервную копию профиля и сохраните её отдельно.
Учётные данные, привязанные к Windows, может потребоваться ввести заново.
Для удаления сначала сохраните проекты и резервную копию, затем закройте программу и удалите папку.
'@ | Set-Content -LiteralPath (Join-Path $folder 'README.txt') -Encoding utf8BOM
$archive = Join-Path $OutputDirectory 'SEOHubStudio-Portable-x64.zip'
[IO.Compression.ZipFile]::CreateFromDirectory($distribution, $archive, [IO.Compression.CompressionLevel]::Optimal, $false)
$testRoot = Join-Path $root 'Portable Test'
[IO.Compression.ZipFile]::ExtractToDirectory($archive, $testRoot)
$source = Join-Path $testRoot 'SEOHubStudio'
$second = Join-Path $testRoot 'Moved Studio'
function Test-PortableStudio([string]$Directory, [string]$ProjectId) {
    $program = Join-Path $Directory 'SEOHubStudio.exe'
    $db = Join-Path $Directory 'Profile\studio.sqlite3'
    $process = $null
    try {
        Start-Process -FilePath $env:ComSpec -WorkingDirectory $Directory -ArgumentList '/d /c Start-Portable.cmd'
        $deadline = [DateTime]::UtcNow.AddSeconds(60)
        do {
            Start-Sleep -Milliseconds 500
            $process = Get-Process -Name 'SEOHubStudio' -ErrorAction SilentlyContinue |
                Where-Object { $_.Path -eq $program -and $_.MainWindowHandle -ne [IntPtr]::Zero } |
                Select-Object -First 1
            if ($process -and (Test-Path -LiteralPath $db)) {
                $socket = Get-NetTCPConnection -OwningProcess $process.Id -State Listen -ErrorAction SilentlyContinue |
                    Where-Object { $_.LocalAddress -eq '127.0.0.1' } | Select-Object -First 1
                if ($socket) { break }
            }
        } until ([DateTime]::UtcNow -ge $deadline)
        if (!$process -or !$socket -or !(Test-Path -LiteralPath $db)) { throw 'Portable Studio failed to start with a local profile.' }
        $origin = "http://127.0.0.1:$($socket.LocalPort)"
        $library = Invoke-RestMethod -Uri "$origin/api/library" -TimeoutSec 15
        if (!$ProjectId) {
            if ($library.projects.Count -ne 3) { throw 'Portable profile is not clean.' }
            $headers = @{ Origin = $origin; 'X-Studio' = '1' }
            $json = @{id=$library.projects[0].id} | ConvertTo-Json -Compress
            $copy = Invoke-RestMethod -Method Post -Uri "$origin/api/duplicate" -Headers $headers -ContentType 'application/json' -Body $json -TimeoutSec 15
            if (!$copy.id) { throw 'Portable Studio did not save a copy.' }
            return $copy.id
        }
        if ($library.projects.Count -ne 4 -or $library.projects.id -notcontains $ProjectId) {
            throw 'The moved profile lost the saved copy.'
        }
        $project = Invoke-RestMethod -Uri "$origin/api/project/$ProjectId" -TimeoutSec 15
        if (!$project.blocks.Count -or $project.revision -ne 1) { throw 'Unable to reopen the moved project.' }
        Write-Host 'Portable Qt reopened the saved project after moving the application with its profile.'
    } finally {
        if ($process -and !$process.HasExited) {
            [void]$process.CloseMainWindow()
            if (!$process.WaitForExit(30000)) { throw 'Portable Studio failed to close.' }
        }
    }
}
$copyId = Test-PortableStudio $source ''
for ($attempt = 1; $attempt -le 10; $attempt++) {
    Start-Sleep -Seconds 2
    try {
        Move-Item -LiteralPath $source -Destination $second -ErrorAction Stop
        break
    } catch {
        if ($attempt -eq 10) { throw }
    }
}
Test-PortableStudio $second $copyId
$hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  SEOHubStudio-Portable-x64.zip" | Set-Content -LiteralPath "$archive.sha256" -Encoding ascii
Write-Host "Verified portable ZIP SHA-256 $hash"
