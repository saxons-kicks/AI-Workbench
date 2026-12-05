[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$ProjectPath,
    [ValidateSet('codex','claude','antigravity','hermes','openclaude','all')][string]$Agent='codex',
    # Accepts several profiles (-Profiles frontend,backend). -Profile is kept as a backward-compatible alias.
    [Alias('Profile')][string[]]$Profiles,
    [switch]$DryRun
)
$ErrorActionPreference='Stop'
$arguments = @('init', $ProjectPath, '--create', '--agent', $Agent)
foreach ($entry in $Profiles) {
    # `powershell -File` delivers "a,b" as one string, so split commas explicitly.
    foreach ($name in ($entry -split ',')) {
        if ($name.Trim()) { $arguments += @('--profile', $name.Trim()) }
    }
}
if ($DryRun) { $arguments += '--dry-run' }
& forge-workbench @arguments
if ($LASTEXITCODE -ne 0) { throw 'Project bootstrap failed' }
