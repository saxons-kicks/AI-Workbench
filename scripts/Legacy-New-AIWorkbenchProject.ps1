<#
.SYNOPSIS
Legacy wrapper: attaches Forge Workbench to an existing project, optionally creating the folder first.
.DESCRIPTION
Opt-in wrapper: no global hooks, no clones, and no MCP activation.
A path is created only when -Create is specified. Existing paths are kept intact.
For new projects prefer scripts\New-Project.ps1, which runs `forge-workbench init`.
.EXAMPLE
.\scripts\Legacy-New-AIWorkbenchProject.ps1 -ProjectPath 'C:\projects\my-app' -Create
.EXAMPLE
.\scripts\Legacy-New-AIWorkbenchProject.ps1 -ProjectPath 'C:\projects\my-app' -DryRun
.EXAMPLE
.\scripts\New-Project.ps1 -ProjectPath 'C:\projects\my-app' -Agent claude -Profiles frontend,backend
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$ProjectPath,
    [switch]$Create,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$target = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ProjectPath))
if (-not (Test-Path -LiteralPath $target -PathType Container)) {
    if (-not $Create) { throw "The folder does not exist. Use -Create to create it: $target" }
    if (-not $DryRun) { New-Item -ItemType Directory -Path $target -Force | Out-Null }
    Write-Host "Folder to create: $target"
}
if ($DryRun -and -not (Test-Path -LiteralPath $target)) {
    Write-Host 'DryRun: nothing written. Create the directory first to test the real analysis.'
    exit 0
}
if (-not (Get-Command forge-workbench -ErrorAction SilentlyContinue)) {
    throw 'Install Forge Workbench first: .\scripts\Install-Windows.ps1 (or py -m pip install -e . from the repository root).'
}
$argsCli = @('attach', '--project', $target)
if ($DryRun) { $argsCli += '--dry-run' }
& forge-workbench @argsCli
if ($LASTEXITCODE -ne 0) { throw "forge-workbench attach failed with exit code $LASTEXITCODE" }
Write-Host 'Done. The .ai-workbench index stays ignored by Git.'
