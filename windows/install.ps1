# Star Renewals - installs (or updates) the renewal automation for this Windows user.
# Run it through Install.bat (double-click). Safe to run again: it updates the
# program and keeps all data (customers, PDFs, logins, settings).
#
#   Program:  %LOCALAPPDATA%\StarRenewals\app     (replaced on every install)
#   Python:   %LOCALAPPDATA%\StarRenewals\venv    (the automation's own packages)
#   Data:     %LOCALAPPDATA%\StarRenewals\data    (never touched by an install)
#
# Plain ASCII on purpose: Windows PowerShell 5.1 misreads other characters.
#
# -Auto: started by "Update now" in the dashboard - no questions, reopens the dashboard at the end.

param([switch]$Auto)
$ErrorActionPreference = 'Stop'
$Package = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # the unzipped folder
$Root = Join-Path $env:LOCALAPPDATA 'StarRenewals'
$App  = Join-Path $Root 'app'
$Venv = Join-Path $Root 'venv'

function Say($m)  { Write-Host "   $m" }
function Step($m) { Write-Host ""; Write-Host "== $m" -ForegroundColor Cyan }

function Test-Py($exe, [string[]]$pyArgs) {
    try {
        $out = & $exe @pyArgs -c "import sys; print(sys.version_info >= (3, 10)); print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out -and $out[0] -eq 'True') { return $out[1] }
    } catch {}
    return $null
}

function Find-Python {
    $p = Test-Py 'py' @('-3.12'); if ($p) { return $p }
    $p = Test-Py 'py' @('-3');    if ($p) { return $p }
    $p = Test-Py 'python' @();    if ($p) { return $p }
    $known = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if (Test-Path $known) { $p = Test-Py $known @(); if ($p) { return $p } }
    return $null
}

try {
    Write-Host ""
    if ($Auto) { Write-Host "  Star Renewals - updating to the new version" -ForegroundColor Green }
    else { Write-Host "  Star Renewals - install" -ForegroundColor Green }
    Write-Host "  This takes a few minutes the first time. Keep this window open."

    Step '[1/6] Checking Python'
    $Py = Find-Python
    if (-not $Py) {
        Say 'Python not found - installing Python 3.12 (one time only)...'
        if (Get-Command winget -ErrorAction SilentlyContinue) {
            winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
        } else {
            $exe = Join-Path $env:TEMP 'python-3.12-installer.exe'
            Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $exe -UseBasicParsing
            Start-Process $exe -ArgumentList '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_launcher=1' -Wait
        }
        $Py = Find-Python
        if (-not $Py) {
            throw 'Python could not be installed automatically. Install Python 3.12 from python.org (tick "Add python.exe to PATH"), then run Install again.'
        }
    }
    Say "Using $Py"

    Step '[2/6] Stopping an older copy, if it is running'
    Get-CimInstance Win32_Process |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*StarRenewals*backend*main.py*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Say 'Stopped the running copy.' }
    Start-Sleep -Seconds 2

    Step '[3/6] Copying the program'
    New-Item -ItemType Directory -Force -Path $Root | Out-Null
    if (Test-Path $App) { Remove-Item -Recurse -Force $App }
    New-Item -ItemType Directory -Force -Path $App | Out-Null
    Get-ChildItem -Path $Package -Force | Where-Object { $_.Name -ne 'Install.bat' } |
        ForEach-Object { Copy-Item -Path $_.FullName -Destination $App -Recurse -Force }
    Say "Program copied to $App"

    Step '[4/6] Installing what the automation needs'
    Say 'Downloads about 150 MB - takes 5 to 10 minutes the first time (updates are faster).'
    Say 'The lines below show what is being downloaded. This is normal - please wait.'
    Write-Host ""
    $VPy = Join-Path $Venv 'Scripts\python.exe'
    if (-not (Test-Path $VPy)) { & $Py -m venv $Venv }
    if (-not (Test-Path $VPy)) { throw 'Could not create the Python environment.' }
    & $VPy -m pip install --upgrade pip --disable-pip-version-check --progress-bar on
    & $VPy -m pip install -r (Join-Path $App 'requirements.txt') --disable-pip-version-check --progress-bar on
    if ($LASTEXITCODE -ne 0) { throw 'Installing packages failed - check the internet connection and run Install again.' }
    Say 'Done.'

    Step '[5/6] Checking the browser'
    $chrome = @(
        (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
        (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if ($chrome) { Say 'Google Chrome found.' }
    else { Say 'Google Chrome not found - Microsoft Edge will be used (works the same). Installing Chrome is recommended.' }

    Step '[6/6] Creating the "Star Renewals" icon'
    $Target = Join-Path $Venv 'Scripts\pythonw.exe'
    $Launcher = Join-Path $App 'desktop\launcher.py'
    $Shell = New-Object -ComObject WScript.Shell
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
        $lnk = $Shell.CreateShortcut((Join-Path $dir 'Star Renewals.lnk'))
        $lnk.TargetPath = $Target
        $lnk.Arguments = '"' + $Launcher + '"'
        $lnk.WorkingDirectory = $App
        $lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,43"
        $lnk.Description = 'Star Health renewal automation'
        $lnk.Save()
    }
    Say 'Icon added to the desktop and the Start menu.'

    Step 'All done'
    Say 'Double-click "Star Renewals" on the desktop to open it.'
    Say "Your data is kept in $Root\data - installing an update never touches it."
    if ($Auto) { $answer = 'y'; Say 'Opening the dashboard again...' } else { $answer = Read-Host '   Open it now? (Y/n)' }
    if ($answer -ne 'n' -and $answer -ne 'N') {
        Start-Process -FilePath $Target -ArgumentList ('"' + $Launcher + '"') -WorkingDirectory $App
    }
} catch {
    Write-Host ""
    Write-Host "   Something went wrong:" -ForegroundColor Red
    Write-Host "   $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "   Take a photo of this window and send it - nothing was lost." -ForegroundColor Yellow
    if ($Auto) { Read-Host '   Press Enter to close' }
    exit 1
}
