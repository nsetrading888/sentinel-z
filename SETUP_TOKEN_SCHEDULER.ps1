# Sentinel-X :: Setup Weekly Token Refresh Task
# Run ONCE as Administrator
# Right-click -> Run with PowerShell (as Admin)

$TaskName = "SentinelX-WeeklyTokenRefresh"
$BatFile  = "C:\Users\Haaji\sentinel-x\REFRESH_TOKENS.bat"

Write-Host ""
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  Sentinel-X :: Task Scheduler Setup" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# Remove existing task if present
schtasks /delete /tn $TaskName /f 2>$null | Out-Null

# Register task using schtasks (works on ALL Windows versions)
$result = schtasks /create `
    /tn  $TaskName `
    /tr  "cmd.exe /c `"$BatFile`"" `
    /sc  WEEKLY `
    /d   SUN `
    /st  09:00 `
    /rl  HIGHEST `
    /f

if ($LASTEXITCODE -eq 0) {
    Write-Host "  SUCCESS! Task registered:" -ForegroundColor Green
    Write-Host ""
    Write-Host "  Name  : $TaskName" -ForegroundColor White
    Write-Host "  Runs  : Every Sunday at 9:00 AM" -ForegroundColor White
    Write-Host "  File  : $BatFile" -ForegroundColor White
    Write-Host ""
    Write-Host "  To verify: Open Task Scheduler -> Task Scheduler Library" -ForegroundColor Cyan
    Write-Host "  Look for : SentinelX-WeeklyTokenRefresh" -ForegroundColor Cyan
    Write-Host ""

    $runNow = Read-Host "  Run token refresh RIGHT NOW? (y/n)"
    if ($runNow -eq "y" -or $runNow -eq "Y") {
        Write-Host ""
        Write-Host "  Running now..." -ForegroundColor Yellow
        schtasks /run /tn $TaskName
        Write-Host "  Done! Check the CMD window that opens." -ForegroundColor Green
    }
} else {
    Write-Host ""
    Write-Host "  ERROR: Task registration failed." -ForegroundColor Red
    Write-Host "  Make sure you right-clicked and chose 'Run as Administrator'" -ForegroundColor Yellow
}

Write-Host ""
Read-Host "Press Enter to exit"
