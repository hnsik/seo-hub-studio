param([string]$BaselineInstaller = $env:STUDIO_BASELINE_INSTALLER)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$testerRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('SEOHubStudio-CI-' + [guid]::NewGuid().ToString('N'))
$installDirectory = Join-Path $testerRoot 'Program'
$testDataRoot = Join-Path $testerRoot 'Local'
$database = Join-Path $testDataRoot 'SEOHubStudio\studio.sqlite3'
$previousLocal = $env:LOCALAPPDATA
$program = $null
$restoredDatabase = $null
$scheduledProfileArchive = $null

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

function Test-InstalledEditor {
    $connection = Get-NetTCPConnection -OwningProcess $program.Id -State Listen |
        Where-Object LocalAddress -eq '127.0.0.1' | Select-Object -First 1
    if (-not $connection) { throw 'The installed editor is not listening on loopback.' }
    $origin = 'http://127.0.0.1:' + $connection.LocalPort
    $catalog = Invoke-WebRequest -Uri "$origin/hosting-comparison.js" -TimeoutSec 10
    if ($catalog.Content -notmatch 'const hostingComparisonDate' -or $catalog.Content -notmatch 'Cloudflare Pages Free') {
        throw 'The installed hosting comparison catalog is missing.'
    }
    $notices = Invoke-WebRequest -Uri "$origin/api/site-health/notifications" -TimeoutSec 10
    if ($notices.Content -ne '[]') { throw 'An empty installation reported certificate notifications.' }
    $reminders = Invoke-WebRequest -Uri "$origin/api/domain-registration/reminders" -TimeoutSec 10
    if ($reminders.Content -ne '[]') { throw 'An empty installation reported domain reminders.' }
    $library = Invoke-RestMethod -Uri "$origin/api/library" -TimeoutSec 10
    $headers = @{ Origin = $origin; 'X-Studio' = '1' }
    $page = $library.projects[0]
    $indexEditor = Invoke-WebRequest -Uri "$origin/indexing.js" -TimeoutSec 10
    if ($indexEditor.Content -notmatch 'function openIndexDiagnostics') { throw 'Missing index diagnostics.' }
    $indexOptions = @{ id=$page.id; revision=[int]$page.revision } | ConvertTo-Json -Compress
    $diagnostics = Invoke-RestMethod -Method Post -Uri "$origin/api/indexing/diagnostics" -Headers $headers `
        -Body $indexOptions -ContentType 'application/json' -TimeoutSec 10
    if ($diagnostics.pages[0].page -ne 'index.html' -or !$diagnostics.pages[0].reachable -or
        $diagnostics.revision -ne $page.revision) { throw 'Incorrect diagnostics for the current revision.' }
    $indexExport = Invoke-WebRequest -Method Post -Uri "$origin/api/indexing/diagnostics-csv" -Headers $headers `
        -Body $indexOptions -ContentType 'application/json' -TimeoutSec 10
    if ($indexExport.Content -notmatch 'index.html') { throw 'Missing home page in diagnostics CSV.' }
    $monitor = Invoke-RestMethod -Method Post -Uri "$origin/api/indexing/monitor" -Headers $headers `
        -Body $indexOptions -ContentType 'application/json' -TimeoutSec 10
    if ($monitor.revision -ne $page.revision -or $monitor.pages[0].page -ne 'index.html' -or
        $monitor.pages[0].created) { throw 'The new profile has unexpected URL inspection results.' }
    $refresh = Invoke-RestMethod -Method Post -Uri "$origin/api/content-refresh" -Headers $headers `
        -Body $indexOptions -ContentType 'application/json' -TimeoutSec 10
    if ($refresh.revision -ne $page.revision -or $null -eq $refresh.source_count) {
        throw 'The installed content refresh report is incomplete.'
    }
    $projectBody = (Invoke-WebRequest -Uri "$origin/api/project/$($page.id)" -TimeoutSec 10).Content
    $quality = Invoke-RestMethod -Method Post -Uri "$origin/api/content-review" -Headers $headers `
        -Body $projectBody -ContentType 'application/json; charset=utf-8' -TimeoutSec 10
    if ($quality.pages -lt 1 -or $null -eq $quality.quality.total) { throw 'Missing text review.' }
    $performanceScript = Invoke-WebRequest -Uri "$origin/performance-audit.js" -TimeoutSec 10
    if ($performanceScript.Content -notmatch 'function openPerformanceAudit') { throw 'Missing performance panel.' }
    $perfRequest = @{ id=$page.id; revision=[int]$page.revision; action='lab'; width=390 } | ConvertTo-Json -Compress
    $lab = Invoke-RestMethod -Method Post -Uri "$origin/api/audit-performance" -Headers $headers `
        -Body $perfRequest -ContentType 'application/json' -TimeoutSec 55
    $sample = $lab.history[0]
    if (!$sample.id -or $sample.source -ne 'lab' -or $sample.width -ne 390 -or $sample.duration -lt 1499 -or
        $null -ne $sample.inp -or $sample.exceptions -or $sample.brokenScripts -or $sample.rejections) {
        throw 'Invalid local measurement or JavaScript error.'
    }
    Write-Output "Local audit at 390 px, load $($sample.loaded) ms, FCP $($sample.fcp), LCP $($sample.lcp), CLS $($sample.cls)."
    $seoPanel = Invoke-WebRequest -Uri "$origin/seo-report.js" -TimeoutSec 10
    if ($seoPanel.Content -notmatch 'function openSeoReport') { throw 'Missing SEO report.' }
    $seoSummary = Invoke-RestMethod -Method Post -Uri "$origin/api/seo-report" -Headers $headers `
        -Body $indexOptions -ContentType 'application/json' -TimeoutSec 20
    $tally = $seoSummary.counts
    if ($seoSummary.revision -ne $page.revision -or $tally.pass -le 0 -or
        $seoSummary.rows.Count -ne ($tally.error + $tally.warning + $tally.pass + $tally.advice) -or
        !($seoSummary.rows | Where-Object { $_.title -eq 'LCP' })) { throw 'Invalid SEO summary.' }
    $analyticsScript = Invoke-WebRequest -Uri "$origin/traffic-segments.js" -TimeoutSec 10
    if ($analyticsScript.Content -notmatch 'function trafficSegments') { throw 'Missing analytics panel.' }
    $trafficOptions = @{ id=$page.id; provider='csv'; group='source'; start='2026-01-01'; end='2026-01-31'
        content="sessionSource,sessionMedium,sessions,organic_sessions,views,outbound_clicks`nnewsletter,email,35,0,69,7" }
    $trafficReport = Invoke-RestMethod -Method Post -Uri "$origin/api/analytics/segments/load" -Headers $headers `
        -Body ($trafficOptions | ConvertTo-Json -Compress) -ContentType 'application/json' -TimeoutSec 10
    if ($trafficReport.totals.views -ne 69 -or $trafficReport.rows[0].outbound_clicks -ne 7) {
        throw 'The installed editor did not parse the aggregate traffic report.'
    }
    $trafficKey = @{ id=$page.id; report=$trafficReport.id } | ConvertTo-Json -Compress
    $trafficExport = Invoke-WebRequest -Method Post -Uri "$origin/api/analytics/segments/export" -Headers $headers `
        -Body $trafficKey -ContentType 'application/json' -TimeoutSec 10
    if ($trafficExport.Content -notmatch 'newsletter,email,35,0,69,7') { throw 'Incomplete traffic CSV.' }
    $sample = @{id=$page.id; query='Coastal trail'; day='2026-01-01'; source='Test'; geo='PT'
        language='pt'; device='mobile'; engine='google'; results="1|https://ad.example/|ad`n3|https://trail.example/|organic"}
    $record = Invoke-RestMethod -Method Post -Uri "$origin/api/serp-archive/add" -Headers $headers `
        -Body ($sample | ConvertTo-Json -Compress) -ContentType 'application/json' -TimeoutSec 10
    $period = Invoke-RestMethod -Method Post -Uri "$origin/api/serp-archive/period" -Headers $headers `
        -Body (@{id=$page.id; snapshot=$record.id} | ConvertTo-Json -Compress) -ContentType 'application/json' -TimeoutSec 10
    if ($period.rows.Count -ne 1 -or $period.rows[0].domain -ne 'trail.example') { throw 'Invalid SERP period.' }
    $queueArgs = @{id=$page.id; revision=[int]$page.revision; serp=$record.id; urls=@('https://trail.example/')}
    $study = Invoke-RestMethod -Method Post -Uri "$origin/api/competitors/create" -Headers $headers `
        -Body ($queueArgs | ConvertTo-Json -Compress) -ContentType 'application/json' -TimeoutSec 10
    if ($study.rows[0].state -ne 'pending' -or $study.rows[0].position -ne 3) { throw 'Invalid research queue.' }
    $refList = Invoke-RestMethod -Method Post -Uri "$origin/api/competitors/reference-list" -Headers $headers `
        -Body $indexOptions -ContentType 'application/json' -TimeoutSec 10
    if ($refList.Count -ne 17) { throw 'The reference preset must have 17 entries.' }
    $probeUrl = [Uri]::EscapeDataString('https://walk.vercel.app/guide')
    $probeFrame = Invoke-RestMethod -Method Post -Uri "$origin/api/competitors/file?id=$($page.id)&url=$probeUrl" -Headers $headers `
        -Body '<header><h1>Trail</h1></header><footer>Contact</footer>' -ContentType 'text/html' -TimeoutSec 10
    $refArgs = @{id=$page.id;source='html'} | ConvertTo-Json -Compress
    $refReport = Invoke-RestMethod -Method Post -Uri "$origin/api/competitors/patterns" -Headers $headers `
        -Body $refArgs -ContentType 'application/json' -TimeoutSec 10
    if ($refReport.rows[0].platform -ne 'Vercel' -or $refReport.rows[0].blocks.footer -ne 1) { throw 'Invalid reference comparison.' }
    $historyArgs = @{id=$page.id;name='city-trails.example';marks='Trails'} | ConvertTo-Json -Compress
    $historyCheck = Invoke-RestMethod -Method Post -Uri "$origin/api/domain-archive/timeline" -Headers $headers `
        -Body $historyArgs -ContentType 'application/json' -TimeoutSec 10
    if ($historyCheck.matches[0].kind -ne 'part' -or $historyCheck.rows.Count -ne 0) { throw 'Invalid local brand comparison.' }
    $complianceBody = @{id=$page.id; country='GB'} | ConvertTo-Json -Compress
    $review = Invoke-RestMethod -Method Post -Uri "$origin/api/compliance" -Headers $headers -Body $complianceBody -ContentType 'application/json'
    if ($review.categories.Count -ne 9) { throw 'The compliance categories are incomplete.' }
    $area = $review.categories | Where-Object key -eq 'advertising'
    $finding = @{id=$page.id; country='GB'; category='advertising'; status='restricted'; material=$true;
        version=[int]$area.review.version; project_revision=$review.project_revision; checked='2026-01-01';
        source='https://fixture.example/rules'; note='Native fixture.'}
    $review = Invoke-RestMethod -Method Post -Uri "$origin/api/compliance/save" -Headers $headers `
        -Body ($finding | ConvertTo-Json) -ContentType 'application/json'
    if ($review.holds.Count -ne 1) { throw 'The material restriction was not recorded.' }
    $finding.version++
    $finding.status = 'allowed'
    $finding.material = $false
    $finding.resolved = $true
    $review = Invoke-RestMethod -Method Post -Uri "$origin/api/compliance/save" -Headers $headers `
        -Body ($finding | ConvertTo-Json) -ContentType 'application/json'
    if ($review.holds.Count -ne 0) { throw 'The reviewed restriction was not resolved.' }
    $intent = @{id=$page.id; country='GB'; topic='allowed'; revision=0; queries=@('compare price', 'sign in')}
    $prior = Invoke-RestMethod -Method Post -Uri "$origin/api/research/intent" -Headers $headers `
        -Body (@{id=$page.id} | ConvertTo-Json) -ContentType 'application/json' -TimeoutSec 10
    if ($prior) { $intent.revision = $prior.revision }
    $intentReview = Invoke-RestMethod -Method Post -Uri "$origin/api/research/intent/save" -Headers $headers `
        -Body ($intent | ConvertTo-Json) -ContentType 'application/json' -TimeoutSec 10
    if ($intentReview.rows[0].kind -ne 'mixed' -or $intentReview.rows[1].kind -ne 'navigational') { throw 'Intent review failed.' }
    $auditUrl = [Uri]::EscapeDataString('https://fixture.example/article')
    $content = Invoke-RestMethod -Method Post -Uri "$origin/api/competitors/file?id=$($page.id)&url=$auditUrl" -Headers $headers `
        -Body '<h2>Orbital dust?</h2><p>Reference data.</p>' -ContentType 'text/html' -TimeoutSec 10
    if ($content.coverage.rows[0].state -ne 'missing' -or $content.input -ne 'html') { throw 'Installed content gap analysis failed.' }
    $plan = Invoke-WebRequest -Method Post -Uri "$origin/api/competitors/plan" -Headers $headers `
        -Body (@{id=$page.id; snapshot=$content.snapshot} | ConvertTo-Json) -ContentType 'application/json' -TimeoutSec 10
    if ($plan.Headers['Content-Disposition'] -notmatch 'content-plan.csv') { throw 'Content plan export failed.' }
    $observations = @'
provider,property,dimension,start,end,key,page,impressions,position
google,https://fixture.example/,query_page,2026-01-01,2026-01-31,orbital dust,https://fixture.example/,10,3
google,https://fixture.example/,query_page,2026-01-01,2026-01-31,orbital dust,https://fixture.example/guide.html,8,6
'@
    $comparison = Invoke-RestMethod -Method Post -Uri "$origin/api/cannibalization/import?id=$($page.id)" -Headers $headers `
        -Body $observations -ContentType 'text/csv' -TimeoutSec 10
    if ($comparison.total -ne 1 -or $comparison.pairs[0].match -ne 'exact') { throw 'Installed query comparison failed.' }
    $probeArgs = @{id=$page.id; targets=@('mcp')} | ConvertTo-Json -Compress
    $probe = Invoke-RestMethod -Method Post -Uri "$origin/api/connection-diagnostics/run" -Headers $headers -ContentType 'application/json' -Body $probeArgs -TimeoutSec 35
    if ($probe.checks[0].state -ne 'connected' -or $probe.checks[0].scope -ne 'selected-projects') {
        throw 'The installed MCP executable did not complete the scoped connection check.'
    }
    $pagesScript = Invoke-WebRequest -Uri "$origin/github-pages.js" -TimeoutSec 10
    $pagesHistory = Invoke-WebRequest -Uri "$origin/api/github-pages/history/$($page.id)" -TimeoutSec 10
    if ($pagesScript.Content -notmatch 'showPlan' -or $pagesHistory.Content -ne '[]') {
        throw 'The installed GitHub Pages integration or its local history is unavailable.'
    }
    $dns = Invoke-WebRequest -Uri "$origin/dns.js" -TimeoutSec 10
    $dnsHistory = Invoke-WebRequest -Uri "$origin/api/dns/history/$($page.id)" -TimeoutSec 10
    if ($dns.Content -notmatch 'dnsPlanActions' -or $dnsHistory.Content -ne '[]') {
        throw 'The installed DNS manager or its local history is unavailable.'
    }
    $candidateBody = '{"phrase":"Studio Demo","endings":[".com",".pages.dev"]}'
    $candidates = Invoke-RestMethod -Method Post -Uri "$origin/api/domain-finder/generate" -Headers $headers -ContentType 'application/json' -Body $candidateBody -TimeoutSec 10
    if ('studio-demo.pages.dev' -notin $candidates.name) {
        throw 'The installed domain finder did not generate the expected hosting candidate.'
    }
    $migration = Invoke-WebRequest -Uri "$origin/site-migration.js" -TimeoutSec 10
    $migrationHistory = Invoke-WebRequest -Uri "$origin/api/site-migration/history/$($page.id)" -TimeoutSec 10
    if ($migration.Content -notmatch 'verificationPanel' -or $migrationHistory.Content -ne '[]') {
        throw 'The installed migration workflow or its local history is unavailable.'
    }
    $sftp = Invoke-WebRequest -Uri "$origin/sftp-publish.js" -TimeoutSec 10
    $sftpHistory = Invoke-WebRequest -Uri "$origin/api/sftp/history/$($page.id)" -TimeoutSec 10
    if ($sftp.Content -notmatch 'openSftpPublisher' -or $sftpHistory.Content -ne '[]') {
        throw 'The installed SFTP workflow or its local history is unavailable.'
    }
    $productionHistory = Invoke-WebRequest -Uri "$origin/api/cloudflare/production/history/$($page.id)" -TimeoutSec 10
    if ($productionHistory.Content -ne '[]') {
        throw 'The installed Cloudflare Production history is unavailable.'
    }
    $telegramScript = Invoke-WebRequest -Uri "$origin/telegram-notifications.js" -TimeoutSec 10
    $telegramSettings = Invoke-RestMethod -Uri "$origin/api/telegram/settings" -TimeoutSec 10
    if ($telegramScript.Content -notmatch 'telegram/settings' -or $telegramSettings.enabled -ne $false -or
        $telegramSettings.token_ready -ne $false -or $null -eq $telegramSettings.options.dns) {
        throw 'The installed Telegram notification settings are unavailable.'
    }
    $updateScript = Invoke-WebRequest -Uri "$origin/desktop-updates.js" -TimeoutSec 10
    $updateStatus = Invoke-RestMethod -Uri "$origin/api/updates/status" -TimeoutSec 10
    if ($updateScript.Content -notmatch 'updates/check' -or $updateStatus.installed_version -notmatch '^\d+\.\d+\.\d+$') {
        throw 'The installed update panel or version is unavailable.'
    }
    $spendScript = Invoke-WebRequest -Uri "$origin/api-spend.js" -TimeoutSec 10
    $financeBody = @{id = $page.id} | ConvertTo-Json -Compress
    $spendReport = Invoke-RestMethod -Method Post -Uri "$origin/api/spend/report" -Headers $headers `
        -Body $financeBody -ContentType 'application/json' -TimeoutSec 10
    $excel = Invoke-WebRequest -Method Post -Uri "$origin/api/finance/export-xlsx" -Headers $headers `
        -Body $financeBody -ContentType 'application/json' -TimeoutSec 10
    if ($spendScript.Content -notmatch 'spend/quote' -or $spendReport.total -ne 0 -or
        $excel.Headers['Content-Disposition'] -notmatch 'finance\.xlsx') {
        throw 'Installed spending controls or Excel export are unavailable.'
    }
    $code = @{
        id = $page.id; revision = $page.revision; page = ''; html = '<p>A local code check</p>';
        css = '@media (max-width: 599px) { p { color: #334455 } }'; js = ''; preview = $false
    } | ConvertTo-Json -Compress
    $check = Invoke-RestMethod -Method Post -Uri "$origin/api/code-page" -Headers $headers `
        -Body $code -ContentType 'application/json' -TimeoutSec 10
    if ($check.errors.Count -ne 0 -or $check.html -ne '<p>A local code check</p>') {
        throw 'The installed editor could not validate page HTML and CSS.'
    }
    $body = @{
        id = $page.id; files = @('avia.webp'); format = 'avif'; ratio = 'square';
        anchor = 'center'; long_edge = 64; quality = 80
    } | ConvertTo-Json -Compress
    $result = Invoke-RestMethod -Method Post -Uri "$origin/api/media-library/transform" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 20
    $copy = $result.items[0]
    if ($copy.filename -notmatch '^[a-f0-9]{64}\.avif$' -or $copy.width -ne 64 -or $copy.height -ne 64) {
        throw 'The installed encoder did not create a 64 × 64 AVIF image.'
    }
    $asset = Invoke-WebRequest -Uri "$origin/assets/$($copy.filename)" -TimeoutSec 10
    if ($asset.Headers['Content-Type'] -notcontains 'image/avif' -or $asset.RawContentLength -ne $copy.size) {
        throw 'The installed editor returned an invalid AVIF asset.'
    }
    $body = @{ id = $page.id; revision = $page.revision; page = ''; profile = 'mobile' } | ConvertTo-Json -Compress
    $load = Invoke-RestMethod -Method Post -Uri "$origin/api/mobile-load/start" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($load.url -notmatch '^/mobile-load/([a-f0-9]{32})/$') { throw 'Missing connection profile session.' }
    $token = $Matches[1]
    $preview = Invoke-WebRequest -Uri "$origin$($load.url)" -TimeoutSec 10
    $styleUrl = $load.url + 'site.css'
    if (-not $preview.Content.Contains($styleUrl)) { throw 'The measured preview has no scoped stylesheet.' }
    $style = Invoke-WebRequest -Uri "$origin$styleUrl" -TimeoutSec 10
    if ($style.RawContentLength -le 0) { throw 'The measured preview returned an empty stylesheet.' }
    $body = @{ token = $token } | ConvertTo-Json -Compress
    $null = Invoke-RestMethod -Method Post -Uri "$origin/api/mobile-load/stop" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    $fontFixture = Join-Path $testerRoot 'packaging-sample.ttf'
    $makeFont = @'
import sys
from pathlib import Path
sys.path.insert(0, 'tests')
from test_site_fonts import example_font
Path(sys.argv[1]).write_bytes(example_font())
'@
    python -c $makeFont $fontFixture
    $font = Invoke-RestMethod -Method Post -Uri "$origin/api/fonts/upload" -Headers $headers `
        -InFile $fontFixture -ContentType 'application/octet-stream' -TimeoutSec 10
    $body = @{ file = $font.file } | ConvertTo-Json -Compress
    $woff2 = Invoke-RestMethod -Method Post -Uri "$origin/api/fonts/woff2" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($woff2.file -notmatch '^[a-f0-9]{64}\.woff2$' -or $woff2.bytes -ge $woff2.original_bytes) {
        throw 'The installed editor could not create a smaller WOFF2 font.'
    }
    $htmlPath = Join-Path $testerRoot 'screenshot-fixture.html'
    [System.IO.File]::WriteAllText($htmlPath, ('<html><head><style>body{background:#aabbcc}</style></head>' +
        '<body><h1>Screenshot fixture</h1><section><h2>Reusable fixture</h2><p id="dynamic"></p></section>' +
        '<script>setTimeout(() => { document.getElementById("dynamic").textContent = "Editable component content"; }, 80);</script></body></html>'))
    $source = Invoke-RestMethod -Method Post -Uri "$origin/api/import-capture/file?dynamic=1" -Headers $headers `
        -InFile $htmlPath -ContentType 'application/octet-stream' -TimeoutSec 25
    $body = @{ token = $source.token; styles = @{ mobile = @{}; tablet = @{}; desktop = @{} } } |
        ConvertTo-Json -Depth 4 -Compress
    $imported = Invoke-RestMethod -Method Post -Uri "$origin/api/import-capture/finish" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($imported.name -ne 'Screenshot fixture') { throw 'The installed editor could not import the local snapshot.' }
    if ($imported.import_report.dynamic_scripts -ne 1 -or
        @($imported.blocks | Where-Object { $_.body -eq 'Editable component content' }).Count -ne 1) {
        throw 'The installed editor did not restore script-generated text.'
    }
    if (@($source.sections).Count -ne 1) { throw 'The installed editor could not identify the source section.' }
    $body = @{ token = $source.token; section = $source.sections[0];
        styles = @{ mobile = @{}; tablet = @{}; desktop = @{} } } | ConvertTo-Json -Depth 4 -Compress
    $prepared = Invoke-RestMethod -Method Post -Uri "$origin/api/import-capture/component/prepare" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($prepared.blocks[0].title -ne 'Reusable fixture') { throw 'The component draft contains an unexpected block.' }
    $body = @{ token = $source.token; draft = $prepared.draft; name = 'Reusable fixture' } | ConvertTo-Json -Compress
    $component = Invoke-RestMethod -Method Post -Uri "$origin/api/import-capture/component/save" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    $body = @{ id = $imported.id; revision = $imported.revision; component = $component.id } | ConvertTo-Json -Compress
    $inserted = Invoke-RestMethod -Method Post -Uri "$origin/api/components/insert" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if (-not $inserted.first -or $inserted.project.revision -ne ($imported.revision + 1)) {
        throw 'The installed editor could not insert the saved component.'
    }
    $body = @{ token = $source.token; styles = @{ mobile = @{}; tablet = @{}; desktop = @{} };
        provider = 'openai'; model = 'test-no-send'; key = 'synthetickey'; goal = 'Test garden'; language = 'en';
        confirmed = $false } | ConvertTo-Json -Depth 4 -Compress
    $blocked = Invoke-WebRequest -Method Post -Uri "$origin/api/design-reconstruction/draft" -Headers $headers `
        -Body $body -ContentType 'application/json' -SkipHttpErrorCheck -TimeoutSec 10
    if ($blocked.StatusCode -ne 400) { throw 'The installed editor did not enforce reconstruction consent.' }
    $body = @{ token = $source.token; width = 390 } | ConvertTo-Json -Compress
    $pair = Invoke-RestMethod -Method Post -Uri "$origin/api/import-capture/screenshots" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 50
    if ($pair.difference.total -ne (390 * 844) -or $pair.difference.different -le 0) {
        throw 'The installed editor could not compare the PNG pair.'
    }
    foreach ($encoded in @($pair.original, $pair.reconstructed)) {
        $png = [System.Convert]::FromBase64String($encoded)
        if ($png.Length -lt 24 -or ($png[0..7] -join ',') -ne '137,80,78,71,13,10,26,10' -or
            ($png[16..23] -join ',') -ne '0,0,1,134,0,0,3,76') {
            throw 'The installed screenshot service did not return a 390 x 844 PNG.'
        }
    }
    $queueFixture = Join-Path $testerRoot 'queued-fixture.html'
    [System.IO.File]::WriteAllText($queueFixture, ('<!doctype html><style>h1{font-size:35px}' +
        '@media(max-width:599px){h1{font-size:23px}}</style><main></main>' +
        '<script type="module">export const title = await Promise.resolve("Queued fixture");' +
        'document.querySelector("main").innerHTML="<h1>"+title+"</h1><p>Queue result</p>";</script>'))
    $queued = Invoke-RestMethod -Method Post -Uri "$origin/api/import-queue/file?render_dynamic=1&name=queued-fixture.html" `
        -Headers $headers -InFile $queueFixture -ContentType 'application/octet-stream' -TimeoutSec 10
    $deadline = [DateTime]::UtcNow.AddSeconds(40)
    do {
        $jobs = Invoke-RestMethod -Uri "$origin/api/import-queue" -TimeoutSec 10
        $job = $jobs | Where-Object id -eq $queued[0].id
        if ($job.state -in @('completed', 'failed')) { break }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)
    if ($job.state -ne 'completed' -or $job.report.captured_profiles -ne 3 -or $job.report.dynamic_scripts -ne 1) {
        throw "The installed editor did not finish the queued dynamic import. $($job.message)"
    }
    $preview = Invoke-WebRequest -Uri "$origin/preview/$($job.project)" -TimeoutSec 10
    if ($preview.Content -notmatch 'Queued fixture' -or $preview.Content -notmatch 'viewport-fit=cover' -or
        $preview.Content -notmatch 'font-size:23px') {
        throw 'The installed queue did not save the imported text, responsive style and safe-area viewport.'
    }
    $researchFixture = Join-Path $testerRoot 'research-fixture.csv'
    [System.IO.File]::WriteAllText($researchFixture, ('country,language,engine,query,source,date,volume' + "`n" +
        'BR,pt-BR,google,example search,Local fixture,2026-11-25,42'))
    $dataset = Invoke-RestMethod -Method Post -Uri "$origin/api/research/import?name=Windows%20fixture" `
        -Headers $headers -InFile $researchFixture -ContentType 'application/octet-stream' -TimeoutSec 10
    $body = @{ id = $dataset.id; name = 'Brazil'; filters = @{ country = 'BR' };
        weights = @{ demand = 1; trend = 0; competition = 0; content = 0; gap = 0; difficulty = 0 } } |
        ConvertTo-Json -Depth 4 -Compress
    $comparison = Invoke-RestMethod -Method Post -Uri "$origin/api/research/comparisons/save" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    $report = Invoke-WebRequest -Method Post -Uri "$origin/api/research/export-xlsx" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($comparison.filters.country -ne 'BR' -or $report.Headers['Content-Disposition'] -notmatch 'geo-research\.xlsx' -or
        $report.RawContentLength -lt 100) {
        throw 'The installed editor did not save and export the GEO comparison.'
    }
    $workbookFile = Join-Path $testerRoot 'geo-roundtrip.xlsx'
    [IO.File]::WriteAllBytes($workbookFile, $report.RawContentStream.ToArray())
    $fromExcel = Invoke-RestMethod -Method Post -Uri "$origin/api/research/import-xlsx?name=Excel%20roundtrip" -Headers $headers `
        -InFile $workbookFile -ContentType 'application/octet-stream' -TimeoutSec 20
    if (!$fromExcel.id) { throw 'Installed Excel reader did not reopen the exported workbook.' }
    $options = Invoke-RestMethod -Uri "$origin/api/research/source-options" -TimeoutSec 10
    $sourceScript = Invoke-WebRequest -Uri "$origin/research-sources.js" -TimeoutSec 10
    if (225 -notin $options.yandex_regions.id -or $sourceScript.Content -notmatch 'research/source') {
        throw 'The installed editor is missing the GEO provider controls.'
    }
    $otherDataset = Invoke-RestMethod -Method Post -Uri "$origin/api/research/import?name=Second%20fixture" `
        -Headers $headers -InFile $researchFixture -ContentType 'application/octet-stream' -TimeoutSec 10
    $mergeBody = @{ name = 'Combined fixture'; datasets = @($dataset.id, $otherDataset.id) } | ConvertTo-Json -Compress
    $merged = Invoke-RestMethod -Method Post -Uri "$origin/api/research/combine" -Headers $headers `
        -Body $mergeBody -ContentType 'application/json' -TimeoutSec 10
    $query = @{ id = $merged.id; weights = @{ demand = 1; trend = 0; competition = 0; content = 0; gap = 0; difficulty = 0 } } |
        ConvertTo-Json -Depth 4 -Compress
    $observations = Invoke-RestMethod -Method Post -Uri "$origin/api/research/query" -Headers $headers `
        -Body $query -ContentType 'application/json' -TimeoutSec 10
    if ($observations.total -ne 1 -or $observations.rows[0].volume -ne 42) {
        throw 'The installed editor did not merge GEO observations without duplicates.'
    }
    $gameScript = Invoke-WebRequest -Uri "$origin/game-discovery.js" -TimeoutSec 10
    $body = @{ url = 'https://studio.example/releases.rss'; developer = 'Example Studio' } | ConvertTo-Json -Compress
    $feed = Invoke-RestMethod -Method Post -Uri "$origin/api/games/feed" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    $feedFixture = Join-Path $testerRoot 'releases.rss'
    [System.IO.File]::WriteAllText($feedFixture, ('<rss version="2.0"><channel><item><title>Example game</title>' +
        '<link>/games/example</link></item></channel></rss>'))
    $feedImport = Invoke-RestMethod -Method Post -Uri "$origin/api/games/import-feed?feed=$($feed.id)" `
        -Headers $headers -InFile $feedFixture -ContentType 'application/octet-stream' -TimeoutSec 10
    $inbox = Invoke-RestMethod -Uri "$origin/api/games/discover" -TimeoutSec 10
    $body = @{ name = 'Example game'; developer = 'Example Studio'; watched = $true;
        discovery = $inbox.items[0].id } | ConvertTo-Json -Compress
    $game = Invoke-RestMethod -Method Post -Uri "$origin/api/games/save" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    $body = @{ game = $game.id; dataset = $merged.id; query = 'example search'; metric = 'volume'; period = 30; follow_imports = $true } |
        ConvertTo-Json -Compress
    $monitor = Invoke-RestMethod -Method Post -Uri "$origin/api/games/trends" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($gameScript.Content -notmatch 'gameDiscoveryView' -or $feed.id -notin $inbox.feeds.id -or $feedImport.added -ne 1 -or
        !$game.watched -or $monitor.report.history[0].value -ne 42) {
        throw 'The installed editor did not register a release feed and save a game trend report.'
    }
    $jsonFeed = '{"version":"https://jsonfeed.org/version/1.1","items":[{"id":"local-release","title":"JSON fixture","url":"https://studio.example/json-release"}]}'
    $jsonResult = Invoke-RestMethod -Method Post -Uri "$origin/api/games/import-feed?feed=$($feed.id)" -Headers $headers `
        -Body $jsonFeed -ContentType 'application/feed+json' -TimeoutSec 10
    if ($jsonResult.added -ne 1) { throw 'JSON Feed did not add the release.' }
    $newObservations = "country,language,engine,query,source,date,volume`nBR,pt-BR,google,example search,Local fixture,2026-11-26,56"
    $null = Invoke-RestMethod -Method Post -Uri "$origin/api/research/import?name=Combined%20fixture" -Headers $headers `
        -Body $newObservations -ContentType 'text/csv' -TimeoutSec 10
    $trendAlerts = Invoke-RestMethod -Uri "$origin/api/games/trend-alerts" -TimeoutSec 10
    if ($trendAlerts.total -ne 1 -or $trendAlerts.items[0].before -ne 42 -or $trendAlerts.items[0].after -ne 56) {
        throw 'Installed game monitoring did not detect the new comparable observation.'
    }
    $scheduleSettings = Invoke-RestMethod -Uri "$origin/api/profile/schedule" -TimeoutSec 10
    $body = @{ revision = $scheduleSettings.settings.revision; interval_days = 7; keep = 3 } | ConvertTo-Json -Compress
    $null = Invoke-RestMethod -Method Post -Uri "$origin/api/profile/schedule" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        $scheduleSettings = Invoke-RestMethod -Uri "$origin/api/profile/schedule" -TimeoutSec 10
        if ($scheduleSettings.copies.Count -and !$scheduleSettings.settings.running) { break }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    if (!$scheduleSettings.copies.Count -or $scheduleSettings.settings.running) {
        throw 'The installed editor did not create a scheduled profile archive.'
    }
    $script:scheduledProfileArchive = Join-Path (Split-Path $database) "profile-backups\$($scheduleSettings.copies[0].name)"
    if (!(Test-Path $script:scheduledProfileArchive)) { throw 'The scheduled profile ZIP is missing.' }
    $profileZip = Join-Path $testerRoot 'profile.zip'
    Invoke-WebRequest -Method Post -Uri "$origin/api/profile/backup" -Headers $headers -Body '{}' `
        -ContentType 'application/json' -OutFile $profileZip -TimeoutSec 20
    $restored = Invoke-RestMethod -Method Post -Uri "$origin/api/profile/restore" -Headers $headers `
        -InFile $profileZip -ContentType 'application/octet-stream' -TimeoutSec 20
    $script:restoredDatabase = Join-Path $restored.path 'studio.sqlite3'
    if (!$restored.can_open -or $script:restoredDatabase -eq $database -or !(Test-Path $script:restoredDatabase)) {
        throw 'The installed editor did not restore a separate Studio profile.'
    }
    $body = @{ profile = $restored.id } | ConvertTo-Json -Compress
    $opened = Invoke-RestMethod -Method Post -Uri "$origin/api/profile/open" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if (!$opened.opened) { throw 'The installed editor did not launch the restored profile.' }
    $copyProgram = $null
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(25)
        $connection = $null
        while (!$connection -and [DateTime]::UtcNow -lt $deadline) {
            $child = Get-CimInstance -ClassName Win32_Process -Filter "ParentProcessId=$($program.Id) AND Name='SEOHubStudio.exe'" |
                Select-Object -First 1
            if ($child) {
                $copyProgram = Get-Process -Id $child.ProcessId
                $connection = Get-NetTCPConnection -OwningProcess $copyProgram.Id -State Listen -ErrorAction SilentlyContinue |
                    Where-Object LocalAddress -eq '127.0.0.1' | Select-Object -First 1
            }
            if (!$connection) { Start-Sleep -Milliseconds 250 }
        }
        if (!$connection) { throw 'The restored Studio profile did not start listening on loopback.' }
        $restoredOrigin = 'http://127.0.0.1:' + $connection.LocalPort
        $copyHeaders = @{ Origin=$restoredOrigin; 'X-Studio'='1' }
        $copyTraffic = Invoke-RestMethod -Method Post -Uri "$restoredOrigin/api/analytics/segments/open" `
            -Headers $copyHeaders -Body $trafficKey -ContentType 'application/json' -TimeoutSec 10
        if ($copyTraffic.id -ne $trafficReport.id -or $copyTraffic.totals.views -ne 69) {
            throw 'The restored profile lost its saved traffic report.'
        }
        $copyStudies = Invoke-RestMethod -Method Post -Uri "$restoredOrigin/api/competitors/studies" `
            -Headers $copyHeaders -Body $trafficKey -ContentType 'application/json' -TimeoutSec 10
        if ($copyStudies[0].query -ne 'Coastal trail') { throw 'The restored profile lost the competitor study.' }
        $copyStudy = Invoke-RestMethod -Method Post -Uri "$restoredOrigin/api/competitors/load" `
            -Headers $copyHeaders -Body (@{id=($trafficKey | ConvertFrom-Json).id; study=$copyStudies[0].id} | ConvertTo-Json -Compress) `
            -ContentType 'application/json' -TimeoutSec 10
        if ($copyStudy.rows[0].state -ne 'pending' -or $copyStudy.rows[0].position -ne 3) { throw 'Invalid restored study.' }
        $refArgs = @{id=($trafficKey | ConvertFrom-Json).id;source='html'} | ConvertTo-Json -Compress
        $refHistory = Invoke-RestMethod -Method Post -Uri "$restoredOrigin/api/competitors/patterns" -Headers $copyHeaders `
            -Body $refArgs -ContentType 'application/json' -TimeoutSec 10
        if (!($refHistory.rows | Where-Object platform -eq 'Vercel')) { throw 'Reference metadata was lost after profile transfer.' }
        $copyMonitor = Invoke-RestMethod -Uri "$restoredOrigin/api/games/trends?game=$($game.id)" -TimeoutSec 10
        if ($copyMonitor.report.history[0].value -ne 56) { throw 'The restored profile lost its saved game research.' }
    } finally {
        if ($copyProgram -and !$copyProgram.HasExited) {
            if ($copyProgram.CloseMainWindow()) { $null = $copyProgram.WaitForExit(4000) }
            if (!$copyProgram.HasExited) { $copyProgram.Kill($true); $copyProgram.WaitForExit() }
        }
    }
    $publishedProject = $inserted.project
    $body = @{ id = $publishedProject.id; revision = $publishedProject.revision; provider = 'vercel';
        target = 'prj_SmokeTest'; mode = 'preview'; due = ([DateTimeOffset]::UtcNow.AddHours(1).ToUnixTimeSeconds()) } |
        ConvertTo-Json -Compress
    $schedule = Invoke-RestMethod -Method Post -Uri "$origin/api/scheduled-publish/plan" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($schedule.state -ne 'planned') { throw 'The installed editor did not prepare a publication schedule.' }
    $body = @{ id = $publishedProject.id; schedule = $schedule.id; confirmed = $true; token = 'synthetic-schedule-token' } |
        ConvertTo-Json -Compress
    $confirmed = Invoke-RestMethod -Method Post -Uri "$origin/api/scheduled-publish/confirm" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($confirmed.state -ne 'waiting') { throw 'The installed editor did not protect the token and confirm the schedule.' }
    $body = @{ id = $publishedProject.id; schedule = $schedule.id } | ConvertTo-Json -Compress
    $cancelled = Invoke-RestMethod -Method Post -Uri "$origin/api/scheduled-publish/cancel" -Headers $headers `
        -Body $body -ContentType 'application/json' -TimeoutSec 10
    if ($cancelled.state -ne 'cancelled') { throw 'The installed editor did not cancel the publication schedule.' }
    return Join-Path (Split-Path $database) ('assets\' + $copy.filename)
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
    assert db.execute('SELECT count(*) FROM projects').fetchone()[0] == {'create': 3, 'check': 4, 'capture': 6}[sys.argv[2]]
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
        if sys.argv[2] == 'capture':
            captured, = db.execute('SELECT body FROM projects WHERE name=?', ('Screenshot fixture',)).fetchone()
            blocks = json.loads(captured)['blocks']
            assert blocks[1]['title'] == 'Screenshot fixture'
            assert sum(item['title'] == 'Reusable fixture' for item in blocks) == 2
            assert sum(item['body'] == 'Editable component content' for item in blocks) == 2
            component, = db.execute('SELECT body FROM components WHERE name=?', ('Reusable fixture',)).fetchone()
            assert json.loads(component)['blocks'][0]['title'] == 'Reusable fixture'
            schedule, = db.execute('SELECT state,credential FROM scheduled_publications').fetchall()
            assert schedule == ('cancelled', None)
            import_state, project_id, html = db.execute('SELECT state,project,html FROM import_jobs').fetchone()
            assert (import_state, html) == ('completed', None)
            queued, = db.execute('SELECT body FROM projects WHERE id=?', (project_id,)).fetchone()
            assert json.loads(queued)['name'] == 'Queued fixture'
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
    $convertedImage = Test-InstalledEditor
    Stop-Studio
    $uninstall = Start-Process -FilePath (Join-Path $installDirectory 'unins000.exe') -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -PassThru
    Wait-Setup $uninstall 'Uninstaller'
    if (Test-Path $executable) { throw 'Uninstaller did not remove the program.' }
    if (-not (Test-Path $database)) { throw 'Uninstaller removed the user database.' }
    if (-not (Test-Path $convertedImage)) { throw 'Uninstaller removed the processed user image.' }
    if (-not (Test-Path $restoredDatabase)) { throw 'Uninstaller removed the restored user profile.' }
    if (-not (Test-Path $scheduledProfileArchive)) { throw 'Uninstaller removed the automatic profile archive.' }
    python -c $fixture $database capture
} finally {
    $env:LOCALAPPDATA = $previousLocal
    if ($program -and -not $program.HasExited) { $program.Kill($true); $program.WaitForExit() }
    if (Test-Path $testerRoot) { Remove-Item -Recurse -Force $testerRoot -ErrorAction SilentlyContinue }
}
