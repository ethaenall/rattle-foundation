# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# windows_package_test.ps1 -Zip FILE -Inputs DIR [-Work DIR] [-OtherZip FILE] [-Plant NAME] [-SkipBuildCheck]: tests the Windows package that .github/workflows/windows-package.yml
# made, the way a person who downloaded it would use it. Windows PowerShell 5.1 or later. No checkout is needed: DIR holds what
# `windows_package.py test-inputs` copied (progs\, lib\ and build\, the folder rattle\tests\windows\build).
#
#   1. the zip is the one whose sha256 FILE.sha256 names, and every file in it matches its SHA256SUMS
#   2. rattle.exe starts and says what it is
#   3. tests\windows\build: the eight first programs built with --baseline and with -O3, run and compared
#   4. cargo-rattle new, run, build --release, and the program that --release made
#   5. a program with an error is refused (a test that no error can fail would prove nothing)
#
# Each step prints `ok` or `FAILED`. The exit code is the number of steps that failed.
# -Plant NAME breaks the test on purpose, so that a step that stays green is seen: sums (a file of the package is changed after it
# was unpacked: step 1), greeting (the program is expected to print another line: step 4), broken (the program with a syntax error
# is made valid: step 5), rts (the objects at -O3, std\core.rts, are taken out of the unpacked package: step 1). -SkipBuildCheck leaves out step 3, which takes two minutes, for a run that plants a fault.
# -OtherZip FILE is a second package, made from a library that differs from the first one: its objects at -O3 are what step 10 of tests\windows\build puts
# in place of the first package's. Without it that step is skipped, and the last line of the run says so: a step that was not tried is never
# reported as passed.
param(
    [Parameter(Mandatory)][string]$Zip,
    [Parameter(Mandatory)][string]$Inputs,
    [string]$Work = (Join-Path $env:RUNNER_TEMP 'package-test'),
    [string]$OtherZip = '',
    [ValidateSet('', 'sums', 'greeting', 'broken', 'rts')][string]$Plant = '',
    [switch]$SkipBuildCheck
)
$ErrorActionPreference = 'Continue'
$failed = 0
function Ok([string]$what) { Write-Host "ok      $what" }
function Bad([string]$what) { Write-Host "FAILED  $what"; $script:failed++ }
function Check([string]$what, [bool]$good) { if ($good) { Ok $what } else { Bad $what } }
function Timed([string]$what, [scriptblock]$body) {
    $start = Get-Date
    & $body
    Write-Host ('        {0}: {1:n1} s' -f $what, ((Get-Date) - $start).TotalSeconds)
}

$Zip = (Resolve-Path $Zip).Path
$Inputs = (Resolve-Path $Inputs).Path
Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $Work | Out-Null
$os = Get-CimInstance Win32_OperatingSystem
Write-Host ("{0}, {1} processors, {2} GB of memory" -f $os.Caption, $env:NUMBER_OF_PROCESSORS, [math]::Round($os.TotalVisibleMemorySize / 1MB))

# 1. The zip and its sums.
$listed = (Get-Content "$Zip.sha256" -Raw).Split(' ')[0].Trim()
Check "the zip is the one that $([IO.Path]::GetFileName($Zip)).sha256 names" ((Get-FileHash $Zip -Algorithm SHA256).Hash.ToLower() -eq $listed)
Expand-Archive -Path $Zip -DestinationPath "$Work\unpacked"
$package = Join-Path "$Work\unpacked" 'rattle-x86_64-windows'
if ($Plant -eq 'sums') { Add-Content -Encoding ASCII "$Work\unpacked\rattle-x86_64-windows\std\core.rtb" 'planted' }
if ($Plant -eq 'rts') { Remove-Item "$package\std\core.rts" }
Check 'the zip unpacks to one folder, rattle-x86_64-windows' (Test-Path -LiteralPath $package -PathType Container)
$missing = @('core', 'os', 'access', 'heap', 'global', 'alloc', 'std' | Where-Object { -not (Test-Path -LiteralPath "$package\std\$_.rts") })
Check "the objects at -O3 are in std\ (std\core.rts and the six more); missing: $($missing -join ' ')" ($missing.Count -eq 0)
$bad = 0; $count = 0
foreach ($line in Get-Content "$package\SHA256SUMS") {
    $hash, $name = $line -split ' \*', 2
    $count++
    if (-not (Test-Path -LiteralPath "$package\$name") -or (Get-FileHash "$package\$name" -Algorithm SHA256).Hash.ToLower() -ne $hash) { Write-Host "        differs: $name"; $bad++ }
}
Check "SHA256SUMS: $count files, $bad differ" ($bad -eq 0 -and $count -gt 30)

# 2. It starts. The program says its version, its commit and its target.
$said = & "$package\rattle.exe" --version 2>&1 | Out-String
Write-Host "        rattle.exe --version: $($said.Trim())"
Check 'rattle.exe --version exits with 0 and names the target' ($LASTEXITCODE -eq 0 -and $said -match 'x86_64-windows')
$version = (Get-Content "$package\VERSION")[0] -replace '^version ', ''
$commit = ((Get-Content "$package\VERSION")[1] -replace '^commit ', '')
Check 'rattle.exe says the commit that VERSION names' ($said -match [regex]::Escape($commit))

