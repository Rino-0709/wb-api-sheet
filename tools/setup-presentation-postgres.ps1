param(
    [string]$PostgresBin = 'C:\Progi\PostgreSQL\16\bin',
    [string]$DataRoot = "$env:LOCALAPPDATA\PrimeSellerPresentation",
    [int]$Port = 5544
)
$ErrorActionPreference = 'Stop'
$DataRoot = [IO.Path]::GetFullPath($DataRoot)
$configPath = Join-Path $DataRoot 'local-config.json'
$pgData = Join-Path $DataRoot 'postgres'
if (!(Test-Path -LiteralPath (Join-Path $PostgresBin 'initdb.exe'))) {
    throw 'PostgreSQL 16 binaries not found. Pass -PostgresBin with the installed bin directory.'
}
New-Item -ItemType Directory -Force -Path $DataRoot | Out-Null
if (Test-Path -LiteralPath $configPath) {
    $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    if ($config.postgres_data -ne $pgData -or $config.postgres_port -ne $Port) {
        throw 'Existing local configuration differs. Do not overwrite a running database.'
    }
} else {
    if (Test-Path -LiteralPath $pgData) {
        throw 'Existing PostgreSQL directory without configuration; refusing to initialize over it.'
    }
    function New-Secret {
        $bytes = New-Object byte[] 32
        [Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
        return [Convert]::ToHexString($bytes).ToLowerInvariant()
    }
    $password = New-Secret
    $config = [ordered]@{
        postgres_bin = $PostgresBin
        postgres_data = $pgData
        postgres_port = $Port
        database_url = "postgresql://pspresentation:${password}@127.0.0.1:${Port}/primeseller_presentation"
        test_database_url = "postgresql://pspresentation:${password}@127.0.0.1:${Port}/primeseller_presentation_test"
        api_key = New-Secret
    }
    $passwordFile = Join-Path $DataRoot 'init-password.tmp'
    try {
        [IO.File]::WriteAllText($passwordFile, $password, [Text.Encoding]::ASCII)
        & (Join-Path $PostgresBin 'initdb.exe') -D $pgData -U pspresentation --pwfile=$passwordFile --auth=scram-sha-256 --encoding=UTF8 --locale=C
        if ($LASTEXITCODE -ne 0) { throw 'initdb failed.' }
        [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    } finally {
        if (Test-Path -LiteralPath $passwordFile) { Remove-Item -LiteralPath $passwordFile }
    }
    $config = [pscustomobject]$config
}
& (Join-Path $PostgresBin 'pg_ctl.exe') -D $pgData status *> $null
if ($LASTEXITCODE -ne 0) {
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        throw "Port $Port already belongs to another process. No existing service was changed."
    }
    $arguments = "-D `"$pgData`" -l `"$(Join-Path $DataRoot 'postgres.log')`" -o `"-h 127.0.0.1 -p $Port`" -w start"
    $process = Start-Process -FilePath (Join-Path $PostgresBin 'pg_ctl.exe') -ArgumentList $arguments -WindowStyle Hidden -PassThru
    if (!$process.WaitForExit(30000)) { throw 'PostgreSQL start command timed out; inspect postgres.log.' }
    if ($process.ExitCode -ne 0) { throw 'Local PostgreSQL startup failed. See postgres.log.' }
}
$uri = [Uri]$config.database_url
$oldPassword = $env:PGPASSWORD
try {
    $env:PGPASSWORD = $uri.UserInfo.Split(':')[1]
    foreach ($database in @('primeseller_presentation', 'primeseller_presentation_test')) {
        $exists = & (Join-Path $PostgresBin 'psql.exe') -h 127.0.0.1 -p $Port -U pspresentation -d postgres -w -At -c "SELECT 1 FROM pg_database WHERE datname = '$database';"
        if ($LASTEXITCODE -ne 0) { throw 'Local PostgreSQL connection failed.' }
        if ($exists -ne '1') {
            & (Join-Path $PostgresBin 'createdb.exe') -h 127.0.0.1 -p $Port -U pspresentation -w $database
            if ($LASTEXITCODE -ne 0) { throw "Could not create $database." }
        }
    }
} finally { $env:PGPASSWORD = $oldPassword }
Write-Output "Presentation PostgreSQL ready on 127.0.0.1:$Port. Configuration: $configPath"
