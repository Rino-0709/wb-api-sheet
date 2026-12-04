param(
    [string]$TokenFile = "$env:USERPROFILE\WBStatistic-Access\prime-seller-bot-token.txt",
    [string]$RuntimeDir = "$env:LOCALAPPDATA\PrimeSellerPresentation\telegram-bot",
    [switch]$Stop
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Python = Join-Path $Root '.venv-test\Scripts\python.exe'
$venvHome = (Get-Content (Join-Path $Root '.venv-test\pyvenv.cfg') |
    Where-Object { $_ -match '^home\s*=' }) -replace '^home\s*=\s*', ''
$BasePython = Join-Path $venvHome 'python.exe'
$RuntimeDir = [IO.Path]::GetFullPath($RuntimeDir)
$StatusFile = Join-Path $RuntimeDir 'status.json'
$LaunchFile = Join-Path $RuntimeDir 'launch.json'
function Test-OwnedBot($process) {
    return $process -and $process.ExecutablePath -in @($Python, $BasePython) -and
        $process.CommandLine -and $process.CommandLine.Contains('-m telegramBot.presentation') -and
        $process.CommandLine.Contains($RuntimeDir)
}
$current = $null
foreach ($file in @($LaunchFile, $StatusFile)) {
    if (Test-Path -LiteralPath $file) {
        $status = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
        $current = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$status.pid)"
        if ($current -and !(Test-OwnedBot $current)) {
            throw 'Saved PID belongs to another process; refusing to act.'
        }
        if ($current) { break }
    }
}
if ($Stop) {
    if ($current) {
        Get-CimInstance Win32_Process -Filter "ParentProcessId = $($current.ProcessId)" |
            Where-Object { Test-OwnedBot $_ } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
        Stop-Process -Id $current.ProcessId -ErrorAction SilentlyContinue
    }
    Write-Output 'Local presentation bot stopped. Website and database are unchanged.'
    exit 0
}
if ($current) {
    Write-Output "Local presentation bot already running (PID $($current.ProcessId))."
    exit 0
}
if (!(Test-Path -LiteralPath $Python) -or !(Test-Path -LiteralPath $TokenFile)) {
    throw 'Python environment or private token file is missing.'
}
New-Item -ItemType Directory -Path $RuntimeDir -Force | Out-Null
$arguments = @('-m', 'telegramBot.presentation', '--token-file', ('"' + $TokenFile + '"'),
               '--runtime-dir', ('"' + $RuntimeDir + '"'))
$process = Start-Process -FilePath $Python -ArgumentList $arguments -WorkingDirectory $Root `
    -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $RuntimeDir 'stdout.log') `
    -RedirectStandardError (Join-Path $RuntimeDir 'stderr.log')
# Record the launcher before Python imports or Telegram verification can block.
[IO.File]::WriteAllText($LaunchFile, (@{ pid=$process.Id } | ConvertTo-Json),
    [Text.UTF8Encoding]::new($false))
for ($attempt = 0; $attempt -lt 45; $attempt++) {
    Start-Sleep -Seconds 1
    $process.Refresh()
    if ($process.HasExited) { throw "Bot stopped during startup. Check local log in $RuntimeDir" }
    if (Test-Path -LiteralPath $StatusFile) {
        $status = Get-Content -LiteralPath $StatusFile -Raw | ConvertFrom-Json
        $worker = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$status.pid)"
        # A Windows venv launcher may own the actual Python child process.
        if ((Test-OwnedBot $worker) -and $status.status -eq 'ready' -and
            ($worker.ProcessId -eq $process.Id -or $worker.ParentProcessId -eq $process.Id)) {
            Write-Output "@$($status.username) is polling locally (PID $($worker.ProcessId))."
            Write-Output "Send /start. Stop: .\tools\start-presentation-bot.ps1 -Stop"
            exit 0
        }
    }
}
Write-Output "Bot process started (PID $($process.Id)); waiting for Telegram connection. Logs: $RuntimeDir"