# 3. The compiler's own Windows test: tests\windows\build, with the package's files under the names that it expects.
$build = "$Work\build-dir"
New-Item -ItemType Directory -Force "$build\std" | Out-Null
Copy-Item "$package\rattle.exe", "$package\rattle_host.dll" $build
foreach ($crate in 'core', 'os', 'access', 'heap', 'global', 'alloc', 'std') {
    Copy-Item "$package\std\$crate.rti" "$build\std\$crate.interface"
    Copy-Item "$package\std\$crate.rtc" "$build\std\$crate.codegen-interface"
    Copy-Item "$package\std\$crate.rto" "$build\std\$crate.object"
    Copy-Item "$package\std\$crate.rtb" "$build\std\$crate.bodies"
    if (Test-Path "$package\std\$crate.rts") { Copy-Item "$package\std\$crate.rts" "$build\std\$crate.optimized" }
}
$otherArgs = @()
if ($OtherZip -ne '') {
    Expand-Archive -Path (Resolve-Path $OtherZip).Path -DestinationPath "$Work\other-unpacked"
    New-Item -ItemType Directory -Force "$Work\other\std" | Out-Null
    foreach ($crate in 'core', 'os', 'access', 'heap', 'global', 'alloc', 'std') { Copy-Item "$Work\other-unpacked\rattle-x86_64-windows\std\$crate.rts" "$Work\other\std\$crate.optimized" }
    $otherArgs = @('-Other', "$Work\other")
}
$buildCheck = @()
if (-not $SkipBuildCheck) { Timed 'tests\windows\build' {
    $script:buildCheck = @(& powershell -NoProfile -ExecutionPolicy Bypass -File "$Inputs\build\build_check.ps1" -Build $build -Programs "$Inputs\progs" -Library "$Inputs\lib" -Work "$Work\build-check" @otherArgs | ForEach-Object { Write-Host $_; $_ })
    Check "tests\windows\build: no step failed (exit code $LASTEXITCODE is the number of the first that did)" ($LASTEXITCODE -eq 0)
} }

# 4. A person's first minutes: cargo-rattle, with the Python that the machine has.
$env:PATH = "$package;$env:PATH"
$python = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $python) { $python = (Get-Command py -ErrorAction SilentlyContinue) }
if ($python) { Write-Host "        Python: $($python.Source)" } else { Write-Host '        no python or py on the path: cargo-rattle needs Python 3.11 or later' }
$said = & cargo-rattle --version 2>&1 | Out-String
Write-Host "        cargo-rattle --version: $($said.Trim())"
Check 'cargo-rattle --version names the version and the commit' ($LASTEXITCODE -eq 0 -and $said -match [regex]::Escape("$version+$($commit.Substring(0, 12))"))
$project = "$Work\project"
New-Item -ItemType Directory -Force $project | Out-Null
Push-Location $project
try {
    cmd /c 'cargo-rattle new hello 2>&1'
    Check 'cargo-rattle new hello' ($LASTEXITCODE -eq 0 -and (Test-Path 'hello\src\main.rt'))
    Push-Location hello
    try {
        Timed 'cargo-rattle run' {
            $said = & cargo-rattle run 2>&1 | Out-String
            Write-Host ($said.Trim() -split "`n" | Select-Object -Last 3 | Out-String).TrimEnd()
            $greeting = if ($Plant -eq 'greeting') { 'Hello, Rattle! Twice 21 is 43\.' } else { 'Hello, Rattle! Twice 21 is 42\.' }
            Check 'cargo-rattle run prints the greeting and exits with 0' ($LASTEXITCODE -eq 0 -and $said -match $greeting)
        }
        $releaseStart = Get-Date
        Timed 'cargo-rattle build --release' {
            cmd /c 'cargo-rattle build --release 2>&1'
            Check 'cargo-rattle build --release exits with 0' ($LASTEXITCODE -eq 0)
        }
        # With the objects at -O3 in std\ the library is not compiled again for a program: that is a few seconds. Without them it takes about a minute.
        Check 'cargo-rattle build --release takes less than 20 s' (((Get-Date) - $releaseStart).TotalSeconds -lt 20)
        $exe = Get-ChildItem -Recurse -Filter 'hello.exe' target\release -ErrorAction SilentlyContinue | Select-Object -First 1
        Check 'the release build wrote hello.exe' ($null -ne $exe)
        if ($exe) {
            $said = & $exe.FullName 2>&1 | Out-String
            Check 'the program that --release made prints the greeting' ($LASTEXITCODE -eq 0 -and $said -match 'Hello, Rattle! Twice 21 is 42\.')
        }
        # 5. A broken program is refused, and the refusal is not an exit code of 0.
        $tail = if ($Plant -eq 'broken') { "`nfn fine() {}" } else { "`nfn broken( {" }
        Add-Content -Encoding ASCII src\main.rt $tail
        $said = & cargo-rattle build 2>&1 | Out-String
        Check 'a program with a syntax error is refused (not exit code 0)' ($LASTEXITCODE -ne 0)
    } finally { Pop-Location }
} finally { Pop-Location }

Write-Host ''
$notTried = @($buildCheck | Where-Object { "$_" -match '^\d+ skip ' } | ForEach-Object { "tests\windows\build step $(("$_" -split ' ')[0])" })
if ($SkipBuildCheck) { $notTried += 'tests\windows\build (-SkipBuildCheck)' }
$note = if ($notTried.Count -gt 0) { ", but not tried: $($notTried -join ', ')" } else { '' }
if ($failed -eq 0) { Write-Host "all steps passed$note" } else { Write-Host "$failed step(s) failed$note" }
exit $failed
