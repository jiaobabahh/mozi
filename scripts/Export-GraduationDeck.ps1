#requires -Version 5.1
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$deckPath = Join-Path $projectRoot 'docs\graduation-defense\skymind-defense.pptx'
$pdfPath = Join-Path $projectRoot 'docs\graduation-defense\skymind-defense.pdf'
$renderPath = Join-Path $projectRoot 'logs\graduation-deck\rendered'
$testCopy = Join-Path $projectRoot 'logs\graduation-deck\native-edit-test.pptx'
New-Item -ItemType Directory -Path $renderPath -Force | Out-Null
$app = $null
$deck = $null
$edited = $null
$canQuitApp = $false
try {
    $app = New-Object -ComObject PowerPoint.Application
    $canQuitApp = ($app.Presentations.Count -eq 0)
    $deck = $app.Presentations.Open($deckPath, -1, 0, 0)
    if ($deck.Slides.Count -ne 12) { throw 'Unexpected slide count.' }
    for ($i = 1; $i -le $deck.Slides.Count; $i++) {
        $deck.Slides.Item($i).Export((Join-Path $renderPath ('slide-{0:D2}.png' -f $i)), 'PNG', 1600, 900)
    }
    $deck.SaveAs($pdfPath, 32)
    $deck.SaveCopyAs($testCopy, 24)
    $deck.Close()
    $deck = $null
    $edited = $app.Presentations.Open($testCopy, 0, 0, 0)
    $chartShape = @($edited.Slides.Item(10).Shapes | Where-Object { $_.HasChart -eq -1 })[0]
    if (-not $chartShape) { throw 'Native chart missing.' }
    $chartShape.Chart.ChartTitle.Text = 'Native chart edit check'
    $chartShape.Width = $chartShape.Width - 2
    $edited.Save()
    $edited.Close()
    $edited = $app.Presentations.Open($testCopy, -1, 0, 0)
    $chartShape = @($edited.Slides.Item(10).Shapes | Where-Object { $_.HasChart -eq -1 })[0]
    if ($chartShape.Chart.ChartTitle.Text -ne 'Native chart edit check') { throw 'Chart edit did not persist.' }
    [ordered]@{ format = 'skymind-office-check-v1'; slides = 12; rendered = 12; pdf = $pdfPath;
        native_chart_edit_saved_reopened = $true; original_deck_edited = $false;
        scope = 'Local PowerPoint only. Test copy title and width changed, not final chart data.' } |
        ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $projectRoot 'logs\graduation-deck\office-check.json')
    Write-Output 'PowerPoint open, 12 slide renders, PDF, and native chart edit/reopen completed.'
} finally {
    if ($edited) { $edited.Close() }
    if ($deck) { $deck.Close() }
    if ($app) {
        if ($canQuitApp) { $app.Quit() }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
    }
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
}
