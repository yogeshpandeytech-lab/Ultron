# Prepares a fresh copy of the GitHub repo and puts this folder's uncommitted work into it.
# It does NOT commit or push: run those yourself after checking the file list.
$ErrorActionPreference = 'Stop'
$source = 'C:\Users\hp\Desktop\ultron'
$target = 'C:\Users\hp\Desktop\ultron-github'
$url    = 'https://github.com/yogeshpandeytech-lab/Ultron.git'
$branch = 'ultron-2026-12-20'
# GitHub 'ultron' branch this work was built on. If GitHub has moved on, copying files would undo newer work.
$base   = 'e5db15e6fff31f5aff087b24276ed7980ba15bd1be568d6acd492ee7d6d56f7d'

if (-not (Test-Path "$target\.git")) {
    git -c http.version=HTTP/1.1 clone --branch ultron $url $target
    if ($LASTEXITCODE -ne 0) { throw 'Clone failed (network). Nothing was changed. Try again, or try another network such as a phone hotspot.' }
}

$head = git -C $target rev-parse origin/ultron
if ($head -ne $base) { throw "GitHub 'ultron' has new commits ($head). Stop and tell Claude before copying." }

if ((git -C $target branch --show-current) -ne $branch) {
    git -C $target switch -c $branch
    if ($LASTEXITCODE -ne 0) { throw "Could not create branch $branch" }
}

$files = @(git -C $source -c core.quotepath=false diff --name-only HEAD) +
         @(git -C $source -c core.quotepath=false ls-files --others --exclude-standard)
# Scratch files and this script stay on the laptop.
$skip = '^(BotBackend/(test_hinglish_\w+\.py|test_output\.txt|test_unicode\.txt|verify\.txt)|push_to_github\.ps1|reports/.*|ultron-desktop-client/cypress/e2e/ultron_demo_tour\.cy\.ts|ultron-desktop-client/cypress/screenshots/.*)$'

foreach ($f in $files | Where-Object { $_ -and $_ -notmatch $skip }) {
    $from = Join-Path $source $f
    if (-not (Test-Path -LiteralPath $from)) { Write-Warning "Skipped (deleted locally): $f"; continue }
    $to = Join-Path $target $f
    New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
    Copy-Item -LiteralPath $from -Destination $to -Force
}

Write-Host "`nReady in $target on branch $branch. Files that will be committed:`n"
git -C $target status --short
