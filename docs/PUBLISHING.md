# Release review and publishing

## Prepare a local review bundle

Use a Python environment with the project and the `build` package installed. Create the wheel, source distribution and dependency wheelhouse before disconnecting. Keep the wheelhouse and distributions outside Git.

```powershell
python -m unittest discover -s tests -v
python -m forge_workbench references --check
$reviewDir = Join-Path ([System.IO.Path]::GetTempPath()) ('forge-workbench-review-' + [guid]::NewGuid())
$distDir = Join-Path $reviewDir 'dist'
$wheelhouse = Join-Path $reviewDir 'wheelhouse'
New-Item -ItemType Directory -Path $distDir, $wheelhouse | Out-Null
python -m build --outdir $distDir
python -m pip download --only-binary=:all: --dest $wheelhouse "PyYAML>=6.0.3,<7"
$wheel = (Get-ChildItem -LiteralPath $distDir -Filter '*.whl').FullName
$sdist = (Get-ChildItem -LiteralPath $distDir -Filter '*.tar.gz').FullName
python scripts/Verify-Package.py --wheel $wheel --sdist $sdist --wheelhouse $wheelhouse
Get-FileHash -Algorithm SHA256 -LiteralPath $wheel, $sdist
```

Use a fresh output directory with one artifact per format. The verifier checks allowed archive members against source bytes, runs an offline installation outside the checkout, and compares the installed distribution version with `[project].version` in `pyproject.toml`. The review bundle contains the wheel, the source distribution, the dependency wheels for the target Windows and Python versions, and SHA-256 checksums. Record the reviewed commit, the interpreter version and the verifier result.

## Install offline

On Windows, point `$wheel` and `$wheelhouse` at the reviewed bundle. The chosen interpreter must meet the [supported Python floor](COMPATIBILITY.md).

```powershell
$reviewEnv = Join-Path ([System.IO.Path]::GetTempPath()) ('forge-workbench-review-' + [guid]::NewGuid())
python -m venv $reviewEnv
$reviewPython = Join-Path $reviewEnv 'Scripts/python.exe'
& $reviewPython -I -m pip install --no-index --find-links $wheelhouse $wheel
& $reviewPython -I -m forge_workbench doctor
```

## Upgrade and rollback

1. Back up the target project's `.ai-workbench` directory and the private home (`~/.forge-workbench` or a selected `--home`) outside the repository. Retain the previous wheel and its dependency wheelhouse.
2. Install the new wheel in a separate environment. Use `forge-workbench resume PROJECT --dry-run` to check continuity and `forge-workbench init PROJECT --agent AGENT --dry-run` to inspect changes to managed files.
3. Review the output, then apply the intended command. Resume can migrate older private state to the current schema. Inspect the new handoff before switching environments. See the [migration contract](COMPATIBILITY.md) and [private-home migration](DATA-MIGRATION.md).
4. For a package rollback, use the previous environment or reinstall the previous wheel. Use the saved private-state backup when it is needed by the old version. To undo a managed installation, preview `forge-workbench managed remove PROJECT --dry-run` before applying removal. The command preserves private handoffs and reports modified managed files as conflicts.

After an interrupted managed write, rerun the intended mutating command to trigger journal recovery. Review any reported conflict before intervening. Keep private bookmarks, stars, handoffs and credentials out of release artifacts and commits.

## Publication gates

### Pre-rebrand `ai-workbench` 0.4.0rc1 checklist

- [x] Record the candidate version in `pyproject.toml` and `CHANGELOG.md`.
- [x] Verify the candidate wheel, source archive, checksums and installed lifecycle on Windows with Python 3.10, 3.12 and 3.14. See the [compatibility matrix](COMPATIBILITY.md#windows-candidate-matrix).
- [x] Verify the release workflow rejects prerelease tags and stable tags that disagree with the package version. A stable matching tag passes the local gate test.
- [ ] Resolve or explicitly defer the open pilot and adapter checks.
- [x] Verify hosted CI for the reviewed candidate on `main`. All six jobs passed for [`58c8e2f`](https://github.com/saxons-kicks/AI-Workbench/actions/runs/46167996170).
- [x] Compare the installed package version with the version declared in the reviewed `pyproject.toml`. A fresh wheel built from `58c8e2f86085dfd603a7a33f6c258388c1233b02` reported `0.4.0rc1` after offline installation on Windows with Python 3.10.22, 3.12.10 and 3.14.6.
- [x] Verify the candidate commit. The full hash matched local `main`, live `origin/main` and the successful GitHub Actions run. The check returned `StableTagEligible = False` for `0.4.0rc1`.

### Stable publication checklist

- [ ] Select the stable release version, align `pyproject.toml` and `CHANGELOG.md`, rebuild artifacts and repeat verification on that revision.
- [ ] Verify hosted CI for the exact stable commit and run the tag preflight below, including when reusing an existing tag.
- [ ] Obtain explicit authorization before creating or pushing the stable tag.

Copy the full commit SHA from the successful CI run for the revision under review. From the repository root, run the check without changing any Git refs.

```powershell
.\scripts\Publish-GitHub.ps1 -CheckOnly -ReviewedCommit $reviewedCommit
```

The check compares this SHA with the checked-out `main` and the live `main` on `origin`. For a stable version, it rejects a conflicting local or remote tag. After publication is authorized, the same command without `-CheckOnly` requires a clean checkout and tags only that verified commit. The GitHub release workflow verifies the tag and packages before creating a release.
