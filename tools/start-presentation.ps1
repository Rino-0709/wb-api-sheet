param(
    [string]$Frontend = 'C:\PrimeSellerFrontend',
    [string]$DataRoot = "$env:LOCALAPPDATA\PrimeSellerPresentation",
    [string]$Node = "$env:LOCALAPPDATA\PrimeSellerFrontend\runtime\node.exe",
    [string]$Workspace = 'showcase'
)
$ErrorActionPreference = 'Stop'
$Backend = Split-Path $PSScriptRoot -Parent
$Frontend = (Resolve-Path -LiteralPath $Frontend).Path
$Python = Join-Path $Backend '.venv-test\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python) -or !(Test-Path -LiteralPath $Node)) {
    throw 'Python environment or Node 22 runtime is missing. See docs/LOCAL_PRESENTATION.md.'
}
& (Join-Path $PSScriptRoot 'setup-presentation-postgres.ps1') -DataRoot $DataRoot
$config = Get-Content -LiteralPath (Join-Path $DataRoot 'local-config.json') -Raw | ConvertFrom-Json
$env:PRESENTATION_DATABASE_URL = $config.database_url
$env:PRESENTATION_API_KEY = $config.api_key
$env:PRESENTATION_API_URL = 'http://127.0.0.1:8100'
$env:PRESENTATION_WORKSPACE_ID = $Workspace
$env:PRESENTATION_AUTH_ENABLED = '1'
$env:PATH = "$(Split-Path $Node -Parent);$env:PATH"
$stores = @(
    @{ id=$Workspace; index=0; name='Brandmart' },
    @{ id="${Workspace}_linen"; index=1; name='Киндермаг' },
    @{ id="${Workspace}_travel"; index=2; name='УютСтор' }
)
foreach ($store in $stores) {
    $seed = Join-Path $DataRoot ("seed-" + $store.index + '.json')
    Push-Location $Frontend
    try {
        & $Node scripts/export-autumn-seed.mjs $seed $store.index $store.name
        if ($LASTEXITCODE -ne 0) { throw 'Seed export failed.' }
    } finally { Pop-Location }
    Push-Location $Backend
    try {
        & $Python -m presentation_api.manage seed $seed --workspace $store.id
        if ($LASTEXITCODE -ne 0) { throw 'Presentation migration/seed failed; existing data was not replaced.' }
        & $Python -m presentation_api.manage register-store --root $Workspace --store $store.id --workspace $store.id --name $store.name
        if ($LASTEXITCODE -ne 0) { throw 'Store registration failed.' }
    } finally { Pop-Location }
}
$accountsFile = Join-Path $DataRoot 'local-accounts.json'
if (!(Test-Path -LiteralPath $accountsFile)) {
    function New-AccountPassword {
        $bytes = New-Object byte[] 15
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $random.GetBytes($bytes) } finally { $random.Dispose() }
        return [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
    }
    $accounts = @{ accounts = @(
        @{ login='owner'; display_name='Владелец'; role='owner'; password=(New-AccountPassword) },
        @{ login='anna'; display_name='Анна'; role='admin'; password=(New-AccountPassword) }
    ) }
    [IO.File]::WriteAllText($accountsFile, ($accounts | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
}
Push-Location $Backend
try {
    & $Python -m presentation_api.auth_cli seed-users $accountsFile --root $Workspace
    if ($LASTEXITCODE -ne 0) { throw 'Local account setup failed. Credentials were not printed.' }
} finally { Pop-Location }
$pidFile = Join-Path $DataRoot 'processes.json'
$saved = if (Test-Path -LiteralPath $pidFile) { Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json } else { $null }
function Test-OwnedProcess([int]$Port, [string]$Marker, $ExpectedId) {
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$listener) { return $false }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    $parent = if ($ExpectedId -and $process.ParentProcessId -eq $ExpectedId) { Get-CimInstance Win32_Process -Filter "ProcessId=$ExpectedId" } else { $null }
    # Windows venv python.exe is a launcher; its direct child owns the socket.
    $owned = $ExpectedId -and ($process.ProcessId -eq $ExpectedId -or ($parent -and $parent.CommandLine.Contains($Marker)))
    if (!$owned -or !$process.CommandLine.Contains($Marker)) {
        throw "Port $Port is occupied by another process. Stop it explicitly before starting the presentation."
    }
    return $true
}
$apiId = $saved.api
$frontendId = $saved.frontend
$apiRunning = Test-OwnedProcess 8100 'presentation_api.app:create_app' $apiId
$frontendRunning = Test-OwnedProcess 5173 '--mode presentation' $frontendId
if ($apiRunning -and $saved.workspace -ne $Workspace) {
    throw 'Another workspace is already running. Stop the presentation before changing -Workspace.'
}
if ($apiRunning -and !$saved.auth_enabled) {
    throw 'The API was started without login. Run tools/stop-presentation.ps1 and start it again.'
}
function Save-ProcessIds {
    [IO.File]::WriteAllText($pidFile, (@{ api=$apiId; frontend=$frontendId; workspace=$Workspace; auth_enabled=$true } | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
}
if (!$apiRunning) {
    $api = Start-Process -FilePath $Python -ArgumentList '-m uvicorn presentation_api.app:create_app --factory --host 127.0.0.1 --port 8100 --no-proxy-headers' -WorkingDirectory $Backend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $DataRoot 'api.stdout.log') -RedirectStandardError (Join-Path $DataRoot 'api.stderr.log')
    $apiId = $api.Id
    Save-ProcessIds
}
if (!$frontendRunning) {
    $web = Start-Process -FilePath $Node -ArgumentList 'node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort --mode presentation' -WorkingDirectory $Frontend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $DataRoot 'frontend.stdout.log') -RedirectStandardError (Join-Path $DataRoot 'frontend.stderr.log')
    $frontendId = $web.Id
    Save-ProcessIds
}
Save-ProcessIds
$ready = $false
for ($attempt = 0; $attempt -lt 40; $attempt++) {
    try {
        $null = Invoke-RestMethod 'http://127.0.0.1:5173/api/presentation/v1/auth/accounts' -TimeoutSec 3
        $ready = $true
        break
    } catch { Start-Sleep -Milliseconds 500 }
}
if (!$ready) { throw "Services did not become ready; inspect logs in $DataRoot." }
Write-Output 'Website: http://127.0.0.1:5173/login'
Write-Output "Account logins/passwords: $accountsFile (private local file, not in Git)"
Write-Output 'API: http://127.0.0.1:8100/api/presentation/v1 (secret injected by local frontend proxy)'
Write-Output 'Database: primeseller_presentation, PostgreSQL 127.0.0.1:5544'
