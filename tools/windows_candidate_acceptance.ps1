param(
    [Parameter(Mandatory)][string]$DownloadDirectory,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [Parameter(Mandatory)][string]$EvidencePath,
    [string]$CandidateManifest = (Join-Path $PSScriptRoot "../docs/audits/windows-x64-candidate-20261230.json")
)

$ErrorActionPreference = "Stop"
$candidate = Get-Content -LiteralPath $CandidateManifest | ConvertFrom-Json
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
    recovery_checks = $null
    multi_table_endurance = "unverified"
    endurance_checks = $null
    tournament_restore = "unverified"
    tournament_checks = $null
    single_board = "unverified"
    single_board_checks = $null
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
    foreach ($name in @("home", "appdata", "localappdata", "tmp", "data")) {
        New-Item -ItemType Directory -Path (Join-Path $WorkDirectory $name) | Out-Null
    }
    $env:HOME = $env:USERPROFILE = Join-Path $WorkDirectory "home"
    $env:APPDATA = Join-Path $WorkDirectory "appdata"
    $env:LOCALAPPDATA = Join-Path $WorkDirectory "localappdata"
    $env:TEMP = $env:TMP = Join-Path $WorkDirectory "tmp"
    $resultPath = Join-Path $WorkDirectory "smoke-result.json"
    $env:FPDB_CANDIDATE_SMOKE_RESULT = $resultPath
    $process = Start-Process -FilePath $exe -ArgumentList "--run-module", "windows_candidate_smoke" -WorkingDirectory $WorkDirectory -RedirectStandardOutput (Join-Path $WorkDirectory "stdout.log") -RedirectStandardError (Join-Path $WorkDirectory "stderr.log") -Wait -PassThru
    if ($process.ExitCode -ne 0) { throw "Frozen smoke failed with exit code $($process.ExitCode)" }
    if (!(Test-Path -LiteralPath $resultPath)) { throw "Frozen smoke produced no result" }
    $result = Get-Content -LiteralPath $resultPath | ConvertFrom-Json
    if ($result.status -ne "passed") { throw "Frozen smoke did not pass" }
    $evidence.smoke = "passed"
    $fixture = Join-Path $PSScriptRoot "../regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
    $null = Assert-CandidateHash $fixture $candidate.recovery_fixture_sha256
    $recoveryModule = Join-Path $bundle "_internal/windows_candidate_recovery.py"
    if (Test-Path $recoveryModule) { throw "Unexpected recovery module in candidate" }
    Copy-Item (Join-Path $PSScriptRoot "windows_candidate_recovery.py") $recoveryModule
    $env:FPDB_CANDIDATE_RECOVERY_ROOT = Join-Path $WorkDirectory "recovery"
    $env:FPDB_CANDIDATE_RECOVERY_FIXTURE = $fixture
    $env:FPDB_CANDIDATE_RECOVERY_RESULT = Join-Path $WorkDirectory "recovery-result.json"
    $process = Start-Process -FilePath $exe -ArgumentList "--run-module", "windows_candidate_recovery" -WorkingDirectory $WorkDirectory -RedirectStandardOutput (Join-Path $WorkDirectory "recovery-stdout.log") -RedirectStandardError (Join-Path $WorkDirectory "recovery-stderr.log") -Wait -PassThru
    if (Test-Path -LiteralPath $env:FPDB_CANDIDATE_RECOVERY_RESULT) {
        $evidence.recovery_checks = Get-Content -LiteralPath $env:FPDB_CANDIDATE_RECOVERY_RESULT | ConvertFrom-Json
        Write-Output ($evidence.recovery_checks | ConvertTo-Json -Depth 10 -Compress)
    }
    if ($process.ExitCode -ne 0 -or $evidence.recovery_checks.status -ne "passed") { throw "Frozen recovery failed" }
    $evidence.recovery_and_replay = "passed"
    foreach ($name in @("sqlite_endurance", "windows_candidate_endurance")) {
        $destination = Join-Path $bundle "_internal/$name.py"
        if (Test-Path $destination) { throw "Unexpected endurance module in candidate" }
        Copy-Item (Join-Path $PSScriptRoot "$name.py") $destination
    }
    $env:FPDB_CANDIDATE_ENDURANCE_RESULT = Join-Path $WorkDirectory "endurance-result.json"
    $process = Start-Process -FilePath $exe -ArgumentList "--run-module", "windows_candidate_endurance" -WorkingDirectory $WorkDirectory -RedirectStandardOutput (Join-Path $WorkDirectory "endurance-stdout.log") -RedirectStandardError (Join-Path $WorkDirectory "endurance-stderr.log") -Wait -PassThru
    if (Test-Path -LiteralPath $env:FPDB_CANDIDATE_ENDURANCE_RESULT) {
        $evidence.endurance_checks = Get-Content -LiteralPath $env:FPDB_CANDIDATE_ENDURANCE_RESULT | ConvertFrom-Json
        Write-Output ($evidence.endurance_checks | ConvertTo-Json -Depth 10 -Compress)
    }
    if ($process.ExitCode -ne 0 -or $evidence.endurance_checks.status -ne "passed") { throw "Frozen endurance failed" }
    $evidence.multi_table_endurance = "passed"
    $fixtures = Join-Path $PSScriptRoot "../tests/fixtures/hands/pokerstars/holdem"
    foreach ($name in @("tournament_ko.txt", "tournament_pko.txt")) {
        $expected = $candidate.tournament_fixture_sha256.PSObject.Properties[$name].Value
        $null = Assert-CandidateHash (Join-Path $fixtures $name) $expected
    }
    $destination = Join-Path $bundle "_internal/windows_candidate_tournaments.py"
    if (Test-Path $destination) { throw "Unexpected tournament module in candidate" }
    Copy-Item (Join-Path $PSScriptRoot "windows_candidate_tournaments.py") $destination
    $env:FPDB_CANDIDATE_TOURNAMENT_ROOT = Join-Path $WorkDirectory "tournaments"
    $env:FPDB_CANDIDATE_TOURNAMENT_FIXTURES = $fixtures
    $env:FPDB_CANDIDATE_TOURNAMENT_RESULT = Join-Path $WorkDirectory "tournament-result.json"
    $process = Start-Process -FilePath $exe -ArgumentList "--run-module", "windows_candidate_tournaments" -WorkingDirectory $WorkDirectory -RedirectStandardOutput (Join-Path $WorkDirectory "tournament-stdout.log") -RedirectStandardError (Join-Path $WorkDirectory "tournament-stderr.log") -Wait -PassThru
    if (Test-Path -LiteralPath $env:FPDB_CANDIDATE_TOURNAMENT_RESULT) {
        $evidence.tournament_checks = Get-Content -LiteralPath $env:FPDB_CANDIDATE_TOURNAMENT_RESULT | ConvertFrom-Json
        Write-Output ($evidence.tournament_checks | ConvertTo-Json -Compress)
    }
    if ($process.ExitCode -ne 0 -or $evidence.tournament_checks.status -ne "passed") { throw "Frozen tournament restore failed" }
    $evidence.tournament_restore = "passed"
    $destination = Join-Path $bundle "_internal/windows_candidate_single_board.py"
    if (Test-Path $destination) { throw "Unexpected single-board module in candidate" }
    Copy-Item (Join-Path $PSScriptRoot "windows_candidate_single_board.py") $destination
    $env:FPDB_CANDIDATE_SINGLE_BOARD_ROOT = Join-Path $WorkDirectory "single-board"
    $env:FPDB_CANDIDATE_SINGLE_BOARD_FIXTURE = Join-Path $PSScriptRoot "../regression-test-files/cash/Stars/Flop/PLO5-Hi-Lo-USD-0.10-0.25-issue137.txt"
    $env:FPDB_CANDIDATE_SINGLE_BOARD_RESULT = Join-Path $WorkDirectory "single-board-result.json"
    $process = Start-Process -FilePath $exe -ArgumentList "--run-module", "windows_candidate_single_board" -WorkingDirectory $WorkDirectory -RedirectStandardOutput (Join-Path $WorkDirectory "single-board-stdout.log") -RedirectStandardError (Join-Path $WorkDirectory "single-board-stderr.log") -Wait -PassThru
    if (Test-Path -LiteralPath $env:FPDB_CANDIDATE_SINGLE_BOARD_RESULT) {
        $evidence.single_board_checks = Get-Content -LiteralPath $env:FPDB_CANDIDATE_SINGLE_BOARD_RESULT | ConvertFrom-Json
        Write-Output ($evidence.single_board_checks | ConvertTo-Json -Compress)
    }
    if ($process.ExitCode -ne 0 -or $evidence.single_board_checks.status -ne "passed") { throw "Frozen single-board HUD failed" }
    $evidence.single_board = "passed"
} catch {
    if ($evidence.smoke -ne "passed") { $evidence.smoke = "failed" }
    elseif ($evidence.recovery_and_replay -ne "passed") { $evidence.recovery_and_replay = "failed" }
    elseif ($evidence.multi_table_endurance -ne "passed") { $evidence.multi_table_endurance = "failed" }
    elseif ($evidence.tournament_restore -ne "passed") { $evidence.tournament_restore = "failed" }
    elseif ($evidence.single_board -ne "passed") { $evidence.single_board = "failed" }
    throw
} finally {
    $evidence | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8 -LiteralPath $EvidencePath
}
