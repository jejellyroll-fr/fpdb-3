param(
    [Parameter(Mandatory)][string]$DownloadDirectory,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [Parameter(Mandatory)][string]$EvidencePath
)

$ErrorActionPreference = "Stop"
$candidate = Get-Content (Join-Path $PSScriptRoot "../docs/audits/windows-x64-candidate-20261229.json") | ConvertFrom-Json
$evidence = [ordered]@{
    source_sha = $candidate.source_sha
    run_id = $candidate.run_id
    artifact_id = $candidate.artifact_id
    archive_sha256 = $null
    windows_build = [System.Environment]::OSVersion.Version.ToString()
    fpdb_file_version = $null
    hud_file_version = $null
    smoke = "unverified"
    recovery_and_replay = "unverified"
    display_scaling = "unverified"
}
function Assert-CandidateHash([string]$Path, [string]$Expected) {
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
    if ($actual -ne $Expected) { throw "Candidate checksum mismatch" }
    return $actual
}
try {
    if (Test-Path $WorkDirectory) { throw "Work directory must be new" }
    New-Item -ItemType Directory -Path $WorkDirectory | Out-Null
    $archive = Join-Path $DownloadDirectory "$($candidate.artifact_name).tar.gz"
    $evidence.archive_sha256 = Assert-CandidateHash $archive $candidate.archive_sha256
    & tar -xzf $archive -C $WorkDirectory
    if ($LASTEXITCODE -ne 0) { throw "Candidate extraction failed" }
    $bundle = Join-Path $WorkDirectory "fpdb"
    $exe = Join-Path $bundle "fpdb.exe"
    $hud = Join-Path $bundle "HUD_main.exe"
    $null = Assert-CandidateHash $exe $candidate.fpdb_exe_sha256
    $null = Assert-CandidateHash $hud $candidate.hud_exe_sha256
    $evidence.fpdb_file_version = (Get-Item -LiteralPath $exe).VersionInfo.FileVersion
    $evidence.hud_file_version = (Get-Item -LiteralPath $hud).VersionInfo.FileVersion
    $module = Join-Path $bundle "_internal/frozen_smoke.py"
    if (Test-Path $module) { throw "Unexpected smoke module in candidate" }
    Copy-Item (Join-Path $PSScriptRoot "frozen_smoke.py") $module
    Copy-Item (Join-Path $PSScriptRoot "windows_candidate_smoke.py") (Join-Path $bundle "_internal/windows_candidate_smoke.py")
    $env:QT_QPA_PLATFORM = "offscreen"
    $env:FPDB_DATA_DIR = Join-Path $WorkDirectory "data"
    $resultPath = Join-Path $WorkDirectory "smoke-result.json"
    $env:FPDB_CANDIDATE_SMOKE_RESULT = $resultPath
    $process = Start-Process -FilePath $exe -ArgumentList "--run-module", "windows_candidate_smoke" -WorkingDirectory $WorkDirectory -RedirectStandardOutput (Join-Path $WorkDirectory "stdout.log") -RedirectStandardError (Join-Path $WorkDirectory "stderr.log") -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Frozen smoke failed with exit code $($process.ExitCode)" }
    if (!(Test-Path -LiteralPath $resultPath)) { throw "Frozen smoke produced no result" }
    $result = Get-Content -LiteralPath $resultPath | ConvertFrom-Json
    if ($result.status -ne "passed") { throw "Frozen smoke did not pass" }
    $evidence.smoke = "passed"
} catch {
    $evidence.smoke = "failed"
    throw
} finally {
    $evidence | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath $EvidencePath
}
