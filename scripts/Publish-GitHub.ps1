# Run from the root of the reviewed Forge Workbench checkout.
param(
  [Parameter(Mandatory)]
  [ValidatePattern('^[0-9a-fA-F]{40}$')]
  [string]$ReviewedCommit,
  [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$branch = git symbolic-ref --quiet --short HEAD
if ($LASTEXITCODE -ne 0 -or $branch -cne 'main') { throw 'Check out main before reviewing a publication commit' }
$head = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or $head -ne $ReviewedCommit) { throw 'Local main differs from the reviewed commit' }
$remoteMain = git ls-remote --exit-code origin refs/heads/main
if ($LASTEXITCODE -ne 0 -or ($remoteMain -split '\s+')[0] -ne $ReviewedCommit) {
  throw 'The live origin/main differs from the reviewed commit or is unavailable'
}

$project = git show "${ReviewedCommit}:pyproject.toml"
if ($LASTEXITCODE -ne 0) { throw 'Cannot read pyproject.toml from the reviewed commit' }
$versionMatch = [regex]::Match(($project -join "`n"), '(?m)^version\s*=\s*"([^"\r\n]+)"[ \t]*$')
if (-not $versionMatch.Success) { throw 'Missing package version in reviewed pyproject.toml' }
$version = $versionMatch.Groups[1].Value
$tag = "v$version"
$stable = $version -cmatch '^\d+\.\d+\.\d+$'
$tagRef = "refs/tags/$tag"
if ($stable) {
  git show-ref --verify --quiet $tagRef
  if ($LASTEXITCODE -eq 0) {
    $localTag = git rev-parse --quiet --verify "${tagRef}^{commit}"
    if ($LASTEXITCODE -ne 0 -or $localTag -ne $ReviewedCommit) { throw "$tag does not point to the reviewed local commit" }
  } elseif ($LASTEXITCODE -ne 1) { throw "Cannot check the local tag $tag" }
  $remoteTags = @(git ls-remote origin $tagRef "${tagRef}^{}")
  if ($LASTEXITCODE -ne 0) { throw "Cannot check $tag on origin" }
  # An annotated tag has a second entry for its peeled commit.
  $remoteTag = $remoteTags | Where-Object { $_ -match '\^\{\}$' } | Select-Object -First 1
  if (-not $remoteTag -and $remoteTags.Count) { $remoteTag = $remoteTags[0] }
  if ($remoteTag -and (([string]$remoteTag -split '\s+')[0] -ne $ReviewedCommit)) {
    throw "$tag already points to a different commit on origin"
  }
}

if ($CheckOnly) {
  [pscustomobject]@{ ReviewedCommit = $head; PackageVersion = $version; StableTagEligible = $stable }
  return
}
if (-not $stable) { throw "Refusing to tag prerelease version $version" }
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Publication requires a clean checkout' }
if ($remoteTag) { Write-Host "$tag already points to $head on origin"; return }
if (-not $localTag) {
  git tag -a $tag $ReviewedCommit -m "Forge Workbench $tag"
  if ($LASTEXITCODE -ne 0) { throw "Unable to create $tag" }
}
git -c push.followTags=false push origin "${tagRef}:${tagRef}"
if ($LASTEXITCODE -ne 0) { throw "Unable to push $tag" }
