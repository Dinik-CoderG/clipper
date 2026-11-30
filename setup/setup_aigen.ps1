# Installs the open-higgsfield-skills pack (AI video generation with open models, MIT) for ORGANIC posts only.
# Run once from PowerShell:   C:\Clipper\setup\setup_aigen.ps1
# It downloads the pack from GitHub at the exact version that was reviewed (about 15 MB, no model weights),
# into C:\Clipper\vendor\open-higgsfield-skills, and copies its 37 skills to C:\Clipper\aigen\.claude\skills,
# so they load only when Claude Code works inside C:\Clipper\aigen and stay out of the campaign pipeline.
$ErrorActionPreference = "Stop"
$root   = Split-Path -Parent $PSScriptRoot
$dst    = Join-Path $root "vendor\open-higgsfield-skills"
$commit = "5a1a2d492540d349a2d84d413e4b71f88aa94519"   # reviewed 30 Nov 2026

if (-not (Test-Path $dst)) {
    git clone https://github.com/mojomast/open-higgsfield-skills $dst
}
git -C $dst fetch --quiet origin
git -C $dst checkout --quiet $commit

$skills = Join-Path $root "aigen\.claude\skills"
New-Item -ItemType Directory -Force $skills | Out-Null
Copy-Item -Recurse -Force (Join-Path $dst "skills\*") $skills
Write-Host "Installed $((Get-ChildItem $skills -Directory).Count) skills in $skills"
Write-Host "Next: open Claude Code in C:\Clipper\aigen and read README.md there."
