param([string]$DataRoot = "$env:LOCALAPPDATA\PrimeSellerPresentation", [switch]$Database)
$ErrorActionPreference = 'Stop'
$pidFile = Join-Path $DataRoot 'processes.json'
if (Test-Path -LiteralPath $pidFile) {
    $saved = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
    foreach ($entry in @(@{id=$saved.api; marker='presentation_api.app:create_app'}, @{id=$saved.frontend; marker='--mode presentation'})) {
        if (!$entry.id) { continue }
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($entry.id)" -ErrorAction SilentlyContinue
        if ($process -and $process.CommandLine.Contains($entry.marker)) {
            # Stop the verified venv launcher's server child before its parent.
            Get-CimInstance Win32_Process -Filter "ParentProcessId=$($process.ProcessId)" |
                Where-Object { $_.CommandLine -and $_.CommandLine.Contains($entry.marker) } |
                ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
            Stop-Process -Id $process.ProcessId -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -LiteralPath $pidFile
}
if ($Database) {
    $config = Get-Content -LiteralPath (Join-Path $DataRoot 'local-config.json') -Raw | ConvertFrom-Json
    $expected = [IO.Path]::GetFullPath((Join-Path $DataRoot 'postgres'))
    if ([IO.Path]::GetFullPath($config.postgres_data) -ne $expected) { throw 'Unexpected PostgreSQL data directory.' }
    & (Join-Path $config.postgres_bin 'pg_ctl.exe') -D $expected -w -m fast stop
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop presentation PostgreSQL.' }
}
Write-Output 'Presentation services stopped. Database contents retained.'
